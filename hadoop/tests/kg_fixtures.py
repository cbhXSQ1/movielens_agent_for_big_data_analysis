# -*- coding: utf-8 -*-
"""tests/kg_fixtures.py —— 知识图谱的测试夹具：一份可手算的小图谱。

四个分析模块（推荐、社区、排序、查询）的测试都用这一份夹具，好处是"同一张图、同一批
数字"，跨模块对不上时立刻能看出来。规模压到能手算：4 位用户、5 部电影、3 个类型。

图谱内容（`kg-test-0001`）：

  用户 u:1…u:4；电影 m:1…m:5；类型 g:A、g:B、g:C。
  评分边：u:1→m:1(5)、u:1→m:2(4)、u:2→m:1(5)、u:2→m:3(4)、u:3→m:2(3)、
          u:3→m:4(5)、u:4→m:3(4)、u:4→m:5(2)。括号内是评分。
  类型边：m:1→A、m:1→B；m:2→A；m:3→B；m:4→C；m:5→A。

高评分阈值取 4，因此高评分边为评分 ≥4 的六条。两份投影按契约公式现算：
`proj-umg-v1` 是三类节点上的转移概率，`proj-mm-v1` 是电影之间的余弦相似度。
"""

import io
import json
import os

import numpy as np
from scipy import sparse

from kg import artifacts, cache, ids, ki, spec, store

KG_VERSION = "kg-test-0001"
DATA_VERSION = "ml1m-clean-v1"
HIGH = 4
RELATION_WEIGHT = 0.7

USERS = [
    {"user_id": 1, "gender": "M", "age": 25, "occupation": 12, "zip": "10001"},
    {"user_id": 2, "gender": "F", "age": 35, "occupation": 7, "zip": "20002"},
    {"user_id": 3, "gender": "M", "age": 45, "occupation": 3, "zip": "30003"},
    {"user_id": 4, "gender": "F", "age": 18, "occupation": 20, "zip": "40004"},
]
MOVIES = [
    {"movie_id": 1, "title": "Alpha Action (1995)", "genres": ["A", "B"]},
    {"movie_id": 2, "title": "Beta Drama (1996)", "genres": ["A"]},
    {"movie_id": 3, "title": "Gamma Comedy (1997)", "genres": ["B"]},
    {"movie_id": 4, "title": "Delta Crime (1998)", "genres": ["C"]},
    {"movie_id": 5, "title": "Epsilon Western (1999)", "genres": ["A"]},
]
GENRES = ["A", "B", "C"]
#: (用户, 电影, 评分, 时间戳)
RATINGS = [
    (1, 1, 5, 978300760), (1, 2, 4, 978301000),
    (2, 1, 5, 978302000), (2, 3, 4, 978303000),
    (3, 2, 3, 978304000), (3, 4, 5, 978305000),
    (4, 3, 4, 978306000), (4, 5, 2, 978307000),
]


def _node_ids():
    users = [spec.node_id("user", item["user_id"]) for item in USERS]
    movies = [spec.node_id("movie", item["movie_id"]) for item in MOVIES]
    genres = [spec.node_id("genre", name) for name in GENRES]
    return users, movies, genres


def _write_jsonl(path, rows):
    folder = os.path.dirname(path)
    if folder and not os.path.isdir(folder):
        os.makedirs(folder)
    with io.open(path, "w", encoding="utf-8", newline="\n") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")


def _write_tsv(path, columns, rows):
    folder = os.path.dirname(path)
    if folder and not os.path.isdir(folder):
        os.makedirs(folder)
    with io.open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write("\t".join(columns) + "\n")
        for row in rows:
            handle.write("\t".join(str(row[c]) for c in columns) + "\n")


def _transition_matrix():
    """按契约 §3.1 现算 `proj-umg-v1`：用户→电影按高分边权归一，电影→用户与类型按 0.7 分配。"""
    users, movies, genres = _node_ids()
    index = {node: position for position, node in enumerate(users + movies + genres)}
    size = len(index)
    high = [(u, m, r) for (u, m, r, _ts) in RATINGS if r >= HIGH]
    weight = {(u, m): r - HIGH + 1 for (u, m, r) in high}
    movie_genres = {item["movie_id"]: item["genres"] for item in MOVIES}
    rows, cols, values = [], [], []

    def add(src, dst, value):
        rows.append(index[src]); cols.append(index[dst]); values.append(value)

    user_out = {}
    for (u, m), w in weight.items():
        user_out[u] = user_out.get(u, 0.0) + w
    for (u, m), w in weight.items():
        add(spec.node_id("user", u), spec.node_id("movie", m), w / user_out[u])

    movie_in = {}
    for (u, m), w in weight.items():
        movie_in[m] = movie_in.get(m, 0.0) + w
    for (u, m), w in weight.items():
        node_m = spec.node_id("movie", m)
        total = movie_in.get(m, 0.0)
        if total > 0:
            add(node_m, spec.node_id("user", u), RELATION_WEIGHT * w / total)
    for item in MOVIES:
        node_m = spec.node_id("movie", item["movie_id"])
        names = item["genres"]
        if names and movie_in.get(item["movie_id"], 0.0) > 0:
            for name in names:
                add(node_m, spec.node_id("genre", name), (1 - RELATION_WEIGHT) / len(names))
        elif names:
            for name in names:
                add(node_m, spec.node_id("genre", name), 1.0 / len(names))
    members = {name: [] for name in GENRES}
    for item in MOVIES:
        for name in item["genres"]:
            members[name].append(spec.node_id("movie", item["movie_id"]))
    for name, node_ids in members.items():
        for node_m in node_ids:
            add(spec.node_id("genre", name), node_m, 1.0 / len(node_ids))
    return sparse.csr_matrix((values, (rows, cols)), shape=(size, size)), users + movies + genres


def _similarity_matrix():
    """按契约 §3.2 现算 `proj-mm-v1`：共同高评分用户的余弦，阈值内按对称并集写无向边。"""
    high_users = {}
    for (u, m, r, _ts) in RATINGS:
        if r >= HIGH:
            high_users.setdefault(m, set()).add(u)
    movies = sorted(high_users)
    index = {movie: position for position, movie in enumerate(movies)}
    rows, cols, values = [], [], []
    for left in movies:
        for right in movies:
            if left >= right:
                continue
            common = high_users[left] & high_users[right]
            if not common:
                continue
            score = len(common) / (len(high_users[left]) * len(high_users[right])) ** 0.5
            if score <= 0:
                continue
            rows += [index[left], index[right]]
            cols += [index[right], index[left]]
            values += [score, score]
    matrix = sparse.csr_matrix((values, (rows, cols)), shape=(len(movies), len(movies)))
    return matrix, [spec.node_id("movie", movie) for movie in movies]


def build(repo_root):
    """在 `repo_root` 下落一份完整图谱与索引，返回编号与路径，供测试断言使用。"""
    kg_root = spec.kg_dir(repo_root, KG_VERSION)
    users, movies, genres = _node_ids()

    user_rows = []
    for item in USERS:
        rated = [r for (u, _m, r, _ts) in RATINGS if u == item["user_id"]]
        high = [r for r in rated if r >= HIGH]
        user_rows.append({
            "node_id": spec.node_id("user", item["user_id"]),
            "user_id": item["user_id"],
            "gender": item["gender"], "age": item["age"],
            "occupation": item["occupation"], "zip": item["zip"],
            "train_rating_count": len(rated), "train_high_count": len(high),
            "train_avg_rating": round(sum(rated) / len(rated), 4) if rated else 0.0,
            "last_active_ts": max((ts for (u, _m, _r, ts) in RATINGS
                                   if u == item["user_id"]), default=0),
            "recency_days": 0,
            "source": "users.dat:%d" % item["user_id"],
            "train_cutoff": spec.T1_ISO, "kg_version": KG_VERSION,
        })
    movie_rows = []
    for item in MOVIES:
        rated = [(r, ts) for (u, m, r, ts) in RATINGS if m == item["movie_id"]]
        high = [r for (r, _ts) in rated if r >= HIGH]
        movie_rows.append({
            "node_id": spec.node_id("movie", item["movie_id"]),
            "movie_id": item["movie_id"], "title": item["title"],
            "genres": item["genres"],
            "train_rating_count": len(rated), "train_high_count": len(high),
            "train_avg_rating": round(sum(r for r, _ in rated) / len(rated), 4) if rated else 0.0,
            "first_ts": min((ts for _r, ts in rated), default=0),
            "last_ts": max((ts for _r, ts in rated), default=0),
            "source": "movies.dat:%d" % item["movie_id"],
            "train_cutoff": spec.T1_ISO, "kg_version": KG_VERSION,
        })
    genre_rows = []
    for name in GENRES:
        members = [item for item in MOVIES if name in item["genres"]]
        genre_rows.append({
            "node_id": spec.node_id("genre", name), "genre": name,
            "train_movie_count": len(members), "train_high_weight_share": 0.25,
            "source": "movies.dat", "train_cutoff": spec.T1_ISO, "kg_version": KG_VERSION,
        })

    _write_jsonl(os.path.join(kg_root, spec.NODE_FILES["user"]), user_rows)
    _write_jsonl(os.path.join(kg_root, spec.NODE_FILES["movie"]), movie_rows)
    _write_jsonl(os.path.join(kg_root, spec.NODE_FILES["genre"]), genre_rows)

    rated_rows = []
    for position, (u, m, r, ts) in enumerate(RATINGS, start=1):
        rated_rows.append({
            "src": spec.node_id("user", u), "dst": spec.node_id("movie", m),
            "rating": r, "ts": ts, "weight": max(0, r - HIGH + 1),
            "is_high": 1 if r >= HIGH else 0,
            "source": "ratings.dat:%d" % position,
            "train_cutoff": spec.T1_ISO, "kg_version": KG_VERSION,
        })
    _write_tsv(os.path.join(kg_root, spec.EDGE_FILES["rated"]),
               store.RATED_COLUMNS, rated_rows)

    belongs_rows = []
    for item in MOVIES:
        names = item["genres"]
        for position, name in enumerate(names):
            belongs_rows.append({
                "src": spec.node_id("movie", item["movie_id"]),
                "dst": spec.node_id("genre", name),
                "weight": round(1.0 / len(names), 6), "genre_index": position,
                "source": "movies.dat:%d" % item["movie_id"],
                "train_cutoff": spec.T1_ISO, "kg_version": KG_VERSION,
            })
    _write_tsv(os.path.join(kg_root, spec.EDGE_FILES["belongs"]),
               store.BELONGS_COLUMNS, belongs_rows)

    cluster_rows = [{"user_id": item["user_id"], "cluster_id": item["user_id"] % 2,
                     "cluster_label": "群体%d" % (item["user_id"] % 2), "k": 2,
                     "model_id": "ml-test-cluster", "algorithm": "kmeans",
                     "version_fingerprint": "deadbeef"} for item in USERS]
    _write_tsv(os.path.join(kg_root, spec.DERIVED_CLUSTERS),
               store.CLUSTER_COLUMNS, cluster_rows)

    coord_rows = []
    for item in [{"user_id": item["user_id"]} for item in USERS]:
        row = dict(item)
        row.update({"component_1": 0.5, "component_2": -0.5, "n_components": 2,
                    "model_id": "ml-test-reduce", "algorithm": "pca",
                    "version_fingerprint": "cafebabe"})
        coord_rows.append(row)
    coord_columns = ("user_id", "component_1", "component_2", "n_components",
                     "model_id", "algorithm", "version_fingerprint")
    _write_tsv(os.path.join(kg_root, spec.DERIVED_COORDS), coord_columns, coord_rows)

    umg_matrix, umg_ids = _transition_matrix()
    cache.write_matrix(cache.projection_path(repo_root, KG_VERSION, spec.PROJECTION_UMG),
                       umg_matrix, umg_ids,
                       {"relation_weight": RELATION_WEIGHT, "high_rating_threshold": HIGH})
    mm_matrix, mm_ids = _similarity_matrix()
    cache.write_matrix(cache.projection_path(repo_root, KG_VERSION, spec.PROJECTION_MM),
                       mm_matrix, mm_ids,
                       {"mm_top_k": 50, "mm_min_similarity": 0.01,
                        "min_support": 0, "high_rating_threshold": HIGH})

    manifest = {
        "kg_version": KG_VERSION, "data_version": DATA_VERSION,
        "cleaning_rules_version": "1.0.0", "scoring_scheme_version": "1.0.0",
        "time_boundaries": {"T1": spec.T1_ISO, "T2": spec.T2_ISO},
        "train_cutoff": spec.T1_ISO,
        "counts": {"users": len(USERS), "movies": len(MOVIES), "genres": len(GENRES),
                   "rated_edges": len(RATINGS),
                   "high_rated_edges": sum(1 for (_u, _m, r, _t) in RATINGS if r >= HIGH),
                   "belongs_edges": len(belongs_rows), "dangling_nodes": 0},
        "coverage": {"users_total": len(USERS), "movies_total": len(MOVIES)},
        "attribute_provenance": {"gender": {"method": "self_reported", "source": "users.dat",
                                            "column": 2}},
        "limitation_note": "用户属性由用户自行填写",
        "anomalies": {"duplicate_entities": 0, "missing_endpoints": 0, "future_edges": 0,
                      "self_loops": 0, "quarantined_edges": 0, "nodes_without_edges": 0},
        "validation": {"status": "passed", "checks": [], "failed_checks": []},
        "dependencies": {"clustering": {"model_id": "ml-test-cluster"},
                         "reduction": {"model_id": "ml-test-reduce"}},
        "projections": {
            spec.PROJECTION_UMG: {"status": "ready", "kind": "cached",
                                  "params": {"relation_weight": RELATION_WEIGHT,
                                             "high_rating_threshold": HIGH},
                                  "cache_file": spec.PROJECTION_FILES[spec.PROJECTION_UMG],
                                  "cache_sha256": "0" * 64,
                                  "node_count": len(umg_ids), "edge_count": umg_matrix.nnz},
            spec.PROJECTION_MM: {"status": "ready", "kind": "cached",
                                 "params": {"mm_top_k": 50, "mm_min_similarity": 0.01,
                                            "min_support": 0, "high_rating_threshold": HIGH},
                                 "cache_file": spec.PROJECTION_FILES[spec.PROJECTION_MM],
                                 "cache_sha256": "0" * 64,
                                 "node_count": len(mm_ids), "edge_count": mm_matrix.nnz // 2},
            spec.PROJECTION_UM: {"status": "ready", "kind": "logical", "params": {},
                                 "cache_file": None, "cache_sha256": None},
        },
        "inputs": {"ratings": {"rows": len(RATINGS)}},
    }
    manifest["manifest_hash"] = ids.manifest_hash(manifest)
    ki.write_manifest(repo_root, KG_VERSION, manifest)
    ki.upsert_kg_version(repo_root, {
        "kg_version": KG_VERSION, "data_version": DATA_VERSION,
        "status": "succeeded", "ready": True,
        "created_at": "2026-12-01T00:00:00Z", "manifest_hash": manifest["manifest_hash"]})
    return {"repo_root": repo_root, "kg_version": KG_VERSION,
            "data_version": DATA_VERSION, "users": users, "movies": movies,
            "genres": genres, "manifest": manifest}
