<script setup lang="ts">
// FE-KG-8 · 实体证据抽屉（spec §9.4）：属性、派生、边、换实体、切聚焦。
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { NSpin } from 'naive-ui'
import type { KgEvidence } from '@/api/kg'
import type { KgEvidenceTarget } from './types'
import { asArray, asRecord, fixed, isRecord, textOf } from './kgFormat'

const props = defineProps<{
  open: boolean
  target: KgEvidenceTarget | null
  evidence: KgEvidence | null
  loading?: boolean
  error?: string | null
}>()

const emit = defineEmits<{
  'update:open': [value: boolean]
  focus: [target: KgEvidenceTarget]
  switch: [target: KgEvidenceTarget]
}>()

const query = ref('')
const closeRef = ref<HTMLButtonElement | null>(null)
let lastActive: HTMLElement | null = null

// 打开时把焦点移入抽屉，关闭后归还触发元素（spec §9.4）。
watch(
  () => props.open,
  async (open) => {
    if (open) {
      lastActive =
        document.activeElement instanceof HTMLElement
          ? document.activeElement
          : null
      await nextTick()
      closeRef.value?.focus()
    } else {
      lastActive?.focus?.()
      lastActive = null
    }
  },
  { immediate: true },
)

watch(
  () => [props.open, props.target] as const,
  ([open, target]) => {
    if (open && target) {
      query.value = `${target.entityType}:${target.entityId}`
    }
  },
  { immediate: true },
)

const entity = computed(() => asRecord(props.evidence?.entity) ?? {})
const attributes = computed(() =>
  Object.entries(asRecord(entity.value.attributes) ?? {}),
)
const derived = computed(() => asRecord(props.evidence?.derived))
const derivedEntries = computed(() =>
  Object.entries(derived.value ?? {}).filter(([, value]) => value !== null && value !== undefined),
)
const edges = computed(() => asArray(props.evidence?.edges).filter(isRecord))

const PREFIX_TYPE: Record<string, string> = { u: 'user', m: 'movie', g: 'genre' }

function parseQuery(raw: string): KgEvidenceTarget | null {
  const [head, id] = raw.split(':').map((part) => part.trim())
  if (!head || !id) return null
  const type = PREFIX_TYPE[head] ?? head
  if (!['user', 'movie', 'genre'].includes(type)) return null
  return { entityType: type, entityId: id, label: `${type}:${id}` }
}

function submitSwitch(): void {
  const target = parseQuery(query.value)
  if (target) emit('switch', target)
}

function close(): void {
  emit('update:open', false)
}

function onKeydown(event: KeyboardEvent): void {
  if (event.key === 'Escape' && props.open) close()
}

onMounted(() => document.addEventListener('keydown', onKeydown))
onBeforeUnmount(() => document.removeEventListener('keydown', onKeydown))
</script>

<template>
  <div v-if="open" class="kg-drawer-mask" data-testid="kg-evidence-drawer" @click.self="close">
    <aside class="kg-drawer" role="dialog" aria-modal="true" :aria-label="target?.label ?? '实体证据'">
      <header class="kg-drawer__head">
        <div>
          <h3 data-testid="kg-evidence-title">{{ target?.label ?? '实体证据' }}</h3>
          <p class="kg-drawer__sub mono">
            {{ textOf(entity.node_id, target ? `${target.entityType}:${target.entityId}` : '—') }}
          </p>
        </div>
        <button ref="closeRef" type="button" class="kg-drawer__close" aria-label="关闭" @click="close">×</button>
      </header>

      <div class="kg-drawer__body">
        <div class="kg-drawer__switch">
          <input
            v-model="query"
            placeholder="换实体：user:344 / movie:260"
            data-testid="kg-evidence-query"
            @keydown.enter="submitSwitch"
          />
          <button type="button" class="kg-btn" data-testid="kg-evidence-switch" @click="submitSwitch">
            查看
          </button>
        </div>
        <button
          type="button"
          class="kg-btn kg-btn--primary"
          data-testid="kg-evidence-focus"
          @click="target && emit('focus', target)"
        >
          以此为中心展开子图
        </button>

        <p v-if="error" class="kg-error" data-testid="kg-evidence-error">{{ error }}</p>

        <n-spin :show="Boolean(loading)">
          <template v-if="!error">
            <p class="kg-section">实体属性</p>
            <p v-if="!attributes.length" class="kg-empty">没有可展示的属性。</p>
            <div v-for="[key, value] in attributes" :key="key" class="kg-kv">
              <span>{{ key }}</span><b>{{ textOf(value) }}</b>
            </div>

            <template v-if="derivedEntries.length">
              <p class="kg-section">派生属性</p>
              <div v-for="[key, value] in derivedEntries" :key="key" class="kg-kv">
                <span>{{ key }}</span>
                <b>
                  {{ isRecord(value) ? textOf(value.label ?? value.cluster_id ?? value.community_id, JSON.stringify(value)) : textOf(value) }}
                </b>
              </div>
            </template>

            <p class="kg-section">边</p>
            <p v-if="!edges.length" class="kg-empty">该实体没有可见的边。</p>
            <div v-for="(edge, index) in edges" :key="index" class="kg-edge-item" data-testid="kg-evidence-edge">
              <div class="kg-edge-item__head">
                <span class="kg-tag">{{ textOf(edge.type, 'edge') }}</span>
                <span class="muted">{{ edge.direction === 'in' ? '入边' : '出边' }}</span>
                <span v-if="edge.rating !== null && edge.rating !== undefined" class="muted">
                  · 评分 {{ fixed(edge.rating, 0) }}
                </span>
                <span v-else-if="edge.weight !== null && edge.weight !== undefined" class="muted">
                  · 权重 {{ fixed(edge.weight, 3) }}
                </span>
              </div>
              <div class="kg-edge-item__to mono">
                {{ textOf(edge.source_node, '?') }} → {{ textOf(edge.target_node, '?') }}
              </div>
            </div>
          </template>
        </n-spin>
      </div>
    </aside>
  </div>
</template>

<style scoped>
.kg-drawer-mask {
  position: fixed;
  inset: 0;
  z-index: 60;
  background: rgba(29, 30, 34, 0.18);
  display: flex;
  justify-content: flex-end;
}
.kg-drawer {
  width: 400px;
  max-width: 88vw;
  height: 100%;
  display: flex;
  flex-direction: column;
  background: #fff;
  border-left: 1px solid var(--border);
  box-shadow: -8px 0 32px rgba(29, 30, 34, 0.14);
}
.kg-drawer__head {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  padding: 13px 15px;
  border-bottom: 1px solid var(--border);
}
.kg-drawer__head h3 {
  margin: 0 0 2px;
  font-size: var(--fs-md, 13px);
}
.kg-drawer__sub {
  margin: 0;
  color: var(--n-text-color-3, #999);
  font-size: var(--fs-xs, 11px);
}
.kg-drawer__close {
  margin-left: auto;
  width: 28px;
  height: 28px;
  border: 1px solid var(--border);
  border-radius: 8px;
  background: #fff;
  color: var(--n-text-color-3, #999);
  font-size: 18px;
  line-height: 1;
  cursor: pointer;
}
.kg-drawer__body {
  flex: 1 1 auto;
  overflow: auto;
  padding: 12px 15px 24px;
}
.kg-drawer__switch {
  display: flex;
  gap: 6px;
  margin-bottom: 7px;
}
.kg-drawer__switch input {
  flex: 1 1 auto;
  min-width: 0;
  padding: 5px 8px;
  border: 1px solid var(--border);
  border-radius: 7px;
  background: var(--n-action-color, rgba(0, 0, 0, 0.03));
  font-size: var(--fs-sm, 12px);
}
.kg-btn {
  padding: 5px 10px;
  border: 1px solid var(--border);
  border-radius: 8px;
  background: #fff;
  color: var(--n-text-color-2, #4b5563);
  font-size: var(--fs-sm, 12px);
  cursor: pointer;
}
.kg-btn--primary {
  width: 100%;
  margin-bottom: 8px;
  border: 0;
  background: linear-gradient(94deg, #3d7ef2, #8b5cf0);
  color: #fff;
  font-weight: 600;
}
.kg-section {
  margin: 12px 0 4px;
  color: var(--n-text-color-3, #999);
  font-size: var(--fs-xs, 11px);
  font-weight: 700;
  letter-spacing: 0.4px;
}
.kg-kv {
  display: flex;
  justify-content: space-between;
  gap: 10px;
  padding: 3px 0;
  border-bottom: 1px dashed var(--border);
  font-size: var(--fs-sm, 12px);
}
.kg-kv b {
  text-align: right;
  font-weight: 600;
}
.kg-edge-item {
  padding: 6px 8px;
  margin-bottom: 5px;
  border: 1px solid var(--border);
  border-radius: 8px;
  font-size: var(--fs-xs, 11px);
}
.kg-edge-item__head {
  display: flex;
  align-items: center;
  gap: 5px;
}
.kg-edge-item__to {
  margin-top: 2px;
  color: var(--n-text-color-3, #999);
  font-size: var(--fs-xs, 10px);
}
.kg-tag {
  padding: 0 6px;
  border-radius: 999px;
  background: #e9f1ff;
  color: #2f6fed;
  font-size: var(--fs-xs, 10px);
}
.kg-empty {
  margin: 0;
  color: var(--n-text-color-3, #999);
  font-size: var(--fs-sm, 12px);
}
.kg-error {
  margin: 0 0 8px;
  color: var(--n-error-color, #d03050);
  font-size: var(--fs-sm, 12px);
}
.mono {
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
}
.muted {
  color: var(--n-text-color-3, #999);
}
</style>
