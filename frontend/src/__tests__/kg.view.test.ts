// FE-KG-9 · 知识图谱页：状态、空态、结果渲染与证据抽屉（spec §7.2 / §10）。
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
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

const endpoints = vi.hoisted(() => ({
  listTasks: vi.fn(),
  getTaskResult: vi.fn(),
}))
vi.mock('@/api/endpoints', () => endpoints)

import KgView from '@/views/tabs/KgView.vue'
import { ApiError } from '@/api/http'
import { useConnectionStore } from '@/stores/connection'
import { useConversationsStore } from '@/stores/conversations'
import { useTasksStore } from '@/stores/tasks'
import { useUiStore } from '@/stores/ui'
import type { ResultPayload, TaskView } from '@/api/types'

const VERSION = 'kg-20261201-120000-a1b2'

const TASK: TaskView = {
  agent_task_id: 't1',
  hadoop_task_id: 'h1',
  name: '推荐',
  summary: '',
  status: 'succeeded',
  status_cn: '成功',
  stage: 'done',
  progress_percent: 100,
  estimated_seconds: null,
  updated_at: 1,
}

const PAYLOAD: ResultPayload = {
  ok: true,
  task: TASK,
  blocks: {
    recommendation: {
      result_id: 'rec-1',
      user_id: '1',
      algorithm: 'user_cf',
      algorithm_version: 'user-cf-v1',
      items: [
        {
          rank: 1,
          movie_id: '1210',
          title: 'Star Wars VI',
          genres: ['Action'],
          predicted_rating: 4.62,
          evidence: { paths: [] },
        },
      ],
    },
    kg_subgraph: {
      nodes: [
        { node_id: 'u:1', entity_type: 'user', label: '用户 1' },
        { node_id: 'm:1210', entity_type: 'movie', label: 'Star Wars VI' },
      ],
      edges: [{ source_node: 'u:1', target_node: 'm:1210', type: 'rated', rating: 5 }],
      stats: { node_count: 2, edge_count: 1 },
    },
  },
}

function mountView(connected = true) {
  const pinia = createPinia()
  setActivePinia(pinia)
  if (connected) useConnectionStore().markStreamOpen()
  return mount(KgView, { global: { plugins: [pinia] } })
}

beforeEach(() => {
  for (const fn of Object.values(api)) fn.mockReset()
  endpoints.listTasks.mockReset().mockResolvedValue({
    ok: true,
    conversation_id: 'c1',
    tasks: [],
  })
  endpoints.getTaskResult.mockReset()
  localStorage.clear()
  api.listKgVersions.mockResolvedValue({
    ok: true,
    versions: [
      {
        kg_version: VERSION,
        data_version: 'ml1m-clean-v1',
        status: 'succeeded',
        ready: true,
        created_at: '2026-12-01 12:00:00',
      },
    ],
    latest_ready: VERSION,
  })
  api.getKgStatus.mockResolvedValue({
    ok: true,
    kg_status: {
      kg_version: VERSION,
      ready: true,
      counts: { users: 6038, movies: 3695, genres: 18, rated_edges: 972815 },
      coverage: { users_with_ratings: 6038, users_total: 6040 },
      validation: {
        status: 'passed',
        checks: [{ name: 'entity_unique', status: 'passed' }],
        failed_checks: [],
      },
    },
  })
  api.getKgEvidence.mockResolvedValue({
    ok: true,
    kg_evidence: {
      entity: {
        entity_type: 'movie',
        entity_id: '1210',
        node_id: 'm:1210',
        attributes: { year: 1983 },
      },
      edges: [],
    },
  })
})

afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

describe('KgView · 状态与空态', () => {
  it('连接后加载版本与状态卡，显示真实计数', async () => {
    const wrapper = mountView()
    await flushPromises()

    expect(wrapper.find('[data-testid="kg-status-card"]').exists()).toBe(true)
    const text = wrapper.text()
    expect(text).toContain('6,038')
    expect(text).toContain('3,695')
    expect(text).toContain('972,815')
    expect(text).toContain(VERSION)
  })

  it('没有分析结果时显示对话示例，不造结果卡', async () => {
    const wrapper = mountView()
    await flushPromises()
    expect(wrapper.find('[data-testid="kg-view-empty-results"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="kg-result-blocks"]').exists()).toBe(false)
  })

  it('未连接时不发请求并显示离线提示与设置入口', async () => {
    const wrapper = mountView(false)
    await flushPromises()
    expect(wrapper.find('[data-testid="kg-view-offline"]').exists()).toBe(true)
    expect(api.listKgVersions).not.toHaveBeenCalled()

    await wrapper.find('[data-testid="kg-view-open-settings"]').trigger('click')
    expect(useUiStore().settingsOpen).toBe(true)
  })

  it('GRAPH_NOT_READY 显示空态，可跳到左栏图谱段', async () => {
    api.getKgStatus.mockRejectedValue(
      new ApiError('GRAPH_NOT_READY', '当前没有可用的知识图谱'),
    )
    const wrapper = mountView()
    await flushPromises()

    expect(wrapper.find('[data-testid="kg-status-empty"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="kg-status-error"]').exists()).toBe(false)

    await wrapper.find('[data-testid="kg-status-build"]').trigger('click')
    expect(useUiStore().resourcesSegment).toBe('kg')
  })

  it('状态拉取失败时状态卡显示错误', async () => {
    api.getKgStatus.mockRejectedValue(new Error('状态失败'))
    const wrapper = mountView()
    await flushPromises()
    expect(wrapper.find('[data-testid="kg-status-error"]').text()).toBe('状态失败')
  })
})

describe('KgView · 结果与证据', () => {
  it('当前结果含推荐与子图时渲染对应板块', async () => {
    const wrapper = mountView()
    await flushPromises()
    useTasksStore().applyResultPayload(PAYLOAD)
    await flushPromises()

    expect(wrapper.find('[data-testid="kg-recommendation-card"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="kg-subgraph-view"]').exists()).toBe(true)
  })

  it('打开对话时自动回放最新图谱分析结果', async () => {
    const analysisTask: TaskView = {
      ...TASK,
      agent_task_id: 'LT-0005',
      name: '图谱分析结果',
      summary: 'Louvain 社区',
    }
    endpoints.listTasks.mockResolvedValue({
      ok: true,
      conversation_id: 'c1',
      tasks: [analysisTask],
    })
    endpoints.getTaskResult.mockResolvedValue({ ...PAYLOAD, task: analysisTask })

    const wrapper = mountView()
    useConversationsStore().currentId = 'c1'
    await flushPromises()

    expect(endpoints.listTasks).toHaveBeenCalledWith('c1')
    expect(endpoints.getTaskResult).toHaveBeenCalledWith('c1', 'LT-0005')
    expect(wrapper.find('[data-testid="kg-analysis-picker"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="kg-recommendation-card"]').exists()).toBe(true)
  })

  it('同步 KG 结果没有 agent_task_id 时仍渲染（走 latestResult）', async () => {
    const wrapper = mountView()
    await flushPromises()
    useTasksStore().applyResultPayload({
      ...PAYLOAD,
      task: { ...TASK, agent_task_id: '' },
    })
    await flushPromises()

    expect(wrapper.find('[data-testid="kg-recommendation-card"]').exists()).toBe(true)
  })

  it('点推荐行打开证据抽屉并加载实体证据', async () => {
    const wrapper = mountView()
    await flushPromises()
    useTasksStore().applyResultPayload(PAYLOAD)
    await flushPromises()

    await wrapper.find('[data-testid="kg-rec-row"]').trigger('click')
    await flushPromises()

    expect(api.getKgEvidence).toHaveBeenCalledWith(
      expect.objectContaining({ entityType: 'movie', entityId: '1210' }),
    )
    expect(wrapper.find('[data-testid="kg-evidence-drawer"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="kg-evidence-title"]').text()).toBe('Star Wars VI')
  })
})
