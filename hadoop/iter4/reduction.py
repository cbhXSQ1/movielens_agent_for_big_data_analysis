# -*- coding: utf-8 -*-
"""iter4/reduction.py —— 任务 2.1 / 2.2 的单类降维评估。

固定口径：
  * 拟合集用户训练 PCA，候选维数 2/4/6/8/10/12；
  * 原始空间与降维空间各检索前 10 近邻（距离并列按用户编号升序）；
  * 近邻保留率 = 两份名单交集数 / 10，再对查询取平均；
  * 选「累计解释方差 ≥80% 且验证保留率 ≥80%」的最小维数，无候选达标保留 18 维；
  * 测试集固定维数复评；等距抽查最多 32 人，保留近邻 <8 标回退候选。
"""

import time

import numpy as np
from sklearn.decomposition import PCA
from sklearn.metrics.pairwise import pairwise_distances

from . import config, data


def _round(value, digits=6):
    return round(float(value), digits)


def _topk_ids(distances, library_ids, k):
    """每行取距离最小的 k 个库用户编号；距离并列按用户编号升序。"""
    k = min(int(k), len(library_ids))
    out = []
    for row in distances:
        order = np.lexsort((library_ids, row))[:k]
        out.append(library_ids[order])
    return out


def _retention(query, library, query_ids, library_ids, k, pca=None):
    """近邻保留率与逐查询保留数（原始空间 vs 降维空间）。

    `pca` 为 None 时两个空间相同，保留率恒为 1（用于 18 维兜底）。
    """
    if len(library_ids) == 0 or len(query_ids) == 0:
        empty = np.zeros(len(query_ids), dtype=np.int64)
        return 0.0, empty, [], []
    base_dist = pairwise_distances(query, library, metric="euclidean")
    base_lists = _topk_ids(base_dist, library_ids, k)
    if pca is None:
        reduced_lists = base_lists
    else:
        q_low = pca.transform(query)
        l_low = pca.transform(library)
        low_dist = pairwise_distances(q_low, l_low, metric="euclidean")
        reduced_lists = _topk_ids(low_dist, library_ids, k)
    counts = np.asarray(
        [len(set(a.tolist()) & set(b.tolist()))
         for a, b in zip(base_lists, reduced_lists)], dtype=np.int64)
    return float(counts.mean() / float(k)), counts, base_lists, reduced_lists


def _rmse(pca, matrix):
    if len(matrix) == 0:
        return 0.0
    low = pca.transform(matrix)
    rec = pca.inverse_transform(low)
    return float(np.sqrt(np.mean((np.asarray(matrix, dtype=np.float64)
                                  - np.asarray(rec, dtype=np.float64)) ** 2)))


def _fit_pca(matrix, dim):
    dim = int(min(dim, matrix.shape[1], max(1, matrix.shape[0])))
    model = PCA(n_components=dim, svd_solver="full", random_state=42)
    model.fit(matrix)
    return model


def _sample_positions(n, limit=None):
    """等距抽查下标：m>1 时 floor(i(n-1)/(m-1))；m=1 取 0。"""
    limit = config.SAMPLE_LIMIT if limit is None else int(limit)
    m = min(int(limit), int(n))
    if m <= 0:
        return []
    if m == 1:
        return [0]
    return [int(np.floor(i * (n - 1) / (m - 1))) for i in range(m)]


def evaluate_genre(prepared, genre):
    """对一个类型完整跑一遍降维评估，返回报告 dict。"""
    started = time.time()
    genre = config.ensure_genre(genre)
    profile = prepared["profile"]
    parts = data.genre_split(prepared, genre)
    fit_idx = parts["fit"]["index"]
    valid_idx = parts["valid"]["index"]
    test_idx = parts["test"]["index"]
    if len(fit_idx) < 3 or len(valid_idx) < 1:
        raise ValueError("类型 %s 的拟合/验证用户不足（fit=%d, valid=%d），"
                         "无法完成降维评估"
                         % (genre, len(fit_idx), len(valid_idx)))

    x_fit = profile["matrix"][fit_idx]
    x_valid = profile["matrix"][valid_idx]
    x_test = profile["matrix"][test_idx]
    fit_ids = profile["user_ids"][fit_idx]
    valid_ids = profile["user_ids"][valid_idx]
    test_ids = profile["user_ids"][test_idx]

    candidates = []
    for dim in config.PCA_DIMS:
        pca = _fit_pca(x_fit, dim)
        actual = int(pca.n_components_)
        explained = float(np.sum(pca.explained_variance_ratio_))
        retention, _, _, _ = _retention(x_valid, x_fit, valid_ids, fit_ids,
                                        config.NEIGHBOR_K, pca=pca)
        candidates.append({
            "dim": actual,
            "explained_variance": _round(explained, 6),
            "validation_retention": _round(retention, 6),
            "validation_rmse": _round(_rmse(pca, x_valid), 6),
        })

    chosen = None
    for item in candidates:
        if (item["explained_variance"] >= config.TARGET_EXPLAINED
                and item["validation_retention"] >= config.TARGET_RETENTION):
            chosen = item["dim"]
            break
    if chosen is None:
        chosen = 18

    if chosen >= profile["matrix"].shape[1]:
        pca = None
        test_retention, test_counts, base_lists, low_lists = _retention(
            x_test, x_fit, test_ids, fit_ids, config.NEIGHBOR_K, pca=None)
        test_rmse = _rmse(_fit_pca(x_fit, profile["matrix"].shape[1]), x_test)
        chosen_actual = profile["matrix"].shape[1]
    else:
        pca = _fit_pca(x_fit, chosen)
        chosen_actual = int(pca.n_components_)
        test_retention, test_counts, base_lists, low_lists = _retention(
            x_test, x_fit, test_ids, fit_ids, config.NEIGHBOR_K, pca=pca)
        test_rmse = _rmse(pca, x_test)

    positions = _sample_positions(len(test_idx))
    sampled = []
    fallback = []
    for pos in positions:
        uid = int(test_ids[pos])
        kept = int(test_counts[pos])
        record = {
            "user_id": uid,
            "retained": kept,
            "original_neighbors": base_lists[pos].tolist(),
            "reduced_neighbors": low_lists[pos].tolist(),
        }
        sampled.append(record)
        if kept < config.FALLBACK_RETENTION:
            fallback.append(record)

    worst = None
    if sampled:
        worst = min(sampled, key=lambda item: (item["retained"], item["user_id"]))
        worst = {"user_id": worst["user_id"], "retained": worst["retained"]}

    status = "通过" if test_retention >= config.TARGET_RETENTION else "需复核"
    report = {
        "ok": True,
        "task": "2.1",
        "genre": genre,
        "counts": {"fit": int(len(fit_idx)), "valid": int(len(valid_idx)),
                   "test": int(len(test_idx))},
        "candidates": candidates,
        "selected_dim": int(chosen_actual),
        "compression_ratio": _round(1.0 - float(chosen_actual)
                                    / float(profile["matrix"].shape[1]), 6),
        "test": {
            "retention": _round(test_retention, 6),
            "rmse": _round(test_rmse, 6),
            "status": status,
        },
        "test_metrics_note": ("全测试集指标；抽查统计见 sample"),
        "fallback_candidates": len(fallback),
        "sample": {
            "count": len(sampled),
            "worst_user_id": worst["user_id"] if worst else None,
            "worst_retained": worst["retained"] if worst else None,
            "details": sampled,
        },
        "params": {
            "candidate_dims": list(config.PCA_DIMS),
            "neighbor_k": int(config.NEIGHBOR_K),
            "target_explained": float(config.TARGET_EXPLAINED),
            "target_retention": float(config.TARGET_RETENTION),
            "fallback_retention": int(config.FALLBACK_RETENTION),
            "sample_limit": int(config.SAMPLE_LIMIT),
            "split_seed": int(config.SPLIT_SEED),
            "t1_epoch": int(config.T1_EPOCH),
        },
        "elapsed_sec": _round(time.time() - started, 3),
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    return report


def run(genre, directory=None):
    """独立入口：读缓存（必要时构造）后跑一个类型。"""
    prepared = data.load_prepared(directory)
    return evaluate_genre(prepared, genre)
