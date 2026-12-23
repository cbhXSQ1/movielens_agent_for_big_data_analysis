// 迭代四 · PTC 实验对比页单元测试。
import { describe, it, expect } from 'vitest'
import { mount } from '@vue/test-utils'
import { nextTick } from 'vue'
import Iter4View from '@/views/tabs/Iter4View.vue'

describe('Iter4View · 标准模式 vs PTC 对比页', () => {
  it('展示 4 组实测节省率 KPI 与示例 PTC 结果卡片', () => {
    const wrapper = mount(Iter4View)
    expect(wrapper.find('[data-testid="view-iter4"]').exists()).toBe(true)
    const text = wrapper.text()
    expect(text).toContain('−81.8%')
    expect(text).toContain('−57.9%')
    expect(text).toContain('−59.4%')
    expect(text).toContain('+66.1%')
    expect(wrapper.find('[data-testid="ptc-result-card"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="ptc-meta-tool-calls"]').text()).toContain('10')
  })

  it('切换指标标签更新对比图标题与数值', async () => {
    const wrapper = mount(Iter4View)
    await wrapper.find('[data-testid="iter4-metric-prompt"]').trigger('click')
    await nextTick()
    expect(wrapper.text()).toContain('输入对比')
    expect(wrapper.text()).toContain('41,218')

    expect(wrapper.find('[data-testid="iter4-metric-elapsed"]').exists()).toBe(true)
    await wrapper.find('[data-testid="iter4-metric-elapsed"]').trigger('click')
    await nextTick()
    expect(wrapper.text()).toContain('耗时对比')
    expect(wrapper.text()).toContain('74.4s')
  })

  it('展示 DSH 附加探索对比表与截图放大弹层', async () => {
    const wrapper = mount(Iter4View)
    const dsh = wrapper.find('[data-testid="iter4-dsh"]')
    expect(dsh.exists()).toBe(true)
    expect(dsh.text()).toContain('907K')
    expect(dsh.text()).toContain('541K')
    expect(dsh.text()).toContain('3 分 23 秒')
    expect(dsh.text()).toContain('50 秒')

    await wrapper.find('[data-testid="dsh-shot-PTC"]').trigger('click')
    await nextTick()
    expect(wrapper.find('[data-testid="dsh-lightbox"]').exists()).toBe(true)

    await wrapper.find('.dsh-lightbox__close').trigger('click')
    await nextTick()
    expect(wrapper.find('[data-testid="dsh-lightbox"]').exists()).toBe(false)
  })
})
