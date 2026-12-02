<script setup lang="ts">
// FE-KG-5 · 社区发现卡（graph_mining）：社区、指标、代表性子图。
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
  truncate,
} from './kgFormat'

const props = defineProps<{ data: unknown; kgVersion?: string | null }>()
const emit = defineEmits<{ evidence: [target: KgEvidenceTarget] }>()

const block = computed(() => asRecord(props.data) ?? {})
const communities = computed(() => asArray(block.value.communities).filter(isRecord))
const metrics = computed(() => asRecord(block.value.metrics))
const stats = computed(() => asRecord(block.value.stats))
const runSeconds = computed(
  () => asRecord(block.value.resource)?.run_seconds ?? block.value.run_seconds,
)

const PALETTE = ['#3D7EF2', '#8B5CF0', '#279268', '#EE7E74', '#A5650A', '#5B6B8C']

const mini = computed(() => {
  const subgraph = asRecord(block.value.subgraph)
  const allNodes = asArray(subgraph?.nodes).filter(isRecord)
  const nodes = allNodes.slice(0, 30)
  const ids = new Set(nodes.map((node) => String(node.node_id)))
  const edges = asArray(subgraph?.edges).filter(isRecord).filter((edge) => {
    return (
      ids.has(String(edge.source_node)) && ids.has(String(edge.target_node))
    )
  })
  const width = 480
  const height = 220
  const cx = width / 2
  const cy = height / 2
  const radius = Math.min(cx, cy) - 34
  const positioned = nodes.map((node, index) => {
    const angle = -Math.PI / 2 + (index / Math.max(1, nodes.length)) * Math.PI * 2
    const community = Number(node.community_id ?? 0)
    return {
      id: String(node.node_id),
      label: String(node.node_id).replace(/^m:/, ''),
      community: Number.isFinite(community) ? community : 0,
      x: cx + Math.cos(angle) * radius,
      y: cy + Math.sin(angle) * radius,
      color: PALETTE[Math.abs(Number.isFinite(community) ? community : 0) % PALETTE.length],
    }
  })
  const byId = new Map(positioned.map((node) => [node.id, node]))
  const lines = edges
    .map((edge) => ({
      s: byId.get(String(edge.source_node)),
      t: byId.get(String(edge.target_node)),
      weight: Number(edge.weight ?? 1),
    }))
    .filter((line) => line.s && line.t)
  return {
    width,
    height,
    nodes: positioned,
    lines,
    truncated: allNodes.length > nodes.length,
  }
})

function openMovie(movieId: unknown, title: unknown): void {
  const id = String(movieId ?? '')
  if (!id) return
  emit('evidence', { entityType: 'movie', entityId: id, label: textOf(title, id) })
}
</script>

<template>
  <section class="card kg-comm" data-testid="kg-community-card">
    <header class="kg-card-head">
      <div>
        <h3>
          社区发现 · {{ textOf(block.algorithm, 'Louvain') }}
          <span class="kg-tag">{{ textOf(block.algorithm_version, 'v?') }}</span>
        </h3>
        <p class="kg-card-sub">
          <span class="mono">{{ textOf(block.result_id, '—') }}</span>
          · <span class="mono">{{ textOf(block.kg_version, '—') }}</span>
          · {{ textOf(block.projection_version, '—') }}
          <template v-if="runSeconds !== null && runSeconds !== undefined">
            · {{ fixed(runSeconds, 2) }} 秒
          </template>
        </p>
      </div>
      <div class="kg-card-tags">
        <span v-if="metrics" class="kg-tag">
          modularity {{ fixed(metrics.modularity, 3) }}
        </span>
        <KgVersionTag :kg-version="textOf(block.kg_version, '')" :current="kgVersion" />
      </div>
    </header>

    <div v-if="communities.length" class="kg-comm-grid">
      <article
        v-for="community in communities"
        :key="textOf(community.community_id)"
        class="kg-comm-item"
        data-testid="kg-community-item"
      >
        <div class="kg-comm-id">community {{ textOf(community.community_id) }}</div>
        <div class="kg-comm-label">{{ textOf(community.label, '未命名社区') }}</div>
        <div class="kg-comm-size">
          {{ intText(community.size) }} 部电影 · 类型熵 {{ fixed(community.genre_entropy, 2) }}
        </div>
        <div class="kg-comm-chips">
          <span v-for="genre in asArray(community.top_genres)" :key="String(genre)" class="kg-tag">
            {{ String(genre) }}
          </span>
        </div>
        <div class="kg-comm-movies">
          <button
            v-for="movie in asArray(community.representative_movies).filter(isRecord)"
            :key="textOf(movie.movie_id)"
            type="button"
            class="kg-link"
            @click="openMovie(movie.movie_id, movie.title)"
          >
            {{ truncate(textOf(movie.title, textOf(movie.movie_id, '—')), 26) }}
          </button>
        </div>
      </article>
    </div>

    <div v-if="mini.nodes.length" class="kg-mini" data-testid="kg-community-subgraph">
      <svg :viewBox="`0 0 ${mini.width} ${mini.height}`" width="100%" height="220" role="img" aria-label="社区代表性子图">
        <line
          v-for="(line, index) in mini.lines"
          :key="index"
          :x1="line.s?.x"
          :y1="line.s?.y"
          :x2="line.t?.x"
          :y2="line.t?.y"
          stroke="#C9CEDC"
          :stroke-width="Math.max(1, Math.min(3, line.weight * 3))"
          opacity="0.7"
        />
        <g
          v-for="node in mini.nodes"
          :key="node.id"
          class="kg-mini-node"
          @click="openMovie(node.id.replace(/^m:/, ''), node.id)"
        >
          <circle :cx="node.x" :cy="node.y" r="7" :fill="node.color" stroke="#fff" stroke-width="1.5" />
          <text :x="node.x" :y="node.y + 18" text-anchor="middle" class="kg-mini-label">
            {{ node.label }}
          </text>
        </g>
      </svg>
      <p v-if="mini.truncated" class="kg-note">仅展示代表性子图（共
        {{ asArray(asRecord(block.subgraph)?.nodes).length }} 个节点）。</p>
    </div>

    <p v-if="!communities.length" class="kg-empty" data-testid="kg-community-empty">
      本次没有社区结果。
    </p>

    <p v-if="stats" class="kg-note">
      社区数 {{ intText(stats.community_count) }} · 未分配 {{ intText(stats.unassigned_movies) }}
      · 最大 {{ intText(stats.size_max) }}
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
.kg-comm-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(190px, 1fr));
  gap: 8px;
}
.kg-comm-item {
  padding: 9px 10px;
  border: 1px solid var(--border);
  border-radius: 9px;
}
.kg-comm-id {
  color: var(--n-text-color-3, #999);
  font-size: var(--fs-xs, 10px);
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
}
.kg-comm-label {
  margin: 2px 0 3px;
  font-weight: 700;
  font-size: var(--fs-md, 13px);
}
.kg-comm-size {
  color: var(--n-text-color-3, #999);
  font-size: var(--fs-xs, 11px);
}
.kg-comm-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
  margin: 5px 0;
}
.kg-comm-movies {
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.kg-link {
  padding: 0;
  border: 0;
  background: transparent;
  color: var(--n-primary-color, #2f6fed);
  font-size: var(--fs-xs, 11px);
  text-align: left;
  cursor: pointer;
}
.kg-link:hover {
  text-decoration: underline;
}
.kg-mini {
  margin-top: 10px;
  border: 1px solid var(--border);
  border-radius: 10px;
  background: linear-gradient(180deg, #fff, #f8f9fe);
}
.kg-mini-node {
  cursor: pointer;
}
.kg-mini-label {
  font-size: 9px;
  fill: var(--n-text-color-3, #999);
}
.kg-note {
  margin: 6px 0 0;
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
/* 仅配色：社区 = 绿 */
.kg-card-head h3 {
  color: #1f7a4d;
}
.kg-tag {
  background: #eaf7ef;
  color: #1f7a4d;
}
</style>
