<script setup lang="ts">
// 迭代四 · Codex 式 PTC 执行胶囊卡片：
// 默认单行折叠摘要，点击展开后在「调用 / 代码 / 摘要」三标签间切换，避免小字堆叠。
import { computed, ref } from 'vue'
import type { PtcInfo, PtcToolCall } from '@/api/types'

const props = defineProps<{
  ptc: PtcInfo | null | undefined
  defaultOpen?: boolean
}>()

type CardTab = 'calls' | 'code' | 'summary'

const ARGS_PREVIEW_MAX = 120
const open = ref(Boolean(props.defaultOpen))
const activeTab = ref<CardTab>('calls')
const copiedKey = ref<'code' | 'summary' | null>(null)

function isFiniteNumber(value: unknown): value is number {
  return typeof value === 'number' && Number.isFinite(value)
}

function round2(value: number): number {
  return Math.round(value * 100) / 100
}

const info = computed<PtcInfo>(() =>
  props.ptc && typeof props.ptc === 'object' ? props.ptc : {},
)

const toolCalls = computed<PtcToolCall[]>(() => {
  const raw = info.value.tool_calls
  if (!Array.isArray(raw)) return []
  return raw.filter(
    (call): call is PtcToolCall => Boolean(call) && typeof call === 'object',
  )
})

const failedCount = computed(() => toolCalls.value.filter((call) => call.ok === false).length)

const modelRequests = computed(() =>
  isFiniteNumber(info.value.model_requests) ? info.value.model_requests : 0,
)

const totalTokens = computed(() => {
  const usage = info.value.usage
  if (usage && typeof usage === 'object' && isFiniteNumber(usage.total_tokens)) {
    return usage.total_tokens
  }
  return 0
})

const usageTitle = computed(() => {
  const usage = info.value.usage
  if (!usage || typeof usage !== 'object') return undefined
  const parts: string[] = []
  if (isFiniteNumber(usage.prompt_tokens)) parts.push(`输入 ${usage.prompt_tokens}`)
  if (isFiniteNumber(usage.completion_tokens)) parts.push(`输出 ${usage.completion_tokens}`)
  return parts.length ? parts.join(' / ') : undefined
})

const repairs = computed(() =>
  isFiniteNumber(info.value.repairs) ? info.value.repairs : 0,
)

const code = computed(() =>
  typeof info.value.code === 'string' ? info.value.code : '',
)

const codeLines = computed(() => (code.value ? code.value.split('\n').length : 0))

const hasSummary = computed(() => {
  const summary = info.value.summary
  return summary !== undefined && summary !== null
})

const summaryText = computed(() => {
  const summary = info.value.summary
  if (summary === undefined || summary === null) return ''
  try {
    const text = JSON.stringify(summary, null, 2)
    return text === undefined ? String(summary) : text
  } catch {
    return String(summary)
  }
})

const availableTabs = computed<Array<{ key: CardTab; label: string; count?: string }>>(() => {
  const list: Array<{ key: CardTab; label: string; count?: string }> = []
  if (toolCalls.value.length) list.push({ key: 'calls', label: '调用', count: `${toolCalls.value.length}` })
  if (code.value) list.push({ key: 'code', label: '代码', count: `${codeLines.value}` })
  if (hasSummary.value) list.push({ key: 'summary', label: '摘要' })
  return list
})

const currentTab = computed<CardTab>(() => {
  if (availableTabs.value.some((tab) => tab.key === activeTab.value)) return activeTab.value
  return availableTabs.value[0]?.key ?? 'calls'
})

const hasBody = computed(() => availableTabs.value.length > 0)

function toggleOpen(): void {
  if (!hasBody.value) return
  open.value = !open.value
}

function toolName(call: PtcToolCall): string {
  return typeof call.name === 'string' && call.name ? call.name : '(未命名)'
}

function isOk(call: PtcToolCall): boolean {
  return call.ok !== false
}

function argsPreview(call: PtcToolCall): string {
  if (call.args === undefined) return ''
  let text: string
  try {
    text = JSON.stringify(call.args) ?? String(call.args)
  } catch {
    text = String(call.args)
  }
  return text.length > ARGS_PREVIEW_MAX ? `${text.slice(0, ARGS_PREVIEW_MAX)}…` : text
}

function elapsedText(call: PtcToolCall): string {
  return isFiniteNumber(call.elapsed_sec) ? `${round2(call.elapsed_sec)}s` : ''
}

function resultBytesText(call: PtcToolCall): string {
  return isFiniteNumber(call.result_bytes) ? `${call.result_bytes} B` : ''
}

async function copyText(key: 'code' | 'summary', text: string): Promise<void> {
  try {
    await navigator.clipboard?.writeText(text)
    copiedKey.value = key
    window.setTimeout(() => {
      if (copiedKey.value === key) copiedKey.value = null
    }, 1500)
  } catch {
    /* 剪贴板不可用时静默忽略 */
  }
}
</script>

<template>
  <section class="ptc-card" :class="{ 'ptc-card--open': open && hasBody }" data-testid="ptc-result-card">
    <button
      type="button"
      class="ptc-bar"
      :class="{ 'ptc-bar--static': !hasBody }"
      :aria-expanded="hasBody ? open : undefined"
      data-testid="ptc-toggle"
      @click="toggleOpen"
    >
      <span class="ptc-dot" :class="{ 'ptc-dot--fail': failedCount > 0 }" aria-hidden="true" />
      <span class="ptc-bar__title" data-testid="ptc-card-title">PTC 执行</span>

      <span class="ptc-bar__stats">
        <span data-testid="ptc-meta-tool-calls">{{ toolCalls.length }} 次调用</span>
        <span class="sep" aria-hidden="true">·</span>
        <span data-testid="ptc-meta-model-requests">{{ modelRequests }} 次请求</span>
        <span class="sep" aria-hidden="true">·</span>
        <span :title="usageTitle" data-testid="ptc-meta-tokens">{{ totalTokens }} Token</span>
        <span
          v-if="repairs > 0"
          class="ptc-warn"
          data-testid="ptc-meta-repairs"
        >
          修复 {{ repairs }}
        </span>
      </span>

      <span v-if="hasBody" class="ptc-chevron" aria-hidden="true">
        <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
          <path d="m6 4 4 4-4 4" />
        </svg>
      </span>
    </button>

    <div v-if="open && hasBody" class="ptc-body" data-testid="ptc-body">
      <div class="ptc-tabs-row">
        <div class="ptc-tabs" role="tablist" aria-label="PTC 详情">
          <button
            v-for="tab in availableTabs"
            :key="tab.key"
            type="button"
            role="tab"
            :aria-selected="currentTab === tab.key"
            class="ptc-tab"
            :class="{ active: currentTab === tab.key }"
            :data-testid="`ptc-tab-${tab.key}`"
            @click="activeTab = tab.key"
          >
            {{ tab.label }}
            <span v-if="tab.count" class="ptc-tab__count">{{ tab.count }}</span>
          </button>
        </div>

        <button
          v-if="currentTab === 'code' && code"
          type="button"
          class="ptc-copy"
          @click="copyText('code', code)"
        >
          {{ copiedKey === 'code' ? '已复制' : '复制' }}
        </button>
        <button
          v-else-if="currentTab === 'summary' && hasSummary"
          type="button"
          class="ptc-copy"
          @click="copyText('summary', summaryText)"
        >
          {{ copiedKey === 'summary' ? '已复制' : '复制' }}
        </button>
      </div>

      <ol v-if="currentTab === 'calls'" class="ptc-calls" data-testid="ptc-tool-list">
        <li
          v-for="(call, index) in toolCalls"
          :key="`${toolName(call)}-${index}`"
          class="ptc-call"
          data-testid="ptc-tool-call"
          :data-status="isOk(call) ? 'ok' : 'failed'"
        >
          <span
            class="ptc-call__dot"
            :class="isOk(call) ? 'ok' : 'fail'"
            data-testid="ptc-tool-status"
          >{{ isOk(call) ? '成功' : '失败' }}</span>
          <span class="ptc-call__name" data-testid="ptc-tool-name">{{ toolName(call) }}</span>
          <code v-if="argsPreview(call)" class="ptc-call__args" data-testid="ptc-tool-args">
            {{ argsPreview(call) }}
          </code>
          <span class="ptc-call__meta">
            <span v-if="elapsedText(call)" data-testid="ptc-tool-elapsed">{{ elapsedText(call) }}</span>
            <span v-if="resultBytesText(call)" data-testid="ptc-tool-bytes">{{ resultBytesText(call) }}</span>
          </span>
        </li>
      </ol>

      <div v-else-if="currentTab === 'code'" class="ptc-code-wrap" data-testid="ptc-code-details">
        <pre class="ptc-code" data-testid="ptc-code">{{ code }}</pre>
      </div>

      <div v-else-if="currentTab === 'summary'" class="ptc-summary-wrap" data-testid="ptc-summary-details">
        <pre class="ptc-summary" data-testid="ptc-summary">{{ summaryText }}</pre>
      </div>
    </div>
  </section>
</template>

<style scoped>
.ptc-card {
  align-self: stretch;
  width: 100%;
  max-width: 100%;
  margin-top: 8px;
  border: 1px solid rgba(255, 255, 255, 0.8);
  border-radius: 16px;
  background: rgba(255, 255, 255, 0.66);
  box-shadow: 0 1px 0 rgba(255, 255, 255, 0.85) inset, 0 4px 16px rgba(15, 23, 42, 0.045);
  backdrop-filter: blur(22px) saturate(180%);
  -webkit-backdrop-filter: blur(22px) saturate(180%);
  box-sizing: border-box;
  overflow: hidden;
  transition: background 0.16s ease, box-shadow 0.16s ease;
}
.ptc-card--open {
  background: rgba(255, 255, 255, 0.78);
  box-shadow: 0 1px 0 rgba(255, 255, 255, 0.9) inset, 0 10px 28px rgba(15, 23, 42, 0.07);
}
.ptc-bar {
  width: 100%;
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 11px 14px;
  border: 0;
  background: transparent;
  color: var(--text, #111318);
  font: inherit;
  text-align: left;
  cursor: pointer;
}
.ptc-bar--static {
  cursor: default;
}
.ptc-bar:not(.ptc-bar--static):hover {
  background: rgba(255, 255, 255, 0.45);
}
.ptc-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  flex: 0 0 8px;
  background: #1f9d68;
  box-shadow: 0 0 0 3px rgba(31, 157, 104, 0.14);
}
.ptc-dot--fail {
  background: #d12c3e;
  box-shadow: 0 0 0 3px rgba(209, 44, 62, 0.14);
}
.ptc-bar__title {
  font-size: 13.5px;
  font-weight: 600;
  white-space: nowrap;
}
.ptc-bar__stats {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
  color: var(--text-3, #6d7485);
  font-size: 13px;
  font-variant-numeric: tabular-nums;
  min-width: 0;
}
.ptc-bar__stats .sep {
  opacity: 0.45;
}
.ptc-warn {
  padding: 1px 7px;
  border-radius: 999px;
  background: var(--amber-bg, rgba(245, 158, 11, 0.12));
  color: var(--amber, #a5650a);
  font-size: 12px;
  font-weight: 600;
}
.ptc-chevron {
  margin-left: auto;
  width: 16px;
  height: 16px;
  flex: 0 0 16px;
  color: var(--text-4, #949baa);
  transition: transform 0.18s ease;
}
.ptc-card--open .ptc-chevron {
  transform: rotate(90deg);
}
.ptc-chevron svg {
  display: block;
  width: 16px;
  height: 16px;
}
.ptc-body {
  border-top: 1px solid var(--border, rgba(15, 23, 42, 0.075));
  padding: 10px 14px 14px;
}
.ptc-tabs-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  margin-bottom: 10px;
}
.ptc-tabs {
  display: inline-flex;
  gap: 2px;
  padding: 3px;
  border-radius: 999px;
  background: var(--surface-2, rgba(15, 23, 42, 0.045));
}
.ptc-tab {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  border: 0;
  border-radius: 999px;
  background: transparent;
  color: var(--text-2, #4a5060);
  padding: 4px 11px;
  font-size: 12.5px;
  cursor: pointer;
  transition: all 0.15s ease;
}
.ptc-tab.active {
  background: #fff;
  color: var(--text, #111318);
  font-weight: 600;
  box-shadow: 0 1px 3px rgba(15, 23, 42, 0.08);
}
.ptc-tab__count {
  font-size: 11.5px;
  color: var(--text-4, #949baa);
  font-variant-numeric: tabular-nums;
}
.ptc-copy {
  border: 1px solid var(--border, rgba(15, 23, 42, 0.08));
  border-radius: 999px;
  background: rgba(255, 255, 255, 0.72);
  color: var(--text-2, #4a5060);
  padding: 3px 10px;
  font-size: 12px;
  cursor: pointer;
}
.ptc-copy:hover {
  color: var(--text, #111318);
  background: #fff;
}
.ptc-calls {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 4px;
  max-height: 280px;
  overflow: auto;
}
.ptc-call {
  display: grid;
  grid-template-columns: auto auto minmax(0, 1fr) auto;
  align-items: center;
  gap: 10px;
  padding: 7px 10px;
  border-radius: 10px;
  background: rgba(15, 23, 42, 0.025);
  font-size: 12.5px;
}
.ptc-call__dot {
  padding: 1px 7px;
  border-radius: 999px;
  font-size: 11.5px;
  font-weight: 600;
  white-space: nowrap;
}
.ptc-call__dot.ok {
  background: var(--mint-bg, rgba(31, 157, 104, 0.11));
  color: var(--mint, #1f9d68);
}
.ptc-call__dot.fail {
  background: var(--danger-bg, rgba(209, 44, 62, 0.09));
  color: var(--danger, #d12c3e);
}
.ptc-call__name {
  font-family: var(--mono, monospace);
  font-weight: 600;
  color: var(--text, #111318);
  white-space: nowrap;
}
.ptc-call__args {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-family: var(--mono, monospace);
  font-size: 12px;
  color: var(--text-3, #6d7485);
}
.ptc-call__meta {
  display: inline-flex;
  gap: 8px;
  color: var(--text-3, #6d7485);
  font-size: 12px;
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}
.ptc-code,
.ptc-summary {
  margin: 0;
  padding: 14px 16px;
  max-height: 300px;
  overflow: auto;
  border-radius: 12px;
  font-family: var(--mono, monospace);
  font-size: 12.5px;
  line-height: 1.65;
  tab-size: 2;
}
.ptc-code {
  background: #111318;
  color: #e6eaf2;
  white-space: pre;
}
.ptc-summary {
  background: rgba(15, 23, 42, 0.035);
  color: var(--text, #111318);
  white-space: pre-wrap;
  word-break: break-word;
}
@media (max-width: 640px) {
  .ptc-call {
    grid-template-columns: auto minmax(0, 1fr);
    gap: 6px 8px;
  }
  .ptc-call__args,
  .ptc-call__meta {
    grid-column: 1 / -1;
  }
}
</style>
