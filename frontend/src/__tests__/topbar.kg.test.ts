// KG 标签顶栏：标题、对话名、数据版本、已就绪与 demo 对齐。
import { describe, it, expect, beforeEach } from 'vitest'
import { mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import TopBar from '@/components/TopBar.vue'
import { useConversationsStore } from '@/stores/conversations'
import { useKgStore } from '@/stores/kg'

function mountKgBar() {
  const pinia = createPinia()
  setActivePinia(pinia)
  const conversations = useConversationsStore()
  conversations.conversations = [{
    conversation_id: 'c1',
    title: '演示',
    created_at: 1,
    updated_at: 2,
    current_node_id: null,
  }]
  conversations.currentId = 'c1'
  const kg = useKgStore()
  kg.selected = 'kg-20261202-104749-01'
  kg.status = {
    kg_version: 'kg-20261202-104749-01',
    ready: true,
    data_version: 'ml1m-clean-v1',
  }
  return mount(TopBar, {
    props: { task: null, result: null, activeTab: 'kg' },
    global: { plugins: [pinia] },
  })
}

beforeEach(() => {
  localStorage.clear()
})

describe('TopBar · KG 标签', () => {
  it('显示知识图谱标题、对话名、数据版本与已就绪', () => {
    const wrapper = mountKgBar()

    expect(wrapper.find('[data-testid="topbar-title"]').text()).toBe(
      '知识图谱 · kg-20261202-104749-01',
    )
    expect(wrapper.find('[data-testid="topbar-conversation"]').text()).toContain('演示')
    expect(wrapper.find('[data-testid="data-version-chip"]').text()).toContain('ml1m-clean-v1')
    expect(wrapper.find('[data-testid="kg-ready-chip"]').text()).toContain('已就绪')
  })
})
