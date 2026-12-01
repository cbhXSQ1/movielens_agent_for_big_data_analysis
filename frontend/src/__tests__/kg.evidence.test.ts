// FE-KG-8 · 证据抽屉：属性、边、换实体、聚焦、关闭（spec §9.4）。
import { describe, it, expect, afterEach } from 'vitest'
import { mount } from '@vue/test-utils'
import { nextTick } from 'vue'
import KgEvidenceDrawer from '@/components/kg/KgEvidenceDrawer.vue'

const TARGET = { entityType: 'user', entityId: '344', label: '用户 344' }
const EVIDENCE = {
  entity: {
    entity_type: 'user',
    entity_id: '344',
    node_id: 'u:344',
    attributes: { gender: 'M', age: 35, occupation: 14 },
  },
  derived: { cluster_id: 'C-7', coords: [-0.42, 1.08] },
  edges: [
    {
      type: 'rated',
      direction: 'out',
      source_node: 'u:344',
      target_node: 'm:1198',
      rating: 5,
    },
  ],
}

function mountDrawer(overrides: Record<string, unknown> = {}) {
  return mount(KgEvidenceDrawer, {
    props: {
      open: true,
      target: TARGET,
      evidence: EVIDENCE,
      loading: false,
      error: null,
      ...overrides,
    },
  })
}

afterEach(() => {
  document.body.innerHTML = ''
})

describe('KgEvidenceDrawer · 内容', () => {
  it('显示实体标题、属性、派生与边', () => {
    const wrapper = mountDrawer()
    expect(wrapper.find('[data-testid="kg-evidence-title"]').text()).toBe('用户 344')
    const text = wrapper.text()
    expect(text).toContain('gender')
    expect(text).toContain('M')
    expect(text).toContain('cluster_id')
    expect(text).toContain('C-7')
    expect(wrapper.findAll('[data-testid="kg-evidence-edge"]')).toHaveLength(1)
    expect(text).toContain('u:344 → m:1198')
  })

  it('无派生属性时整段隐藏', () => {
    const wrapper = mountDrawer({
      evidence: { ...EVIDENCE, derived: null },
    })
    expect(wrapper.text()).not.toContain('派生属性')
  })

  it('错误时显示错误且不渲染属性', () => {
    const wrapper = mountDrawer({ evidence: null, error: '实体不存在' })
    expect(wrapper.find('[data-testid="kg-evidence-error"]').text()).toBe('实体不存在')
    expect(wrapper.text()).not.toContain('实体属性')
  })
})

describe('KgEvidenceDrawer · 操作', () => {
  it('点 × 发出关闭', async () => {
    const wrapper = mountDrawer()
    await wrapper.find('.kg-drawer__close').trigger('click')
    expect(wrapper.emitted('update:open')?.[0]).toEqual([false])
  })

  it('「换实体」解析 user:344 并发出 switch', async () => {
    const wrapper = mountDrawer()
    await wrapper.find('[data-testid="kg-evidence-query"]').setValue('movie:260')
    await wrapper.find('[data-testid="kg-evidence-switch"]').trigger('click')
    expect(wrapper.emitted('switch')?.[0]?.[0]).toMatchObject({
      entityType: 'movie',
      entityId: '260',
    })
  })

  it('「以此为中心展开」发出 focus', async () => {
    const wrapper = mountDrawer()
    await wrapper.find('[data-testid="kg-evidence-focus"]').trigger('click')
    expect(wrapper.emitted('focus')?.[0]?.[0]).toMatchObject({
      entityType: 'user',
      entityId: '344',
    })
  })

  it('Esc 关闭抽屉', async () => {
    const wrapper = mountDrawer()
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))
    await wrapper.vm.$nextTick()
    expect(wrapper.emitted('update:open')?.[0]).toEqual([false])
  })

  it('打开时焦点移入关闭按钮', async () => {
    const wrapper = mount(KgEvidenceDrawer, {
      attachTo: document.body,
      props: {
        open: true,
        target: TARGET,
        evidence: EVIDENCE,
      },
    })
    await nextTick()
    expect(document.activeElement).toBe(
      wrapper.find('.kg-drawer__close').element,
    )
  })
})
