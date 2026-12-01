# -*- coding: utf-8 -*-
"""kg/existence.py —— 判断一个编号"是否存在"与"是否在图里"（契约 §2.2 的两步判定）。

契约对编号给了两步：先在原始数据表里查有无记录（无记录 → `USER_NOT_FOUND` /
`MOVIE_NOT_FOUND`），再查它在训练期有没有评分边（有记录但无边 → `USER_NOT_IN_GRAPH` /
`MOVIE_NOT_IN_GRAPH`）。

图谱的节点文件只装"图内实体"（训练期有评分的用户与电影），因此第二步看节点文件即可，
第一步要回到发布数据。本模块把第一步收成一处：读本机缓存的发布三表，给出编号集合。
缓存不在时返回 `None` 表示"无法判定"——调用方据此退化为按节点文件判，并把这一情形写进
错误细节，避免把"表读不到"说成"编号不存在"。
"""

import io
import os

TABLE_FILES = {"user": "users.dat", "movie": "movies.dat"}
CACHE_ROOT_REL = os.path.join("var", "ml-cache")


def _cache_dir(repo_root, data_version):
    return os.path.join(repo_root, CACHE_ROOT_REL, data_version)


def published_ids(repo_root, data_version, entity_type):
    """从本机缓存的发布数据里取编号集合；缓存缺失或读不出时返回 `None`。

    只读第一列（`users.dat` 的 UserID、`movies.dat` 的 MovieID），编码沿用发布数据的
    拉丁一；这一层只服务"存在性判定"，与训练取数互不依赖。
    """
    filename = TABLE_FILES.get(entity_type)
    if filename is None:
        return None
    path = os.path.join(_cache_dir(repo_root, data_version), filename)
    if not os.path.isfile(path):
        return None
    ids = set()
    try:
        with io.open(path, encoding="iso-8859-1") as handle:
            for line in handle:
                line = line.rstrip("\n")
                if not line.strip():
                    continue
                head = line.split("::", 1)[0]
                if head.strip().isdigit():
                    ids.add(int(head))
    except (IOError, OSError):
        return None
    return ids


def classify(repo_root, data_version, entity_type, entity_id, in_graph):
    """返回 `None`（在图内）或一个错误标记：`not_found` / `not_in_graph`。

    `in_graph` 由调用方按节点文件判定；本函数只负责在"不在图内"时区分两种原因。
    判定顺序照契约：先查原始表，再落到"表里有、图里没有"。
    """
    if in_graph:
        return None
    known = published_ids(repo_root, data_version, entity_type)
    if known is None:
        # 缓存不在：退回节点文件这一层判定，并让调用方在细节里标明"无法核对原始表"。
        return "not_found_unknown"
    return "not_in_graph" if int(entity_id) in known else "not_found"
