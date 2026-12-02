// 阶段 C · 中栏资源标签视图注册表（kind → 组件，可插拔）。
// 新增一种资源标签只需在 `RESOURCE_TAB_VIEWS` 登记一个组件（并补一个 kind），
// 中栏容器（CenterTabs）无需改动即可渲染。标签构造助手把「模型 / 方案 / 文件」
// 归一成 ShellTab（key + label + kind + payload），payload 即对应组件的 props。

import type { Component } from 'vue'
import ModelDetailView from '@/views/tabs/ModelDetailView.vue'
import SchemeContentView from '@/views/tabs/SchemeContentView.vue'
import FilePreviewView from '@/views/tabs/FilePreviewView.vue'
import ArtifactView from '@/views/tabs/ArtifactView.vue'
import type { ArtifactRef } from '@/api/types'
import {
  artifactTabKey,
  fileTabKey,
  modelTabKey,
  schemeTabKey,
  type ResourceTabKind,
  type ShellTab,
} from './centerTabs'

/** 资源标签种类 → 渲染组件。 */
export const RESOURCE_TAB_VIEWS: Record<ResourceTabKind, Component> = {
  model: ModelDetailView,
  scheme: SchemeContentView,
  file: FilePreviewView,
  artifact: ArtifactView,
}

/** 按种类取渲染组件；未知种类返回 null（由容器兜底）。 */
export function resourceViewFor(
  kind: ResourceTabKind | string | null | undefined,
): Component | null {
  if (!kind) return null
  return RESOURCE_TAB_VIEWS[kind as ResourceTabKind] ?? null
}

export { schemeFileName } from './centerTabs'

/** 由模型构造模型详情标签（label 取模型编号）。 */
export function modelTab(model: {
  model_id: string
  algorithm?: string | null
}): ShellTab {
  return {
    key: modelTabKey(model.model_id),
    label: model.model_id,
    kind: 'model',
    payload: { modelId: model.model_id },
  }
}

/** 由方案名构造方案内容标签（label 默认取方案名）。 */
export function schemeTab(name: string, label?: string): ShellTab {
  return {
    key: schemeTabKey(name),
    label: label ?? name,
    kind: 'scheme',
    payload: { name },
  }
}

/** 由任务号 + 路径构造文件预览标签（label 默认取路径）。 */
export function fileTab(taskId: string, path: string, label?: string): ShellTab {
  return {
    key: fileTabKey(taskId, path),
    label: label ?? path,
    kind: 'file',
    payload: { taskId, path },
  }
}

/** 由任意产物构造通用产物标签（图谱产物没有任务号，必须走这一支）。 */
export function artifactTab(artifact: ArtifactRef): ShellTab {
  return {
    key: artifactTabKey(artifact.id),
    label: artifact.title || artifact.path || artifact.id,
    kind: 'artifact',
    payload: { artifact },
  }
}

/** 产物 → 可打开的资源标签：方案/任务文件沿用旧视图，其余走通用产物视图。 */
export function openArtifactTab(artifact: ArtifactRef): ShellTab {
  if (artifact.source === 'scheme' && artifact.scheme_name) {
    return schemeTab(artifact.scheme_name, artifact.title || artifact.scheme_name)
  }
  if (artifact.source === 'task_file' && artifact.task_id && artifact.path) {
    return fileTab(artifact.task_id, artifact.path, artifact.title || artifact.path)
  }
  return artifactTab(artifact)
}
