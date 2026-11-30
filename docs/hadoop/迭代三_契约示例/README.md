# 迭代三契约示例（fixtures）

本目录的 JSON 只用于接口联调、假客户端单测与前端组件测试。

- 运行时页面与结果全部来自真实工具返回；fixtures 不进入运行时数据流。
- 数量、分数、名称均为示例；条目经过截断，正式验收以虚拟机真实构图与真实算法结果为准。
- 字段形状以 `docs/hadoop/迭代三_知识图谱_数据契约.md` 为准。

| 文件 | 覆盖 |
|---|---|
| `build_knowledge_graph_queued.json` | 构图长任务受理 |
| `get_kg_status.json` | 图谱状态成功信封 |
| `get_graph_evidence.json` | 实体与邻边证据 |
| `get_graph_subgraph.json` | 图谱浏览器子图 |
| `list_kg_versions.json` | 图谱版本列表 |
| `recommend_content_tfidf.json` | TF-IDF 内容推荐 |
| `recommend_user_cf.json` | User-User 协同过滤 |
| `mine_communities_modularity.json` | 模块度最大化社区 |
| `mine_communities_kmeans.json` | 相似度 K-Means 社区 |
| `rank_movies_pagerank.json` | 全局 PageRank |
| `rank_movies_topic_pagerank.json` | 主题敏感 PageRank |
| `comparison.json` | 两种算法的对照板块 |
| `error_graph_not_ready.json` | 图谱未就绪 |
| `error_task_running.json` | 执行位被占用 |
| `error_version_conflict.json` | 版本冲突 |
| `error_user_not_found.json` | 用户不存在 |
| `error_history_insufficient.json` | 用户历史不足 |
| `error_not_converged.json` | 幂迭代未收敛 |
| `error_movie_not_found.json` | 电影不在训练图中 |
