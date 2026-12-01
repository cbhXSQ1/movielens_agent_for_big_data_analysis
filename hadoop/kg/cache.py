# -*- coding: utf-8 -*-
"""kg/cache.py —— 两份投影缓存的读写（构图写入、分析读取）。

缓存用 `.npz` 存，五个键固定：

  ``indptr`` / ``indices`` / ``data`` 稀疏矩阵的三段存储；
  ``shape`` 矩阵形状；``ids`` 行与列共用的节点编号（矩阵对称时一份够用）。

分析模块只通过本模块读缓存，因此缓存格式只有一处定义；构图写入与读取的键名由同一处给出，
两侧不会各自改名。
"""

import json
import os

import numpy as np
from scipy import sparse

from . import spec
from .errors import KGError


def write_matrix(path, matrix, ids, extra=None):
    """写一份稀疏矩阵缓存；`extra` 是附加的字符串键值（存为 JSON 文本）。"""
    folder = os.path.dirname(path)
    if folder and not os.path.isdir(folder):
        os.makedirs(folder)
    coo = sparse.coo_matrix(matrix)
    np.savez_compressed(
        path,
        indptr=coo.tocsr().indptr,
        indices=coo.tocsr().indices,
        data=coo.tocsr().data,
        shape=np.asarray(coo.shape, dtype=np.int64),
        ids=np.asarray(list(ids), dtype=object),
        extra=np.asarray([json.dumps(extra or {}, ensure_ascii=False)]),
    )


def read_matrix(path):
    """读一份稀疏矩阵缓存，返回 (矩阵, ids, extra)。文件缺失时抛 `GRAPH_NOT_READY`。"""
    if not path or not os.path.isfile(path):
        raise KGError("GRAPH_NOT_READY", "投影缓存文件缺失：%s" % (path,),
                      suggested_action="重新构建一次知识图谱，让缓存重新生成",
                      missing=str(path))
    with np.load(path, allow_pickle=True) as data:
        shape = tuple(int(x) for x in data["shape"])
        matrix = sparse.csr_matrix((data["data"], data["indices"], data["indptr"]),
                                   shape=shape)
        ids = [str(x) for x in data["ids"]]
        extra_text = str(data["extra"][0]) if "extra" in data else "{}"
    return matrix, ids, json.loads(extra_text or "{}")


def projection_path(repo_root, kg_version, projection_version):
    rel = spec.PROJECTION_FILES.get(projection_version)
    if rel is None:
        raise KGError("USAGE", "未知投影：%r" % (projection_version,),
                      suggested_action="投影取 proj-umg-v1 / proj-mm-v1 / proj-um-v1",
                      param="projection_version")
    return os.path.join(spec.kg_dir(repo_root, kg_version), rel)


def load_projection(repo_root, kg_version, projection_version):
    """按版本读投影；返回 (矩阵, ids, extra)。"""
    return read_matrix(projection_path(repo_root, kg_version, projection_version))
