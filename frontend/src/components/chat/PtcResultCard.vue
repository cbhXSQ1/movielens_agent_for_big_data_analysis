<script setup lang="ts">
// 迭代四 · PTC 回合结果卡片：展示模型生成的程序、回传模型的 JSON 摘要、
// 子进程里实际发生的工具调用与用量。所有字段均可缺席（旧数据 / 降级响应），
// 缺省时按 0 / 空列表呈现，不抛错。
import { computed } from 'vue'
import type { PtcInfo, PtcToolCall } from '@/api/types'

const props = defineProps<{
  ptc: PtcInfo | null | undefined
}>()

const ARGS_PREVIEW_MAX = 120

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

const repairs = computed(() =>
  isFiniteNumber(info.value.repairs) ? info.value.repairs : 0,
)

const code = computed(() =>
  typeof info.value.code === 'string' ? info.value.code : '',
)

const codeLines = computed(() => (code.value ? code.value.split('\n').length : 0))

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

const hasSummary = computed(() => {
  const summary = info.value.summary
  return summary !== undefined && summary !== null
})

function toolName(call: PtcToolCall): string {
  return typeof call.name === 'string' && call.name ? call.name : '(未命名工具)'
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
  if (text.length > ARGS_PREVIEW_MAX) {
    return `${text.slice(0, ARGS_PREVIEW_MAX)}…`
  }
  return text
}

function elapsedText(call: PtcToolCall): string {
  return isFiniteNumber(call.elapsed_sec) ? `${round2(call.elapsed_sec)}s` : ''
}

function resultBytesText(call: PtcToolCall): string {
  return isFiniteNumber(call.result_bytes) ? `${call.result_bytes} B` : ''
}
</script>

<template>
  <section class="ptc-card" data-testid="ptc-result-card">
    <header class="ptc-card__head">
      <span class="ptc-card__title" data-testid="ptc-card-title">PTC 程序执行</span>
      <span class="ptc-badges">
        <span class="ptc-badge" data-testid="ptc-meta-tool-calls">
          工具调用 {{ toolCalls.length }} 次
        </span>
        <span class="ptc-badge" data-testid="ptc-meta-model-requests">
          模型请求 {{ modelRequests }} 次
        </span>
        <span class="ptc-badge" data-testid="ptc-meta-tokens">
          总 Token {{ totalTokens }}
        </span>
        <span
          v-if="repairs > 0"
          class="ptc-badge ptc-badge--warn"
          data-testid="ptc-meta-repairs"
        >
          修复 {{ repairs }} 次
        </span>
      </span>
    </header>

    <ol v-if="toolCalls.length" class="ptc-tools" data-testid="ptc-tool-list">
      <li
        v-for="(call, index) in toolCalls"
        :key="`${toolName(call)}-${index}`"
        class="ptc-tool"
        data-testid="ptc-tool-call"
        :data-status="isOk(call) ? 'ok' : 'failed'"
      >
        <span
          class="ptc-tool__status"
          :class="isOk(call) ? 'ptc-tool__status--ok' : 'ptc-tool__status--failed'"
          data-testid="ptc-tool-status"
        >
          {{ isOk(call) ? '✓ 成功' : '✗ 失败' }}
        </span>
        <span class="ptc-tool__name" data-testid="ptc-tool-name">{{ toolName(call) }}</span>
        <span v-if="elapsedText(call)" class="ptc-tool__meta" data-testid="ptc-tool-elapsed">
          {{ elapsedText(call) }}
        </span>
        <span
          v-if="resultBytesText(call)"
          class="ptc-tool__meta"
          data-testid="ptc-tool-bytes"
        >
          {{ resultBytesText(call) }}
        </span>
        <code v-if="argsPreview(call)" class="ptc-tool__args" data-testid="ptc-tool-args">
          {{ argsPreview(call) }}
        </code>
      </li>
    </ol>

    <details v-if="code" class="ptc-section" data-testid="ptc-code-details">
      <summary class="ptc-section__summary">
        生成的 Python 程序
        <span class="ptc-section__hint">{{ codeLines }} 行</span>
      </summary>
      <pre class="ptc-code" data-testid="ptc-code">{{ code }}</pre>
    </details>

    <details v-if="hasSummary" class="ptc-section" data-testid="ptc-summary-details">
      <summary class="ptc-section__summary">
        回传模型的 JSON 摘要
        <span class="ptc-section__hint">模型只看到这段摘要，看不到原始数据</span>
      </summary>
      <pre class="ptc-summary" data-testid="ptc-summary">{{ summaryText }}</pre>
    </details>
  </section>
</template>

<style scoped>
.ptc-card {
  align-self: stretch;
  max-width: 100%;
  margin-top: 8px;
  padding: 12px 14px;
  border: 1px solid var(--border, #e5e7ef);
  border-radius: var(--r-md, 13px);
  background: var(--surface, #ffffff);
  box-shadow: var(--shadow-card, 0 1px 2px rgba(29, 30, 34, 0.03));
  font-size: var(--fs-sm, 13px);
  color: var(--text, #1d1e22);
  box-sizing: border-box;
  overflow: hidden;
}
.ptc-card__head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}
.ptc-card__title {
  font-weight: 600;
  font-size: var(--fs-md, 14px);
  color: var(--text, #1d1e22);
}
.ptc-badges {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}
.ptc-badge {
  display: inline-flex;
  align-items: center;
  padding: 2px 8px;
  border-radius: 999px;
  background: var(--surface-2, #eff1f7);
  color: var(--text-2, #5f6472);
  font-size: var(--fs-xs, 12px);
  line-height: 1.6;
  white-space: nowrap;
}
.ptc-badge--warn {
  background: var(--amber-bg, #fff3dd);
  color: var(--amber, #a5650a);
}
.ptc-tools {
  list-style: none;
  margin: 10px 0 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.ptc-tool {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px 8px;
  padding: 6px 9px;
  border-radius: var(--r-sm, 9px);
  background: var(--surface-2, #eff1f7);
  min-width: 0;
}
.ptc-tool__status {
  flex: 0 0 auto;
  padding: 1px 6px;
  border-radius: 999px;
  font-size: var(--fs-xs, 12px);
  font-weight: 500;
}
.ptc-tool__status--ok {
  background: var(--mint-bg, #e2f4eb);
  color: var(--mint, #279268);
}
.ptc-tool__status--failed {
  background: var(--danger-bg, #fdebea);
  color: var(--danger, #c0392b);
}
.ptc-tool__name {
  font-family: var(--mono, "Cascadia Code", Consolas, monospace);
  font-size: var(--fs-xs, 12px);
  font-weight: 600;
  color: var(--text, #1d1e22);
  word-break: break-all;
}
.ptc-tool__meta {
  color: var(--text-3, #6e7280);
  font-size: var(--fs-xs, 12px);
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}
.ptc-tool__args {
  flex: 1 1 100%;
  min-width: 0;
  display: block;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-family: var(--mono, "Cascadia Code", Consolas, monospace);
  font-size: var(--fs-xs, 12px);
  color: var(--text-2, #5f6472);
}
.ptc-section {
  margin-top: 10px;
  border: 1px solid var(--border, #e5e7ef);
  border-radius: var(--r-sm, 9px);
  background: var(--surface, #ffffff);
  overflow: hidden;
}
.ptc-section__summary {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  padding: 7px 10px;
  cursor: pointer;
  font-size: var(--fs-sm, 13px);
  font-weight: 500;
  color: var(--text, #1d1e22);
  background: var(--surface, #ffffff);
  user-select: none;
}
.ptc-section[open] .ptc-section__summary {
  border-bottom: 1px solid var(--border, #e5e7ef);
}
.ptc-section__hint {
  color: var(--text-3, #6e7280);
  font-size: var(--fs-xs, 12px);
  font-weight: 400;
}
.ptc-code,
.ptc-summary {
  margin: 0;
  padding: 10px 12px;
  max-height: 280px;
  overflow: auto;
  background: var(--surface-2, #eff1f7);
  color: var(--text, #1d1e22);
  font-family: var(--mono, "Cascadia Code", Consolas, monospace);
  font-size: var(--fs-xs, 12px);
  line-height: 1.55;
  tab-size: 2;
}
.ptc-code {
  white-space: pre;
  overflow-x: auto;
}
.ptc-summary {
  max-height: 220px;
  white-space: pre-wrap;
  word-break: break-word;
}
</style>
