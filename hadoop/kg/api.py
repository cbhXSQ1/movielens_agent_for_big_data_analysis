# -*- coding: utf-8 -*-
"""kg/api.py —— 知识图谱的入口（服务层只认这里的函数与 `KGError`）。

三类入口：

  * `build_graph`：构图主体，由构图工作进程调用，跑完返回终态字段；
  * `kg_status` / `list_kg_versions`：两个只读查询；
  * `run_analysis`：八项分析的分发入口，按工具名转到对应模块。

**返回形状统一**：每次分析返回一个字典，含 `task_type`、以板块名命名的业务字段
（如 `recommendation`）、以及 `artifacts` 产物清单。服务层把它合进成功信封，不再加工。

**错误统一**：抛 `kg.errors.KGError`，由服务层转成失败信封（码、说明、下一步动作与细节）。
"""

import importlib

#: 工具名 → (模块, 函数名)。函数签名统一为 `fn(repo_root, **kwargs) -> dict`。
SYNC_ANALYSES = {
    "recommend_content_tfidf": ("kg.recommend", "content_tfidf"),
    "recommend_user_cf": ("kg.recommend", "user_cf"),
    "mine_communities_modularity": ("kg.communities", "modularity"),
    "mine_communities_kmeans": ("kg.communities", "kmeans"),
    "rank_movies_pagerank": ("kg.links", "pagerank"),
    "rank_movies_topic_pagerank": ("kg.links", "topic_pagerank"),
    "get_graph_evidence": ("kg.query", "evidence"),
    "get_graph_subgraph": ("kg.query", "subgraph"),
}

#: 工具名 → 结果板块键（契约 §5）。
BLOCK_KEY = {
    "recommend_content_tfidf": "recommendation",
    "recommend_user_cf": "recommendation",
    "mine_communities_modularity": "graph_mining",
    "mine_communities_kmeans": "graph_mining",
    "rank_movies_pagerank": "link_analysis",
    "rank_movies_topic_pagerank": "link_analysis",
    "get_graph_evidence": "kg_evidence",
    "get_graph_subgraph": "kg_subgraph",
}


def run_analysis(tool, repo_root, **kwargs):
    """分发一次分析；参数按各工具声明传入，返回值已含板块键与产物清单。"""
    entry = SYNC_ANALYSES.get(tool)
    if entry is None:
        raise ValueError("未知分析工具：%r" % (tool,))
    module_name, function_name = entry
    module = importlib.import_module(module_name)
    return getattr(module, function_name)(repo_root, **kwargs)


def build_graph(repo_root, ctx=None, **kwargs):
    """构图主体：由构图工作进程调用，返回终态字段（`kg_status`、`artifacts`、`params` 等）。"""
    from . import build

    return build.run(repo_root, ctx=ctx, **kwargs)


def kg_status(repo_root, kg_version=None):
    """图谱状态：就绪版本给全量清单与计数，未就绪版本给 `pending` 或校验失败项。"""
    from . import status

    return status.kg_status(repo_root, kg_version=kg_version)


def list_kg_versions(repo_root):
    """已登记的图谱版本列表（按创建时间倒序）与 `latest_ready`。"""
    from . import status

    return status.list_versions(repo_root)
