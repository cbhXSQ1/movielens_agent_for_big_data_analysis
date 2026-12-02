// FE-KG-1 · 迭代三知识图谱端点封装（spec §4）。
// 只走 Agent 的 7 条 REST，不直连 MCP；口令由 Agent 注入。
// 业务失败一律 HTTP 200 + `{ok:false,error:{code,message,details,suggested_action}}`，
// 由 http.ts 统一转成 ApiError。

import {
  buildUrl,
  getJson,
  postJson,
  requestText,
  type HttpOptions,
  type QueryParams,
} from './http'

// ---------------------------------------------------------------------------
// 类型（字段以 docs/hadoop/迭代三_知识图谱_数据契约.md 为准，宽松接收）
// ---------------------------------------------------------------------------

/** 产物格式：决定能否在线预览。 */
export type KgArtifactKind =
  | 'json'
  | 'jsonl'
  | 'csv'
  | 'tsv'
  | 'md'
  | 'sha256'
  | 'npz'
  | 'other'
  | string

/** 产物用途：前端按此分组展示。 */
export type KgArtifactRole =
  | 'manifest'
  | 'nodes'
  | 'edges'
  | 'quarantine'
  | 'derived'
  | 'projection'
  | 'checksums'
  | 'communities'
  | 'subgraph'
  | 'ranking'
  | 'result'
  | 'metrics'
  | string

export interface KgArtifact {
  id: string
  title: string
  kind: KgArtifactKind
  role: KgArtifactRole
  path: string
  size: number
  kg_version?: string
  result_id?: string
  [key: string]: unknown
}

export interface KgVersionSummary {
  kg_version: string
  data_version: string
  status: string
  ready: boolean
  created_at: string
  manifest_hash?: string | null
  [key: string]: unknown
}

export interface KgCounts {
  users?: number
  movies?: number
  genres?: number
  rated_edges?: number
  high_rated_edges?: number
  belongs_edges?: number
  dangling_nodes?: number
  [key: string]: unknown
}

export interface KgCheck {
  name: string
  status: string
  expected?: unknown
  actual?: unknown
  detail?: string
  [key: string]: unknown
}

export interface KgValidation {
  status: string
  checks: KgCheck[]
  /** 契约：与 `checks[]` 同形，是失败项的对象数组，不是名字数组。 */
  failed_checks?: KgCheck[]
  [key: string]: unknown
}

export interface KgDependency {
  model_id: string
  task_type?: string
  algorithm?: string
  version_fingerprint?: string
  data_version?: string
  [key: string]: unknown
}

export interface KgProjection {
  status: string
  kind?: string
  params?: Record<string, unknown>
  cache_file?: string | null
  cache_sha256?: string | null
  node_count?: number
  edge_count?: number
  [key: string]: unknown
}

/** `get_kg_status` 的业务体。 */
export interface KgStatus {
  kg_version: string
  ready: boolean
  data_version?: string | null
  time_boundaries?: Record<string, unknown> | null
  counts?: KgCounts | null
  coverage?: Record<string, unknown> | null
  attribute_provenance?: Record<string, unknown> | null
  limitation_note?: string | null
  anomalies?: Record<string, unknown> | null
  validation?: KgValidation | null
  dependencies?: Record<string, KgDependency> | null
  projections?: Record<string, KgProjection> | null
  manifest_hash?: string | null
  created_at?: string | null
  [key: string]: unknown
}

export interface KgEvidenceEntity {
  entity_type: string
  entity_id: string
  node_id: string
  label?: string
  attributes?: Record<string, unknown>
  source?: string
  train_cutoff?: string
  kg_version?: string
  evidence_type?: string
  [key: string]: unknown
}

export interface KgEvidenceEdge {
  type: string
  direction?: string
  source_node?: string
  target_node?: string
  weight?: number | null
  rating?: number | null
  ts?: number | null
  is_high?: boolean | null
  in_projection?: boolean
  derived?: boolean
  source?: string
  kg_version?: string
  [key: string]: unknown
}

export interface KgEvidenceDerived {
  /** 聚类/坐标形态由远端决定（对象或数组），原样展示，不做结构假设。 */
  clusters?: unknown
  coords?: unknown
  [key: string]: unknown
}

export interface KgEvidence {
  entity: KgEvidenceEntity
  edges: KgEvidenceEdge[]
  derived?: KgEvidenceDerived | null
  [key: string]: unknown
}

export interface KgSubgraphNode {
  node_id: string
  entity_type?: string
  entity_id?: string
  label?: string
  attributes?: Record<string, unknown>
  community_id?: number
  [key: string]: unknown
}

export interface KgSubgraphEdge {
  edge_id?: string
  type?: string
  source_node: string
  target_node: string
  weight?: number
  rating?: number | null
  is_high?: boolean | null
  source?: string
  [key: string]: unknown
}

export interface KgSubgraphStats {
  node_count?: number
  edge_count?: number
  entity_counts?: Record<string, number>
  relation_counts?: Record<string, number>
  truncated?: boolean
  node_limit?: number
  min_rating?: number
  depth?: number
  [key: string]: unknown
}

export interface KgSubgraph {
  kg_version?: string
  data_version?: string
  view?: string
  center?: Record<string, unknown> | null
  nodes: KgSubgraphNode[]
  edges: KgSubgraphEdge[]
  stats: KgSubgraphStats
  params?: Record<string, unknown>
  source_note?: string
  [key: string]: unknown
}

export interface KgBuildRequest {
  data_version?: string
  cluster_model_id?: string
  reduction_model_id?: string
  projection_params?: Record<string, unknown>
  tag?: string
}

export interface KgVersionsResponse {
  ok?: boolean
  versions: KgVersionSummary[]
  latest_ready: string | null
  [key: string]: unknown
}

export interface KgStatusResponse {
  ok?: boolean
  /** 排队/运行阶段可能为空，调用方需判空。 */
  kg_status?: KgStatus | null
  task_id?: string
  status?: string
  stage?: string
  progress_percent?: number
  estimated_seconds?: number
  started_at?: string
  finished_at?: string
  artifacts?: KgArtifact[]
  error?: Record<string, unknown>
  [key: string]: unknown
}

export interface KgEvidenceResponse {
  ok?: boolean
  kg_evidence: KgEvidence
  [key: string]: unknown
}

export interface KgSubgraphResponse {
  ok?: boolean
  kg_subgraph: KgSubgraph
  [key: string]: unknown
}

export interface KgBuildResponse {
  ok?: boolean
  task_id?: string
  kg_version?: string
  status?: string
  status_label?: string
  status_cn?: string
  task_type?: string
  data_version?: string
  params?: Record<string, unknown>
  time_boundaries?: Record<string, unknown>
  created_at?: string
  estimated_seconds?: number
  estimated_seconds_note?: string
  [key: string]: unknown
}

export interface KgEvidenceParams {
  entityType: 'user' | 'movie' | 'genre' | string
  entityId: string | number
  limit?: number
  kgVersion?: string
}

export interface KgSubgraphParams {
  centerType?: 'user' | 'movie' | 'genre' | string
  centerId?: string | number
  nodeTypes?: string
  depth?: 1 | 2 | number
  nodeLimit?: number
  minRating?: number
  minUsers?: number
  minMovies?: number
  minGenres?: number
  kgVersion?: string
}

// ---------------------------------------------------------------------------
// 端点
// ---------------------------------------------------------------------------

/** `GET /api/kg/versions`。 */
export function listKgVersions(
  options: Omit<HttpOptions, 'method' | 'body'> = {},
): Promise<KgVersionsResponse> {
  return getJson<KgVersionsResponse>('/api/kg/versions', options)
}

/** `GET /api/kg/status`；不传版本时由远端取最新就绪版本。 */
export function getKgStatus(
  kgVersion?: string | null,
  options: Omit<HttpOptions, 'method' | 'body'> = {},
): Promise<KgStatusResponse> {
  return getJson<KgStatusResponse>('/api/kg/status', {
    ...options,
    query: {
      ...(kgVersion ? { kg_version: kgVersion } : {}),
      ...(options.query ?? {}),
    },
  })
}

/** `GET /api/kg/evidence`。 */
export function getKgEvidence(
  params: KgEvidenceParams,
  options: Omit<HttpOptions, 'method' | 'body'> = {},
): Promise<KgEvidenceResponse> {
  const query: QueryParams = {
    entity_type: params.entityType,
    entity_id: params.entityId,
    limit: params.limit,
    kg_version: params.kgVersion,
  }
  return getJson<KgEvidenceResponse>('/api/kg/evidence', {
    ...options,
    query: { ...query, ...(options.query ?? {}) },
  })
}

/** `GET /api/kg/subgraph`。 */
export function getKgSubgraph(
  params: KgSubgraphParams = {},
  options: Omit<HttpOptions, 'method' | 'body'> = {},
): Promise<KgSubgraphResponse> {
  const query: QueryParams = {
    center_entity_type: params.centerType,
    center_entity_id: params.centerId,
    node_types: params.nodeTypes,
    depth: params.depth,
    node_limit: params.nodeLimit,
    min_rating: params.minRating,
    min_users: params.minUsers,
    min_movies: params.minMovies,
    min_genres: params.minGenres,
    kg_version: params.kgVersion,
  }
  return getJson<KgSubgraphResponse>('/api/kg/subgraph', {
    ...options,
    query: { ...query, ...(options.query ?? {}) },
  })
}

/** `POST /api/kg/build`：异步受理，立即返回 `kg_version`。 */
export function buildKnowledgeGraph(
  body: KgBuildRequest = {},
  options: Omit<HttpOptions, 'method' | 'body'> = {},
): Promise<KgBuildResponse> {
  return postJson<KgBuildResponse>('/api/kg/build', body, options)
}

/** 图谱目录文件下载直链（Agent 中转，口令不进地址）。 */
export function kgDownloadUrl(kgVersion: string, path: string): string {
  return buildUrl('/api/kg/download', { kg_version: kgVersion, path })
}

/** 分析结果文件下载直链（Agent 中转）。 */
export function kgResultDownloadUrl(resultId: string, path: string): string {
  return buildUrl('/api/kg/results/download', { result_id: resultId, path })
}

/** 预览图谱目录中的文本产物（jsonl/csv/md 等）。 */
export function previewKgFile(
  kgVersion: string,
  path: string,
): Promise<string> {
  return requestText('/api/kg/download', { query: { kg_version: kgVersion, path } })
}

/** 预览分析结果目录中的文本产物。 */
export function previewKgResultFile(
  resultId: string,
  path: string,
): Promise<string> {
  return requestText('/api/kg/results/download', {
    query: { result_id: resultId, path },
  })
}
