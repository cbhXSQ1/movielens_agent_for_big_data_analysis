// FE-KG-5 · 结果板块：推荐 / 排序 / 社区 / 对照（spec §9）。
import { describe, it, expect } from 'vitest'
import { mount } from '@vue/test-utils'
import KgResultBlocks from '@/components/kg/KgResultBlocks.vue'

const BLOCKS = {
  recommendation: {
    result_id: 'rec-uc-1',
    kg_version: 'kg-1',
    user_id: '1',
    algorithm: 'user_cf',
    algorithm_version: 'user-cf-v1',
    projection_version: 'proj-um-v1',
    neighbors: [{ user_id: '2', similarity: 0.71, common_items: 42 }],
    items: [
      {
        rank: 1,
        movie_id: '1210',
        title: 'Star Wars: Episode VI',
        genres: ['Action', 'Adventure'],
        predicted_rating: 4.62,
        baseline: 4.1,
        evidence: {
          paths: [
            {
              path_id: 'p1',
              nodes: [
                { node_id: 'u:1', label: '用户 1' },
                { node_id: 'm:260', label: 'Star Wars IV' },
                { node_id: 'm:1210', label: 'Star Wars VI' },
              ],
              edges: [{ type: 'rated', rating: 5 }],
              note: '邻居给候选电影打 5 分',
            },
          ],
        },
      },
      {
        rank: 2,
        movie_id: '1196',
        title: 'Empire Strikes Back',
        genres: ['Action'],
        predicted_rating: 4.48,
        baseline: 4.05,
        evidence: { paths: [] },
      },
    ],
  },
  link_analysis: {
    result_id: 'lk-pg-1',
    kg_version: 'kg-1',
    algorithm: 'pagerank',
    algorithm_version: 'pagerank-v1',
    ranking: [
      {
        rank: 1,
        movie_id: '260',
        title: 'Star Wars: Episode IV',
        score: 0.004787,
        score_permille: 4.787,
        high_count: 2812,
      },
    ],
    convergence: { iterations: 166, residual: 9.14e-13 },
    score_meaning: '电影节点的相对质量份额',
  },
  graph_mining: {
    result_id: 'cm-lv-1',
    kg_version: 'kg-1',
    algorithm: 'louvain',
    algorithm_version: 'louvain-v1',
    communities: [
      {
        community_id: 0,
        size: 2300,
        label: '动作/科幻偏好',
        top_genres: ['Action', 'Sci-Fi'],
        representative_movies: [{ movie_id: '260', title: 'Star Wars IV' }],
        genre_entropy: 0.31,
      },
    ],
    metrics: { modularity: 0.41 },
    stats: { community_count: 1, unassigned_movies: 173, size_max: 2300 },
    subgraph: {
      nodes: [
        { node_id: 'm:260', community_id: 0 },
        { node_id: 'm:1210', community_id: 1 },
      ],
      edges: [{ source_node: 'm:260', target_node: 'm:1210', weight: 0.42 }],
    },
  },
  comparison: {
    kg_version: 'kg-1',
    derived_from: ['rec-ct-1', 'rec-uc-1'],
    algorithms: [
      {
        result_id: 'rec-ct-1',
        algorithm: 'content_tfidf',
        algorithm_version: 'content-tfidf-v1',
        params: { top_k: 10 },
      },
      {
        result_id: 'rec-uc-1',
        algorithm: 'user_cf',
        algorithm_version: 'user-cf-v1',
      },
    ],
    top_k_overlap: 1,
    nmi: null,
    ari: null,
    metric_deltas: {
      ndcg_at_k: { left: 0.412, right: 0.402, delta: 0.01 },
    },
    resource_deltas: {
      run_seconds: { left: 0.8, right: 0.9, delta: -0.1 },
    },
    note: '同一图谱、同一投影、同一候选集',
    versions_match: true,
  },
}

function mountBlocks(blocks: Record<string, unknown> | null, kgVersion?: string) {
  return mount(KgResultBlocks, { props: { blocks, kgVersion } })
}

describe('KgResultBlocks · 分派与四张卡', () => {
  it('按板块键渲染四张卡', () => {
    const wrapper = mountBlocks(BLOCKS)
    expect(wrapper.find('[data-testid="kg-recommendation-card"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="kg-ranking-card"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="kg-community-card"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="kg-comparison-card"]').exists()).toBe(true)
  })

  it('未知板块不影响渲染', () => {
    const wrapper = mountBlocks({ ...BLOCKS, unknown_block: { a: 1 } })
    expect(wrapper.find('[data-testid="kg-result-blocks"]').exists()).toBe(true)
  })

  it('没有板块时整块不渲染', () => {
    const wrapper = mountBlocks({})
    expect(wrapper.find('[data-testid="kg-result-blocks"]').exists()).toBe(false)
  })
})

describe('推荐卡 · 证据路径', () => {
  it('点行发出证据事件（电影）', async () => {
    const wrapper = mountBlocks(BLOCKS)
    await wrapper.find('[data-testid="kg-rec-row"]').trigger('click')
    const emitted = wrapper.emitted('evidence')
    expect(emitted?.[0]?.[0]).toMatchObject({
      entityType: 'movie',
      entityId: '1210',
      label: 'Star Wars: Episode VI',
    })
  })

  it('展开证据后显示节点链、边与备注', async () => {
    const wrapper = mountBlocks(BLOCKS)
    await wrapper.find('[data-testid="kg-rec-toggle-1210"]').trigger('click')

    const cell = wrapper.find('[data-testid="kg-rec-evidence"]')
    expect(cell.exists()).toBe(true)
    expect(cell.text()).toContain('用户 1 → Star Wars IV → Star Wars VI')
    expect(cell.text()).toContain('rated 5★')
    expect(cell.text()).toContain('邻居给候选电影打 5 分')
  })

  it('证据为空时给出说明而不是空白', async () => {
    const wrapper = mountBlocks(BLOCKS)
    await wrapper.find('[data-testid="kg-rec-toggle-1196"]').trigger('click')
    expect(wrapper.find('[data-testid="kg-rec-evidence"]').text()).toContain(
      '未提供证据路径',
    )
  })

  it('「在图谱中查看」发出聚焦事件', async () => {
    const wrapper = mountBlocks(BLOCKS)
    await wrapper.find('[data-testid="kg-rec-toggle-1210"]').trigger('click')
    await wrapper.find('[data-testid="kg-rec-evidence"] .kg-link').trigger('click')
    const focused = wrapper.emitted('focus')
    expect(focused?.[0]?.[0]).toMatchObject({
      entityType: 'movie',
      entityId: '1210',
    })
  })
})

describe('排序卡 · 社区卡 · 对照卡', () => {
  it('排序行显示份额、千分比与高分人数', () => {
    const wrapper = mountBlocks(BLOCKS)
    const card = wrapper.find('[data-testid="kg-ranking-card"]')
    expect(card.text()).toContain('0.004787')
    expect(card.text()).toContain('4.787')
    expect(card.text()).toContain('2,812')
    expect(card.text()).toContain('166')
  })

  it('社区卡画出代表性子图并可点开电影', async () => {
    const wrapper = mountBlocks(BLOCKS)
    const mini = wrapper.find('[data-testid="kg-community-subgraph"]')
    expect(mini.exists()).toBe(true)
    expect(mini.findAll('circle')).toHaveLength(2)
    await mini.find('.kg-mini-node').trigger('click')
    const emitted = wrapper.emitted('evidence')
    expect(emitted?.[0]?.[0]).toMatchObject({ entityType: 'movie', entityId: '260' })
  })

  it('对照卡显示两算法、参数与差值', () => {
    const wrapper = mountBlocks(BLOCKS)
    const card = wrapper.find('[data-testid="kg-comparison-card"]')
    expect(card.findAll('[data-testid="kg-cmp-algorithm"]')).toHaveLength(2)
    expect(card.text()).toContain('content_tfidf')
    expect(card.text()).toContain('top_k=10')
    expect(card.text()).toContain('+0.0100')
    expect(card.text()).toContain('-0.100')
  })

  it('缺一条算法时不渲染对照卡', () => {
    const blocks = {
      ...BLOCKS,
      comparison: { ...BLOCKS.comparison, algorithms: [BLOCKS.comparison.algorithms[0]] },
    }
    const wrapper = mountBlocks(blocks)
    expect(wrapper.find('[data-testid="kg-comparison-card"]').exists()).toBe(false)
  })

  it('结果版本与当前版本不一致时标注“来自其他版本”', () => {
    const wrapper = mountBlocks(BLOCKS, 'kg-2')
    expect(wrapper.find('[data-testid="kg-version-other"]').exists()).toBe(true)
  })

  it('版本一致时不出现跨版本提示', () => {
    const wrapper = mountBlocks(BLOCKS, 'kg-1')
    expect(wrapper.find('[data-testid="kg-version-other"]').exists()).toBe(false)
  })

  it('nmi/ari 为 null 时不渲染对应指标行', () => {
    const wrapper = mountBlocks(BLOCKS)
    const card = wrapper.find('[data-testid="kg-comparison-card"]')
    expect(card.text()).not.toContain('NMI')
    expect(card.text()).not.toContain('ARI')
  })

  it('内嵌版本列表可点击并发出切换事件', async () => {
    const wrapper = mountBlocks({
      kg_versions: [{ kg_version: 'kg-1', ready: true, status: 'succeeded' }],
    })
    await wrapper.find('[data-testid="kg-inline-version-kg-1"]').trigger('click')
    expect(wrapper.emitted('select-version')?.[0]).toEqual(['kg-1'])
  })

  it('kg_status / kg_versions / kg_evidence 板块可渲染', () => {
    const wrapper = mountBlocks({
      kg_status: {
        kg_version: 'kg-1',
        ready: true,
        counts: { users: 10, movies: 5, genres: 3, rated_edges: 40 },
      },
      kg_versions: [{ kg_version: 'kg-1', ready: true, status: 'succeeded' }],
      kg_evidence: {
        entity: { entity_type: 'movie', node_id: 'm:260' },
        edges: [{ type: 'belongs' }],
      },
    })
    expect(wrapper.find('[data-testid="kg-inline-status"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="kg-inline-versions"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="kg-inline-evidence"]').exists()).toBe(true)
  })
})
