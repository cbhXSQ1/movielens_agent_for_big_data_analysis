// 迭代三 · 图谱 store（spec §5）：版本/状态/构图轮询/证据与子图缓存。
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'

const api = vi.hoisted(() => ({
  listKgVersions: vi.fn(),
  getKgStatus: vi.fn(),
  getKgEvidence: vi.fn(),
  getKgSubgraph: vi.fn(),
  buildKnowledgeGraph: vi.fn(),
}))

vi.mock('@/api/kg', () => api)

import { ApiError } from '@/api/http'
import {
  KG_POLL_INTERVAL_MS,
  KG_POLL_MAX_ATTEMPTS,
  KG_SELECTED_STORAGE_KEY,
  useKgStore,
} from '@/stores/kg'

function version(id: string, ready = true) {
  return {
    kg_version: id,
    data_version: 'ml1m-clean-v1',
    status: ready ? 'succeeded' : 'failed',
    ready,
    created_at: '2026-12-01 12:00:00',
  }
}

beforeEach(() => {
  setActivePinia(createPinia())
  for (const fn of Object.values(api)) fn.mockReset()
  localStorage.clear()
  vi.useFakeTimers()
})

afterEach(() => {
  vi.useRealTimers()
})

describe('FE-KG-2 · 图谱 store', () => {
  it('loadVersions 取最新就绪版本并持久化 selected', async () => {
    api.listKgVersions.mockResolvedValue({
      ok: true,
      versions: [version('kg-2'), version('kg-1')],
      latest_ready: 'kg-2',
    })
    const store = useKgStore()

    await store.loadVersions()

    expect(store.versions).toHaveLength(2)
    expect(store.latestReady).toBe('kg-2')
    expect(store.selected).toBe('kg-2')
    expect(localStorage.getItem(KG_SELECTED_STORAGE_KEY)).toBe('kg-2')
    expect(store.errors.versions).toBeNull()
    expect(store.loading.versions).toBe(false)
  })

  it('已有合法 selected 时不被 latest_ready 覆盖', async () => {
    localStorage.setItem(KG_SELECTED_STORAGE_KEY, 'kg-1')
    api.listKgVersions.mockResolvedValue({
      ok: true,
      versions: [version('kg-2'), version('kg-1')],
      latest_ready: 'kg-2',
    })
    const store = useKgStore()

    await store.loadVersions()

    expect(store.selected).toBe('kg-1')
  })

  it('selectVersion 持久化并拉取该版本状态', async () => {
    api.getKgStatus.mockResolvedValue({
      ok: true,
      kg_status: { kg_version: 'kg-2', ready: true },
      status: 'succeeded',
      stage: 'done',
      progress_percent: 100,
      artifacts: [{ id: 'a', title: '清单', kind: 'json', role: 'manifest', path: 'manifest.json', size: 1 }],
    })
    const store = useKgStore()

    await store.selectVersion('kg-2')

    expect(store.selected).toBe('kg-2')
    expect(localStorage.getItem(KG_SELECTED_STORAGE_KEY)).toBe('kg-2')
    expect(api.getKgStatus).toHaveBeenCalledWith('kg-2')
    expect(store.status?.kg_version).toBe('kg-2')
    expect(store.statusTask?.status).toBe('succeeded')
    expect(store.artifacts).toHaveLength(1)
  })

  it('build 受理后按 3 秒轮询并更新进度', async () => {
    api.buildKnowledgeGraph.mockResolvedValue({
      ok: true,
      task_id: 'kg-9',
      kg_version: 'kg-9',
      status: 'queued',
      status_cn: '排队',
    })
    api.getKgStatus.mockResolvedValue({
      ok: true,
      kg_status: { kg_version: 'kg-9', ready: false },
      status: 'running',
      stage: 'build_nodes',
      progress_percent: 33,
    })
    const store = useKgStore()

    await store.build({ data_version: 'ml1m-clean-v1' })
    expect(store.buildState?.kgVersion).toBe('kg-9')
    expect(api.getKgStatus).not.toHaveBeenCalled()

    await vi.advanceTimersByTimeAsync(KG_POLL_INTERVAL_MS)

    expect(api.getKgStatus).toHaveBeenCalledTimes(1)
    expect(api.getKgStatus).toHaveBeenCalledWith('kg-9')
    expect(store.buildState?.progress).toBe(33)
    expect(store.buildState?.stage).toBe('build_nodes')
  })

  it('构图终态后停止轮询并刷新版本列表', async () => {
    api.buildKnowledgeGraph.mockResolvedValue({
      ok: true, kg_version: 'kg-9', status: 'queued',
    })
    api.getKgStatus.mockResolvedValue({
      ok: true,
      kg_status: { kg_version: 'kg-9', ready: true },
      status: 'succeeded',
      stage: 'done',
      progress_percent: 100,
    })
    api.listKgVersions.mockResolvedValue({
      ok: true, versions: [version('kg-9')], latest_ready: 'kg-9',
    })
    const store = useKgStore()

    await store.build({})
    await vi.advanceTimersByTimeAsync(KG_POLL_INTERVAL_MS)

    expect(api.listKgVersions).toHaveBeenCalledTimes(1)
    const calls = api.getKgStatus.mock.calls.length
    await vi.advanceTimersByTimeAsync(KG_POLL_INTERVAL_MS * 3)
    expect(api.getKgStatus).toHaveBeenCalledTimes(calls)
    expect(store.buildState?.status).toBe('succeeded')
  })

  it('连续 3 次轮询失败后停止并记错', async () => {
    api.buildKnowledgeGraph.mockResolvedValue({
      ok: true, kg_version: 'kg-9', status: 'queued',
    })
    api.getKgStatus.mockRejectedValue(new Error('网络不可达'))
    const store = useKgStore()

    await store.build({})
    await vi.advanceTimersByTimeAsync(KG_POLL_INTERVAL_MS)
    await vi.advanceTimersByTimeAsync(KG_POLL_INTERVAL_MS)
    await vi.advanceTimersByTimeAsync(KG_POLL_INTERVAL_MS)

    expect(store.errors.build).toBe('网络不可达')
    const calls = api.getKgStatus.mock.calls.length
    await vi.advanceTimersByTimeAsync(KG_POLL_INTERVAL_MS * 2)
    expect(api.getKgStatus).toHaveBeenCalledTimes(calls)
  })

  it('证据缓存按 kg_version 隔离', async () => {
    api.getKgEvidence.mockResolvedValue({
      ok: true,
      kg_evidence: { entity: { entity_type: 'user', entity_id: '1', node_id: 'u:1' }, edges: [] },
    })
    const store = useKgStore()

    await store.loadEvidence({ entityType: 'user', entityId: '1', kgVersion: 'kg-1' })
    await store.loadEvidence({ entityType: 'user', entityId: '1', kgVersion: 'kg-1' })
    expect(api.getKgEvidence).toHaveBeenCalledTimes(1)

    await store.loadEvidence({ entityType: 'user', entityId: '1', kgVersion: 'kg-2' })
    expect(api.getKgEvidence).toHaveBeenCalledTimes(2)
  })

  it('错误按域隔离：状态失败不影响证据错误', async () => {
    api.getKgStatus.mockRejectedValueOnce(new Error('状态失败'))
    const store = useKgStore()

    await store.loadStatus('kg-1')

    expect(store.errors.status).toBe('状态失败')
    expect(store.errors.evidence).toBeNull()
    expect(store.loading.status).toBe(false)
  })

  it('loadEvidence 未显式给版本时，请求带上当前选中版本', async () => {
    localStorage.setItem(KG_SELECTED_STORAGE_KEY, 'kg-1')
    api.getKgEvidence.mockResolvedValue({
      ok: true,
      kg_evidence: {
        entity: { entity_type: 'user', entity_id: '1', node_id: 'u:1' },
        edges: [],
      },
    })
    const store = useKgStore()

    await store.loadEvidence({ entityType: 'user', entityId: '1' })

    expect(api.getKgEvidence).toHaveBeenCalledWith({
      entityType: 'user',
      entityId: '1',
      kgVersion: 'kg-1',
    })
  })

  it('构图终态时选中新版本，状态卡与左栏一致', async () => {
    localStorage.setItem(KG_SELECTED_STORAGE_KEY, 'kg-1')
    api.listKgVersions.mockResolvedValue({
      ok: true,
      versions: [version('kg-1'), version('kg-9')],
      latest_ready: 'kg-9',
    })
    api.buildKnowledgeGraph.mockResolvedValue({
      ok: true, kg_version: 'kg-9', status: 'queued',
    })
    api.getKgStatus.mockResolvedValue({
      ok: true,
      kg_status: { kg_version: 'kg-9', ready: true },
      status: 'succeeded',
      progress_percent: 100,
    })
    const store = useKgStore()

    await store.build({})
    await vi.advanceTimersByTimeAsync(KG_POLL_INTERVAL_MS)

    expect(store.selected).toBe('kg-9')
    expect(store.status?.kg_version).toBe('kg-9')
    expect(localStorage.getItem(KG_SELECTED_STORAGE_KEY)).toBe('kg-9')
  })

  it('构图受理未返回 kg_version 时不轮询并报错', async () => {
    api.buildKnowledgeGraph.mockResolvedValue({ ok: true, status: 'queued' })
    const store = useKgStore()

    await store.build({})
    await vi.advanceTimersByTimeAsync(KG_POLL_INTERVAL_MS * 2)

    expect(store.errors.build).toContain('未返回图谱版本')
    expect(store.buildState?.kgVersion).toBe('')
    expect(api.getKgStatus).not.toHaveBeenCalled()
  })

  it('没有就绪版本时不自动选中失败版本', async () => {
    api.listKgVersions.mockResolvedValue({
      ok: true,
      versions: [version('kg-bad', false)],
      latest_ready: null,
    })
    const store = useKgStore()

    await store.loadVersions()

    expect(store.selected).toBeNull()
  })

  it('loadVersions 失败写版本域错误，不污染状态域', async () => {
    api.listKgVersions.mockRejectedValue(new Error('版本失败'))
    const store = useKgStore()

    await store.loadVersions()

    expect(store.errors.versions).toBe('版本失败')
    expect(store.errors.status).toBeNull()
  })

  it('selectVersion 清空旧状态与产物', async () => {
    api.getKgStatus.mockResolvedValueOnce({
      ok: true,
      kg_status: { kg_version: 'kg-1', ready: true },
      artifacts: [{ id: 'a', title: '清单', kind: 'json', role: 'manifest', path: 'm.json', size: 1 }],
    })
    const store = useKgStore()
    await store.loadStatus('kg-1')
    expect(store.status?.kg_version).toBe('kg-1')

    api.getKgStatus.mockResolvedValueOnce({
      ok: true,
      kg_status: { kg_version: 'kg-2', ready: true },
    })
    await store.selectVersion('kg-2')

    expect(store.status?.kg_version).toBe('kg-2')
    expect(store.artifacts).toEqual([])
  })

  it('轮询达到 200 次上限后停止', async () => {
    api.buildKnowledgeGraph.mockResolvedValue({
      ok: true, kg_version: 'kg-9', status: 'queued',
    })
    api.getKgStatus.mockResolvedValue({
      ok: true,
      kg_status: { kg_version: 'kg-9', ready: false },
      status: 'running',
    })
    const store = useKgStore()

    await store.build({})
    await vi.advanceTimersByTimeAsync(
      KG_POLL_INTERVAL_MS * (KG_POLL_MAX_ATTEMPTS + 1),
    )

    expect(api.getKgStatus.mock.calls.length).toBeLessThanOrEqual(
      KG_POLL_MAX_ATTEMPTS,
    )
    expect(api.getKgStatus.mock.calls.length).toBeGreaterThanOrEqual(190)
    expect(vi.getTimerCount()).toBe(0)
    expect(store.errors.build).toContain('超时')
  })

  it('clear 复位加载态与缓存', async () => {
    api.listKgVersions.mockResolvedValue({
      ok: true, versions: [version('kg-1')], latest_ready: 'kg-1',
    })
    const store = useKgStore()
    await store.loadVersions()
    store.loading.evidence = true

    store.clear()

    expect(store.versions).toEqual([])
    expect(store.selected).toBeNull()
    expect(store.status).toBeNull()
    expect(store.evidence).toEqual({})
    expect(store.loading.evidence).toBe(false)
  })

  it('发起新构图会先停掉旧轮询，POST 窗口内不再请求旧版本', async () => {
    let resolveSecond: (value: unknown) => void = () => {}
    api.buildKnowledgeGraph
      .mockResolvedValueOnce({ ok: true, kg_version: 'kg-1', status: 'queued' })
      .mockImplementationOnce(
        () => new Promise((resolve) => { resolveSecond = resolve }),
      )
    api.getKgStatus.mockResolvedValue({
      ok: true,
      kg_status: { kg_version: 'kg-1', ready: false },
      status: 'running',
    })
    const store = useKgStore()

    await store.build({})
    const second = store.build({})
    await Promise.resolve()

    // 第二次 POST 还悬着：旧轮询若没停，会在这里请求 kg-1。
    await vi.advanceTimersByTimeAsync(KG_POLL_INTERVAL_MS)
    expect(api.getKgStatus).not.toHaveBeenCalled()
    expect(store.buildState).toBeNull()

    resolveSecond({ ok: true, kg_version: 'kg-2', status: 'queued' })
    await second
    await vi.advanceTimersByTimeAsync(KG_POLL_INTERVAL_MS)

    const versionsAsked = api.getKgStatus.mock.calls.map((call) => call[0])
    expect(versionsAsked).toEqual(['kg-2'])
  })

  it('构图失败时不把选中版本切到未就绪版本', async () => {
    localStorage.setItem(KG_SELECTED_STORAGE_KEY, 'kg-1')
    api.listKgVersions.mockResolvedValue({
      ok: true,
      versions: [version('kg-1'), version('kg-bad', false)],
      latest_ready: 'kg-1',
    })
    api.buildKnowledgeGraph.mockResolvedValue({
      ok: true, kg_version: 'kg-bad', status: 'queued',
    })
    api.getKgStatus.mockResolvedValue({
      ok: true,
      kg_status: { kg_version: 'kg-bad', ready: false },
      status: 'failed',
      progress_percent: 40,
      error: { code: 'GRAPH_VALIDATION_FAILED', message: '校验未通过' },
    })
    const store = useKgStore()

    await store.build({})
    await vi.advanceTimersByTimeAsync(KG_POLL_INTERVAL_MS)

    expect(store.selected).toBe('kg-1')
    expect(localStorage.getItem(KG_SELECTED_STORAGE_KEY)).toBe('kg-1')
    expect(store.errors.build).toBe('校验未通过')
    expect(store.buildState?.status).toBe('failed')
  })

  it('慢的状态响应不得覆盖后发的版本', async () => {
    let resolveSlow: (value: unknown) => void = () => {}
    let resolveFast: (value: unknown) => void = () => {}
    api.getKgStatus
      .mockImplementationOnce(
        () => new Promise((resolve) => { resolveSlow = resolve }),
      )
      .mockImplementationOnce(
        () => new Promise((resolve) => { resolveFast = resolve }),
      )
    const store = useKgStore()

    const slow = store.loadStatus('kg-1')
    const fast = store.loadStatus('kg-2')

    resolveFast({ ok: true, kg_status: { kg_version: 'kg-2', ready: true } })
    await fast
    resolveSlow({ ok: true, kg_status: { kg_version: 'kg-1', ready: true } })
    await slow

    expect(store.status?.kg_version).toBe('kg-2')
  })

  it('GRAPH_NOT_READY 归为空态而不是错误', async () => {
    api.getKgStatus.mockRejectedValue(
      new ApiError('GRAPH_NOT_READY', '当前没有可用的知识图谱'),
    )
    const store = useKgStore()

    await store.loadStatus('kg-1')

    expect(store.statusMissing).toBe(true)
    expect(store.status).toBeNull()
    expect(store.errors.status).toBeNull()
  })

  it('retryPolling 允许从 failed 状态重新查询进度', async () => {
    api.buildKnowledgeGraph.mockResolvedValue({
      ok: true, kg_version: 'kg-9', status: 'queued',
    })
    api.getKgStatus.mockResolvedValue({
      ok: true,
      kg_status: { kg_version: 'kg-9', ready: false },
      status: 'running',
      progress_percent: 10,
    })
    const store = useKgStore()

    await store.build({})
    store.dispose()
    expect(store.buildState).not.toBeNull()
    store.buildState!.status = 'failed'
    store.buildState!.error = '超时'
    store.errors.build = '超时'

    store.retryPolling()

    expect(store.buildState?.status).toBe('running')
    expect(store.errors.build).toBeNull()
    expect(vi.getTimerCount()).toBe(1)
    await vi.advanceTimersByTimeAsync(KG_POLL_INTERVAL_MS)
    expect(api.getKgStatus).toHaveBeenCalled()
  })

  it('构图被占用时把 occupier 拼进错误文案', async () => {
    const err = new Error('当前有任务在运行') as Error & {
      detail: Record<string, unknown>
    }
    err.detail = { occupier: 'lt-123', suggested_action: '等它结束再试' }
    api.buildKnowledgeGraph.mockRejectedValue(err)
    const store = useKgStore()

    await store.build({})

    expect(store.errors.build).toContain('等它结束再试')
    expect(store.errors.build).toContain('占用者：lt-123')
  })

  it('resumePolling 在切回页面时恢复构图轮询', async () => {
    api.buildKnowledgeGraph.mockResolvedValue({
      ok: true, kg_version: 'kg-9', status: 'queued',
    })
    api.getKgStatus.mockResolvedValue({
      ok: true,
      kg_status: { kg_version: 'kg-9', ready: false },
      status: 'running',
      progress_percent: 20,
    })
    const store = useKgStore()

    await store.build({})
    store.dispose()
    expect(vi.getTimerCount()).toBe(0)

    store.resumePolling()
    expect(vi.getTimerCount()).toBe(1)
    await vi.advanceTimersByTimeAsync(KG_POLL_INTERVAL_MS)
    expect(api.getKgStatus).toHaveBeenCalled()
    expect(store.buildState?.progress).toBe(20)
  })

  it('loadVersions 同一时刻只发一个请求', async () => {
    let resolveList: (value: unknown) => void = () => {}
    api.listKgVersions.mockImplementationOnce(
      () => new Promise((resolve) => { resolveList = resolve }),
    )
    const store = useKgStore()

    const first = store.loadVersions()
    const second = store.loadVersions()
    resolveList({ ok: true, versions: [], latest_ready: null })
    await Promise.all([first, second])

    expect(api.listKgVersions).toHaveBeenCalledTimes(1)
  })

  it('dispose 清理轮询定时器', async () => {
    api.buildKnowledgeGraph.mockResolvedValue({
      ok: true, kg_version: 'kg-9', status: 'queued',
    })
    api.getKgStatus.mockResolvedValue({
      ok: true, kg_status: { kg_version: 'kg-9', ready: false }, status: 'running',
    })
    const store = useKgStore()

    await store.build({})
    expect(vi.getTimerCount()).toBe(1)

    store.dispose()
    expect(vi.getTimerCount()).toBe(0)
  })
})
