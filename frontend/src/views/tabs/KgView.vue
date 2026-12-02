<script setup lang="ts">
// 迭代三 · 知识图谱页（spec §7.2）：
// 状态卡 + 结果板块（推荐/排序/社区/对照）+ 子图双视图 + 证据抽屉。
// REST 资源走 kg store；分析结果仍读 tasks.currentResult.blocks（单一事实源）。
import { computed, onMounted, ref, watch } from 'vue'
import { storeToRefs } from 'pinia'
import { NButton } from 'naive-ui'
import { useConnectionStore } from '@/stores/connection'
import { useKgStore } from '@/stores/kg'
import { useTasksStore } from '@/stores/tasks'
import { useUiStore } from '@/stores/ui'
import { useResultBlocks } from '@/composables/useResultBlocks'
import { asRecord, isRecord, textOf } from '@/components/kg/kgFormat'
import type { KgEvidence } from '@/api/kg'
import type { KgEvidenceTarget } from '@/components/kg/types'
import KgStatusCard from '@/components/kg/KgStatusCard.vue'
import KgResultBlocks from '@/components/kg/KgResultBlocks.vue'
import KgSubgraphView from '@/components/kg/KgSubgraphView.vue'
import KgEvidenceDrawer from '@/components/kg/KgEvidenceDrawer.vue'

const connection = useConnectionStore()
const kg = useKgStore()
const tasks = useTasksStore()
const ui = useUiStore()

const { selected, status, statusTask, loading, errors } = storeToRefs(kg)
const { currentResult, latestResult } = storeToRefs(tasks)

/**
 * KG 分析结果的 `result_payload` 两种形态都认：Agent 会把一轮分析汇总成一条
 * 「图谱分析结果」记录（带 agent_task_id），离线/同步透传时也可能没有编号。
 * 有板块就以 `latestResult` 为准，拿不到再退回当前任务的结果。
 */
function hasKgBlocks(value: unknown): boolean {
  const b = isRecord(value) ? value : null
  if (!b) return false
  return Boolean(
    b.recommendation ||
      b.link_analysis ||
      b.graph_mining ||
      b.comparison ||
      b.kg_status ||
      b.kg_versions ||
      b.kg_evidence ||
      b.kg_subgraph,
  )
}

const resultSource = computed(() => {
  const latest = latestResult.value
  if (latest && hasKgBlocks(latest.blocks)) return latest
  return currentResult.value
})

const { blocks } = useResultBlocks(() => resultSource.value)

const resultBlocks = computed<Record<string, unknown> | null>(() => {
  const raw = blocks.value
  return isRecord(raw) ? raw : null
})

const subgraphData = computed(() => {
  const raw = resultBlocks.value?.kg_subgraph
  return raw ?? null
})

const hasAnyResult = computed(() => {
  const b = resultBlocks.value
  if (!b) return false
  return Boolean(
    b.recommendation ||
      b.link_analysis ||
      b.graph_mining ||
      b.comparison ||
      b.kg_status ||
      b.kg_versions ||
      b.kg_evidence ||
      b.kg_subgraph,
  )
})

const drawerOpen = ref(false)
const evidenceTarget = ref<KgEvidenceTarget | null>(null)
const evidence = ref<KgEvidence | null>(null)

const subgraphRef = ref<{
  focusOn: (target: KgEvidenceTarget) => Promise<void>
} | null>(null)

const timeBoundaryChips = computed(() => {
  const raw = asRecord(status.value?.time_boundaries)
  if (!raw) return []
  return Object.entries(raw).map(([key, value]) => `${key} ${textOf(value)}`)
})

function loadInitial(): void {
  if (!connection.connected) return
  void (async () => {
    await kg.loadVersions()
    if (!kg.status) await kg.loadStatus(kg.selected ?? undefined)
  })()
}

onMounted(() => {
  loadInitial()
  // 切走标签时轮询继续；切回来若定时器已丢，重新挂上。
  kg.resumePolling()
})
watch(() => connection.connected, (ready) => {
  if (ready) loadInitial()
})

function refresh(): void {
  void (async () => {
    await kg.loadVersions()
    await kg.loadStatus(kg.selected ?? undefined)
  })()
}

async function openEvidence(target: KgEvidenceTarget): Promise<void> {
  evidenceTarget.value = target
  evidence.value = null
  drawerOpen.value = true
  evidence.value = await kg.loadEvidence({
    entityType: target.entityType,
    entityId: target.entityId,
    kgVersion: selected.value ?? undefined,
  })
}

function focusFromDrawer(target: KgEvidenceTarget): void {
  drawerOpen.value = false
  void subgraphRef.value?.focusOn(target)
}

function goBuild(): void {
  ui.openResources('kg')
}

function selectVersion(kgVersion: string): void {
  void kg.selectVersion(kgVersion)
}
</script>

<template>
  <section class="view active" data-view="kg" data-testid="view-kg">
    <div class="doc">
      <div class="doc-head">
        <div>
          <h2>电影知识图谱</h2>
          <div class="panel-sub" data-testid="kg-view-sub">
            <template v-if="selected">
              版本 <span class="mono">{{ selected }}</span>
            </template>
            <template v-else>尚未选择图谱版本</template>
            <span v-for="chip in timeBoundaryChips" :key="chip" class="kg-chip">{{ chip }}</span>
          </div>
        </div>
        <div class="actions">
          <n-button size="small" data-testid="kg-view-refresh" @click="refresh">
            刷新状态
          </n-button>
        </div>
      </div>

      <div v-if="!connection.connected" class="kg-offline" data-testid="kg-view-offline">
        <span>未接入能力服务。连接后可查看图谱状态、结果与子图。</span>
        <n-button size="tiny" data-testid="kg-view-open-settings" @click="ui.openSettings">
          打开设置
        </n-button>
      </div>

      <KgStatusCard
        :status="status"
        :version="selected"
        :loading="loading.status"
        :error="errors.status"
        :task="statusTask"
        :build-error="errors.build"
        @retry="refresh"
        @build="goBuild"
      />

      <div v-if="hasAnyResult" class="kg-results">
        <KgResultBlocks
          :blocks="resultBlocks"
          :kg-version="selected"
          @evidence="openEvidence"
          @focus="focusFromDrawer"
          @select-version="selectVersion"
        />
      </div>

      <div v-else class="card kg-empty-results" data-testid="kg-view-empty-results">
        <h3>暂无分析结果</h3>
        <p class="panel-sub">
          在对话里让它跑一次分析，例如：用协同过滤给用户 1 推荐 10 部电影；
          或对电影节点做一次 PageRank、对电影网络做社区发现。
        </p>
      </div>

      <KgSubgraphView
        ref="subgraphRef"
        :data="subgraphData"
        :kg-version="selected"
        @evidence="openEvidence"
      />

      <KgEvidenceDrawer
        v-model:open="drawerOpen"
        :target="evidenceTarget"
        :evidence="evidence"
        :loading="loading.evidence"
        :error="errors.evidence"
        @focus="focusFromDrawer"
        @switch="openEvidence"
      />
    </div>
  </section>
</template>

<style scoped>
.kg-chip {
  display: inline-block;
  margin-left: 7px;
  padding: 0 7px;
  border-radius: 999px;
  background: var(--n-action-color, rgba(0, 0, 0, 0.05));
  color: var(--n-text-color-2, #4b5563);
  font-size: var(--fs-xs, 11px);
}
.kg-offline {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  margin: 0 0 10px;
  padding: 8px 11px;
  border-radius: 9px;
  background: #fff3dd;
  color: #a5650a;
  font-size: var(--fs-sm, 12px);
}
.kg-empty-results {
  color: var(--n-text-color-3, #999);
}
.kg-empty-results h3 {
  margin-bottom: 4px;
}
.kg-results {
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.mono {
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
}
</style>
