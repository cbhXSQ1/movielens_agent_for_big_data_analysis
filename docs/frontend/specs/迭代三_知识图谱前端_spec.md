# 迭代三 · 知识图谱前端 Spec

> 状态：已评审并实现（前端侧，2026-12-01）；Agent 接口待合入后联调
> 范围：宿主机 `frontend/`（Vue 3 工程）的知识图谱页与左栏图谱段
> 依赖：Agent 侧 `/api/kg/*`（见 `docs/requirements/接下来的任务/迭代三_Agent侧任务单.md`）
> 原型：`docs/frontend/iteration3-kg-demo.html`（静态可交互，视觉与交互基线）

---

## 1. 背景与目标

迭代一重构把清洗、五维评分、报告与资源管理搬进了 Web 控制台；迭代二补上了机器学习模型库与结果三视图。迭代三新增知识图谱能力：远端已交付 11 项工具（构图、版本/状态、8 项分析），Agent 侧正在补 REST 面与结果板块映射。

本期目标：让用户在界面里**看见图谱、验证图谱、用图谱**，并且所有数字都来自真实工具返回。

### 1.1 目标

1. 在左栏资源面板新增「图谱」段：版本列表、构图入口、产物下载。
2. 中栏「知识图谱」标签从占位页变为真实页面：状态卡 + 结果板块 + 子图双视图 + 证据抽屉 + 算法对照。
3. 7 类 KG 结果板块（`kg_status` / `kg_versions` / `recommendation` / `graph_mining` / `link_analysis` / `kg_evidence` / `kg_subgraph`）与 `comparison` 板块都能结构化渲染，缺字段不崩、不造数。其中：
   - 推荐项必须能展开**可核验的图谱证据路径**（课程 §3「每项推荐应附带可核验证据」）；
   - 图挖掘必须渲染**代表性子图**（课程 §4）；
   - 对照卡必须展示两算法的**参数（若提供）、评价指标、资源开销与实际差异**（课程 §6「算法对照」）。
4. 从 UI 发起构图并看到真实进度（REST 受理 + 前端轮询）。
5. 前端错误码与远端 11 枚 KG 错误码对齐，`suggested_action` 直接展示。

### 1.2 非目标

- 不做 8 项分析的配参表单（推荐/社区/PageRank 的参数由对话触发）。
- 不做「历史分析结果列表」与「任意两条结果对比」（远端没有列结果能力，见 §12）。
- 不把构图接入 Agent 的 SSE 长任务机制（不改 `LongTaskManager`）。
- 不新增中栏标签种类（`kg` 已是固定标签）。
- 不改远端工具表、不改 MCP 协议、不改契约版本。

---

## 2. 关键决策（含理由）

| # | 决策 | 理由 |
|---|---|---|
| D1 | 范围取 B：只读浏览 + 结果渲染 + UI 构图；分析走对话 | 分析参数多、表单成本高；对话已能触发且结果可由板块渲染 |
| D2 | 子图默认**三列**（用户→电影→类型），双击节点切**径向聚焦**，双击中心/空白返回 | 三列看全局结构，径向看邻域；比单一径向图可读 |
| D3 | 构图走 `POST /api/kg/build` + 前端 3 秒轮询 | KG 页面是资源视图，不应强制先有对话；Agent 改动最小 |
| D4 | `comparison` 做完整对照；配对限定「同一对话、同一 `kg_version`、同 `task_type` 的最近两条」，由 Agent 计算 | 远端明确不产出 comparison；无列结果接口，只能靠会话内结果 |
| D5 | 信息架构：中栏 KG 标签放状态与结果；左栏资源面板新增第六段放版本/构图/产物 | 与「模型」段的资源管理语义一致；版本选择不重复 |
| D6 | 证据与子图由结果驱动：点条目/节点开抽屉；抽屉里可换实体、切聚焦 | 组件最少；避免常驻查询表单 |
| D7 | 实现照抄模型链路：`api/kg.ts` + `stores/kg.ts` + `components/kg/*` | 与现有 `models` 五段式同构，可测、可维护 |
| D8 | 不在运行时内置假数据；测试用 `vi.mock`，视觉验证用静态原型 | 保持「页面不出现预置数字」的红线 |
| D9 | 单击 = 证据（延迟 220ms 区分双击）；双击 = 聚焦；抽屉按钮也可聚焦 | 单击语义稳定，双击作为快捷方式；两条路都保留 |

---

## 3. 系统上下文与数据流

### 3.1 两条通道

| 数据 | 来源 | 落点 | 触发 |
|---|---|---|---|
| 版本列表、版本状态、证据、子图、构图 | `/api/kg/*` | `stores/kg.ts` | 左栏图谱段、状态卡、结果条目 |
| 分析结果板块（7 类 + comparison） | SSE `result_payload.blocks` | `stores/tasks.ts`（既有） | 对话触发分析 |
| 产物下载 | `/api/kg/download`、`/api/kg/results/download` | 直链 `<a>`，不入 store | 左栏产物行 |

**边界**：不把 `blocks` 复制进 `kg` store，也不把 REST 数据写进 `tasks` store。两边只在 `KgView` 渲染时汇合。

### 3.2 数据流

```
KgView 挂载
  └─ kg.loadVersions()
       └─ selected = localStorage || latestReady
            └─ kg.loadStatus(selected)

左栏「图谱」段
  ├─ 版本行点击 → kg.selectVersion(v) → loadStatus(v)
  ├─ 构图按钮 → kg.build(form) → POST → 轮询 status
  └─ 产物行 → 直链下载

对话触发分析
  └─ tasks.currentResult.blocks
       ├─ recommendation / link_analysis / graph_mining → 卡片
       ├─ comparison → 对照卡
       ├─ 点条目 → kg.loadEvidence(type, id) → 抽屉
       └─ 双击节点 / 「以此为中心」 → kg.loadSubgraph(center) → 径向
```

---

## 4. 接口契约

前端只消费 Agent 的 7 条 REST；**不直连 MCP**（口令只在后端）。返回形状以 `迭代三_Agent侧任务单.md` 第 8 节为准。

### 4.1 端点

| 方法 | 路径 | 参数 |
|---|---|---|
| GET | `/api/kg/versions` | 无 |
| GET | `/api/kg/status` | `kg_version?` |
| GET | `/api/kg/evidence` | `entity_type`（user/movie/genre，必填）、`entity_id`（必填）、`limit?`（1–50）、`kg_version?` |
| GET | `/api/kg/subgraph` | `center_entity_type?`、`center_entity_id?`（同给或同不给）、`node_types?`、`depth?`（1–2）、`node_limit?`（10–500）、`min_rating?`（1–5）、`kg_version?` |
| POST | `/api/kg/build` | body：`data_version?`、`cluster_model_id?`、`reduction_model_id?`、`projection_params?`、`tag?` |
| GET | `/api/kg/download` | `kg_version`、`path` |
| GET | `/api/kg/results/download` | `result_id`、`path` |

### 4.2 成功返回（前端关心的顶层键）

```text
versions  →  { ok, versions[], latest_ready }
status    →  { ok, kg_status{}, task_id, status, stage, progress_percent, estimated_seconds, artifacts[] }
evidence  →  { ok, kg_evidence{} }
subgraph  →  { ok, kg_subgraph{} }
build     →  { ok, task_id, kg_version, status, status_cn, data_version, params{}, time_boundaries{}, created_at, estimated_seconds }
```

### 4.3 失败信封

```json
{ "ok": false, "error": { "code": "...", "message": "...", "details": {}, "suggested_action": "..." } }
```

- JSON 路由 HTTP 状态恒为 200，成败看 `ok`。
- `suggested_action` 是面向用户的中文，直接显示，不再自行编写文案。
- 前端 `api/http.ts` 的 `ERROR_CODE_TEXT` 追加「迭代三」分组，11 枚：

```text
GRAPH_NOT_READY / GRAPH_VALIDATION_FAILED / USER_NOT_FOUND / MOVIE_NOT_FOUND /
GENRE_NOT_FOUND / USER_NOT_IN_GRAPH / MOVIE_NOT_IN_GRAPH /
USER_HISTORY_INSUFFICIENT / NO_VALID_CONNECTION / TOPIC_EMPTY / NOT_CONVERGED
```

### 4.4 下载

两条直链由 `<a href download>` 使用，不经过 fetch；口令由 Agent 注入。

---

## 5. 状态设计（`stores/kg.ts`）

```ts
type KgDomain = 'versions' | 'status' | 'evidence' | 'subgraph' | 'build'

interface KgBuildState {
  kgVersion: string
  status: string          // queued | running | succeeded | failed | aborted
  stage: string
  progress: number
  error: string | null
}

state:
  versions: KgVersionSummary[]
  latestReady: string | null
  selected: string | null                  // localStorage: movielens.kg.version
  status: KgStatus | null
  statusTask: { task_id, status, stage, progress_percent, estimated_seconds } | null
  artifacts: KgArtifact[]
  loading: Record<KgDomain, boolean>
  errors:  Record<KgDomain, string | null>
  buildState: KgBuildState | null          // 动作仍叫 build()，状态对象改名避免与 action 冲突
  evidence: Record<string, KgEvidence>     // key: `${kgVersion}:${type}:${id}:${limit}`
  subgraph: Record<string, KgSubgraph>     // key: `${kgVersion}:${center}:${depth}:${limit}:${minRating}`
```

### 5.1 行为

- `loadVersions()`：成功后写 `versions/latestReady`；若 `selected` 为空或已不存在，取 `latestReady`。
- `selectVersion(v)`：写 `selected` + localStorage，再 `loadStatus(v)`。
- `loadStatus(v?)`：缺省用 `selected`；同时把 `task_id/status/stage/progress_percent` 写入 `statusTask`。
- `build(form)`：POST；成功写 `buildState`（`queued`），启动轮询；失败写 `errors.build` 并保留 `suggested_action`。
- 轮询：每 3000ms 调 `getKgStatus(kgVersion)` 并更新 `buildState`/状态卡；终态 `succeeded|failed|aborted` 停止；最长 200 次、墙钟 10 分钟；连续 3 次网络错误停止并置错；`dispose()` 清理。
- `loadEvidence(type, id, opts)` / `loadSubgraph(params)`：按缓存键命中直接返回，否则请求并写缓存。
- 错误按域隔离：版本列表失败不影响状态卡，证据失败不影响子图。
- 切换图谱版本时清空 `status/evidence/subgraph` 的当前值（缓存保留，按 `kgVersion` 隔离）。

### 5.2 与其它 store 的关系

- 连接判断放在**视图层**：`ResourcesPanel` / `KgView` 仅在 `connection.connected` 时调用；store 不内建短路，避免手动刷新被静默吞掉。
- 不读写 `tasks`；结果板块由视图层从 `tasks.currentResult` 取。
- 不新增 Pinia 插件或持久化中间件；只持久化 `selected`。

---

## 6. 文件结构

```text
frontend/src/
  api/
    kg.ts                    新增：类型 + 7 条端点 + 两个直链构造
    http.ts                  修改：11 枚 KG 错误码文案
  stores/
    kg.ts                    新增：版本/状态/构建轮询/证据与子图缓存
  views/
    tabs/KgView.vue          重写：状态卡 + 结果板块 + 子图 + 对照
    panels/ResourcesPanel.vue 修改：SEGMENTS 增加 kg，接 KgSection
  components/
    kg/
      KgStatusCard.vue       状态、计数、覆盖、校验、依赖、投影
      KgBuildForm.vue        构图表单（左栏）
      KgVersionList.vue      版本列表（左栏）
      KgResultBlocks.vue     按板块键分派
      KgRecommendationCard.vue
      KgRankingCard.vue
      KgCommunityCard.vue
      KgComparisonCard.vue
      KgSubgraphView.vue     双视图 + 控件 + 图例
      KgEvidenceDrawer.vue   实体证据 + 换实体 + 切聚焦
      kgLayout.ts            纯函数：columnsLayout / radialLayout
      kgFormat.ts            纯函数：百分比、系数、截断、排序
    resources/
      KgSection.vue          左栏第六段容器（四态）
  __tests__/
    kg.api.test.ts
    stores.kg.test.ts
    kg.layout.test.ts
    kg.blocks.test.ts
    kg.view.test.ts
    kg.subgraph.test.ts
    kg.evidence.test.ts
    resources.kg.test.ts
```

命名约定沿用现有：`data-testid` 用英文小写短横线；每个视图/面板一个稳定根 testid。

---

## 7. 页面设计

### 7.1 左栏「图谱」段（`KgSection.vue`）

四态：加载（`n-spin`）、空（`n-empty` + 构图 CTA）、错误（独立 `<p>` + 重试）、有数据（列表）。

顺序：
1. 版本列表：版本号、状态标签（就绪/失败/运行中）、数据版本、时间；点击切换。
2. 构图表单：数据版本（从 `/api/data/published` 已有的版本里选，缺省 `ml1m-clean-v1`）、聚类模型、降维模型（从 `/api/models` 里按 `task_type` 过滤）、标签（可选）。
3. 构图按钮：提交后禁用，显示当前阶段与百分比（复用 `kg.build`）。
4. 产物：`kg_status.artifacts` 里的条目，`role` 分组、`kind` 决定是否可预览；下载直链。

### 7.2 中栏「知识图谱」标签（`KgView.vue`）

从上到下：

1. **页头**：标题 + 选中版本 + 数据版本 + 就绪状态；「刷新状态」。
2. **状态卡**：4 个大数字（用户/电影/类型/评分边）、覆盖三条、7 项校验、两个依赖模型、两张投影。
3. **结果区**（按 `blocks` 出现的顺序固定为推荐 → 排序 → 社区 → 子图 → 对照）：
   - 没有结果时显示空态：「在对话里让它跑一次分析，例如：用协同过滤给用户 1 推荐 10 部电影」。
   - 每张卡片顶部有一行**执行情况**：`algorithm` / `result_id` / `kg_version` / `run_seconds`（有则显示），失败时显示 `suggested_action`。
   - 每个卡片右上角标注 `kg_version`/`result_id`，与当前选中版本不一致时加「来自其他版本」标签。
   - 推荐卡每一行可展开证据路径；社区卡必须画代表性子图（见 §9）。
4. **子图**：见 §8。
5. **证据抽屉**：见 §9.4。

### 7.3 版本不一致的处理

状态卡永远反映 `kg.selected` 的图谱；结果板块自带 `kg_version`，**照常渲染但标注**，不静默替换、不自动切版本。

---

## 8. 子图双视图

### 8.1 数据

- 输入：`KgSubgraph`（`nodes[]`、`edges[]`、`stats`、`center`、`params`）。
- 来源优先级：用户交互查询（`kg.loadSubgraph`）> 对话结果 `blocks.kg_subgraph`。
- `node_limit` 默认 65、`depth` 默认 2、`min_rating` 默认 1；`stats.truncated` 为真时必须显示「已截断」。

### 8.2 三列布局（默认）

- 列：用户（x=128）→ 电影（x=400）→ 类型（x=664），画布 780×420。
- 排序：电影按与中心实体的评分降序；用户/类型按「所连电影在中间列的次序」排序，减少交叉。
- 节点标签：用户左对齐、电影/类型右对齐；电影名超过 26 字符截断。
- 边：只跨相邻列，走水平三次贝塞尔；`rated` 实线、`belongs` 虚线；`rating ≥ 4` 颜色更深。
- 列头显示 `类型 · 数量`；空列（如深度 1 的类型列）不画。

### 8.3 径向聚焦

- 由「双击节点」或「抽屉里的以此为中心展开」进入；中心为选中实体。
- BFS 取 1~2 跳；中心半径 10，1 跳 112px，2 跳 182px；1 跳按类型排序，2 跳按所连 1 跳节点的角度排序。
- 顶部：面包屑「← 返回全局视图（三列）」+「中心：xxx」标签。
- 双击中心节点或空白处返回；双击其他节点换中心。
- 深度/上限/最低评分在两种视图都生效；超限保中心，`stats.truncated` 为真时提示。

### 8.4 交互

| 操作 | 行为 |
|---|---|
| 单击节点 | 220ms 后打开证据抽屉 |
| 双击节点 | 三列：以它为中心聚焦；径向：换中心 |
| 双击中心 / 空白（径向） | 返回三列 |
| 悬停节点 | 只保留该节点与直接邻居，其余透明度 0.14 |
| 点面包屑 | 返回三列 |

### 8.5 纯函数

`kgLayout.ts` 导出：

```ts
columnsLayout(nodes, edges, opts): { nodes: PositionedNode[]; edges: Edge[]; truncated: boolean }
radialLayout(centerId, nodes, edges, opts): { nodes: PositionedNode[]; edges: Edge[]; truncated: boolean }
```

约束：确定性（同样输入同样输出）、不依赖 DOM、不读全局状态。

---

## 9. 结果板块渲染

| 板块键 | 组件 | 最小字段 | 空/缺字段行为 |
|---|---|---|---|
| `kg_status` | `KgStatusCard`（结果内嵌版） | `kg_version`、`ready`、`counts`、`validation` | 缺项逐项不显示 |
| `kg_versions` | 版本选择器（内嵌） | `versions`、`latest_ready` | 空列表显示「暂无版本」 |
| `recommendation` | `KgRecommendationCard` | `items[]`（含 `evidence.paths`）、`recommended_count`、`algorithm`、`run_seconds` | 无 `items` 时显示「本次没有可推荐项」；无证据时该行标注「未提供证据路径」 |
| `graph_mining` | `KgCommunityCard` | `communities[]`、`metrics`、`subgraph`（nodes/edges）、`params` | 缺 `communities` 时降级为统计摘要；缺 `subgraph` 时只显示统计，不画空图 |
| `link_analysis` | `KgRankingCard` | `ranking[]`、`convergence` | 缺 `ranking` 时显示空态 |
| `kg_evidence` | `KgEvidenceDrawer`（只读模式） | `entity`、`edges[]` | 无 `derived` 时整段隐藏 |
| `kg_subgraph` | `KgSubgraphView` | `nodes[]`、`edges[]`、`stats` | 空子图显示 `NO_VALID_CONNECTION` 文案 |
| `comparison` | `KgComparisonCard` | `derived_from`、`algorithms[]`（含 `params`，若有）、`metric_deltas`、`resource_deltas` | 缺任一算法不渲染对照卡 |

渲染纪律：
- 比率原值接收、展示 ×100；相关系数/轮廓系数/ARI/NMI 按 −1~1 原值；`novelty_bits` 按 bit。
- 推荐分数：内容推荐 0~1、CF 1~5；链接分析同显 `score` 与 `score_permille`。
- 不排序、不重算、不补零；后端给什么展示什么。

---

### 9.1 推荐证据（可核验依据）

课程要求「每项推荐应附带来自知识图谱的可核验证据」。`recommendation.items[].evidence` 已带三类证据：

- `paths[]`：节点链（如 `u:1 → m:260 → u:2 → m:1210`）与边（`type` / `rating` / `is_high`）；
- `shared_terms[]`：内容推荐用，`term` / `user_weight` / `item_weight`；
- `source_movies[]`：协同过滤用，`movie_id` / `rating` / `contribution`。

渲染规则：
- 每行可展开/收起，默认收起；展开状态按 `movie_id` 记忆（同一会话内切换标签不丢）。
- 路径按「节点链 + 边标签」展示；节点可点开证据抽屉，边显示 `rated 5★` 或 `belongs`。
- 行内提供「在图谱中查看」：切到子图并聚焦该电影（复用 `kg.loadSubgraph` + 径向）。
- 证据为空时显示「本次结果未提供证据路径」，**不隐藏整行、不编造**。

### 9.2 社区代表性子图

课程要求展示「代表性子图」。数据来自 `graph_mining.subgraph`：

```text
nodes[{ node_id, community_id }]
edges[{ source_node, target_node, weight }]
node_count / edge_count / scope / community_ids
```

- 用紧凑的三列/分组布局：节点按 `community_id` 着色（同社区同色），边宽按 `weight` 映射，最多展示 30 个节点。
- 节点没有 `entity_type` 与 `label`，只显示 `movie_id` 简写；点击仍可调 `get_graph_evidence(movie)`。
- 超过上限时显示「仅展示代表性子图（共 N 节点）」。
- `subgraph` 缺失时：社区卡只显示 `communities` 摘要与代表电影，不画空图。

### 9.3 算法对照卡

- 两张算法卡：`result_id`、`algorithm`、`algorithm_version`，以及 `params`（**仅当 Agent 在 `comparison.algorithms[]` 里提供时显示**）。
- 指标：推荐/链接用 `top_k_overlap`；图挖掘用 `nmi` / `ari`；另一侧为 `null` 时不显示该行。
- 差值表：`metric_deltas`、`resource_deltas`（`left/right/delta`，正负着色）。
- `versions_match=false` 时显示醒目提示；`note` 原样展示，不翻译、不省略。
- 缺任一算法或 `derived_from` 不足两条 → 整卡不渲染。

### 9.4 证据抽屉

- **打开**：单击任意节点、推荐行、榜单项、社区成员；或点击「在图谱中查看」。
- **内容**：`entity`（类型/编号/属性）、`derived`（聚类/坐标/社区，若有）、`edges[]`（方向 `in/out`、类型、评分、权重、来源）。
- **操作**：
  - 「换实体」：输入 `user:344` / `movie:260` / `genre:Action`，调 `get_graph_evidence`；
  - 「以此为中心展开」：切径向聚焦（见 §8.3）；
  - 关闭：右上角 ×、遮罩点击、`Esc`。
- **空值**：`derived` 缺失时整段隐藏；`edges` 为空显示「该实体没有可见的边」；加载/错误互不阻塞主页面。
- **布局**：在 `.content` 内绝对定位，宽 400px、窄屏全宽；打开时焦点移入抽屉，关闭后归还触发元素。

## 10. 错误、空态与加载

| 场景 | 表现 |
|---|---|
| 未连接远端 | 左栏图谱段与 KG 标签都显示「未接入能力服务」+ 设置入口 |
| 首次无图谱（`GRAPH_NOT_READY`） | 状态卡空态 + 「去左栏构建图谱」 |
| 构图被占用（`TASK_ALREADY_RUNNING`） | 显示占用者 `details.occupier` 与 `suggested_action` |
| 校验失败（`GRAPH_VALIDATION_FAILED`） | 状态卡红色 + `failed_checks[]` 列表 |
| 证据/子图错误 | 抽屉/子图区内独立错误 + 重试，不影响状态卡 |
| 轮询连续失败 | 停止轮询，显示「进度查询失败」+ 重试按钮 |
| 结果板块缺字段 | 该板块局部降级，不拖垮整页 |

所有错误文案优先用 `suggested_action`，其次用本地码表。

---

## 11. 测试策略

- 端点层：stub `fetch`，断言 pathname/query/编码（仿 `models.test.ts`）。
- store：`vi.useFakeTimers` 驱动轮询，断言 3 秒、终态停止、10 分钟上限、连续失败停止、缓存键隔离（仿 `stores.models.test.ts`）。
- 布局：`columnsLayout`/`radialLayout` 的确定性、排序、截断、BFS 跳数（纯函数单测）。
- 组件：`centerTabs.views.test.ts` 的 `vi.hoisted + vi.mock('@/api/kg')` 模板。
- 回归：现有 46 个测试文件、386 条用例必须保持全绿；`ResourcesPanel` 由 5 段变 6 段，相关断言要同步。
- 视觉：以 `docs/frontend/iteration3-kg-demo.html` 为基线做人工核对。

---

## 12. 依赖、风险与未决

| 项 | 影响 | 处置 |
|---|---|---|
| Agent `/api/kg/*` 尚未落地 | 无法真实联调 | 先按冻结契约写 `api/kg.ts` 与测试 mock；联调放最后阶段 |
| Agent 的 C2（同步结果板块）未落地 | 自动模式下拿不到 `blocks` | 视为上线前置条件；未完成时页面显示「暂无结果」，不造假 |
| 无「列分析结果」接口 | comparison 只能会话内配对 | 已在 D4 限定；不做历史结果挑选 |
| 本机无 `var/kg` | 无法本地看到真实图谱 | 用契约样例做测试；真实演示需虚拟机先构图 |
| 500 节点上限 | 径向可能拥挤 | 默认 65，超限提示；不引入图库 |
| 版本不一致 | 结果与状态卡可能不同版本 | 标注「来自其他版本」，不自动切换 |
| `comparison.algorithms[]` 不含 `params` | 对照卡无法展示算法参数（课程要求） | Agent 侧**加性**补 `params`；前端有则显示、无则隐藏该列 |
| 未指定算法时 Agent 只调了一种 | 对照卡无数据（课程要求「未指定时调两种」） | Agent 侧提示词/策略保证一轮内调两种；前端不自行补算 |
| 图谱未就绪时仍可触发分析 | 课程要求「阻止三个任务运行」 | 前端禁用分析入口 CTA 并提示先构图；对话侧由 `GRAPH_NOT_READY` 拒绝 |

---

## 13. 验收标准

1. `npm run test` 全绿（既有 386 条 + 新增用例）。
2. `npm run build` 通过（`vue-tsc --noEmit` + `vite build`）。
3. 在 Agent 接口就绪后手工验收：
   - 左栏能看到版本列表并切换；无图谱时给出构图 CTA；
   - 发起构图后 3 秒内看到进度，终态后版本列表刷新；
   - 对话触发一次推荐/排序/社区，KG 标签能结构化渲染并标注 `result_id`；
   - 推荐项能展开 `evidence.paths`，并可从行内跳到该电影的子图聚焦；
   - 社区卡能画出 `graph_mining.subgraph` 的代表性子图（按社区着色）；
   - 对照卡展示两算法的参数（有则显示）、指标差值与资源差值；
   - 子图三列可读，双击进径向、双击中心/空白返回；
   - 证据抽屉能打开、换实体、切聚焦；
   - 算法对照展示两条 `result_id` 与差值；缺对照时不出现空卡。
4. 页面不出现任何预置/编造数字（契约样例只出现在测试与静态原型里）。

---

## 14. 与现有实现的衔接

- `shellConfig.ts` 的 `FIXED_TABS` 已有 `kg`，标签无需改。
- `RightRail` 的 `gridEntries` 已含 `kg`，无需改。
- `ResourcesPanel` 增加第六段；`resources` store 不新增字段，KG 数据走独立 store。
- `http.ts` 的错误码表追加一组；不改既有码的文案。
