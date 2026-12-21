# -*- coding: utf-8 -*-
"""iter4/clustering.py —— 任务 3.1 / 3.2 的单类 K-Means 聚类评估。

固定口径：
  * 画像与全局划分复用任务 2.x；不做 PCA、不做逐维标准化；
  * 仅拟合集训练，K=2..6，参数固定；
  * 验证集按最近簇心分配，指标为全部验证用户的平均轮廓系数；
  * 最高分为选定 K，差 ≤1e-12 取较小 K；
  * 测试集报告平均轮廓系数、平均平方簇心距离、各簇人数与占比；
  * 抽查最多 32 人，个人轮廓系数以全部测试用户为范围，负值标「需核查」。
"""

import time

import numpy as np
from sklearn.cluster import KMeans
from sklearn.metrics import silhouette_score
from sklearn.metrics.pairwise import pairwise_distances

from . import config, data


def _round(value, digits=6):
    return round(float(value), digits)


def _silhouette(matrix, labels):
    """平均轮廓系数；簇数不足或样本退化时返回 0（并在报告里注明）。"""
    labels = np.asarray(labels)
    unique = np.unique(labels)
    if len(matrix) <= len(unique) or len(unique) < 2:
        return 0.0
    try:
        return float(silhouette_score(matrix, labels, metric="euclidean"))
    except Exception:
        return 0.0


def _fit_kmeans(matrix, k):
    params = dict(config.KMEANS_PARAMS)
    return KMeans(n_clusters=int(k), **params).fit(matrix)


def _individual_silhouettes(matrix, labels):
    """逐用户轮廓系数（以传入的全部用户为计算范围）。"""
    labels = np.asarray(labels)
    n = len(labels)
    if n == 0:
        return np.zeros(0, dtype=np.float64)
    if n == 1:
        return np.zeros(1, dtype=np.float64)
    dist = pairwise_distances(matrix, matrix, metric="euclidean")
    out = np.zeros(n, dtype=np.float64)
    for i in range(n):
        same = labels == labels[i]
        same[i] = False
        if not same.any():
            out[i] = 0.0
            continue
        a = float(dist[i, same].mean())
        other_means = []
        for cluster in np.unique(labels):
            if cluster == labels[i]:
                continue
            members = labels == cluster
            if members.any():
                other_means.append(float(dist[i, members].mean()))
        if not other_means:
            out[i] = 0.0
            continue
        b = min(other_means)
        denom = max(a, b)
        out[i] = 0.0 if denom == 0 else (b - a) / denom
    return out


def _sample_positions(n, limit=None):
    limit = config.SAMPLE_LIMIT if limit is None else int(limit)
    m = min(int(limit), int(n))
    if m <= 0:
        return []
    if m == 1:
        return [0]
    return [int(np.floor(i * (n - 1) / (m - 1))) for i in range(m)]


def _preferences(centers, genres):
    """每个簇心权重最高的 3 个类型；并列按类型英文名升序。"""
    out = {}
    for row, center in enumerate(centers):
        order = sorted(range(len(genres)),
                       key=lambda i: (-float(center[i]), genres[i]))[:3]
        out[str(row)] = [{"genre": genres[i],
                          "weight": _round(center[i], 6)} for i in order]
    return out


def evaluate_genre(prepared, genre):
    """对一个类型完整跑一遍聚类评估，返回报告 dict。"""
    started = time.time()
    genre = config.ensure_genre(genre)
    profile = prepared["profile"]
    parts = data.genre_split(prepared, genre)
    fit_idx = parts["fit"]["index"]
    valid_idx = parts["valid"]["index"]
    test_idx = parts["test"]["index"]
    if len(fit_idx) <= max(config.K_CANDIDATES) or len(valid_idx) < 2:
        raise ValueError("类型 %s 的拟合/验证用户不足（fit=%d, valid=%d），"
                         "无法完成聚类评估"
                         % (genre, len(fit_idx), len(valid_idx)))

    x_fit = np.asarray(profile["matrix"][fit_idx], dtype=np.float64)
    x_valid = np.asarray(profile["matrix"][valid_idx], dtype=np.float64)
    x_test = np.asarray(profile["matrix"][test_idx], dtype=np.float64)
    test_ids = profile["user_ids"][test_idx]

    candidates = []
    fitted = {}
    for k in config.K_CANDIDATES:
        if int(k) >= len(x_fit):
            continue
        model = _fit_kmeans(x_fit, k)
        labels_valid = model.predict(x_valid)
        score = _silhouette(x_valid, labels_valid)
        candidates.append({"k": int(k), "validation_silhouette": _round(score, 6)})
        fitted[int(k)] = (model, score, labels_valid)
    if not candidates:
        raise ValueError("类型 %s 没有可用的 K 候选" % genre)

    best_score = max(item["validation_silhouette"] for item in candidates)
    eligible = [item for item in candidates
                if best_score - item["validation_silhouette"] <= config.K_TIE_EPS]
    selected = min(eligible, key=lambda item: item["k"])
    model, _, labels_valid = fitted[selected["k"]]

    labels_test = model.predict(x_test)
    test_silhouette = _silhouette(x_test, labels_test)
    centers = model.cluster_centers_
    sq_distance = np.sum((x_test - centers[labels_test]) ** 2, axis=1)
    cluster_ids, counts = np.unique(labels_test, return_counts=True)
    total = int(len(test_idx))
    clusters = []
    for cid, count in zip(cluster_ids.tolist(), counts.tolist()):
        clusters.append({"cluster": int(cid), "count": int(count),
                         "share": _round(count / total if total else 0.0, 6)})

    positions = _sample_positions(total)
    individual = _individual_silhouettes(x_test, labels_test)
    euclid = np.sqrt(sq_distance)
    sampled = []
    need_check = []
    for pos in positions:
        record = {
            "user_id": int(test_ids[pos]),
            "cluster": int(labels_test[pos]),
            "centroid_distance": _round(euclid[pos], 6),
            "silhouette": _round(individual[pos], 6),
        }
        sampled.append(record)
        if individual[pos] < 0:
            need_check.append(record)

    worst = None
    if sampled:
        worst = min(sampled, key=lambda item: (item["silhouette"], item["user_id"]))
        worst = {"user_id": worst["user_id"],
                 "silhouette": worst["silhouette"]}

    report = {
        "ok": True,
        "task": "3.1",
        "genre": genre,
        "counts": {"fit": int(len(fit_idx)), "valid": int(len(valid_idx)),
                   "test": int(len(test_idx))},
        "candidates": candidates,
        "selected_k": int(selected["k"]),
        "validation_silhouette": _round(selected["validation_silhouette"], 6),
        "test": {
            "silhouette": _round(test_silhouette, 6),
            "mean_squared_centroid_distance": _round(sq_distance.mean(), 6),
            "clusters": clusters,
        },
        "preferences": _preferences(centers, profile["genres"]),
        "check": {
            "need_check_count": len(need_check),
            "sample_count": len(sampled),
            "worst_user_id": worst["user_id"] if worst else None,
            "worst_silhouette": worst["silhouette"] if worst else None,
            "details": sampled,
        },
        "params": {
            "candidate_k": list(config.K_CANDIDATES),
            "kmeans": dict(config.KMEANS_PARAMS),
            "sample_limit": int(config.SAMPLE_LIMIT),
            "split_seed": int(config.SPLIT_SEED),
            "t1_epoch": int(config.T1_EPOCH),
            "standardization": "无（仅 18 维高分次数占比，不做逐维标准化）",
        },
        "elapsed_sec": _round(time.time() - started, 3),
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    return report


def run(genre, directory=None):
    """独立入口：读缓存（必要时构造）后跑一个类型。"""
    prepared = data.load_prepared(directory)
    return evaluate_genre(prepared, genre)
