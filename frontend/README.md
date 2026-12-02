# 前端（MovieLens 大数据分析助手）

Vue 3 + Vite + TypeScript 单页应用，组件库 [Naive UI](https://www.naiveui.com/)，状态管理 Pinia，测试 Vitest + Vue Test Utils。

> 当前进度：**迭代一重构（能力服务 + Agent + 前端重写）、迭代二（机器学习）与迭代三（知识图谱）前端界面均已完成**。
> 迭代三前端消费 Agent 的 `/api/kg/*`（契约见 `docs/frontend/specs/迭代三_知识图谱前端_spec.md`）；
> Agent 侧这 7 条入口已于 2026-12-02 落地（`agent/kg_api.py` + `agent/mcp_download.py`，用例 `agent/tests/test_kg_api.py`）；
> **端到端联调已于 2026-12-02 01:22 在真数据上跑通**：虚拟机起能力服务 → 宿主机 Agent →
> 本页面，图谱版本 `kg-20261201-172229-01`（6,038 用户 / 3,695 电影 / 972,815 条训练期评分），
> 构图、状态、子图、依据、五类分析全部返回真实数据。未接入时页面仍如实显示「未接入能力服务 / 暂无图谱」，不展示任何示意数据。

## 当前覆盖范围

| 阶段 | 界面 | 状态 |
|---|---|---|
| 迭代一 | 对话（LLM 主控 / 离线直调）、五维评分、评估报告、metrics.json、方案依据、资源（原始数据 / 已发布数据 / 方案 / 产出文件）、任务进度、对话树与分支 | 已完成 |
| 迭代二 | 迭代二模型（列表 / 详情 / 产物下载）、机器学习结果三视图（分类 / 聚类 / 降维） | 已完成 |
| 迭代三 | 知识图谱标签（状态卡 / 推荐·排序·社区·对照板块 / 三列子图与径向聚焦 / 证据抽屉 / 左栏图谱段构图） | 已完成；2026-12-02 真数据联调通过 |

### 知识图谱页（迭代三）

- 左栏资源面板第六段「图谱」：版本列表、构图表单（数据版本 / 聚类模型 / 降维模型）、产物下载。
- 中栏「知识图谱」：状态卡（计数 / 覆盖率 / 校验 / 依赖模型 / 投影）+ 7 类结果板块渲染。
- 子图：默认三列（用户 → 电影 → 类型），双击节点或抽屉按钮进入径向聚焦，双击中心/空白返回。
- 证据抽屉：单击推荐行/榜单行/子图节点打开，可换实体、切聚焦。
- 分析结果来自对话触发的 `result_payload.blocks`；构图走 `POST /api/kg/build` + 3 秒轮询。

## 环境要求

- Node.js ≥ 20（开发使用 Node v25.9.0）
- npm ≥ 10

## 安装

```bash
cd frontend
npm install
```

## 开发

```bash
npm run dev        # 启动 Vite 开发服务器（默认 http://localhost:5173）
```

## 构建

```bash
npm run build      # vue-tsc 类型检查 + vite build，产物在 dist/
npm run preview    # 本地预览 dist/ 产物
```

构建产物为静态文件，`base: './'`，可直接用任意静态服务器托管 `dist/`。

## 测试

```bash
npm run test       # vitest run
```

当前规模：56 个测试文件、494 条用例（2026-12-02 实测全绿）。

## 接口基址配置

默认接口基址为 `http://localhost:8765`（后端 `python3 -m agent.http_api --port 8765`，已开 CORS）。

可用环境变量 `VITE_API_BASE` 覆盖：

```bash
# 开发时
VITE_API_BASE=http://192.168.1.10:8765 npm run dev

# 或在 frontend/.env.local 中
VITE_API_BASE=http://192.168.1.10:8765
```

代码中统一从常量模块取用：

```ts
import { API_BASE, apiUrl, sseUrl } from '@/api/config'
```

## 目录结构

```
frontend/
  index.html            # 入口 HTML
  vite.config.ts        # Vite 配置（base:'./'、@→src 别名、Vitest 配置）
  tsconfig.json         # 应用 TS 配置
  tsconfig.node.json    # 构建工具 TS 配置
  src/
    main.ts             # 应用入口
    App.vue             # 根组件（n-config-provider + AppShell）
    env.d.ts            # 环境类型声明
    api/                # 数据层：config / http / endpoints / sse / resources / models / kg / llmProviders / types
    stores/             # 13 个 Pinia store：conversations / chat / tasks / artifacts / tree /
                        #   centerTabs / resources / models / kg / ui / settings / tools / connection
    views/
      tabs/             # 中栏标签视图：对话 / 五维评分 / 评估报告 / metrics / 方案依据 /
                        #   迭代二模型 / 知识图谱 / 产物 / 模型详情 / 方案内容 / 文件预览
      panels/           # 左栏面板：对话列表 / 对话树 / 资源 / 任务进度
    components/         # 外壳（AppShell / LeftRail / TopBar / RightRail / CenterTabs）与业务组件
                        #   basis / chat / progress / resources / results(含 ml) / kg / tree
    composables/        # useNarrowScreen / useResultBlocks / useResultTabNav / useTreeWindowOpen
    styles/ theme/ utils/
    __tests__/          # Vitest 用例
```

## 路径别名

`@` 指向 `src`（同时配置于 `vite.config.ts` 与 `tsconfig.json`）。
