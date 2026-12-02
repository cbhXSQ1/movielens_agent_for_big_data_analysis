<script setup lang="ts">
// FE-KG-5 · 推荐结果卡（spec §9）：items、证据路径、邻居。
import { computed, ref } from 'vue'
import type { KgEvidenceTarget } from './types'
import KgVersionTag from './KgVersionTag.vue'
import {
  asArray,
  asRecord,
  edgeSummary,
  fixed,
  intText,
  isRecord,
  pathChain,
  textOf,
} from './kgFormat'

const props = defineProps<{ data: unknown; kgVersion?: string | null }>()
const emit = defineEmits<{
  evidence: [target: KgEvidenceTarget]
  focus: [target: KgEvidenceTarget]
}>()

const block = computed(() => asRecord(props.data) ?? {})
const items = computed(() => asArray(block.value.items).filter(isRecord))
const neighbors = computed(() =>
  asArray(block.value.neighbors).filter(isRecord),
)

const expanded = ref<Record<string, boolean>>({})

const runSeconds = computed(
  () => asRecord(block.value.resource)?.run_seconds ?? block.value.run_seconds,
)

function itemId(item: Record<string, unknown>): string {
  return textOf(item.movie_id ?? item.node_id ?? item.item_id, '')
}

function toggle(item: Record<string, unknown>): void {
  const id = itemId(item)
  if (!id) return
  expanded.value = { ...expanded.value, [id]: !expanded.value[id] }
}

function targetOf(item: Record<string, unknown>): KgEvidenceTarget {
  return {
    entityType: 'movie',
    entityId: itemId(item),
    label: textOf(item.title, itemId(item)),
  }
}

function pathsOf(item: Record<string, unknown>): Array<Record<string, unknown>> {
  const evidence = asRecord(item.evidence)
  return asArray(evidence?.paths).filter(isRecord)
}
</script>

<template>
  <section class="card kg-rec" data-testid="kg-recommendation-card">
    <header class="kg-card-head">
      <div>
        <h3>
          推荐 · {{ textOf(block.algorithm, '推荐') }}
          <span class="kg-tag">{{ textOf(block.algorithm_version, 'v?') }}</span>
        </h3>
        <p class="kg-card-sub">
          用户 {{ textOf(block.user_id) }} · top_n {{ intText(items.length) }} ·
          <span class="mono">{{ textOf(block.result_id, '—') }}</span>
          · <span class="mono">{{ textOf(block.kg_version, '—') }}</span>
          <template v-if="runSeconds !== null && runSeconds !== undefined">
            · {{ fixed(runSeconds, 2) }} 秒
          </template>
        </p>
      </div>
      <div class="kg-card-tags">
        <span class="kg-tag">{{ textOf(block.projection_version, '—') }}</span>
        <KgVersionTag :kg-version="textOf(block.kg_version, '')" :current="kgVersion" />
      </div>
    </header>

    <p v-if="!items.length" class="kg-empty" data-testid="kg-rec-empty">本次没有可推荐项。</p>

    <div v-else class="kg-table-wrap">
    <table class="kg-table" data-testid="kg-rec-table">
      <thead>
        <tr>
          <th>名次 / 电影</th>
          <th>预测分</th>
          <th>基线</th>
          <th>类型</th>
          <th />
        </tr>
      </thead>
      <tbody>
        <template v-for="item in items" :key="itemId(item)">
          <tr data-testid="kg-rec-row" @click="emit('evidence', targetOf(item))">
            <td>
              <span class="kg-rank">{{ intText(item.rank) }}</span>
              {{ textOf(item.title, itemId(item)) }}
            </td>
            <td><b>{{ fixed(item.predicted_rating ?? item.score, 2) }}</b></td>
            <td class="muted">{{ fixed(item.baseline, 2) }}</td>
            <td>
              <span class="kg-genres">
                <i v-for="genre in asArray(item.genres)" :key="String(genre)" class="kg-genre">
                  {{ String(genre) }}
                </i>
              </span>
            </td>
            <td>
              <button
                type="button"
                class="kg-link"
                :data-testid="`kg-rec-toggle-${itemId(item)}`"
                @click.stop="toggle(item)"
              >
                证据
              </button>
            </td>
          </tr>
          <tr v-if="expanded[itemId(item)]" :key="`${itemId(item)}-evidence`">
            <td colspan="5" class="kg-evidence-cell" data-testid="kg-rec-evidence">
              <div v-if="pathsOf(item).length" class="kg-paths">
                <div v-for="path in pathsOf(item)" :key="textOf(path.path_id)" class="kg-path">
                  <div class="kg-path__chain">{{ pathChain(path.nodes) }}</div>
                  <div class="kg-path__edges">
                    <span v-for="(edge, index) in asArray(path.edges)" :key="index" class="kg-edge">
                      {{ edgeSummary(edge) }}
                    </span>
                  </div>
                  <div v-if="path.note" class="kg-path__note">{{ textOf(path.note) }}</div>
                </div>
              </div>
              <p v-else class="kg-empty">本次结果未提供证据路径。</p>
              <button type="button" class="kg-link" @click.stop="emit('focus', targetOf(item))">
                在图谱中查看
              </button>
            </td>
          </tr>
        </template>
      </tbody>
    </table>
    </div>

    <div v-if="neighbors.length" class="kg-chips">
      <span v-for="neighbor in neighbors" :key="textOf(neighbor.user_id)" class="kg-tag">
        邻居 {{ textOf(neighbor.user_id) }} · 相似度 {{ fixed(neighbor.similarity, 2) }}
        · 共同 {{ intText(neighbor.common_items) }} 部
      </span>
    </div>
  </section>
</template>

<style scoped>
.kg-card-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 10px;
  margin-bottom: 8px;
}
.kg-card-head h3 {
  display: flex;
  align-items: center;
  gap: 7px;
  margin: 0 0 3px;
}
.kg-card-sub {
  margin: 0;
  color: var(--n-text-color-3, #999);
  font-size: var(--fs-sm, 12px);
}
.kg-card-tags {
  display: flex;
  align-items: center;
  gap: 5px;
  flex-wrap: wrap;
  justify-content: flex-end;
}
.kg-tag {
  padding: 1px 7px;
  border-radius: 999px;
  background: var(--n-action-color, rgba(0, 0, 0, 0.05));
  color: var(--n-text-color-2, #4b5563);
  font-size: var(--fs-xs, 11px);
  font-weight: 500;
}
.kg-table-wrap {
  overflow-x: auto;
}
.kg-table {
  width: 100%;
  min-width: 520px;
  border-collapse: collapse;
  font-size: var(--fs-sm, 12px);
}
.kg-table th,
.kg-table td {
  padding: 6px 7px;
  border-bottom: 1px solid var(--border);
  text-align: right;
}
.kg-table th:first-child,
.kg-table td:first-child {
  text-align: left;
}
.kg-table th {
  color: var(--n-text-color-3, #999);
  font-size: var(--fs-xs, 11px);
  font-weight: 600;
}
.kg-table tbody tr {
  cursor: pointer;
}
.kg-table tbody tr:hover {
  background: var(--n-action-color, rgba(0, 0, 0, 0.03));
}
.kg-rank {
  display: inline-flex;
  width: 20px;
  height: 20px;
  margin-right: 6px;
  align-items: center;
  justify-content: center;
  border-radius: 6px;
  background: var(--n-action-color, rgba(0, 0, 0, 0.05));
  font-size: var(--fs-xs, 11px);
  font-weight: 700;
}
.kg-genres {
  display: inline-flex;
  gap: 4px;
  flex-wrap: wrap;
  justify-content: flex-end;
}
.kg-genre {
  padding: 0 6px;
  border-radius: 999px;
  background: var(--n-action-color, rgba(0, 0, 0, 0.05));
  color: var(--n-text-color-3, #999);
  font-size: var(--fs-xs, 10px);
}
.kg-link {
  border: 0;
  background: transparent;
  color: var(--n-primary-color, #2f6fed);
  font-size: var(--fs-xs, 11px);
  cursor: pointer;
}
.kg-link:hover {
  text-decoration: underline;
}
.kg-evidence-cell {
  padding: 8px 10px 10px;
  background: #fbfcff;
  text-align: left;
}
.kg-paths {
  display: flex;
  flex-direction: column;
  gap: 7px;
}
.kg-path__chain {
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: var(--fs-xs, 11px);
  color: var(--n-text-color-1, #1f2733);
}
.kg-path__edges {
  display: flex;
  flex-wrap: wrap;
  gap: 5px;
  margin-top: 3px;
}
.kg-edge {
  padding: 0 6px;
  border-radius: 999px;
  background: #eef2fb;
  color: #4b5f8a;
  font-size: var(--fs-xs, 10px);
}
.kg-path__note {
  margin-top: 3px;
  color: var(--n-text-color-3, #999);
  font-size: var(--fs-xs, 11px);
}
.kg-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 8px;
}
.kg-empty {
  margin: 0;
  color: var(--n-text-color-3, #999);
  font-size: var(--fs-sm, 12px);
}
.muted {
  color: var(--n-text-color-3, #999);
}
.mono {
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
}
/* 仅配色：推荐 = 蓝 */
.kg-card-head h3 {
  color: #2457b8;
}
.kg-tag {
  background: #eef4ff;
  color: #2f62c9;
}
</style>
