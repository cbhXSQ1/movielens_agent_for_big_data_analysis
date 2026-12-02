// FE-KG-4 · 子图布局纯函数（spec §8）。
// 输入是 `kg_subgraph` 的 nodes/edges 原值；输出是确定性坐标，不依赖 DOM、不读全局状态。
// 两个视图共用同一份规整逻辑：三列（默认）与径向（聚焦）。

export interface KgRawNode {
  id: string
  type: string
  label: string
  entityId: string
  communityId?: number
}

export interface KgRawEdge {
  s: string
  t: string
  type: string
  rating: number | null
  weight: number | null
  derived: boolean
}

export interface KgLayoutNode extends KgRawNode {
  x: number
  y: number
  r: number
  ring: number
  center: boolean
  labelSide: 'left' | 'right' | 'bottom'
}

export interface KgLayoutResult {
  nodes: KgLayoutNode[]
  edges: KgRawEdge[]
  truncated: boolean
}

export interface LayoutOptions {
  width?: number
  height?: number
  depth?: number
  limit?: number
  minRating?: number
  centerId?: string
  /** 只保留这些实体类型；空数组/缺省表示全部。 */
  nodeTypes?: string[]
}

const TYPE_ORDER: Record<string, number> = { user: 0, movie: 1, genre: 2 }

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function asString(value: unknown): string {
  return typeof value === 'string' ? value : ''
}

function asNumber(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) ? value : null
}

function typeFromId(id: string): string {
  if (id.startsWith('u:')) return 'user'
  if (id.startsWith('g:')) return 'genre'
  return 'movie'
}

/** 规整节点：兼容 `node_id`/`id`，类型缺失时按前缀推断。 */
export function normalizeNodes(value: unknown): KgRawNode[] {
  if (!Array.isArray(value)) return []
  const out: KgRawNode[] = []
  for (const raw of value) {
    if (!isRecord(raw)) continue
    const id = asString(raw.node_id) || asString(raw.id)
    if (!id) continue
    const type = asString(raw.entity_type) || typeFromId(id)
    const label =
      asString(raw.label) ||
      asString(raw.title) ||
      asString(raw.entity_id) ||
      id.replace(/^[umg]:/, '')
    const entityId = asString(raw.entity_id) || id.replace(/^[umg]:/, '')
    const community = asNumber(raw.community_id)
    out.push({
      id,
      type,
      label,
      entityId,
      communityId: community ?? undefined,
    })
  }
  return out
}

/** 规整边：兼容 `source_node`/`source` 与 `target_node`/`target`。 */
export function normalizeEdges(value: unknown): KgRawEdge[] {
  if (!Array.isArray(value)) return []
  const out: KgRawEdge[] = []
  for (const raw of value) {
    if (!isRecord(raw)) continue
    const s = asString(raw.source_node) || asString(raw.source)
    const t = asString(raw.target_node) || asString(raw.target)
    if (!s || !t) continue
    out.push({
      s,
      t,
      type: asString(raw.type) || 'belongs',
      rating: asNumber(raw.rating),
      weight: asNumber(raw.weight),
      derived: raw.derived === true,
    })
  }
  return out
}

function filterNodes(
  rawNodes: unknown,
  nodeTypes: string[] | undefined,
): KgRawNode[] {
  const nodes = normalizeNodes(rawNodes)
  const allowed =
    nodeTypes && nodeTypes.length ? new Set(nodeTypes) : null
  return allowed ? nodes.filter((node) => allowed.has(node.type)) : nodes
}

function filterByRating(edges: KgRawEdge[], minRating: number): KgRawEdge[] {
  if (minRating <= 1) return edges
  return edges.filter(
    (edge) => edge.type !== 'rated' || (edge.rating ?? 0) >= minRating,
  )
}

function degreeOf(edges: KgRawEdge[], id: string): number {
  let n = 0
  for (const edge of edges) {
    if (edge.s === id || edge.t === id) n += 1
  }
  return n
}

function pickCenter(nodes: KgRawNode[], wanted?: string): string {
  if (wanted && nodes.some((node) => node.id === wanted)) return wanted
  const firstUser = nodes.find((node) => node.type === 'user')
  if (firstUser) return firstUser.id
  const firstMovie = nodes.find((node) => node.type === 'movie')
  return firstMovie?.id ?? nodes[0]?.id ?? ''
}

function emptyResult(): KgLayoutResult {
  return { nodes: [], edges: [], truncated: false }
}

/**
 * 三列布局：用户（左）→ 电影（中）→ 类型（右）。
 * - 电影按中心实体给出的评分降序；
 * - 用户/类型按所连电影在中间列的次序排序，减少交叉；
 * - 超过 `limit` 时保中心与电影，截断用户/类型。
 */
export function columnsLayout(
  rawNodes: unknown,
  rawEdges: unknown,
  options: LayoutOptions = {},
): KgLayoutResult {
  const height = options.height ?? 420
  const limit = Math.max(2, options.limit ?? 65)
  const depth = options.depth ?? 2
  const minRating = options.minRating ?? 1

  const allNodes = filterNodes(rawNodes, options.nodeTypes)
  if (allNodes.length === 0) return emptyResult()
  const allEdges = filterByRating(normalizeEdges(rawEdges), minRating)

  const centerId = pickCenter(allNodes, options.centerId)
  const center = allNodes.find((node) => node.id === centerId) ?? null

  const centerRating = new Map<string, number>()
  for (const edge of allEdges) {
    if (edge.s === centerId && edge.t.startsWith('m:')) {
      centerRating.set(edge.t, edge.rating ?? 0)
    }
    if (edge.t === centerId && edge.s.startsWith('m:')) {
      centerRating.set(edge.s, edge.rating ?? 0)
    }
  }

  let movies = allNodes.filter((node) => node.type === 'movie')
  if (center && center.type !== 'movie') {
    const neighbors = new Set<string>()
    for (const edge of allEdges) {
      if (edge.s === centerId) neighbors.add(edge.t)
      if (edge.t === centerId) neighbors.add(edge.s)
    }
    const restricted = movies.filter((node) => neighbors.has(node.id))
    if (restricted.length) movies = restricted
  }
  movies.sort((a, b) => {
    const diff = (centerRating.get(b.id) ?? 0) - (centerRating.get(a.id) ?? 0)
    return diff !== 0 ? diff : a.label.localeCompare(b.label)
  })

  const movieIndex = new Map(movies.map((node, index) => [node.id, index]))
  function anchorIndex(nodeId: string): number {
    let best = Number.MAX_SAFE_INTEGER
    for (const edge of allEdges) {
      if (edge.s !== nodeId && edge.t !== nodeId) continue
      const other = edge.s === nodeId ? edge.t : edge.s
      const index = movieIndex.get(other)
      if (index !== undefined && index < best) best = index
    }
    return best
  }

  let users =
    depth >= 2
      ? allNodes.filter(
          (node) => node.type === 'user' && node.id !== centerId,
        )
      : []
  let genres = depth >= 2 ? allNodes.filter((node) => node.type === 'genre') : []
  users = users.sort((a, b) => anchorIndex(a.id) - anchorIndex(b.id))
  genres = genres.sort((a, b) => anchorIndex(a.id) - anchorIndex(b.id))

  let truncated = false
  // 只有用户中心才占用户列；电影/类型中心已在自己的列里，避免重复节点。
  const centerInUserColumn = center?.type === 'user'
  const base = movies.length + (centerInUserColumn ? 1 : 0)
  if (base > limit) {
    movies = movies.slice(0, Math.max(0, limit - (centerInUserColumn ? 1 : 0)))
    users = []
    genres = []
    truncated = true
  } else if (base + users.length + genres.length > limit) {
    const room = Math.max(0, limit - base)
    const keepGenres = Math.min(genres.length, Math.ceil(room / 2))
    const keepUsers = Math.min(users.length, room - keepGenres)
    genres = genres.slice(0, keepGenres)
    users = users.slice(0, keepUsers)
    truncated = true
  }

  const userColumn = centerInUserColumn && center
    ? [center, ...users.filter((node) => node.id !== center.id)]
    : users
  const visible = [...userColumn, ...movies, ...genres]
  const visibleIds = new Set(visible.map((node) => node.id))
  let edges = allEdges.filter(
    (edge) => visibleIds.has(edge.s) && visibleIds.has(edge.t),
  )
  const connected = new Set<string>()
  if (center) connected.add(center.id)
  for (const edge of edges) {
    connected.add(edge.s)
    connected.add(edge.t)
  }
  const kept = visible.filter(
    (node) => node.id === centerId || connected.has(node.id),
  )
  const keptIds = new Set(kept.map((node) => node.id))
  edges = edges.filter((edge) => keptIds.has(edge.s) && keptIds.has(edge.t))

  const columns: Array<{ type: string; x: number; list: KgRawNode[] }> = [
    { type: 'user', x: 128, list: kept.filter((node) => node.type === 'user') },
    { type: 'movie', x: 400, list: kept.filter((node) => node.type === 'movie') },
    { type: 'genre', x: 664, list: kept.filter((node) => node.type === 'genre') },
  ]

  const top = 78
  const bottom = 30
  const nodes: KgLayoutNode[] = []
  for (const column of columns) {
    const n = column.list.length
    column.list.forEach((node, index) => {
      const y = n <= 1 ? top + (height - bottom - top) / 2
        : top + (index * (height - bottom - top)) / (n - 1)
      nodes.push({
        ...node,
        x: column.x,
        y,
        r: node.type === 'genre' ? 7 : 6,
        ring: 0,
        center: node.id === centerId,
        labelSide: node.type === 'user' ? 'left' : 'right',
      })
    })
  }

  return { nodes, edges, truncated }
}

/**
 * 径向布局：以 `centerId` 为圆心，1 跳 112px、2 跳 182px。
 * 1 跳按类型/名称排序，2 跳按所连 1 跳节点的角度排序。
 */
export function radialLayout(
  rawNodes: unknown,
  rawEdges: unknown,
  options: LayoutOptions = {},
): KgLayoutResult {
  const width = options.width ?? 780
  const height = options.height ?? 420
  const limit = Math.max(2, options.limit ?? 65)
  const depth = Math.min(2, Math.max(1, options.depth ?? 2))
  const minRating = options.minRating ?? 1

  const allNodes = filterNodes(rawNodes, options.nodeTypes)
  if (allNodes.length === 0) return emptyResult()
  const allEdges = filterByRating(normalizeEdges(rawEdges), minRating)
  const centerId = pickCenter(allNodes, options.centerId)
  // 径向必须真的以请求实体为中心；找不到时返回空图，交给视图报错。
  if (options.centerId && centerId !== options.centerId) return emptyResult()

  const adjacency = new Map<string, string[]>()
  for (const edge of allEdges) {
    const listS = adjacency.get(edge.s) ?? []
    listS.push(edge.t)
    adjacency.set(edge.s, listS)
    const listT = adjacency.get(edge.t) ?? []
    listT.push(edge.s)
    adjacency.set(edge.t, listT)
  }

  const dist = new Map<string, number>([[centerId, 0]])
  const queue: string[] = [centerId]
  while (queue.length) {
    const current = queue.shift() as string
    const currentDist = dist.get(current) ?? 0
    if (currentDist >= depth) continue
    for (const next of adjacency.get(current) ?? []) {
      if (!dist.has(next)) {
        dist.set(next, currentDist + 1)
        queue.push(next)
      }
    }
  }

  let ids = [...dist.keys()]
  let truncated = false
  if (ids.length > limit) {
    const ring1 = ids.filter((id) => dist.get(id) === 1)
    const ring2 = ids
      .filter((id) => dist.get(id) === 2)
      .sort((a, b) => degreeOf(allEdges, b) - degreeOf(allEdges, a))
    ids = [centerId, ...ring1, ...ring2.slice(0, Math.max(0, limit - 1 - ring1.length))]
    truncated = true
  }

  const byId = new Map(allNodes.map((node) => [node.id, node]))
  const ring1 = ids
    .filter((id) => dist.get(id) === 1)
    .sort((a, b) => {
      const na = byId.get(a)
      const nb = byId.get(b)
      const ta = TYPE_ORDER[na?.type ?? ''] ?? 9
      const tb = TYPE_ORDER[nb?.type ?? ''] ?? 9
      return ta !== tb ? ta - tb : (na?.label ?? a).localeCompare(nb?.label ?? b)
    })
  const ring2 = ids.filter((id) => dist.get(id) === 2)

  const cx = width / 2
  const cy = Math.round(height * 0.5)
  const angleOf = new Map<string, number>()
  const positions = new Map<string, { x: number; y: number }>()
  positions.set(centerId, { x: cx, y: cy })

  ring1.forEach((id, index) => {
    const angle = -Math.PI / 2 + (index / Math.max(1, ring1.length)) * Math.PI * 2
    angleOf.set(id, angle)
    positions.set(id, {
      x: cx + Math.cos(angle) * 112,
      y: cy + Math.sin(angle) * 112,
    })
  })

  function anchorAngle(id: string): number {
    let best = Number.MAX_SAFE_INTEGER
    for (const edge of allEdges) {
      const other = edge.s === id ? edge.t : edge.t === id ? edge.s : null
      if (!other) continue
      const angle = angleOf.get(other)
      if (angle !== undefined && angle < best) best = angle
    }
    return best
  }
  ring2.sort((a, b) => anchorAngle(a) - anchorAngle(b))
  ring2.forEach((id, index) => {
    const angle = -Math.PI / 2 + ((index + 0.5) / Math.max(1, ring2.length)) * Math.PI * 2
    positions.set(id, {
      x: cx + Math.cos(angle) * 182,
      y: cy + Math.sin(angle) * 182,
    })
  })

  const nodes: KgLayoutNode[] = []
  for (const id of ids) {
    const node = byId.get(id)
    const position = positions.get(id)
    if (!node || !position) continue
    nodes.push({
      ...node,
      x: position.x,
      y: position.y,
      r: id === centerId ? 10 : node.type === 'genre' ? 7 : 6,
      ring: dist.get(id) ?? 0,
      center: id === centerId,
      labelSide: id === centerId ? 'bottom' : 'right',
    })
  }

  const visibleIds = new Set(nodes.map((node) => node.id))
  const edges = allEdges.filter(
    (edge) => visibleIds.has(edge.s) && visibleIds.has(edge.t),
  )
  return { nodes, edges, truncated }
}
