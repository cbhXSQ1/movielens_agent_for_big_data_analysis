# -*- coding: utf-8 -*-
"""kg/spec.py —— 知识图谱的常量与文件布局（各模块引用这里，不各写一份）。

契约把字段与取值定死在 `docs/hadoop/迭代三_知识图谱_数据契约.md`；本模块只把那几处
**会重复写、写错就两侧对不上**的取值收成常量：

  * 两条时间边界与默认数据版本；
  * 三份投影的名字与六种分析结果编号的前缀；
  * 六种算法版本号（进结果信封与 `params_hash`）；
  * 构图阶段名与图谱目录内的文件相对路径；
  * 节点编号的拼装规则。

文件布局照契约 §2.6 原表，任何模块按这里的常量取路径，改动集中在这一处。
"""

import os

# ---- 时间与数据版本 ----

#: 训练期截止：时间戳不晚于该时刻的评分构成图谱。
T1_ISO = "2001-12-31T23:59:59Z"
#: 验证期截止：该时刻之后的评分属于测试期。
T2_ISO = "2002-06-30T23:59:59Z"
#: 评价事件的评分阈值（固定 4 分，与投影参数 `high_rating_threshold` 相互独立）。
EVAL_POSITIVE_RATING = 4
DEFAULT_DATA_VERSION = "ml1m-clean-v1"

# ---- 节点与编号 ----

#: 节点编号前缀（拼进 `u:1` 这种编号里）。
NODE_USER = "u"
NODE_MOVIE = "m"
NODE_GENRE = "g"
#: 实体类型名（工具参数、结果字段里用的取值）。与上面的前缀不是一回事：
#: `node_id()` 要的是类型名，前缀由它内部查表得到。
ENTITY_USER = "user"
ENTITY_MOVIE = "movie"
ENTITY_GENRE = "genre"
ENTITY_TYPES = (ENTITY_USER, ENTITY_MOVIE, ENTITY_GENRE)
_TYPE_TO_PREFIX = {"user": NODE_USER, "movie": NODE_MOVIE, "genre": NODE_GENRE}

KG_VERSION_PREFIX = "kg-"
RESULT_PREFIX = {
    "content_tfidf": "rec-ct-",
    "user_cf": "rec-uc-",
    "louvain": "cm-lv-",
    "kmeans_similarity": "cm-km-",
    "pagerank": "lk-pg-",
    "topic_pagerank": "lk-tp-",
}

# ---- 算法版本（进结果信封与参数指纹）----

ALGORITHM_VERSION = {
    "content_tfidf": "content-tfidf-v1",
    "user_cf": "user-cf-v1",
    "louvain": "louvain-v1",
    "kmeans_similarity": "kmeans-sim-v1",
    "pagerank": "pagerank-v1",
    "topic_pagerank": "ppr-topic-v1",
}

# ---- 三份投影 ----

PROJECTION_UMG = "proj-umg-v1"      # 链接分析：用户—电影—类型
PROJECTION_MM = "proj-mm-v1"        # 图挖掘：电影—电影相似度
PROJECTION_UM = "proj-um-v1"        # 推荐：用户—电影评分（逻辑视图，不落缓存）

#: 每种分析所用的投影（结果里的 `projection_version` 由服务按工具映射，调用方不传）。
PROJECTION_FOR_ALGORITHM = {
    "content_tfidf": PROJECTION_UM,
    "user_cf": PROJECTION_UM,
    "louvain": PROJECTION_MM,
    "kmeans_similarity": PROJECTION_MM,
    "pagerank": PROJECTION_UMG,
    "topic_pagerank": PROJECTION_UMG,
}

# ---- 构图阶段 ----

QUEUED = "queued"
STAGES = ("queued", "load_data", "build_nodes", "build_edges", "attach_derived",
          "validate", "persist", "register", "done")

# ---- 目录与文件（相对仓库根；图谱目录内的路径相对于图谱根）----

KG_ROOT_REL = os.path.join("var", "kg")
INDEX_NAME = "index.json"
MANIFEST_NAME = "manifest.json"
CHECKSUMS_NAME = "checksums.sha256"

NODES_DIR = "nodes"
EDGES_DIR = "edges"
QUARANTINE_DIR = "quarantine"
DERIVED_DIR = "derived"
PROJECTIONS_DIR = "projections"
RESULTS_DIR = "results"

NODE_FILES = {"user": os.path.join(NODES_DIR, "users.jsonl"),
              "movie": os.path.join(NODES_DIR, "movies.jsonl"),
              "genre": os.path.join(NODES_DIR, "genres.jsonl")}
EDGE_FILES = {"rated": os.path.join(EDGES_DIR, "rated.tsv"),
              "belongs": os.path.join(EDGES_DIR, "belongs.tsv")}
QUARANTINE_EDGES = os.path.join(QUARANTINE_DIR, "edges.tsv")
QUARANTINE_ENTITIES = os.path.join(QUARANTINE_DIR, "entities.tsv")
DERIVED_CLUSTERS = os.path.join(DERIVED_DIR, "user_clusters.tsv")
DERIVED_COORDS = os.path.join(DERIVED_DIR, "user_coords.tsv")
PROJECTION_FILES = {PROJECTION_UMG: os.path.join(PROJECTIONS_DIR, "proj-umg-v1.npz"),
                    PROJECTION_MM: os.path.join(PROJECTIONS_DIR, "proj-mm-v1.npz")}

# ---- 结果目录内的文件 ----

RESULT_JSON = "result.json"
ARTIFACTS_JSON = "artifacts.json"
RANKING_CSV = "ranking.csv"
COMMUNITIES_JSON = "communities.json"
SUBGRAPH_JSON = "subgraph.json"
METRICS_JSON = "metrics.json"


def node_id(entity_type, entity_id):
    """把原始编号拼成节点编号：`u:1`、`m:1193`、`g:Comedy`。"""
    prefix = _TYPE_TO_PREFIX.get(entity_type)
    if prefix is None:
        raise ValueError("未知实体类型：%r" % (entity_type,))
    return "%s:%s" % (prefix, entity_id)


def split_node_id(text):
    """把节点编号拆回 (实体类型, 原始编号)；形状不对时抛 ValueError。"""
    head, _, tail = str(text).partition(":")
    for entity_type, prefix in _TYPE_TO_PREFIX.items():
        if head == prefix and tail:
            return entity_type, tail
    raise ValueError("节点编号形状不对：%r" % (text,))


def kg_dir(repo_root, kg_version):
    return os.path.join(repo_root, KG_ROOT_REL, kg_version)


def index_path(repo_root):
    return os.path.join(repo_root, KG_ROOT_REL, INDEX_NAME)


def results_root(repo_root):
    return os.path.join(repo_root, KG_ROOT_REL, RESULTS_DIR)


def result_dir(repo_root, result_id):
    return os.path.join(results_root(repo_root), result_id)


def task_dir(ctx, kg_version):
    """构图任务的状态目录：与迭代二任务同构，供既有查状态/取消/等待复用。"""
    from mcpserver import readers

    return os.path.join(readers.tasks_root(ctx), kg_version)
