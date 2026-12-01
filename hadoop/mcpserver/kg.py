# -*- coding: utf-8 -*-
"""mcpserver/kg.py —— 知识图谱十一项能力的处理器。

分工与机器学习那一段一致：本文件只做**受理、判定、信封与下载校验**，计算与落盘交给
`hadoop/kg/` 下的核心模块。构图是唯一的长任务：受理后以独立会话拉起
`mcpserver.kg_worker`，状态写进与清洗任务同构的状态文件，于是「查任务状态 / 等任务结束 /
取消任务 / 查占用状态 / 列任务」沿用既有能力。

八个分析能力是同步调用：直接经 `kg.api.run_analysis` 分发，返回的板块与产物清单原样交给
分派层装信封。核心抛 `KGError` 时，这里转成 `StructuredError`，错误码、面向用户的说明、
下一步动作与机器可读细节一并保留。
"""

import io
import json
import os
import subprocess
import sys

from . import contract, dispatch, readers, tasks, writers

#: 构图能力的工具名与任务类型。
KG_TASK_TYPE = "knowledge_graph"
BUILD_TOOL = "build_knowledge_graph"

#: 构图阶段与预计耗时（秒）；实际耗时由终态记录，这里的值供对端挂起展示。
ESTIMATED_SECONDS = 60
ESTIMATE_NOTE = "预计耗时取自能力清单参考值，实际耗时以终态记录为准"

#: 同步分析：工具名 → 交给核心的参数名（与工具表逐项一致）。
ANALYSIS_TOOLS = (
    "recommend_content_tfidf",
    "recommend_user_cf",
    "mine_communities_modularity",
    "mine_communities_kmeans",
    "rank_movies_pagerank",
    "rank_movies_topic_pagerank",
    "get_graph_evidence",
    "get_graph_subgraph",
)


# ---------------------------------------------------------------------------
# 小工具
# ---------------------------------------------------------------------------

def _repo(ctx):
    return readers.repo_root(ctx)


def _kg_error(exc):
    """核心的 `KGError` → 服务层的 `StructuredError`（码与细节原样保留）。"""
    return contract.StructuredError(
        exc.code, exc.message,
        suggested_action=getattr(exc, "suggested_action", None),
        **getattr(exc, "details", {}) or {})


def _call_kg(function, *args, **kwargs):
    """调核心函数并把 `KGError` 转成服务层的结构化错误。"""
    from kg.errors import KGError

    try:
        return function(*args, **kwargs)
    except KGError as exc:
        raise _kg_error(exc)


def _new_kg_version(repo):
    """生成一个未被占用的图谱版本号：同一秒内重号时后缀递增。"""
    from kg import ids, spec

    stamp = ids._stamp(None)

    def exists(suffix):
        candidate = "%s%s-%s" % (spec.KG_VERSION_PREFIX, stamp, suffix)
        return os.path.isdir(spec.kg_dir(repo, candidate))

    suffix = ids.next_suffix(exists, width=2)
    return "%s%s-%s" % (spec.KG_VERSION_PREFIX, stamp, suffix)


def _latest_model(repo, task_type):
    """取某类模型里创建时间最晚的一条（按编号字典序处理同一时刻的并列）。"""
    from ml import api as ml_api

    models = ml_api.list_models(repo).get("models") or []
    candidates = [item for item in models if item.get("task_type") == task_type]
    if not candidates:
        return None
    candidates.sort(key=lambda item: (item.get("created_at") or "", item.get("model_id") or ""))
    return candidates[-1]


def _resolve_models(args, repo):
    """确定构图用的两个模型；显式给了编号就核对它已登记，缺省取最近一次。"""
    from ml import api as ml_api

    cluster_id = args.get("cluster_model_id")
    reduction_id = args.get("reduction_model_id")

    if cluster_id:
        _call_kg(ml_api.get_model, cluster_id, repo)
    else:
        latest = _latest_model(repo, "clustering")
        cluster_id = latest.get("model_id") if latest else None

    if reduction_id:
        _call_kg(ml_api.get_model, reduction_id, repo)
    else:
        latest = _latest_model(repo, "dimensionality_reduction")
        reduction_id = latest.get("model_id") if latest else None

    missing = []
    if not cluster_id:
        missing.append({"task_type": "clustering", "available": []})
    if not reduction_id:
        missing.append({"task_type": "dimensionality_reduction", "available": []})
    if missing:
        raise contract.StructuredError(
            contract.CODE_DEPENDENCY_MISSING,
            "构图需要用户群体模型与降维坐标模型：先在迭代二训练一次聚类与一次降维",
            suggested_action="先训练一次聚类与一次降维，再构建知识图谱",
            task_type=missing[0]["task_type"], available=[],
            missing=missing)
    return cluster_id, reduction_id


def _time_boundaries():
    from kg import spec

    return {"T1": spec.T1_ISO, "T2": spec.T2_ISO}


# ---------------------------------------------------------------------------
# 构图：受理（长任务）
# ---------------------------------------------------------------------------

def handle_build(args, ctx):
    """受理构图：检查依赖与执行位，写状态与索引，拉起工作进程，立即返回编号。"""
    from kg import ids, ki, spec

    repo = _repo(ctx)
    data_version = args.get("data_version") or spec.DEFAULT_DATA_VERSION
    cluster_id, reduction_id = _resolve_models(args, repo)

    holder = writers._busy_holder(ctx)
    if holder:
        raise contract.StructuredError(
            contract.CODE_TASK_ALREADY_RUNNING,
            "已有任务正在运行：%s。构图与清洗、训练共用同一个执行位。" % holder,
            suggested_action="等占用者结束后再构建图谱，或用查占用状态看它进行到哪一步",
            task_id=holder, occupier=holder,
            remedy="占用者跑到终态后重试；或先取消该任务")

    kg_version = _new_kg_version(repo)
    tasks._ensure_var_dir(ctx)
    task_dir = writers._task_dir(kg_version, ctx)
    if not os.path.isdir(task_dir):
        os.makedirs(task_dir)

    projection_params = dict(args.get("projection_params") or {})
    started_at = _utc_now()
    rt = tasks._driver(ctx)
    rt.write_status(kg_version, stage_list=spec.STAGES, status="queued", stage="queued",
                    started_at=started_at, message="queued",
                    task_type=KG_TASK_TYPE, data_version=data_version,
                    tag=args.get("tag") or "", params=projection_params,
                    cluster_model_id=cluster_id, reduction_model_id=reduction_id,
                    errors=[])

    ki.upsert_kg_version(repo, {
        "kg_version": kg_version, "data_version": data_version,
        "status": "queued", "ready": False, "manifest_hash": None,
        "created_at": started_at})

    _spawn_worker(kg_version, data_version, cluster_id, reduction_id,
                  projection_params, args.get("tag") or "", ctx, task_dir)

    writers.write_submit_marker(kg_version, ctx, tool=BUILD_TOOL,
                                orientation={"task_type": KG_TASK_TYPE,
                                             "data_version": data_version})

    return {
        "task_id": kg_version,
        "kg_version": kg_version,
        "status": "queued",
        "status_label": contract.STATUS_LABELS.get("queued", ""),
        "status_cn": contract.STATUS_LABELS.get("queued", ""),
        "task_type": KG_TASK_TYPE,
        "data_version": data_version,
        "params": {"data_version": data_version,
                   "cluster_model_id": cluster_id,
                   "reduction_model_id": reduction_id,
                   "projection_params": projection_params,
                   "tag": args.get("tag") or ""},
        "time_boundaries": _time_boundaries(),
        "created_at": started_at,
        "estimated_seconds": ESTIMATED_SECONDS,
        "estimated_seconds_note": ESTIMATE_NOTE,
    }


def _utc_now():
    from driver import run_task

    return run_task.now_utc()


def _spawn_worker(kg_version, data_version, cluster_id, reduction_id,
                  projection_params, tag, ctx, task_dir):
    """以独立会话拉起构图工作进程：取消时能按进程组整体终止，不牵连服务。"""
    argv = [sys.executable, "-m", "mcpserver.kg_worker",
            "--task-id", kg_version,
            "--data-version", data_version,
            "--cluster-model-id", cluster_id,
            "--reduction-model-id", reduction_id,
            "--projection-params", json.dumps(projection_params, ensure_ascii=False),
            "--tag", tag]
    log_path = os.path.join(task_dir, "kg_worker.log")
    try:
        log_handle = io.open(log_path, "ab")
    except (IOError, OSError) as exc:
        raise contract.StructuredError(
            contract.CODE_INTERNAL_ERROR,
            "无法创建构图工作进程的日志文件：%s" % exc, task_id=kg_version)
    try:
        subprocess.Popen(argv, stdout=log_handle, stderr=log_handle,
                         cwd=tasks._repo_root(ctx), start_new_session=True)
    except OSError as exc:
        raise contract.StructuredError(
            contract.CODE_INTERNAL_ERROR,
            "无法启动构图工作进程：%s" % (getattr(exc, "strerror", None) or exc),
            task_id=kg_version)


# ---------------------------------------------------------------------------
# 两个只读：图谱状态与版本列表
# ---------------------------------------------------------------------------

def handle_kg_status(args, ctx):
    """图谱状态：核心给清单与三种形态，这里补任务状态字段。"""
    from kg import api

    repo = _repo(ctx)
    payload = _call_kg(api.kg_status, repo, kg_version=args.get("kg_version"))
    version = (payload.get("kg_status") or {}).get("kg_version")
    if version:
        status = _read_status(ctx, version)
        if status:
            payload.update({
                "task_id": version,
                "status": status.get("status"),
                "status_label": contract.STATUS_LABELS.get(status.get("status"), ""),
                "status_cn": contract.STATUS_LABELS.get(status.get("status"), ""),
                "stage": status.get("stage"),
                "progress_percent": status.get("progress_percent"),
                "started_at": status.get("started_at"),
                "updated_at": status.get("updated_at"),
                "estimated_seconds": ESTIMATED_SECONDS,
            })
            if status.get("finished_at"):
                payload["finished_at"] = status["finished_at"]
            if status.get("errors"):
                payload["error"] = {"code": contract.CODE_TASK_FAILED,
                                    "message": status["errors"][0].get("message", ""),
                                    "details": status["errors"][0]}
    return payload


def _read_status(ctx, kg_version):
    """读构图任务的状态文件；没有就返回空（状态查询还能靠清单回答）。"""
    from kg import spec

    path = os.path.join(spec.task_dir(ctx, kg_version), "status.json")
    if not os.path.isfile(path):
        return {}
    try:
        with io.open(path, encoding="utf-8") as handle:
            payload = json.load(handle)
    except (ValueError, OSError):
        return {}
    return payload if isinstance(payload, dict) else {}


def handle_list_kg_versions(args, ctx):
    from kg import api

    return _call_kg(api.list_kg_versions, _repo(ctx))


# ---------------------------------------------------------------------------
# 八项同步分析
# ---------------------------------------------------------------------------

def _analysis_handler(tool):
    def handler(args, ctx):
        from kg import api

        return _call_kg(api.run_analysis, tool, _repo(ctx), **args)

    handler.__name__ = "handle_%s" % tool
    return handler


# ---------------------------------------------------------------------------
# 下载校验：图谱目录文件与分析结果目录文件
# ---------------------------------------------------------------------------

def downloadable_kg_file(ctx, kg_version, relpath):
    """图谱目录文件的下载判定：返回 `(真实路径, 字节数)`。

    与任务产物下载同一套顺序（越界 → 不该外发 → 清单登记 → 在不在 → 是不是普通文件），
    另加一条契约要求：**只放行 `checksums.sha256` 里登记过的文件**。清单本身就是图谱的
    权威文件清单，按它放行可以让"列得出的"与"下得下来的"始终一致。
    """
    return _downloadable(ctx, kg_version, relpath, kind="kg")


def downloadable_kg_result_file(ctx, result_id, relpath):
    """分析结果目录文件的下载判定；清单取自该结果目录的 `artifacts.json`。"""
    return _downloadable(ctx, result_id, relpath, kind="result")


def _downloadable(ctx, owner_id, relpath, kind):
    from kg import spec

    owner_id = str(owner_id or "")
    if not contract.valid_task_id(owner_id):
        raise contract.StructuredError(
            contract.CODE_FORBIDDEN_PATH,
            "编号形状不合法：%r" % (owner_id,), param="kg_version" if kind == "kg" else "result_id")

    base = (spec.kg_dir(_repo(ctx), owner_id) if kind == "kg"
            else spec.result_dir(_repo(ctx), owner_id))
    if not os.path.isdir(base):
        raise contract.StructuredError(
            contract.CODE_FILE_NOT_FOUND,
            "图谱版本或结果编号不存在：%s" % owner_id,
            suggested_action="用列图谱版本或取结果取得可用编号",
            task_id=owner_id)

    text = str(relpath or "").replace("\\", "/").strip()
    target = readers.resolve_under(base, text, must_exist=False)
    real_rel = os.path.relpath(target, os.path.realpath(base)).replace(os.sep, "/")

    candidates = [text] + ([real_rel] if real_rel not in ("", ".", "..") and not real_rel.startswith("../") else [])
    for candidate in candidates:
        reason = readers.exclusion_reason(candidate)
        if reason:
            raise contract.StructuredError(
                contract.CODE_FORBIDDEN_PATH,
                "该文件不对外提供下载：%s（%s）" % (text, reason),
                path=text, reason_kind=_exclusion_kind(reason), matched_path=candidate)

    listed = _listed_files(base, kind)
    if real_rel not in listed:
        raise contract.StructuredError(
            contract.CODE_FILE_NOT_FOUND,
            "该文件未在清单中登记：%s" % text,
            suggested_action="用取产物清单取得可下载的文件名",
            path=text, reason_kind="not_listed")

    if not os.path.isfile(target):
        raise contract.StructuredError(
            contract.CODE_FILE_NOT_FOUND, "文件不存在：%s" % text,
            suggested_action="用取产物清单取得可下载的文件名", path=text)
    return target, os.path.getsize(target)


def _listed_files(base, kind):
    """按类型取权威文件清单：图谱用 checksums.sha256，结果用 artifacts.json。"""
    from kg import spec

    if kind == "kg":
        path = os.path.join(base, spec.CHECKSUMS_NAME)
        if not os.path.isfile(path):
            return set()
        listed = set()
        with io.open(path, encoding="utf-8") as handle:
            for line in handle:
                parts = line.strip().split("  ", 1)
                if len(parts) == 2 and parts[1]:
                    listed.add(parts[1].replace("\\", "/"))
        listed.add(spec.CHECKSUMS_NAME)
        return listed

    path = os.path.join(base, spec.ARTIFACTS_JSON)
    if not os.path.isfile(path):
        return set()
    try:
        with io.open(path, encoding="utf-8") as handle:
            payload = json.load(handle)
    except (ValueError, OSError):
        return set()
    listed = {item.get("path") for item in payload or [] if isinstance(item, dict)}
    listed.add(spec.ARTIFACTS_JSON)
    return {item for item in listed if item}


def _exclusion_kind(reason):
    from . import readers

    return readers.EXCLUSION_KINDS.get(reason, reason)


# ---------------------------------------------------------------------------
# 处理器注册表
# ---------------------------------------------------------------------------

HANDLERS = {
    BUILD_TOOL: handle_build,
    "get_kg_status": handle_kg_status,
    "list_kg_versions": handle_list_kg_versions,
}

for _tool in ANALYSIS_TOOLS:
    HANDLERS[_tool] = _analysis_handler(_tool)

del _tool
