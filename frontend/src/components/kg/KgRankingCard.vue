<script setup lang="ts">
// FE-KG-5 · 排序结果卡（link_analysis）：ranking、收敛、分数含义。
import { computed } from 'vue'
import type { KgEvidenceTarget } from './types'
import KgVersionTag from './KgVersionTag.vue'
import {
  asArray,
  asRecord,
  fixed,
  intText,
  isRecord,
  textOf,
} from './kgFormat'

const props = defineProps<{ data: unknown; kgVersion?: string | null }>()
const emit = defineEmits<{ evidence: [target: KgEvidenceTarget] }>()

const block = computed(() => asRecord(props.data) ?? {})
const ranking = computed(() => asArray(block.value.ranking).filter(isRecord))
const convergence = computed(() => asRecord(block.value.convergence))
const metrics = computed(() => asRecord(block.value.metrics))

function rowTarget(row: Record<string, unknown>): KgEvidenceTarget {
  const id = textOf(row.movie_id ?? row.node_id, '')
  return { entityType: 'movie', entityId: id, label: textOf(row.title, id) }
}

const hasScoreRule = computed(() => typeof block.value.score_meaning === 'string')

const runSeconds = computed(
  () => asRecord(block.value.resource)?.run_seconds ?? block.value.run_seconds,
)
</script>

<template>
  <section class="card kg-rank-card" data-testid="kg-ranking-card">
    <header class="kg-card-head">
      <div>
        <h3>
          排序 · {{ textOf(block.algorithm, 'PageRank') }}
          <span class="kg-tag">{{ textOf(block.algorithm_version, 'v?') }}</span>
        </h3>
        <p class="kg-card-sub">
          电影节点的相对质量份额 · <span class="mono">{{ textOf(block.result_id, '—') }}</span>
          · <span class="mono">{{ textOf(block.kg_version, '—') }}</span>
          <template v-if="runSeconds !== null && runSeconds !== undefined">
            · {{ fixed(runSeconds, 2) }} 秒
          </template>
        </p>
      </div>
      <div class="kg-card-tags">
        <span v-if="convergence" class="kg-tag">
          收敛 {{ intText(convergence.iterations) }} 轮 · residual
          {{ fixed(convergence.residual, 1) }}
        </span>
        <KgVersionTag :kg-version="textOf(block.kg_version, '')" :current="kgVersion" />
      </div>
    </header>

    <p v-if="!ranking.length" class="kg-empty" data-testid="kg-ranking-empty">本次没有排序结果。</p>

    <div v-else class="kg-table-wrap">
    <table class="kg-table" data-testid="kg-ranking-table">
      <thead>
        <tr>
          <th>名次 / 电影</th>
          <th>份额</th>
          <th>千分比</th>
          <th>高分人数</th>
        </tr>
      </thead>
      <tbody>
        <tr
          v-for="row in ranking"
          :key="textOf(row.movie_id ?? row.node_id)"
          data-testid="kg-ranking-row"
          @click="emit('evidence', rowTarget(row))"
        >
          <td>
            <span class="kg-rank">{{ intText(row.rank) }}</span>
            {{ textOf(row.title, textOf(row.movie_id, '—')) }}
          </td>
          <td>{{ fixed(row.score, 6) }}</td>
          <td>{{ fixed(row.score_permille, 3) }}</td>
          <td>{{ intText(row.high_count) }}</td>
        </tr>
      </tbody>
    </table>
    </div>

    <p v-if="hasScoreRule" class="kg-score-rule" data-testid="kg-score-meaning">
      {{ textOf(block.score_meaning) }}
    </p>
    <p v-if="metrics" class="kg-score-rule">
      Spearman {{ fixed(metrics.spearman_with_popularity, 3) }}
      · Top-20 重合 {{ fixed(metrics.top20_overlap_with_popularity, 3) }}
    </p>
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
.kg-score-rule {
  margin: 7px 0 0;
  color: var(--n-text-color-3, #999);
  font-size: var(--fs-xs, 11px);
}
.kg-empty {
  margin: 0;
  color: var(--n-text-color-3, #999);
  font-size: var(--fs-sm, 12px);
}
.mono {
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
}
/* 仅配色：排序 = 紫 */
.kg-card-head h3 {
  color: #6d3fc0;
}
.kg-tag {
  background: #f4efff;
  color: #6d3fc0;
}
</style>
