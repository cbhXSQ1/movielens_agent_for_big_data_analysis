<script setup lang="ts">
// 新前端 · 中栏「对话」标签。
// 输入区结构按原型：模式/档位在输入卡片外，卡片内只有 textarea + 渐变发送键；
// 手动模式时思考胶囊置灰、发送键隐藏、卡片内换工具表单。
// 视觉基线：docs/frontend/new-frontend-demo.html 的 .composer-wrap
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { storeToRefs } from 'pinia'
import MessageList from '@/components/chat/MessageList.vue'
import OfflineToolForm from '@/components/chat/OfflineToolForm.vue'
import { useArtifactsStore } from '@/stores/artifacts'
import { useChatStore } from '@/stores/chat'
import { useConversationsStore } from '@/stores/conversations'
import { useCenterTabsStore } from '@/stores/centerTabs'
import { useSettingsStore } from '@/stores/settings'
import { useUiStore } from '@/stores/ui'
import { useResultTabNav } from '@/composables/useResultTabNav'
import { openArtifactTab } from '@/components/centerTabViews'
import type { AgentMode, ArtifactRef, NodeId, ReasoningEffort } from '@/api/types'

const chat = useChatStore()
const conversations = useConversationsStore()
const artifacts = useArtifactsStore()
const centerTabs = useCenterTabsStore()
const settings = useSettingsStore()
const ui = useUiStore()
const nav = useResultTabNav()

const { visibleMessages, streamingNodeId, lastError, artifactIdsByNode } =
  storeToRefs(chat)
const { currentId } = storeToRefs(conversations)

const messageArtifacts = computed<Record<NodeId, ArtifactRef[]>>(() => {
  const cid = currentId.value
  const map: Record<NodeId, ArtifactRef[]> = {}
  for (const [nodeId, ids] of Object.entries(artifactIdsByNode.value)) {
    const refs = ids
      .map((id) => artifacts.find(cid, id))
      .filter((a): a is ArtifactRef => a !== null)
    if (refs.length) map[Number(nodeId)] = refs
  }
  return map
})

const mode = ref<AgentMode>('llm')
const text = ref('')
const submitError = ref<string | null>(null)
const offlineForm = ref<InstanceType<typeof OfflineToolForm> | null>(null)

type ReasoningLevel = 'default' | ReasoningEffort

const REASONING_STORAGE_KEY = 'movielens.reasoning.level'
const REASONING_EFFORT: Record<ReasoningLevel, ReasoningEffort | undefined> = {
  default: undefined,
  low: 'low',
  medium: 'medium',
  high: 'high',
}

function readReasoningLevel(): ReasoningLevel {
  try {
    if (typeof localStorage === 'undefined') return 'default'
    const raw = localStorage.getItem(REASONING_STORAGE_KEY)
    if (raw === 'low' || raw === 'medium' || raw === 'high') return raw
  } catch {
    /* 存储不可用时回落默认 */
  }
  return 'default'
}

const reasoning = ref<ReasoningLevel>(readReasoningLevel())
const reasoningEffort = computed(() => REASONING_EFFORT[reasoning.value])
const thinkPopOpen = ref(false)
const thinkPopAlign = ref<{ openDown: boolean; alignLeft: boolean }>({
  openDown: false,
  alignLeft: false,
})
const thinkWrapEl = ref<HTMLElement | null>(null)
const inputEl = ref<HTMLTextAreaElement | null>(null)

function updateThinkPopPlacement(): void {
  const el = thinkWrapEl.value
  if (!el) return
  const rect = el.getBoundingClientRect()
  thinkPopAlign.value = {
    openDown: showHero.value || rect.top < 200,
    alignLeft: rect.right < 290,
  }
}

function toggleThinkPop(): void {
  if (mode.value === 'offline') return
  const next = !thinkPopOpen.value
  if (next) updateThinkPopPlacement()
  thinkPopOpen.value = next
}

function onDocumentPointerDown(event: PointerEvent): void {
  if (!thinkPopOpen.value) return
  const target = event.target as Node | null
  if (target && thinkWrapEl.value?.contains(target)) return
  thinkPopOpen.value = false
}

function onDocumentKeyDown(event: KeyboardEvent): void {
  if (thinkPopOpen.value && event.key === 'Escape') {
    thinkPopOpen.value = false
  }
}

onMounted(() => {
  document.addEventListener('pointerdown', onDocumentPointerDown)
  document.addEventListener('keydown', onDocumentKeyDown)
})

onBeforeUnmount(() => {
  document.removeEventListener('pointerdown', onDocumentPointerDown)
  document.removeEventListener('keydown', onDocumentKeyDown)
})

const REASONING_LEVELS: readonly ReasoningLevel[] = ['default', 'low', 'medium', 'high']
const sliderTrackEl = ref<HTMLElement | null>(null)
const sliderDragging = ref(false)
const sliderPct = ref((Math.max(0, REASONING_LEVELS.indexOf(reasoning.value)) / 3) * 100)

watch(reasoning, (level) => {
  if (sliderDragging.value) return
  sliderPct.value = (Math.max(0, REASONING_LEVELS.indexOf(level)) / 3) * 100
})

function pctFromClientX(clientX: number): number {
  const el = sliderTrackEl.value
  if (!el) return sliderPct.value
  const rect = el.getBoundingClientRect()
  if (rect.width <= 0) return sliderPct.value
  return Math.min(100, Math.max(0, ((clientX - rect.left) / rect.width) * 100))
}

function nearestLevel(pct: number): ReasoningLevel {
  const idx = Math.min(3, Math.max(0, Math.round((pct / 100) * 3)))
  return REASONING_LEVELS[idx] ?? 'default'
}

function onSliderPointerDown(event: PointerEvent): void {
  const el = sliderTrackEl.value
  if (!el) return
  sliderDragging.value = true
  el.setPointerCapture?.(event.pointerId)
  const pct = pctFromClientX(event.clientX)
  sliderPct.value = pct
  reasoning.value = nearestLevel(pct)
}

function onSliderPointerMove(event: PointerEvent): void {
  if (!sliderDragging.value) return
  const pct = pctFromClientX(event.clientX)
  sliderPct.value = pct
  reasoning.value = nearestLevel(pct)
}

function finishSliderDrag(event: PointerEvent): void {
  if (!sliderDragging.value) return
  const pct = pctFromClientX(event.clientX)
  const level = nearestLevel(pct)
  sliderDragging.value = false
  reasoning.value = level
  sliderPct.value = (Math.max(0, REASONING_LEVELS.indexOf(level)) / 3) * 100
  sliderTrackEl.value?.releasePointerCapture?.(event.pointerId)
}

function onSliderKeyDown(event: KeyboardEvent): void {
  const cur = Math.max(0, REASONING_LEVELS.indexOf(reasoning.value))
  if (event.key === 'ArrowRight' || event.key === 'ArrowUp') {
    event.preventDefault()
    reasoning.value = REASONING_LEVELS[Math.min(3, cur + 1)] ?? 'high'
  } else if (event.key === 'ArrowLeft' || event.key === 'ArrowDown') {
    event.preventDefault()
    reasoning.value = REASONING_LEVELS[Math.max(0, cur - 1)] ?? 'default'
  } else if (event.key === 'Home') {
    event.preventDefault()
    reasoning.value = 'default'
  } else if (event.key === 'End') {
    event.preventDefault()
    reasoning.value = 'high'
  }
}

const REASONING_LABEL: Record<ReasoningLevel, string> = {
  default: '默认',
  low: '低',
  medium: '中',
  high: '高',
}

watch(reasoning, (value) => {
  try {
    if (typeof localStorage !== 'undefined') {
      localStorage.setItem(REASONING_STORAGE_KEY, value)
    }
  } catch {
    /* 存储不可用时静默忽略 */
  }
})

const hasConversation = computed(() => currentId.value !== null)
const llmUnconfigured = computed(
  () => (mode.value === 'llm' || mode.value === 'ptc') && !settings.hasOverride,
)
const showHero = computed(() => visibleMessages.value.length === 0)
const canSend = computed(() => text.value.trim().length > 0 && !chat.sending)
const errorText = computed(() => {
  if (submitError.value) return submitError.value
  if (lastError.value) return `${lastError.value.code}：${lastError.value.message}`
  return null
})

const QUICK_CHIPS = [
  {
    label: 'Action 降维',
    prompt: '请对 Action 类型的偏好用户执行专项降维评估（任务 2.1）。调用 iter4_reduce_genre，genre=Action，并总结关键指标。',
  },
  {
    label: '十类批量聚类',
    prompt: '请对十种电影类型（Action、Adventure、Animation、Comedy、Crime、Drama、Horror、Romance、Sci-Fi、Thriller）依次调用 iter4_cluster_genre（任务 3.2），汇总结果表与总体结论。',
  },
]

function openIter4Report(): void {
  onResultNavigate('iter4')
}

const streamEl = ref<HTMLElement | null>(null)

function scrollStreamToBottom(): void {
  const el = streamEl.value
  if (!el) return
  el.scrollTop = el.scrollHeight
}

watch(
  [visibleMessages, streamingNodeId, messageArtifacts, showHero],
  () => {
    void nextTick(scrollStreamToBottom)
  },
  { deep: true, flush: 'post' },
)

function describeError(err: unknown): string {
  return err instanceof Error ? err.message : String(err)
}

async function ensureConversation(): Promise<string | null> {
  if (conversations.currentId) return conversations.currentId
  // 标题留空：由首条消息自动命名（后端持久化 + 本地乐观上屏），
  // 不再一律叫「新对话」或「未命名对话」。
  const conv = await conversations.createAndOpen()
  return conv?.conversation_id ?? null
}

async function sendModel(): Promise<void> {
  const content = text.value.trim()
  if (!content) return
  const activeMode: AgentMode = mode.value === 'ptc' ? 'ptc' : 'llm'
  submitError.value = null
  try {
    const cid = await ensureConversation()
    if (!cid) {
      submitError.value = '无法创建对话'
      return
    }
    text.value = ''
    void nextTick(() => syncInputHeight())
    conversations.autoTitleFrom(content)
    await chat.send(cid, activeMode, {
      text: content,
      ...(reasoningEffort.value
        ? { reasoning_effort: reasoningEffort.value }
        : {}),
    })
  } catch (err) {
    submitError.value = describeError(err)
  }
}

async function sendOffline(payload: {
  tool: string
  params: Record<string, unknown>
}): Promise<void> {
  submitError.value = null
  try {
    const cid = await ensureConversation()
    if (!cid) {
      submitError.value = '无法创建对话'
      offlineForm.value?.failSubmit('无法创建对话')
      return
    }
    await chat.send(cid, 'offline', {
      tool: payload.tool,
      params: payload.params,
      text: `手动调用：${payload.tool}`,
    })
    conversations.autoTitleFrom(`手动调用 ${payload.tool}`)
    offlineForm.value?.completeSubmit()
  } catch (err) {
    submitError.value = describeError(err)
    offlineForm.value?.failSubmit(submitError.value ?? undefined)
  }
}

function onEnter(): void {
  if ((mode.value === 'llm' || mode.value === 'ptc') && canSend.value) {
    void sendModel()
  }
}

function onResultNavigate(tab: string): void {
  nav?.(tab)
}

function onOpenArtifact(artifact: ArtifactRef): void {
  const tab = openArtifactTab(artifact)
  centerTabs.open(tab)
  const cid = currentId.value
  if (cid) artifacts.openTab(cid, artifact.id)
  onResultNavigate(tab.key)
}

function selectMode(next: AgentMode): void {
  mode.value = next
  if (next === 'offline') {
    thinkPopOpen.value = false
    nextTick(() => offlineForm.value?.$el?.focus?.())
  }
}

function selectReasoning(level: ReasoningLevel): void {
  reasoning.value = level
  thinkPopOpen.value = false
}

function syncInputHeight(el: HTMLTextAreaElement | null = inputEl.value): void {
  if (!el) return
  el.style.height = 'auto'
  const next = Math.min(130, el.scrollHeight)
  el.style.height = `${Math.max(38, next)}px`
  el.style.overflowY = el.scrollHeight > 130 ? 'auto' : 'hidden'
}

function onChip(chipText: string): void {
  text.value = chipText
  void nextTick(() => {
    const el = inputEl.value ?? document.querySelector<HTMLTextAreaElement>('#chatInput')
    if (el) {
      el.value = chipText
      syncInputHeight(el)
      el.focus()
    }
  })
}

function onInputGrow(event: Event): void {
  const el = event.target as HTMLTextAreaElement
  text.value = el.value
  syncInputHeight(el)
}
</script>

<template>
  <div
    class="chat-view"
    :class="{ 'chat-view--hero': showHero }"
    data-testid="view-chat"
  >
    <div v-if="!showHero" ref="streamEl" class="chat-scroll">
      <div class="chat-col">
        <MessageList
          :messages="visibleMessages"
          :streaming-node-id="streamingNodeId"
          :artifacts="messageArtifacts"
          @open-artifact="onOpenArtifact"
        />
      </div>
    </div>

    <div class="composer-wrap">
      <div v-if="showHero" class="chat-view__hero">
        <h2 class="chat-view__welcome" data-testid="chat-welcome">
          有什么可以帮你？
        </h2>
      </div>

      <div class="composer-tools">
        <div class="seg" data-testid="chat-mode">
          <button
            type="button"
            :class="{ active: mode === 'llm' }"
            title="由大模型自动选择并调用工具"
            data-testid="chat-mode-llm"
            @click="selectMode('llm')"
          >
            <svg class="mini" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
              <path d="M13 2 4 14h7l-1 8 9-12h-7l1-8Z" />
            </svg>
            自动
          </button>
          <button
            type="button"
            :class="{ active: mode === 'offline' }"
            title="手动选择工具并填写参数"
            data-testid="chat-mode-offline"
            @click="selectMode('offline')"
          >
            <svg class="mini" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
              <path d="M9 2v6M15 2v6M6 8h12v3a6 6 0 0 1-12 0V8ZM12 17v5" />
            </svg>
            手动
          </button>
          <button
            type="button"
            :class="{ active: mode === 'ptc' }"
            title="模型生成 Python 程序编排调用全部工具，仅回传摘要"
            data-testid="chat-mode-ptc"
            @click="selectMode('ptc')"
          >
            <svg class="mini" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
              <path d="m8 6-6 6 6 6M16 6l6 6-6 6M14 4l-4 16" />
            </svg>
            PTC
          </button>
        </div>
        <div ref="thinkWrapEl" class="think-wrap" data-testid="chat-reasoning">
          <button
            type="button"
            class="think-pill"
            :class="{ dimmed: mode === 'offline' }"
            :aria-expanded="thinkPopOpen"
            aria-haspopup="dialog"
            data-testid="chat-reasoning-pill"
            @click="toggleThinkPop"
          >
            <span class="lv-bars" aria-hidden="true"><i></i><i></i><i></i></span>
            思考 <b>{{ REASONING_LABEL[reasoning] }}</b>
          </button>
          <div
            class="think-pop"
            :class="{
              show: thinkPopOpen,
              'think-pop--down': thinkPopAlign.openDown,
              'think-pop--left': thinkPopAlign.alignLeft,
            }"
            role="dialog"
            aria-label="思考强度"
          >
            <div class="think-head">
              <span>思考强度</span>
              <span class="think-cur">{{ REASONING_LABEL[reasoning] }}</span>
            </div>
            <div
              ref="sliderTrackEl"
              class="think-track-area"
              :class="{ dragging: sliderDragging }"
              role="slider"
              tabindex="0"
              aria-label="拖动调整思考强度"
              :aria-valuemin="0"
              :aria-valuemax="3"
              :aria-valuenow="REASONING_LEVELS.indexOf(reasoning)"
              :aria-valuetext="REASONING_LABEL[reasoning]"
              data-testid="chat-reasoning-slider"
              @pointerdown="onSliderPointerDown"
              @pointermove="onSliderPointerMove"
              @pointerup="finishSliderDrag"
              @pointercancel="finishSliderDrag"
              @keydown="onSliderKeyDown"
            >
              <div class="think-track">
                <div class="think-fill" :style="{ width: `${sliderPct}%` }" />
                <span
                  v-for="(lv, idx) in REASONING_LEVELS"
                  :key="lv"
                  class="think-stop"
                  :class="{ passed: (idx / 3) * 100 <= sliderPct }"
                  :style="{ left: `${(idx / 3) * 100}%` }"
                  aria-hidden="true"
                />
                <span
                  class="think-thumb"
                  :style="{ left: `${sliderPct}%` }"
                  aria-hidden="true"
                />
              </div>
            </div>
            <div class="think-ticks" role="listbox">
              <button
                v-for="lv in REASONING_LEVELS"
                :key="lv"
                type="button"
                class="think-tick"
                :class="{ on: reasoning === lv }"
                role="option"
                :aria-selected="reasoning === lv"
                :data-testid="`chat-reasoning-${lv}`"
                @click="selectReasoning(lv)"
              >
                {{ REASONING_LABEL[lv] }}
              </button>
            </div>
          </div>
        </div>
      </div>

      <div v-if="showHero" class="chips">
        <button
          v-for="chip in QUICK_CHIPS"
          :key="chip.label"
          type="button"
          class="chip"
          @click="onChip(chip.prompt)"
        >
          {{ chip.label }}
        </button>
        <button
          type="button"
          class="chip chip--accent"
          data-testid="open-iter4-chip"
          @click="openIter4Report"
        >
          PTC 实验对比 ↗
        </button>
      </div>

      <div class="composer" data-testid="chat-composer">
        <div v-if="mode !== 'offline'" class="llm-composer">
          <textarea
            id="chatInput"
            ref="inputEl"
            v-model="text"
            rows="1"
            :placeholder="mode === 'ptc'
              ? '输入任务，由 PTC 写程序编排工具…'
              : '输入任务…'"
            data-testid="chat-input"
            @keydown.enter.ctrl.exact.prevent="onEnter"
            @keydown.enter.meta.exact.prevent="onEnter"
            @input="onInputGrow"
          />
        </div>
        <OfflineToolForm
          v-else
          ref="offlineForm"
          data-testid="offline-tool-form"
          @submit="sendOffline"
        />
        <button
          v-if="mode !== 'offline'"
          type="button"
          class="send"
          :disabled="!canSend"
          :data-loading="chat.sending"
          aria-label="发送"
          data-testid="chat-send"
          @click="sendModel"
        >
          <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
            <path d="M12 19V5" />
            <path d="M5 12l7-7 7 7" />
          </svg>
        </button>
      </div>

      <div class="chat-meta-row">
        <span v-if="mode === 'ptc'" class="chat-meta-item" data-testid="chat-ptc-hint">
          PTC · 编排全部工具，仅回传摘要
        </span>
        <span v-if="!hasConversation" class="chat-meta-item" data-testid="chat-no-conversation">
          {{ mode === 'offline' ? '选择工具后提交' : 'Ctrl + Enter 发送' }}
        </span>
        <span v-else class="chat-meta-item">
          {{ mode === 'offline' ? '选择工具后提交' : 'Ctrl + Enter 发送' }}
        </span>
        <button
          v-if="llmUnconfigured"
          type="button"
          class="chat-meta-link"
          data-testid="chat-llm-unconfigured"
          @click="ui.openSettings()"
        >
          未配模型 · 设置
        </button>
      </div>

      <p v-if="errorText" class="chat-view__error" data-testid="chat-error">
        {{ errorText }}
      </p>
    </div>
  </div>
</template>

<style scoped>
.chat-view {
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 0;
}
.chat-view--hero {
  justify-content: center;
}
.chat-view__hero {
  text-align: center;
  margin-bottom: 22px;
}
.chat-view__welcome {
  margin: 0;
  font-size: 26px;
  font-weight: 600;
  letter-spacing: -0.02em;
  color: var(--text);
}
.chips .chip--accent {
  border-color: rgba(99, 102, 241, 0.28);
  background: rgba(99, 102, 241, 0.06);
  color: #4338ca;
  font-weight: 500;
}
.chips .chip--accent:hover {
  border-color: rgba(99, 102, 241, 0.5);
  background: rgba(99, 102, 241, 0.11);
}
.chat-meta-row {
  max-width: 720px;
  margin: 10px auto 0;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: center;
  gap: 4px 14px;
  font-size: 12.5px;
  color: var(--text-4);
}
.chat-meta-item {
  white-space: nowrap;
}
.chat-meta-link {
  border: 0;
  padding: 0;
  background: transparent;
  color: var(--text-3);
  font-size: 12.5px;
  text-decoration: underline;
  text-underline-offset: 2px;
  cursor: pointer;
}
.chat-meta-link:hover {
  color: var(--purple);
}
.think-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 12px;
  font-size: 13px;
  font-weight: 600;
  color: var(--text);
}
.think-cur {
  font-size: 12.5px;
  font-weight: 600;
  color: var(--purple);
}
.think-track-area {
  position: relative;
  padding: 12px 10px 14px;
  cursor: pointer;
  touch-action: none;
  user-select: none;
  outline: none;
}
.think-track-area:focus-visible .think-thumb {
  box-shadow: 0 0 0 4px rgba(10, 132, 255, 0.2), 0 2px 8px rgba(15, 23, 42, 0.18);
}
.think-track {
  position: relative;
  height: 6px;
  border-radius: 999px;
  background: rgba(15, 23, 42, 0.08);
}
.think-fill {
  position: absolute;
  left: 0;
  top: 0;
  bottom: 0;
  border-radius: 999px;
  background: linear-gradient(90deg, #5e5ce6 0%, #0a84ff 100%);
  transition: width 0.28s cubic-bezier(0.22, 1, 0.36, 1);
}
.think-stop {
  position: absolute;
  top: 50%;
  width: 6px;
  height: 6px;
  border-radius: 50%;
  transform: translate(-50%, -50%);
  background: rgba(15, 23, 42, 0.14);
  transition: background 0.18s ease;
}
.think-stop.passed {
  background: rgba(255, 255, 255, 0.85);
}
.think-thumb {
  position: absolute;
  top: 50%;
  width: 20px;
  height: 20px;
  border-radius: 50%;
  background: #ffffff;
  border: 0.5px solid rgba(15, 23, 42, 0.1);
  box-shadow: 0 1px 2px rgba(15, 23, 42, 0.08), 0 4px 12px rgba(15, 23, 42, 0.16);
  transform: translate(-50%, -50%);
  transition: left 0.28s cubic-bezier(0.22, 1, 0.36, 1), transform 0.16s cubic-bezier(0.22, 1, 0.36, 1);
  will-change: left, transform;
}
.think-track-area:hover .think-thumb {
  transform: translate(-50%, -50%) scale(1.06);
}
.think-track-area.dragging {
  cursor: grabbing;
}
.think-track-area.dragging .think-fill,
.think-track-area.dragging .think-thumb {
  transition: none;
}
.think-track-area.dragging .think-thumb {
  transform: translate(-50%, -50%) scale(1.14);
  box-shadow: 0 2px 4px rgba(15, 23, 42, 0.1), 0 8px 20px rgba(15, 23, 42, 0.2);
}
.think-ticks {
  display: grid;
  grid-template-columns: repeat(4, 1fr);
  gap: 2px;
}
.think-tick {
  border: 0;
  border-radius: 8px;
  background: transparent;
  color: var(--text-3);
  padding: 4px 0;
  font-size: 12px;
  font-weight: 500;
  text-align: center;
  cursor: pointer;
  transition: all 0.14s ease;
}
.think-tick:hover {
  color: var(--text);
  background: rgba(15, 23, 42, 0.04);
}
.think-tick.on {
  color: var(--text);
  font-weight: 600;
  background: rgba(15, 23, 42, 0.06);
}
.chat-view__error {
  max-width: 720px;
  margin: 9px auto 0;
  color: var(--danger);
  font-size: var(--fs-xs);
}
</style>
