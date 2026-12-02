// 跨面板的轻量 UI 状态：设置弹窗与左栏资源分段。
// 只放「谁都能触发、但只能有一个地方拥有」的状态，不放业务数据。
import { defineStore } from 'pinia'
import { ref } from 'vue'

export type ResourcesSegment =
  | 'raw'
  | 'published'
  | 'schemes'
  | 'files'
  | 'models'
  | 'kg'

export const useUiStore = defineStore('ui', () => {
  const settingsOpen = ref(false)
  const resourcesSegment = ref<ResourcesSegment>('raw')
  /** 递增信号：请求壳层把左栏切到“资源”面板。 */
  const resourcesRequest = ref(0)
  /** 递增信号：请求壳层把中栏切到“知识图谱”标签。 */
  const kgTabRequest = ref(0)

  function openSettings(): void {
    settingsOpen.value = true
  }

  function closeSettings(): void {
    settingsOpen.value = false
  }

  function openResources(segment: ResourcesSegment): void {
    resourcesSegment.value = segment
    resourcesRequest.value += 1
  }

  function openKgTab(): void {
    kgTabRequest.value += 1
  }

  return {
    settingsOpen,
    resourcesSegment,
    resourcesRequest,
    kgTabRequest,
    openSettings,
    closeSettings,
    openResources,
    openKgTab,
  }
})
