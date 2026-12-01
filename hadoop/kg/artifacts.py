# -*- coding: utf-8 -*-
"""kg/artifacts.py —— 结果目录的写入与产物清单（契约 §6）。

一次分析产出一个目录 `var/kg/results/<result_id>/`，固定有 `result.json` 与
`artifacts.json`，另有按任务类型生成的附加文件：推荐与排序写 `ranking.csv`，
社区写 `communities.json`、`subgraph.json`、`metrics.json`。

产物条目的六个字段在这里生成：`id`（`编号:相对路径`）、`title`、`kind`（文件格式）、
`role`（用途）、`path`（相对目录）、`size`（字节）。`kind` 与 `role` 分开：前端按 `role`
分组，按 `kind` 判断能否在线预览。
"""

import io
import json
import os

from . import spec

KIND_BY_EXT = {
    ".json": "json", ".jsonl": "jsonl", ".csv": "csv", ".tsv": "tsv",
    ".md": "md", ".sha256": "sha256", ".npz": "npz",
}

MIME_BY_KIND = {
    "json": "application/json", "jsonl": "application/x-ndjson",
    "csv": "text/csv", "tsv": "text/tab-separated-values",
    "md": "text/markdown", "sha256": "text/plain",
}

#: 附加文件的用途与中文标题；顺序固定，产物清单因此稳定。
ROLE_BY_FILE = {
    spec.RANKING_CSV: ("ranking", "排序结果"),
    spec.COMMUNITIES_JSON: ("communities", "社区列表"),
    spec.SUBGRAPH_JSON: ("subgraph", "代表性子图"),
    spec.METRICS_JSON: ("metrics", "指标"),
}


def kind_of(relpath):
    return KIND_BY_EXT.get(os.path.splitext(relpath)[1].lower(), "other")


def mime_of(kind):
    return MIME_BY_KIND.get(kind, "application/octet-stream")


def artifact_entry(owner_id, base_dir, relpath, role, title=None):
    """生成一条产物记录；文件缺失时 `size` 取 0，清单照实记录。"""
    full = os.path.join(base_dir, relpath)
    try:
        size = os.path.getsize(full)
    except OSError:
        size = 0
    return {
        "id": "%s:%s" % (owner_id, relpath),
        "title": title or os.path.basename(relpath),
        "kind": kind_of(relpath),
        "role": role,
        "path": relpath,
        "size": size,
    }


def _write_text(path, text):
    folder = os.path.dirname(path)
    if folder and not os.path.isdir(folder):
        os.makedirs(folder)
    with io.open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def write_result(repo_root, result_id, payload, files=None):
    """写一次分析的结果目录，返回产物清单（含 `result.json` 与 `artifacts.json`）。

    `files` 是 {相对路径: 文本内容}，键决定生成哪些附加文件；调用方按任务类型给。
    """
    base = spec.result_dir(repo_root, result_id)
    if not os.path.isdir(base):
        os.makedirs(base)
    entries = []
    for relpath in sorted(files or {}):
        _write_text(os.path.join(base, relpath), files[relpath])
        role, title = ROLE_BY_FILE.get(relpath, ("other", os.path.basename(relpath)))
        entries.append(artifact_entry(result_id, base, relpath, role, title))
    _write_text(os.path.join(base, spec.RESULT_JSON),
                json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
    entries.append(artifact_entry(result_id, base, spec.RESULT_JSON, "result", "结果信封"))
    _write_text(os.path.join(base, spec.ARTIFACTS_JSON),
                json.dumps(entries, ensure_ascii=False, indent=2) + "\n")
    entries.append(artifact_entry(result_id, base, spec.ARTIFACTS_JSON, "result", "产物清单"))
    return entries


def read_artifacts(repo_root, result_id):
    path = os.path.join(spec.result_dir(repo_root, result_id), spec.ARTIFACTS_JSON)
    if not os.path.isfile(path):
        return []
    try:
        with io.open(path, encoding="utf-8") as handle:
            payload = json.load(handle)
    except (ValueError, OSError):
        return []
    return payload if isinstance(payload, list) else []
