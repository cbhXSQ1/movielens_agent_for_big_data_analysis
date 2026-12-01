# -*- coding: utf-8 -*-
"""kg/build.py —— 构图主体：读数据、建节点、建边、挂派生、七项校验、落盘与登记。

流程按 `spec.STAGES`：`load_data → build_nodes → build_edges → attach_derived →
validate → persist → register → done`。每一步的进度通过可选的 `progress(stage, **fields)`
回调交给服务层写进 `var/tasks/<kg_version>/status.json`（本模块不写任务状态文件）。

几个口径写在这里，调用方不必猜：

  * **依赖模型**：缺省从 `var/ml/index.json` 取同任务类型 `created_at` 最晚的一条；编号格式对
    但未登记报 `MODEL_NOT_FOUND`，登记记录为空报 `DEPENDENCY_MISSING`，数据版本不一致报
    `VERSION_CONFLICT`（`details.field=dependencies.<类型>.data_version`）。
  * **派生属性列补齐**：迭代二的 `labels.csv` 只有 `user_id,cluster_id`、`coords.csv` 只有
    `user_id,component_*`；`cluster_label`/`k` 从聚类 `profile.json` 补，`n_components`/
    `model_id`/`algorithm`/`version_fingerprint` 从两份 `meta.json` 补。**不改迭代二产物格式。**
  * **七项校验**：可隔离的写 `quarantine/*.tsv` 并计数、构图继续；不可恢复的写
    `failed_checks` 并抛 `GRAPH_VALIDATION_FAILED`。`count_integrity` 在文件落盘后按文件
    复算，确保"清单说的"和"文件里有的"一致（契约 §2.4、§2.5）。
  * **清单哈希在缓存之后**：先写两份投影缓存，把 `cache_sha256` 放进清单，再算
    `manifest_hash`；`checksums.sha256` 覆盖含 `manifest.json` 的全部文件（契约 §3.4、§6）。
"""

import csv
import io
import json
import os
import time

import numpy as np

from ml import config as ml_config
from ml.errors import TrainingError

from . import artifacts, facts, ids, ki, projections, spec, status, store
from .errors import KGError

#: 七项校验的名字与顺序（契约 §2.5）。
CHECKS = ("entity_unique", "endpoint_exists", "time_boundary", "version_consistency",
          "count_integrity", "graph_integrity", "coverage_report")

#: `coverage` 的十项（缺一项就说明覆盖报告不完整）。
COVERAGE_FIELDS = ("users_total", "users_with_ratings",
                   "users_without_training_ratings", "movies_total",
                   "movies_with_ratings", "movies_without_training_ratings",
                   "users_with_profiles", "validation_ratings", "test_ratings",
                   "zip_invalid_format")

#: 产物条目的中文标题（顺序固定，清单稳定）。
ARTIFACT_TITLES = {
    spec.MANIFEST_NAME: ("manifest", "图谱清单"),
    spec.CHECKSUMS_NAME: ("checksums", "校验和"),
    spec.NODE_FILES["user"]: ("nodes", "用户节点"),
    spec.NODE_FILES["movie"]: ("nodes", "电影节点"),
    spec.NODE_FILES["genre"]: ("nodes", "类型节点"),
    spec.EDGE_FILES["rated"]: ("edges", "评分边"),
    spec.EDGE_FILES["belongs"]: ("edges", "类型边"),
    spec.QUARANTINE_EDGES: ("quarantine", "隔离的边"),
    spec.QUARANTINE_ENTITIES: ("quarantine", "隔离的实体"),
    spec.DERIVED_CLUSTERS: ("derived", "用户群体"),
    spec.DERIVED_COORDS: ("derived", "用户坐标"),
    spec.PROJECTION_FILES[spec.PROJECTION_UMG]: ("projection", "UMG 投影缓存"),
    spec.PROJECTION_FILES[spec.PROJECTION_MM]: ("projection", "MM 投影缓存"),
}

#: 产物的固定顺序：清单、校验和、节点、边、隔离、派生、投影。
ARTIFACT_ORDER = (
    spec.MANIFEST_NAME,
    spec.CHECKSUMS_NAME,
    spec.NODE_FILES["user"],
    spec.NODE_FILES["movie"],
    spec.NODE_FILES["genre"],
    spec.EDGE_FILES["rated"],
    spec.EDGE_FILES["belongs"],
    spec.QUARANTINE_EDGES,
    spec.QUARANTINE_ENTITIES,
    spec.DERIVED_CLUSTERS,
    spec.DERIVED_COORDS,
    spec.PROJECTION_FILES[spec.PROJECTION_UMG],
    spec.PROJECTION_FILES[spec.PROJECTION_MM],
)


# ---------------------------------------------------------------------------
# 小工具
# ---------------------------------------------------------------------------

def _now_iso():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _read_json(path, default=None):
    if not os.path.isfile(path):
        return default
    try:
        with io.open(path, encoding="utf-8") as handle:
            return json.load(handle)
    except (ValueError, OSError):
        return default


def _sha256_file(path):
    import hashlib

    digest = hashlib.sha256()
    with io.open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _call_progress(progress, stage, **fields):
    if progress:
        progress(stage, **fields)


def _config_version(repo_root, name, fallback):
    payload = _read_json(os.path.join(repo_root, "config", name), {}) or {}
    version = payload.get("version") if isinstance(payload, dict) else None
    return str(version or fallback)


def _check(name, status, expected, actual, detail=""):
    return {"name": name, "status": status, "expected": expected,
            "actual": actual, "detail": detail}


def _failed(checks):
    return [dict(item) for item in checks if item.get("status") == "failed"]


def _raise_validation(failed_checks):
    names = "、".join(item.get("name") for item in failed_checks)
    raise KGError("GRAPH_VALIDATION_FAILED", "构图校验未通过：%s" % names,
                  suggested_action="查看 failed_checks 中的期望值与实际值，修正数据或依赖后重新构图",
                  failed_checks=failed_checks)


# ---------------------------------------------------------------------------
# 依赖模型
# ---------------------------------------------------------------------------

def _model_entries(repo_root, task_type):
    payload = _read_json(os.path.join(repo_root, ml_config.ML_ROOT_REL,
                                      ml_config.INDEX_NAME), [])
    if not isinstance(payload, list):
        return []
    return [entry for entry in payload if entry.get("task_type") == task_type]


def _latest_entry(entries):
    return sorted(entries, key=lambda entry: (str(entry.get("created_at") or ""),
                                              str(entry.get("model_id") or "")))[-1]


def resolve_model(repo_root, task_type, model_id, data_version, dependency_key):
    """取一个依赖模型并核对数据版本；返回模型目录、元数据与清单要登记的五个字段。"""
    entries = _model_entries(repo_root, task_type)
    available = [str(entry.get("model_id")) for entry in entries]
    if not entries:
        raise KGError("DEPENDENCY_MISSING",
                      "发布区没有已登记的%s模型，无法构图" % _task_label(task_type),
                      suggested_action="先训练并登记一个%s模型，再重新构图" % _task_label(task_type),
                      task_type=task_type, available=[])

    if model_id:
        chosen = None
        for entry in entries:
            if str(entry.get("model_id")) == str(model_id):
                chosen = entry
                break
        if chosen is None:
            raise KGError("MODEL_NOT_FOUND", "模型编号未登记：%s" % model_id,
                          suggested_action="用列模型取可用编号，或省略该参数使用最新模型",
                          model_id=str(model_id))
    else:
        chosen = _latest_entry(entries)

    chosen_id = str(chosen.get("model_id"))
    folder = os.path.join(repo_root, ml_config.ML_ROOT_REL, chosen_id)
    meta = _read_json(os.path.join(folder, ml_config.META_NAME), None)
    if not isinstance(meta, dict):
        raise KGError("DEPENDENCY_MISSING",
                      "模型 %s 缺少元数据（%s）" % (chosen_id, ml_config.META_NAME),
                      suggested_action="补回模型元数据，或换用另一个已登记模型",
                      task_type=task_type, available=available)

    actual_type = meta.get("task_type") or chosen.get("task_type") or task_type
    if actual_type != task_type:
        raise KGError("MODEL_NOT_FOUND", "模型 %s 不是%s模型" % (chosen_id, _task_label(task_type)),
                      suggested_action="换用同任务类型的模型编号后重试",
                      model_id=chosen_id)

    model_version = meta.get("data_version") or chosen.get("data_version")
    if model_version and data_version and model_version != data_version:
        raise KGError("VERSION_CONFLICT", "依赖模型的数据版本与请求版本存在差异",
                      suggested_action="换用与请求数据版本一致的模型，或改用模型所属的数据版本",
                      field="dependencies.%s.data_version" % dependency_key,
                      expected=data_version, actual=model_version)

    fingerprint = meta.get("version_fingerprint") or chosen.get("version_fingerprint")
    return {
        "model_id": chosen_id,
        "task_type": task_type,
        "algorithm": meta.get("algorithm") or chosen.get("algorithm"),
        "version_fingerprint": fingerprint,
        "data_version": model_version or data_version,
        "meta": meta,
        "dir": folder,
    }


def _task_label(task_type):
    return {"clustering": "聚类", "dimensionality_reduction": "降维"}.get(task_type, task_type)


def _dependencies(repo_root, data_version, cluster_model_id, reduction_model_id):
    clustering = resolve_model(repo_root, "clustering", cluster_model_id,
                               data_version, "clustering")
    reduction = resolve_model(repo_root, "dimensionality_reduction", reduction_model_id,
                              data_version, "reduction")
    labels_path = os.path.join(clustering["dir"], ml_config.LABELS_NAME)
    coords_path = os.path.join(reduction["dir"], ml_config.COORDS_NAME)
    for model, path, name in ((clustering, labels_path, ml_config.LABELS_NAME),
                              (reduction, coords_path, ml_config.COORDS_NAME)):
        if not os.path.isfile(path):
            raise KGError("DEPENDENCY_MISSING",
                          "模型 %s 缺少产物 %s，无法挂用户派生属性"
                          % (model["model_id"], name),
                          suggested_action="重新登记一个带该产物的模型，或换用其他已登记模型",
                          task_type=model["task_type"], available=[])
    clustering["labels_path"] = labels_path
    reduction["coords_path"] = coords_path
    blocks = {}
    for key, model in (("clustering", clustering), ("reduction", reduction)):
        blocks[key] = {
            "model_id": model["model_id"],
            "task_type": model["task_type"],
            "algorithm": model["algorithm"],
            "version_fingerprint": model["version_fingerprint"],
            "data_version": model["data_version"],
        }
    return {"clustering": clustering, "reduction": reduction}, blocks


# ---------------------------------------------------------------------------
# 派生属性（从 profile.json / meta.json 补齐缺失列）
# ---------------------------------------------------------------------------

def _read_labels(path):
    rows = []
    with io.open(path, encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            rows.append(row)
    return rows


def load_derived(clustering, reduction, node_info):
    """读两份模型产物并补齐契约 §2.6 要求的列；返回派生行与覆盖数。"""
    user_ids = [int(value) for value in node_info["stats"]["train_users"]]
    user_set = set(user_ids)

    profile = _read_json(os.path.join(clustering["dir"], ml_config.PROFILE_NAME), {}) or {}
    profile_labels = {}
    for item in profile.get("clusters") or []:
        try:
            profile_labels[int(item.get("cluster_id"))] = item.get("label") or ""
        except (TypeError, ValueError):
            continue
    profile_k = profile.get("k")
    if profile_k is None:
        profile_k = len(profile_labels) or None

    clusters = {}
    for row in _read_labels(clustering["labels_path"]):
        try:
            user_id = int(row.get("user_id"))
            cluster_id = int(row.get("cluster_id"))
        except (TypeError, ValueError):
            continue
        cluster_label = row.get("cluster_label")
        if cluster_label in (None, ""):
            cluster_label = profile_labels.get(cluster_id, "")
        k_value = row.get("k")
        try:
            k_value = int(k_value) if k_value not in (None, "") else profile_k
        except (TypeError, ValueError):
            k_value = profile_k
        clusters[user_id] = {
            "cluster_id": cluster_id,
            "cluster_label": cluster_label,
            "k": int(k_value) if k_value is not None else None,
        }

    reduction_meta = reduction["meta"]
    params = reduction_meta.get("params") or {}
    coord_rows = _read_labels(reduction["coords_path"])
    component_columns = []
    if coord_rows:
        component_columns = [name for name in coord_rows[0]
                             if str(name).startswith("component_")]
    n_components = params.get("n_components")
    if n_components is None:
        n_components = len(component_columns)

    coords = {}
    for row in coord_rows:
        try:
            user_id = int(row.get("user_id"))
        except (TypeError, ValueError):
            continue
        values = []
        for name in component_columns:
            try:
                values.append(float(row.get(name)))
            except (TypeError, ValueError):
                values.append(0.0)
        row_components = row.get("n_components")
        try:
            row_components = (int(row_components) if row_components not in (None, "")
                              else n_components)
        except (TypeError, ValueError):
            row_components = n_components
        coords[user_id] = {
            "values": values,
            "n_components": int(row_components) if row_components is not None else len(values),
            "model_id": row.get("model_id") or reduction["model_id"],
            "algorithm": row.get("algorithm") or reduction["algorithm"],
            "version_fingerprint": row.get("version_fingerprint")
            or reduction["version_fingerprint"],
        }

    cluster_rows = []
    for user_id in user_ids:
        record = clusters.get(user_id)
        if record is None:
            continue
        cluster_rows.append({
            "user_id": user_id,
            "cluster_id": record["cluster_id"],
            "cluster_label": record["cluster_label"],
            "k": record["k"] if record["k"] is not None else "",
            "model_id": clustering["model_id"],
            "algorithm": clustering["algorithm"],
            "version_fingerprint": clustering["version_fingerprint"],
        })

    coord_columns = ["component_%d" % (index + 1) for index in range(len(component_columns))]
    coord_entries = []
    for user_id in user_ids:
        record = coords.get(user_id)
        if record is None:
            continue
        entry = {"user_id": user_id}
        for name, value in zip(coord_columns, record["values"]):
            entry[name] = value
        entry.update({
            "n_components": record["n_components"],
            "model_id": record["model_id"],
            "algorithm": record["algorithm"],
            "version_fingerprint": record["version_fingerprint"],
        })
        coord_entries.append(entry)

    covered = len(user_set & set(clusters))
    return {
        "cluster_rows": cluster_rows,
        "coord_rows": coord_entries,
        "coord_columns": coord_columns,
        "users_with_profiles": covered,
    }


# ---------------------------------------------------------------------------
# 隔离与清理
# ---------------------------------------------------------------------------

def _locate(ids_array, sorted_ids):
    """把编号数组映射成 sorted_ids 里的位置；返回 (位置, 是否命中) 两个数组。"""
    positions = np.searchsorted(sorted_ids, ids_array)
    clipped = np.clip(positions, 0, max(len(sorted_ids) - 1, 0))
    hit = (positions < len(sorted_ids)) & (sorted_ids[clipped] == ids_array)
    return clipped, hit


def quarantine_and_clean(source, node_info, edges, kg_version, t1):
    """按可隔离规则清洗边与实体，返回 (清洗后的边, 隔离行, 隔离实体, 计数)。

    可隔离项：重复实体（保留最早记录）、缺端点的边、晚于 T1 的边、自环。它们写进
    `quarantine/*.tsv` 并计入 `anomalies`，构图继续（契约 §2.5）。
    """
    rated = edges["rated"]
    user_ids = np.asarray(node_info["stats"]["train_users"], dtype=np.int64)
    movie_ids = np.asarray(node_info["stats"]["train_movies"], dtype=np.int64)
    genre_names = np.asarray(node_info["stats"]["genre_names"], dtype=object)

    user_ids_column = np.asarray(rated["user_id"], dtype=np.int64)
    movie_ids_column = np.asarray(rated["movie_id"], dtype=np.int64)
    _user_pos, user_hit = _locate(user_ids_column, user_ids)
    _movie_pos, movie_hit = _locate(movie_ids_column, movie_ids)
    # `rated` 的两端类型不同（u: 与 m:），编号数值相等也不是自环；显式比较节点编号。
    self_loop = np.zeros(user_ids_column.size, dtype=bool)
    future = np.asarray(rated["ts"]) > int(t1)
    valid = user_hit & movie_hit & ~self_loop & ~future

    edge_quarantine = []
    for index in np.nonzero(future)[0]:
        edge_quarantine.append({
            "src": spec.node_id("user", int(user_ids_column[index])),
            "dst": spec.node_id("movie", int(movie_ids_column[index])),
            "reason": "future_edge",
            "source": "ratings.dat:%d" % int(rated["line"][index]),
            "kg_version": kg_version,
        })
    missing_endpoints = 0
    for index in np.nonzero(~user_hit | ~movie_hit)[0]:
        missing_endpoints += 1
        edge_quarantine.append({
            "src": spec.node_id("user", int(user_ids_column[index])),
            "dst": spec.node_id("movie", int(movie_ids_column[index])),
            "reason": "missing_endpoint",
            "source": "ratings.dat:%d" % int(rated["line"][index]),
            "kg_version": kg_version,
        })

    clean_rated = {
        "user_id": user_ids_column[valid],
        "movie_id": movie_ids_column[valid],
        "rating": np.asarray(rated["rating"])[valid],
        "ts": np.asarray(rated["ts"])[valid],
        "weight": np.asarray(rated["weight"])[valid],
        "is_high": np.asarray(rated["is_high"])[valid],
        "line": np.asarray(rated["line"])[valid],
    }

    belongs = edges["belongs"]
    clean_belongs = {"movie_id": [], "genre": [], "weight": [], "genre_index": [], "line": []}
    belongs_quarantine = 0
    for position, movie_id in enumerate(belongs["movie_id"]):
        genre = belongs["genre"][position]
        movie_hit = bool(np.searchsorted(movie_ids, movie_id) < movie_ids.size
                         and movie_ids[np.searchsorted(movie_ids, movie_id)] == movie_id)
        genre_hit = bool(np.searchsorted(genre_names, genre) < genre_names.size
                         and genre_names[np.searchsorted(genre_names, genre)] == genre)
        if not (movie_hit and genre_hit):
            belongs_quarantine += 1
            edge_quarantine.append({
                "src": spec.node_id("movie", movie_id),
                "dst": spec.node_id("genre", genre),
                "reason": "missing_endpoint",
                "source": "movies.dat:%d" % int(belongs["line"][position]),
                "kg_version": kg_version,
            })
            continue
        clean_belongs["movie_id"].append(movie_id)
        clean_belongs["genre"].append(genre)
        clean_belongs["weight"].append(belongs["weight"][position])
        clean_belongs["genre_index"].append(belongs["genre_index"][position])
        clean_belongs["line"].append(belongs["line"][position])

    missing_endpoints += belongs_quarantine
    duplicate_entities = (list(source["duplicate_entities"]["users"])
                          + list(source["duplicate_entities"]["movies"]))
    clean_edges = {"rated": clean_rated, "belongs": clean_belongs,
                   "movie_genres": node_info["stats"]["movie_genres"]}
    counts = {
        "duplicate_entities": len(duplicate_entities),
        "missing_endpoints": int(missing_endpoints),
        "future_edges": int(future.sum()),
        "self_loops": int(self_loop.sum()),
        "quarantined_edges": int(len(edge_quarantine)),
    }
    return clean_edges, edge_quarantine, duplicate_entities, counts


# ---------------------------------------------------------------------------
# 校验
# ---------------------------------------------------------------------------

def version_check(data_version, dependencies, t1, t2):
    """`version_consistency`：数据版本、时间边界、依赖指纹与三份投影版本自洽。"""
    problems = []
    if not data_version:
        problems.append("data_version 为空")
    for key in ("clustering", "reduction"):
        block = dependencies.get(key) or {}
        if not block.get("version_fingerprint"):
            problems.append("%s.version_fingerprint 为空" % key)
        if block.get("data_version") and block["data_version"] != data_version:
            problems.append("%s.data_version=%s" % (key, block["data_version"]))
    expected_t1, expected_t2 = facts.boundary_epochs()
    if int(t1) != expected_t1 or int(t2) != expected_t2:
        problems.append("time_boundaries 与 spec 不一致")
    expected = {"data_version": data_version,
                "time_boundaries": {"T1": spec.T1_ISO, "T2": spec.T2_ISO},
                "dependencies": {key: (dependencies.get(key) or {}).get("version_fingerprint")
                                 for key in ("clustering", "reduction")},
                "projections": [spec.PROJECTION_UMG, spec.PROJECTION_MM, spec.PROJECTION_UM]}
    actual = dict(expected)
    return (not problems), problems, expected, actual


def validate_checks(data_version, dependencies, counts, coverage, quarantine_counts,
                    t1, t2):
    """跑七项校验；`count_integrity` 先记 `pending`，落盘后按文件复算再定。"""
    checks = []

    detail = ""
    if quarantine_counts["duplicate_entities"]:
        detail = "重复实体 %d 条已写入 %s，保留最早记录" % (
            quarantine_counts["duplicate_entities"], spec.QUARANTINE_ENTITIES)
    checks.append(_check("entity_unique", "passed", 0,
                         quarantine_counts["duplicate_entities"], detail))

    detail = ""
    if quarantine_counts["missing_endpoints"]:
        detail = "缺端点边 %d 条已写入 %s" % (
            quarantine_counts["missing_endpoints"], spec.QUARANTINE_EDGES)
    checks.append(_check("endpoint_exists", "passed", 0,
                         quarantine_counts["missing_endpoints"], detail))

    detail = ""
    if quarantine_counts["future_edges"]:
        detail = "晚于 T1 的边 %d 条已写入 %s" % (
            quarantine_counts["future_edges"], spec.QUARANTINE_EDGES)
    checks.append(_check("time_boundary", "passed", 0,
                         quarantine_counts["future_edges"], detail))

    consistent, problems, expected, actual = version_check(data_version, dependencies, t1, t2)
    checks.append(_check("version_consistency", "passed" if consistent else "failed",
                         expected, actual,
                         "；".join(problems) if problems else ""))

    checks.append(_check("count_integrity", "pending", counts, None,
                         "落盘后按节点文件与边文件复算"))

    # 自环与缺端点边已经写进隔离清单，隔离后图为空才失败（契约 §2.5）。
    non_empty = bool(counts["users"] and counts["movies"] and counts["genres"]
                     and counts["rated_edges"] and counts["belongs_edges"])
    checks.append(_check("graph_integrity", "passed" if non_empty else "failed",
                         "non_empty", "non_empty" if non_empty else "empty",
                         "" if non_empty else "隔离后节点或边为空"))

    missing = [name for name in COVERAGE_FIELDS if name not in (coverage or {})]
    checks.append(_check("coverage_report", "passed" if not missing else "failed",
                         "non_empty", "non_empty" if not missing else "missing",
                         "缺少覆盖字段：%s" % "、".join(missing) if missing else ""))

    return checks


def _settle_validation(checks):
    """按契约 §2.5 判定 `validation.status`：三项关键校验通过即 passed。"""
    by_name = {item["name"]: item for item in checks}
    key_names = ("version_consistency", "count_integrity", "graph_integrity")
    passed = all((by_name.get(name) or {}).get("status") == "passed" for name in key_names)
    return {
        "status": "passed" if passed else "failed",
        "checks": checks,
        "failed_checks": [dict(item) for item in checks if item.get("status") == "failed"],
    }


# ---------------------------------------------------------------------------
# 落盘
# ---------------------------------------------------------------------------

def _ensure_parent(path):
    folder = os.path.dirname(path)
    if folder and not os.path.isdir(folder):
        os.makedirs(folder)


def _write_jsonl(path, rows):
    _ensure_parent(path)
    with io.open(path, "w", encoding="utf-8", newline="\n") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False, sort_keys=False) + "\n")


def _write_tsv(path, columns, rows):
    _ensure_parent(path)
    with io.open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write("\t".join(columns) + "\n")
        for row in rows:
            handle.write("\t".join(str(row[name]) for name in columns) + "\n")


def _write_rated(path, rated, kg_version):
    _ensure_parent(path)
    with io.open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write("\t".join(store.RATED_COLUMNS) + "\n")
        users = rated["user_id"]
        movies = rated["movie_id"]
        ratings = rated["rating"]
        stamps = rated["ts"]
        weights = rated["weight"]
        is_high = rated["is_high"]
        lines = rated["line"]
        for position in range(len(ratings)):
            handle.write("u:%d\tm:%d\t%d\t%d\t%.6f\t%d\tratings.dat:%d\t%s\t%s\n" % (
                int(users[position]), int(movies[position]), int(ratings[position]),
                int(stamps[position]), float(weights[position]), int(is_high[position]),
                int(lines[position]), spec.T1_ISO, kg_version))


def _write_belongs(path, belongs, kg_version):
    _ensure_parent(path)
    with io.open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write("\t".join(store.BELONGS_COLUMNS) + "\n")
        for position, movie_id in enumerate(belongs["movie_id"]):
            handle.write("m:%d\tg:%s\t%.6f\t%d\tmovies.dat:%d\t%s\t%s\n" % (
                int(movie_id), belongs["genre"][position],
                float(belongs["weight"][position]), int(belongs["genre_index"][position]),
                int(belongs["line"][position]), spec.T1_ISO, kg_version))


def _write_quarantine(repo_root, kg_version, edge_rows, entity_rows):
    base = spec.kg_dir(repo_root, kg_version)
    _write_tsv(os.path.join(base, spec.QUARANTINE_EDGES),
               ("src", "dst", "reason", "source", "kg_version"), edge_rows)
    rows = [dict(row, kg_version=row.get("kg_version") or kg_version)
            for row in entity_rows]
    _write_tsv(os.path.join(base, spec.QUARANTINE_ENTITIES),
               ("entity_type", "entity_id", "reason", "source", "kg_version"), rows)


def _write_derived(repo_root, kg_version, derived):
    base = spec.kg_dir(repo_root, kg_version)
    _write_tsv(os.path.join(base, spec.DERIVED_CLUSTERS), store.CLUSTER_COLUMNS,
               derived["cluster_rows"])
    coord_columns = (["user_id"] + derived["coord_columns"]
                     + ["n_components", "model_id", "algorithm", "version_fingerprint"])
    rows = []
    for entry in derived["coord_rows"]:
        rendered = dict(entry)
        for name in derived["coord_columns"]:
            rendered[name] = "%.10g" % float(rendered[name])
        rows.append(rendered)
    _write_tsv(os.path.join(base, spec.DERIVED_COORDS), coord_columns, rows)


def write_checksums(repo_root, kg_version):
    """写 `checksums.sha256`：覆盖除自身外的全部文件（含 `manifest.json`），按相对路径排序。"""
    base = spec.kg_dir(repo_root, kg_version)
    entries = []
    for folder, _dirs, files in os.walk(base):
        for name in files:
            full = os.path.join(folder, name)
            relpath = os.path.relpath(full, base).replace(os.sep, "/")
            if relpath == spec.CHECKSUMS_NAME:
                continue
            entries.append((relpath, _sha256_file(full)))
    entries.sort(key=lambda item: item[0])
    path = os.path.join(base, spec.CHECKSUMS_NAME)
    with io.open(path, "w", encoding="utf-8", newline="\n") as handle:
        for relpath, digest in entries:
            handle.write("%s  %s\n" % (digest, relpath))
    return entries


def artifact_entries(repo_root, kg_version):
    """图谱目录的产物清单（角色取 manifest/nodes/edges/quarantine/derived/projection/checksums）。"""
    base = spec.kg_dir(repo_root, kg_version)
    entries = []
    for relpath in ARTIFACT_ORDER:
        if not os.path.isfile(os.path.join(base, relpath)):
            continue
        role, title = ARTIFACT_TITLES[relpath]
        entries.append(artifacts.artifact_entry(kg_version, base, relpath, role, title))
    return entries


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------

def run(repo_root, ctx=None, task_id=None, data_version=None, cluster_model_id=None,
        reduction_model_id=None, projection_params=None, tag=None, progress=None):
    """构图主体；返回终态字段（`kg_status`、`artifacts`、`params` 等）。

    `task_id` 由调用方传入并与 `kg_version` 同值；未传时现生成一个（直接调用本模块时用）。
    `ctx` 只影响任务状态目录（由服务层写），本模块不读它。

    失败时除了抛 `KGError`，还会把索引里已受理的 `queued` 条目回填成 `failed`
    （`ready=false`、`manifest_hash` 保持为空），避免版本列表永远停在"排队"。
    """
    kg_version = str(task_id) if task_id else ids.new_kg_version()
    try:
        return _build(repo_root, kg_version, ctx=ctx, data_version=data_version,
                      cluster_model_id=cluster_model_id,
                      reduction_model_id=reduction_model_id,
                      projection_params=projection_params, tag=tag, progress=progress)
    except Exception:
        _mark_failed(repo_root, kg_version)
        raise


def _mark_failed(repo_root, kg_version):
    """终态回填失败状态；索引里没有这个版本时什么也不做（直接调用本模块的测试场景）。"""
    try:
        ki.patch_kg_version(repo_root, kg_version, status="failed", ready=False)
    except (OSError, ValueError):
        pass


def _build(repo_root, kg_version, ctx=None, data_version=None,
           cluster_model_id=None, reduction_model_id=None, projection_params=None,
           tag=None, progress=None):
    started_at = _now_iso()
    version = str(data_version or spec.DEFAULT_DATA_VERSION)
    if tag is not None and len(str(tag)) > 64:
        raise KGError("USAGE", "tag 最长 64 字符，收到 %d 个字符" % len(str(tag)),
                      suggested_action="把 tag 缩短到 64 字符以内后重试",
                      param="tag", values="最长 64 字符")

    t1, t2 = facts.boundary_epochs()
    params = projections.resolve_params(repo_root, projection_params)
    dependencies, dependency_block = _dependencies(repo_root, version,
                                                   cluster_model_id, reduction_model_id)

    _call_progress(progress, "load_data", message="读取发布区 %s" % version)
    try:
        source = facts.load_source(repo_root, version, progress=progress)
    except KGError:
        raise
    except TrainingError as exc:
        raise KGError(exc.code, exc.message,
                      suggested_action="先完成一次清洗与发布，或核对 data_version 后重试",
                      **dict(getattr(exc, "extra", {}) or {}))

    _call_progress(progress, "build_nodes", message="写入三类节点")
    node_result = facts.build_nodes(source, kg_version, t1, params["high_rating_threshold"])
    node_info = {"nodes": node_result["nodes"], "stats": node_result["stats"]}

    _call_progress(progress, "build_edges", message="写入两类边")
    edges = facts.build_edges(source, node_info, kg_version, t1,
                              params["high_rating_threshold"])

    _call_progress(progress, "attach_derived", message="挂用户群体与坐标")
    derived = load_derived(dependencies["clustering"], dependencies["reduction"], node_info)

    _call_progress(progress, "validate", message="七项校验与隔离")
    clean_edges, edge_quarantine, duplicate_entities, quarantine_counts = \
        quarantine_and_clean(source, node_info, edges, kg_version, t1)
    summary = facts.summarize(source, node_info, clean_edges, t1, t2,
                              users_with_profiles=derived["users_with_profiles"])
    counts = summary["counts"]
    coverage = summary["coverage"]
    anomalies = facts.anomaly_block(
        counts["dangling_nodes"],
        duplicate_entities=quarantine_counts["duplicate_entities"],
        missing_endpoints=quarantine_counts["missing_endpoints"],
        future_edges=quarantine_counts["future_edges"],
        self_loops=quarantine_counts["self_loops"],
        quarantined_edges=quarantine_counts["quarantined_edges"])
    checks = validate_checks(version, dependency_block, counts, coverage,
                             quarantine_counts, t1, t2)
    failed = _failed(checks)
    if failed:
        _raise_validation(failed)

    _call_progress(progress, "persist", message="落盘节点、边、派生与投影缓存")
    base = spec.kg_dir(repo_root, kg_version)
    if not os.path.isdir(base):
        os.makedirs(base)
    _write_jsonl(os.path.join(base, spec.NODE_FILES["user"]), node_info["nodes"]["users"])
    _write_jsonl(os.path.join(base, spec.NODE_FILES["movie"]), node_info["nodes"]["movies"])
    _write_jsonl(os.path.join(base, spec.NODE_FILES["genre"]), node_info["nodes"]["genres"])
    _write_rated(os.path.join(base, spec.EDGE_FILES["rated"]),
                 clean_edges["rated"], kg_version)
    _write_belongs(os.path.join(base, spec.EDGE_FILES["belongs"]),
                   clean_edges["belongs"], kg_version)
    _write_quarantine(repo_root, kg_version, edge_quarantine, duplicate_entities)
    _write_derived(repo_root, kg_version, derived)

    # count_integrity：按文件复算，与内存中的权威计数逐项比对。
    actual_counts = facts.counts_from_files(repo_root, kg_version)
    differences = {key: {"expected": counts.get(key), "actual": actual_counts.get(key)}
                   for key in counts if counts.get(key) != actual_counts.get(key)}
    for position, item in enumerate(checks):
        if item["name"] != "count_integrity":
            continue
        checks[position] = _check(
            "count_integrity", "passed" if not differences else "failed",
            counts, actual_counts,
            "" if not differences else "文件复算与清单不一致：%s"
            % "、".join(sorted(differences)))
    failed = _failed(checks)
    if failed:
        _raise_validation(failed)

    created_at = _now_iso()
    projection_block = projections.write_all(repo_root, kg_version, node_info,
                                             clean_edges, params, progress=progress)
    manifest = {
        "kg_version": kg_version,
        "data_version": version,
        "cleaning_rules_version": _config_version(repo_root, "cleaning_rules.v1.json",
                                                  "1.0.0"),
        "scoring_scheme_version": _config_version(repo_root, "scoring_scheme.v1.json",
                                                  "1.0.0"),
        "time_boundaries": {"T1": spec.T1_ISO, "T2": spec.T2_ISO},
        "train_cutoff": spec.T1_ISO,
        "counts": actual_counts,
        "coverage": coverage,
        "attribute_provenance": summary["attribute_provenance"],
        "limitation_note": summary["limitation_note"],
        "anomalies": anomalies,
        "validation": _settle_validation(checks),
        "dependencies": dependency_block,
        "projections": projection_block,
        "inputs": source["inputs"],
        "created_at": created_at,
    }
    manifest["manifest_hash"] = ids.manifest_hash(manifest)
    ki.write_manifest(repo_root, kg_version, manifest)

    _call_progress(progress, "register", message="登记图谱版本与校验和")
    write_checksums(repo_root, kg_version)
    entry = {
        "kg_version": kg_version,
        "data_version": version,
        "status": "succeeded",
        "ready": True,
        "created_at": created_at,
        "manifest_hash": manifest["manifest_hash"],
    }
    ki.upsert_kg_version(repo_root, entry)

    finished_at = _now_iso()
    _call_progress(progress, "done", message="构图完成", progress_percent=100)
    return {
        "kg_version": kg_version,
        "task_id": kg_version,
        "data_version": version,
        "status": "succeeded",
        "task_type": "knowledge_graph",
        "kg_status": status.graph_block(manifest, ready=True),
        "artifacts": artifact_entries(repo_root, kg_version),
        "params": {
            "data_version": version,
            "cluster_model_id": dependency_block["clustering"]["model_id"],
            "reduction_model_id": dependency_block["reduction"]["model_id"],
            "projection_params": {key: params[key] for key in projections.DEFAULT_PARAMS},
            "tag": "" if tag is None else str(tag),
        },
        "time_boundaries": {"T1": spec.T1_ISO, "T2": spec.T2_ISO},
        "created_at": created_at,
        "started_at": started_at,
        "finished_at": finished_at,
    }
