# -*- coding: utf-8 -*-
"""kg/store.py —— 读图谱目录里的节点、边与派生文件（契约 §2.6 的字段顺序）。

所有分析模块从这里读文件，字段名与类型在解析时定下来，避免各模块各写一遍解析：

  * 节点文件是 UTF-8 的 JSONL，一行一个实体；
  * 边文件是带表头的 TSV，`\\t` 分隔，字段顺序照契约原表；
  * 派生文件（用户群体、用户坐标）同样是带表头的 TSV。

读取只做类型转换（数值列转成整数或浮点），字段名保持契约里的名字。
"""

import io
import json
import os

from . import spec
from .errors import KGError

#: 两类边的列序（与契约 §2.6 一致；改动会让历史图谱读错，因此写成常量并配测试）。
RATED_COLUMNS = ("src", "dst", "rating", "ts", "weight", "is_high",
                 "source", "train_cutoff", "kg_version")
BELONGS_COLUMNS = ("src", "dst", "weight", "genre_index",
                   "source", "train_cutoff", "kg_version")
CLUSTER_COLUMNS = ("user_id", "cluster_id", "cluster_label", "k",
                   "model_id", "algorithm", "version_fingerprint")

_INT_FIELDS = {"rating", "ts", "genre_index", "is_high", "cluster_id", "k",
               "train_rating_count", "train_high_count", "last_active_ts",
               "recency_days", "first_ts", "last_ts", "train_movie_count"}
_FLOAT_FIELDS = {"weight", "train_avg_rating", "train_high_weight_share"}


def _kg_path(repo_root, kg_version, relpath):
    return os.path.join(spec.kg_dir(repo_root, kg_version), relpath)


def _coerce(field, text):
    if field in _INT_FIELDS:
        return int(float(text))
    if field in _FLOAT_FIELDS:
        return float(text)
    return text


def read_nodes(repo_root, kg_version, entity_type):
    """读一类节点；文件缺失时抛 `GRAPH_NOT_READY`（图谱目录不完整的信号）。"""
    relpath = spec.NODE_FILES.get(entity_type)
    if relpath is None:
        raise KGError("USAGE", "未知实体类型：%r" % (entity_type,),
                      suggested_action="实体类型取 user / movie / genre",
                      param="entity_type")
    path = _kg_path(repo_root, kg_version, relpath)
    if not os.path.isfile(path):
        raise KGError("GRAPH_NOT_READY", "图谱 %s 缺少节点文件：%s" % (kg_version, entity_type),
                      suggested_action="重新构建一次知识图谱",
                      kg_version=kg_version, missing=relpath)
    items = []
    with io.open(path, encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if line:
                items.append(json.loads(line))
    return items


def read_edges(repo_root, kg_version, relation):
    """读一类边；返回字典列表，字段名与契约一致。文件缺失时抛 `GRAPH_NOT_READY`。"""
    relpath = spec.EDGE_FILES.get(relation)
    columns = {"rated": RATED_COLUMNS, "belongs": BELONGS_COLUMNS}.get(relation)
    if relpath is None or columns is None:
        raise KGError("USAGE", "未知关系：%r" % (relation,),
                      suggested_action="关系取 rated / belongs", param="relation")
    path = _kg_path(repo_root, kg_version, relpath)
    if not os.path.isfile(path):
        raise KGError("GRAPH_NOT_READY", "图谱 %s 缺少边文件：%s" % (kg_version, relation),
                      suggested_action="重新构建一次知识图谱",
                      kg_version=kg_version, missing=relpath)
    rows = []
    with io.open(path, encoding="utf-8") as handle:
        header = handle.readline().rstrip("\n").split("\t")
        if tuple(header) != columns:
            raise KGError("GRAPH_NOT_READY", "图谱 %s 的 %s 边文件列序与契约不一致"
                          % (kg_version, relation),
                          suggested_action="重新构建一次知识图谱",
                          kg_version=kg_version, expected=list(columns),
                          actual=header)
        for line in handle:
            line = line.rstrip("\n")
            if not line:
                continue
            parts = line.split("\t")
            rows.append({name: _coerce(name, value) for name, value in zip(columns, parts)})
    return rows


def read_clusters(repo_root, kg_version):
    """读用户群体派生文件；返回 {用户编号（整数）: 记录}。文件缺失时给空字典。

    键统一成整数，与 `read_coords` 一致 —— 两处一个用整数、一个用字符串，
    调用方每次都要写"两种都试"的兼容代码，属于接缝没定好。
    """
    path = _kg_path(repo_root, kg_version, spec.DERIVED_CLUSTERS)
    return _read_tsv_indexed(path, CLUSTER_COLUMNS, "user_id")


def read_coords(repo_root, kg_version):
    """读用户坐标派生文件；返回 {用户编号: {component_1:…, n_components, …}}。"""
    path = _kg_path(repo_root, kg_version, spec.DERIVED_COORDS)
    if not os.path.isfile(path):
        return {}
    out = {}
    with io.open(path, encoding="utf-8") as handle:
        header = handle.readline().rstrip("\n").split("\t")
        component_cols = [c for c in header if c.startswith("component_")]
        for line in handle:
            line = line.rstrip("\n")
            if not line:
                continue
            row = dict(zip(header, line.split("\t")))
            uid = int(row["user_id"])
            record = {"n_components": int(row.get("n_components") or len(component_cols)),
                      "model_id": row.get("model_id", ""),
                      "algorithm": row.get("algorithm", ""),
                      "values": [float(row[c]) for c in component_cols if c in row]}
            out[uid] = record
    return out


def _read_tsv_indexed(path, columns, key):
    if not os.path.isfile(path):
        return {}
    out = {}
    with io.open(path, encoding="utf-8") as handle:
        header = handle.readline().rstrip("\n").split("\t")
        if tuple(header) != tuple(columns):
            return {}
        for line in handle:
            line = line.rstrip("\n")
            if not line:
                continue
            row = {name: _coerce(name, value) for name, value in zip(columns, line.split("\t"))}
            key_value = row[key]
            out[int(key_value) if str(key_value).lstrip("-").isdigit() else key_value] = row
    return out
