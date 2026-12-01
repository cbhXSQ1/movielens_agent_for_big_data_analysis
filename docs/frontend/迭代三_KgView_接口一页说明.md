# 迭代三 KgView 前端一页接口说明

> 目的：前端不用读 885 行契约也能把知识图谱页搭出来。
> 权威字段以 [`迭代三_知识图谱_数据契约.md`](../hadoop/迭代三_知识图谱_数据契约.md) 为准；
> 真实返回样例在 [`docs/hadoop/迭代三_契约示例/`](../hadoop/迭代三_契约示例/)（19 份，可直接照抄结构）。
> 契约基线：`origin/main` = `608c8b7`（2026-12-01 12:43）。

## 一 先做这三个接口，页面就能演示

| 顺序 | 工具名 | 用途 | 耗时 | 页面位置 |
|---|---|---|---|---|
| 1 | `get_kg_status` | 图谱是否就绪、规模多大 | 毫秒级 | 顶部状态卡 |
| 2 | `recommend_user_cf` | 按行为推荐 | 约 2 秒 | 左侧推荐栏 |
| 3 | `rank_movies_pagerank` | 全局重要性榜 | 约 4 秒 | 右侧榜单 |

另外两组（`mine_communities_*`、`get_graph_subgraph`）等这三块跑通再接。

## 二 所有返回都是同一个信封

成功：

```json
{
  "ok": true,
  "interface_version": "1.0",
  "task_type": "recommendation",
  "<数据体>": { },
  "params": { },
  "artifacts": [ ]
}
```

- `task_type` 就是「该渲染哪块」的开关，按它分派组件：
  `knowledge_graph` / `kg_status` / `kg_versions` / `recommendation` / `graph_mining` / `link_analysis` / `kg_evidence` / `kg_subgraph`
- 数据体键名与 `task_type` 同名（如 `task_type=recommendation` → 读 `recommendation`）。
- `artifacts` 是产物清单，每条六字段：`id`、`title`、`kind`、`role`、`path`、`size`。按 `role` 分组显示（`nodes`/`edges`/`ranking`/`result`…），按 `kind` 决定能不能在线预览。

失败：

```json
{
  "ok": false,
  "interface_version": "1.0",
  "error": {
    "code": "GRAPH_NOT_READY",
    "message": "当前没有可用的知识图谱：请先完成一次构图",
    "details": { "kg_version": null, "available": [] },
    "suggested_action": "调用 build_knowledge_graph 完成构图后重试"
  }
}
```

**`suggested_action` 是给用户看的中文，直接显示在错误条上**，不要再自己编文案。

## 三 三个接口的入参与要显示的字段

### 3.1 `get_kg_status`

入参：`kg_version?`（不传取最新）

页面要显示：

- `kg_status.ready` —— 没就绪就禁用其他按钮
- `kg_status.counts` —— `users` 6038 / `movies` 3695 / `genres` 18 / `rated_edges` 972815（做「图规模」四个大数字）
- `kg_status.coverage` —— `users_total` vs `users_with_ratings`、`movies_total` vs `movies_with_ratings`（做「覆盖率」）
- `kg_status.validation.status` + `failed_checks` —— 绿勾／红叉
- `kg_status.dependencies` —— 迭代二的两个模型编号（构图依赖，展示即可）
- `kg_status.projections` —— 每张投影的 `status` / `node_count` / `edge_count`

### 3.2 `recommend_user_cf`

入参：`user_id`（必填）、`top_n?`、`neighbor_k?`、`min_common?`、`exclude_movie_ids?`、`kg_version?`

数据体 `recommendation`：

| 字段 | 用途 |
|---|---|
| `result_id` | 结果编号，下载和「算法对照」要用 |
| `algorithm` / `algorithm_version` / `projection_version` | 结果卡片上的标注 |
| `neighbors[]` | `user_id`、`similarity`、`common_items` —— 「最像的邻居」列表 |
| `items[]` | `rank`、`movie_id`、`title`、`genres`、`predicted_rating`、`score`、`baseline`、`neighbor_contribution`、`evidence` |
| `items[].evidence.paths[].nodes` / `.edges` | 可解释路径（用户→来源电影→类型→候选），做成可展开的证据块 |

注意：**大量预测分是 5.000**，名次并列时服务已按 `movie_id` 升序定序，前端不要再自己排。

### 3.3 `rank_movies_pagerank`

入参：`damping?`、`tolerance?`、`max_iter?`、`top_k?`、`kg_version?`

数据体 `link_analysis`：

| 字段 | 用途 |
|---|---|
| `ranking[]` | `rank`、`movie_id`、`title`、`score`、`score_permille`、`genres`、`high_count` |
| `convergence` | `iterations`、`residual`、`stop_reason`、`tolerance` —— 可做「收敛」小标签 |
| `metrics` | `spearman_with_popularity`、`top20_overlap_with_popularity` |
| `score_meaning` | 一句话口径，放在榜单标题下当副标题 |

## 四 两个坑

1. **参数类型新增 `number`**（小数，如 `damping` 0.85）。能力表按类型生成 JSON Schema 时要映射成 `number`，否则表单会渲染成文本框而不是数值框。
2. **`迭代三_契约示例/` 里的 JSON 只能用于联调与组件测试**，不能进运行时数据流；页面上的数字必须来自真实工具返回。

## 五 下载路由（如果要做「下载产物」）

| 用途 | 地址 |
|---|---|
| 图谱目录文件 | `GET /download/kg/{kg_version}/{path}` |
| 分析结果文件 | `GET /download/kg-result/{result_id}/{path}` |

都带 `Authorization: Bearer <口令>`。只放行清单里登记的文件：图谱按 `checksums.sha256`，结果按 `artifacts.json`；未登记回 `FILE_NOT_FOUND`，越界回 `FORBIDDEN_PATH`。

## 六 页面骨架建议

```
[ 状态卡 ]  ready · 6,038 用户 / 3,695 电影 / 18 类型 / 97.3 万条评分边 · 校验通过
------------------------------------------------------------
[ 推荐：协同过滤 ]                    [ 排序：PageRank ]
 用户 [ 1 ]  top_n [10]                top_k [20]
 ┌ 名次 片名 预测分 ┐                  ┌ 名次 片名 千分比 ┐
 └ 点开看证据路径   ┘                  └ 收敛 107 轮     ┘
[ 算法对照 ] 两个 result_id · 指标 · 耗时 差值
```

## 七 遇到问题怎么查

- 字段缺失／类型不对 → 先看 `迭代三_契约示例/` 里同名 JSON，再对 `迭代三_知识图谱_数据契约.md` 的对应小节。
- 报错码看不懂 → 24 枚错误码全部在能力自描述的 `error_codes` 里，`suggested_action` 直接展示。
- 后端确实算不出来（虚拟机上没有数据）→ 不要前端造假数据，展示 `suggested_action`。
