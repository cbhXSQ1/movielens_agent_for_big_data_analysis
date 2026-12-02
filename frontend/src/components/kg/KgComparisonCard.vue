<script setup lang="ts">
// FE-KG-5 · 算法对照卡（spec §9.3）：两条结果、参数（若有）、指标与资源差值。
import { computed } from 'vue'
import KgVersionTag from './KgVersionTag.vue'
import {
  asArray,
  asRecord,
  deltaText,
  fixed,
  isRecord,
  numberOf,
  textOf,
} from './kgFormat'

const props = defineProps<{ data: unknown; kgVersion?: string | null }>()

const block = computed(() => asRecord(props.data) ?? {})
const algorithms = computed(() =>
  asArray(block.value.algorithms).filter(isRecord),
)
const metricDeltas = computed(() =>
  Object.entries(asRecord(block.value.metric_deltas) ?? {}).filter(
    (entry): entry is [string, Record<string, unknown>] => isRecord(entry[1]),
  ),
)
const resourceDeltas = computed(() =>
  Object.entries(asRecord(block.value.resource_deltas) ?? {}).filter(
    (entry): entry is [string, Record<string, unknown>] => isRecord(entry[1]),
  ),
)

const hasOverlap = computed(() => numberOf(block.value.top_k_overlap) !== null)
const hasNmi = computed(() => numberOf(block.value.nmi) !== null)
const hasAri = computed(() => numberOf(block.value.ari) !== null)
</script>

<template>
  <section
    v-if="algorithms.length >= 2"
    class="card kg-cmp"
    data-testid="kg-comparison-card"
  >
    <header class="kg-card-head">
      <div>
        <h3>算法对照 <span class="kg-tag">comparison</span></h3>
        <p class="kg-card-sub">
          {{ textOf(block.note, '同一图谱上的两次分析') }}
          · <span class="mono">{{ textOf(block.kg_version, '—') }}</span>
        </p>
      </div>
      <div class="kg-card-tags">
        <span v-if="block.versions_match === false" class="kg-warn" data-testid="kg-cmp-version-warn">
          两次结果版本不一致
        </span>
        <KgVersionTag :kg-version="textOf(block.kg_version, '')" :current="kgVersion" />
      </div>
    </header>

    <div class="kg-cmp-grid">
      <article
        v-for="algorithm in algorithms.slice(0, 2)"
        :key="textOf(algorithm.result_id)"
        class="kg-cmp-item"
        data-testid="kg-cmp-algorithm"
      >
        <div class="kg-cmp-id">{{ textOf(algorithm.result_id) }}</div>
        <div class="kg-cmp-name">
          {{ textOf(algorithm.algorithm) }} · {{ textOf(algorithm.algorithm_version) }}
        </div>
        <div v-if="Object.keys(asRecord(algorithm.params) ?? {}).length" class="kg-cmp-params">
          <span
            v-for="[key, value] in Object.entries(asRecord(algorithm.params) ?? {})"
            :key="key"
            class="kg-tag"
          >
            {{ key }}={{ textOf(value) }}
          </span>
        </div>
      </article>
    </div>

    <div v-if="hasOverlap || hasNmi || hasAri" class="kg-cmp-metrics">
      <span v-if="hasOverlap">Top-K 重合度 {{ fixed(block.top_k_overlap, 4) }}</span>
      <span v-if="hasNmi">NMI {{ fixed(block.nmi, 4) }}</span>
      <span v-if="hasAri">ARI {{ fixed(block.ari, 4) }}</span>
    </div>

    <div v-if="metricDeltas.length || resourceDeltas.length" class="kg-table-wrap">
    <table class="kg-table">
      <thead>
        <tr><th>指标</th><th>左</th><th>右</th><th>差值</th></tr>
      </thead>
      <tbody>
        <tr v-for="[key, value] in metricDeltas" :key="`m-${key}`">
          <td>{{ key }}</td>
          <td>{{ fixed(value.left, 4) }}</td>
          <td>{{ fixed(value.right, 4) }}</td>
          <td :class="['kg-delta', { 'kg-delta--pos': Number(value.delta) > 0, 'kg-delta--neg': Number(value.delta) < 0 }]">
            {{ deltaText(value.delta, 4) }}
          </td>
        </tr>
        <tr v-for="[key, value] in resourceDeltas" :key="`r-${key}`">
          <td>{{ key }}</td>
          <td>{{ fixed(value.left, 3) }}</td>
          <td>{{ fixed(value.right, 3) }}</td>
          <td :class="['kg-delta', { 'kg-delta--pos': Number(value.delta) > 0, 'kg-delta--neg': Number(value.delta) < 0 }]">
            {{ deltaText(value.delta, 3) }}
          </td>
        </tr>
      </tbody>
    </table>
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
}
.kg-warn {
  padding: 2px 8px;
  border-radius: 999px;
  background: #fff3dd;
  color: #a5650a;
  font-size: var(--fs-xs, 11px);
  font-weight: 600;
}
.kg-cmp-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
  margin-bottom: 8px;
}
.kg-cmp-item {
  padding: 8px 10px;
  border: 1px solid var(--border);
  border-radius: 9px;
  background: var(--n-action-color, rgba(0, 0, 0, 0.02));
}
.kg-cmp-id {
  color: var(--n-text-color-3, #999);
  font-size: var(--fs-xs, 10px);
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
}
.kg-cmp-name {
  margin: 2px 0 4px;
  font-size: var(--fs-md, 13px);
  font-weight: 600;
}
.kg-cmp-params {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}
.kg-cmp-metrics {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  margin: 6px 0;
  color: var(--n-text-color-2, #4b5563);
  font-size: var(--fs-sm, 12px);
}
.kg-table-wrap {
  overflow-x: auto;
}
.kg-table {
  width: 100%;
  min-width: 480px;
  border-collapse: collapse;
  font-size: var(--fs-sm, 12px);
}
.kg-table th,
.kg-table td {
  padding: 5px 7px;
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
.kg-delta--pos {
  color: #279268;
  font-weight: 700;
}
.kg-delta--neg {
  color: #c0392b;
  font-weight: 700;
}
/* 仅配色：对照 = 琥珀 */
.kg-card-head h3 {
  color: #8a5a08;
}
.kg-tag {
  background: #fff4df;
  color: #8a5a08;
}
</style>
