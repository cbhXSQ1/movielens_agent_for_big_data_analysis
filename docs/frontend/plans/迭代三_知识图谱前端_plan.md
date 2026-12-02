# 迭代三 · 知识图谱前端实施 Plan

> 依据：`docs/requirements/接下来的任务/迭代三_知识图谱前端_spec.md`
> 原型：`docs/frontend/iteration3-kg-demo.html`
> 范围：只改 `frontend/`；不动 `agent/`、`hadoop/`、`config/`
> 总估时：约 10.5 人天（T1–T9 不依赖 Agent 代码，可先行；T10–T11 依赖 Agent 接口）
> 执行状态：T1–T9 已完成（55 个测试文件 / 487 条用例全绿，vue-tsc 通过）；T10 核心链路真数据联调通过（详见 `docs/frontend/plans/T10_联调记录.md`）；浏览器手工清单与 LLM 双算法对照待补；T11 文档已更新

---

## 0. 交付物

### 0.1 新增文件

```text
frontend/src/api/kg.ts
frontend/src/stores/kg.ts
frontend/src/components/kg/KgStatusCard.vue
frontend/src/components/kg/KgVersionList.vue
frontend/src/components/kg/KgBuildForm.vue
frontend/src/components/kg/KgResultBlocks.vue
frontend/src/components/kg/KgRecommendationCard.vue
frontend/src/components/kg/KgRankingCard.vue
frontend/src/components/kg/KgCommunityCard.vue
frontend/src/components/kg/KgComparisonCard.vue
frontend/src/components/kg/KgSubgraphView.vue
frontend/src/components/kg/KgEvidenceDrawer.vue
frontend/src/components/kg/kgLayout.ts
frontend/src/components/kg/kgFormat.ts
frontend/src/components/resources/KgSection.vue
frontend/src/__tests__/kg.api.test.ts
frontend/src/__tests__/stores.kg.test.ts
frontend/src/__tests__/kg.layout.test.ts
frontend/src/__tests__/kg.blocks.test.ts
frontend/src/__tests__/kg.view.test.ts
frontend/src/__tests__/kg.subgraph.test.ts
frontend/src/__tests__/kg.evidence.test.ts
frontend/src/__tests__/resources.kg.test.ts
```

### 0.2 修改文件

```text
frontend/src/views/tabs/KgView.vue          （占位页 → 真实页面）
frontend/src/views/panels/ResourcesPanel.vue（SEGMENTS + KgSection）
frontend/src/api/http.ts                    （11 枚 KG 错误码文案）
frontend/src/__tests__/resources.panel.test.ts（5 段 → 6 段断言）
```

### 0.3 不改动

- `shellConfig.ts`（`kg` 标签已在）
- `RightRail.vue`（`kg` 入口已在）
- `centerTabs` / `centerTabViews`（不新增标签种类）
- `stores/tasks.ts`（结果板块仍从 `currentResult` 读）

---

## 1. 阶段划分与依赖

```text
T1 api/kg.ts ──► T2 stores/kg.ts ──┬──► T3 左栏图谱段
                                   ├──► T4 状态卡
                                   ├──► T5 结果板块
                                   └──► T6 三列子图 ──► T7 径向聚焦
T1 ──► T8 证据抽屉 + 对照卡
T3–T8 ──► T9 空态/错误/响应式/回归
T9 ──► T10 与 Agent 联调（依赖接口就绪）
T10 ──► T11 验收与文档
```

- **T1–T9 不被 Agent 阻塞**：接口按冻结契约写，测试用 `vi.mock`；视觉对照静态原型。
- T10 之前不得把任何 fixture 接进运行时。

---

## 2. 任务明细

### T1 · 端点层与类型（0.5 天）

**目标**：前端有唯一的 KG 数据出口，后续所有组件不直接 `fetch`。

**步骤（TDD）**
1. 先写 `kg.api.test.ts`：
   - `listKgVersions()` → `GET /api/kg/versions`；
   - `getKgStatus('kg-1')` → `GET /api/kg/status?kg_version=kg-1`；
   - `getKgEvidence({...})` → 断言 query 编码与必填参数；
   - `getKgSubgraph({...})` → 断言 `node_types` 逗号串、数字参数在 URL 中序列化为字符串；
   - `buildKnowledgeGraph(body)` → `POST`、`Content-Type: application/json`；
   - 下载直链包含正确 query。
2. 实现 `api/kg.ts`：类型（`KgVersionSummary`/`KgStatus`/`KgEvidence`/`KgSubgraph`/`KgBuildRequest`/`KgBuildAccepted`）+ 7 个函数。
3. `api/http.ts` 追加 11 枚错误码文案（只加不改）。

**验收**
- `npm run test -- kg.api` 绿；
- `grep` 确认组件层没有直接 `fetch('/api/kg`。

---

### T2 · `stores/kg.ts`（1 天）

**目标**：版本、状态、构建轮询、证据/子图缓存集中管理。

**步骤（TDD）**
1. `stores.kg.test.ts` 先覆盖：
   - `loadVersions` 成功后 `selected` 取 `latest_ready`；localStorage 有值时优先；
   - `selectVersion` 触发 `loadStatus` 并持久化；
   - `build` 成功写 `build` 并启动轮询；`vi.advanceTimersByTime(3000)` 后调用一次 `getKgStatus`；
   - 终态（`succeeded/failed/aborted`）后不再请求；
   - 连续 3 次网络错误停止轮询并置 `errors.build`；
   - 200 次上限（10 分钟）停止；
   - `dispose()` 清理定时器（用 `vi.getTimerCount()`）；
   - 证据/子图缓存按 `kg_version` 隔离，不同版本不串；
   - 版本切换清空 `status`，但保留旧版本缓存。
2. 实现 store（Pinia options 或 setup 风格，与 `stores/models.ts` 一致）。

**验收**
- `npm run test -- stores.kg` 绿；
- 无 `setInterval` 泄漏（测试结束 `vi.getTimerCount() === 0`）。

---

### T3 · 左栏「图谱」段（0.5 天）

**目标**：资源面板第六段可用，能看版本、发起构图、下载产物。

**步骤（TDD）**
1. `resources.kg.test.ts`：
   - `ResourcesPanel` 渲染 6 个分段，`resources-tab-kg` 存在；
   - 未连接时显示空态，不请求；
   - 版本列表渲染 `kg-...` 与状态标签；
   - 点击版本行调用 `selectVersion`；
   - 构图表单提交调用 `build`，提交中按钮禁用；
   - 错误态显示 `suggested_action`；
   - 产物行 `href` 指向 `/api/kg/download?...`。
2. 实现 `KgSection.vue`（四态）、`KgVersionList.vue`、`KgBuildForm.vue`；改 `ResourcesPanel.vue` 的 `SEGMENTS`。

**验收**
- 现有 `resources.panel.test.ts` 同步为 6 段并保持绿；
- `npm run test -- resources` 绿。

---

### T4 · 状态卡（0.5 天）

**目标**：一屏说清「这张图是什么、多大、是否可信」。

**步骤（TDD）**
1. `kg.blocks.test.ts` 中先加 `KgStatusCard`：
   - 4 个大数字来自 `counts`，缺失项不显示（不显示 0）；
   - 校验 7 项，`failed_checks` 标红；
   - `ready=false` 时禁用依赖它的操作；
   - `dependencies` 两个模型编号原样展示；
   - `projections` 的 `status/node_count/edge_count`。
2. 实现组件；样式沿用 `.stat`/`.bar` 的 token（参考原型）。

**验收**
- 组件测试绿；无硬编码数字。

---

### T5 · 结果板块外壳与三张卡（2 天）

**目标**：对话触发的分析结果能结构化渲染。

**步骤（TDD）**
1. `kg.blocks.test.ts` 覆盖：
   - `KgResultBlocks` 按 `blocks` 键分派；未知键忽略（不崩）；
   - 推荐：`items[]` 的 rank/title/predicted/genres、`neighbors`、`recommended_count`；
   - 推荐行可展开 `evidence.paths`（节点链 + 边标签）与 `shared_terms`/`source_movies`；无证据时标注「未提供证据路径」；
   - 推荐行的「在图谱中查看」触发 `loadSubgraph` 并聚焦该电影（与 T7 联调）；
   - 每张卡片顶部有执行情况行（`algorithm`/`result_id`/`kg_version`/`run_seconds`）；
   - 排序：`ranking[]`、`convergence`、`score_meaning`；
   - 社区：`communities[]`、统计项；缺 `subgraph` 时降级；
   - 空 `items`/`ranking` 显示空态而不是空表；
   - 每个卡片标注 `result_id` 与 `kg_version`；
   - 与选中版本不一致时出现「来自其他版本」标签。
2. 实现 `KgResultBlocks`、`KgRecommendationCard`、`KgRankingCard`、`KgCommunityCard`、`kgFormat.ts`。

**验收**
- `npm run test -- kg.blocks` 绿；
- 数值格式：比率 ×100、分数保留 3 位、`score_permille` 同显。

---

### T6 · 子图三列（1 天）

**目标**：默认视图可读、可交互。

**步骤（TDD）**
1. `kg.layout.test.ts`：
   - `columnsLayout` 列 x 固定；用户/电影/类型分列；
   - 电影按中心评分降序；交叉排序稳定；
   - `node_limit` 截断时 `truncated=true` 且保中心；
   - 相同输入两次结果完全相等（确定性）。
2. `kg.subgraph.test.ts`：
   - 渲染节点/边数量与 `stats` 一致；
   - 悬停节点 → 非邻居透明度下降（断言 style）；
   - 点击节点 → `openEvidence` 被调用；
   - 空子图 → 显示 `NO_VALID_CONNECTION` 文案；
   - `stats.truncated` → 显示「已截断」。
3. 实现 `KgSubgraphView.vue` 的三列部分与 `kgLayout.ts`。

**验收**
- 两个测试文件绿；65 节点渲染 < 16ms（可用 `performance.now()` 粗测，不做硬断言）。

---

### T7 · 径向聚焦与双视图（1 天）

**目标**：双击/抽屉按钮进入聚焦，双击中心/空白返回。

**步骤（TDD）**
1. `kg.layout.test.ts` 补 `radialLayout`：
   - BFS 跳数正确（1 跳在 112 环、2 跳在 182 环）；
   - 中心在 (390, 212)；
   - `depth=1` 无 2 跳节点；
   - 超限保中心，`truncated=true`。
2. `kg.subgraph.test.ts` 补：
   - 双击节点 → 切径向、中心正确；
   - 径向双击中心 → 回三列；
   - 径向双击空白 → 回三列；
   - 面包屑点击 → 回三列；
   - 径向双击其他节点 → 换中心。
3. 实现视图状态机 `mode/focus`、面包屑、两套渲染。

**验收**
- 单击/双击互不误触（单击延迟 220ms 有测试覆盖：`vi.advanceTimersByTime(220)`）。

---

### T8 · 证据抽屉、社区子图与对照卡（1.5 天）

**目标**：实体可解释；两次分析可对比。

**步骤（TDD）**
1. `kg.evidence.test.ts`：
   - 点节点/条目 → 抽屉打开、标题与 `entity` 一致；
   - 「换实体」输入 `movie:260` → 请求 `entity_type=movie&entity_id=260`；
   - 关闭：×、遮罩、Esc 三种；
   - 「以此为中心展开」→ 切径向（与 T7 联调）；
   - 无 `derived` 时该段隐藏。
2. `kg.blocks.test.ts` 补 `KgComparisonCard`：
   - `derived_from` 两条、算法名与版本；
   - `algorithms[].params` 有则显示参数行、无则隐藏（不占位）；
   - `top_k_overlap`、`metric_deltas`、`resource_deltas`、`note`；
   - `nmi/ari` 为 null 时不显示该行；
   - `versions_match=false` 时显示提示；
   - 缺任一算法 → 整卡不渲染。
3. `kg.blocks.test.ts` 补社区代表性子图：
   - `subgraph.nodes/edges` 渲染为小图，节点按 `community_id` 着色；
   - 超过 30 节点截断并提示；
   - `subgraph` 缺失时不画空图。
4. 实现 `KgEvidenceDrawer.vue`、`KgComparisonCard.vue`、`KgCommunityCard` 的子图部分；`KgView` 组装。

**验收**
- 抽屉有焦点管理（打开聚焦、Esc 关闭、关闭归还焦点）。

---

### T9 · 空态、错误、响应式与回归（1 天）

**目标**：边界完整，老功能不退化。

**步骤**
1. `kg.view.test.ts`：
   - 未连接远端：两处都显示「未接入能力服务」；
   - `GRAPH_NOT_READY`：「去左栏构建图谱」；
   - `TASK_ALREADY_RUNNING`：显示 `details.occupier` 与 `suggested_action`；
   - 证据失败不影响状态卡；子图失败不影响推荐卡；
   - 无结果时显示对话示例文案。
2. 响应式：≤1200px 隐藏右栏；≤900px 左栏变抽屉；子图 SVG 随宽度缩放；结果表格横向滚动。
3. 无障碍：节点 `role="button"` + `tabindex="0"` + Enter/Space；抽屉 `aria-modal`；状态标签有文本。
4. 全量回归：`npm run test`、`npm run build`。

**验收**
- 既有 386 条 + 新增用例全绿；
- `vue-tsc --noEmit` 通过。

---

### T10 · 与 Agent 联调（1 天，依赖接口就绪）

**前置**：Agent 的 7 条 `/api/kg/*` 与板块映射（C2/E2）已在虚拟机可用。

**步骤**
1. 在虚拟机构图一次（`build_knowledge_graph`），确认 `var/kg` 有真实版本。
2. 前端连真实后端，逐项核对：
   - 版本列表 / 状态卡数字与 `get_kg_status` 一致；
   - UI 发起构图 → 3 秒轮询 → 终态刷新；
   - 对话触发推荐/排序/社区 → 板块渲染；
   - 推荐项能展开 `evidence.paths` 并跳到聚焦子图；社区卡能画代表性子图；
   - 对照卡能看到两算法参数（若 Agent 已补）、指标与资源差值；
   - 未指定算法时，Agent 一轮内调用两种算法并生成 comparison；
   - 图谱未就绪时，页面阻止触发分析并给出原因；
   - 子图三列/径向、证据抽屉、对照卡；
   - 错误：断网、无图谱、构图占用。
3. 修正字段差异（只改 `api/kg.ts` 的映射，不散落到组件）。

**验收**
- 手工验收清单（spec §13）逐条通过；
- 记录真实返回与契约的差异（若有），写入交接说明。

---

### T11 · 验收与文档（0.5 天）

1. 更新 `frontend/README.md`：加 KG 页说明与新增目录。
2. 把 spec/plan 复制到 `docs/frontend/specs/`、`docs/frontend/plans/`（按用户要求，定稿后复制）。
3. 记录已知限制：无历史结果列表、comparison 仅会话内、500 节点上限。

---

## 3. 测试矩阵

| 测试文件 | 覆盖任务 | 关键断言 |
|---|---|---|
| `kg.api.test.ts` | T1 | 路径/查询编码/方法/JSON body |
| `stores.kg.test.ts` | T2 | 轮询节奏、终态停止、上限、缓存隔离 |
| `kg.layout.test.ts` | T6/T7 | 列排序、BFS 跳数、确定性、截断 |
| `kg.blocks.test.ts` | T4/T5/T8 | 分派、字段、空态、版本标签、对照 |
| `kg.subgraph.test.ts` | T6/T7 | 点击/双击/悬停/返回 |
| `kg.evidence.test.ts` | T8 | 开合、换实体、聚焦按钮 |
| `kg.view.test.ts` | T9 | 错误码、空态、域隔离 |
| `resources.kg.test.ts` | T3 | 六段、四态、构图提交 |

---

## 4. 提交与回滚

- 每个任务一个提交，提交信息：`feat(frontend/kg): T3 左栏图谱段`。
- 任一任务失败可独立回滚；T1/T2 是其余任务的地基，回滚需连带。
- 不修改既有测试断言来「通过」，只能新增或在段数变化时同步（T3 的 5→6 段）。

---

## 5. 风险与应对

| 风险 | 触发 | 应对 |
|---|---|---|
| Agent 接口形状与冻结清单不一致 | T10 | 只改 `api/kg.ts` 映射；记录差异 |
| Agent 的 C2 未完成，自动模式无 `blocks` | T5/T10 | 页面显示「暂无结果」；联调前先确认 C2 |
| 真实图谱未构建 | T10 | 先在虚拟机跑一次构图；测试用契约样例 |
| 500 节点渲染卡顿 | T6 | 默认 65；不引入图库；必要时按列分页 |
| 单击延迟被感知 | T6/T7 | 220ms；如有异议降到 150ms（测试同步改） |
| 版本不一致导致误读 | T5 | 「来自其他版本」标签；不自动切换 |

---

## 6. 完成定义（DoD）

1. spec §13 的验收清单全部通过。
2. `npm run test`、`npm run build` 全绿，既有用例零退化。
3. 页面无预置数字；错误路径都有 `suggested_action` 或本地文案。
4. `frontend/README.md` 与 spec/plan 副本已更新。
5. 联调差异（若有）有书面记录。
