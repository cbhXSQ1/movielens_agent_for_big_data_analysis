# -*- coding: utf-8 -*-
"""iter4/tasks.py —— 两个单类工具的对外入口与结果落盘。

工具只接收一个电影类型：
  * `iter4_reduce_genre(genre)`  → 任务 2.1 的完整降维报告；
  * `iter4_cluster_genre(genre)` → 任务 3.1 的完整聚类报告。

**不提供**一次处理全部类型的批量工具；批量必须由调用方循环十次。
"""

import json
import os
import time

from . import clustering, config, data, reduction

TOOL_REDUCE = "iter4_reduce_genre"
TOOL_CLUSTER = "iter4_cluster_genre"
TOOL_NAMES = (TOOL_REDUCE, TOOL_CLUSTER)


def _result_path(task, genre):
    folder = "reduction" if task == "2.1" else "clustering"
    return os.path.join(config.RESULT_ROOT, folder, "%s.json" % genre)


def _save(report):
    path = _result_path(report["task"], report["genre"])
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(report, fh, ensure_ascii=False, indent=2)
    report["saved_to"] = os.path.relpath(path, config.REPO_ROOT).replace("\\", "/")
    return report


def prepare(directory=None, force=False):
    """构造（或读取）画像与全局划分清单，返回三组人数。"""
    prepared = data.load_prepared(directory, force=force)
    split = prepared["split"]
    return {
        "ok": True,
        "window": prepared["profile"]["window"],
        "counts": {"fit": len(split["fit"]), "valid": len(split["valid"]),
                   "test": len(split["test"])},
        "cache": {
            "profile": os.path.relpath(config.PROFILE_CACHE,
                                       config.REPO_ROOT).replace("\\", "/"),
            "split": os.path.relpath(config.SPLIT_CACHE,
                                     config.REPO_ROOT).replace("\\", "/"),
        },
    }


def reduce_genre(genre, directory=None, save=True):
    """对一个类型跑完整降维评估。"""
    genre = config.ensure_genre(genre)
    prepared = data.load_prepared(directory)
    report = reduction.evaluate_genre(prepared, genre)
    report["data_version"] = prepared["meta"].get("data_version")
    report["data_dir"] = prepared["meta"].get("data_dir")
    return _save(report) if save else report


def cluster_genre(genre, directory=None, save=True):
    """对一个类型跑完整聚类评估。"""
    genre = config.ensure_genre(genre)
    prepared = data.load_prepared(directory)
    report = clustering.evaluate_genre(prepared, genre)
    report["data_version"] = prepared["meta"].get("data_version")
    report["data_dir"] = prepared["meta"].get("data_dir")
    return _save(report) if save else report


def run_tool(name, args=None, directory=None):
    """按工具名执行（PTC 程序与 Agent 工具共用的唯一入口）。"""
    args = dict(args or {})
    genre = args.get("genre")
    try:
        if name == TOOL_REDUCE:
            return reduce_genre(genre, directory=directory)
        if name == TOOL_CLUSTER:
            return cluster_genre(genre, directory=directory)
        return {"ok": False, "error": {
            "code": "USAGE", "message": "未注册的迭代四工具：%s" % name}}
    except ValueError as exc:
        return {"ok": False, "error": {"code": "USAGE", "message": str(exc)}}
    except FileNotFoundError as exc:
        return {"ok": False, "error": {"code": "DATA_MISSING",
                                       "message": str(exc)}}
    except Exception as exc:                       # 训练/数值异常如实上报
        return {"ok": False, "error": {"code": "TASK_FAILED",
                                       "message": "%s: %s"
                                                  % (type(exc).__name__, exc)}}


def compact(report):
    """从完整报告里抽一份适合程序回传的摘要（PTC 用）。"""
    if not isinstance(report, dict) or not report.get("ok"):
        return report
    task = report.get("task")
    if task == "2.1":
        return {
            "genre": report["genre"],
            "counts": report["counts"],
            "selected_dim": report["selected_dim"],
            "compression_ratio": report["compression_ratio"],
            "test_retention": report["test"]["retention"],
            "test_rmse": report["test"]["rmse"],
            "status": report["test"]["status"],
            "fallback_candidates": report["fallback_candidates"],
            "sample_count": report["sample"]["count"],
            "worst_user_id": report["sample"]["worst_user_id"],
            "worst_retained": report["sample"]["worst_retained"],
        }
    return {
        "genre": report["genre"],
        "counts": report["counts"],
        "selected_k": report["selected_k"],
        "validation_silhouette": report["validation_silhouette"],
        "test_silhouette": report["test"]["silhouette"],
        "mean_squared_centroid_distance":
            report["test"]["mean_squared_centroid_distance"],
        "need_check_count": report["check"]["need_check_count"],
        "sample_count": report["check"]["sample_count"],
        "worst_user_id": report["check"]["worst_user_id"],
        "worst_silhouette": report["check"]["worst_silhouette"],
    }


def batch(task, genres=None, directory=None, save=True):
    """批量的**参考实现**（只给 runner 用；不注册成工具）。

    作业要求批量由调用方循环十次，所以这里也老实循环，不合并计算。
    """
    genres = list(config.TARGET_GENRES if genres is None else genres)
    rows = []
    started = time.time()
    for genre in genres:
        if task == "reduce":
            report = reduce_genre(genre, directory=directory, save=save)
        else:
            report = cluster_genre(genre, directory=directory, save=save)
        rows.append(compact(report))
    return {"ok": True, "task": task, "genres": genres, "rows": rows,
            "elapsed_sec": round(time.time() - started, 3)}
