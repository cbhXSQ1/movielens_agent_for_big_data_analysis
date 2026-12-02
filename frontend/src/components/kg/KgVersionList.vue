<script setup lang="ts">
// FE-KG-3 · 左栏版本列表（spec §7.1）。
import type { KgVersionSummary } from '@/api/kg'
import { textOf } from './kgFormat'

defineProps<{
  versions: KgVersionSummary[]
  selected: string | null
  loading?: boolean
  error?: string | null
}>()

const emit = defineEmits<{ select: [kgVersion: string]; retry: [] }>()

function statusLabel(version: KgVersionSummary): string {
  if (version.ready) return '已就绪'
  const map: Record<string, string> = {
    queued: '排队中',
    running: '构建中',
    failed: '构建失败',
    aborted: '已中止',
  }
  return map[version.status] ?? textOf(version.status, '未知')
}

function displayTime(value: unknown): string {
  const text = textOf(value, '—')
  // demo 只展示到分钟；ISO 的 T/秒在后半段只会把版本卡撑成两行。
  return text.replace('T', ' ').slice(0, 16)
}
</script>

<template>
  <div class="kg-versions" data-testid="kg-version-list">
    <div class="kg-versions__head">
      <span class="kg-versions__title">图谱版本</span>
      <button type="button" class="kg-link" data-testid="kg-versions-retry" @click="emit('retry')">
        刷新
      </button>
    </div>

    <p v-if="error" class="kg-error" data-testid="kg-versions-error">{{ error }}</p>
    <p v-else-if="loading && !versions.length" class="kg-empty">读取中…</p>
    <p v-else-if="!versions.length" class="kg-empty" data-testid="kg-versions-empty">
      还没有图谱版本，先构建一张。
    </p>

    <button
      v-for="version in versions"
      :key="version.kg_version"
      type="button"
      class="kg-version"
      :class="{ 'kg-version--active': version.kg_version === selected }"
      :data-testid="`kg-version-${version.kg_version}`"
      @click="emit('select', version.kg_version)"
    >
      <span class="kg-version__row">
        <span class="kg-version__id mono">{{ version.kg_version }}</span>
        <span class="kg-version__tag" :class="{ 'kg-version__tag--ok': version.ready }">
          {{ statusLabel(version) }}
        </span>
      </span>
      <span class="kg-version__meta">
        {{ textOf(version.data_version, '—') }} · {{ displayTime(version.created_at) }}
      </span>
    </button>
  </div>
</template>

<style scoped>
.kg-versions {
  display: flex;
  flex-direction: column;
  gap: 5px;
  max-height: 205px;
  overflow-y: auto;
  padding-right: 2px;
}
.kg-versions__head {
  position: sticky;
  top: 0;
  z-index: 1;
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding-bottom: 3px;
  background: var(--n-color, #fff);
}
.kg-versions__title {
  color: var(--n-text-color-3, #999);
  font-size: var(--fs-xs, 11px);
  font-weight: 700;
  letter-spacing: 0.4px;
}
.kg-version {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 7px 9px;
  border: 1px solid var(--border);
  border-radius: 9px;
  background: #fff;
  text-align: left;
  cursor: pointer;
}
.kg-version:hover {
  border-color: var(--purple, #8b5cf0);
}
.kg-version--active {
  border-color: var(--purple, #8b5cf0);
  background: #fbfaff;
}
.kg-version__row {
  display: flex;
  align-items: center;
  gap: 6px;
}
.kg-version__id {
  flex: 1 1 auto;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 10.5px;
  font-weight: 600;
}
.kg-version__tag {
  padding: 0 6px;
  border-radius: 999px;
  background: #fdebea;
  color: #c0392b;
  font-size: var(--fs-xs, 10px);
  white-space: nowrap;
}
.kg-version__tag--ok {
  background: #e2f4eb;
  color: #279268;
}
.kg-version__meta {
  overflow: hidden;
  color: var(--n-text-color-3, #999);
  font-size: 10px;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.kg-link {
  border: 0;
  background: transparent;
  color: var(--n-primary-color, #2f6fed);
  font-size: var(--fs-xs, 11px);
  cursor: pointer;
}
.kg-empty,
.kg-error {
  margin: 0;
  font-size: var(--fs-sm, 12px);
  color: var(--n-text-color-3, #999);
}
.kg-error {
  color: var(--n-error-color, #d03050);
}
.mono {
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
}
</style>
