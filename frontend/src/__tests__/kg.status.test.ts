// FE-KG-10 · 状态卡：构图进度、首次空态、校验失败（spec §7.2 / §10）。
import { describe, it, expect } from 'vitest'
import { mount } from '@vue/test-utils'
import KgStatusCard from '@/components/kg/KgStatusCard.vue'

const STATUS = {
  kg_version: 'kg-1',
  ready: true,
  counts: { users: 6038, movies: 3695, genres: 18, rated_edges: 972815 },
  coverage: { users_with_ratings: 6038, users_total: 6040 },
  validation: { status: 'passed', checks: [], failed_checks: [] },
}

describe('KgStatusCard · 空态与构图', () => {
  it('首次无图谱时给出「去左栏构建图谱」按钮', async () => {
    const wrapper = mount(KgStatusCard, {
      props: { status: null },
    })
    expect(wrapper.find('[data-testid="kg-status-empty"]').exists()).toBe(true)
    await wrapper.find('[data-testid="kg-status-build"]').trigger('click')
    expect(wrapper.emitted('build')).toHaveLength(1)
  })

  it('构图运行中显示阶段与进度，而不是“暂无图谱”', () => {
    const wrapper = mount(KgStatusCard, {
      props: {
        status: null,
        task: { status: 'running', stage: '建评分边', progress_percent: 42 },
      },
    })
    expect(wrapper.find('[data-testid="kg-status-pill"]').text()).toBe('构建中')
    const building = wrapper.find('[data-testid="kg-status-building"]')
    expect(building.exists()).toBe(true)
    expect(building.text()).toContain('建评分边')
    expect(building.text()).toContain('42%')
  })

  it('构图失败且无状态时显示错误与构建入口', () => {
    const wrapper = mount(KgStatusCard, {
      props: {
        status: null,
        task: { status: 'failed', stage: '失败' },
        buildError: '进度查询连续失败',
      },
    })
    expect(wrapper.find('[data-testid="kg-status-build-error"]').text()).toBe(
      '进度查询连续失败',
    )
    expect(wrapper.find('[data-testid="kg-status-build"]').exists()).toBe(true)
  })
})

describe('KgStatusCard · 校验与计数', () => {
  it('校验失败显示整体红色提示与 failed_checks 明细', () => {
    const wrapper = mount(KgStatusCard, {
      props: {
        status: {
          ...STATUS,
          validation: {
            status: 'failed',
            checks: [{ name: 'graph_integrity', status: 'failed' }],
            failed_checks: [
              { name: 'graph_integrity', status: 'failed', detail: 'self_loops=2' },
            ],
          },
        },
      },
    })
    expect(wrapper.find('[data-testid="kg-validation-failed"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="kg-validation-failed"]').text()).toContain(
      'self_loops=2',
    )
    expect(wrapper.find('[data-testid="kg-status-pill"]').text()).toBe('校验未通过')
  })

  it('就绪时展示真实计数', () => {
    const wrapper = mount(KgStatusCard, { props: { status: STATUS } })
    expect(wrapper.text()).toContain('6,038')
    expect(wrapper.text()).toContain('972,815')
  })
})
