// 迭代四 · PTC 结果卡片与消息列表落位测试。
import { describe, it, expect } from 'vitest'
import { mount } from '@vue/test-utils'
import PtcResultCard from '@/components/chat/PtcResultCard.vue'
import MessageList from '@/components/chat/MessageList.vue'
import type { ChatMessage } from '@/stores/chat'
import type { PtcInfo } from '@/api/types'

const fullPtc: PtcInfo = {
  code: 'import json\nresult = {"genre": "Action"}\nprint(json.dumps(result))',
  summary: { genre: 'Action', avg_rating: 3.92, samples: [1, 2, 3] },
  tool_calls: [
    {
      name: 'iter4_reduce_genre',
      args: { genre: 'Action' },
      ok: true,
      elapsed_sec: 1.25,
      result_bytes: 900,
    },
    {
      name: 'iter4_cluster_summary',
      args: { k: 4, features: ['activity', 'rating_std'] },
      ok: false,
      elapsed_sec: 0.5,
      result_bytes: 128,
    },
  ],
  usage: { prompt_tokens: 100, completion_tokens: 50, total_tokens: 1234 },
  model_requests: 2,
  repairs: 1,
  trace: [{ phase: 'codegen', attempt: 0, usage: { total_tokens: 1234 }, chars: 800 }],
}

function mountCard(ptc: PtcInfo | null | undefined) {
  return mount(PtcResultCard, { props: { ptc } })
}

describe('PtcResultCard · 完整字段', () => {
  it('渲染标题与用量徽标（工具调用 / 模型请求 / 总 Token / 修复）', () => {
    const wrapper = mountCard(fullPtc)
    expect(wrapper.find('[data-testid="ptc-result-card"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="ptc-card-title"]').text()).toBe('PTC 程序执行')
    expect(wrapper.find('[data-testid="ptc-meta-tool-calls"]').text()).toContain('2')
    expect(wrapper.find('[data-testid="ptc-meta-model-requests"]').text()).toContain('2')
    expect(wrapper.find('[data-testid="ptc-meta-tokens"]').text()).toContain('1234')
    expect(wrapper.find('[data-testid="ptc-meta-repairs"]').text()).toContain('1')
  })

  it('列出工具调用：名称、成功/失败、耗时、参数预览、结果字节数', () => {
    const wrapper = mountCard(fullPtc)
    const calls = wrapper.findAll('[data-testid="ptc-tool-call"]')
    expect(calls).toHaveLength(2)

    const first = calls[0]
    expect(first.find('[data-testid="ptc-tool-name"]').text()).toBe('iter4_reduce_genre')
    expect(first.find('[data-testid="ptc-tool-status"]').text()).toContain('成功')
    expect(first.attributes('data-status')).toBe('ok')
    expect(first.find('[data-testid="ptc-tool-elapsed"]').text()).toBe('1.25s')
    expect(first.find('[data-testid="ptc-tool-bytes"]').text()).toBe('900 B')
    expect(first.find('[data-testid="ptc-tool-args"]').text()).toBe('{"genre":"Action"}')

    const second = calls[1]
    expect(second.find('[data-testid="ptc-tool-name"]').text()).toBe('iter4_cluster_summary')
    expect(second.find('[data-testid="ptc-tool-status"]').text()).toContain('失败')
    expect(second.attributes('data-status')).toBe('failed')
    expect(second.find('[data-testid="ptc-tool-elapsed"]').text()).toBe('0.5s')
    expect(second.find('[data-testid="ptc-tool-bytes"]').text()).toBe('128 B')
  })

  it('折叠展示生成代码与回传模型的 JSON 摘要（摘要为格式化 JSON）', () => {
    const wrapper = mountCard(fullPtc)

    const codeDetails = wrapper.find('[data-testid="ptc-code-details"]')
    expect(codeDetails.exists()).toBe(true)
    expect(codeDetails.element.tagName).toBe('DETAILS')
    expect(codeDetails.find('[data-testid="ptc-code"]').text()).toBe(fullPtc.code)

    const summaryDetails = wrapper.find('[data-testid="ptc-summary-details"]')
    expect(summaryDetails.exists()).toBe(true)
    expect(summaryDetails.element.tagName).toBe('DETAILS')
    expect(summaryDetails.text()).toContain('模型只看到这段摘要')
    const summaryText = summaryDetails.find('[data-testid="ptc-summary"]').text()
    expect(summaryText).toBe(JSON.stringify(fullPtc.summary, null, 2))
  })

  it('超长参数预览被截断', () => {
    const wrapper = mountCard({
      tool_calls: [
        {
          name: 'iter4_reduce_genre',
          args: { blob: 'x'.repeat(400) },
          ok: true,
        },
      ],
    })
    const args = wrapper.find('[data-testid="ptc-tool-args"]').text()
    expect(args.length).toBeLessThan(140)
    expect(args.endsWith('…')).toBe(true)
  })
})

describe('PtcResultCard · 可选字段缺失时的兜底', () => {
  it('空对象：显示标题与零值徽标，不渲染工具列表 / 代码 / 摘要，不抛错', () => {
    const wrapper = mountCard({})
    expect(wrapper.find('[data-testid="ptc-card-title"]').text()).toBe('PTC 程序执行')
    expect(wrapper.find('[data-testid="ptc-meta-tool-calls"]').text()).toContain('0')
    expect(wrapper.find('[data-testid="ptc-meta-model-requests"]').text()).toContain('0')
    expect(wrapper.find('[data-testid="ptc-meta-tokens"]').text()).toContain('0')
    expect(wrapper.find('[data-testid="ptc-meta-repairs"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="ptc-tool-list"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="ptc-code-details"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="ptc-summary-details"]').exists()).toBe(false)
  })

  it('usage / tool_calls 为 null 或异常类型时不崩溃', () => {
    const wrapper = mountCard({
      code: 123 as unknown as string,
      summary: undefined,
      tool_calls: null as unknown as PtcInfo['tool_calls'],
      usage: null,
      model_requests: '2' as unknown as number,
      repairs: 0,
    })
    expect(wrapper.find('[data-testid="ptc-meta-tool-calls"]').text()).toContain('0')
    expect(wrapper.find('[data-testid="ptc-meta-model-requests"]').text()).toContain('0')
    expect(wrapper.find('[data-testid="ptc-meta-tokens"]').text()).toContain('0')
    expect(wrapper.find('[data-testid="ptc-meta-repairs"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="ptc-code-details"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="ptc-summary-details"]').exists()).toBe(false)
  })

  it('ptc 为 null 时仍渲染卡片骨架', () => {
    const wrapper = mountCard(null)
    expect(wrapper.find('[data-testid="ptc-card-title"]').text()).toBe('PTC 程序执行')
  })

  it('修复次数为 0 时不显示修复徽标；工具调用缺少可选元数据时省略对应项', () => {
    const wrapper = mountCard({
      repairs: 0,
      tool_calls: [{ name: 'iter4_reduce_genre', ok: true }],
    })
    expect(wrapper.find('[data-testid="ptc-meta-repairs"]').exists()).toBe(false)
    const call = wrapper.find('[data-testid="ptc-tool-call"]')
    expect(call.find('[data-testid="ptc-tool-name"]').text()).toBe('iter4_reduce_genre')
    expect(call.find('[data-testid="ptc-tool-elapsed"]').exists()).toBe(false)
    expect(call.find('[data-testid="ptc-tool-bytes"]').exists()).toBe(false)
    expect(call.find('[data-testid="ptc-tool-args"]').exists()).toBe(false)
  })
})

describe('MessageList · PTC 卡片落位', () => {
  function msg(over: Partial<ChatMessage>): ChatMessage {
    return {
      node_id: 1,
      role: 'assistant',
      text: '',
      done: true,
      parent_id: null,
      created_at: 1,
      error: null,
      ...over,
    }
  }

  it('助手消息带 ptc 时渲染结果卡片，用户消息不渲染', () => {
    const wrapper = mount(MessageList, {
      props: {
        messages: [
          msg({ node_id: 1, role: 'user', text: '分析 Action 类型', ptc: fullPtc }),
          msg({ node_id: 2, role: 'assistant', text: '完成', ptc: fullPtc }),
          msg({ node_id: 3, role: 'assistant', text: '普通回答' }),
        ],
        streamingNodeId: null,
        artifacts: {},
      },
    })
    const cards = wrapper.findAll('[data-testid="ptc-result-card"]')
    expect(cards).toHaveLength(1)
    const assistant = wrapper.find('[data-testid="message-assistant"][data-node-id="2"]')
    expect(assistant.find('[data-testid="ptc-result-card"]').exists()).toBe(true)
    expect(assistant.find('[data-testid="ptc-card-title"]').text()).toBe('PTC 程序执行')
    // 普通助手消息与用户消息不受影响
    const plain = wrapper.find('[data-testid="message-assistant"][data-node-id="3"]')
    expect(plain.find('[data-testid="ptc-result-card"]').exists()).toBe(false)
    const user = wrapper.find('[data-testid="message-user"][data-node-id="1"]')
    expect(user.find('[data-testid="ptc-result-card"]').exists()).toBe(false)
  })

  it('带 PTC 卡片的同时保留提示与产物链接', () => {
    const wrapper = mount(MessageList, {
      props: {
        messages: [
          msg({
            node_id: 2,
            role: 'assistant',
            text: '完成',
            ptc: fullPtc,
            warning: '有数字缺少出处',
          }),
        ],
        streamingNodeId: null,
        artifacts: {
          2: [
            {
              id: 'a1',
              title: '报告',
              category: '报告',
              kind: 'md',
              source: 'task_file',
              task_id: 't1',
              path: 'r.md',
              scheme_name: null,
            },
          ],
        },
      },
    })
    expect(wrapper.find('[data-testid="ptc-result-card"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="message-guard-warning"]').text()).toBe('有数字缺少出处')
    expect(wrapper.find('[data-testid="message-artifacts"]').exists()).toBe(true)
  })
})
