<script setup lang="ts">
// FE-KG-5 · 结果板块分派（spec §9）：按板块键渲染，未知键忽略。
import { computed } from 'vue'
import type { KgEvidenceTarget } from './types'
import { asArray, asRecord, intText, isRecord, textOf } from './kgFormat'
import KgRecommendationCard from './KgRecommendationCard.vue'
import KgRankingCard from './KgRankingCard.vue'
import KgCommunityCard from './KgCommunityCard.vue'
import KgComparisonCard from './KgComparisonCard.vue'

const props = defineProps<{
  blocks: Record<string, unknown> | null
  kgVersion?: string | null
}>()
const emit = defineEmits<{
  evidence: [target: KgEvidenceTarget]
  focus: [target: KgEvidenceTarget]
  'select-version': [kgVersion: string]
}>()

const recommendation = computed(() => {
  const raw = props.blocks?.recommendation
  return isRecord(raw) ? raw : null
})
const linkAnalysis = computed(() => {
  const raw = props.blocks?.link_analysis
  return isRecord(raw) ? raw : null
})
const graphMining = computed(() => {
  const raw = props.blocks?.graph_mining
  return isRecord(raw) ? raw : null
})
const comparison = computed(() => {
  const raw = props.blocks?.comparison
  return isRecord(raw) ? raw : null
})

const inlineStatus = computed(() => {
  const raw = props.blocks?.kg_status
  if (!isRecord(raw)) return null
  return asRecord(raw.kg_status) ?? raw
})

const inlineVersions = computed(() => {
  const raw = props.blocks?.kg_versions
  const record = asRecord(raw)
  // 兼容两种形状：`{versions}` 与远端原信封 `{kg_versions:{versions}}`。
  const nested = asRecord(record?.kg_versions) ?? record
  const list = Array.isArray(raw) ? raw : asArray(nested?.versions)
  return list.filter(isRecord)
})

const inlineEvidence = computed(() => {
  const raw = props.blocks?.kg_evidence
  if (!isRecord(raw)) return null
  return asRecord(raw.kg_evidence) ?? raw
})

const hasAny = computed(() =>
  Boolean(
    recommendation.value ||
      linkAnalysis.value ||
      graphMining.value ||
      comparison.value ||
      inlineStatus.value ||
      inlineVersions.value.length ||
      inlineEvidence.value,
  ),
)

defineExpose({ hasAny })
</script>

<template>
  <div v-if="hasAny" class="kg-result-blocks" data-testid="kg-result-blocks">
    <KgRecommendationCard
      v-if="recommendation"
      class="kg-result-card kg-result-card--recommendation"
      :data="recommendation"
      :kg-version="kgVersion"
      @evidence="emit('evidence', $event)"
      @focus="emit('focus', $event)"
    />
    <KgRankingCard
      v-if="linkAnalysis"
      class="kg-result-card kg-result-card--ranking"
      :data="linkAnalysis"
      :kg-version="kgVersion"
      @evidence="emit('evidence', $event)"
    />
    <KgCommunityCard
      v-if="graphMining"
      class="kg-result-card kg-result-card--community"
      :data="graphMining"
      :kg-version="kgVersion"
      @evidence="emit('evidence', $event)"
    />
    <KgComparisonCard
      v-if="comparison"
      class="kg-result-card kg-result-card--comparison"
      :data="comparison"
      :kg-version="kgVersion"
    />

    <section v-if="inlineStatus" class="card kg-inline" data-testid="kg-inline-status">
      <h3>本次图谱状态</h3>
      <p class="kg-inline__sub">
        版本 <span class="mono">{{ textOf(inlineStatus.kg_version, '—') }}</span>
        · {{ inlineStatus.ready ? '已就绪' : '未就绪' }}
      </p>
      <div class="kg-inline__grid">
        <span>用户 {{ intText(asRecord(inlineStatus.counts)?.users) }}</span>
        <span>电影 {{ intText(asRecord(inlineStatus.counts)?.movies) }}</span>
        <span>类型 {{ intText(asRecord(inlineStatus.counts)?.genres) }}</span>
        <span>评分边 {{ intText(asRecord(inlineStatus.counts)?.rated_edges) }}</span>
      </div>
    </section>

    <section v-if="inlineVersions.length" class="card kg-inline" data-testid="kg-inline-versions">
      <h3>图谱版本</h3>
      <button
        v-for="item in inlineVersions"
        :key="textOf(item.kg_version)"
        type="button"
        class="kg-inline__row kg-inline__row--button"
        :data-testid="`kg-inline-version-${textOf(item.kg_version)}`"
        @click="emit('select-version', textOf(item.kg_version))"
      >
        <span class="mono">{{ textOf(item.kg_version) }}</span>
        <span>{{ item.ready ? '已就绪' : textOf(item.status, '未就绪') }}</span>
      </button>
    </section>

    <section v-if="inlineEvidence" class="card kg-inline" data-testid="kg-inline-evidence">
      <h3>实体证据</h3>
      <p class="kg-inline__sub">
        {{ textOf(asRecord(inlineEvidence.entity)?.entity_type, '实体') }}
        <span class="mono">{{ textOf(asRecord(inlineEvidence.entity)?.node_id, '—') }}</span>
        · {{ asArray(inlineEvidence.edges).length }} 条边
      </p>
    </section>
  </div>
</template>

<style scoped>
.kg-result-blocks {
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.kg-inline__sub {
  margin: 0 0 5px;
  color: var(--n-text-color-3, #999);
  font-size: var(--fs-sm, 12px);
}
.kg-inline__grid {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  font-size: var(--fs-sm, 12px);
}
.kg-inline__row {
  display: flex;
  justify-content: space-between;
  gap: 10px;
  margin: 2px 0;
  font-size: var(--fs-sm, 12px);
}
.kg-inline__row--button {
  width: 100%;
  padding: 4px 6px;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: inherit;
  text-align: left;
  cursor: pointer;
}
.kg-inline__row--button:hover {
  background: var(--n-action-color, rgba(0, 0, 0, 0.04));
}
.mono {
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
}
</style>
