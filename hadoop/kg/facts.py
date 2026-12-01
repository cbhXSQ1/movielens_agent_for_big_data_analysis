# -*- coding: utf-8 -*-
"""kg/facts.py —— 构图的事实层：三类节点、两类边、计数、覆盖与来源说明。

事实层只放**观察到的数据**：用户属性、训练期评分、电影类型。算法派生的群体与坐标由
`kg.build` 从聚类/降维模型的产物补到 `derived/` 下，不混进这里（契约 §2.3 末段）。

本模块负责四件事：

  * **取数**：按数据版本取发布区三表。本机缓存完整时直接复用（构图不需要连集群），
    缓存不完整才调用迭代二的 `ml.datasets.load_published`；
  * **算节点与边**：训练期（`ts ≤ T1`）的评分边与"训练期有评分电影"的类型边；
  * **算清单口径**：`counts`、`coverage`（十项）、`anomalies`、`attribute_provenance`
    与 `limitation_note`；
  * **按文件复算计数**：`counts_from_files` 从落盘后的节点/边文件重新数一遍，
    `count_integrity` 用它和清单比对（契约 §2.4："计数由构图程序按节点文件和边文件复算"）。

时间边界只用 `ml.datasets.to_epoch` 解析 `spec.T1_ISO` / `spec.T2_ISO`，**不手写 epoch 常量**：
方案 §14 记录过一次手写 T2 差一天、验证期少 14 条的教训。

评分边带 `ratings.dat:<行号>`、电影/用户节点带 `movies.dat:<编号>` / `users.dat:<编号>`，
任何一条事实都能回到来源表。浮点口径：`train_avg_rating` 四位小数，其余比值六位。
"""

import io
import json
import math
import os
import re

import numpy as np

from ml import datasets
from ml.errors import TrainingError

from . import spec
from .errors import KGError

#: 用户属性的来源说明（契约 §2.2）：逐属性给 method / source / column，column 从 1 起。
ATTRIBUTE_PROVENANCE = {
    "gender": {"method": "self_reported", "source": "users.dat", "column": 2},
    "age": {"method": "self_reported", "source": "users.dat", "column": 3},
    "occupation": {"method": "self_reported", "source": "users.dat", "column": 4},
    "zip": {"method": "self_reported", "source": "users.dat", "column": 5},
}

#: 用户属性的局限说明（契约 §2.4 的 `limitation_note`）。
LIMITATION_NOTE = ("用户属性（性别、年龄、职业、邮编）由用户自愿填写，属自报数据、未做核验；"
                   "页面按来源与填写方式展示。训练期统计量只由 ts ≤ T1 的评分计算。")

#: 邮编格式（契约 §2.4 的 `zip_invalid_format` 口径）。
ZIP_PATTERN = re.compile(r"^\d{5}(-\d{4})?$")

#: 发布区内容清单文件名（迭代二缓存的来源哈希）。
CONTENT_MANIFEST_NAME = "source_hashes.json"

#: 图谱投影参数配置（生效值写进清单；sha256 进 inputs）。
KG_PARAMS_RELPATH = os.path.join("config", "kg_params.v1.json")

#: 三表的固定文件名与中文名（错误信息用）。
TABLE_NAMES = ("users", "movies", "ratings")


# ---------------------------------------------------------------------------
# 小工具
# ---------------------------------------------------------------------------

def _sha256_file(path):
    import hashlib

    digest = hashlib.sha256()
    with io.open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _sha256_text(text):
    import hashlib

    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _read_json(path):
    if not os.path.isfile(path):
        return None
    try:
        with io.open(path, encoding="utf-8") as handle:
            return json.load(handle)
    except (ValueError, OSError):
        return None


def _read_lines(path):
    """按 ISO-8859-1 读非空行（发布区三表的编码），返回 [(行号, 文本)]。

    行号从 1 起、按**文件行**计数（空行也占行号），这样 `ratings.dat:<行号>` 与编辑器里
    看到的一致，而不是"第几条非空记录"。
    """
    with io.open(path, "r", encoding="iso-8859-1", newline="") as handle:
        text = handle.read()
    out = []
    for number, line in enumerate(text.split("\n"), start=1):
        if line.endswith("\r"):
            line = line[:-1]
        if line:
            out.append((number, line))
    return out


def boundary_epochs():
    """把契约的两条 ISO 时间边界解析成 Unix 秒；解析失败抛结构化错误（绝不退回手写常量）。"""
    t1 = datasets.to_epoch(spec.T1_ISO)
    t2 = datasets.to_epoch(spec.T2_ISO)
    if t1 is None or t2 is None:
        raise KGError("TASK_FAILED", "时间边界解析失败：T1=%r、T2=%r" % (spec.T1_ISO, spec.T2_ISO),
                      suggested_action="核对 kg/spec.py 的 T1_ISO / T2_ISO 是否为合法 ISO8601",
                      phase="load_data")
    return t1, t2


# ---------------------------------------------------------------------------
# 取数与解析
# ---------------------------------------------------------------------------

def load_source(repo_root, data_version=None, progress=None):
    """取三表并解析成结构；本机缓存完整时直接复用，缺文件才走集群取数。

    返回的字典里既有解析后的表（`users` / `movies` / `ratings`），也有清单要用的
    `inputs`（三表 sha256 与行数、内容清单 sha256、kg_params sha256）。
    """
    version = data_version or spec.DEFAULT_DATA_VERSION
    local_dir = datasets.cache_dir(repo_root, version)
    names = dict(datasets.TABLE_FILES)
    reused = all(os.path.isfile(os.path.join(local_dir, name)) for name in names.values())

    if not reused:
        try:
            info = datasets.load_published(repo_root, data_version=version, progress=progress)
        except TrainingError as exc:
            extra = dict(getattr(exc, "extra", {}) or {})
            raise KGError(exc.code, exc.message,
                          suggested_action="先完成一次清洗与发布，或核对 data_version 与集群状态",
                          **extra)
        local_dir = info.get("dir") or local_dir

    users, users_bad, user_duplicates, user_rows = _parse_users(
        os.path.join(local_dir, names["users"]))
    movies, movies_bad, movie_duplicates, movie_rows = _parse_movies(
        os.path.join(local_dir, names["movies"]))
    ratings, ratings_bad = _parse_ratings(os.path.join(local_dir, names["ratings"]))

    content_path = os.path.join(local_dir, CONTENT_MANIFEST_NAME)
    content_hashes = _read_json(content_path) or {}
    params_path = os.path.join(repo_root, KG_PARAMS_RELPATH)

    inputs = {
        "users": {"sha256": _sha256_file(os.path.join(local_dir, names["users"])),
                  "rows": user_rows},
        "movies": {"sha256": _sha256_file(os.path.join(local_dir, names["movies"])),
                   "rows": movie_rows},
        "ratings": {"sha256": _sha256_file(os.path.join(local_dir, names["ratings"])),
                    "rows": ratings["rows"]},
        "content_manifest": {
            "sha256": (_sha256_file(content_path) if os.path.isfile(content_path)
                       else _sha256_text("{}")),
        },
        "kg_params_sha256": (_sha256_file(params_path) if os.path.isfile(params_path)
                             else None),
    }

    return {
        "data_version": version,
        "dir": local_dir,
        "reused": bool(reused),
        "users": users,
        "movies": movies,
        "ratings": ratings,
        "hashes": content_hashes,
        "inputs": inputs,
        "bad_lines": {"users": users_bad, "movies": movies_bad, "ratings": ratings_bad},
        "duplicate_entities": {
            "users": user_duplicates,
            "movies": movie_duplicates,
        },
    }


def _parse_users(path):
    """用户表 → ({用户号: 记录}, 坏行数, 重复记录, 有效行数)。

    宽容处理属性缺失（与迭代二 `datasets.parse_users` 一致）：性别/年龄/职业为空记 `None`，
    但**不当作不存在**。邮编按原文保留，空串也保留为空串，`zip_invalid_format` 会把它算作无效。
    """
    table, bad, duplicates, rows = {}, 0, [], 0
    for line_no, line in _read_lines(path):
        parts = line.split("::")
        if len(parts) != 5:
            bad += 1
            continue
        try:
            user_id = int(parts[0])
        except (TypeError, ValueError):
            bad += 1
            continue
        rows += 1
        gender = parts[1] or None
        age = _optional_int(parts[2])
        occupation = _optional_int(parts[3])
        zip_text = parts[4].strip()
        record = {"user_id": user_id, "gender": gender, "age": age,
                  "occupation": occupation, "zip": zip_text,
                  "line_no": line_no, "source": "users.dat:%d" % user_id}
        if user_id in table:
            duplicates.append({"entity_type": "user", "entity_id": str(user_id),
                               "reason": "duplicate_entity",
                               "source": "users.dat:%d" % line_no})
            continue
        table[user_id] = record
    return table, bad, duplicates, rows


def _optional_int(text):
    text = (text or "").strip()
    if not text:
        return None
    try:
        return int(text)
    except (TypeError, ValueError):
        return None


def _parse_movies(path):
    """电影表 → ({电影号: 记录}, 坏行数, 重复记录, 有效行数)。类型按 `|` 切分、保持原顺序。"""
    table, bad, duplicates, rows = {}, 0, [], 0
    for line_no, line in _read_lines(path):
        parts = line.split("::")
        if len(parts) != 3:
            bad += 1
            continue
        try:
            movie_id = int(parts[0])
        except (TypeError, ValueError):
            bad += 1
            continue
        rows += 1
        genres = [name for name in parts[2].split("|") if name]
        record = {"movie_id": movie_id, "title": parts[1], "genres": genres,
                  "line_no": line_no, "source": "movies.dat:%d" % movie_id}
        if movie_id in table:
            duplicates.append({"entity_type": "movie", "entity_id": str(movie_id),
                               "reason": "duplicate_entity",
                               "source": "movies.dat:%d" % line_no})
            continue
        table[movie_id] = record
    return table, bad, duplicates, rows


def _parse_ratings(path):
    """评分表 → 定长数组（用户、电影、评分、时间戳、行号）与坏行数。

    行号是 `ratings.dat` 的文件行号，写进边文件的 `source`，用于回溯到原始记录。
    """
    users, movies, ratings, stamps, lines = [], [], [], [], []
    bad = 0
    for line_no, line in _read_lines(path):
        parts = line.split("::")
        if len(parts) != 4:
            bad += 1
            continue
        try:
            users.append(int(parts[0]))
            movies.append(int(parts[1]))
            ratings.append(int(parts[2]))
            stamps.append(int(parts[3]))
            lines.append(line_no)
        except (TypeError, ValueError):
            bad += 1
    if not users:
        raise KGError("DEPENDENCY_MISSING", "评分表里没有可解析的记录，无法构图",
                      suggested_action="先完成一次清洗与发布，再重新构图",
                      missing="ratings.dat", reason="empty")
    return {
        "user": np.asarray(users, dtype=np.int64),
        "movie": np.asarray(movies, dtype=np.int64),
        "rating": np.asarray(ratings, dtype=np.int64),
        "ts": np.asarray(stamps, dtype=np.int64),
        "line": np.asarray(lines, dtype=np.int64),
        "rows": len(users),
        "bad_lines": bad,
    }, bad


def published_ids(repo_root, data_version=None):
    """三表里登记过的 (用户编号集合, 电影编号集合)，只读本机缓存。

    只读缓存、不触发取数：调用方（"存在但不在图里"的判定）要的是"发布区有没有这个人"，
    而不是"现在能不能连上集群"。缓存缺失时返回空集合，让调用方按"查不到"处理。
    """
    version = data_version or spec.DEFAULT_DATA_VERSION
    folder = datasets.cache_dir(repo_root, version)
    users_path = os.path.join(folder, datasets.TABLE_FILES["users"])
    movies_path = os.path.join(folder, datasets.TABLE_FILES["movies"])
    user_ids, movie_ids = set(), set()
    if os.path.isfile(users_path):
        user_ids = set(_parse_users(users_path)[0])
    if os.path.isfile(movies_path):
        movie_ids = set(_parse_movies(movies_path)[0])
    return user_ids, movie_ids


# ---------------------------------------------------------------------------
# 节点
# ---------------------------------------------------------------------------

def build_nodes(source, kg_version, t1, high_rating_threshold):
    """按契约 §2.2 生成三类节点；只有训练期有评分的用户与电影进入图谱。

    返回 `{"nodes": {...}, "stats": {...}}`：节点是要落盘的对象，`stats` 给边与清单复用
    （训练期用户/电影集合、每实体计数、类型成员与悬空用户）。
    """
    tables = source["ratings"]
    # 只让"三表里登记过的实体"进入节点：评分里出现未登记的用户/电影属于缺端点，
    # 由 validate 阶段写进隔离清单，不能凭一条评分就凭空造出节点。
    known_users = np.asarray(sorted(source["users"]), dtype=np.int64)
    known_movies = np.asarray(sorted(source["movies"]), dtype=np.int64)
    train = tables["ts"] <= t1
    train &= np.isin(tables["user"], known_users)
    train &= np.isin(tables["movie"], known_movies)
    user_ids = tables["user"][train]
    movie_ids = tables["movie"][train]
    ratings = tables["rating"][train]
    stamps = tables["ts"][train]

    train_users = np.unique(user_ids)
    train_movies = np.unique(movie_ids)
    user_pos = {int(value): index for index, value in enumerate(train_users)}
    movie_pos = {int(value): index for index, value in enumerate(train_movies)}

    user_index = np.fromiter((user_pos[int(value)] for value in user_ids),
                             dtype=np.int64, count=user_ids.size)
    movie_index = np.fromiter((movie_pos[int(value)] for value in movie_ids),
                              dtype=np.int64, count=movie_ids.size)

    user_rating_count = np.bincount(user_index, minlength=train_users.size)
    user_high_count = np.bincount(user_index, weights=(ratings >= high_rating_threshold),
                                  minlength=train_users.size).astype(np.int64)
    user_rating_sum = np.bincount(user_index, weights=ratings, minlength=train_users.size)
    user_last = np.zeros(train_users.size, dtype=np.int64)
    np.maximum.at(user_last, user_index, stamps)

    movie_rating_count = np.bincount(movie_index, minlength=train_movies.size)
    movie_high_count = np.bincount(movie_index, weights=(ratings >= high_rating_threshold),
                                   minlength=train_movies.size).astype(np.int64)
    movie_rating_sum = np.bincount(movie_index, weights=ratings, minlength=train_movies.size)
    movie_first = np.full(train_movies.size, np.iinfo(np.int64).max, dtype=np.int64)
    movie_last = np.zeros(train_movies.size, dtype=np.int64)
    np.minimum.at(movie_first, movie_index, stamps)
    np.maximum.at(movie_last, movie_index, stamps)

    user_rows = []
    for position, raw_id in enumerate(train_users):
        user_id = int(raw_id)
        record = source["users"].get(user_id, {})
        count = int(user_rating_count[position])
        last_active = int(user_last[position])
        user_rows.append({
            "node_id": spec.node_id("user", user_id),
            "user_id": user_id,
            "gender": record.get("gender"),
            "age": record.get("age"),
            "occupation": record.get("occupation"),
            "zip": record.get("zip"),
            "train_rating_count": count,
            "train_high_count": int(user_high_count[position]),
            "train_avg_rating": round(float(user_rating_sum[position]) / count, 4)
            if count else 0.0,
            "last_active_ts": last_active,
            "recency_days": int(math.floor((t1 - last_active) / 86400.0)),
            "source": record.get("source") or ("users.dat:%d" % user_id),
            "train_cutoff": spec.T1_ISO,
            "kg_version": kg_version,
            "attribute_provenance": dict(ATTRIBUTE_PROVENANCE),
            "limitation_note": LIMITATION_NOTE,
        })

    movie_rows = []
    for position, raw_id in enumerate(train_movies):
        movie_id = int(raw_id)
        record = source["movies"].get(movie_id, {})
        count = int(movie_rating_count[position])
        movie_rows.append({
            "node_id": spec.node_id("movie", movie_id),
            "movie_id": movie_id,
            "title": record.get("title", ""),
            "genres": list(record.get("genres") or []),
            "train_rating_count": count,
            "train_high_count": int(movie_high_count[position]),
            "train_avg_rating": round(float(movie_rating_sum[position]) / count, 4)
            if count else 0.0,
            "first_ts": int(movie_first[position]),
            "last_ts": int(movie_last[position]),
            "source": record.get("source") or ("movies.dat:%d" % movie_id),
            "train_cutoff": spec.T1_ISO,
            "kg_version": kg_version,
        })

    # ---- 类型节点：成员数与高分边权占比 ----
    genre_names = sorted({name for record in source["movies"].values()
                          for name in record.get("genres") or []})
    genre_pos = {name: index for index, name in enumerate(genre_names)}
    genre_movie_count = np.zeros(len(genre_names), dtype=np.int64)
    genre_high_weight = np.zeros(len(genre_names), dtype=np.float64)

    movie_genres = {}
    for movie_id in (int(value) for value in train_movies):
        names = list(source["movies"].get(movie_id, {}).get("genres") or [])
        movie_genres[movie_id] = names
        for name in names:
            position = genre_pos.get(name)
            if position is not None:
                genre_movie_count[position] += 1

    high_mask = ratings >= high_rating_threshold
    high_weights = (ratings[high_mask] - high_rating_threshold + 1).astype(np.float64)
    high_movies = movie_ids[high_mask]
    for movie_id, weight in zip(high_movies, high_weights):
        names = movie_genres.get(int(movie_id)) or []
        if not names:
            continue
        share = float(weight) / len(names)
        for name in names:
            position = genre_pos.get(name)
            if position is not None:
                genre_high_weight[position] += share
    total_high_weight = float(genre_high_weight.sum())

    genre_rows = []
    for position, name in enumerate(genre_names):
        genre_rows.append({
            "node_id": spec.node_id("genre", name),
            "genre": name,
            "train_movie_count": int(genre_movie_count[position]),
            "train_high_weight_share": round(
                float(genre_high_weight[position]) / total_high_weight, 6)
            if total_high_weight > 0 else 0.0,
            "source": "movies.dat",
            "train_cutoff": spec.T1_ISO,
            "kg_version": kg_version,
        })

    dangling_users = [int(raw_id) for position, raw_id in enumerate(train_users)
                      if int(user_high_count[position]) == 0]

    return {
        "nodes": {"users": user_rows, "movies": movie_rows, "genres": genre_rows},
        "stats": {
            "train_users": [int(value) for value in train_users],
            "train_movies": [int(value) for value in train_movies],
            "user_high_count": {int(raw_id): int(user_high_count[position])
                                for position, raw_id in enumerate(train_users)},
            "movie_high_count": {int(raw_id): int(movie_high_count[position])
                                 for position, raw_id in enumerate(train_movies)},
            "movie_genres": movie_genres,
            "genre_names": genre_names,
            "total_high_weight": total_high_weight,
            "dangling_users": dangling_users,
        },
    }


# ---------------------------------------------------------------------------
# 边
# ---------------------------------------------------------------------------

def build_edges(source, node_info, kg_version, t1, high_rating_threshold):
    """按契约 §2.3 生成两类边，并把晚于 T1 的评分单独交回（供隔离）。

    `rated` 写训练期**全部**评分（1～5 分都是事实），边权 `w(r)=max(0, r-threshold+1)`，
    `is_high` 标出达到阈值的边；`belongs` 只给训练期有评分的电影建边，权重 `1/|genres|`。
    """
    tables = source["ratings"]
    # 时间边界在这里先落一次；缺端点的边留给 validate 阶段隔离（不在这里悄悄丢掉）。
    train = tables["ts"] <= t1
    user_ids = tables["user"][train]
    movie_ids = tables["movie"][train]
    ratings = tables["rating"][train]
    stamps = tables["ts"][train]
    lines = tables["line"][train]

    weights = np.maximum(0, ratings - int(high_rating_threshold) + 1).astype(np.int64)
    is_high = (ratings >= int(high_rating_threshold)).astype(np.int64)

    rated = {
        "user_id": user_ids,
        "movie_id": movie_ids,
        "rating": ratings,
        "ts": stamps,
        "weight": weights,
        "is_high": is_high,
        "line": lines,
    }

    movie_genres = node_info["stats"]["movie_genres"]
    belongs = {"movie_id": [], "genre": [], "weight": [], "genre_index": [],
               "line": []}
    train_movies = node_info["stats"]["train_movies"]
    for movie_id in train_movies:
        names = movie_genres.get(movie_id) or []
        if not names:
            continue
        record = source["movies"].get(movie_id, {})
        weight = 1.0 / len(names)
        for position, name in enumerate(names):
            belongs["movie_id"].append(int(movie_id))
            belongs["genre"].append(name)
            belongs["weight"].append(weight)
            belongs["genre_index"].append(position)
            belongs["line"].append(int(record.get("line_no") or 0))

    return {"rated": rated, "belongs": belongs}


# ---------------------------------------------------------------------------
# 清单口径
# ---------------------------------------------------------------------------

def counts_from_data(nodes, edges):
    """按内存中的节点/边结构计数（写入前的权威值）。"""
    users = nodes["users"]
    dangling = sum(1 for row in users if int(row.get("train_high_count") or 0) == 0)
    rated = edges["rated"]
    return {
        "users": len(users),
        "movies": len(nodes["movies"]),
        "genres": len(nodes["genres"]),
        "rated_edges": int(len(rated["rating"])),
        "high_rated_edges": int(np.asarray(rated["is_high"]).sum()),
        "belongs_edges": len(edges["belongs"]["genre"]),
        "dangling_nodes": int(dangling),
    }


def counts_from_files(repo_root, kg_version):
    """按落盘后的节点文件与边文件复算 `counts`（契约 §2.4 的口径）。

    这一步故意不看内存里的数：文件多一行、少一行、`is_high` 写错，都会在这里暴露，
    再由 `count_integrity` 判定。文件缺失时抛 `GRAPH_NOT_READY`。
    """
    base = spec.kg_dir(repo_root, kg_version)
    users_path = os.path.join(base, spec.NODE_FILES["user"])
    movies_path = os.path.join(base, spec.NODE_FILES["movie"])
    genres_path = os.path.join(base, spec.NODE_FILES["genre"])
    rated_path = os.path.join(base, spec.EDGE_FILES["rated"])
    belongs_path = os.path.join(base, spec.EDGE_FILES["belongs"])
    for path in (users_path, movies_path, genres_path, rated_path, belongs_path):
        if not os.path.isfile(path):
            raise KGError("GRAPH_NOT_READY", "图谱 %s 缺少文件：%s" % (kg_version, path),
                          suggested_action="重新构建一次知识图谱",
                          kg_version=kg_version, missing=path)

    user_rows = _read_jsonl(users_path)
    rated_rows = _read_tsv_rows(rated_path)
    high_users = set()
    high_edges = 0
    for row in rated_rows:
        if int(row["is_high"]) == 1:
            high_edges += 1
            high_users.add(_tail_id(row["src"]))

    # 以边文件为准：有评分但没有高分出边的用户才计入悬空节点（用户节点已保证有评分边）。
    dangling = sum(1 for row in user_rows if row.get("user_id") not in high_users)

    return {
        "users": len(user_rows),
        "movies": len(_read_jsonl(movies_path)),
        "genres": len(_read_jsonl(genres_path)),
        "rated_edges": len(rated_rows),
        "high_rated_edges": high_edges,
        "belongs_edges": len(_read_tsv_rows(belongs_path)),
        "dangling_nodes": int(dangling),
    }


def _tail_id(node_id):
    try:
        _entity, tail = spec.split_node_id(str(node_id))
        return int(tail)
    except (ValueError, TypeError):
        return str(node_id)


def _read_jsonl(path):
    rows = []
    with io.open(path, encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def _read_tsv_rows(path):
    with io.open(path, encoding="utf-8") as handle:
        header = handle.readline().rstrip("\n").split("\t")
        rows = []
        for line in handle:
            line = line.rstrip("\n")
            if not line:
                continue
            rows.append(dict(zip(header, line.split("\t"))))
    return rows


def summarize(source, node_info, edges, t1, t2, users_with_profiles=0):
    """算 `counts`、`coverage`、`attribute_provenance` 与 `limitation_note`。"""
    tables = source["ratings"]
    stamps = tables["ts"]
    train = stamps <= t1
    validation = (stamps > t1) & (stamps <= t2)
    test = stamps > t2

    users_total = len(source["users"])
    movies_total = len(source["movies"])
    users_with_ratings = len(node_info["stats"]["train_users"])
    movies_with_ratings = len(node_info["stats"]["train_movies"])
    invalid_zip = sum(1 for record in source["users"].values()
                      if not ZIP_PATTERN.match(str(record.get("zip") or "")))

    coverage = {
        "users_total": int(users_total),
        "users_with_ratings": int(users_with_ratings),
        "users_without_training_ratings": int(users_total - users_with_ratings),
        "movies_total": int(movies_total),
        "movies_with_ratings": int(movies_with_ratings),
        "movies_without_training_ratings": int(movies_total - movies_with_ratings),
        "users_with_profiles": int(users_with_profiles),
        "validation_ratings": int(validation.sum()),
        "test_ratings": int(test.sum()),
        "zip_invalid_format": int(invalid_zip),
    }

    return {
        "counts": counts_from_data(node_info["nodes"], edges),
        "coverage": coverage,
        "attribute_provenance": dict(ATTRIBUTE_PROVENANCE),
        "limitation_note": LIMITATION_NOTE,
    }


def anomaly_block(dangling_nodes, duplicate_entities=0, missing_endpoints=0,
                  future_edges=0, self_loops=0, quarantined_edges=0):
    """`anomalies` 六项（契约 §2.4）：隔离计数在这里汇总，`nodes_without_edges` 取悬空节点数。"""
    return {
        "duplicate_entities": int(duplicate_entities),
        "missing_endpoints": int(missing_endpoints),
        "future_edges": int(future_edges),
        "self_loops": int(self_loops),
        "quarantined_edges": int(quarantined_edges),
        "nodes_without_edges": int(dangling_nodes),
    }
