// FE-KG-4 · 子图布局纯函数：三列与径向（spec §8.2 / §8.3）。
import { describe, it, expect } from 'vitest'
import { columnsLayout, radialLayout } from '@/components/kg/kgLayout'

const NODES = [
  { node_id: 'u:1', entity_type: 'user', label: '用户 1' },
  { node_id: 'u:2', entity_type: 'user', label: '用户 2' },
  { node_id: 'm:260', entity_type: 'movie', label: 'Star Wars' },
  { node_id: 'm:1210', entity_type: 'movie', label: 'Return of the Jedi' },
  { node_id: 'g:Action', entity_type: 'genre', label: 'Action' },
]

const EDGES = [
  { source_node: 'u:1', target_node: 'm:260', type: 'rated', rating: 5 },
  { source_node: 'u:1', target_node: 'm:1210', type: 'rated', rating: 3 },
  { source_node: 'u:2', target_node: 'm:260', type: 'rated', rating: 4 },
  { source_node: 'm:260', target_node: 'g:Action', type: 'belongs' },
  { source_node: 'm:1210', target_node: 'g:Action', type: 'belongs' },
]

describe('columnsLayout · 三列', () => {
  it('用户 / 电影 / 类型各自一列，中心用户标记正确', () => {
    const out = columnsLayout(NODES, EDGES, { centerId: 'u:1' })
    const center = out.nodes.find((n) => n.id === 'u:1')
    expect(center).toMatchObject({ x: 128, center: true, labelSide: 'left' })
    expect(out.nodes.find((n) => n.id === 'm:260')).toMatchObject({ x: 400, labelSide: 'right' })
    expect(out.nodes.find((n) => n.id === 'g:Action')).toMatchObject({ x: 664 })
  })

  it('电影按中心评分降序', () => {
    const out = columnsLayout(NODES, EDGES, { centerId: 'u:1' })
    const movies = out.nodes.filter((n) => n.type === 'movie').map((n) => n.id)
    expect(movies).toEqual(['m:260', 'm:1210'])
  })

  it('nodeTypes 过滤掉未选中的实体类型', () => {
    const out = columnsLayout(NODES, EDGES, {
      centerId: 'u:1',
      nodeTypes: ['user', 'movie'],
    })
    expect(out.nodes.some((n) => n.type === 'genre')).toBe(false)
    expect(out.nodes.some((n) => n.type === 'movie')).toBe(true)
  })

  it('节点上限截断用户与类型，并标记 truncated', () => {
    const out = columnsLayout(NODES, EDGES, { centerId: 'u:1', limit: 3 })
    expect(out.truncated).toBe(true)
    expect(out.nodes.some((n) => n.type === 'genre')).toBe(false)
    expect(out.nodes.find((n) => n.id === 'u:1')).toBeTruthy()
  })

  it('相同输入两次结果完全一致', () => {
    const a = columnsLayout(NODES, EDGES, { centerId: 'u:1' })
    const b = columnsLayout(NODES, EDGES, { centerId: 'u:1' })
    expect(JSON.stringify(a)).toBe(JSON.stringify(b))
  })
})

describe('radialLayout · 径向', () => {
  it('中心在画布中心，1 跳节点落在 112px 环上', () => {
    const out = radialLayout(NODES, EDGES, { centerId: 'u:1' })
    const center = out.nodes.find((n) => n.id === 'u:1')
    expect(center).toMatchObject({ x: 390, y: 210, center: true })
    const movie = out.nodes.find((n) => n.id === 'm:260')
    const distance = Math.hypot((movie?.x ?? 0) - 390, (movie?.y ?? 0) - 210)
    expect(Math.round(distance)).toBe(112)
  })

  it('深度 1 不包含 2 跳节点', () => {
    const out = radialLayout(NODES, EDGES, { centerId: 'u:1', depth: 1 })
    expect(out.nodes.map((n) => n.id)).not.toContain('g:Action')
    expect(out.nodes.map((n) => n.id)).not.toContain('u:2')
  })

  it('节点上限截断时保中心', () => {
    const out = radialLayout(NODES, EDGES, { centerId: 'u:1', limit: 3 })
    expect(out.truncated).toBe(true)
    expect(out.nodes.find((n) => n.id === 'u:1')).toBeTruthy()
  })

  it('节点类型过滤同样作用于径向', () => {
    const out = radialLayout(NODES, EDGES, {
      centerId: 'u:1',
      nodeTypes: ['user', 'movie'],
    })
    expect(out.nodes.some((n) => n.type === 'genre')).toBe(false)
  })
})
