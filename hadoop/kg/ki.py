# -*- coding: utf-8 -*-
"""kg/ki.py —— 图谱索引与清单的读写（契约 §2.4）。

索引 `var/kg/index.json` 有三段：`kg_versions`（每次构图一条）、`latest_ready`（最近一次
校验通过的版本）、`results`（每次分析一条）。清单 `var/kg/<版本>/manifest.json` 是某个
图谱版本的完整描述。

两条生命周期规则写在这里，调用方不必各自记：

  * 构图受理时写入一条 `status=queued`、`ready=false`、`manifest_hash=null`；
  * 构图终态时回填 `status`、`ready`、`manifest_hash`、`created_at`，
    并且只有成功时更新 `latest_ready`。
"""

import io
import json
import os

from . import spec
from .errors import KGError


def _read_json(path, default):
    if not os.path.isfile(path):
        return default
    try:
        with io.open(path, encoding="utf-8") as handle:
            return json.load(handle)
    except (ValueError, OSError):
        return default


def _write_json(path, payload):
    folder = os.path.dirname(path)
    if folder and not os.path.isdir(folder):
        os.makedirs(folder)
    tmp = path + ".tmp"
    with io.open(tmp, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(payload, ensure_ascii=False, indent=2))
        handle.write("\n")
    os.replace(tmp, path)


def read_index(repo_root):
    """读索引；文件缺失或损坏时给一份空骨架（后续写入按骨架补齐）。"""
    payload = _read_json(spec.index_path(repo_root), None)
    if not isinstance(payload, dict):
        payload = {}
    payload.setdefault("kg_versions", [])
    payload.setdefault("latest_ready", None)
    payload.setdefault("results", [])
    return payload


def write_index(repo_root, payload):
    _write_json(spec.index_path(repo_root), payload)


def upsert_kg_version(repo_root, entry):
    """写入或更新一条图谱版本记录（按 `kg_version` 定位）。"""
    index = read_index(repo_root)
    version = entry.get("kg_version")
    for position, existing in enumerate(index["kg_versions"]):
        if existing.get("kg_version") == version:
            merged = dict(existing)
            merged.update(entry)
            index["kg_versions"][position] = merged
            break
    else:
        index["kg_versions"].append(dict(entry))
    # 规则只写一处：写入一条"成功且就绪"的记录时，顺带把 latest_ready 指过去。
    # 构图受理时写的是 queued / ready=false，因此不会误顶掉就绪版本。
    if entry.get("status") == "succeeded" and entry.get("ready"):
        index["latest_ready"] = version
    write_index(repo_root, index)
    return entry


def patch_kg_version(repo_root, kg_version, **fields):
    """回填某个图谱版本的字段；只有成功且就绪时更新 `latest_ready`。"""
    index = read_index(repo_root)
    updated = None
    for entry in index["kg_versions"]:
        if entry.get("kg_version") == kg_version:
            entry.update({k: v for k, v in fields.items() if v is not None})
            updated = entry
            break
    if updated is None:
        return None
    if updated.get("status") == "succeeded" and updated.get("ready"):
        index["latest_ready"] = kg_version
    write_index(repo_root, index)
    return updated


def append_result(repo_root, entry):
    """登记一次分析结果。相同参数不复用旧编号：每次分析都是新的一条。"""
    index = read_index(repo_root)
    index["results"].append(dict(entry))
    write_index(repo_root, index)
    return entry


def find_result(repo_root, result_id):
    for entry in read_index(repo_root)["results"]:
        if entry.get("result_id") == result_id:
            return entry
    return None


def latest_ready(repo_root):
    return read_index(repo_root).get("latest_ready")


def known_versions(repo_root):
    return [entry.get("kg_version") for entry in read_index(repo_root)["kg_versions"]]


def manifest_path(repo_root, kg_version):
    return os.path.join(spec.kg_dir(repo_root, kg_version), spec.MANIFEST_NAME)


def read_manifest(repo_root, kg_version):
    return _read_json(manifest_path(repo_root, kg_version), None)


def write_manifest(repo_root, kg_version, manifest):
    _write_json(manifest_path(repo_root, kg_version), manifest)
    return manifest


def require_ready(repo_root, kg_version=None):
    """取一个就绪版本的 (版本, 清单)；未就绪时抛 `GRAPH_NOT_READY`。

    调用方不传版本时取 `latest_ready`；传了版本但该版本未通过校验时同样拒绝，
    并在细节里给出可用版本，便于调用方改参数重试。
    """
    version = kg_version or latest_ready(repo_root)
    if not version:
        raise KGError("GRAPH_NOT_READY", "还没有可用的知识图谱",
                      suggested_action="先构建一次知识图谱，再执行这次分析",
                      available=[])
    entry = None
    for item in read_index(repo_root)["kg_versions"]:
        if item.get("kg_version") == version:
            entry = item
            break
    if entry is None:
        raise KGError("TASK_NOT_FOUND", "图谱版本不存在：%s" % version,
                      suggested_action="用列图谱版本取得现有版本号后再试",
                      task_id=version)
    manifest = read_manifest(repo_root, version)
    if not entry.get("ready") or not manifest:
        raise KGError("GRAPH_NOT_READY", "图谱 %s 尚未通过校验" % version,
                      suggested_action="等构图完成，或改用就绪版本",
                      kg_version=version,
                      available=[v for v in known_versions(repo_root)
                                 if v and v != version])
    return version, manifest
