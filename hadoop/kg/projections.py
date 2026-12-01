# -*- coding: utf-8 -*-
"""kg/projections.py —— 三份图投影（契约 §3）。

  * ``proj-umg-v1``（链接分析）：用户、电影、类型三类节点上的有向转移矩阵。用户→电影按
    高分边权归一；电影→用户与电影→类型按 `relation_weight` 分配；类型→电影按成员数均分。
    悬空节点保留、出度为 0；`W(m)=0`、`G(m)=0` 的边界照契约处置。
  * ``proj-mm-v1``（图挖掘）：共同高分用户余弦相似度，每部电影保留前 `mm_top_k` 个邻居后
    **按对称并集**写入无向图；`effective_min_support=max(1, min_support)`，孤立节点保留。
  * ``proj-um-v1``（推荐）：逻辑视图，不落缓存，只在清单里登记。

两份缓存都用 `cache.write_matrix` 落盘，`extra` 写生效参数；返回的清单条目带
`node_count`、`edge_count` 与对缓存文件内容算的 `cache_sha256`（契约 §3.4）。
参数默认值取 `config/kg_params.v1.json`，未知键与越界值一律报 `USAGE`。
"""

import hashlib
import io
import json
import os

import numpy as np
from scipy import sparse

from . import cache, spec
from .errors import KGError

#: 投影参数的键与参考默认值；配置文件缺失时退回这一份。
DEFAULT_PARAMS = {
    "relation_weight": 0.7,
    "mm_top_k": 50,
    "mm_min_similarity": 0.01,
    "high_rating_threshold": 4,
    "min_support": 0,
}

#: 参数范围（闭区间），与契约 §2.1 一致。
PARAM_BOUNDS = {
    "relation_weight": (0.0, 1.0),
    "mm_top_k": (10, 200),
    "mm_min_similarity": (0.001, 1.0),
    "high_rating_threshold": (3, 5),
    "min_support": (0, 100),
}

#: 整数参数（其余按数值处理）。
INT_PARAMS = ("mm_top_k", "high_rating_threshold", "min_support")

#: 配置文件相对仓库根。
CONFIG_RELPATH = os.path.join("config", "kg_params.v1.json")


# ---------------------------------------------------------------------------
# 参数
# ---------------------------------------------------------------------------

def load_config(repo_root):
    """读 `config/kg_params.v1.json`，返回 (defaults, bounds)；文件缺失时给内置的一份。"""
    path = os.path.join(repo_root, CONFIG_RELPATH)
    if not os.path.isfile(path):
        return dict(DEFAULT_PARAMS), {key: tuple(value) for key, value in PARAM_BOUNDS.items()}
    try:
        with io.open(path, encoding="utf-8") as handle:
            payload = json.load(handle)
    except (ValueError, OSError):
        raise KGError("TASK_FAILED", "投影参数配置不是合法 JSON：%s" % CONFIG_RELPATH,
                      suggested_action="修复 config/kg_params.v1.json 后重新构图",
                      phase="load_data")
    defaults = dict(DEFAULT_PARAMS)
    defaults.update({key: value for key, value in (payload.get("defaults") or {}).items()
                     if key in DEFAULT_PARAMS})
    bounds = {key: tuple(value) for key, value in PARAM_BOUNDS.items()}
    for key, spec_value in (payload.get("bounds") or {}).items():
        if key not in bounds:
            continue
        low = spec_value.get("minimum", bounds[key][0])
        high = spec_value.get("maximum", bounds[key][1])
        bounds[key] = (float(low), float(high))
    return defaults, bounds


def _usage(param, values, message):
    raise KGError("USAGE", message,
                  suggested_action="按图谱参数配置取值：%s" % (values,),
                  param=param, values=values)


def _check_number(param, value, bounds, values):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        _usage(param, values, "%s 需要是数值，收到 %r" % (param, value))
    number = float(value)
    low, high = bounds
    if not low <= number <= high:
        _usage(param, values, "%s 取 %s，收到 %r" % (param, values, value))
    return number


def _check_int(param, value, bounds, values):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        _usage(param, values, "%s 需要是整数，收到 %r" % (param, value))
    if float(value) != float(int(value)):
        _usage(param, values, "%s 需要是整数，收到 %r" % (param, value))
    number = int(value)
    low, high = bounds
    if not low <= number <= high:
        _usage(param, values, "%s 取 %s，收到 %r" % (param, values, value))
    return number


def resolve_params(repo_root, projection_params=None):
    """把请求参数补成生效值：未出现的键取配置登记值，未知键与越界值报 `USAGE`。"""
    defaults, bounds = load_config(repo_root)
    if projection_params is None:
        projection_params = {}
    if not isinstance(projection_params, dict):
        _usage("projection_params", "对象", "projection_params 需要是对象，收到 %r"
               % (type(projection_params).__name__,))

    unknown = [key for key in projection_params if key not in DEFAULT_PARAMS]
    if unknown:
        _usage(unknown[0], sorted(DEFAULT_PARAMS),
               "未知投影参数：%s" % ", ".join(sorted(str(key) for key in unknown)))

    params = dict(defaults)
    for key, value in projection_params.items():
        values = _values_text(key, bounds[key])
        if value is None:
            _usage(key, values, "%s 不能为 null" % key)
        if key in INT_PARAMS:
            params[key] = _check_int(key, value, bounds[key], values)
        else:
            params[key] = _check_number(key, value, bounds[key], values)
    # 生效值统一类型：整数参数给 int，浮点参数给 float。
    for key in INT_PARAMS:
        params[key] = int(params[key])
    for key in DEFAULT_PARAMS:
        if key not in INT_PARAMS:
            params[key] = float(params[key])
    return params


def _values_text(key, bounds):
    low, high = bounds
    if key in INT_PARAMS:
        return "%d～%d 的整数" % (int(low), int(high))
    return "%g～%g 的数值" % (low, high)


def effective_min_support(params):
    """`effective_min_support = max(1, min_support)`（契约 §2.1 与 §3.2）。"""
    return max(1, int(params.get("min_support") or 0))


# ---------------------------------------------------------------------------
# 通用小工具
# ---------------------------------------------------------------------------

def _sha256_file(path):
    digest = hashlib.sha256()
    with io.open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _projection_ids(node_info):
    """`proj-umg-v1` 的节点顺序：用户 → 电影 → 类型，各自按编号升序，顺序固定可复现。"""
    users = [spec.node_id("user", value) for value in node_info["stats"]["train_users"]]
    movies = [spec.node_id("movie", value) for value in node_info["stats"]["train_movies"]]
    genres = [spec.node_id("genre", name) for name in node_info["stats"]["genre_names"]]
    return users, movies, genres


# ---------------------------------------------------------------------------
# proj-umg-v1
# ---------------------------------------------------------------------------

def build_umg(node_info, edges, params):
    """按契约 §3.1 构造用户—电影—类型的有向转移矩阵（CSR，float64）。

    没有高分出边的用户、没有任何出边的电影保留为行，出度为 0（悬空节点由 PageRank
    每轮按全图均匀重分配，投影本身不额外补边）。
    """
    relation_weight = float(params["relation_weight"])
    users, movies, genres = _projection_ids(node_info)
    user_ids = np.asarray(node_info["stats"]["train_users"], dtype=np.int64)
    movie_ids = np.asarray(node_info["stats"]["train_movies"], dtype=np.int64)
    genre_names = np.asarray(node_info["stats"]["genre_names"], dtype=object)
    size_u, size_m, size_g = user_ids.size, movie_ids.size, genre_names.size

    rated = edges["rated"]
    high = np.asarray(rated["is_high"]) == 1
    high_users = np.asarray(rated["user_id"])[high]
    high_movies = np.asarray(rated["movie_id"])[high]
    high_weights = np.asarray(rated["weight"])[high].astype(np.float64)

    user_index = np.searchsorted(user_ids, high_users)
    movie_index = np.searchsorted(movie_ids, high_movies)
    user_total = np.bincount(user_index, weights=high_weights, minlength=size_u)
    movie_total = np.bincount(movie_index, weights=high_weights, minlength=size_m)

    rows, cols, values = [], [], []

    # 用户 → 电影：P(u→m) = w / W(u)
    keep = user_total[user_index] > 0
    rows.append(user_index[keep])
    cols.append(movie_index[keep] + size_u)
    values.append(high_weights[keep] / user_total[user_index[keep]])

    # 电影 → 用户：P(m→u) = relation_weight·w / W(m)；G(m)=0 时按 1 归一化。
    keep = movie_total[movie_index] > 0
    kept_movies = movie_index[keep]
    kept_users = user_index[keep]
    kept_weights = high_weights[keep]
    genre_count = np.zeros(size_m, dtype=np.int64)
    belongs = edges["belongs"]
    belongs_movie = np.asarray(belongs["movie_id"], dtype=np.int64)
    belongs_genre = np.asarray(belongs["genre"], dtype=object)
    if belongs_movie.size:
        belongs_movie_index = np.searchsorted(movie_ids, belongs_movie)
        belongs_genre_index = np.searchsorted(genre_names, belongs_genre)
        np.add.at(genre_count, belongs_movie_index, 1)
    else:
        belongs_movie_index = np.asarray([], dtype=np.int64)
        belongs_genre_index = np.asarray([], dtype=np.int64)

    factor = np.where(genre_count[kept_movies] > 0, relation_weight, 1.0)
    rows.append(kept_movies + size_u)
    cols.append(kept_users)
    values.append(factor * kept_weights / movie_total[kept_movies])

    # 电影 → 类型：P(m→g) = relation_weight 的补 / |G(m)|；W(m)=0 时按 1 归一化。
    if belongs_movie_index.size:
        base = np.where(movie_total[belongs_movie_index] > 0,
                        1.0 - relation_weight, 1.0)
        rows.append(belongs_movie_index + size_u)
        cols.append(belongs_genre_index + size_u + size_m)
        values.append(base / genre_count[belongs_movie_index])

    # 类型 → 电影：P(g→m) = 1 / |M(g)|。
    if belongs_genre_index.size:
        member_count = np.bincount(belongs_genre_index, minlength=size_g)
        rows.append(belongs_genre_index + size_u + size_m)
        cols.append(belongs_movie_index + size_u)
        values.append(1.0 / member_count[belongs_genre_index])

    if rows:
        matrix = sparse.coo_matrix(
            (np.concatenate(values),
             (np.concatenate(rows), np.concatenate(cols))),
            shape=(size_u + size_m + size_g, size_u + size_m + size_g),
            dtype=np.float64).tocsr()
    else:
        matrix = sparse.csr_matrix((size_u + size_m + size_g, size_u + size_m + size_g),
                                   dtype=np.float64)
    matrix.sum_duplicates()
    return matrix, users + movies + genres


# ---------------------------------------------------------------------------
# proj-mm-v1
# ---------------------------------------------------------------------------

def _top_k_rows(matrix, top_k):
    """每行保留数值最大的 `top_k` 个非零项（不改行长度；小矩阵上按行处理足够快）。"""
    rows, cols, data = [], [], []
    for position in range(matrix.shape[0]):
        start, end = matrix.indptr[position], matrix.indptr[position + 1]
        values = matrix.data[start:end]
        indices = matrix.indices[start:end]
        if values.size == 0:
            continue
        if values.size > top_k:
            chosen = np.argpartition(values, -top_k)[-top_k:]
        else:
            chosen = np.arange(values.size)
        rows.append(np.full(chosen.size, position, dtype=np.int64))
        cols.append(indices[chosen])
        data.append(values[chosen])
    size = matrix.shape[0]
    if not rows:
        return sparse.csr_matrix((size, size), dtype=np.float32)
    return sparse.csr_matrix((np.concatenate(data),
                              (np.concatenate(rows), np.concatenate(cols))),
                             shape=(size, size), dtype=np.float32)


def build_mm(node_info, edges, params):
    """按契约 §3.2 构造电影—电影相似度矩阵（对称稀疏，float32）。

    边权是共同高分用户余弦；先按 `mm_min_similarity` 过滤，再每行取前 `mm_top_k`，
    最后按对称并集入图 —— 并集之后单部电影的邻居数可以超过 `mm_top_k`，这里不截断。
    """
    top_k = int(params["mm_top_k"])
    min_similarity = float(params["mm_min_similarity"])
    support = effective_min_support(params)

    rated = edges["rated"]
    high = np.asarray(rated["is_high"]) == 1
    high_movies = np.asarray(rated["movie_id"])[high]
    high_users = np.asarray(rated["user_id"])[high]

    counts = node_info["stats"]["movie_high_count"]
    candidates = sorted(movie_id for movie_id in node_info["stats"]["train_movies"]
                        if int(counts.get(movie_id, 0)) >= support)
    if not candidates:
        return sparse.csr_matrix((0, 0), dtype=np.float32), []

    movie_ids = np.asarray(candidates, dtype=np.int64)
    user_ids = np.unique(high_users)
    user_index = np.searchsorted(user_ids, high_users)
    movie_index = np.searchsorted(movie_ids, high_movies)
    keep = (high_movies >= movie_ids[0]) & (high_movies <= movie_ids[-1])
    keep &= np.isin(high_movies, movie_ids)
    movie_index = movie_index[keep]
    user_index = user_index[keep]

    binary = sparse.csr_matrix((np.ones(movie_index.size, dtype=np.float32),
                                (movie_index, user_index)),
                               shape=(movie_ids.size, user_ids.size))
    binary.data = np.ones_like(binary.data)
    norms = np.sqrt(np.asarray(binary.sum(axis=1)).ravel())
    nonzero = norms > 0
    if not np.any(nonzero):
        return sparse.csr_matrix((0, 0), dtype=np.float32), []
    normalizer = sparse.diags(
        np.where(nonzero, 1.0 / np.where(nonzero, norms, 1.0), 0.0)).astype(np.float32)
    normalized = normalizer @ binary
    similarity = (normalized @ normalized.transpose()).tocsr().astype(np.float32)
    similarity.setdiag(0.0)
    similarity.eliminate_zeros()

    # 先按阈值过滤，再取前 top_k：两步都只保留契约允许入图的邻居。
    similarity.data[similarity.data < min_similarity] = 0.0
    similarity.eliminate_zeros()
    selected = _top_k_rows(similarity, top_k)
    union = selected.maximum(selected.transpose()).tocsr()
    union.data[union.data < min_similarity] = 0.0
    union.eliminate_zeros()
    union.setdiag(0.0)
    union.eliminate_zeros()

    ids = [spec.node_id("movie", int(movie_id)) for movie_id in movie_ids]
    return union, ids


# ---------------------------------------------------------------------------
# 落盘与清单
# ---------------------------------------------------------------------------

def write_all(repo_root, kg_version, node_info, edges, params, progress=None):
    """生成并落盘两份缓存，返回 `manifest.projections` 的三条记录。"""
    if progress:
        progress("persist", message="生成 proj-umg-v1 投影")
    umg_matrix, umg_ids = build_umg(node_info, edges, params)
    umg_path = cache.projection_path(repo_root, kg_version, spec.PROJECTION_UMG)
    cache.write_matrix(umg_path, umg_matrix, umg_ids, {
        "relation_weight": float(params["relation_weight"]),
        "high_rating_threshold": int(params["high_rating_threshold"]),
    })

    if progress:
        progress("persist", message="生成 proj-mm-v1 投影")
    mm_matrix, mm_ids = build_mm(node_info, edges, params)
    mm_path = cache.projection_path(repo_root, kg_version, spec.PROJECTION_MM)
    cache.write_matrix(mm_path, mm_matrix, mm_ids, {
        "mm_top_k": int(params["mm_top_k"]),
        "mm_min_similarity": float(params["mm_min_similarity"]),
        "min_support": int(params["min_support"]),
        "high_rating_threshold": int(params["high_rating_threshold"]),
    })

    return {
        spec.PROJECTION_UMG: {
            "status": "ready",
            "kind": "cached",
            "params": {
                "relation_weight": float(params["relation_weight"]),
                "high_rating_threshold": int(params["high_rating_threshold"]),
            },
            "cache_file": spec.PROJECTION_FILES[spec.PROJECTION_UMG].replace(os.sep, "/"),
            "cache_sha256": _sha256_file(umg_path),
            "node_count": len(umg_ids),
            "edge_count": int(umg_matrix.nnz),
        },
        spec.PROJECTION_MM: {
            "status": "ready",
            "kind": "cached",
            "params": {
                "mm_top_k": int(params["mm_top_k"]),
                "mm_min_similarity": float(params["mm_min_similarity"]),
                "min_support": int(params["min_support"]),
                "high_rating_threshold": int(params["high_rating_threshold"]),
            },
            "cache_file": spec.PROJECTION_FILES[spec.PROJECTION_MM].replace(os.sep, "/"),
            "cache_sha256": _sha256_file(mm_path),
            "node_count": len(mm_ids),
            "edge_count": int(mm_matrix.nnz // 2),
        },
        spec.PROJECTION_UM: {
            "status": "ready",
            "kind": "logical",
            "params": {},
            "cache_file": None,
            "cache_sha256": None,
            "node_count": len(node_info["stats"]["train_movies"]),
            "edge_count": 0,
        },
    }
