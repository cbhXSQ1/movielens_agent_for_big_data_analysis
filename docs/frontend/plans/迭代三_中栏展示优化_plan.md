# 迭代三 · 中栏展示优化 + 左栏对齐 Plan

> 目标：把 `iteration3-kg-demo-v2.html` 里确认过的中栏交互落到真实前端，并把**生产左栏对齐 demo**。
> 原则：**六种分析结果卡保持现状，只允许调整配色；不重做布局、不改结果字段。**
> 范围：中栏 KG 页、子图筛选、对话名信息条、**左栏视觉与资源分段**；右栏结构不动。
> 当前基线：工作树里已有未提交的 KG 中栏改动（六算法切换、历史结果回放、类型保底）。
> 澄清：前一轮“左右边栏不用动”只适用于 `iteration3-kg-demo-v2.html` 这个静态文件；**生产左栏并不等于 demo，必须改**。

---

## 0.4 执行状态（2026-12-02）

| 任务 | 状态 | 实际结果 |
|---|---|---|
| T0 左栏对齐 demo | 已完成 | 资源分段改 pill，选中态紫色；文案改「已发布 / 方案」；面板 288 + 图标条 64 = 总宽 352；版本列表限高滚动、时间压到分钟；图谱段去重标题，保留版本卡/构图表单/产物行 |
| T1 对话名信息条 | 已完成 | KG 标签顶栏改为「知识图谱 · 版本」+「对话名：演示」+ 数据版本 + 已就绪 + 已连接；移除 KgView 里重复的信息条 |
| T2 子图每类下限 | 已完成 | 前端三个数字输入 + 后端 `min_users/min_movies/min_genres` + MCP 声明；默认 1/1/1 实测 `用户3/电影61/类型1`，设 3/5/2 实测 `用户3/电影60/类型2` |
| T3 六结果卡配色 | 已完成 | 只加语义色：推荐蓝、排序紫、社区绿、对照琥珀；DOM/字段未改 |
| T4 v2 对照与接入 | 已完成 | 生产页面与 v2 逐项对照；未复制 demo 假数据 |
| T5 回归与交付 | 进行中 | 前端 56 文件/494 用例、`vue-tsc`、`vite build`、Agent 621 passed；提交/VM 仓库同步待完成 |

**本轮已验证**

- 左栏资源分段已是 pill，六个分段文案与 demo 一致；
- 左栏面板默认宽度 288，加图标条总宽 352，与 demo 一致；拖拽/复位/窄屏测试通过；
- 生产 KG 顶栏显示「知识图谱 · 版本」「对话名：演示」「数据版本」「已就绪」「已连接」，且不再有第二条重复信息条；
- 子图控制区为「类型勾选 + 用户/电影/类型下限 + 深度 + 节点上限 + 评分下限」同一排；
- 真实接口 3/5/2 下限生效；
- 对照卡仍能在 CF / 主题 PPR / K-Means 结果中显示；
- 六结果卡结构未改，只改强调色。

**仍需注意**

- 本轮 `hadoop/`、`agent/` 改动已手工同步到 VM 并重启能力服务，但 **VM 仓库尚未整体同步到最新提交**；
- Hadoop 单测在宿主机缺真实夹具时仍会 skip；数字下限以真实接口验证为准；
- 最终构建、提交、推送后需再跑一次浏览器验收。

---

## 0. 先定边界

### 0.1 这次要做的

1. **生产左栏对齐 demo**：品牌头、图标条、资源分段 pill、图谱版本卡、构图表单、产物列表。
2. 顶部信息条把「当前对话」改为「对话名：<当前对话名>」。
3. 子图筛选去掉 preset 条，类型勾选与「用户 / 电影 / 类型」数字下限放在同一排。
4. 六种分析结果保持现有卡片和字段，只做一轮配色调整。
5. 补齐子图每类下限的后端参数、校验、真实计数与测试。
6. 用 v2 demo 做视觉对照，浏览器逐项验收。

### 0.2 明确不做

- 不重构 `KgResultBlocks` / `KgRecommendationCard` / `KgRankingCard` / `KgCommunityCard` / `KgComparisonCard`。
- 不把六种算法改成六张图，也不复制 demo 的静态数据。
- **不删除左栏的对话列表 / 对话树 / 任务进度面板**；保留功能，统一 demo 的视觉语言。
- 不重做右栏结构。
- 不把「上色」变成换布局、换字段或换交互。
- 不引入新的结果标签页；六算法仍在 KG 页内切换。

### 0.3 参考文件

```text
docs/frontend/iteration3-kg-demo-v2.html         视觉/交互参考
frontend/src/components/LeftRail.vue             品牌头 + 图标条
frontend/src/views/panels/ResourcesPanel.vue     资源分段
frontend/src/components/resources/KgSection.vue  图谱版本/构图/产物
frontend/src/components/kg/KgVersionList.vue     版本卡
frontend/src/components/kg/KgBuildForm.vue       构图表单
frontend/src/styles/shell-v2.css                 左栏视觉基线
frontend/src/views/tabs/KgView.vue               顶部信息条、结果切换
frontend/src/components/kg/KgSubgraphView.vue    子图筛选
frontend/src/components/kg/KgResultBlocks.vue    结果卡入口
frontend/src/components/kg/KgRecommendationCard.vue
frontend/src/components/kg/KgRankingCard.vue
frontend/src/components/kg/KgCommunityCard.vue
frontend/src/components/kg/KgComparisonCard.vue
hadoop/kg/query.py                               子图取数
agent/http_api.py                                /api/kg/subgraph
agent/mcp_tools.py                               MCP 工具入参
frontend/src/api/kg.ts                           API 类型
frontend/src/stores/kg.ts                        子图参数与缓存
```

---

## 1. 现状判断

| 项 | 当前真实前端 | 结论 |
|---|---|---|
| 六算法切换 | 已有「分析结果」chip，一次显示一个结果 | 保留，不改结构 |
| 历史结果回放 | 打开对话从 `/tasks` 补拉，已可用 | 保留 |
| comparison | 跨回合同类结果可生成，已在演示会话验证 | 保留 |
| 顶部信息条 | 已有「当前对话 / 版本 / 数据版本 / 已就绪 / 连接」 | 只改标签文案 |
| 子图筛选 | 有 preset 条、类型勾选、评分下限 | **删 preset，增加每类数字下限** |
| 类型保底 | 后端至少保留 1 个类型节点 | 扩展为可配置下限 |
| 左栏 | 资源分段是下划线 tab，版本/构图/产物卡片偏功能化；**和 demo 不一致** | **按 demo 对齐，保留全部功能** |
| 六结果卡 | 当前版本已满足 | **只做配色，不动 DOM/字段** |

---

## 2. 任务拆分

### T0 · 左栏对齐 demo（前端，必做）

**目标**：保留左栏全部功能，但视觉层级、分段方式、卡片样式向 `iteration3-kg-demo-v2.html` 靠齐。

**现状差距**

- 资源分段现在是「下划线 tab」；demo 是「pill 分段」。
- 资源分段文案是「清洗后数据 / 方案文件」；demo 是「已发布 / 方案」。
- 图谱段现在是功能化表单；demo 是「版本卡 → 构图表单 → 产物行」的卡片层级。
- 左栏默认宽度 290px；demo 视觉宽度 352px，资源面板显得更紧。
- 对话列表已有「对话工作区」样式，但和 demo 的 `panel-title` / `ver-row` 层级不完全一致。

**改动文件**

```text
frontend/src/components/LeftRail.vue
frontend/src/views/panels/ResourcesPanel.vue
frontend/src/components/resources/KgSection.vue
frontend/src/components/kg/KgVersionList.vue
frontend/src/components/kg/KgBuildForm.vue
frontend/src/styles/shell-v2.css
frontend/src/components/shellConfig.ts
```

**具体做法**

1. **品牌头**
   - 品牌副标题保留「迭代三 · 知识图谱」；
   - 品牌标记、标题字号、副标题层级按 demo 对齐；
   - 保留点击 Logo 收起/展开。

2. **图标条**
   - 保留 4 个入口：对话列表 / 对话树 / 资源 / 任务进度；
   - active 态使用 demo 的渐变竖条 + 浅紫底；
   - 不新增、不删除入口。

3. **资源分段**
   - 文案对齐 demo：`原始数据 / 已发布 / 方案 / 产出文件 / 模型 / 图谱`；
   - 样式改成 demo 的 pill 分段：可换行、圆角、active 填充；
   - 六个分段全部保留真实数据源，不接 demo 假数据；
   - 测试里的旧文案断言同步更新。

4. **图谱段**
   - 版本列表改成 demo 的 `ver-row` 卡片：
     - 第一行：版本号 + 已就绪/校验失败 badge；
     - 第二行：数据版本 + 时间；
   - 构图表单改成 demo 的 `field` 层级：数据版本、聚类模型、降维模型、标签、开始构图；
   - 产物列表改成 demo 的 `art-row`：名称 + 大小/类型；
   - 保留现有 loading / error / 轮询 / 下载行为。

5. **左栏宽度**
   - 面板宽度 288px + 图标条 64px = 总宽 352px，与 demo 一致；
   - 保持可拖拽，min/max 不变；
   - 在 1366×768 下验收：中栏不出现横向挤压，左栏不遮中栏。

6. **其他面板**
   - 对话列表、对话树、任务进度保持现有功能；
   - 只统一标题、间距、卡片/选中态，不重写业务逻辑。

**验收**

- 左栏资源分段是 pill，不是下划线 tab；
- 分段文案与 demo 一致；
- 图谱段有清晰的版本卡、构图表单、产物行；
- 左栏宽度和密度接近 demo；
- 对话列表 / 树 / 任务进度仍可用；
- 不出现 demo 假数据。

**测试**

- `leftRail.resize.test.ts`：默认宽度变更；
- `resources.panel.test.ts`：六段文案与 active 态；
- `shell.test.ts`：左栏收起/展开不受影响；
- 浏览器截图对照 demo。

---

### T1 · 对话名信息条（前端，小改）

**改动**

- `frontend/src/views/tabs/KgView.vue`
  - 把 `.kg-context-bar__title` 的标签「当前对话」改为「对话名：」；
  - 值绑定 `conversations.current?.title`；
  - 空标题回落「未命名对话」；
  - 长标题使用 `text-overflow: ellipsis`，不要撑破顶部行；
  - 其余版本 / 数据版本 / 已就绪 / 已连接不动。

**验收**

- 有标题：「对话名：演示」；
- 无标题：「对话名：未命名对话」；
- 长标题不换行、不把版本 chip 挤出可视区；
- 不把对话名写成固定字符串。

**测试**

- `kg.view.test.ts` 增加：有标题、空标题、长标题三个断言。

---

### T2 · 子图类型与每类数字下限（前后端，主要改动）

#### 2.1 交互

`KgSubgraphView.vue` 顶部控制区只保留一排，删除 `kg-filter-strip` preset：

```text
节点类型  ☑ 用户  ☑ 电影  ☑ 类型
用户下限 [1]   电影下限 [1]   类型下限 [1]
深度 [2 跳]   节点上限 [65]   评分下限 [1]   [重算子图]
```

- 三个数字输入：`min_users`、`min_movies`、`min_genres`；
- 只对勾选的类型生效；
- 默认值 1，保持现在“至少一个类型节点”的行为；
- 输入非法（负数 / 小数 / 空）时前端回落 0 或给出输入错误，不静默发脏参数；
- 「重算子图」才发请求；类型勾选仍即时过滤当前视图；
- 统计显示当前视图实际节点/边数；
- 如果实际数量小于下限，显示「要求 3 / 实际 1」这类短提示，不伪造节点。

#### 2.2 API / 后端

新增查询参数：

```text
min_users=1
min_movies=1
min_genres=1
```

链路：

```text
KgSubgraphView
  → frontend/src/api/kg.ts
  → agent/http_api.py
  → agent/mcp_tools.py
  → hadoop/kg/query.py
```

实现口径：

1. 只处理 `node_types` 里请求的类型；没有请求的类型忽略下限。
2. 默认每类下限 = 1；保留现有「类型保底」。
3. 选节点时先为每个请求类型保留其度最高的 N 个候选，再按加权度补足剩余名额。
4. 中心节点始终保留（与现有规则一致）。
5. 若 `Σ 下限 > node_limit`：
   - 返回 `USAGE`，消息说明「各类下限之和超过节点上限」；
   - 前端在子图卡片内显示错误，不静默截断。
6. 若图中实际不足 N：
   - 不补假节点；
   - 返回实际 `entity_counts`；
   - 在 stats 中带实际缺口信息，前端显示「实际不足」。
7. 现有 `truncated`、`node_limit`、`min_rating`、`depth` 字段保持兼容。

**测试**

- `hadoop/tests/test_kg_query.py`：
  - 无中心 + 三类 + 下限；
  - 有中心 + 下限；
  - 下限之和超过 node_limit → `USAGE`；
  - 实际不足 N → 不造假、计数正确；
  - 未请求类型不受下限影响。
- `agent/tests/test_kg_api.py`：参数透传与数值映射。
- `frontend/src/__tests__/kg.subgraph.test.ts`：
  - 三个数字输入存在；
  - 非法值处理；
  - 重算请求带 `min_users/min_movies/min_genres`；
  - 类型勾选即时过滤；
  - 统计随视图更新。

---

### T3 · 六种结果卡：只做配色

**不动的部分**

- 卡片 DOM；
- 结果字段；
- 表格列；
- 推荐/排序/社区/对照的交互；
- 六算法切换逻辑；
- 历史结果回放逻辑。

**允许动的部分**

- 颜色 token / 边框 / 标题强调色 / 小色块；
- 建议按语义分色，不按“六种彩虹色”硬分：

| 结果卡 | 建议主色 | 用途 |
|---|---|---|
| 推荐（TF-IDF / CF） | 蓝 `#3D7EF2` | 推荐、候选、分数 |
| 排序（PageRank / 主题 PPR） | 紫 `#8B5CF0` | 份额、名次变化 |
| 社区（Louvain / K-Means） | 绿 `#279268` | 社区、模块度、轮廓 |
| 算法对照 | 琥珀 `#A5650A` | 差值、提示、注意 |

**约束**

- 不改组件结构，不改 class 名的语义；
- 颜色集中到 CSS 变量或组件局部变量，避免散落硬编码；
- 对比度满足可读性；不靠颜色单独传递信息，保留文字标签；
- 不因为“上色”调整卡片顺序、宽度、字段顺序。

**验收**

- 六种结果逐个切换，卡片内容与当前版本一致；
- 只看到颜色/强调变化；
- 不出现新增/缺失字段；
- 移动端窄屏不溢出。

---

### T4 · v2 demo 对照与生产接入

- 保留 `iteration3-kg-demo-v2.html` 作为视觉参考，不把其中静态数据复制进生产；
- 生产六算法仍使用 `tasks` 回放 / 实时 `result_payload`；
- 子图仍走真实 `/api/kg/subgraph`；
- 对比 v2 和真实页面，只允许“静态示例数据差异”，不允许结构差异；
- 右栏结构不动；左栏按 T0 做视觉对齐，不改业务结构。

**验收**

- 真实页面顶部显示「对话名：演示」；
- 六算法 chip 文案与当前一致；
- 子图控制区无 preset 条，数字下限与类型同排；
- 六结果卡与当前版本一致，仅颜色变化。

---

### T5 · 回归与交付

**自动化**

```text
frontend: npm run test
frontend: vue-tsc --noEmit
frontend: vite build
agent:   pytest agent/tests -q
hadoop:  pytest hadoop/tests/test_kg_query.py -q（有真实夹具时）
```

**浏览器手工**

1. 打开「演示」会话 → KG 页；
2. 顶部：对话名、版本、数据版本、已就绪、连接；
3. 六算法逐项切换，CF / 主题 PPR / K-Means 有对照的显示对照；
4. 子图：类型勾选、三个数字下限、深度、节点上限、评分下限；
5. 修改下限并重算，确认请求参数和页面提示；
6. 窄屏检查顶部条和子图工具栏不溢出。

**文档**

- 更新 `docs/frontend/plans/T10_联调记录.md`；
- 更新 `frontend/README.md`、`docs/frontend/验证报告.md` 的用例数；
- 如接口参数变化，同步 Agent 接口文档 / MCP 工具说明。

---

## 3. 估时与顺序

```text
T0 左栏对齐 demo         1.0–1.5 人天
T1 对话名信息条          0.2 人天
T2 子图每类下限          1.0–1.5 人天（含后端/Agent/前端/测试）
T3 六结果卡配色          0.3–0.5 人天
T4 对照与接入            0.3 人天
T5 回归与文档            0.3 人天
```

推荐顺序：

```text
T0 → T1 → T2 → T3 → T4 → T5
```

T0 是独立视觉任务，可以最先做；T2 的后端与前端可以并行，但先定参数/错误口径，避免前端先写死假数据。

---

## 4. 风险与待确认

| 风险 / 待确认 | 处理 |
|---|---|
| 左栏宽度变大后挤压中栏 | 默认 320，保留拖拽；1366×768 下验收 |
| 资源分段文案改动影响测试 | 同步更新 `resources.panel.test.ts` 断言 |
| 左栏视觉改动误伤业务逻辑 | 只改 class/布局/文案，不动 store 和接口 |
| 每类下限的“实际不足”如何提示 | 先显示「要求 N / 实际 M」，不补假节点 |
| 下限之和超过节点上限 | 后端明确 `USAGE`，前端提示调整 |
| 配色是否要按六算法各一色 | 建议按推荐/排序/社区/对照四类语义色，避免彩虹色 |
| 对话名过长 | 省略号 + title 提示，不挤掉版本信息 |
| v2 demo 与生产字段差异 | 只把 v2 当布局参考，数据仍走真实任务结果 |

---

## 5. 完成定义

- **生产左栏已按 demo 对齐**：品牌头、pill 资源分段、版本卡、构图表单、产物行；
- 左栏六个资源分段文案与 demo 一致，功能仍走真实接口；
- 真实页面顶部是「对话名：<当前对话名>」，不是固定「对话 · 演示」；
- 子图没有 preset 条，类型与三个数字下限同排，参数真实透传到后端；
- 六种结果卡结构、字段、交互保持当前版本，只发生配色变化；
- 右栏结构未改；
- 自动化测试、`vue-tsc`、`vite build` 通过；
- 浏览器逐项验收通过，记录到 T10 文档。
