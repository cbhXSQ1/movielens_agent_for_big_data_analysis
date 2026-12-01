// 迭代三 · 知识图谱端点封装（spec §4）：路径 / 查询编码 / POST body / 下载直链。
import { describe, it, expect, vi, afterEach } from 'vitest'
import {
  buildKnowledgeGraph,
  getKgEvidence,
  getKgStatus,
  getKgSubgraph,
  kgDownloadUrl,
  kgResultDownloadUrl,
  listKgVersions,
} from '@/api/kg'
import { API_BASE } from '@/api/config'
import { ApiError, errorCodeText } from '@/api/http'

function jsonResponse(body: unknown, status = 200): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => body,
    text: async () => JSON.stringify(body),
  } as unknown as Response
}

afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

describe('FE-KG-1 · 图谱端点', () => {
  it('listKgVersions GET /api/kg/versions 并取回版本', async () => {
    const fetchMock = vi.fn(async (_url: string, _init: RequestInit) =>
      jsonResponse({
        ok: true,
        versions: [
          {
            kg_version: 'kg-20261201-120000-a1b2',
            data_version: 'ml1m-clean-v1',
            status: 'succeeded',
            ready: true,
            created_at: '2026-12-01 12:00:00',
            manifest_hash: '1a2b3c',
          },
        ],
        latest_ready: 'kg-20261201-120000-a1b2',
      }),
    )
    vi.stubGlobal('fetch', fetchMock)

    const res = await listKgVersions()

    const [url, init] = fetchMock.mock.calls[0]
    expect(new URL(String(url)).pathname).toBe('/api/kg/versions')
    expect((init as RequestInit).method).toBe('GET')
    expect(res.versions).toHaveLength(1)
    expect(res.latest_ready).toBe('kg-20261201-120000-a1b2')
  })

  it('getKgStatus 不传版本时不带查询串', async () => {
    const fetchMock = vi.fn(async (_url: string, _init: RequestInit) =>
      jsonResponse({ ok: true, kg_status: { kg_version: 'kg-1', ready: true } }),
    )
    vi.stubGlobal('fetch', fetchMock)

    await getKgStatus()

    const [url] = fetchMock.mock.calls[0]
    const u = new URL(String(url))
    expect(u.pathname).toBe('/api/kg/status')
    expect(u.search).toBe('')
  })

  it('getKgStatus 传版本时做查询编码', async () => {
    const fetchMock = vi.fn(async (_url: string, _init: RequestInit) =>
      jsonResponse({ ok: true, kg_status: { kg_version: 'kg a/b', ready: false } }),
    )
    vi.stubGlobal('fetch', fetchMock)

    await getKgStatus('kg a/b')

    const [url] = fetchMock.mock.calls[0]
    const u = new URL(String(url))
    expect(u.pathname).toBe('/api/kg/status')
    expect(u.searchParams.get('kg_version')).toBe('kg a/b')
    // URL 解析会解码，必须直接断言原始串确实做了编码（空格由 URLSearchParams 编为 +）
    expect(String(url)).toMatch(/kg(\+|%20)a%2Fb/)
  })

  it('getKgEvidence 传必填实体与可选 limit', async () => {
    const fetchMock = vi.fn(async (_url: string, _init: RequestInit) =>
      jsonResponse({ ok: true, kg_evidence: { entity: {}, edges: [] } }),
    )
    vi.stubGlobal('fetch', fetchMock)

    await getKgEvidence({ entityType: 'movie', entityId: '260', limit: 20 })

    const [url, init] = fetchMock.mock.calls[0]
    const u = new URL(String(url))
    expect((init as RequestInit).method).toBe('GET')
    expect(u.pathname).toBe('/api/kg/evidence')
    expect(u.searchParams.get('entity_type')).toBe('movie')
    expect(u.searchParams.get('entity_id')).toBe('260')
    expect(u.searchParams.get('limit')).toBe('20')
    expect(u.searchParams.get('kg_version')).toBeNull()
  })

  it('getKgSubgraph 数字参数转字符串、node_types 原样', async () => {
    const fetchMock = vi.fn(async (_url: string, _init: RequestInit) =>
      jsonResponse({ ok: true, kg_subgraph: { nodes: [], edges: [], stats: {} } }),
    )
    vi.stubGlobal('fetch', fetchMock)

    await getKgSubgraph({
      centerType: 'user',
      centerId: '344',
      nodeTypes: 'user,movie,genre',
      depth: 2,
      nodeLimit: 65,
      minRating: 1,
      kgVersion: 'kg-1',
    })

    const [url, init] = fetchMock.mock.calls[0]
    const u = new URL(String(url))
    expect((init as RequestInit).method).toBe('GET')
    expect(u.pathname).toBe('/api/kg/subgraph')
    expect(u.searchParams.get('center_entity_type')).toBe('user')
    expect(u.searchParams.get('center_entity_id')).toBe('344')
    expect(u.searchParams.get('node_types')).toBe('user,movie,genre')
    expect(u.searchParams.get('depth')).toBe('2')
    expect(u.searchParams.get('node_limit')).toBe('65')
    expect(u.searchParams.get('min_rating')).toBe('1')
    expect(u.searchParams.get('kg_version')).toBe('kg-1')
  })

  it('getKgSubgraph 全空参数时不带查询串', async () => {
    const fetchMock = vi.fn(async (_url: string, _init: RequestInit) =>
      jsonResponse({ ok: true, kg_subgraph: { nodes: [], edges: [], stats: {} } }),
    )
    vi.stubGlobal('fetch', fetchMock)

    await getKgSubgraph()

    const [url] = fetchMock.mock.calls[0]
    expect(new URL(String(url)).search).toBe('')
  })

  it('buildKnowledgeGraph 以 JSON POST 提交', async () => {
    const fetchMock = vi.fn(async (_url: string, _init: RequestInit) =>
      jsonResponse({
        ok: true,
        task_id: 'kg-1',
        kg_version: 'kg-1',
        status: 'queued',
        estimated_seconds: 60,
      }),
    )
    vi.stubGlobal('fetch', fetchMock)

    const body = {
      data_version: 'ml1m-clean-v1',
      cluster_model_id: 'ml-a',
      reduction_model_id: 'ml-b',
      tag: 'demo',
    }
    const res = await buildKnowledgeGraph(body)

    const [url, init] = fetchMock.mock.calls[0]
    expect(new URL(String(url)).pathname).toBe('/api/kg/build')
    expect((init as RequestInit).method).toBe('POST')
    const headers = (init as RequestInit).headers as Record<string, string>
    expect(headers['Content-Type']).toContain('application/json')
    expect(JSON.parse(String((init as RequestInit).body))).toEqual(body)
    expect(res.kg_version).toBe('kg-1')
  })

  it('业务失败抛 ApiError，端点层不吞错', async () => {
    const fetchMock = vi.fn(async (_url: string, _init: RequestInit) =>
      jsonResponse({
        ok: false,
        error: { code: 'GRAPH_NOT_READY', message: '当前没有可用的知识图谱' },
      }),
    )
    vi.stubGlobal('fetch', fetchMock)

    const promise = getKgStatus()
    await expect(promise).rejects.toBeInstanceOf(ApiError)
    await expect(promise).rejects.toMatchObject({
      code: 'GRAPH_NOT_READY',
      message: '当前没有可用的知识图谱',
    })
  })

  it('非 2xx 响应也转成 ApiError（HTTP_500）', async () => {
    const fetchMock = vi.fn(async (_url: string, _init: RequestInit) =>
      jsonResponse({}, 500),
    )
    vi.stubGlobal('fetch', fetchMock)

    await expect(getKgStatus()).rejects.toMatchObject({ code: 'HTTP_500' })
  })

  it('两条下载直链带正确参数', () => {
    const a = new URL(kgDownloadUrl('kg-1', 'nodes/users.jsonl'))
    expect(a.origin + a.pathname).toBe(`${API_BASE}/api/kg/download`)
    expect(a.searchParams.get('kg_version')).toBe('kg-1')
    expect(a.searchParams.get('path')).toBe('nodes/users.jsonl')

    const b = new URL(kgResultDownloadUrl('rec-uc-1', 'ranking.csv'))
    expect(b.origin + b.pathname).toBe(`${API_BASE}/api/kg/results/download`)
    expect(b.searchParams.get('result_id')).toBe('rec-uc-1')
    expect(b.searchParams.get('path')).toBe('ranking.csv')
  })

  it('11 枚 KG 错误码都有中文文案', () => {
    const codes = [
      'GRAPH_NOT_READY',
      'GRAPH_VALIDATION_FAILED',
      'USER_NOT_FOUND',
      'MOVIE_NOT_FOUND',
      'GENRE_NOT_FOUND',
      'USER_NOT_IN_GRAPH',
      'MOVIE_NOT_IN_GRAPH',
      'USER_HISTORY_INSUFFICIENT',
      'NO_VALID_CONNECTION',
      'TOPIC_EMPTY',
      'NOT_CONVERGED',
    ]
    for (const code of codes) {
      const text = errorCodeText(code)
      expect(text).not.toContain('未知错误')
      expect(text.length).toBeGreaterThan(0)
    }
    // 关键文案锁定，避免把码写成别的意思也能过
    expect(errorCodeText('GRAPH_NOT_READY')).toContain('图谱')
    expect(errorCodeText('USER_HISTORY_INSUFFICIENT')).toContain('历史')
    expect(errorCodeText('USER_NOT_FOUND')).toContain('用户')
    expect(errorCodeText('MOVIE_NOT_FOUND')).toContain('电影')
    expect(errorCodeText('GENRE_NOT_FOUND')).toContain('类型')
    expect(errorCodeText('USER_NOT_IN_GRAPH')).toContain('图谱')
  })
})
