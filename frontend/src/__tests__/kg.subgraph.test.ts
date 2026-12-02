// FE-KG-6/7 · 子图双视图：三列、聚焦、返回、空态（spec §8）。
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

const api = vi.hoisted(() => ({
  listKgVersions: vi.fn(),
  getKgStatus: vi.fn(),
  getKgEvidence: vi.fn(),
  getKgSubgraph: vi.fn(),
  buildKnowledgeGraph: vi.fn(),
}))
vi.mock('@/api/kg', () => api)

import KgSubgraphView from '@/components/kg/KgSubgraphView.vue'
import { useConnectionStore } from '@/stores/connection'

const SG = {
  nodes: [
    { node_id: 'u:1', entity_type: 'user', label: '用户 1' },
    { node_id: 'm:260', entity_type: 'movie', label: 'Star Wars IV' },
    { node_id: 'm:1210', entity_type: 'movie', label: 'Star Wars VI' },
    { node_id: 'g:Action', entity_type: 'genre', label: 'Action' },
  ],
  edges: [
    { source_node: 'u:1', target_node: 'm:260', type: 'rated', rating: 5 },
    { source_node: 'u:1', target_node: 'm:1210', type: 'rated', rating: 3 },
    { source_node: 'm:260', target_node: 'g:Action', type: 'belongs' },
  ],
  stats: { node_count: 4, edge_count: 3 },
}

function mountView(data: unknown = SG, kgVersion?: string) {
  const pinia = createPinia()
  setActivePinia(pinia)
  return mount(KgSubgraphView, {
    props: { data, kgVersion },
    global: { plugins: [pinia] },
  })
}

beforeEach(() => {
  for (const fn of Object.values(api)) fn.mockReset()
  api.getKgSubgraph.mockResolvedValue({ ok: true, kg_subgraph: SG })
})

describe('KgSubgraphView · 三列与交互', () => {
  it('渲染节点、边与统计', () => {
    const wrapper = mountView()
    expect(wrapper.findAll('.kg-node')).toHaveLength(4)
    expect(wrapper.find('[data-testid="kg-subgraph-stat"]').text()).toBe('4 节点 / 3 边')
  })

  it('每类数字下限随重算透传', async () => {
    const wrapper = mountView(SG, 'kg-1')
    await wrapper.find('[data-testid="kg-min-users"]').setValue(2)
    await wrapper.find('[data-testid="kg-min-movies"]').setValue(3)
    await wrapper.find('[data-testid="kg-min-genres"]').setValue(1)
    await wrapper.find('[data-testid="kg-recalc"]').trigger('click')
    await flushPromises()

    expect(api.getKgSubgraph).toHaveBeenCalledWith(
      expect.objectContaining({
        kgVersion: 'kg-1',
        minUsers: 2,
        minMovies: 3,
        minGenres: 1,
      }),
    )
  })

  it('有版本且已连接时自动拉默认子图', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    useConnectionStore().markStreamOpen()
    const wrapper = mount(KgSubgraphView, {
      props: { data: null, kgVersion: 'kg-1' },
      global: { plugins: [pinia] },
    })
    await flushPromises()

    expect(api.getKgSubgraph).toHaveBeenCalledWith(
      expect.objectContaining({ kgVersion: 'kg-1' }),
    )
    expect(wrapper.findAll('.kg-node')).toHaveLength(4)
  })

  it('节点可聚焦并用 Enter/Space 查看证据', async () => {
    const wrapper = mountView()
    const node = wrapper.findAll('.kg-node')[0]
    expect(node.attributes('role')).toBe('button')
    expect(node.attributes('tabindex')).toBe('0')

    await node.trigger('keydown', { key: 'Enter' })
    expect(wrapper.emitted('evidence')?.[0]?.[0]).toMatchObject({
      entityType: 'user',
      entityId: '1',
    })

    await node.trigger('keydown', { key: ' ' })
    expect(wrapper.emitted('evidence')).toHaveLength(2)
  })

  it('单击节点在 220ms 后发出证据事件', async () => {
    const wrapper = mountView()
    await wrapper.findAll('.kg-node')[0].trigger('click')
    expect(wrapper.emitted('evidence')).toBeUndefined()
    await new Promise((resolve) => setTimeout(resolve, 230))
    expect(wrapper.emitted('evidence')?.[0]?.[0]).toMatchObject({
      entityType: 'user',
      entityId: '1',
    })
  })

  it('双击节点进入径向聚焦并显示返回面包屑', async () => {
    const wrapper = mountView()
    await wrapper.findAll('.kg-node')[1].trigger('dblclick')
    await flushPromises()

    expect(api.getKgSubgraph).toHaveBeenCalled()
    expect(wrapper.find('[data-testid="kg-subgraph-crumb"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="kg-subgraph-crumb"]').text()).toContain('Star Wars IV')
  })

  it('点面包屑返回三列', async () => {
    const wrapper = mountView()
    await wrapper.findAll('.kg-node')[1].trigger('dblclick')
    await flushPromises()
    await wrapper.find('[data-testid="kg-subgraph-back"]').trigger('click')

    expect(wrapper.find('[data-testid="kg-subgraph-crumb"]').exists()).toBe(false)
  })

  it('聚焦后返回三列恢复原图，不需要重新请求', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    useConnectionStore().markStreamOpen()
    const wrapper = mount(KgSubgraphView, {
      props: { data: null, kgVersion: 'kg-1' },
      global: { plugins: [pinia] },
    })
    await flushPromises()
    expect(wrapper.findAll('.kg-node')).toHaveLength(4)

    await wrapper.findAll('.kg-node')[1].trigger('dblclick')
    await flushPromises()
    expect(wrapper.find('[data-testid="kg-subgraph-crumb"]').exists()).toBe(true)
    const callsAfterFocus = api.getKgSubgraph.mock.calls.length

    await wrapper.find('[data-testid="kg-subgraph-back"]').trigger('click')
    await flushPromises()

    expect(wrapper.findAll('.kg-node')).toHaveLength(4)
    expect(api.getKgSubgraph.mock.calls.length).toBe(callsAfterFocus)
  })

  it('空白子图显示空态', () => {
    const wrapper = mountView({ nodes: [], edges: [] })
    expect(wrapper.find('[data-testid="kg-subgraph-empty"]').exists()).toBe(true)
  })

  it('深度切到 1 时隐藏类型列', async () => {
    const wrapper = mountView()
    await wrapper.find('[data-testid="kg-depth"]').setValue(1)
    expect(wrapper.find('[data-testid="kg-column-genre"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="kg-column-movie"]').exists()).toBe(true)
  })

  it('取消“类型”后隐藏类型列与类型节点', async () => {
    const wrapper = mountView()
    await wrapper.find('[data-testid="kg-type-genre"]').setValue(false)

    expect(wrapper.find('[data-testid="kg-column-genre"]').exists()).toBe(false)
    expect(
      wrapper.findAll('.kg-node').some((node) => node.text().includes('Action')),
    ).toBe(false)
  })

  it('统计显示当前视图数量，截断标记仍按远端 stats', () => {
    const wrapper = mountView({
      ...SG,
      stats: { node_count: 65, edge_count: 120, truncated: true },
    })
    expect(wrapper.find('[data-testid="kg-subgraph-stat"]').text()).toBe('4 节点 / 3 边')
    expect(wrapper.find('[data-testid="kg-subgraph-truncated"]').exists()).toBe(true)
  })

  it('切换 kgVersion 时退出聚焦并清掉覆盖数据', async () => {
    const wrapper = mountView()
    await wrapper.findAll('.kg-node')[1].trigger('dblclick')
    await flushPromises()
    expect(wrapper.find('[data-testid="kg-subgraph-crumb"]').exists()).toBe(true)

    await wrapper.setProps({ kgVersion: 'kg-2' })
    expect(wrapper.find('[data-testid="kg-subgraph-crumb"]').exists()).toBe(false)
  })

  it('径向双击中心或空白都返回三列', async () => {
    const wrapper = mountView()
    await wrapper.findAll('.kg-node')[1].trigger('dblclick')
    await flushPromises()

    const center = wrapper
      .findAll('.kg-node')
      .find((node) =>
        node.findAll('circle').some((circle) => circle.attributes('r') === '10'),
      )
    expect(center).toBeTruthy()
    await center?.trigger('dblclick')
    expect(wrapper.find('[data-testid="kg-subgraph-crumb"]').exists()).toBe(false)

    await wrapper.findAll('.kg-node')[1].trigger('dblclick')
    await flushPromises()
    await wrapper.find('svg').trigger('dblclick')
    expect(wrapper.find('[data-testid="kg-subgraph-crumb"]').exists()).toBe(false)
  })
})

describe('KgSubgraphView · 聚焦查询失败', () => {
  it('远端失败时保留错误提示，不伪造节点', async () => {
    api.getKgSubgraph.mockResolvedValue(null)
    const wrapper = mountView()
    await wrapper.findAll('.kg-node')[1].trigger('dblclick')
    await flushPromises()
    expect(wrapper.find('[data-testid="kg-subgraph-error"]').exists()).toBe(true)
  })
})
