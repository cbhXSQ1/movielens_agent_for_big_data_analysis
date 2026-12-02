// FE-KG-2 · 知识图谱 store（spec §5）。
// 只管 REST 资源（版本/状态/构图/证据/子图）；分析结果板块仍由 tasks store 持有。
// 错误按域隔离，轮询只针对本次从 UI 发起的构图。

import { defineStore } from 'pinia'
import { onScopeDispose, ref } from 'vue'
import { isApiError } from '@/api/http'
import {
  buildKnowledgeGraph,
  getKgEvidence,
  getKgStatus,
  getKgSubgraph,
  listKgVersions,
} from '@/api/kg'
import type {
  KgArtifact,
  KgBuildRequest,
  KgEvidence,
  KgEvidenceParams,
  KgStatus,
  KgSubgraph,
  KgSubgraphParams,
  KgVersionSummary,
} from '@/api/kg'

/** 构图进度轮询间隔。 */
export const KG_POLL_INTERVAL_MS = 3000
/** 最长轮询次数（10 分钟）。 */
export const KG_POLL_MAX_ATTEMPTS = 200
/** 轮询墙钟上限（防止请求悬挂时次数上限失效）。 */
export const KG_POLL_DEADLINE_MS = 10 * 60 * 1000
/** 连续网络失败上限。 */
export const KG_POLL_MAX_FAILURES = 3
/** 选中版本的本地持久化键。 */
export const KG_SELECTED_STORAGE_KEY = 'movielens.kg.version'

const TERMINAL = new Set(['succeeded', 'failed', 'aborted'])

export type KgDomain = 'versions' | 'status' | 'evidence' | 'subgraph' | 'build'

export interface KgTaskView {
  task_id?: string
  status?: string
  stage?: string
  progress_percent?: number
  estimated_seconds?: number
}

export interface KgBuildState {
  kgVersion: string
  status: string
  stage: string
  progress: number
  error: string | null
}

function messageOf(err: unknown, fallback: string): string {
  // 远端把面向用户的下一步写在 suggested_action；优先用它，其次 message。
  const detail = (err as { detail?: Record<string, unknown> } | null)?.detail
  const action = detail?.suggested_action
  const base =
    typeof action === 'string' && action.trim()
      ? action
      : err instanceof Error && err.message
        ? err.message
        : fallback
  return withOccupier(base, detail)
}

/** 构图被占用时，把占用者拼进用户可见文案（spec §10）。 */
function withOccupier(
  text: string,
  detail: Record<string, unknown> | undefined,
): string {
  const occupier = detail?.occupier
  if (typeof occupier === 'string' && occupier.trim()) {
    return `${text}（占用者：${occupier}）`
  }
  return text
}

/** 从响应体里的 error 对象取用户可见文案。 */
function remoteErrorText(
  err: Record<string, unknown> | undefined,
  fallback: string,
): string {
  if (!err) return fallback
  const action = err.suggested_action
  const base =
    typeof action === 'string' && action.trim()
      ? action
      : typeof err.message === 'string' && err.message.trim()
        ? err.message
        : fallback
  return withOccupier(base, err)
}

function readStoredSelected(): string | null {
  try {
    return localStorage.getItem(KG_SELECTED_STORAGE_KEY)
  } catch {
    return null
  }
}

function persistSelected(kgVersion: string | null): void {
  try {
    if (kgVersion) localStorage.setItem(KG_SELECTED_STORAGE_KEY, kgVersion)
    else localStorage.removeItem(KG_SELECTED_STORAGE_KEY)
  } catch {
    /* 存储不可用时静默 */
  }
}

function evidenceKey(params: KgEvidenceParams, fallback: string | null): string {
  return [
    params.kgVersion ?? fallback ?? 'latest',
    params.entityType,
    params.entityId,
    params.limit ?? '',
  ].join(':')
}

function subgraphKey(params: KgSubgraphParams, fallback: string | null): string {
  return [
    params.kgVersion ?? fallback ?? 'latest',
    params.centerType ?? '',
    params.centerId ?? '',
    params.nodeTypes ?? '',
    params.depth ?? '',
    params.nodeLimit ?? '',
    params.minRating ?? '',
    params.minUsers ?? '',
    params.minMovies ?? '',
    params.minGenres ?? '',
  ].join(':')
}

export const useKgStore = defineStore('kg', () => {
  const versions = ref<KgVersionSummary[]>([])
  const latestReady = ref<string | null>(null)
  const selected = ref<string | null>(readStoredSelected())
  const status = ref<KgStatus | null>(null)
  const statusTask = ref<KgTaskView | null>(null)
  /** 远端明确回 GRAPH_NOT_READY：这是空态，不是错误。 */
  const statusMissing = ref(false)
  const artifacts = ref<KgArtifact[]>([])
  const buildState = ref<KgBuildState | null>(null)

  const loading = ref<Record<KgDomain, boolean>>({
    versions: false,
    status: false,
    evidence: false,
    subgraph: false,
    build: false,
  })
  const errors = ref<Record<KgDomain, string | null>>({
    versions: null,
    status: null,
    evidence: null,
    subgraph: null,
    build: null,
  })

  const evidence = ref<Record<string, KgEvidence>>({})
  const subgraph = ref<Record<string, KgSubgraph>>({})

  let pollTimer: ReturnType<typeof setInterval> | null = null
  let pollAttempts = 0
  let pollFailures = 0
  let pollInFlight = false
  let pollDeadline = 0
  /** 世代号：每次停表自增，旧轮询的响应据此丢弃。 */
  let pollToken = 0
  /** 发起构建时用户正在看的版本；终态据此判断是否要切到新版本。 */
  let buildOrigin: string | null = null
  /** 状态请求世代号：连续切版本时丢弃慢响应。 */
  let statusToken = 0

  function stopPolling(): void {
    if (pollTimer) {
      clearInterval(pollTimer)
      pollTimer = null
    }
    pollToken += 1
    pollInFlight = false
  }

  /** 拉版本列表；首次或选中版本失效时取 latest_ready。 */
  async function loadVersions(): Promise<void> {
    // 左栏与 KG 标签会同时触发；同一时刻只保留一个请求。
    if (loading.value.versions) return
    loading.value.versions = true
    try {
      const res = await listKgVersions()
      versions.value = res.versions ?? []
      latestReady.value = res.latest_ready ?? null
      const exists =
        selected.value !== null &&
        versions.value.some((item) => item.kg_version === selected.value)
      if (!exists) {
        // 只自动选「就绪」的版本；latest_ready 为空时不要退回失败版本。
        const next =
          latestReady.value ??
          versions.value.find((item) => item.ready)?.kg_version ??
          null
        selected.value = next
        persistSelected(next)
      }
      errors.value.versions = null
    } catch (err) {
      errors.value.versions = messageOf(err, '图谱版本拉取失败')
    } finally {
      loading.value.versions = false
    }
  }

  /** 拉某个版本的状态；缺省用当前选中版本。 */
  async function loadStatus(kgVersion?: string | null): Promise<void> {
    const target = kgVersion ?? selected.value ?? undefined
    const token = ++statusToken
    loading.value.status = true
    try {
      const res = await getKgStatus(target)
      // 连续切版本/已经换选中版本时，慢响应不得覆盖新状态。
      if (token !== statusToken) return
      const version = res.kg_status?.kg_version
      if (target && version && version !== target) {
        errors.value.status = '返回的图谱版本与请求不一致'
        return
      }
      if (!target && version) {
        if (selected.value && version !== selected.value) return
        if (!selected.value) {
          selected.value = version
          persistSelected(version)
        }
      }
      status.value = res.kg_status ?? null
      statusTask.value = {
        task_id: res.task_id,
        status: res.status,
        stage: res.stage,
        progress_percent: res.progress_percent,
        estimated_seconds: res.estimated_seconds,
      }
      artifacts.value = res.artifacts ?? []
      statusMissing.value = false
      errors.value.status = null
    } catch (err) {
      if (token !== statusToken) return
      if (isApiError(err) && err.code === 'GRAPH_NOT_READY') {
        // 首次使用/尚未构图：按空态处理，页面给“去左栏构建”入口。
        status.value = null
        statusTask.value = null
        artifacts.value = []
        statusMissing.value = true
        errors.value.status = null
        return
      }
      statusMissing.value = false
      errors.value.status = messageOf(err, '图谱状态拉取失败')
    } finally {
      if (token === statusToken) loading.value.status = false
    }
  }

  /** 切换版本：清空当前状态但保留按版本隔离的缓存。 */
  async function selectVersion(kgVersion: string): Promise<void> {
    selected.value = kgVersion
    persistSelected(kgVersion)
    status.value = null
    statusTask.value = null
    artifacts.value = []
    statusMissing.value = false
    await loadStatus(kgVersion)
  }

  async function pollOnce(kgVersion: string, token: number): Promise<void> {
    if (token !== pollToken) return
    // 截止判断放在 in-flight 之前：请求悬挂时也要能停表。
    if (pollAttempts >= KG_POLL_MAX_ATTEMPTS || Date.now() >= pollDeadline) {
      stopPolling()
      errors.value.build = '进度查询超时（10 分钟）'
      if (buildState.value) {
        buildState.value.status = 'failed'
        buildState.value.error = errors.value.build
      }
      return
    }
    if (pollInFlight) return
    pollInFlight = true
    pollAttempts += 1
    try {
      const res = await getKgStatus(kgVersion)
      // 停表/换任务后到达的旧响应直接丢弃。
      if (token !== pollToken) return
      // 远端若忽略 kg_version，轮询结果不能当成构建版本的进度。
      const returnedVersion = res.kg_status?.kg_version
      if (returnedVersion && returnedVersion !== kgVersion) {
        stopPolling()
        errors.value.build = '返回的图谱版本与构建版本不一致'
        if (buildState.value) {
          buildState.value.status = 'failed'
          buildState.value.error = errors.value.build
        }
        return
      }
      pollFailures = 0

      // 用户已切到别的版本时，不要把构建版本的状态写进状态卡。
      const isCurrent = selected.value === null || selected.value === kgVersion
      if (isCurrent) {
        status.value = res.kg_status ?? status.value
        statusTask.value = {
          task_id: res.task_id,
          status: res.status,
          stage: res.stage,
          progress_percent: res.progress_percent,
          estimated_seconds: res.estimated_seconds,
        }
        artifacts.value = res.artifacts ?? artifacts.value
      }

      const inferred =
        res.status ?? (res.kg_status?.ready ? 'succeeded' : 'running')
      buildState.value = {
        kgVersion,
        status: inferred,
        stage: res.stage ?? '',
        progress: res.progress_percent ?? 0,
        error: inferred === 'failed' ? remoteErrorText(res.error, '构图失败') : null,
      }
      if (inferred === 'failed') {
        errors.value.build = buildState.value.error
      }
      if (inferred === 'succeeded') {
        // 新图就绪后，只清 'latest' 语义的旧缓存；按版本键的缓存仍然有效。
        for (const bucket of [evidence.value, subgraph.value]) {
          for (const key of Object.keys(bucket)) {
            if (key.startsWith('latest:')) delete bucket[key]
          }
        }
      }

      if (TERMINAL.has(inferred)) {
        stopPolling()
        // 只有「用户没切走 + 构建成功」才把选中版本对齐到新版本；
        // 失败/中止的版本可能未就绪，不得成为默认选中项。
        const switchable =
          selected.value === buildOrigin && inferred === 'succeeded'
        if (switchable) {
          selected.value = kgVersion
          persistSelected(kgVersion)
        }
        await loadVersions()
        // 无论成败，状态卡都要重新对齐到最终选中版本；没有选中则清空。
        if (selected.value) await loadStatus(selected.value)
        else {
          status.value = null
          statusTask.value = null
          artifacts.value = []
        }
      }
    } catch (err) {
      if (token !== pollToken) return
      pollFailures += 1
      if (pollFailures >= KG_POLL_MAX_FAILURES) {
        stopPolling()
        errors.value.build = messageOf(err, '进度查询连续失败')
        if (buildState.value) {
          buildState.value.status = 'failed'
          buildState.value.error = errors.value.build
        }
      }
    } finally {
      if (token === pollToken) pollInFlight = false
    }
  }

  function startPolling(kgVersion: string): void {
    stopPolling()
    const token = pollToken
    pollAttempts = 0
    pollFailures = 0
    pollDeadline = Date.now() + KG_POLL_DEADLINE_MS
    pollTimer = setInterval(
      () => pollOnce(kgVersion, token),
      KG_POLL_INTERVAL_MS,
    )
  }

  /** 从 UI 发起构图：受理后启动轮询。 */
  async function build(form: KgBuildRequest = {}): Promise<void> {
    if (loading.value.build) return
    // POST 窗口内不能再让上一轮轮询写状态/进度。
    stopPolling()
    loading.value.build = true
    errors.value.build = null
    buildState.value = null
    buildOrigin = selected.value
    try {
      const res = await buildKnowledgeGraph(form)
      const kgVersion = res.kg_version ?? ''
      if (!kgVersion) {
        // 没有图谱版本就不轮询；不要拿 task_id 冒充版本去查状态。
        errors.value.build = '构图受理成功但未返回图谱版本'
        buildState.value = {
          kgVersion: '',
          status: res.status ?? 'queued',
          stage: '',
          progress: 0,
          error: errors.value.build,
        }
        return
      }
      buildState.value = {
        kgVersion,
        status: res.status ?? 'queued',
        stage: '',
        progress: 0,
        error: null,
      }
      startPolling(kgVersion)
    } catch (err) {
      buildState.value = null
      errors.value.build = messageOf(err, '构图请求失败')
    } finally {
      loading.value.build = false
    }
  }

  /** 取实体证据（按版本缓存）。 */
  async function loadEvidence(params: KgEvidenceParams): Promise<KgEvidence | null> {
    // 请求必须带上与缓存键一致的版本；否则远端可能按「最新就绪」返回，写进旧版本的键。
    const version = params.kgVersion ?? selected.value ?? undefined
    const key = evidenceKey({ ...params, kgVersion: version }, selected.value)
    const hit = evidence.value[key]
    if (hit) {
      errors.value.evidence = null
      return hit
    }
    loading.value.evidence = true
    try {
      const res = await getKgEvidence({ ...params, kgVersion: version })
      const returned = res.kg_evidence.entity?.kg_version
      if (version && returned && returned !== version) {
        errors.value.evidence = '返回的图谱版本与请求不一致'
        return null
      }
      evidence.value[key] = res.kg_evidence
      errors.value.evidence = null
      return res.kg_evidence
    } catch (err) {
      errors.value.evidence = messageOf(err, '实体证据拉取失败')
      return null
    } finally {
      loading.value.evidence = false
    }
  }

  /** 取子图（按版本 + 参数缓存）。 */
  async function loadSubgraph(
    params: KgSubgraphParams = {},
  ): Promise<KgSubgraph | null> {
    const version = params.kgVersion ?? selected.value ?? undefined
    const key = subgraphKey({ ...params, kgVersion: version }, selected.value)
    const hit = subgraph.value[key]
    if (hit) {
      errors.value.subgraph = null
      return hit
    }
    loading.value.subgraph = true
    try {
      const res = await getKgSubgraph({ ...params, kgVersion: version })
      if (version && res.kg_subgraph.kg_version && res.kg_subgraph.kg_version !== version) {
        errors.value.subgraph = '返回的图谱版本与请求不一致'
        return null
      }
      subgraph.value[key] = res.kg_subgraph
      errors.value.subgraph = null
      return res.kg_subgraph
    } catch (err) {
      errors.value.subgraph = messageOf(err, '子图拉取失败')
      return null
    } finally {
      loading.value.subgraph = false
    }
  }

  /**
   * 从其他标签切回 KG 页时恢复构图轮询。
   * 轮询属于 store 级任务，不随视图卸载而停止。
   */
  function resumePolling(): void {
    const state = buildState.value
    if (!state) return
    if (state.status !== 'queued' && state.status !== 'running') return
    if (pollTimer) return
    startPolling(state.kgVersion)
  }

  /** 轮询超时/连续失败后的显式重试：允许从 failed 状态重新挂表。 */
  function retryPolling(): void {
    const state = buildState.value
    if (!state?.kgVersion) return
    errors.value.build = null
    state.error = null
    state.status = 'running'
    stopPolling()
    startPolling(state.kgVersion)
  }

  /** 页面卸载/切换时清理轮询（仅在真正需要放弃任务时调用）。 */
  function dispose(): void {
    stopPolling()
  }

  function clear(): void {
    stopPolling()
    statusToken += 1
    buildOrigin = null
    pollAttempts = 0
    pollDeadline = 0
    versions.value = []
    latestReady.value = null
    selected.value = null
    status.value = null
    statusTask.value = null
    statusMissing.value = false
    artifacts.value = []
    buildState.value = null
    evidence.value = {}
    subgraph.value = {}
    loading.value = {
      versions: false,
      status: false,
      evidence: false,
      subgraph: false,
      build: false,
    }
    errors.value = {
      versions: null,
      status: null,
      evidence: null,
      subgraph: null,
      build: null,
    }
    persistSelected(null)
  }

  // store 被销毁时停止轮询，避免忘记调用 dispose 造成泄漏。
  onScopeDispose(stopPolling)

  return {
    versions,
    latestReady,
    selected,
    status,
    statusTask,
    statusMissing,
    artifacts,
    buildState,
    loading,
    errors,
    evidence,
    subgraph,
    loadVersions,
    loadStatus,
    selectVersion,
    build,
    loadEvidence,
    loadSubgraph,
    resumePolling,
    retryPolling,
    dispose,
    clear,
  }
})
