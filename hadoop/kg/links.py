# -*- coding: utf-8 -*-
"""kg/links.py —— 链接分析：全局 PageRank 与主题敏感 PageRank。

契约落点：`docs/hadoop/迭代三_知识图谱_数据契约.md` §4.8、§4.9、§9；
算法口径：`docs/hadoop/迭代三_算法决策说明.md` §4。

## 计算方式

两个函数共用同一条流水线：

  `ki.require_ready` → `cache.load_projection(repo_root, 版本, proj-umg-v1)`
  → `store.read_nodes` 读电影与用户 → `store.read_edges(..., "rated")` 读训练期评分。

转移矩阵是 CSR 稀疏矩阵，`P[i][j]` 表示从节点 i 走到节点 j 的概率；幂迭代只做
`scipy.sparse` 的转置矩阵乘，不构造稠密矩阵：

    p(t+1) = (1-d)·v + d·(Pᵀ·p(t) + dangling/N·1)

`v` 是跳转分布（全局版取全图均匀分布，主题版取种子分布）；`dangling` 是悬空节点
（出度为 0 的节点，本图里是训练期没有高分评分的用户）当前分数之和，每轮按节点数
均分回全图 —— 这样总分数始终为 1，质量不会在悬空节点上丢失。相邻两轮分数的 L1
残差严格小于 `tolerance` 时停止；跑满 `max_iter` 且残差仍不小于容差时抛
`NOT_CONVERGED`，**在分配 result_id 之前**退出，因此不会留下结果目录或索引登记。

电影分数 `s(m)=p(m)/Σp(m')` 在分母集合内归一化：全局版取全部电影节点，主题版取
候选集 `C`，因此两个版本的 `score` 都可直接比较相对位置。`score_permille=s×1000`。

## 主题版的两处口径（契约没有写死到唯一解的部分）

* `topic` 允许逗号分隔多个类型。`candidate_scope="topic"` 与 `"mixed"` 都取所列主题
  成员的并集：只取第一个主题会把用户点名的其余主题丢掉，属于静默缩小候选集。两者在
  单主题时完全一致，多主题时一致；保留两个取值是为了与契约的参数表对齐。只有一个
  主题时两者相同。
* 种子来源有三种（topic / seed_movies / user_id），每种来源先在自己内部归一化，
  再按"来源等权"相加；一个来源里列了多个主题时，各主题的归一化分布在该来源内部
  再等权平均。`topic_definition.topics[].weight` 记的是该主题对最终跳转分布的实际
  贡献权重（来源权重 ÷ 主题数）。

## 产物

`artifacts.write_result` 写 `ranking.csv`、`result.json`、`artifacts.json`；
`ki.append_result` 把结果登记进 `var/kg/index.json`。`result.json` 存结果信封
（`link_analysis` 板块、版本字段、`status`、`params` 与 `time_boundaries`），
返回给服务层的字典另带 `artifacts` 清单。
"""

import csv
import io
import sys
import time

import numpy as np
from scipy.stats import spearmanr

from . import artifacts, cache, existence, ids, ki, spec, store
from .errors import KGError

try:                                    # Windows 没有 resource 模块：内存峰值如实取不到
    import resource
except ImportError:                     # pragma: no cover - 平台相关
    resource = None

# ---- 常量 ----

ALGORITHM_PAGERANK = "pagerank"
ALGORITHM_TOPIC = "topic_pagerank"
PROJECTION = spec.PROJECTION_UMG
TASK_TYPE = "link_analysis"
SCORE_TYPE = "pagerank_share"
SCORE_MEANING_ALL = "电影节点在全部电影节点中的相对质量份额"
SCORE_MEANING_CANDIDATE = "电影节点在候选集合中的相对质量份额"
POPULARITY_BASELINE = "high_weighted_degree"

#: 与 `top_k` 解耦的对照名次：契约要求 Top-20 固定取 20 名。
TOP_N_FOR_METRIC = 20
#: 名次变化按幅度取上升、下降各五项。
RANK_CHANGE_LIMIT = 5

_CSV_COLUMNS = ("rank", "movie_id", "title", "score", "score_permille",
                "score_type", "genres", "high_count")


# ---------------------------------------------------------------------------
# 参数校验与小工具
# ---------------------------------------------------------------------------

def _usage(param, values, message):
    return KGError("USAGE", message, suggested_action="按数据契约给出合法的 %s 后重试" % param,
                   param=param, values=values)


def _number(param, value):
    if isinstance(value, bool) or value is None:
        raise _usage(param, "数值", "%s 需要数值，收到 %r" % (param, value))
    try:
        return float(value)
    except (TypeError, ValueError):
        raise _usage(param, "数值", "%s 需要数值，收到 %r" % (param, value))


def _integer(param, value, minimum=1):
    if isinstance(value, bool) or value is None:
        raise _usage(param, "整数", "%s 需要整数，收到 %r" % (param, value))
    if isinstance(value, str):
        text = value.strip()
        if not text.lstrip("-").isdigit():
            raise _usage(param, "整数", "%s 需要整数，收到 %r" % (param, value))
        value = int(text)
    elif isinstance(value, float):
        if not value.is_integer():
            raise _usage(param, "整数", "%s 需要整数，收到 %r" % (param, value))
        value = int(value)
    elif not isinstance(value, (int, np.integer)):
        raise _usage(param, "整数", "%s 需要整数，收到 %r" % (param, value))
    value = int(value)
    if value < minimum:
        raise _usage(param, "不小于 %d" % minimum, "%s 需要不小于 %d，收到 %r"
                     % (param, minimum, value))
    return value


def _enum(param, value, allowed):
    if value is None:
        return allowed[0]
    if value not in allowed:
        raise _usage(param, list(allowed), "%s 取 %s，收到 %r"
                     % (param, " / ".join(allowed), value))
    return value


def _common_params(damping, tolerance, max_iter, top_k):
    """四个两个工具共用的参数：取值与契约 §4.8/§4.9 的区间一致。

    `max_iter` 的下限按 1 收：契约的 50～1000 由服务层参数表校验，核心层允许更小的
    值，测试与调用方才能观察未收敛路径。容差的下限同理放宽到 0。
    """
    damping = _number("damping", damping)
    if not 0.5 <= damping <= 0.95:
        raise _usage("damping", "0.5～0.95", "阻尼系数取 0.5～0.95，收到 %r" % (damping,))
    tolerance = _number("tolerance", tolerance)
    if not np.isfinite(tolerance) or tolerance < 0.0:
        raise _usage("tolerance", "非负有限数", "收敛容差取非负有限数，收到 %r" % (tolerance,))
    max_iter = _integer("max_iter", max_iter)
    top_k = _integer("top_k", top_k)
    return damping, tolerance, max_iter, top_k


def _split_csv(value):
    """逗号分隔的字符串或列表 → 去空白、去空项、保序去重的列表。"""
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        parts = [str(item).strip() for item in value]
    else:
        parts = [part.strip() for part in str(value).split(",")]
    out = []
    for part in parts:
        if part and part not in out:
            out.append(part)
    return out


def _entity_id(value):
    """把编号统一成数值（能转整数时）或原字符串。"""
    if isinstance(value, bool):
        return str(value)
    if isinstance(value, (int, np.integer)):
        return int(value)
    text = str(value).strip()
    return int(text) if text.isdigit() else text


def _sort_key(value):
    """确定性排序：数值编号按数值升序，其余按字符串升序。"""
    if isinstance(value, (int, np.integer)) and not isinstance(value, bool):
        return (0, int(value))
    text = str(value)
    if text.isdigit():
        return (0, int(text))
    return (1, text)


def _split_node(node):
    try:
        return spec.split_node_id(node)
    except ValueError:
        raise KGError("GRAPH_NOT_READY", "图谱里的节点编号形状不对：%r" % (node,),
                      suggested_action="重新构建一次知识图谱", node_id=str(node))


def _utc_now():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _peak_mb():
    """进程峰值内存（MB）；当前平台取不到时返回 None，不编数字。"""
    if resource is None:
        return None
    try:
        peak = float(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
    except (OSError, ValueError):       # pragma: no cover - 平台相关
        return None
    if sys.platform == "darwin":        # macOS 的单位是字节，Linux 是 KB
        peak = peak / (1024.0 * 1024.0)
    else:
        peak = peak / 1024.0
    return round(peak, 1)


def _resource(started):
    peak = _peak_mb()
    if peak is None:
        note = "内存峰值在当前平台取不到（无 resource 模块），未给值"
    else:
        note = "由虚拟机 /proc 读取进程峰值内存"
    return {"run_seconds": round(time.time() - started, 4),
            "peak_memory_mb": peak, "resource_note": note}


# ---------------------------------------------------------------------------
# 读图
# ---------------------------------------------------------------------------

def _time_boundaries(manifest):
    boundaries = (manifest or {}).get("time_boundaries") or {}
    return {"T1": boundaries.get("T1") or spec.T1_ISO,
            "T2": boundaries.get("T2") or spec.T2_ISO}


def _load_graph(repo_root, kg_version):
    """读一个就绪版本的投影、节点与训练期评分，整理成计算用的索引。"""
    version, manifest = ki.require_ready(repo_root, kg_version)
    matrix, node_ids, _extra = cache.load_projection(repo_root, version, PROJECTION)
    size = int(matrix.shape[0])
    if matrix.shape[0] != matrix.shape[1] or size != len(node_ids):
        raise KGError("GRAPH_NOT_READY", "投影 %s 的缓存与节点编号数量不一致" % PROJECTION,
                      suggested_action="重新构建一次知识图谱",
                      kg_version=version, projection_version=PROJECTION,
                      node_count=size, id_count=len(node_ids))

    movie_rows = store.read_nodes(repo_root, version, "movie")
    user_rows = store.read_nodes(repo_root, version, "user")
    genre_rows = store.read_nodes(repo_root, version, "genre")
    rated = store.read_edges(repo_root, version, "rated")

    movies = {}
    for row in movie_rows:
        if row.get("movie_id") is not None:
            movies.setdefault(_entity_id(row["movie_id"]), row)
    users = {}
    for row in user_rows:
        if row.get("user_id") is not None:
            users.setdefault(_entity_id(row["user_id"]), row)
    genres = []
    for row in genre_rows:
        name = row.get("genre") or row.get("name")
        if name and name not in genres:
            genres.append(name)

    node_pos = {}
    for position, node in enumerate(node_ids):
        node_pos.setdefault(node, position)
    movie_nodes = []
    for node in node_ids:
        if not str(node).startswith(spec.NODE_MOVIE + ":"):
            continue
        _kind, tail = _split_node(node)
        movie_nodes.append((_entity_id(tail), node_pos[node]))
    # 同一部电影重复出现时只保留第一个位置（契约：重复实体保留最早记录）
    seen = set()
    unique_movies = []
    for mid, position in movie_nodes:
        if mid not in seen:
            seen.add(mid)
            unique_movies.append((mid, position))
    movie_nodes = unique_movies

    training_movies = set()
    high_count = {}
    popularity = {}
    user_high = {}
    users_with_edges = set()
    for edge in rated:
        src_kind, src_id = _split_node(edge.get("src"))
        dst_kind, dst_id = _split_node(edge.get("dst"))
        if src_kind != "user" or dst_kind != "movie":
            continue
        uid = _entity_id(src_id)
        mid = _entity_id(dst_id)
        training_movies.add(mid)
        users_with_edges.add(uid)
        if int(edge.get("is_high") or 0):
            high_count[mid] = high_count.get(mid, 0) + 1
            popularity[mid] = popularity.get(mid, 0.0) + float(edge.get("weight") or 0.0)
            user_high.setdefault(uid, {})[mid] = True

    row_sums = np.asarray(matrix.sum(axis=1)).ravel()
    dangling = row_sums <= 0.0

    return {
        "kg_version": version,
        "data_version": manifest.get("data_version") or spec.DEFAULT_DATA_VERSION,
        "time_boundaries": _time_boundaries(manifest),
        "matrix": matrix,
        "node_ids": node_ids,
        "node_pos": node_pos,
        "movie_nodes": movie_nodes,
        "movies": movies,
        "users": users,
        "genres": genres,
        "training_movies": training_movies,
        "high_count": high_count,
        "popularity": popularity,
        "user_high": user_high,
        "users_with_edges": users_with_edges,
        "dangling": dangling,
    }


# ---------------------------------------------------------------------------
# 幂迭代
# ---------------------------------------------------------------------------

def _power_iteration(graph, jump, damping, tolerance, max_iter):
    """在 `proj-umg-v1` 上做幂迭代，返回 (分数向量, convergence 对象)。

    悬空节点每轮把分数按节点数均分回全图；L1 残差严格小于容差时停止；跑满上限仍
    不满足容差时抛 `NOT_CONVERGED`（不分配 result_id、不写索引）。
    """
    matrix = graph["matrix"]
    size = int(matrix.shape[0])
    if size <= 0:
        raise KGError("NO_VALID_CONNECTION", "投影里没有节点，无法开始随机游走",
                      suggested_action="重新构建一次知识图谱后重试",
                      candidate_count=0, neighbor_count=0)
    transpose = matrix.transpose()          # CSR 的转置，乘法仍只碰非零元素
    dangling_mask = graph["dangling"]

    jump = np.asarray(jump, dtype=float).copy()
    total = float(jump.sum())
    if not np.isfinite(total) or total <= 0.0:
        raise KGError("NO_VALID_CONNECTION", "跳转分布为空，无法开始随机游走",
                      suggested_action="检查主题、种子电影或用户是否落在训练期图内",
                      candidate_count=0, neighbor_count=0)
    jump /= total
    vector = jump.copy()

    iterations = 0
    residual = float("inf")
    for _ in range(max_iter):
        dangling = float(vector[dangling_mask].sum())
        updated = (1.0 - damping) * jump + damping * (
            transpose.dot(vector) + dangling / size)
        residual = float(np.abs(updated - vector).sum())
        vector = updated
        iterations += 1
        if residual < tolerance:
            break

    if not np.isfinite(residual) or residual >= tolerance:
        raise KGError(
            "NOT_CONVERGED",
            "幂迭代达到最大轮数 %d，残差 %s 高于容差 %g"
            % (iterations, ids.sci2(residual if np.isfinite(residual) else float("nan")),
               tolerance),
            suggested_action="放宽 tolerance 或增大 max_iter 后重试",
            iterations=iterations, residual=ids.sci2(residual), tolerance=tolerance)

    return vector, {"iterations": iterations, "residual": ids.sci2(residual),
                    "stop_reason": "tolerance", "tolerance": tolerance,
                    "max_iter": max_iter}


# ---------------------------------------------------------------------------
# 分数、排序与指标
# ---------------------------------------------------------------------------

def _rank_order(movie_ids, values):
    """按分数降序、编号升序给出排序后的下标列表（同分时结果确定）。"""
    return sorted(range(len(movie_ids)),
                  key=lambda index: (-float(values[index]), _sort_key(movie_ids[index])))


def _entry(graph, rank, movie_id, value):
    row = graph["movies"].get(movie_id) or {}
    high_count = graph["high_count"].get(movie_id, row.get("train_high_count") or 0)
    return {
        "rank": int(rank),
        "movie_id": str(movie_id),
        "title": row.get("title") or "",
        "score": ids.r6(value),
        "score_permille": ids.r3(float(value) * 1000.0),
        "score_type": SCORE_TYPE,
        "genres": list(row.get("genres") or []),
        "high_count": int(high_count or 0),
    }


def _spearman(values, popularity):
    """分数与训练期高分加权度的 Spearman 相关；样本退化时给 0.0（契约值域 −1～1）。"""
    if len(values) < 2:
        return 0.0
    left = np.asarray(values, dtype=float)
    right = np.asarray(popularity, dtype=float)
    if np.all(left == left[0]) or np.all(right == right[0]):
        return 0.0
    try:
        coefficient = float(spearmanr(left, right)[0])
    except (ValueError, FloatingPointError):
        return 0.0
    if not np.isfinite(coefficient):
        return 0.0
    return ids.r4(coefficient)


def _top_overlap(movie_ids, values, popularity):
    """算法 Top-20 与加权度 Top-20 的重合比例；不足 20 部时退化为 min(20, 电影数)。"""
    total = len(movie_ids)
    if total == 0:
        return 0.0
    size = min(TOP_N_FOR_METRIC, total)
    by_score = {mid: float(value) for mid, value in zip(movie_ids, values)}
    by_popularity = {mid: float(value) for mid, value in zip(movie_ids, popularity)}
    top_score = set(sorted(movie_ids,
                           key=lambda mid: (-by_score[mid], _sort_key(mid)))[:size])
    top_popularity = set(sorted(movie_ids,
                                key=lambda mid: (-by_popularity[mid], _sort_key(mid)))[:size])
    return ids.r4(len(top_score & top_popularity) / float(size))


def _metrics(graph, movie_ids, values):
    popularity = [float(graph["popularity"].get(mid, 0.0)) for mid in movie_ids]
    return {
        "spearman_with_popularity": _spearman(values, popularity),
        "top20_overlap_with_popularity": _top_overlap(movie_ids, values, popularity),
        "popularity_baseline": POPULARITY_BASELINE,
    }


def _shares(values, positions):
    """把节点分数归一化成电影分数份额；总和为 0 时报 NO_VALID_CONNECTION。"""
    picked = np.asarray(values, dtype=float)[np.asarray(positions, dtype=np.int64)]
    total = float(picked.sum())
    if not np.isfinite(total) or total <= 0.0:
        raise KGError("NO_VALID_CONNECTION", "候选集内没有任何可分配的质量",
                      suggested_action="换一个主题或检查图谱投影是否完整",
                      candidate_count=len(positions), neighbor_count=0)
    return picked / total


def _genre_members(graph, name):
    """训练期属于某个类型的电影（按投影里的电影节点取，结果确定有序）。"""
    members = []
    for mid, _position in graph["movie_nodes"]:
        if mid not in graph["training_movies"]:
            continue
        row = graph["movies"].get(mid) or {}
        if name in (row.get("genres") or []):
            members.append(mid)
    return members


def _seed_weights(graph, movie_ids, seed_weight):
    weights = {}
    for mid in movie_ids:
        if seed_weight == "fractional":
            row = graph["movies"].get(mid) or {}
            genres = row.get("genres") or []
            weights[mid] = (1.0 / len(genres)) if genres else 1.0
        else:
            weights[mid] = 1.0
    return weights


def _normalize(weights):
    total = float(sum(weights.values()))
    if total <= 0.0:
        return {}
    return {mid: float(weight) / total for mid, weight in weights.items()}


# ---------------------------------------------------------------------------
# 落盘与登记
# ---------------------------------------------------------------------------

def _ranking_csv(ranking):
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(list(_CSV_COLUMNS))
    for item in ranking:
        writer.writerow([item["rank"], item["movie_id"], item["title"],
                         "%.6f" % item["score"], "%.3f" % item["score_permille"],
                         item["score_type"], "|".join(item["genres"]),
                         item["high_count"]])
    return buffer.getvalue()


def _persist(repo_root, graph, algorithm, result_id, fields, ranking, params,
             score_meaning):
    """写结果目录、登记索引，返回带 `artifacts` 的结果信封。"""
    algorithm_version = spec.ALGORITHM_VERSION[algorithm]
    projection_version = spec.PROJECTION_FOR_ALGORITHM[algorithm]
    params_hash = ids.params_hash(graph["kg_version"], projection_version, algorithm,
                                  algorithm_version, params)
    block = {
        "result_id": result_id,
        "algorithm": algorithm,
        "algorithm_version": algorithm_version,
        "projection_version": projection_version,
        "data_version": graph["data_version"],
    }
    block.update(fields)
    block["params"] = params
    block["params_hash"] = params_hash
    block["kg_version"] = graph["kg_version"]
    block["score_meaning"] = score_meaning
    block["recommended_count"] = len(ranking)

    payload = {"task_type": TASK_TYPE, "status": "succeeded",
               "link_analysis": block, "result_id": result_id,
               "kg_version": graph["kg_version"],
               "data_version": graph["data_version"],
               "time_boundaries": graph["time_boundaries"], "params": params}
    entries = artifacts.write_result(
        repo_root, result_id, payload, files={spec.RANKING_CSV: _ranking_csv(ranking)})
    ki.append_result(repo_root, {
        "result_id": result_id,
        "task_type": TASK_TYPE,
        "kg_version": graph["kg_version"],
        "data_version": graph["data_version"],
        "algorithm": algorithm,
        "algorithm_version": algorithm_version,
        "params_hash": params_hash,
        "status": "succeeded",
        "created_at": _utc_now(),
    })
    envelope = dict(payload)
    envelope["artifacts"] = entries
    return envelope


# ---------------------------------------------------------------------------
# 全局 PageRank（契约 §4.8）
# ---------------------------------------------------------------------------

def pagerank(repo_root, damping=0.85, tolerance=1e-12, max_iter=300, top_k=20,
             kg_version=None):
    """在 `proj-umg-v1` 上做随机游走，按电影节点的质量份额排序（契约 §4.8）。"""
    started = time.time()
    damping, tolerance, max_iter, top_k = _common_params(
        damping, tolerance, max_iter, top_k)
    graph = _load_graph(repo_root, kg_version)

    if not graph["movie_nodes"]:
        raise KGError("NO_VALID_CONNECTION", "投影里没有电影节点，无法排序",
                      suggested_action="重新构建一次知识图谱，或换一个就绪版本",
                      candidate_count=0, neighbor_count=0)

    size = int(graph["matrix"].shape[0])
    uniform = np.full(size, 1.0 / float(size), dtype=float)
    vector, convergence = _power_iteration(graph, uniform, damping, tolerance, max_iter)

    movie_ids = [mid for mid, _position in graph["movie_nodes"]]
    positions = [position for _mid, position in graph["movie_nodes"]]
    shares = _shares(vector, positions)

    order = _rank_order(movie_ids, shares)
    ranking = [_entry(graph, rank, movie_ids[index], shares[index])
               for rank, index in enumerate(order[:top_k], start=1)]

    params = {"damping": damping, "tolerance": tolerance, "max_iter": max_iter,
              "top_k": top_k, "kg_version": graph["kg_version"]}
    fields = {
        "ranking": ranking,
        "convergence": convergence,
        "metrics": _metrics(graph, movie_ids, shares),
        "resource": _resource(started),
    }
    result_id = ids.new_result_id(ALGORITHM_PAGERANK)
    return _persist(repo_root, graph, ALGORITHM_PAGERANK, result_id, fields,
                    ranking, params, SCORE_MEANING_ALL)


# ---------------------------------------------------------------------------
# 主题敏感 PageRank（契约 §4.9）
# ---------------------------------------------------------------------------

def _no_source_error():
    return KGError(
        "USAGE", "主题敏感排序至少需要一项种子来源",
        suggested_action="在 topic、seed_movies、user_id 中至少给一项后重试",
        param="topic", values="topic / seed_movies / user_id 至少一项")


def topic_pagerank(repo_root, topic=None, seed_movies=None, user_id=None,
                   seed_mode="all", seed_n=50, seed_weight="uniform",
                   candidate_scope="topic", damping=0.85, tolerance=1e-12,
                   max_iter=300, top_k=20, kg_version=None):
    """把随机跳转集中在种子上，按电影在候选集内的质量份额排序（契约 §4.9）。"""
    started = time.time()
    damping, tolerance, max_iter, top_k = _common_params(
        damping, tolerance, max_iter, top_k)
    seed_mode = _enum("seed_mode", seed_mode, ("all", "top_n"))
    seed_weight = _enum("seed_weight", seed_weight, ("uniform", "fractional"))
    candidate_scope = _enum("candidate_scope", candidate_scope, ("topic", "mixed"))
    seed_n = _integer("seed_n", seed_n)

    topics = _split_csv(topic)
    movie_seed_ids = _split_csv(seed_movies)
    has_user = user_id is not None and str(user_id).strip() != ""
    if not topics and not movie_seed_ids and not has_user:
        raise _no_source_error()
    source_total = int(bool(topics)) + int(bool(movie_seed_ids)) + int(has_user)

    graph = _load_graph(repo_root, kg_version)
    version = graph["kg_version"]

    # ---- 主题：编号判定与成员 ----
    genre_members = {}
    for name in topics:
        if name not in graph["genres"]:
            raise KGError("GENRE_NOT_FOUND", "类型名不在图谱的类型表中：%s" % name,
                          suggested_action="用 get_graph_evidence 查询类型名后重试",
                          genre=name, available_genres=list(graph["genres"]))
        members = _genre_members(graph, name)
        if not members:
            raise KGError("TOPIC_EMPTY", "类型 %s 在训练期没有成员电影" % name,
                          suggested_action="换一个有训练期成员的类型后重试",
                          topic=name,
                          available_topics=[item for item in graph["genres"]
                                            if _genre_members(graph, item)])
        genre_members[name] = members

    # ---- 三类种子来源 ----
    source_names = []
    source_dists = []
    source_counts = {}
    topic_definition_entries = []

    if topics:
        per_genre = {}
        for name in topics:
            members = genre_members[name]
            if seed_mode == "top_n":
                members = sorted(
                    members,
                    key=lambda mid: (-int(graph["high_count"].get(mid, 0)),
                                     _sort_key(mid)))[:seed_n]
            per_genre[name] = _normalize(_seed_weights(graph, members, seed_weight))
        average = {}
        for name in topics:
            for mid, weight in per_genre[name].items():
                average[mid] = average.get(mid, 0.0) + weight / float(len(topics))
        source_names.append("topic")
        source_dists.append(("topic", average))
        source_counts["topic"] = len(average)
        topic_weight = 1.0 / (len(topics) * float(source_total))
        for name in topics:
            topic_definition_entries.append({
                "name": name,
                "seed_count": len(per_genre[name]),
                "weight": ids.r6(topic_weight),
            })

    if movie_seed_ids:
        seed_ids = []
        for raw in movie_seed_ids:
            mid = _entity_id(raw)
            if mid not in graph["movies"]:
                # 节点文件之外还要回原始表确认一次：有些编号在 movies.dat 里、只是没有评分边，
                # 这种属于"存在但不在图里"，与"编号根本不存在"要给不同的结论。
                verdict = existence.classify(repo_root, graph["data_version"],
                                             "movie", mid, in_graph=False)
                if verdict == "not_in_graph":
                    raise KGError("MOVIE_NOT_IN_GRAPH",
                                  "电影 %s 存在，但训练期评分边数为 0" % raw,
                                  suggested_action="换一部训练期有评分的电影后重试",
                                  movie_id=str(raw), kg_version=version)
                if verdict == "not_found_unknown":
                    raise KGError("MOVIE_NOT_FOUND",
                                  "电影编号不在图谱里：%s（本机没有发布数据缓存，未能核对原始表）"
                                  % raw,
                                  suggested_action="核对电影编号；如需核对原始表，先取一次发布数据",
                                  movie_id=str(raw), verified_against="node_file_only")
                raise KGError("MOVIE_NOT_FOUND", "电影编号不在发布数据中：%s" % raw,
                              suggested_action="核对电影编号后重试",
                              movie_id=str(raw))
            if mid not in graph["training_movies"]:
                raise KGError("MOVIE_NOT_IN_GRAPH",
                              "电影 %s 存在，但训练期评分边数为 0" % raw,
                              suggested_action="换一部训练期有评分的电影后重试",
                              movie_id=str(raw), kg_version=version)
            if mid not in seed_ids:
                seed_ids.append(mid)
        weights = _seed_weights(graph, seed_ids, seed_weight)
        source_names.append("seed_movies")
        source_dists.append(("seed_movies", _normalize(weights)))
        source_counts["seed_movies"] = len(weights)

    if has_user:
        uid = _entity_id(user_id)
        if uid not in graph["users"]:
            verdict = existence.classify(repo_root, graph["data_version"],
                                         "user", uid, in_graph=False)
            if verdict == "not_in_graph":
                raise KGError("USER_NOT_IN_GRAPH",
                              "用户 %s 存在，但训练期评分边数为 0" % (user_id,),
                              suggested_action="换一位训练期有评分的用户后重试",
                              user_id=str(user_id), kg_version=version)
            if verdict == "not_found_unknown":
                raise KGError("USER_NOT_FOUND",
                              "用户编号不在图谱里：%s（本机没有发布数据缓存，未能核对原始表）"
                              % (user_id,),
                              suggested_action="核对用户编号；如需核对原始表，先取一次发布数据",
                              user_id=str(user_id), verified_against="node_file_only")
            raise KGError("USER_NOT_FOUND", "用户编号不在发布数据中：%s" % (user_id,),
                          suggested_action="核对用户编号后重试", user_id=str(user_id))
        if uid not in graph["users_with_edges"]:
            raise KGError("USER_NOT_IN_GRAPH", "用户 %s 存在，但训练期评分边数为 0" % (user_id,),
                          suggested_action="换一位训练期有评分的用户后重试",
                          user_id=str(user_id), kg_version=version)
        highs = list(graph["user_high"].get(uid) or {})
        if not highs:
            raise KGError("NO_VALID_CONNECTION",
                          "用户 %s 在训练期没有高分电影，无法作为种子" % (user_id,),
                          suggested_action="换一位有高分记录的用户，或改用主题种子",
                          candidate_count=0, neighbor_count=0,
                          user_id=str(user_id))
        weights = _seed_weights(graph, highs, seed_weight)
        source_names.append("user_id")
        source_dists.append(("user_id", _normalize(weights)))
        source_counts["user_id"] = len(weights)

    jump = np.zeros(int(graph["matrix"].shape[0]), dtype=float)
    for _name, distribution in source_dists:
        share = 1.0 / float(source_total)
        for mid, weight in distribution.items():
            position = graph["node_pos"].get(spec.node_id("movie", mid))
            if position is None:
                raise KGError("MOVIE_NOT_IN_GRAPH",
                              "种子电影 %s 不在投影 %s 中" % (mid, PROJECTION),
                              suggested_action="重新构建一次知识图谱后重试",
                              movie_id=str(mid), kg_version=version)
            jump[position] += share * weight
    total = float(jump.sum())
    if not np.isfinite(total) or total <= 0.0:
        raise KGError("NO_VALID_CONNECTION", "种子集合为空，无法合成跳转分布",
                      suggested_action="检查主题、种子电影或用户是否落在训练期图内",
                      candidate_count=0, neighbor_count=0)
    jump /= total

    # ---- 候选集 ----
    if topics:
        if candidate_scope == "mixed":
            member_set = set()
            for name in topics:
                member_set.update(genre_members[name])
            candidate_ids = sorted(member_set, key=_sort_key)
        else:                            # 该主题（第一个主题）的成员
            # 多主题时取所列主题成员的并集：只取第一个主题会把用户点名的其余主题丢掉，
            # 那属于静默缩小候选集。单主题时并集即该主题本身。
            member_set = set()
            for name in topics:
                member_set.update(genre_members[name])
            candidate_ids = sorted(member_set, key=_sort_key)
    else:
        candidate_ids = sorted(graph["training_movies"], key=_sort_key)

    candidate_pairs = []
    for mid in candidate_ids:
        position = graph["node_pos"].get(spec.node_id("movie", mid))
        if position is not None:
            candidate_pairs.append((mid, position))
    if not candidate_pairs:
        raise KGError("NO_VALID_CONNECTION", "候选集为空，无法计算主题敏感排序",
                      suggested_action="换一个主题或种子来源后重试",
                      candidate_count=0, neighbor_count=0)
    candidate_ids = [mid for mid, _position in candidate_pairs]
    candidate_positions = [position for _mid, position in candidate_pairs]

    vector, convergence = _power_iteration(graph, jump, damping, tolerance, max_iter)
    shares = _shares(vector, candidate_positions)

    order = _rank_order(candidate_ids, shares)
    top_ids = [candidate_ids[index] for index in order[:top_k]]
    ranking = [_entry(graph, rank, candidate_ids[index], shares[index])
               for rank, index in enumerate(order[:top_k], start=1)]

    # ---- 名次变化：同一张图、同一组参数的全局 PageRank 在候选集内排名 ----
    size = int(graph["matrix"].shape[0])
    global_vector, _global_convergence = _power_iteration(
        graph, np.full(size, 1.0 / float(size), dtype=float),
        damping, tolerance, max_iter)
    global_shares = np.asarray(global_vector, dtype=float)[
        np.asarray(candidate_positions, dtype=np.int64)]
    global_order = _rank_order(candidate_ids, global_shares)
    global_rank = {candidate_ids[index]: rank + 1
                   for rank, index in enumerate(global_order)}
    topic_rank = {candidate_ids[index]: rank + 1
                  for rank, index in enumerate(order)}

    changes = [(global_rank[mid] - topic_rank[mid], mid)
               for mid in candidate_ids]
    ups = sorted([item for item in changes if item[0] > 0],
                 key=lambda item: (-item[0], _sort_key(item[1])))[:RANK_CHANGE_LIMIT]
    downs = sorted([item for item in changes if item[0] < 0],
                   key=lambda item: (item[0], _sort_key(item[1])))[:RANK_CHANGE_LIMIT]
    picked = ups + downs
    picked.sort(key=lambda item: (-abs(item[0]), _sort_key(item[1])))
    rank_changes = [{
        "movie_id": str(mid),
        "title": (graph["movies"].get(mid) or {}).get("title") or "",
        "global_rank": int(global_rank[mid]),
        "topic_rank": int(topic_rank[mid]),
        "change": int(change),
    } for change, mid in picked]

    # ---- 主题纯度 ----
    seed_movies_all = set()
    for _name, distribution in source_dists:
        seed_movies_all.update(distribution)
    seed_genres = set()
    for mid in seed_movies_all:
        seed_genres.update((graph["movies"].get(mid) or {}).get("genres") or [])

    def _shares_seed_genre(mid):
        return bool(set((graph["movies"].get(mid) or {}).get("genres") or [])
                    & seed_genres)

    denominator = len(top_ids)
    hit = sum(1 for mid in top_ids if _shares_seed_genre(mid))
    topic_purity = ids.r4(hit / float(denominator)) if denominator else 0.0
    baseline_hits = sum(1 for mid in candidate_ids if _shares_seed_genre(mid))
    topic_purity_baseline = ids.r4(baseline_hits / float(len(candidate_ids)))

    seed_source = source_names[0] if len(source_names) == 1 else "mixed"
    topic_definition = {
        "topics": topic_definition_entries,
        "seed_count": len(seed_movies_all),
        "seed_source": seed_source,
        "seed_weight": seed_weight,
        "seed_source_detail": {"sources": [
            {"source": name, "seed_count": source_counts.get(name, 0)}
            for name in source_names]},
    }

    metrics = _metrics(graph, candidate_ids, shares)
    metrics["topic_purity"] = topic_purity

    params = {}
    if topics:
        params["topic"] = ",".join(topics)
    if movie_seed_ids:
        params["seed_movies"] = ",".join(str(item) for item in movie_seed_ids)
    if has_user:
        params["user_id"] = _entity_id(user_id)
    params.update({
        "seed_mode": seed_mode, "seed_n": seed_n, "seed_weight": seed_weight,
        "candidate_scope": candidate_scope, "damping": damping,
        "tolerance": tolerance, "max_iter": max_iter, "top_k": top_k,
        "kg_version": version,
    })

    fields = {
        "topic_definition": topic_definition,
        "candidate_count": len(candidate_ids),
        "topic_purity": topic_purity,
        "ranking": ranking,
        "rank_changes": rank_changes,
        "convergence": convergence,
        "metrics": metrics,
        "resource": _resource(started),
        "topic_purity_baseline": topic_purity_baseline,
    }
    result_id = ids.new_result_id(ALGORITHM_TOPIC)
    return _persist(repo_root, graph, ALGORITHM_TOPIC, result_id, fields,
                    ranking, params, SCORE_MEANING_CANDIDATE)
