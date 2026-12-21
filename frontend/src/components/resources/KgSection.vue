<script setup lang="ts">
// FE-KG-3 · 资源面板「图谱」段（spec §7.1）：版本、构图、产物。
import { computed, onMounted, watch } from 'vue'
import { storeToRefs } from 'pinia'
import { useConnectionStore } from '@/stores/connection'
import { useKgStore } from '@/stores/kg'
import { useModelsStore } from '@/stores/models'
import { useResourcesStore } from '@/stores/resources'
import { useUiStore } from '@/stores/ui'
import { kgDownloadUrl, kgResultDownloadUrl } from '@/api/kg'
import type { KgArtifact, KgBuildRequest } from '@/api/kg'
import KgVersionList from '@/components/kg/KgVersionList.vue'
import KgBuildForm from '@/components/kg/KgBuildForm.vue'

const connection = useConnectionStore()
const kg = useKgStore()
const resources = useResourcesStore()
const models = useModelsStore()
const ui = useUiStore()

const { versions, selected, loading, errors, buildState, artifacts } = storeToRefs(kg)
const { published } = storeToRefs(resources)
const { models: modelList } = storeToRefs(models)

const dataVersions = computed(() =>
  published.value.map((item) => item.data_version).filter(Boolean),
)

const versionLoading = computed(() => loading.value.versions)

/** 已有受理版本但轮询失败/超时时，允许重新查询进度。 */
const canRetry = computed(
  () => Boolean(buildState.value?.kgVersion && errors.value.build),
)

function load(): void {
  if (!connection.connected) return
  void kg.loadVersions()
  if (!resources.published.length) void resources.loadPublished()
  if (!models.models.length) void models.loadModels()
}

onMounted(load)
watch(() => connection.connected, (ready) => {
  if (ready) load()
})
// 构图成功：自动把中栏切到图谱页，让状态卡与子图立即可见。
watch(
  () => buildState.value?.status,
  (status, previous) => {
    if (status === 'succeeded' && previous !== 'succeeded') ui.openKgTab()
  },
)

function submit(form: KgBuildRequest): void {
  void kg.build(form)
}

function downloadUrl(artifact: KgArtifact): string | null {
  if (artifact.result_id) {
    return kgResultDownloadUrl(artifact.result_id, artifact.path)
  }
  // 产物自带版本时用自己的，避免切版本后链到错误的图谱。
  const version = artifact.kg_version ?? selected.value
  return version ? kgDownloadUrl(version, artifact.path) : null
}

function formatSize(size: unknown): string {
  const value = Number(size)
  if (!Number.isFinite(value) || value <= 0) return ''
  if (value >= 1024 * 1024) return `${(value / 1024 / 1024).toFixed(1)} MB`
  if (value >= 1024) return `${(value / 1024).toFixed(1)} KB`
  return `${value} B`
}
</script>

<template>
  <section class="resource-section" data-testid="resources-segment-kg">
    <div v-if="!connection.connected" class="kg-offline" data-testid="kg-section-offline">
      <span>离线 · 连接后加载图谱</span>
      <button type="button" class="kg-offline__btn" data-testid="kg-section-open-settings" @click="ui.openSettings">
        设置
      </button>
    </div>

    <template v-else>
      <KgVersionList
        :versions="versions"
        :selected="selected"
        :loading="versionLoading"
        :error="errors.versions"
        @select="kg.selectVersion"
        @retry="load"
      />

      <KgBuildForm
        :data-versions="dataVersions"
        :models="modelList"
        :loading="loading.build"
        :progress="buildState"
        :error="errors.build"
        :retryable="canRetry"
        @submit="submit"
        @retry="kg.retryPolling"
      />

      <div class="kg-artifacts">
        <p class="resource-note resource-note--title">产物</p>
        <p v-if="!artifacts.length" class="resource-note" data-testid="kg-artifacts-empty">
          当前版本没有产物清单。
        </p>
        <div
          v-for="artifact in artifacts"
          :key="artifact.id"
          class="kg-artifact"
          :data-testid="`kg-artifact-${artifact.id}`"
        >
          <a
            v-if="downloadUrl(artifact)"
            :href="downloadUrl(artifact) ?? undefined"
            class="kg-artifact__name"
            :title="artifact.path"
          >
            {{ artifact.title }}
          </a>
          <span v-else class="kg-artifact__name" :title="artifact.path">
            {{ artifact.title }}（缺少图谱版本）
          </span>
          <span class="kg-artifact__kind">{{ artifact.kind }}</span>
          <span v-if="formatSize(artifact.size)" class="kg-artifact__size">
            {{ formatSize(artifact.size) }}
          </span>
        </div>
      </div>
    </template>
  </section>
</template>

<style scoped>
.resource-section {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 12px;
}
.resource-section__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
}
.resource-section__title {
  margin: 0;
  font-size: var(--fs-lg);
}
.resource-note {
  margin: 0;
  color: var(--n-text-color-3, #999);
  font-size: var(--fs-sm, 12px);
  line-height: 1.6;
}
.kg-offline {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 10px 12px;
  border-radius: 12px;
  border: 1px solid var(--border, rgba(15, 23, 42, 0.075));
  background: rgba(255, 255, 255, 0.56);
  color: var(--text-3, #6d7485);
  font-size: 12.5px;
}
.kg-offline__btn {
  padding: 3px 9px;
  border: 1px solid var(--border, rgba(15, 23, 42, 0.09));
  border-radius: 999px;
  background: #fff;
  color: var(--text-2, #4a5060);
  font-size: 12px;
  white-space: nowrap;
  cursor: pointer;
}
.kg-offline__btn:hover {
  color: var(--blue, #0a84ff);
  border-color: rgba(10, 132, 255, 0.35);
}
.resource-note--title {
  color: var(--n-text-color-3, #999);
  font-size: var(--fs-xs, 11px);
  font-weight: 700;
  letter-spacing: 0.4px;
}
.kg-artifacts {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding-top: 4px;
  border-top: 1px dashed var(--border);
}
.kg-artifact {
  display: flex;
  align-items: center;
  gap: 7px;
  font-size: var(--fs-xs, 11px);
}
.kg-artifact__name {
  flex: 1 1 auto;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--n-primary-color, #2f6fed);
}
.kg-artifact__kind {
  color: var(--n-text-color-3, #999);
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: var(--fs-xs, 10px);
}
.kg-artifact__size {
  flex: 0 0 auto;
  color: var(--n-text-color-3, #999);
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: var(--fs-xs, 10px);
}
</style>
