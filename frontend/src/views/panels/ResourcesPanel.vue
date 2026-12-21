<script setup lang="ts">
// 阶段 G（fe-resources）· FG.1–FG.5：左栏③资源面板。
// 六段：原始数据（.dat/.zip 上传）｜清洗后数据（已发布版本）｜方案文件（.json 上传 + 内容查看）｜
// 产出文件（下载/预览）｜模型（迭代二 §3.7 列表/详情/下载）｜图谱（迭代三 §7.1 版本/构图/产物）。
// 数据源一律经 useResourcesStore / useModelsStore / useKgStore（直通接口，不经 LLM）。
// 连接就绪后自动拉取「原始/清洗后/方案/模型/图谱」五段列表；产出文件在选中任务时才拉取。
import { computed, ref, watch } from 'vue'
import { useConnectionStore } from '@/stores/connection'
import { useKgStore } from '@/stores/kg'
import { useModelsStore } from '@/stores/models'
import { useResourcesStore } from '@/stores/resources'
import { useUiStore, type ResourcesSegment } from '@/stores/ui'
import RawDataSection from '@/components/resources/RawDataSection.vue'
import PublishedDataSection from '@/components/resources/PublishedDataSection.vue'
import SchemeSection from '@/components/resources/SchemeSection.vue'
import TaskFilesSection from '@/components/resources/TaskFilesSection.vue'
import ModelsSection from '@/components/resources/ModelsSection.vue'
import KgSection from '@/components/resources/KgSection.vue'

const SEGMENTS: Array<{ key: ResourcesSegment; label: string }> = [
  { key: 'raw', label: '原始数据' },
  { key: 'published', label: '已发布' },
  { key: 'schemes', label: '方案' },
  { key: 'files', label: '产出文件' },
  { key: 'models', label: '模型' },
  { key: 'kg', label: '图谱' },
]

const connection = useConnectionStore()
const resources = useResourcesStore()
const models = useModelsStore()
const kg = useKgStore()
const ui = useUiStore()
const active = computed({
  get: () => ui.resourcesSegment,
  set: (value: ResourcesSegment) => {
    ui.resourcesSegment = value
  },
})
const loadedOnce = ref(false)

async function refreshAll(): Promise<void> {
  await Promise.all([
    resources.loadRaw(),
    resources.loadPublished(),
    resources.loadSchemes(),
    models.loadModels(),
    kg.loadVersions(),
  ])
}

watch(
  () => connection.connected,
  (ready) => {
    if (ready && !loadedOnce.value) {
      loadedOnce.value = true
      void refreshAll()
    }
  },
  { immediate: true },
)
</script>

<template>
  <div class="resources-panel" data-testid="panel-resources">
    <nav class="resources-panel__tabs" role="tablist" aria-label="资源分类">
      <button
        v-for="segment in SEGMENTS"
        :key="segment.key"
        type="button"
        role="tab"
        class="resources-panel__tab"
        :class="{ 'resources-panel__tab--active': active === segment.key }"
        :aria-selected="active === segment.key"
        :data-testid="`resources-tab-${segment.key}`"
        @click="active = segment.key"
      >
        {{ segment.label }}
      </button>
    </nav>

    <div class="resources-panel__body">
      <RawDataSection v-show="active === 'raw'" />
      <PublishedDataSection v-show="active === 'published'" />
      <SchemeSection v-show="active === 'schemes'" />
      <TaskFilesSection v-show="active === 'files'" />
      <ModelsSection v-show="active === 'models'" />
      <KgSection v-show="active === 'kg'" />
    </div>
  </div>
</template>

<style scoped>
.resources-panel {
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 0;
}
.resources-panel__tabs {
  display: grid;
  flex: 0 0 auto;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 5px;
  padding: 10px 12px;
  border-bottom: 1px solid var(--border, rgba(15, 23, 42, 0.075));
  background: transparent;
}
.resources-panel__tab {
  min-width: 0;
  padding: 5px 6px;
  border: 1px solid transparent;
  border-radius: 9px;
  background: var(--surface-2, rgba(15, 23, 42, 0.045));
  color: var(--text-2, #4a5060);
  font-size: 12.5px;
  line-height: 1.4;
  text-align: center;
  white-space: nowrap;
  cursor: pointer;
  transition: all 0.15s ease;
}
.resources-panel__tab:hover {
  background: rgba(255, 255, 255, 0.72);
  color: var(--text, #111318);
}
.resources-panel__tab--active {
  background: #fff;
  border-color: rgba(255, 255, 255, 0.9);
  color: var(--purple, #5e5ce6);
  font-weight: 600;
  box-shadow: 0 1px 3px rgba(15, 23, 42, 0.08);
}
.resources-panel__body {
  flex: 1 1 auto;
  min-height: 0;
  overflow: auto;
  scrollbar-gutter: stable;
}
</style>
