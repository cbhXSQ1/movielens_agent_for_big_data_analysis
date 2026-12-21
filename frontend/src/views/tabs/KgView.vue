<script setup lang="ts">
// 迭代三 · 知识图谱页（spec §7.2）：
// 状态卡 + 结果板块（推荐/排序/社区/对照）+ 子图双视图 + 证据抽屉。
// REST 资源走 kg store；分析结果仍读 tasks.currentResult.blocks（单一事实源）。
import { computed, onMounted, ref, watch } from 'vue'
import { storeToRefs } from 'pinia'
import { NButton } from 'naive-ui'
import { useConnectionStore } from '@/stores/connection'
import { useConversationsStore } from '@/stores/conversations'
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
const conversations = useConversationsStore()
const kg = useKgStore()
const tasks = useTasksStore()
const ui = useUiStore()

const { selected, status, statusTask, loading, errors } = storeToRefs(kg)
const { currentResult, latestResult } = storeToRefs(tasks)
const { currentId } = storeToRefs(conversations)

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

/** 本对话已保存的图谱分析结果（离线直调也会登记成这类任务）。 */
const analysisTasks = computed(() =>
  tasks.taskList
    .filter((task) => task.status === 'succeeded' && task.name === '图谱分析结果')
    .slice()
    .sort((a, b) => Number(b.updated_at ?? 0) - Number(a.updated_at ?? 0)),
)
const selectedAnalysisId = ref<string | null>(null)
const analysisLoading = ref(false)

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
    await loadAnalysisHistory()
  })()
}

/** 回放历史分析：拉任务列表，默认展示最新一条图谱分析结果。 */
async function loadAnalysisHistory(): Promise<void> {
  const cid = currentId.value
  if (!cid || !connection.connected || analysisLoading.value) return
  analysisLoading.value = true
  try {
    if (!tasks.taskList.length) await tasks.refresh(cid)
    const latest = analysisTasks.value[0]
    if (!latest?.agent_task_id) return
    const taskId = String(latest.agent_task_id)
    selectedAnalysisId.value = taskId
    await tasks.loadResult(cid, taskId)
  } finally {
    analysisLoading.value = false
  }
}

async function selectAnalysis(taskId: string): Promise<void> {
  const cid = currentId.value
  if (!cid) return
  selectedAnalysisId.value = taskId
  await tasks.loadResult(cid, taskId)
}

onMounted(() => {
  loadInitial()
  // 切走标签时轮询继续；切回来若定时器已丢，重新挂上。
  kg.resumePolling()
})
watch(() => connection.connected, (ready) => {
  if (ready) loadInitial()
})
watch(() => currentId.value, () => {
  selectedAnalysisId.value = null
  void loadAnalysisHistory()
})
watch(
  () => tasks.latestResult?.task?.agent_task_id,
  (taskId) => {
    if (taskId === null || taskId === undefined) return
    const id = String(taskId)
    if (analysisTasks.value.some((task) => String(task.agent_task_id) === id)) {
      selectedAnalysisId.value = id
    }
  },
)

function refresh(): void {
  void (async () => {
    await kg.loadVersions()
    await kg.loadStatus(kg.selected ?? undefined)
    await loadAnalysisHistory()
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
          <h2>知识图谱</h2>
          <div v-if="selected || timeBoundaryChips.length" class="panel-sub" data-testid="kg-view-sub">
            <template v-if="selected">
              <span class="mono">{{ selected }}</span>
            </template>
            <span v-for="chip in timeBoundaryChips" :key="chip" class="kg-chip">{{ chip }}</span>
          </div>
        </div>
        <div class="actions">
          <n-button size="small" quaternary data-testid="kg-view-refresh" @click="refresh">
            刷新
          </n-button>
        </div>
      </div>

      <div v-if="!connection.connected" class="kg-offline" data-testid="kg-view-offline">
        <span>离线 · 连接服务后加载图谱数据</span>
        <n-button size="tiny" quaternary data-testid="kg-view-open-settings" @click="ui.openSettings">
          设置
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

      <div v-if="analysisTasks.length" class="kg-analysis-picker" data-testid="kg-analysis-picker">
        <span class="kg-analysis-picker__label">分析结果</span>
        <div class="kg-analysis-picker__list">
          <button
            v-for="task in analysisTasks"
            :key="String(task.agent_task_id)"
            type="button"
            class="kg-analysis-picker__item"
            :class="{ active: selectedAnalysisId === String(task.agent_task_id) }"
            :data-testid="`kg-analysis-${task.agent_task_id}`"
            @click="selectAnalysis(String(task.agent_task_id))"
          >
            {{ task.summary || task.name }}
          </button>
        </div>
      </div>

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
        <h3>分析结果</h3>
        <p class="panel-sub">暂无</p>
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
  margin: 0 0 12px;
  padding: 9px 14px;
  border-radius: 14px;
  border: 1px solid rgba(255, 255, 255, 0.8);
  background: rgba(255, 255, 255, 0.56);
  backdrop-filter: blur(20px) saturate(180%);
  -webkit-backdrop-filter: blur(20px) saturate(180%);
  color: var(--text-3, #6d7485);
  font-size: 13px;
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
.kg-analysis-picker {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  padding: 9px 11px;
  margin: 0 0 10px;
  border: 1px solid var(--n-border-color, #e5e7eb);
  border-radius: 9px;
  background: var(--n-color-embedded, #fafafa);
}
.kg-analysis-picker__label {
  flex: 0 0 auto;
  padding-top: 4px;
  color: var(--n-text-color-3, #999);
  font-size: var(--fs-xs, 11px);
}
.kg-analysis-picker__list {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}
.kg-analysis-picker__item {
  padding: 4px 9px;
  border: 1px solid var(--n-border-color, #e5e7eb);
  border-radius: 999px;
  background: #fff;
  color: var(--n-text-color-2, #4b5563);
  font-size: var(--fs-xs, 11px);
  cursor: pointer;
}
.kg-analysis-picker__item:hover {
  border-color: #b9cdf5;
  color: #2f62c9;
}
.kg-analysis-picker__item.active {
  border-color: #3d7ef2;
  background: #eef4ff;
  color: #2457b8;
  font-weight: 600;
}
.mono {
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
}
</style>
