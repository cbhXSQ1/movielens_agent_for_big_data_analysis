<script setup lang="ts">
// FE-KG-6/7 · 子图双视图（spec §8）：
// 默认三列（用户→电影→类型）；双击节点或抽屉按钮进入径向聚焦，双击中心/空白返回。
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { NSpin } from 'naive-ui'
import { useConnectionStore } from '@/stores/connection'
import { useKgStore } from '@/stores/kg'
import { columnsLayout, radialLayout } from './kgLayout'
import type { KgLayoutNode, KgRawEdge } from './kgLayout'
import type { KgEvidenceTarget } from './types'
import { asRecord, intText } from './kgFormat'

const props = defineProps<{
  data?: unknown
  kgVersion?: string | null
}>()

const emit = defineEmits<{ evidence: [target: KgEvidenceTarget] }>()

const kg = useKgStore()
const connection = useConnectionStore()

const mode = ref<'columns' | 'radial'>('columns')
const focus = ref<KgEvidenceTarget | null>(null)
const depth = ref(2)
const nodeLimit = ref(28)
const minRating = ref(1)
const minUsers = ref(6)
const minMovies = ref(14)
const minGenres = ref(8)
const hoverId = ref<string | null>(null)

const TYPE_OPTIONS = [
  { key: 'user', label: '用户' },
  { key: 'movie', label: '电影' },
  { key: 'genre', label: '类型' },
]
const selectedTypes = ref<string[]>(TYPE_OPTIONS.map((item) => item.key))



const nodeTypeParam = computed(() =>
  selectedTypes.value.length > 0 && selectedTypes.value.length < 3
    ? selectedTypes.value.join(',')
    : undefined,
)

function ensureTypeSelected(): void {
  if (selectedTypes.value.length === 0) {
    selectedTypes.value = TYPE_OPTIONS.map((item) => item.key)
  }
}

function resetFilters(): void {
  selectedTypes.value = TYPE_OPTIONS.map((item) => item.key)
  depth.value = 2
  nodeLimit.value = 28
  minRating.value = 1
  minUsers.value = 6
  minMovies.value = 14
  minGenres.value = 8
}
const override = ref<{
  nodes: unknown[]
  edges: unknown[]
  stats: Record<string, unknown> | null
} | null>(null)
const loading = ref(false)
const error = ref<string | null>(null)

const PREFIX: Record<string, string> = { user: 'u', movie: 'm', genre: 'g' }

function nodeIdOf(target: KgEvidenceTarget): string {
  return `${PREFIX[target.entityType] ?? 'u'}:${target.entityId}`
}

interface SubgraphSource {
  nodes: unknown[]
  edges: unknown[]
  stats: Record<string, unknown> | null
}

function extractSource(value: unknown): SubgraphSource {
  const record = asRecord(value)
  if (!record) return { nodes: [], edges: [], stats: null }
  const inner = asRecord(record.kg_subgraph) ?? record
  return {
    nodes: Array.isArray(inner.nodes) ? inner.nodes : [],
    edges: Array.isArray(inner.edges) ? inner.edges : [],
    stats: asRecord(inner.stats),
  }
}

const source = computed<SubgraphSource>(
  () => override.value ?? extractSource(props.data),
)

// 切换版本或来了新结果时，交互查询的覆盖值必须失效，避免继续展示旧图谱。
watch(
  [() => props.data, () => props.kgVersion],
  () => {
    override.value = null
    columnSource = null
    error.value = null
    if (mode.value === 'radial') {
      mode.value = 'columns'
      focus.value = null
    }
  },
)

/** 从三列进入聚焦前的全局子图；返回时恢复它，避免依赖“重算”重新请求。 */
let columnSource: SubgraphSource | null = null

const layout = computed(() => {
  const options = {
    width: 780,
    height: 460,
    depth: depth.value,
    limit: nodeLimit.value,
    minRating: minRating.value,
    nodeTypes: selectedTypes.value,
  }
  if (mode.value === 'radial' && focus.value) {
    return radialLayout(source.value.nodes, source.value.edges, {
      ...options,
      centerId: nodeIdOf(focus.value),
    })
  }
  return columnsLayout(source.value.nodes, source.value.edges, options)
})

const centerLabel = computed(
  () => focus.value?.label ?? focus.value?.entityId ?? '—',
)

const sourceStats = computed(
  () => override.value?.stats ?? source.value.stats,
)

const statText = computed(() => {
  // 显示当前视图（已按类型/评分/上限过滤）的实际数量，而不是源图总数。
  return `${intText(layout.value.nodes.length)} 节点 / ${intText(layout.value.edges.length)} 边`
})

const truncated = computed(
  () => layout.value.truncated || sourceStats.value?.truncated === true,
)

const neighbors = computed(() => {
  const id = hoverId.value
  if (!id) return null
  const set = new Set<string>([id])
  for (const edge of layout.value.edges) {
    if (edge.s === id || edge.t === id) {
      set.add(edge.s)
      set.add(edge.t)
    }
  }
  return set
})

function nodeOpacity(id: string): number {
  return !neighbors.value || neighbors.value.has(id) ? 1 : 0.14
}

const nodeById = computed(() => {
  const map = new Map<string, KgLayoutNode>()
  for (const node of layout.value.nodes) map.set(node.id, node)
  return map
})

function edgePath(edge: KgRawEdge): string {
  const a = nodeById.value.get(edge.s)
  const b = nodeById.value.get(edge.t)
  if (!a || !b) return ''
  if (mode.value === 'radial') {
    return `M ${a.x} ${a.y} L ${b.x} ${b.y}`
  }
  const cx = (a.x + b.x) / 2
  return `M ${a.x} ${a.y} C ${cx} ${a.y}, ${cx} ${b.y}, ${b.x} ${b.y}`
}

function edgeOpacity(edge: KgRawEdge): number {
  if (!neighbors.value) return edge.type === 'belongs' ? 0.28 : 0.22
  return neighbors.value.has(edge.s) && neighbors.value.has(edge.t) ? 0.92 : 0.05
}

function edgeStroke(edge: KgRawEdge): string {
  if (edge.type === 'belongs') return '#22A06B'
  return (edge.rating ?? 0) >= 4 ? '#5E5CE6' : '#0A84FF'
}

function edgeWidth(edge: KgRawEdge): number {
  if (!neighbors.value) return edge.type === 'belongs' ? 1.15 : 1.05
  return neighbors.value.has(edge.s) && neighbors.value.has(edge.t) ? 2.1 : 0.8
}

const dense = computed(() => layout.value.nodes.length > 34)

/** 节点多时保留用户/类型/中心/悬停邻居标签，避免重叠。 */
function showLabel(node: KgLayoutNode): boolean {
  if (neighbors.value?.has(node.id)) return true
  return !dense.value || node.center || node.type !== 'movie'
}

function labelText(node: KgLayoutNode): string {
  const max = node.ring === 2 ? 18 : 26
  return node.label.length > max ? `${node.label.slice(0, max)}…` : node.label
}

function nodeColor(node: KgLayoutNode): string {
  if (node.type === 'user') return '#8B5CF0'
  if (node.type === 'genre') return '#279268'
  return '#3D7EF2'
}

function rememberColumns(): void {
  const current = source.value
  if (!current.nodes.length) return
  columnSource = {
    nodes: [...current.nodes],
    edges: [...current.edges],
    stats: current.stats,
  }
}

function restoreColumns(): void {
  override.value = columnSource
    ? {
        nodes: [...columnSource.nodes],
        edges: [...columnSource.edges],
        stats: columnSource.stats,
      }
    : null
}

async function focusOn(target: KgEvidenceTarget): Promise<void> {
  if (mode.value === 'columns') rememberColumns()
  mode.value = 'radial'
  focus.value = target
  error.value = null
  loading.value = true
  try {
    const res = await kg.loadSubgraph({
      centerType: target.entityType,
      centerId: target.entityId,
      nodeTypes: nodeTypeParam.value,
      depth: depth.value,
      nodeLimit: nodeLimit.value,
      minRating: minRating.value,
      kgVersion: props.kgVersion ?? undefined,
    })
    if (res) {
      override.value = {
        nodes: res.nodes,
        edges: res.edges,
        stats: asRecord(res.stats),
      }
    } else {
      // 聚焦失败时回到全局视图，绝不能用旧数据冒充新中心。
      error.value = kg.errors.subgraph
      mode.value = 'columns'
      focus.value = null
      restoreColumns()
    }
  } finally {
    loading.value = false
  }
}

function exitFocus(): void {
  if (mode.value !== 'radial') return
  mode.value = 'columns'
  focus.value = null
  error.value = null
  restoreColumns()
}

function focusOrExit(node: KgLayoutNode): void {
  if (mode.value === 'radial' && node.center) {
    exitFocus()
    return
  }
  void focusOn({
    entityType: node.type,
    entityId: node.entityId,
    label: node.label,
  })
}

function openEvidence(node: KgLayoutNode): void {
  emit('evidence', {
    entityType: node.type,
    entityId: node.entityId,
    label: node.label,
  })
}

// 单击延迟 220ms，避免双击时先打开证据抽屉。
let clickTimer: ReturnType<typeof setTimeout> | null = null

function onNodeClick(node: KgLayoutNode): void {
  if (clickTimer) clearTimeout(clickTimer)
  clickTimer = setTimeout(() => {
    clickTimer = null
    openEvidence(node)
  }, 220)
}

function onNodeDblclick(node: KgLayoutNode): void {
  if (clickTimer) {
    clearTimeout(clickTimer)
    clickTimer = null
  }
  focusOrExit(node)
}

onBeforeUnmount(() => {
  if (clickTimer) clearTimeout(clickTimer)
})

function floorValue(value: number): number {
  return Number.isFinite(value) ? Math.max(0, Math.floor(value)) : 0
}

async function recalc(): Promise<void> {
  error.value = null
  const users = floorValue(minUsers.value)
  const movies = floorValue(minMovies.value)
  const genres = floorValue(minGenres.value)
  minUsers.value = users
  minMovies.value = movies
  minGenres.value = genres
  const requested = selectedTypes.value.reduce((sum, type) => {
    if (type === 'user') return sum + users
    if (type === 'movie') return sum + movies
    if (type === 'genre') return sum + genres
    return sum
  }, 0)
  if (requested > nodeLimit.value) {
    error.value = `各类下限之和 ${requested} 超过节点上限 ${nodeLimit.value}，请调小下限或调大上限。`
    return
  }
  loading.value = true
  try {
    const res = await kg.loadSubgraph({
      centerType: focus.value?.entityType,
      centerId: focus.value?.entityId,
      nodeTypes: nodeTypeParam.value,
      depth: depth.value,
      nodeLimit: nodeLimit.value,
      minRating: minRating.value,
      minUsers: users,
      minMovies: movies,
      minGenres: genres,
      kgVersion: props.kgVersion ?? undefined,
    })
    if (res) {
      override.value = {
        nodes: res.nodes,
        edges: res.edges,
        stats: asRecord(res.stats),
      }
    } else {
      error.value = kg.errors.subgraph
    }
  } finally {
    loading.value = false
  }
}

const columnHeaders = computed(() =>
  [
    { key: 'user', label: '用户', x: 128 },
    { key: 'movie', label: '电影', x: 400 },
    { key: 'genre', label: '类型', x: 664 },
  ]
    .filter((column) => column.key !== 'genre' || depth.value >= 2)
    .filter((column) => selectedTypes.value.includes(column.key)),
)

const hasData = computed(() => layout.value.nodes.length > 0)

// 构图成功后中栏要有“默认可见”的图：有版本且已连接时自动拉一次全局子图。
// 每个版本只自动拉一次；用户主动重算/聚焦不受影响。
let autoLoadedVersion: string | null = null
async function autoLoadDefault(): Promise<void> {
  const version = props.kgVersion
  if (!connection.connected || !version || hasData.value) return
  if (autoLoadedVersion === version) return
  autoLoadedVersion = version
  await recalc()
}

onMounted(() => {
  void autoLoadDefault()
})
watch(
  [() => props.kgVersion, () => connection.connected, hasData],
  () => {
    void autoLoadDefault()
  },
)

defineExpose({ focusOn, exitFocus })
</script>

<template>
  <section class="card kg-subgraph-view" data-testid="kg-subgraph-view">
    <header class="kg-card-head">
      <h3>子图浏览</h3>
      <span class="kg-tag" data-testid="kg-subgraph-stat">{{ statText }}</span>
    </header>

    <div v-if="mode === 'radial'" class="kg-crumb" data-testid="kg-subgraph-crumb">
      <button type="button" class="kg-btn" data-testid="kg-subgraph-back" @click="exitFocus">
        ← 返回全局视图（三列）
      </button>
      <span class="kg-tag">中心：{{ centerLabel }}</span>
    </div>

    <div class="kg-toolbar">
      <div class="kg-field kg-field--types">
        <span>节点类型</span>
        <div class="kg-type-list">
          <label v-for="type in TYPE_OPTIONS" :key="type.key">
            <input
              v-model="selectedTypes"
              type="checkbox"
              :value="type.key"
              :data-testid="`kg-type-${type.key}`"
              @change="ensureTypeSelected"
            />
            {{ type.label }}
          </label>
        </div>
      </div>
      <label class="kg-field">
        <span>用户下限</span>
        <input v-model.number="minUsers" type="number" min="0" :max="nodeLimit" data-testid="kg-min-users" />
      </label>
      <label class="kg-field">
        <span>电影下限</span>
        <input v-model.number="minMovies" type="number" min="0" :max="nodeLimit" data-testid="kg-min-movies" />
      </label>
      <label class="kg-field">
        <span>类型下限</span>
        <input v-model.number="minGenres" type="number" min="0" :max="nodeLimit" data-testid="kg-min-genres" />
      </label>
      <label class="kg-field">
        <span>深度</span>
        <select v-model.number="depth" data-testid="kg-depth">
          <option :value="1">1 跳</option>
          <option :value="2">2 跳</option>
        </select>
      </label>
      <label class="kg-field">
        <span>节点上限</span>
        <select v-model.number="nodeLimit" data-testid="kg-node-limit">
          <option :value="10">10</option>
          <option :value="20">20</option>
          <option :value="28">28</option>
          <option :value="40">40</option>
          <option :value="65">65</option>
          <option :value="120">120</option>
        </select>
      </label>
      <label class="kg-field">
        <span>评分下限</span>
        <select v-model.number="minRating" data-testid="kg-min-rating">
          <option :value="1">1</option>
          <option :value="4">4</option>
          <option :value="5">5</option>
        </select>
      </label>
      <div class="kg-toolbar-actions">
        <button type="button" class="kg-btn kg-btn--primary" data-testid="kg-recalc" @click="recalc">重算</button>
        <button type="button" class="kg-btn kg-btn--ghost" data-testid="kg-reset" @click="resetFilters">重置</button>
      </div>
    </div>

    <p v-if="error" class="kg-error" data-testid="kg-subgraph-error">{{ error }}</p>

    <n-spin :show="loading">
      <p v-if="!hasData && !loading" class="kg-empty" data-testid="kg-subgraph-empty">
        暂无子图数据
      </p>

      <div v-else class="kg-canvas">
        <svg viewBox="0 0 780 460" role="img" aria-label="知识图谱子图" @dblclick.self="exitFocus">
          <template v-if="mode === 'columns'">
            <g v-for="column in columnHeaders" :key="column.key">
              <line
                :x1="column.x" y1="54" :x2="column.x" y2="438"
                stroke="#EDF1F7" stroke-dasharray="2 6"
              />
              <text
                :x="column.x" y="36" text-anchor="middle"
                :data-testid="`kg-column-${column.key}`"
                :fill="column.key === 'user' ? '#5E5CE6' : column.key === 'movie' ? '#0A84FF' : '#1F9D68'"
                font-size="12" font-weight="600"
              >
                {{ column.label }}
              </text>
            </g>
          </template>
          <template v-else>
            <circle
              v-for="radius in [112, 182]" :key="radius"
              cx="390" cy="230" :r="radius"
              fill="none" stroke="#EDF1F7" stroke-dasharray="3 6"
            />
            <text x="390" y="24" text-anchor="middle" fill="#949BAA" font-size="11">
              聚焦视图 · 中心：{{ centerLabel }} · 双击空白或中心返回
            </text>
          </template>

          <path
            v-for="(edge, index) in layout.edges"
            :key="`edge-${index}-${edge.s}-${edge.t}`"
            :d="edgePath(edge)"
            fill="none"
            :stroke="edgeStroke(edge)"
            :stroke-width="edgeWidth(edge)"
            :stroke-dasharray="edge.type === 'belongs' ? '4 4' : undefined"
            stroke-linecap="round"
            :opacity="edgeOpacity(edge)"
            class="kg-edge"
          />

          <g
            v-for="node in layout.nodes"
            :key="node.id"
            class="kg-node"
            role="button"
            tabindex="0"
            :aria-label="`${node.label} · ${node.type}${node.center ? ' · 中心' : ''}`"
            :style="{ opacity: nodeOpacity(node.id) }"
            @mouseenter="hoverId = node.id"
            @mouseleave="hoverId = null"
            @click="onNodeClick(node)"
            @dblclick.stop="onNodeDblclick(node)"
            @keydown.enter.prevent="openEvidence(node)"
            @keydown.space.prevent="openEvidence(node)"
          >
            <circle
              :cx="node.x" :cy="node.y" :r="node.center ? node.r + 7 : node.r + 4"
              :fill="nodeColor(node)" :opacity="node.center ? 0.18 : 0.10"
            />
            <circle
              v-if="node.center"
              :cx="node.x" :cy="node.y" :r="node.r + 7"
              fill="none" :stroke="nodeColor(node)" stroke-width="1.2" opacity="0.55"
            />
            <circle
              class="kg-node__dot"
              :cx="node.x" :cy="node.y" :r="node.r"
              :fill="nodeColor(node)" stroke="#fff" stroke-width="1.8"
            >
              <title>{{ node.label }} · {{ node.type }}{{ node.center ? '（中心）' : '' }}</title>
            </circle>
            <text
              v-if="showLabel(node)"
              :x="node.labelSide === 'left' ? node.x - node.r - 10 : node.x + node.r + 10"
              :y="node.labelSide === 'bottom' ? node.y + node.r + 15 : node.y + 3.5"
              :text-anchor="node.labelSide === 'left' ? 'end' : node.labelSide === 'bottom' ? 'middle' : 'start'"
              :font-weight="node.center || hoverId === node.id ? 600 : 450"
              :fill="node.center || hoverId === node.id ? '#111318' : undefined"
              class="kg-node-label"
            >
              {{ labelText(node) }}
            </text>
          </g>
        </svg>
      </div>
    </n-spin>

    <div v-if="hasData" class="kg-legend">
      <span><i style="background: #8B5CF0" />用户</span>
      <span><i style="background: #3D7EF2" />电影</span>
      <span><i style="background: #279268" />类型</span>
    </div>

    <p v-if="truncated" class="kg-note" data-testid="kg-subgraph-truncated">
      已截断：保中心，按加权度取舍（当前上限 {{ intText(nodeLimit) }}）。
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
.kg-tag {
  padding: 1px 7px;
  border-radius: 999px;
  background: var(--n-action-color, rgba(0, 0, 0, 0.05));
  color: var(--n-text-color-2, #4b5563);
  font-size: var(--fs-xs, 11px);
}
.kg-crumb {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 7px;
}
.kg-toolbar {
  display: flex;
  flex-wrap: wrap;
  gap: 10px 12px;
  align-items: flex-end;
  margin-bottom: 12px;
}
.kg-toolbar-actions {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  margin-left: auto;
  white-space: nowrap;
}
.kg-field {
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: 12px;
  color: var(--text-3, #6d7485);
}
.kg-field select,
.kg-field input[type='number'] {
  width: 72px;
  height: 32px;
  padding: 0 8px;
  border: 1px solid var(--border, rgba(15, 23, 42, 0.09));
  border-radius: 9px;
  background: rgba(255, 255, 255, 0.78);
  color: var(--text, #111318);
  font-size: 13px;
  box-sizing: border-box;
}
.kg-field--types {
  min-width: 0;
  margin-right: 4px;
}
.kg-type-list {
  display: flex;
  align-items: center;
  height: 32px;
  gap: 12px;
  color: var(--text-2, #4a5060);
  font-size: 13px;
}
.kg-type-list label {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  white-space: nowrap;
}
.kg-btn {
  height: 32px;
  padding: 0 12px;
  border: 1px solid var(--border, rgba(15, 23, 42, 0.09));
  border-radius: 9px;
  background: rgba(255, 255, 255, 0.8);
  color: var(--text-2, #4a5060);
  font-size: 13px;
  white-space: nowrap;
  cursor: pointer;
  transition: all 0.15s ease;
}
.kg-btn--primary {
  background: var(--text, #111318);
  border-color: transparent;
  color: #fff;
}
.kg-btn:hover {
  border-color: var(--blue, #0a84ff);
  color: var(--blue, #0a84ff);
}
.kg-btn--primary:hover {
  opacity: 0.9;
  border-color: transparent;
  color: #fff;
}
.kg-btn--ghost {
  color: var(--text-3, #6d7485);
}
.kg-canvas {
  position: relative;
  min-height: 460px;
  border: 1px solid var(--border, rgba(15, 23, 42, 0.075));
  border-radius: 16px;
  overflow: hidden;
  background-color: #fafbfe;
  background-image: radial-gradient(rgba(15, 23, 42, 0.06) 1px, transparent 1px);
  background-size: 22px 22px;
}
.kg-canvas svg {
  display: block;
  width: 100%;
  height: 460px;
}
.kg-edge {
  transition: opacity 0.16s ease, stroke-width 0.16s ease;
}
.kg-node {
  cursor: pointer;
  transition: opacity 0.16s ease;
}
.kg-node:focus {
  outline: none;
}
.kg-node:focus-visible .kg-node__dot {
  stroke: #111318;
  stroke-width: 2.4;
}
.kg-node-label {
  font-size: 10px;
  fill: #4a5060;
  paint-order: stroke;
  stroke: #fafbfe;
  stroke-width: 3px;
  stroke-linejoin: round;
  pointer-events: none;
}
.kg-legend {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  margin-top: 7px;
  color: var(--n-text-color-3, #999);
  font-size: var(--fs-xs, 11px);
}
.kg-legend i {
  display: inline-block;
  width: 8px;
  height: 8px;
  margin-right: 4px;
  border-radius: 50%;
}
.kg-empty {
  margin: 0;
  padding: 28px 0;
  text-align: center;
  color: var(--text-4, #949baa);
  font-size: 13.5px;
  border-radius: 14px;
  background: rgba(15, 23, 42, 0.02);
}
.kg-error {
  margin: 0 0 7px;
  color: var(--n-error-color, #d03050);
  font-size: var(--fs-sm, 12px);
}
.kg-note {
  margin: 7px 0 0;
  color: var(--n-text-color-3, #999);
  font-size: var(--fs-xs, 11px);
}
.muted {
  color: var(--n-text-color-3, #999);
}
</style>
