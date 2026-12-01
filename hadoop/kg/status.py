# -*- coding: utf-8 -*-
"""kg/status.py —— 图谱状态与版本列表（契约 §4.2 / §4.3）。

两个只读查询：

  * ``kg_status``：按"任务状态文件 → 索引条目 → 清单"的顺序定位一个图谱版本，给出三种形态：
    就绪给全量（计数、覆盖、校验、依赖、投影）；失败给 `ready=false` 与 `failed_checks`；
    排队/运行中给 `validation.status=pending`，且 `counts`、`coverage` 取 `null`。
  * ``list_versions``：读 `var/kg/index.json`，按 `created_at` 倒序返回六字段版本条目与
    `latest_ready`。

任务状态文件的根目录与迭代二一致：优先 `ML_VAR_DIR`，缺省 `<repo_root>/var`，任务目录
`tasks/<kg_version>/status.json`。本模块不写任何文件，也不改索引与清单。
"""

import io
import json
import os

from . import artifacts, ki, spec
from .errors import KGError

#: 构图预计耗时（契约 §4.2 的参考值；实际耗时以终态记录为准）。
ESTIMATED_SECONDS = 60

#: 状态文件的字段（与迭代二任务同构，契约 §2.6）。
STATUS_NAME = "status.json"

#: 就绪状态要展示的产物：清单、校验和、两份投影缓存（契约 §4.2）。
STATUS_ARTIFACTS = (
    (spec.MANIFEST_NAME, ("manifest", "图谱清单")),
    (spec.CHECKSUMS_NAME, ("checksums", "校验和")),
    (spec.PROJECTION_FILES[spec.PROJECTION_UMG], ("projection", "UMG 投影缓存")),
    (spec.PROJECTION_FILES[spec.PROJECTION_MM], ("projection", "MM 投影缓存")),
)

#: 清单里图谱状态块的字段顺序（契约 §4.2 表格的顺序）。
STATUS_FIELDS = ("kg_version", "ready", "data_version", "time_boundaries", "counts",
                 "coverage", "attribute_provenance", "limitation_note", "anomalies",
                 "validation", "dependencies", "projections", "manifest_hash",
                 "created_at")


# ---------------------------------------------------------------------------
# 读取与定位
# ---------------------------------------------------------------------------

def _read_json(path):
    if not os.path.isfile(path):
        return None
    try:
        with io.open(path, encoding="utf-8") as handle:
            return json.load(handle)
    except (ValueError, OSError):
        return None


def _var_root(repo_root):
    return os.environ.get("ML_VAR_DIR") or os.path.join(repo_root, "var")


def _task_status(repo_root, kg_version):
    return _read_json(os.path.join(_var_root(repo_root), "tasks", kg_version, STATUS_NAME))


def _entries(repo_root):
    index = ki.read_index(repo_root)
    return [entry for entry in index.get("kg_versions") or [] if entry.get("kg_version")]


def _entry_for(entries, kg_version):
    for entry in entries:
        if entry.get("kg_version") == kg_version:
            return entry
    return None


def _latest_entry(entries):
    if not entries:
        return None
    return sorted(entries, key=lambda entry: (str(entry.get("created_at") or ""),
                                              str(entry.get("kg_version") or "")))[-1]


def _resolve(repo_root, kg_version):
    """定位版本并返回 (版本, 索引条目, 任务状态, 清单)；找不到抛 `TASK_NOT_FOUND`。"""
    entries = _entries(repo_root)
    if kg_version in (None, ""):
        version = ki.latest_ready(repo_root)
        if not version:
            latest = _latest_entry(entries)
            version = latest.get("kg_version") if latest else None
        if not version:
            raise KGError("GRAPH_NOT_READY", "还没有任何可用的知识图谱版本",
                          suggested_action="先调用 build_knowledge_graph 完成一次构图",
                          kg_version=None, available=[])
    else:
        version = str(kg_version)

    entry = _entry_for(entries, version)
    task_status = _task_status(repo_root, version)
    manifest = ki.read_manifest(repo_root, version)
    if entry is None and not task_status and not manifest:
        raise KGError("TASK_NOT_FOUND", "图谱版本不存在：%s" % version,
                      suggested_action="调用 list_kg_versions 取现有版本号后再查",
                      task_id=version)
    return version, entry, task_status, manifest


# ---------------------------------------------------------------------------
# 状态块
# ---------------------------------------------------------------------------

def graph_block(manifest, ready=True):
    """把一个清单转成 `kg_status` 块；就绪与失败两种形态共用同一套字段。"""
    manifest = manifest or {}
    validation = manifest.get("validation") or {}
    return {
        "kg_version": manifest.get("kg_version"),
        "ready": bool(ready),
        "data_version": manifest.get("data_version"),
        "time_boundaries": manifest.get("time_boundaries")
        or {"T1": spec.T1_ISO, "T2": spec.T2_ISO},
        "counts": manifest.get("counts"),
        "coverage": manifest.get("coverage"),
        "attribute_provenance": manifest.get("attribute_provenance"),
        "limitation_note": manifest.get("limitation_note"),
        "anomalies": manifest.get("anomalies"),
        "validation": {
            "status": validation.get("status") or ("passed" if ready else "failed"),
            "checks": list(validation.get("checks") or []),
            "failed_checks": list(validation.get("failed_checks") or []),
        },
        "dependencies": manifest.get("dependencies") or {},
        "projections": manifest.get("projections") or {},
        "manifest_hash": manifest.get("manifest_hash"),
        "created_at": manifest.get("created_at"),
    }


def _pending_block(version, entry, manifest):
    """排队/运行中的形态：`counts` 与 `coverage` 取 null（契约 §4.2）。"""
    block = graph_block(manifest, ready=False)
    block.update({
        "kg_version": version,
        "ready": False,
        "data_version": ((manifest or {}).get("data_version")
                         or (entry or {}).get("data_version")),
        "counts": None,
        "coverage": None,
        "attribute_provenance": None,
        "limitation_note": None,
        "anomalies": None,
        "validation": {"status": "pending", "checks": [], "failed_checks": []},
        "dependencies": (manifest or {}).get("dependencies") or {},
        "projections": (manifest or {}).get("projections") or {},
        "manifest_hash": (manifest or {}).get("manifest_hash"),
        "created_at": ((manifest or {}).get("created_at")
                       or (entry or {}).get("created_at")),
    })
    return block


def _failed_block(version, entry, manifest, task_status):
    block = graph_block(manifest, ready=False)
    block.update({
        "kg_version": version,
        "ready": False,
        "data_version": ((manifest or {}).get("data_version")
                         or (entry or {}).get("data_version")),
        "created_at": ((manifest or {}).get("created_at")
                       or (entry or {}).get("created_at")),
    })
    failed_checks = (block.get("validation") or {}).get("failed_checks") or []
    if not failed_checks:
        error = _task_error(task_status) or {}
        details = error.get("details") or {}
        failed_checks = list(details.get("failed_checks") or [])
    block["validation"] = {
        "status": "failed",
        "checks": list((block.get("validation") or {}).get("checks") or []),
        "failed_checks": failed_checks,
    }
    return block


def _task_error(task_status):
    if not isinstance(task_status, dict):
        return None
    if isinstance(task_status.get("error"), dict):
        return task_status["error"]
    errors = task_status.get("errors")
    if isinstance(errors, list) and errors:
        last = errors[-1]
        if isinstance(last, dict):
            return last
    return None


def _status_of(entry, task_status, manifest):
    task_value = (task_status or {}).get("status")
    if task_value:
        return str(task_value)
    entry_value = (entry or {}).get("status")
    if entry_value:
        return str(entry_value)
    if manifest:
        validation = (manifest.get("validation") or {}).get("status")
        return "succeeded" if validation == "passed" else "failed"
    return "queued"


def _task_fields(version, status_value, task_status, entry):
    task_status = task_status or {}
    stage = task_status.get("stage")
    if not stage:
        stage = {"succeeded": "done"}.get(status_value, status_value)
    progress = task_status.get("progress_percent")
    if progress is None:
        progress = 100 if status_value == "succeeded" else 0
    fields = {
        "task_id": version,
        "status": status_value,
        "stage": stage,
        "progress_percent": int(progress),
        "estimated_seconds": ESTIMATED_SECONDS,
    }
    for key in ("started_at", "finished_at", "aborted_at"):
        value = task_status.get(key)
        if value:
            fields[key] = value
    error = _task_error(task_status)
    if error:
        fields["error"] = {
            "code": error.get("code"),
            "message": error.get("message"),
            "details": error.get("details") or {},
        }
    return fields


def _status_artifacts(repo_root, version):
    base = spec.kg_dir(repo_root, version)
    entries = []
    for relpath, (role, title) in STATUS_ARTIFACTS:
        if os.path.isfile(os.path.join(base, relpath)):
            entries.append(artifacts.artifact_entry(version, base, relpath, role, title))
    return entries


# ---------------------------------------------------------------------------
# 对外两个入口
# ---------------------------------------------------------------------------

def kg_status(repo_root, kg_version=None):
    """图谱状态：就绪、失败、排队/运行三种形态（契约 §4.2）。"""
    version, entry, task_status, manifest = _resolve(repo_root, kg_version)
    status_value = _status_of(entry, task_status, manifest)

    if status_value in ("queued", "running"):
        block = _pending_block(version, entry, manifest)
    elif status_value in ("failed", "aborted"):
        block = _failed_block(version, entry, manifest, task_status)
    elif manifest and (entry is None or entry.get("ready")) \
            and (manifest.get("validation") or {}).get("status") == "passed":
        block = graph_block(manifest, ready=True)
    elif manifest:
        block = _failed_block(version, entry, manifest, task_status)
    else:
        block = _pending_block(version, entry, manifest)

    payload = {
        "ok": True,
        "task_type": "knowledge_graph",
        "kg_status": block,
        "artifacts": _status_artifacts(repo_root, version),
    }
    payload.update(_task_fields(version, status_value, task_status, entry))
    return payload


def list_versions(repo_root):
    """已登记图谱版本列表：按 `created_at` 倒序，带回 `latest_ready`（契约 §4.3）。"""
    index = ki.read_index(repo_root)
    versions = []
    for entry in index.get("kg_versions") or []:
        versions.append({
            "kg_version": entry.get("kg_version"),
            "data_version": entry.get("data_version"),
            "status": entry.get("status"),
            "ready": bool(entry.get("ready")),
            "created_at": entry.get("created_at"),
            "manifest_hash": entry.get("manifest_hash"),
        })
    versions.sort(key=lambda item: (str(item.get("created_at") or ""),
                                   str(item.get("kg_version") or "")), reverse=True)
    return {
        "ok": True,
        "task_type": "kg_versions",
        "kg_versions": {
            "versions": versions,
            "latest_ready": index.get("latest_ready"),
        },
    }
