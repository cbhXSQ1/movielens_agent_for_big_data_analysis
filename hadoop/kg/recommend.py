# -*- coding: utf-8 -*-
"""kg/recommend.py —— 两种单用户推荐：内容 TF-IDF 与 User-User 协同过滤。

契约落点：`docs/hadoop/迭代三_知识图谱_数据契约.md` §4.4、§4.5、§9；公式与实测口径见
`docs/hadoop/迭代三_算法决策说明.md` §5。本模块只做“取数 → 计算 → 落盘”，错误抛
`kg.errors.KGError`，由服务层转失败信封。

**两函数的共同步骤**：`ki.require_ready` 取就绪版本与清单 → `store.read_nodes` 读用户与电影
节点 → `store.read_edges(..., "rated")` 读训练期评分边。用户判定照契约 §2.2：节点表里查无
此人 → `USER_NOT_FOUND`；在册但训练期评分边为 0 → `USER_NOT_IN_GRAPH`。

**内容推荐**（§4.4）。电影文档 = 类型词（`genre:` 前缀）+ 标题词（`title:` 前缀）。标题按
`content_tokenizer_v1` 处理：转小写、去掉括号年份、把标点（含连字符）当分隔符、去掉停用词。
四式按契约：`tf=f/max_f`、`idf=ln(N/n_t)`、`w=tf·idf`、用户画像 = 高评分电影文档按边权加权
求和后按 L2 归一化。分数 = `cosine(p_u, v_j)`。候选集 = 训练期电影全体 − 已评分 − 排除项。

**协同过滤**（§4.5）。按“先用户后电影”的顺序算 `b_u`、`b_i`（`λ=10`），中心化余弦算相似度
（共同评分少于 `min_common` 取 0、分母为 0 取 0），按 `|s|` 降序取 `neighbor_k` 个邻居；每部
候选只取评过它的邻居，按 `|s|` 加权平均中心化偏差再加到基线；预测值截断到 `[1,5]` 并计数
`clipped_count`。

**确定性**：两份推荐在分数相同时都按电影编号升序排列。契约只对协同过滤点名了这条，内容推荐
同样照做——同一组参数必须给出同一份顺序，`params_hash` 才有对照意义。

**评价指标**（§9）。事件集取验证期 `(T1,T2]` 内该用户评分 ≥ `EVAL_POSITIVE_RATING`、目标在
候选集内且不在排除项内的记录。训练期图谱里没有验证期评分，所以事件从本机缓存的发布区三表
`var/ml-cache/<data_version>/ratings.dat` 读（与迭代二 `ml.load_published` 同一个缓存位置，
本模块不反向依赖 `ml` 包，故在此单写一份路径常量）。缓存不可用时不臆造事件：`events` 记 0、
三项指标取 `null`，`note` 写明原因。

**精度**：分数、相似度、权重、贡献取 `ids.r6`（六位小数）；比率类指标（召回、NDCG、MRR、
类型熵、新颖度）取 `ids.r4`；进程峰值内存取 `ids.r1`。
"""

import csv
import datetime
import io
import math
import os
import re
import sys
import time

import numpy as np
from scipy import sparse

from . import artifacts, ids, ki, spec, store
from .errors import KGError

try:                                    # Windows 没有 resource 模块
    import resource as _resource
except ImportError:                     # pragma: no cover - 平台差异
    _resource = None

__all__ = ["content_tfidf", "user_cf", "content_tokenizer_v1"]

# ---------------------------------------------------------------------------
# 参数与算法常量（契约 §4.4 / §4.5 / §7）
# ---------------------------------------------------------------------------

ALGORITHM_CONTENT = "content_tfidf"
ALGORITHM_USER_CF = "user_cf"

DEFAULT_TOP_N = 10
TOP_N_RANGE = (1, 50)
DEFAULT_NEIGHBOR_K = 30
NEIGHBOR_K_RANGE = (5, 200)
DEFAULT_MIN_COMMON = 5
MIN_COMMON_RANGE = (1, 50)
MAX_EXCLUDE = 200

#: 推荐的历史下限：内容推荐按高分电影数、协同过滤按评分数，均为 5（契约 §4.4/§4.5）。
MIN_HISTORY = 5
#: 偏置正则项（契约 §4.5）。
REGULARIZATION = 10.0
#: 预测评分截断区间。
CLIP_RANGE = (1.0, 5.0)
#: 归一化类型熵时用的类型总数（契约 §9 固定按 18 个类型归一）。
GENRE_COUNT = 18
#: 清单里读不到 `high_rating_threshold` 时的缺省值（与 `config/kg_params.v1.json` 一致）。
HIGH_RATING_DEFAULT = 4

#: 发布区三表在本机的缓存目录（与迭代二 `ml.config.CACHE_ROOT_REL` 同一位置）。
#: 本模块不 import `ml`（kg 只被服务层依赖，不应反向依赖迭代二），故路径在此单列。
PUBLISHED_CACHE_REL = os.path.join("var", "ml-cache")
RATINGS_TABLE = "ratings.dat"

#: 评价窗口的兜底值（清单里读不到 T1/T2 时用；与契约 §9 的示例逐字一致）。
EVAL_WINDOW_FALLBACK = {"start": "2002-01-01T00:00:00Z",
                        "end": "2002-06-30T23:59:59Z"}

#: `content-tfidf-v1` 的切词规则。契约点名要求写成代码常量：改这里等于换算法版本。
#: 顺序固定为「类型词在前、标题词在后」；两套命名空间分开，避免 "Comedy" 这类类型名与
#: 标题中的同形词混在一起。
content_tokenizer_v1 = {
    "version": "content-tfidf-v1",
    "namespace": {"genre": "genre:", "title": "title:"},
    "order": ("genre", "title"),
    "lowercase": True,
    #: 去掉括号年份（`(1995)`、`( 1995 )`，18/19/20 开头）。
    "year_pattern": r"\(\s*(?:18|19|20)\d{2}\s*\)",
    #: 标点与连字符都按分隔符处理（`spider-man` → `spider`、`man`）；重音字母保留，
    #: 因此用 `\W` 而不是 `[^0-9a-z]`（真实数据里有 `Léon`、`Amélie` 这类标题）。
    "separator_pattern": r"[\W_]+",
    "hyphen_rule": "连字符与标点一样按分隔符切开，不保留连字符本身",
    "min_length": 1,
    "stopwords": (
        "a", "about", "after", "again", "against", "all", "am", "an", "and",
        "any", "are", "as", "at", "be", "because", "been", "before", "being",
        "below", "between", "both", "but", "by", "can", "did", "do", "does",
        "doing", "down", "during", "each", "few", "for", "from", "further",
        "had", "has", "have", "having", "he", "her", "here", "hers", "herself",
        "him", "himself", "his", "how", "i", "if", "in", "into", "is", "it",
        "its", "itself", "just", "me", "more", "most", "my", "myself", "no",
        "nor", "not", "now", "of", "off", "on", "once", "only", "or", "other",
        "our", "ours", "ourselves", "out", "over", "own", "same", "she",
        "should", "so", "some", "such", "than", "that", "the", "their",
        "theirs", "them", "themselves", "then", "there", "these", "they",
        "this", "those", "through", "to", "too", "under", "until", "up",
        "very", "was", "we", "were", "what", "when", "where", "which", "while",
        "who", "whom", "why", "will", "with", "you", "your", "yours",
        "yourself", "yourselves",
    ),
}


# ---------------------------------------------------------------------------
# 参数校验
# ---------------------------------------------------------------------------

def _usage(message, param, values, action):
    return KGError("USAGE", message, suggested_action=action, param=param,
                   values=list(values))


def _check_int(name, value, low, high):
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise _usage("%s 必须是整数，收到 %r" % (name, value), name, (low, high),
                     "把 %s 取为 %d～%d 之间的整数后重试" % (name, low, high))
    if number < low or number > high:
        raise _usage("%s 必须在 %d～%d 之间，收到 %d" % (name, low, high, number),
                     name, (low, high),
                     "把 %s 取为 %d～%d 之间的整数后重试" % (name, low, high))
    return number


def _parse_user_id(value):
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        raise _usage("用户编号必须是整数，收到 %r" % (value,), "user_id", (),
                     "用 users.dat 里的用户编号重试")


def _parse_exclude(exclude_movie_ids):
    """把排除项解析成升序去重的整数列表；字符串按英文逗号分隔（契约 §4.4）。"""
    if exclude_movie_ids in (None, ""):
        return []
    if isinstance(exclude_movie_ids, (int, np.integer)):
        raw = [exclude_movie_ids]
    elif isinstance(exclude_movie_ids, str):
        raw = exclude_movie_ids.split(",")
    elif isinstance(exclude_movie_ids, (list, tuple, set, frozenset)):
        raw = list(exclude_movie_ids)
    else:
        raise _usage("exclude_movie_ids 只接受英文逗号分隔的字符串或编号列表",
                     "exclude_movie_ids", (), "用逗号分隔的电影编号重试")
    out = set()
    for item in raw:
        text = str(item).strip()
        if not text:
            continue
        try:
            out.add(int(text))
        except (TypeError, ValueError):
            raise _usage("排除项里出现非整数编号：%r" % (item,), "exclude_movie_ids", (),
                         "排除项只写电影编号，用英文逗号分隔")
    if len(out) > MAX_EXCLUDE:
        raise _usage("排除项最多 %d 个，收到 %d 个" % (MAX_EXCLUDE, len(out)),
                     "exclude_movie_ids", (MAX_EXCLUDE,),
                     "删掉多余的排除项后重试")
    return sorted(out)


# ---------------------------------------------------------------------------
# 取数
# ---------------------------------------------------------------------------

def _load_graph(repo_root, kg_version):
    """取就绪版本、清单与训练期数据（用户与电影节点、评分边）。"""
    version, manifest = ki.require_ready(repo_root, kg_version)
    users = store.read_nodes(repo_root, version, "user")
    movies = store.read_nodes(repo_root, version, "movie")
    rated = store.read_edges(repo_root, version, "rated")
    return version, manifest, users, movies, rated


def _node_number(text):
    """`u:1` → 1；形状不对时返回 None（构图已隔离缺端点的边，这里只做防御）。"""
    try:
        return int(str(text).split(":", 1)[1])
    except (TypeError, ValueError, IndexError):
        return None


def _edges_by_user(rated):
    out = {}
    for edge in rated:
        uid = _node_number(edge.get("src"))
        mid = _node_number(edge.get("dst"))
        if uid is None or mid is None:
            continue
        out.setdefault(uid, []).append(edge)
    return out


def _movie_table(movies):
    table = {}
    for node in movies:
        try:
            table[int(node["movie_id"])] = node
        except (KeyError, TypeError, ValueError):
            continue
    return table


def _user_ids(users):
    out = set()
    for node in users:
        try:
            out.add(int(node["user_id"]))
        except (KeyError, TypeError, ValueError):
            continue
    return sorted(out)


def _require_user(uid, user_ids, edges_by_user, version):
    """按契约 §2.2 判定用户：不在册 → USER_NOT_FOUND；在册但无训练期评分 → USER_NOT_IN_GRAPH。"""
    if uid not in user_ids:
        raise KGError("USER_NOT_FOUND", "用户编号 %s 不在 users.dat 中" % uid,
                      suggested_action="用 users.dat 中存在的用户编号重试",
                      user_id=str(uid))
    edges = edges_by_user.get(uid) or []
    if not edges:
        raise KGError("USER_NOT_IN_GRAPH", "用户 %s 在训练期没有评分记录" % uid,
                      suggested_action="换一位训练期有评分的用户，或等图谱包含该用户的评分后再试",
                      user_id=str(uid), kg_version=version)
    return edges


def _high_threshold(manifest):
    """从清单的投影参数里取高分阈值；三份投影依次找，找不到用缺省 4。"""
    projections = manifest.get("projections") or {}
    for name in (spec.PROJECTION_UM, spec.PROJECTION_MM, spec.PROJECTION_UMG):
        params = (projections.get(name) or {}).get("params") or {}
        value = params.get("high_rating_threshold")
        if isinstance(value, (int, np.integer)) and not isinstance(value, bool):
            return int(value)
    return HIGH_RATING_DEFAULT


def _is_high(edge, threshold):
    """高分判定以边上的 `is_high` 为准（契约 §2.3：转移层按这个字段取高分边）。"""
    if "is_high" in edge:
        return bool(int(edge.get("is_high") or 0))
    return int(edge.get("rating") or 0) >= threshold


def _edge_weight(edge, threshold):
    """`w(r)=max(0, r-threshold+1)`；边上带 `weight` 时以边为准。"""
    value = edge.get("weight")
    if value is not None:
        return float(value)
    return float(max(0, int(edge.get("rating") or 0) - threshold + 1))


def _epoch(iso_text):
    if not iso_text:
        return None
    text = str(iso_text).strip().replace("Z", "+00:00")
    try:
        return int(datetime.datetime.fromisoformat(text).timestamp())
    except (TypeError, ValueError):
        return None


def _iso_after(iso_text, seconds):
    moment = _epoch(iso_text)
    if moment is None:
        return None
    shifted = datetime.datetime.fromtimestamp(moment + seconds, datetime.timezone.utc)
    return shifted.strftime("%Y-%m-%dT%H:%M:%SZ")


def _time_boundaries(manifest):
    tb = manifest.get("time_boundaries") or {}
    return {"T1": tb.get("T1") or spec.T1_ISO, "T2": tb.get("T2") or spec.T2_ISO}


# ---------------------------------------------------------------------------
# 内容推荐的切词与文档
# ---------------------------------------------------------------------------

def _title_tokens(title):
    """按 `content_tokenizer_v1` 切标题：小写 → 去括号年份 → 标点/连字符分隔 → 去停用词。"""
    rules = content_tokenizer_v1
    text = str(title or "")
    if rules["lowercase"]:
        text = text.lower()
    text = re.sub(rules["year_pattern"], " ", text)
    stopwords = set(rules["stopwords"])
    tokens = []
    for part in re.split(rules["separator_pattern"], text):
        if len(part) < rules["min_length"]:
            continue
        if part in stopwords:
            continue
        tokens.append(part)
    return tokens


def _document_tokens(movie):
    """一部电影的文档词：类型词（节点顺序）在前，标题词在后，两套前缀分开。"""
    namespace = content_tokenizer_v1["namespace"]
    tokens = []
    for genre in movie.get("genres") or []:
        name = str(genre).strip()
        if name:
            tokens.append(namespace["genre"] + name)
    for word in _title_tokens(movie.get("title")):
        tokens.append(namespace["title"] + word)
    return tokens


def _build_documents(movie_table, movie_ids):
    """建全部训练期电影的 TF-IDF 文档矩阵（稀疏），返回词表、idf、矩阵与文档长度。"""
    tokens_by_movie = [_document_tokens(movie_table[mid]) for mid in movie_ids]
    vocabulary = set()
    for tokens in tokens_by_movie:
        vocabulary.update(tokens)
    terms = sorted(vocabulary)
    index = {term: position for position, term in enumerate(terms)}
    size = float(len(movie_ids))
    df = np.zeros(len(terms), dtype=float)
    for tokens in tokens_by_movie:
        for position in {index[token] for token in tokens}:
            df[position] += 1.0
    if size > 0 and len(terms) > 0:
        idf = np.log(size / df)
    else:
        idf = np.zeros(len(terms), dtype=float)
    rows, cols, values = [], [], []
    for row, tokens in enumerate(tokens_by_movie):
        if not tokens:
            continue
        counts = {}
        for token in tokens:
            counts[token] = counts.get(token, 0) + 1
        max_f = float(max(counts.values()))
        for token, count in counts.items():
            weight = (count / max_f) * idf[index[token]]
            if weight > 0.0:
                rows.append(row)
                cols.append(index[token])
                values.append(weight)
    matrix = sparse.csr_matrix((values, (rows, cols)),
                               shape=(len(movie_ids), len(terms)))
    norms = np.sqrt(np.asarray(matrix.multiply(matrix).sum(axis=1),
                               dtype=float).ravel())
    return {"terms": terms, "index": index, "idf": idf, "df": df,
            "matrix": matrix, "norms": norms, "size": size}


def _profile_vector(high_edges, docs, movie_index, threshold):
    """用户画像：高评分电影文档按边权加权求和后按 L2 归一化（契约 §4.4）。"""
    rows, weights = [], []
    for edge in high_edges:
        mid = _node_number(edge.get("dst"))
        if mid is None or mid not in movie_index:
            continue
        rows.append(movie_index[mid])
        weights.append(_edge_weight(edge, threshold))
    if rows and float(sum(weights)) > 0.0:
        profile = np.asarray(docs["matrix"][rows].transpose().dot(np.asarray(weights)),
                             dtype=float).ravel()
    else:
        profile = np.zeros(len(docs["terms"]), dtype=float)
    norm = float(np.linalg.norm(profile))
    if norm > 0.0:
        profile = profile / norm
    return profile, len(rows)


def _profile_block(profile, docs, source_movie_count):
    terms = []
    for position in np.nonzero(profile)[0]:
        terms.append({"term": docs["terms"][int(position)],
                      "weight": ids.r6(profile[int(position)])})
    terms.sort(key=lambda item: (-item["weight"], item["term"]))
    return {"source_movie_count": source_movie_count, "terms": terms[:10]}


def _belongs_weights(belongs_edges):
    """{(电影编号, 类型名): 边权}；用于路径里 `belongs` 边的权重。"""
    out = {}
    for edge in belongs_edges:
        mid = _node_number(edge.get("src"))
        genre = str(edge.get("dst") or "").split(":", 1)[-1]
        if mid is None or not genre:
            continue
        out[(mid, genre)] = float(edge.get("weight") or 0.0)
    return out


def _clean_number(value):
    """路径边权：整数原样给整数，其余保留六位小数（与契约示例 `weight: 2` 一致）。"""
    number = float(value)
    if abs(number - round(number)) < 1e-9:
        return int(round(number))
    return ids.r6(number)


def _content_path(uid, source_movie, target_movie, genre, user_edge,
                  belongs, threshold):
    """生成一条 `u → m_i → g ← m_j` 的内容路径（契约 §4.4）。"""
    source_id = source_movie["movie_id"]
    target_id = target_movie["movie_id"]
    source_genres = source_movie.get("genres") or []
    source_default = 1.0 / len(source_genres) if source_genres else 0.0
    target_genres = target_movie.get("genres") or []
    target_default = 1.0 / len(target_genres) if target_genres else 0.0
    nodes = [
        {"node_id": spec.node_id("user", uid), "entity_type": "user",
         "entity_id": str(uid), "label": "用户 %d" % uid},
        {"node_id": spec.node_id("movie", source_id), "entity_type": "movie",
         "entity_id": str(source_id), "label": source_movie.get("title") or ""},
        {"node_id": spec.node_id("genre", genre), "entity_type": "genre",
         "entity_id": genre, "label": genre},
        {"node_id": spec.node_id("movie", target_id), "entity_type": "movie",
         "entity_id": str(target_id), "label": target_movie.get("title") or ""},
    ]
    edges = [
        {"type": "rated", "source_node": spec.node_id("user", uid),
         "target_node": spec.node_id("movie", source_id),
         "weight": _clean_number(_edge_weight(user_edge, threshold)),
         "rating": int(user_edge.get("rating") or 0),
         "ts": int(user_edge.get("ts") or 0), "derived": False},
        {"type": "belongs", "source_node": spec.node_id("movie", source_id),
         "target_node": spec.node_id("genre", genre),
         "weight": _clean_number(belongs.get((source_id, genre), source_default)),
         "rating": None, "ts": None, "derived": False},
        {"type": "belongs", "source_node": spec.node_id("movie", target_id),
         "target_node": spec.node_id("genre", genre),
         "weight": _clean_number(belongs.get((target_id, genre), target_default)),
         "rating": None, "ts": None, "derived": False},
    ]
    return {
        "path_id": "content:%s:%s:%s" % (target_id, source_id, genre),
        "path_type": "content_genre",
        "nodes": nodes,
        "edges": edges,
        "note": "用户给来源电影打过高分，两部电影同属 %s" % genre,
    }


def _shared_genre(source_genres, target_genres, term_index, idf):
    """共享类型里 `idf(genre:g)` 最大的一个；并列时按类型名升序，保证可复现。"""
    best = None
    for genre in set(source_genres) & set(target_genres):
        term = content_tokenizer_v1["namespace"]["genre"] + str(genre)
        position = term_index.get(term)
        weight = float(idf[position]) if position is not None else 0.0
        key = (-weight, str(genre))
        if best is None or key < best[0]:
            best = (key, str(genre))
    return best[1] if best else None


# ---------------------------------------------------------------------------
# 协同过滤的偏置、相似度与预测
# ---------------------------------------------------------------------------

def _cf_arrays(rated, user_index, movie_index):
    """把评分边摊成三个等长数组（用户下标、电影下标、评分），跳过端点缺失的边。"""
    users, items, values = [], [], []
    for edge in rated:
        uid = _node_number(edge.get("src"))
        mid = _node_number(edge.get("dst"))
        if uid is None or mid is None:
            continue
        if uid not in user_index or mid not in movie_index:
            continue
        users.append(user_index[uid])
        items.append(movie_index[mid])
        values.append(float(edge.get("rating") or 0.0))
    return (np.asarray(users, dtype=np.int64), np.asarray(items, dtype=np.int64),
            np.asarray(values, dtype=float))


def _cf_biases(users, items, values, n_users, n_items):
    """按契约 §4.5 的顺序算 μ、b_u、b_i（先用户后电影，λ=10）。"""
    if values.size == 0:
        return 0.0, np.zeros(n_users), np.zeros(n_items)
    mu = float(values.mean())
    user_counts = np.bincount(users, minlength=n_users).astype(float)
    user_sums = np.bincount(users, weights=values, minlength=n_users)
    b_u = (user_sums - mu * user_counts) / (REGULARIZATION + user_counts)
    residual = values - mu - b_u[users]
    item_counts = np.bincount(items, minlength=n_items).astype(float)
    item_sums = np.bincount(items, weights=residual, minlength=n_items)
    b_i = item_sums / (REGULARIZATION + item_counts)
    return mu, b_u, b_i


def _cf_similarities(target, target_deviations, rated_mask, deviations,
                     indicator, deviations_sq, min_common):
    """目标用户与全部用户的中心化余弦（契约 §4.5），返回 (相似度, 共同评分数)。"""
    numerator = deviations.dot(target_deviations)
    left = indicator.dot(target_deviations ** 2)
    right = deviations_sq.dot(rated_mask)
    common = indicator.dot(rated_mask)
    denominator = np.sqrt(left * right)
    similarity = np.zeros(numerator.shape, dtype=float)
    usable = (denominator > 0.0) & (common >= float(min_common))
    similarity[usable] = numerator[usable] / denominator[usable]
    similarity[target] = 0.0
    return similarity, common.astype(np.int64)


def _cf_neighbors(similarity, user_ids, neighbor_k):
    """按 |s| 降序取前 neighbor_k 个非零邻居；并列时用户编号升序。"""
    candidates = [position for position in range(len(similarity))
                  if abs(similarity[position]) > 0.0]
    ordered = sorted(candidates, key=lambda position: (-abs(similarity[position]),
                                                       user_ids[position]))
    return ordered[:neighbor_k]


def _cf_path(uid, neighbor_id, common_movie, target_movie, user_common_edge,
             neighbor_common_edge, neighbor_target_edge, threshold):
    """生成一条 `u → m_i ← u_v → m_j` 的协同过滤路径（契约 §4.4/§4.5）。"""
    target_id = target_movie["movie_id"]
    common_id = common_movie["movie_id"]
    nodes = [
        {"node_id": spec.node_id("user", uid), "entity_type": "user",
         "entity_id": str(uid), "label": "用户 %d" % uid},
        {"node_id": spec.node_id("movie", common_id), "entity_type": "movie",
         "entity_id": str(common_id), "label": common_movie.get("title") or ""},
        {"node_id": spec.node_id("user", neighbor_id), "entity_type": "user",
         "entity_id": str(neighbor_id), "label": "用户 %d" % neighbor_id},
        {"node_id": spec.node_id("movie", target_id), "entity_type": "movie",
         "entity_id": str(target_id), "label": target_movie.get("title") or ""},
    ]
    edges = [
        {"type": "rated", "source_node": spec.node_id("user", uid),
         "target_node": spec.node_id("movie", common_id),
         "weight": _clean_number(_edge_weight(user_common_edge, threshold)),
         "rating": int(user_common_edge.get("rating") or 0),
         "ts": int(user_common_edge.get("ts") or 0), "derived": False},
        {"type": "rated", "source_node": spec.node_id("user", neighbor_id),
         "target_node": spec.node_id("movie", common_id),
         "weight": _clean_number(_edge_weight(neighbor_common_edge, threshold)),
         "rating": int(neighbor_common_edge.get("rating") or 0),
         "ts": int(neighbor_common_edge.get("ts") or 0), "derived": False},
        {"type": "rated", "source_node": spec.node_id("user", neighbor_id),
         "target_node": spec.node_id("movie", target_id),
         "weight": _clean_number(_edge_weight(neighbor_target_edge, threshold)),
         "rating": int(neighbor_target_edge.get("rating") or 0),
         "ts": int(neighbor_target_edge.get("ts") or 0), "derived": False},
    ]
    return {
        "path_id": "user_cf:%s:%s:%s" % (target_id, neighbor_id, common_id),
        "path_type": "user_cf",
        "nodes": nodes,
        "edges": edges,
        "note": "用户 %d 与邻居 %d 都给来源电影打过高分，邻居给候选电影打 %d 分"
                % (uid, neighbor_id, int(neighbor_target_edge.get("rating") or 0)),
    }


def _ratings_for_users(rated, user_ids, user_index):
    """只给需要的用户建 `{电影: 边}` 索引（目标用户与邻居），避免为全部评分建大字典。

    真实数据有 97 万条评分边，给每条边建一份 `(用户,电影) → 边` 的字典会多占上百 MB；
    证据只需要目标用户与至多 `neighbor_k` 个邻居的评分，因此先筛人再建表。
    """
    needed = {value for value in user_ids if value in user_index}
    by_user = {}
    for edge in rated:
        uid = _node_number(edge.get("src"))
        mid = _node_number(edge.get("dst"))
        if uid is None or mid is None or uid not in needed:
            continue
        by_user.setdefault(uid, {})[mid] = edge
    return by_user


def _best_common_movie(uid, neighbor_id, by_user):
    """两人都评过的电影里 `min(r_ui, r_vi)` 最大的一部；并列按编号升序。"""
    left = by_user.get(uid) or {}
    right = by_user.get(neighbor_id) or {}
    shared = set(left) & set(right)
    if not shared:
        return None
    best = None
    for mid in shared:
        key = (-min(int(left[mid].get("rating") or 0),
                    int(right[mid].get("rating") or 0)), mid)
        if best is None or key < best[0]:
            best = (key, mid)
    return best[1]


# ---------------------------------------------------------------------------
# 指标与评价
# ---------------------------------------------------------------------------

def _genre_entropy(items):
    """Top-N 类型分布归一化熵：`H=-Σ p_g·ln p_g / ln(18)`（契约 §9）。"""
    counts = {}
    for item in items:
        for genre in item.get("genres") or []:
            counts[genre] = counts.get(genre, 0) + 1
    total = sum(counts.values())
    if total <= 0:
        return 0.0
    entropy = -sum((count / total) * math.log(count / total)
                   for count in counts.values() if count > 0)
    value = ids.r4(entropy / math.log(GENRE_COUNT))
    return 0.0 if value == 0 else value


def _novelty_bits(items, movie_counts, total_ratings):
    """`mean(-log2(popularity_i))`，`popularity_i=train_rating_count_i/训练期评分数`。"""
    if not items or total_ratings <= 0:
        return 0.0
    bits = []
    for item in items:
        count = movie_counts.get(int(item["movie_id"]), 0)
        if count <= 0:
            continue
        bits.append(-math.log2(count / float(total_ratings)))
    if not bits:
        return 0.0
    return ids.r4(sum(bits) / len(bits))


def _movie_rating_counts(rated):
    counts = {}
    for edge in rated:
        mid = _node_number(edge.get("dst"))
        if mid is None:
            continue
        counts[mid] = counts.get(mid, 0) + 1
    return counts


def _read_validation_ratings(repo_root, data_version, uid):
    """读本机缓存的发布区评分表里该用户的行；返回 `(行列表, 是否可用)`。"""
    if not data_version:
        return [], False
    path = os.path.join(repo_root, PUBLISHED_CACHE_REL, str(data_version), RATINGS_TABLE)
    if not os.path.isfile(path):
        return [], False
    rows = []
    try:
        with io.open(path, "r", encoding="iso-8859-1", newline="") as handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                parts = line.split("::")
                if len(parts) < 4:
                    continue
                try:
                    user_id = int(parts[0])
                except ValueError:
                    continue
                if user_id != uid:
                    continue
                try:
                    rows.append((int(parts[1]), int(parts[2]), int(parts[3])))
                except ValueError:
                    continue
    except OSError:
        return [], False
    return rows, True


def _evaluation(repo_root, manifest, uid, training_ids, rated_ids, excluded,
                ranked_ids, k):
    """按契约 §9 在验证期高分事件上算 recall/NDCG/MRR。"""
    boundaries = _time_boundaries(manifest)
    t1 = _epoch(boundaries["T1"])
    t2 = _epoch(boundaries["T2"])
    window_start = _iso_after(boundaries["T1"], 1) or EVAL_WINDOW_FALLBACK["start"]
    window = {"start": window_start, "end": boundaries["T2"]}

    training_set = set(int(mid) for mid in training_ids)
    rated_set = set(int(mid) for mid in rated_ids)
    excluded_set = set(int(mid) for mid in excluded)
    candidate_set = (training_set - rated_set) - excluded_set
    rows, table_available = _read_validation_ratings(
        repo_root, manifest.get("data_version"), uid)

    events = []
    excluded_events = 0
    for movie_id, rating, ts in rows:
        if rating < spec.EVAL_POSITIVE_RATING:
            continue
        if t1 is not None and ts <= t1:
            continue
        if t2 is not None and ts > t2:
            continue
        if movie_id in candidate_set:
            events.append(movie_id)
        elif movie_id in excluded_set and movie_id in training_set \
                and movie_id not in rated_set:
            excluded_events += 1

    event_set = set(events)
    hit_ranks = [rank for rank, movie_id in enumerate(ranked_ids, start=1)
                 if int(movie_id) in event_set]

    if not events:
        if table_available:
            note = "验证期高分事件数量为 0；指标按 null 返回"
        else:
            note = ("验证期评分表不可用（本机没有 %s/%s 的发布区缓存），事件数量按 0 记录；"
                    "指标按 null 返回" % (PUBLISHED_CACHE_REL, manifest.get("data_version")))
        return {"window": window, "k": k, "events": 0,
                "excluded_events": excluded_events,
                "recall_at_k": None, "ndcg_at_k": None, "mrr_at_k": None,
                "note": note}

    recall = len(hit_ranks) / float(len(events))
    dcg = sum(1.0 / math.log2(rank + 1) for rank in hit_ranks)
    ideal = sum(1.0 / math.log2(position + 1)
                for position in range(1, min(len(events), k) + 1))
    ndcg = (dcg / ideal) if ideal > 0 else 0.0
    mrr = (1.0 / hit_ranks[0]) if hit_ranks else 0.0
    return {
        "window": window, "k": k, "events": len(events),
        "excluded_events": excluded_events,
        "recall_at_k": ids.r4(recall),
        "ndcg_at_k": ids.r4(ndcg),
        "mrr_at_k": ids.r4(mrr),
        "note": "验证期高分事件 %d 条；指标按本次推荐顺序计算" % len(events),
    }


# ---------------------------------------------------------------------------
# 资源与落盘
# ---------------------------------------------------------------------------

def _peak_memory_mb():
    """进程峰值内存（MB）；当前平台取不到时返回 None。"""
    if _resource is None:
        return None
    try:
        value = float(_resource.getrusage(_resource.RUSAGE_SELF).ru_maxrss)
    except (AttributeError, ValueError, OSError):     # pragma: no cover - 平台差异
        return None
    if value <= 0:
        return None
    if sys.platform == "darwin":
        value = value / float(1024 * 1024)
    else:
        value = value / 1024.0
    return ids.r1(value)


def _resource_block(started):
    seconds = ids.r4(time.time() - started)
    peak = _peak_memory_mb()
    if peak is None:
        note = ("耗时按本次真实测量；当前平台取不到进程峰值内存"
                "（无 resource 模块或该字段），内存未给值")
    else:
        note = "耗时与内存均为本次真实测量；内存为进程峰值（resource.ru_maxrss）"
    return {"run_seconds": seconds, "peak_memory_mb": peak, "resource_note": note}


def _iso_now():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _ranking_csv(items):
    """`ranking.csv`：至少含 rank、movie_id、title、score（契约 §6）。"""
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(["rank", "movie_id", "title", "score"])
    for item in items:
        writer.writerow([item["rank"], item["movie_id"], item["title"],
                         "%.6f" % item["score"]])
    return buffer.getvalue()


def _finish(repo_root, algorithm, version, manifest, uid, params, body, items,
            metrics, evaluation, started):
    """组装结果板块、写结果目录、登记索引，返回服务层可直接合进信封的字典。"""
    algorithm_version = spec.ALGORITHM_VERSION[algorithm]
    projection_version = spec.PROJECTION_FOR_ALGORITHM[algorithm]
    result_id = ids.new_result_id(algorithm)
    block = {
        "result_id": result_id,
        "user_id": str(uid),
        "algorithm": algorithm,
        "algorithm_version": algorithm_version,
        "kg_version": version,
        "projection_version": projection_version,
        "data_version": manifest.get("data_version"),
        "items": items,
        "recommended_count": len(items),
        "metrics": metrics,
        "resource": _resource_block(started),
        "evaluation": evaluation,
        "params": params,
        "params_hash": ids.params_hash(version, projection_version, algorithm,
                                       algorithm_version, params),
    }
    block.update(body)
    boundaries = _time_boundaries(manifest)
    payload = {
        "task_type": "recommendation",
        "status": "succeeded",
        "result_id": result_id,
        "kg_version": version,
        "data_version": manifest.get("data_version"),
        "time_boundaries": boundaries,
        "params": params,
        "recommendation": block,
    }
    entries = artifacts.write_result(repo_root, result_id, payload,
                                     {spec.RANKING_CSV: _ranking_csv(items)})
    ki.append_result(repo_root, {
        "result_id": result_id,
        "task_type": "recommendation",
        "kg_version": version,
        "data_version": manifest.get("data_version"),
        "algorithm": algorithm,
        "algorithm_version": algorithm_version,
        "params_hash": block["params_hash"],
        "status": "succeeded",
        "created_at": _iso_now(),
    })
    return {
        "task_type": "recommendation",
        "status": "succeeded",
        "recommendation": block,
        "artifacts": entries,
        "result_id": result_id,
        "kg_version": version,
        "data_version": manifest.get("data_version"),
        "params": params,
        "time_boundaries": boundaries,
    }


# ---------------------------------------------------------------------------
# 内容推荐
# ---------------------------------------------------------------------------

def content_tfidf(repo_root, user_id, top_n=DEFAULT_TOP_N,
                  exclude_movie_ids=None, kg_version=None):
    """按电影内容（类型词 + 标题词）的 TF-IDF 余弦做推荐（契约 §4.4）。"""
    started = time.time()
    top_n = DEFAULT_TOP_N if top_n is None else top_n
    top_n = _check_int("top_n", top_n, *TOP_N_RANGE)
    uid = _parse_user_id(user_id)
    excluded = _parse_exclude(exclude_movie_ids)

    version, manifest, users, movies, rated = _load_graph(repo_root, kg_version)
    edges_by_user = _edges_by_user(rated)
    user_edges = _require_user(uid, _user_ids(users), edges_by_user, version)
    threshold = _high_threshold(manifest)

    high_edges = [edge for edge in user_edges if _is_high(edge, threshold)]
    if len(high_edges) < MIN_HISTORY:
        raise KGError(
            "USER_HISTORY_INSUFFICIENT",
            "用户训练期高分电影数为 %d，低于内容推荐下限 %d" % (len(high_edges), MIN_HISTORY),
            suggested_action="改用训练期记录更充分的用户，或改用 User-User 协同过滤",
            metric="high_rating_count", required=MIN_HISTORY, actual=len(high_edges))

    movie_table = _movie_table(movies)
    movie_ids = sorted(movie_table)
    movie_index = {mid: position for position, mid in enumerate(movie_ids)}
    rated_ids = {_node_number(edge.get("dst")) for edge in user_edges}
    excluded_set = set(excluded)
    candidate_ids = [mid for mid in movie_ids
                     if mid not in rated_ids and mid not in excluded_set]
    if not candidate_ids:
        raise KGError("NO_VALID_CONNECTION",
                      "候选集为空：该用户已评过全部训练期电影，或排除项移除了全部候选",
                      suggested_action="放宽排除项，或换一位训练期记录更少的用户",
                      candidate_count=0, neighbor_count=0)

    docs = _build_documents(movie_table, movie_ids)
    profile, source_movie_count = _profile_vector(high_edges, docs, movie_index,
                                                  threshold)
    profile_block = _profile_block(profile, docs, source_movie_count)

    candidate_rows = [movie_index[mid] for mid in candidate_ids]
    candidate_docs = docs["matrix"][candidate_rows]
    dots = np.asarray(candidate_docs.dot(profile), dtype=float).ravel()
    lengths = docs["norms"][candidate_rows]
    scores = np.zeros(len(candidate_rows), dtype=float)
    positive = lengths > 0.0
    scores[positive] = dots[positive] / lengths[positive]

    order = sorted(range(len(candidate_ids)),
                   key=lambda position: (-ids.r6(scores[position]),
                                         candidate_ids[position]))[:top_n]

    belongs = _belongs_weights(store.read_edges(repo_root, version, "belongs"))
    rating_by_movie = {_node_number(edge.get("dst")): edge for edge in user_edges}

    items = []
    for rank, position in enumerate(order, start=1):
        mid = candidate_ids[position]
        movie = movie_table[mid]
        row = candidate_docs.getrow(position)
        items.append({
            "rank": rank,
            "movie_id": str(mid),
            "title": movie.get("title") or "",
            "genres": list(movie.get("genres") or []),
            "score": ids.r6(scores[position]),
            "score_type": "tfidf_cosine",
            "evidence": _content_evidence(
                uid, mid, movie, row, profile, docs, high_edges, movie_table,
                movie_index, belongs, rating_by_movie, threshold),
        })

    movie_counts = _movie_rating_counts(rated)
    metrics = {
        "candidate_count": len(candidate_ids),
        "genre_entropy": _genre_entropy(items),
        "novelty_bits": _novelty_bits(items, movie_counts, len(rated)),
        "mean_score": ids.r6(sum(item["score"] for item in items) / len(items)),
    }
    evaluation = _evaluation(repo_root, manifest, uid, movie_ids, rated_ids,
                             excluded, [item["movie_id"] for item in items], top_n)
    params = {"top_n": top_n, "exclude_movie_ids": [str(mid) for mid in excluded],
              "kg_version": version}
    return _finish(repo_root, ALGORITHM_CONTENT, version, manifest, uid, params,
                   {"profile": profile_block}, items, metrics, evaluation, started)


def _content_evidence(uid, mid, movie, row, profile, docs, high_edges,
                      movie_table, movie_index, belongs, rating_by_movie,
                      threshold):
    """一部候选电影的共享词、来源电影与路径（契约 §4.4）。"""
    term_index = docs["index"]
    idf = docs["idf"]

    # 共享词：按 p_u(t)·v_j(t) 降序取前 3
    shared = []
    for position, value in zip(row.indices, row.data):
        user_weight = float(profile[int(position)])
        if user_weight <= 0.0 or value <= 0.0:
            continue
        shared.append({"term": docs["terms"][int(position)],
                       "user_weight": ids.r6(user_weight),
                       "item_weight": ids.r6(value),
                       "product": user_weight * float(value)})
    shared.sort(key=lambda item: (-item["product"], item["term"]))
    shared_terms = [{"term": item["term"], "user_weight": item["user_weight"],
                     "item_weight": item["item_weight"]} for item in shared[:3]]

    # 来源电影：按 w(r_ui)·cosine(v_i, v_j) 降序，只保留真有共同词的
    sources = []
    source_rows, source_edges = [], []
    for edge in high_edges:
        source_id = _node_number(edge.get("dst"))
        if source_id is None or source_id not in movie_index:
            continue
        source_rows.append(movie_index[source_id])
        source_edges.append((source_id, edge))
    target_norm = float(docs["norms"][movie_index[mid]])
    if source_rows and target_norm > 0.0:
        target_dense = row.toarray().ravel()
        cosines = np.asarray(docs["matrix"][source_rows].dot(target_dense),
                             dtype=float).ravel()
        denominator = docs["norms"][source_rows] * target_norm
        for position, (source_id, edge) in enumerate(source_edges):
            value = float(denominator[position])
            if value <= 0.0:
                continue
            cosine = float(cosines[position]) / value
            if cosine <= 0.0:
                continue
            sources.append({"movie_id": str(source_id),
                            "source_id": source_id,
                            "rating": int(edge.get("rating") or 0),
                            "contribution": ids.r6(cosine),
                            "weighted": _edge_weight(edge, threshold) * cosine})
    sources.sort(key=lambda item: (-item["weighted"], item["source_id"]))
    source_movies = [{"movie_id": item["movie_id"], "rating": item["rating"],
                      "contribution": item["contribution"]}
                     for item in sources[:3]]

    # 路径：来源电影前 3 部，每部取共享类型里 idf 最大的一个
    paths = []
    for item in sources[:3]:
        source_movie = movie_table[item["source_id"]]
        genre = _shared_genre(source_movie.get("genres") or [],
                              movie.get("genres") or [], term_index, idf)
        if not genre:
            continue
        path = _content_path(uid, source_movie, movie, genre,
                             rating_by_movie[item["source_id"]], belongs, threshold)
        path["contribution"] = ids.r6(item["weighted"])
        paths.append(path)
    return {"shared_terms": shared_terms, "source_movies": source_movies,
            "paths": paths}


# ---------------------------------------------------------------------------
# 协同过滤推荐
# ---------------------------------------------------------------------------

def user_cf(repo_root, user_id, top_n=DEFAULT_TOP_N, neighbor_k=DEFAULT_NEIGHBOR_K,
            min_common=DEFAULT_MIN_COMMON, exclude_movie_ids=None, kg_version=None):
    """按用户口味相似度做 User-User 协同过滤（契约 §4.5）。"""
    started = time.time()
    top_n = DEFAULT_TOP_N if top_n is None else top_n
    neighbor_k = DEFAULT_NEIGHBOR_K if neighbor_k is None else neighbor_k
    min_common = DEFAULT_MIN_COMMON if min_common is None else min_common
    top_n = _check_int("top_n", top_n, *TOP_N_RANGE)
    neighbor_k = _check_int("neighbor_k", neighbor_k, *NEIGHBOR_K_RANGE)
    min_common = _check_int("min_common", min_common, *MIN_COMMON_RANGE)
    uid = _parse_user_id(user_id)
    excluded = _parse_exclude(exclude_movie_ids)

    version, manifest, users, movies, rated = _load_graph(repo_root, kg_version)
    edges_by_user = _edges_by_user(rated)
    user_edges = _require_user(uid, _user_ids(users), edges_by_user, version)
    if len(user_edges) < MIN_HISTORY:
        raise KGError(
            "USER_HISTORY_INSUFFICIENT",
            "用户训练期评分记录数为 %d，低于协同过滤下限 %d" % (len(user_edges), MIN_HISTORY),
            suggested_action="改用训练期记录更充分的用户，或改用内容推荐",
            metric="rating_count", required=MIN_HISTORY, actual=len(user_edges))

    threshold = _high_threshold(manifest)
    movie_table = _movie_table(movies)
    movie_ids = sorted(movie_table)
    user_ids = _user_ids(users)
    user_index = {value: position for position, value in enumerate(user_ids)}
    movie_index = {mid: position for position, mid in enumerate(movie_ids)}
    target = user_index[uid]

    user_pos, item_pos, values = _cf_arrays(rated, user_index, movie_index)
    mu, b_u, b_i = _cf_biases(user_pos, item_pos, values, len(user_ids), len(movie_ids))
    deviations = (values - mu - b_u[user_pos] - b_i[item_pos]).astype(float)
    deviations_matrix = sparse.csr_matrix(
        (deviations, (user_pos, item_pos)), shape=(len(user_ids), len(movie_ids)))
    indicator = sparse.csr_matrix(
        (np.ones_like(deviations), (user_pos, item_pos)),
        shape=(len(user_ids), len(movie_ids)))
    deviations_sq = deviations_matrix.multiply(deviations_matrix)

    target_deviations = np.zeros(len(movie_ids), dtype=float)
    rated_mask = np.zeros(len(movie_ids), dtype=float)
    for edge in user_edges:
        mid = _node_number(edge.get("dst"))
        if mid is None or mid not in movie_index:
            continue
        position = movie_index[mid]
        target_deviations[position] = (float(edge.get("rating") or 0.0) - mu
                                       - b_u[target] - b_i[position])
        rated_mask[position] = 1.0

    similarity, common = _cf_similarities(target, target_deviations, rated_mask,
                                          deviations_matrix, indicator,
                                          deviations_sq, min_common)
    neighbors = _cf_neighbors(similarity, user_ids, neighbor_k)

    rated_ids = {_node_number(edge.get("dst")) for edge in user_edges}
    excluded_set = set(excluded)
    candidate_ids = [mid for mid in movie_ids
                     if mid not in rated_ids and mid not in excluded_set]
    if not candidate_ids:
        raise KGError("NO_VALID_CONNECTION",
                      "候选集为空：该用户已评过全部训练期电影，或排除项移除了全部候选",
                      suggested_action="放宽排除项，或换一位训练期记录更少的用户",
                      candidate_count=0, neighbor_count=len(neighbors))
    if not neighbors:
        raise KGError("NO_VALID_CONNECTION",
                      "与全部用户的共同评分都不足 %d 条，找不到可用邻居" % min_common,
                      suggested_action="调小 min_common，或换一位训练期记录更充分的用户",
                      candidate_count=len(candidate_ids), neighbor_count=0)

    neighbor_sims = similarity[neighbors]
    neighbor_deviations = deviations_matrix[neighbors]
    numerator = np.asarray(neighbor_deviations.transpose().dot(neighbor_sims),
                           dtype=float).ravel()
    denominator = np.asarray(indicator[neighbors].transpose().dot(np.abs(neighbor_sims)),
                             dtype=float).ravel()

    candidate_rows = [movie_index[mid] for mid in candidate_ids]
    counts = denominator[candidate_rows]
    usable = counts > 0.0
    if not bool(usable.any()):
        raise KGError("NO_VALID_CONNECTION",
                      "候选电影的邻居评分集合都为空，无法给出预测评分",
                      suggested_action="调大 neighbor_k，或换一位训练期记录更丰富的用户",
                      candidate_count=len(candidate_ids), neighbor_count=len(neighbors))

    baseline = mu + b_u[target] + b_i[candidate_rows]
    raw = baseline.copy()
    raw[usable] = baseline[usable] + numerator[candidate_rows][usable] / counts[usable]
    low, high = CLIP_RANGE
    clipped = usable & ((raw < low) | (raw > high))
    clipped_count = int(np.count_nonzero(clipped))
    predicted = np.clip(raw, low, high)

    ordered = sorted((position for position in range(len(candidate_ids))
                      if usable[position]),
                     key=lambda position: (-ids.r6(predicted[position]),
                                           candidate_ids[position]))[:top_n]

    evidence_users = {uid} | {user_ids[position] for position in neighbors}
    by_user = _ratings_for_users(rated, evidence_users, user_index)
    neighbors_block = [{
        "user_id": str(user_ids[position]),
        "similarity": ids.r6(similarity[position]),
        "common_items": int(common[position]),
    } for position in sorted(neighbors,
                             key=lambda value: (-abs(similarity[value]),
                                                user_ids[value]))[:20]]

    items = []
    for rank, position in enumerate(ordered, start=1):
        mid = candidate_ids[position]
        movie = movie_table[mid]
        predicted_value = ids.r6(predicted[position])
        baseline_value = ids.r6(baseline[position])
        items.append({
            "rank": rank,
            "movie_id": str(mid),
            "title": movie.get("title") or "",
            "genres": list(movie.get("genres") or []),
            "predicted_rating": predicted_value,
            "score": predicted_value,
            "score_type": "predicted_rating",
            "baseline": baseline_value,
            "neighbor_contribution": ids.r6(predicted_value - baseline_value),
            "evidence": _cf_evidence(
                uid, mid, movie, neighbors, similarity, common, user_ids,
                movie_index, by_user, movie_table, mu, b_u, b_i, threshold),
        })

    movie_counts = _movie_rating_counts(rated)
    metrics = {
        "candidate_count": len(candidate_ids),
        "genre_entropy": _genre_entropy(items),
        "novelty_bits": _novelty_bits(items, movie_counts, len(rated)),
        "mean_score": ids.r6(sum(item["predicted_rating"] for item in items)
                             / len(items)),
        "clipped_count": clipped_count,
    }
    evaluation = _evaluation(repo_root, manifest, uid, movie_ids, rated_ids,
                             excluded, [item["movie_id"] for item in items], top_n)
    params = {"top_n": top_n, "neighbor_k": neighbor_k, "min_common": min_common,
              "exclude_movie_ids": [str(mid) for mid in excluded],
              "kg_version": version}
    return _finish(repo_root, ALGORITHM_USER_CF, version, manifest, uid, params,
                   {"neighbors": neighbors_block}, items, metrics, evaluation,
                   started)


def _cf_evidence(uid, mid, movie, neighbors, similarity, common, user_ids,
                 movie_index, by_user, movie_table, mu, b_u, b_i, threshold):
    """一部候选电影的证据：相似邻居、共同评分数与路径（契约 §4.4/§4.5）。"""
    column = movie_index[mid]
    rows = []
    for position in neighbors:
        neighbor_id = user_ids[position]
        edge = (by_user.get(neighbor_id) or {}).get(mid)
        if edge is None:
            continue
        deviation = (float(edge.get("rating") or 0.0) - mu
                     - b_u[position] - b_i[column])
        rows.append({"user_id": neighbor_id, "position": position,
                     "similarity": float(similarity[position]),
                     "rating": int(edge.get("rating") or 0),
                     "deviation": deviation,
                     "weighted": abs(float(similarity[position])) * abs(deviation)})

    # evidence.neighbors 按 |s| 降序取前 3（契约 §4.4 末段）
    by_similarity = sorted(rows, key=lambda item: (-abs(item["similarity"]),
                                                   item["user_id"]))
    evidence_neighbors = [{"user_id": str(item["user_id"]),
                           "similarity": ids.r6(item["similarity"]),
                           "rating": item["rating"]} for item in by_similarity[:3]]
    common_items = int(common[by_similarity[0]["position"]]) if by_similarity else 0

    # 路径按 |s_uv|·|r_vi-b_vi| 降序取前 3
    paths = []
    for item in sorted(rows, key=lambda value: (-value["weighted"],
                                                value["user_id"]))[:3]:
        neighbor_id = item["user_id"]
        common_movie_id = _best_common_movie(uid, neighbor_id, by_user)
        if common_movie_id is None:
            continue
        common_movie = movie_table.get(common_movie_id)
        if common_movie is None:
            continue
        path = _cf_path(uid, neighbor_id, common_movie, movie,
                        by_user[uid][common_movie_id],
                        by_user[neighbor_id][common_movie_id],
                        by_user[neighbor_id][mid], threshold)
        path["contribution"] = ids.r6(item["weighted"])
        paths.append(path)
    return {"neighbors": evidence_neighbors, "common_items": common_items,
            "paths": paths}
