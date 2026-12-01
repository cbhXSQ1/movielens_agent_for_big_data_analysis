// FE-KG-3 · 知识图谱的展示格式化（纯函数，无副作用）。
// 原则：只做「原值 → 文本」，不排序、不重算、不补零；缺失一律返回 '—'。

export function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

export function asRecord(value: unknown): Record<string, unknown> | null {
  return isRecord(value) ? value : null
}

export function asArray(value: unknown): unknown[] {
  return Array.isArray(value) ? value : []
}

export function textOf(value: unknown, fallback = '—'): string {
  if (typeof value === 'string') return value === '' ? fallback : value
  if (typeof value === 'number' && Number.isFinite(value)) return String(value)
  if (typeof value === 'boolean') return value ? '是' : '否'
  return fallback
}

export function numberOf(value: unknown): number | null {
  if (typeof value === 'number' && Number.isFinite(value)) return value
  if (typeof value === 'string' && value.trim() !== '') {
    const parsed = Number(value)
    return Number.isFinite(parsed) ? parsed : null
  }
  return null
}

/** 整数千分位；缺失为 '—'。 */
export function intText(value: unknown): string {
  const n = numberOf(value)
  return n === null ? '—' : n.toLocaleString('en-US')
}

/** 固定小数位；缺失为 '—'。 */
export function fixed(value: unknown, digits = 3): string {
  const n = numberOf(value)
  return n === null ? '—' : n.toFixed(digits)
}

/** 0~1 比率按百分比展示（spec §9 渲染纪律）。 */
export function percent(value: unknown, digits = 1): string {
  const n = numberOf(value)
  return n === null ? '—' : `${(n * 100).toFixed(digits)}%`
}

/** 差值带符号；0 显示 0.000。 */
export function deltaText(value: unknown, digits = 3): string {
  const n = numberOf(value)
  if (n === null) return '—'
  if (n === 0) return (0).toFixed(digits)
  return `${n > 0 ? '+' : ''}${n.toFixed(digits)}`
}

/** 超长文本按字符截断（不切宽字符）。 */
export function truncate(value: string, max: number): string {
  if (value.length <= max) return value
  return `${value.slice(0, max)}…`
}

/** 推荐证据路径的节点链：`u:1 → m:260 → u:2 → m:1210`。 */
export function pathChain(nodes: unknown): string {
  return asArray(nodes)
    .map((node) => {
      if (!isRecord(node)) return ''
      return textOf(node.label ?? node.node_id ?? node.entity_id, '')
    })
    .filter(Boolean)
    .join(' → ')
}

/** 推荐证据路径的边摘要：`rated 5★` / `belongs`。 */
export function edgeSummary(edge: unknown): string {
  if (!isRecord(edge)) return ''
  const type = textOf(edge.type, '')
  const rating = numberOf(edge.rating)
  if (rating !== null) {
    const high = edge.is_high === true ? '（高分）' : ''
    return `${type} ${rating}★${high}`
  }
  const weight = numberOf(edge.weight)
  return weight !== null ? `${type} ${weight}` : type
}
