# -*- coding: utf-8 -*-
"""迭代三 · 图谱结果板块与「算法对照」的组装。

两件事，都只做**搬运与配对**，不做任何推算：

1. `collect_blocks(envelopes)`：把一轮里各工具信封携带的结果板块
   （`recommendation` / `link_analysis` / `graph_mining` / `kg_evidence` /
   `kg_subgraph` / `kg_status` / `kg_versions`）挑出来，按板块键合并（后到覆盖先到，
   与既有 `kg.update(...)` 的 last-wins 一致），供 `result_payload.blocks` 使用。

2. `build_comparison(envelopes)`：把**同一轮**里两次同类、不同算法的分析组装成
   `comparison` 板块。前端 `KgComparisonCard` 只在
   `blocks.comparison` 存在且 `algorithms.length >= 2` 时渲染（spec D4 把配对放 Agent 侧）。

配对纪律（凑不齐就不生成，前端不显示空卡）：
  * 同一 `task_type`（recommendation / link_analysis / graph_mining）；
  * 同 `kg_version`、同 `projection_version`；
  * 算法不同；取**最近两条**；
  * 同一算法重复调用、只有一条、版本/投影不一致 → 返回 None。

数值纪律：所有数字只从两条真实结果的 `params` / `evaluation` / `metrics` /
`resource` / `assignments` 取；取不到就不写（不补零、不臆造）。口径写进 `note`。
"""

#: 分析类板块：远端 `task_type` → 信封里的板块键（三者同名）。
ANALYSIS_BLOCKS = ("recommendation", "link_analysis", "graph_mining")

#: 只读类板块：信封里有就原样透传（查询类工具用）。
PASSTHROUGH_BLOCKS = ("kg_evidence", "kg_subgraph", "kg_status", "kg_versions")

#: 各分析板块里「排序结果」的键名（推荐用 items，排序用 ranking）。
ITEMS_KEYS = {
    "recommendation": "items",
    "link_analysis": "ranking",
}

#: 对照里逐项比较的指标（评分口径，来自各自 `evaluation`）。
METRIC_KEYS = ("recall_at_k", "ndcg_at_k", "mrr_at_k")

#: 对照里逐项比较的资源开销（来自各自 `resource`）。
RESOURCE_KEYS = ("run_seconds", "peak_memory_mb")

#: 算法标识 → 人话（用于结果记录的「名称 / 概括」；未知标识原样保留）。
ALGORITHM_CN = {
    "content_tfidf": "内容推荐（TF-IDF）",
    "user_cf": "协同过滤",
    "pagerank": "PageRank 排序",
    "topic_pagerank": "主题 PageRank",
    "louvain": "Louvain 社区",
    "kmeans_similarity": "K-Means 社区",
}

#: 任务类型 → 人话。
TASK_CN = {"recommendation": "推荐", "link_analysis": "排序",
           "graph_mining": "社区发现"}


def describe(blocks):
    """给「本轮分析结果集」起名与一句话概括（只用板块里已有的算法名，不臆造）。"""
    parts = []
    comparison = blocks.get("comparison")
    if isinstance(comparison, dict):
        for entry in comparison.get("algorithms") or []:
            if not isinstance(entry, dict):
                continue
            algorithm = entry.get("algorithm")
            if algorithm:
                label = ALGORITHM_CN.get(algorithm, algorithm)
                if label not in parts:
                    parts.append(label)
    if not parts:
        for key in ANALYSIS_BLOCKS:
            block = blocks.get(key)
            if isinstance(block, dict):
                algorithm = block.get("algorithm")
                parts.append(ALGORITHM_CN.get(algorithm,
                                              algorithm or TASK_CN.get(key, key)))
    if not parts:
        return "图谱查询结果", "图谱状态 / 证据 / 子图"
    summary = "、".join(parts)
    if isinstance(comparison, dict):
        summary += "；含算法对照"
    return "图谱分析结果", summary


# ---------------------------------------------------------------------------
# 板块收集
# ---------------------------------------------------------------------------

def collect_blocks(envelopes):
    """把一批工具信封里的结果板块合并成一个 dict（缺席的键不建）。

    只用信封里**已经有**的板块：查询类原样透传，分析类按 `task_type` 取同名板块。
    """
    blocks = {}
    for envelope in envelopes or []:
        if not isinstance(envelope, dict):
            continue
        for key in PASSTHROUGH_BLOCKS:
            value = envelope.get(key)
            if isinstance(value, (dict, list)):
                blocks[key] = value
        task_type = envelope.get("task_type")
        if task_type in ANALYSIS_BLOCKS:
            value = envelope.get(task_type)
            if isinstance(value, dict):
                blocks[task_type] = value
    return blocks


# ---------------------------------------------------------------------------
# 算法对照
# ---------------------------------------------------------------------------

def build_comparison(envelopes):
    """从同一批信封里挑最近两条同类、不同算法的结果，组装 `comparison` 板块。

    返回**内层对象**（不要再套 `ok` / `comparison` 信封）；凑不齐返回 None。
    """
    entries = _analysis_entries(envelopes)
    if len(entries) < 2:
        return None
    right = entries[-1]
    left = None
    for candidate in reversed(entries[:-1]):
        if _pairable(candidate, right):
            left = candidate
            break
    if left is None:
        return None
    return _compose(left, right)


def _analysis_entries(envelopes):
    """取有结果板块的分析信封，保持调用顺序（后者即「最近」）。"""
    out = []
    for envelope in envelopes or []:
        if not isinstance(envelope, dict) or envelope.get("ok") is False:
            continue
        task_type = envelope.get("task_type")
        if task_type not in ANALYSIS_BLOCKS:
            continue
        block = envelope.get(task_type)
        if not isinstance(block, dict):
            continue
        out.append({
            "task_type": task_type,
            "block": block,
            "kg_version": _kg_version(block, envelope),
            "projection_version": _text(block.get("projection_version")),
            "algorithm": _text(block.get("algorithm")),
        })
    return out


def _text(value):
    if value is None:
        return ""
    return str(value)


def _kg_version(block, envelope):
    """图谱版本：板块优先，其次信封 / 板块参数（三处都看，取到为止）。"""
    for value in (block.get("kg_version"), envelope.get("kg_version"),
                  (block.get("params") or {}).get("kg_version")):
        if value:
            return _text(value)
    return ""


def _pairable(left, right):
    """能否配对：同任务类型、同图谱版本、同投影版本、算法不同。"""
    if left["task_type"] != right["task_type"]:
        return False
    if not left["kg_version"] or left["kg_version"] != right["kg_version"]:
        return False
    if not left["projection_version"] \
            or left["projection_version"] != right["projection_version"]:
        return False
    if not left["algorithm"] or not right["algorithm"]:
        return False
    return left["algorithm"] != right["algorithm"]


def _compose(left, right):
    task_type = right["task_type"]
    block_l, block_r = left["block"], right["block"]
    derived = [value for value in (_result_id(block_l), _result_id(block_r)) if value]
    comparison = {
        "task": task_type,
        "derived_from": derived,
        "algorithms": [_algorithm_entry(block_l), _algorithm_entry(block_r)],
        "top_k_overlap": _top_k_overlap(task_type, block_l, block_r),
        "nmi": None,
        "ari": None,
        "metric_deltas": _deltas(block_l, block_r, "evaluation", METRIC_KEYS),
        "resource_deltas": _deltas(block_l, block_r, "resource", RESOURCE_KEYS),
        "note": "",
        "kg_version": right["kg_version"],
        "projection_version": right["projection_version"],
        "versions_match": True,
    }
    if task_type == "graph_mining":
        comparison["nmi"], comparison["ari"] = _agreement(
            block_l.get("assignments"), block_r.get("assignments"))
    comparison["note"] = _note(task_type, left, right, comparison)
    return comparison


def _result_id(block):
    value = block.get("result_id")
    return _text(value) if value else ""


def _algorithm_entry(block):
    entry = {
        "result_id": _result_id(block) or None,
        "algorithm": _text(block.get("algorithm")) or None,
        "algorithm_version": _text(block.get("algorithm_version")) or None,
    }
    params = block.get("params")
    if isinstance(params, dict) and params:
        entry["params"] = dict(params)
    count = block.get("recommended_count")
    if isinstance(count, int) and not isinstance(count, bool):
        entry["recommended_count"] = count
    return entry


def _items(block, task_type):
    key = ITEMS_KEYS.get(task_type)
    if not key:
        return []
    value = block.get(key)
    return value if isinstance(value, list) else []


def _top_n(block, task_type):
    """本次结果的条数：先看 `params.top_n` / `params.top_k`，再看列表长度。"""
    params = block.get("params") or {}
    for key in ("top_n", "top_k", "k"):
        value = params.get(key)
        if isinstance(value, int) and not isinstance(value, bool) and value > 0:
            return value
    return len(_items(block, task_type))


def _movie_ids(items, limit):
    out = []
    for item in items[:limit]:
        if not isinstance(item, dict):
            continue
        movie_id = item.get("movie_id")
        if movie_id is not None:
            out.append(_text(movie_id))
    return out


def _top_k_overlap(task_type, block_l, block_r):
    """Top-k 重合度：交集 / 较短一侧的条数（两边都没有排序结果时不给值）。"""
    items_l = _items(block_l, task_type)
    items_r = _items(block_r, task_type)
    if not items_l or not items_r:
        return None
    ids_l = _movie_ids(items_l, _top_n(block_l, task_type))
    ids_r = _movie_ids(items_r, _top_n(block_r, task_type))
    if not ids_l or not ids_r:
        return None
    shared = len(set(ids_l) & set(ids_r))
    return round(float(shared) / float(min(len(ids_l), len(ids_r))), 4)


def _deltas(block_l, block_r, section, keys):
    """两边各自 `section` 里可比较的数值，输出 `{key: {left, right, delta}}`。

    只输出两边**至少一边**存在的数值；`delta = right - left`（缺一边时为 None）。
    """
    left = block_l.get(section)
    right = block_r.get(section)
    left = left if isinstance(left, dict) else {}
    right = right if isinstance(right, dict) else {}
    out = {}
    for key in keys:
        value_l = _number(left.get(key))
        value_r = _number(right.get(key))
        if value_l is None and value_r is None:
            continue
        delta = None
        if value_l is not None and value_r is not None:
            delta = round(value_r - value_l, 6)
        out[key] = {"left": value_l, "right": value_r, "delta": delta}
    return out


def _number(value):
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    return None


def _assignments(block):
    """`assignments[]` → `{movie_id: community_id}`；形状不符返回空 dict。"""
    out = {}
    value = block.get("assignments")
    if not isinstance(value, list):
        return out
    for item in value:
        if not isinstance(item, dict):
            continue
        movie_id = item.get("movie_id")
        community = item.get("community_id")
        if movie_id is None or community is None:
            continue
        out[_text(movie_id)] = _text(community)
    return out


def _agreement(assign_l, assign_r):
    """两套社区划分在**共同电影**上的一致性：返回 `(nmi, ari)`（算不出给 None）。

    口径与 sklearn 默认一致：NMI 取算术平均归一化 `MI / ((H1+H2)/2)`，ARI 用标准式。
    共同电影少于 2 部（或只有单一取值）时返回 `(None, None)`，不硬算。
    """
    left = _assignments({"assignments": assign_l})
    right = _assignments({"assignments": assign_r})
    common = sorted(set(left) & set(right))
    if len(common) < 2:
        return None, None
    pairs = [(left[key], right[key]) for key in common]
    return (_nmi(pairs), _ari(pairs))


def _contingency(pairs):
    """返回 (n, 行和, 列和, 交叉计数)，供 NMI / ARI 共用。"""
    rows, cols = {}, {}
    cells = {}
    for row, col in pairs:
        rows[row] = rows.get(row, 0) + 1
        cols[col] = cols.get(col, 0) + 1
        cells[(row, col)] = cells.get((row, col), 0) + 1
    return len(pairs), rows, cols, cells


def _entropy(counts, total):
    """熵（bit）：`-Σ p log2 p`。"""
    import math
    value = 0.0
    for count in counts:
        if count <= 0:
            continue
        p = float(count) / float(total)
        value -= p * math.log(p, 2)
    return value


def _nmi(pairs):
    """归一化互信息（算术平均归一化）；任一侧只有单一取值时返回 None。"""
    import math
    total, rows, cols, cells = _contingency(pairs)
    if len(rows) < 2 or len(cols) < 2:
        return None
    mutual = 0.0
    for (row, col), count in cells.items():
        p_ij = float(count) / float(total)
        p_i = float(rows[row]) / float(total)
        p_j = float(cols[col]) / float(total)
        mutual += p_ij * math.log(p_ij / (p_i * p_j), 2)
    h_left = _entropy(rows.values(), total)
    h_right = _entropy(cols.values(), total)
    if h_left <= 0.0 or h_right <= 0.0:
        return None
    return round(mutual / ((h_left + h_right) / 2.0), 4)


def _ari(pairs):
    """调整兰德指数（标准式）；两侧都只有单一取值时返回 1.0。"""
    from math import comb
    total, rows, cols, cells = _contingency(pairs)
    if total < 2:
        return None
    sum_cells = sum(comb(count, 2) for count in cells.values())
    sum_rows = sum(comb(count, 2) for count in rows.values())
    sum_cols = sum(comb(count, 2) for count in cols.values())
    total_pairs = comb(total, 2)
    if total_pairs == 0:
        return None
    expected = float(sum_rows) * float(sum_cols) / float(total_pairs)
    maximum = 0.5 * (float(sum_rows) + float(sum_cols))
    if maximum == expected:
        return 1.0
    return round((sum_cells - expected) / (maximum - expected), 4)


def _note(task_type, left, right, comparison):
    """把口径写清楚：谁左谁右、重合度公式、差值方向、以及本次的限制。"""
    parts = [
        "同一图谱（%s）、同一投影（%s）；left=%s，right=%s"
        % (comparison["kg_version"], comparison["projection_version"],
           left["algorithm"], right["algorithm"]),
    ]
    if comparison["task"] in ITEMS_KEYS:
        parts.append("Top-k 重合度 = 两边 Top-k 电影集合的交集 / 较短一侧的条数")
        if _top_n(left["block"], task_type) != _top_n(right["block"], task_type):
            parts.append("注意：两边条数不同（%d 与 %d），重合度按较短一侧归一"
                         % (_top_n(left["block"], task_type),
                            _top_n(right["block"], task_type)))
    if task_type == "graph_mining":
        parts.append("一致性基于两套 assignments 在共同电影上计算："
                     "NMI 取算术平均归一化，ARI 为标准式")
        if comparison["nmi"] is None and comparison["ari"] is None:
            parts.append("本次缺失 assignments 或共同电影不足，一致性未计算")
    if not comparison["metric_deltas"]:
        parts.append("本次结果未带 evaluation，评分差值未计算")
    elif any(item["left"] is None or item["right"] is None
             for item in comparison["metric_deltas"].values()):
        parts.append("部分指标只有一侧有值（缺的一侧留空），未做补数")
    parts.append("差值方向为 right − left")
    return "；".join(parts) + "。"
