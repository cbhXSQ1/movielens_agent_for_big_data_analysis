// FE-KG-3 · 资源面板「图谱」段：版本、构图、产物（spec §7.1）。
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

import ResourcesPanel from '@/views/panels/ResourcesPanel.vue'
import { useConnectionStore } from '@/stores/connection'
import { useKgStore } from '@/stores/kg'

const VERSION = 'kg-20261201-120000-a1b2'

function jsonResponse(body: unknown, status = 200): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => body,
    text: async () => JSON.stringify(body),
  } as unknown as Response
}

let failVersions = false
let fetchMock: ReturnType<typeof vi.fn>

function installFetch(): void {
  fetchMock = vi.fn(async (input: RequestInfo | URL) => {
    const url = new URL(String(input))
    switch (url.pathname) {
      case '/api/data/raw':
        return jsonResponse({ ok: true, dir: '/raw', datasets: [] })
      case '/api/data/published':
        return jsonResponse({
          ok: true,
          datasets: [{ data_version: 'ml1m-clean-v1', source_task_id: 't1', path: '', tables: [], published_at: 1 }],
        })
      case '/api/schemes':
        return jsonResponse({ ok: true, schemes: [] })
      case '/api/models':
        return jsonResponse({
          ok: true,
          models: [
            { model_id: 'ml-cluster', task_type: 'clustering', algorithm: 'kmeans' },
            { model_id: 'ml-reduce', task_type: 'dimensionality_reduction', algorithm: 'pca' },
          ],
        })
      case '/api/kg/versions':
        if (failVersions) {
          return jsonResponse({
            ok: false,
            error: {
              code: 'MCP_UNAVAILABLE',
              message: '能力服务不可达',
              suggested_action: '稍后重试',
            },
          })
        }
        return jsonResponse({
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
      case '/api/kg/status':
        return jsonResponse({
          ok: true,
          kg_status: { kg_version: VERSION, ready: true },
          artifacts: [
            { id: 'a1', title: '图谱清单', kind: 'json', role: 'manifest', path: 'manifest.json', size: 42 },
          ],
        })
      case '/api/kg/build':
        return jsonResponse({ ok: true, task_id: VERSION, kg_version: VERSION, status: 'queued' })
      default:
        return jsonResponse({ ok: true })
    }
  })
  vi.stubGlobal('fetch', fetchMock)
}

function mountPanel(connected = true) {
  const pinia = createPinia()
  setActivePinia(pinia)
  if (connected) useConnectionStore().markStreamOpen()
  return mount(ResourcesPanel, { global: { plugins: [pinia] } })
}

beforeEach(() => {
  failVersions = false
  installFetch()
})

afterEach(() => {
  useKgStore().dispose()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
  document.querySelectorAll('.v-binder-follower-container').forEach((node) => node.remove())
})

describe('FE-KG-3 · 左栏图谱段', () => {
  it('连接后拉取版本并渲染列表', async () => {
    const wrapper = mountPanel()
    await flushPromises()
    await wrapper.find('[data-testid="resources-tab-kg"]').trigger('click')

    expect(wrapper.find('[data-testid="kg-version-list"]').exists()).toBe(true)
    expect(wrapper.find(`[data-testid="kg-version-${VERSION}"]`).exists()).toBe(true)
    const paths = fetchMock.mock.calls.map(([url]) => new URL(String(url)).pathname)
    expect(paths).toContain('/api/kg/versions')
  })

  it('选版本后拉取状态并展示产物下载直链', async () => {
    const wrapper = mountPanel()
    await flushPromises()
    await wrapper.find('[data-testid="resources-tab-kg"]').trigger('click')
    await wrapper.find(`[data-testid="kg-version-${VERSION}"]`).trigger('click')
    await flushPromises()

    const link = wrapper.find('[data-testid="kg-artifact-a1"] a')
    expect(link.exists()).toBe(true)
    expect(link.attributes('href')).toContain('/api/kg/download')
    expect(link.attributes('href')).toContain('manifest.json')
  })

  it('构图表单提交 POST /api/kg/build（带模型 ID）', async () => {
    const wrapper = mountPanel()
    await flushPromises()
    await wrapper.find('[data-testid="resources-tab-kg"]').trigger('click')

    await wrapper.find('[data-testid="kg-build-cluster"]').setValue('ml-cluster')
    await wrapper.find('[data-testid="kg-build-reduction"]').setValue('ml-reduce')
    await wrapper.find('[data-testid="kg-build-form"]').trigger('submit')
    await flushPromises()

    const call = fetchMock.mock.calls.find(
      ([url]) => new URL(String(url)).pathname === '/api/kg/build',
    )
    expect(call).toBeTruthy()
    const body = JSON.parse(String((call?.[1] as RequestInit).body))
    expect(body).toMatchObject({
      data_version: 'ml1m-clean-v1',
      cluster_model_id: 'ml-cluster',
      reduction_model_id: 'ml-reduce',
    })
  })

  it('版本列表失败时优先显示 suggested_action，且不影响表单', async () => {
    failVersions = true
    const wrapper = mountPanel()
    await flushPromises()
    await wrapper.find('[data-testid="resources-tab-kg"]').trigger('click')

    expect(wrapper.find('[data-testid="kg-versions-error"]').text()).toContain('稍后重试')
    expect(wrapper.find('[data-testid="kg-build-form"]').exists()).toBe(true)
  })

  it('未连接时不请求版本列表并显示离线提示', async () => {
    const wrapper = mountPanel(false)
    await flushPromises()
    await wrapper.find('[data-testid="resources-tab-kg"]').trigger('click')

    expect(wrapper.find('[data-testid="kg-section-offline"]').exists()).toBe(true)
    const paths = fetchMock.mock.calls.map(([url]) => new URL(String(url)).pathname)
    expect(paths).not.toContain('/api/kg/versions')
  })
})
