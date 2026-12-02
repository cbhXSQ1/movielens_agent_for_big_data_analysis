# -*- coding: utf-8 -*-
"""kg/query.py —— 知识图谱的两项查询：实体证据（契约 §4.10）与浏览子图（契约 §4.11）。

两项都是**只读**：读清单、三类节点、两类边与用户派生文件，返回一个字典；不分配
`result_id`、不写结果目录、不登记索引（契约 §4.10、§4.11 的只读要求，单测里断言
`var/kg/results/` 不存在）。

三处口径写在这里，避免调用方各自猜：

  * 证据的 `limit` **按方向各取 `limit` 条**（`in` 与 `out` 分开），不是总数；
  * 子图的加权度取"关联边权之和"，`rated` 用评分、`belongs` 用 1（契约 §4.11）；
    它与边文件里的 `weight` 列（`w(r)` 与 `1/|genres|`）不是同一个量，不能混用；
  * 子图第四步的边取"两端都在保留集合内"的诱导边，因此边集由节点集决定，不另补邻边。

实体存在性按契约 §2.2 的顺序判定：

  1. 先查图谱节点表（构图从 `users.dat` / `movies.dat` 落下来的实体）；
  2. 节点表里没有时，再查本机发布缓存的三表（`var/ml-cache/<数据版本>/users.dat|movies.dat`，
     构图取数用的就是这份缓存）——缓存缺失时只能按"没有记录"处理；
  3. 两处都没有 → `USER_NOT_FOUND` / `MOVIE_NOT_FOUND`；存在但训练期评分边为 0 →
     `USER_NOT_IN_GRAPH` / `MOVIE_NOT_IN_GRAPH`。

第 2 步是必要的：构图只为训练期有评分的实体落节点，`users.dat` 里"存在但没有任何训练期评分"
的那部分（`ml1m-clean-v1` 有 2 位用户、188 部电影）在节点表里查不到，没有这一步就会把
`*_NOT_IN_GRAPH` 误报成 `*_NOT_FOUND`。类型只认图谱里的类型节点：没有类型节点的类型名
一律 `GENRE_NOT_FOUND`（契约没有 `GENRE_NOT_IN_GRAPH` 这一码）。

错误一律抛 `kg.errors.KGError`，`suggested_action` 是一句面向用户的中文。
"""

import io
import os

from . import ki, spec, store
from .errors import KGError

#: 证据默认返回条数（按方向各取，契约 §4.10）。
DEFAULT_LIMIT = 10
LIMIT_RANGE = (1, 50)

#: 子图默认：三类节点、深度 2、节点上限 65、最低评分 1（契约 §4.11）。
DEFAULT_NODE_TYPES = "user,movie,genre"
DEFAULT_DEPTH = 2
DEPTH_RANGE = (1, 2)
DEFAULT_NODE_LIMIT = 65
NODE_LIMIT_RANGE = (10, 500)
DEFAULT_MIN_RATING = 1
MIN_RATING_RANGE = (1, 5)

#: 每类节点下限：默认 1，和“三列视图至少看到类型”的既有行为一致。
DEFAULT_MIN_PER_TYPE = 1
MIN_TYPE_PARAMS = {"user": "min_users", "movie": "min_movies",
                   "genre": "min_genres"}

#: 子图视图与来源说明（契约 §4.11 的固定取值）。
VIEW_FACTS = "facts"
SOURCE_NOTE = "仅使用训练期评分与类型关系"

#: 实体编号在节点文件里的列名。
ENTITY_FIELD = {"user": "user_id", "movie": "movie_id", "genre": "genre"}

#: 错误码细节里的编号字段名（契约 §7）。
DETAIL_ID_FIELD = {"user": "user_id", "movie": "movie_id"}

#: 证据的 `entity.attributes`：按契约 §2.2 的三类属性全给。
EVIDENCE_ATTRIBUTES = {
    "user": ("gender", "age", "occupation", "zip", "train_rating_count",
             "train_high_count", "train_avg_rating", "last_active_ts", "recency_days"),
    "movie": ("title", "genres", "train_rating_count", "train_high_count",
              "train_avg_rating", "first_ts", "last_ts"),
    "genre": ("name", "train_movie_count", "train_high_weight_share"),
}

#: 子图节点的 `attributes`：按契约 §4.11 末段的窄集（群体与坐标只在证据里给）。
SUBGRAPH_ATTRIBUTES = {
    "user": ("gender", "age", "occupation", "zip", "train_rating_count", "train_high_count"),
    "movie": ("title", "genres", "train_rating_count", "train_high_count"),
    "genre": ("train_movie_count",),
}

#: 节点文件里列名与契约字段不同的一处：类型的 `name` 存成 `genre`。
ATTRIBUTE_SOURCE = {"genre": {"name": "genre"}}

#: 本机发布缓存（存在性判定用）。与 `ml.config.CACHE_ROOT_REL`、
#: `ml.datasets.TABLE_FILES` 对齐；只读、只在"节点表里查不到"时看。
DATA_CACHE_REL = os.path.join("var", "ml-cache")
DATA_TABLE_FILES = {"user": "users.dat", "movie": "movies.dat"}


# ---------------------------------------------------------------------------
# 参数与错误
# ---------------------------------------------------------------------------

def _usage(param, values, message):
    return KGError("USAGE", message,
                   suggested_action="按契约取值：%s" % values,
                   param=param, values=values)


def _entity_type(value, param="entity_type"):
    text = "" if value is None else str(value).strip().lower()
    if text not in spec.ENTITY_TYPES:
        raise _usage(param, "user / movie / genre",
                     "%s 取 user、movie 或 genre，收到 %r" % (param, value))
    return text


def _required_text(value, param):
    text = "" if value is None else str(value).strip()
    if not text:
        raise _usage(param, "非空编号或类型名", "%s 不能为空" % param)
    return text


def _bounded_int(value, param, bounds, default):
    """把参数收成闭区间内的整数；`None` 取默认值，越界与形状不对都报 `USAGE`。"""
    low, high = bounds
    values = "%d～%d 的整数" % (low, high)
    if value is None:
        return default
    number = None
    if isinstance(value, bool):
        number = None
    elif isinstance(value, int):
        number = value
    elif isinstance(value, float) and float(value).is_integer():
        number = int(value)
    elif isinstance(value, str):
        try:
            number = int(value.strip())
        except ValueError:
            number = None
    if number is None:
        raise _usage(param, values, "%s 取 %s，收到 %r" % (param, values, value))
    if number < low or number > high:
        raise _usage(param, values, "%s 取 %s，收到 %d" % (param, values, number))
    return number


def _id_key(value):
    """实体编号的比较键：整数编号统一去掉前导零与 `.0`，类型名原样去空白。"""
    text = "" if value is None else str(value).strip()
    try:
        return str(int(float(text)))
    except (TypeError, ValueError, OverflowError):
        return text


def _cn_entity(entity_type):
    return {"user": "用户", "movie": "电影", "genre": "类型"}[entity_type]


# ---------------------------------------------------------------------------
# 取图
# ---------------------------------------------------------------------------

class _Graph(object):
    """一次查询读取的图谱视图：节点（含实体编号索引）、边、类型名清单。"""

    def __init__(self, version, data_version, nodes, by_entity, edges):
        self.version = version
        self.data_version = data_version
        self.nodes = nodes            # node_id -> 节点（多了 entity_type / entity_id）
        self.by_entity = by_entity    # (entity_type, entity_id) -> 节点
        self.edges = edges            # 边（多了 type）
        self.rated = [edge for edge in edges if edge["type"] == "rated"]

    def find(self, entity_type, text):
        return self.by_entity.get((entity_type, _id_key(text)))

    def has_rated_edge(self, node_id):
        """节点是否至少有一条训练期评分边（判定"在源表里但不在图里"用）。"""
        return any(edge["src"] == node_id or edge["dst"] == node_id
                   for edge in self.rated)

    def genre_names(self):
        return sorted(node["entity_id"] for node in self.nodes.values()
                      if node["entity_type"] == "genre")


def load_graph(repo_root, kg_version=None):
    """读一个就绪版本的三类节点与两类边；不存在的版本由 `ki.require_ready` 报错。"""
    version, manifest = ki.require_ready(repo_root, kg_version)
    manifest = manifest or {}
    data_version = manifest.get("data_version") or spec.DEFAULT_DATA_VERSION

    nodes, by_entity = {}, {}
    for entity_type in spec.ENTITY_TYPES:
        for record in store.read_nodes(repo_root, version, entity_type):
            node = dict(record)
            node["entity_type"] = entity_type
            entity_id = node.get(ENTITY_FIELD[entity_type])
            if entity_id is None:
                entity_id = str(node.get("node_id", "")).partition(":")[2]
            node["entity_id"] = _id_key(entity_id)
            node_id = node.get("node_id") or spec.node_id(entity_type, node["entity_id"])
            node["node_id"] = node_id
            nodes[node_id] = node
            by_entity[(entity_type, node["entity_id"])] = node

    edges = []
    for relation in ("rated", "belongs"):
        for edge in store.read_edges(repo_root, version, relation):
            edge["type"] = relation
            edges.append(edge)
    return _Graph(version, data_version, nodes, by_entity, edges)


def _published_entity_exists(repo_root, data_version, entity_type, text):
    """实体是否在本机发布缓存的三表里；缓存缺失时返回 None（无法核对）。

    存在性判定收在 `kg.existence` 一处：三个分析模块与查询模块都对同一份判定，
    这样"编号不存在"与"存在但不在图里"的结论不会在不同工具之间飘。
    """
    from . import existence

    known = existence.published_ids(repo_root, data_version, entity_type)
    if known is None:
        return None
    try:
        return int(str(text).strip()) in known
    except (TypeError, ValueError):
        return False


def _not_in_graph_error(entity_type, entity_id, version):
    """实体在源表里有记录、但训练期评分边为 0 的错误（契约 §2.2）。"""
    code = "USER_NOT_IN_GRAPH" if entity_type == "user" else "MOVIE_NOT_IN_GRAPH"
    return KGError(code,
                   "%s %s 在源表里存在，但训练期没有任何评分边，因此不在图谱 %s 中"
                   % (_cn_entity(entity_type), entity_id, version),
                   suggested_action="换一个训练期有评分的%s，或确认这次要查的图谱版本"
                   % _cn_entity(entity_type),
                   **{DETAIL_ID_FIELD[entity_type]: entity_id, "kg_version": version})


def _not_found(graph, repo_root, entity_type, text):
    """实体查无记录或在图外：按契约 §2.2 的顺序给出确定的一枚错误码。"""
    entity_id = _id_key(text)
    if entity_type == "genre":
        available = graph.genre_names()
        raise KGError("GENRE_NOT_FOUND", "类型名不在图谱的 18 个类型之内：%s" % text,
                      suggested_action="换一个 available_genres 里的类型名再试",
                      genre=text, available_genres=available)
    exists = _published_entity_exists(repo_root, graph.data_version, entity_type, text)
    if exists:
        raise _not_in_graph_error(entity_type, entity_id, graph.version)
    code = "USER_NOT_FOUND" if entity_type == "user" else "MOVIE_NOT_FOUND"
    source = "users.dat" if entity_type == "user" else "movies.dat"
    if exists is None:
        raise KGError(code,
                      "%s %s 不在图谱里（本机没有发布数据缓存，未能核对 %s）"
                      % (_cn_entity(entity_type), entity_id, source),
                      suggested_action="核对编号；如需核对原始表，先取一次发布数据",
                      verified_against="node_file_only",
                      **{DETAIL_ID_FIELD[entity_type]: entity_id})
    raise KGError(code, "%s %s 不在 %s 中" % (_cn_entity(entity_type), entity_id, source),
                  suggested_action="用 %s 里的原始编号再试" % source,
                  **{DETAIL_ID_FIELD[entity_type]: entity_id})


def _require_in_graph(graph, node):
    """节点存在但训练期评分边为 0：按契约 §2.2 报 `*_NOT_IN_GRAPH`。"""
    if node["entity_type"] not in ("user", "movie"):
        return
    if graph.has_rated_edge(node["node_id"]):
        return
    raise _not_in_graph_error(node["entity_type"], node["entity_id"], graph.version)


def _resolve_center(graph, repo_root, entity_type, entity_id):
    """按 4.10 的判定取中心节点；中心不存在时错误码与证据一致。"""
    node = graph.find(entity_type, entity_id)
    if node is None:
        _not_found(graph, repo_root, entity_type, entity_id)
    _require_in_graph(graph, node)
    return node


# ---------------------------------------------------------------------------
# 节点属性的取法与标签
# ---------------------------------------------------------------------------

def _attributes(node, entity_type, keys):
    """按给定键取节点属性；节点文件里没有的键不凭空补 `null`。"""
    aliases = ATTRIBUTE_SOURCE.get(entity_type, {})
    out = {}
    for key in keys:
        source = aliases.get(key, key)
        if source in node:
            out[key] = node[source]
    return out


def _label(node):
    entity_type = node["entity_type"]
    if entity_type == "user":
        return "用户 %s" % node["entity_id"]
    if entity_type == "movie":
        return node.get("title") or ("电影 %s" % node["entity_id"])
    return node["entity_id"]


# ---------------------------------------------------------------------------
# 4.10 get_graph_evidence
# ---------------------------------------------------------------------------

def _evidence_edge(edge, direction, version):
    """一条边的证据行；`rating` / `ts` / `is_high` 只有 `rated` 边有。"""
    rated = edge["type"] == "rated"
    return {
        "type": edge["type"],
        "direction": direction,
        "source_node": edge["src"],
        "target_node": edge["dst"],
        "weight": edge.get("weight"),
        "rating": edge.get("rating") if rated else None,
        "ts": edge.get("ts") if rated else None,
        "is_high": bool(edge.get("is_high")) if rated else None,
        # 进入 `proj-umg-v1` 的是高分评分边与全部类型边（契约 §3.1）。
        "in_projection": bool(edge.get("is_high")) if rated else True,
        "source": edge.get("source"),
        "kg_version": version,
    }


def _evidence_order(row):
    """证据排序：先 `rated` 后 `belongs`，同类按边权降序、时间降序、端点升序。"""
    return (0 if row["type"] == "rated" else 1,
            -float(row.get("weight") or 0.0),
            -(row.get("ts") or 0),
            row["source_node"], row["target_node"])


def _top(rows, limit):
    return sorted(rows, key=_evidence_order)[:limit]


def _derived_for_user(repo_root, version, user_id):
    """用户的群体与坐标；两者都没有时给 `None`（`evidence_type` 因此取 `raw_fact`）。"""
    clusters = store.read_clusters(repo_root, version)
    coords = store.read_coords(repo_root, version)
    # `read_clusters` 的键是 TSV 里的文本，`read_coords` 的键是整数：两种都试。
    cluster = clusters.get(user_id)
    if cluster is None:
        try:
            cluster = clusters.get(int(user_id))
        except (TypeError, ValueError):
            cluster = None
    coord = coords.get(user_id)
    if coord is None:
        try:
            coord = coords.get(int(user_id))
        except (TypeError, ValueError):
            coord = None

    derived = {}
    if cluster:
        derived["clusters"] = {
            "model_id": cluster.get("model_id"),
            "algorithm": cluster.get("algorithm"),
            "cluster_id": cluster.get("cluster_id"),
            "label": cluster.get("cluster_label"),
            "k": cluster.get("k"),
        }
    else:
        derived["clusters"] = None
    if coord:
        derived["coords"] = {
            "model_id": coord.get("model_id"),
            "algorithm": coord.get("algorithm"),
            "n_components": coord.get("n_components"),
            "values": list(coord.get("values") or []),
        }
    else:
        derived["coords"] = None

    if derived["clusters"] is None and derived["coords"] is None:
        return None, "raw_fact"
    # 契约 §4.10：无派生属性取 `raw_fact`，带群体且带坐标取 `mixed`；
    # 只有一半派生属性时取 `derived`（第三种取值，避免把半份证据说成混合证据）。
    if derived["clusters"] is not None and derived["coords"] is not None:
        return derived, "mixed"
    return derived, "derived"


def evidence(repo_root, entity_type, entity_id, limit=DEFAULT_LIMIT, kg_version=None):
    """实体与邻边证据（契约 §4.10）：属性、双向邻边、用户派生属性。"""
    entity_type = _entity_type(entity_type)
    entity_id = _required_text(entity_id, "entity_id")
    limit = _bounded_int(limit, "limit", LIMIT_RANGE, DEFAULT_LIMIT)

    graph = load_graph(repo_root, kg_version)
    node = _resolve_center(graph, repo_root, entity_type, entity_id)
    node_id = node["node_id"]

    incoming, outgoing = [], []
    for edge in graph.edges:
        if edge["src"] == node_id:
            outgoing.append(_evidence_edge(edge, "out", graph.version))
        elif edge["dst"] == node_id:
            incoming.append(_evidence_edge(edge, "in", graph.version))
    edges = _top(incoming, limit) + _top(outgoing, limit)

    derived, evidence_type = None, "raw_fact"
    if entity_type == "user":
        derived, evidence_type = _derived_for_user(repo_root, graph.version, node["entity_id"])

    entity = {
        "entity_type": entity_type,
        "entity_id": node["entity_id"],
        "node_id": node_id,
        "attributes": _attributes(node, entity_type, EVIDENCE_ATTRIBUTES[entity_type]),
        "source": node.get("source"),
        "train_cutoff": node.get("train_cutoff") or spec.T1_ISO,
        "kg_version": graph.version,
        "evidence_type": evidence_type,
    }
    return {"task_type": "kg_evidence",
            "kg_evidence": {"entity": entity, "edges": edges, "derived": derived}}


# ---------------------------------------------------------------------------
# 4.11 get_graph_subgraph
# ---------------------------------------------------------------------------

def _has_value(value):
    return value is not None and str(value).strip() != ""


def _parse_node_types(value):
    """`node_types` 逗号串 → 去重后的类型列表；空、未知类型都报 `USAGE`。"""
    text = DEFAULT_NODE_TYPES if value is None else str(value)
    types = []
    for part in text.split(","):
        name = part.strip().lower()
        if not name:
            continue
        if name not in spec.ENTITY_TYPES:
            raise _usage("node_types", "user,movie,genre 的逗号分隔子集",
                         "node_types 里出现未知实体类型：%r" % part.strip())
        if name not in types:
            types.append(name)
    if not types:
        raise _usage("node_types", "user,movie,genre 的逗号分隔子集",
                     "node_types 至少要给出一种实体类型")
    return types


def _weighted_degrees(edges):
    """加权度：`rated` 取评分、`belongs` 取 1（契约 §4.11）。"""
    degree = {}
    for edge in edges:
        weight = float(edge["rating"]) if edge["type"] == "rated" else 1.0
        for node_id in (edge["src"], edge["dst"]):
            degree[node_id] = degree.get(node_id, 0.0) + weight
    return degree


def _neighbours(edges, frontier):
    """一步邻域：两类边都按双向走（遍历本身不按类型过滤，候选节点才过滤）。"""
    found = set()
    for edge in edges:
        if edge["src"] in frontier:
            found.add(edge["dst"])
        elif edge["dst"] in frontier:
            found.add(edge["src"])
    return found


def _reachable(edges, start, depth):
    """从 `start` 出发沿两类边双向走 `depth` 跳，返回含中心的可达节点集合。"""
    seen = {start}
    frontier = {start}
    for _ in range(depth):
        found = _neighbours(edges, frontier) - seen
        if not found:
            break
        seen |= found
        frontier = found
    return seen


def _by_degree(node_ids, degree):
    """加权度降序、`node_id` 升序（契约 §4.11 的排序口径）。"""
    return sorted(node_ids, key=lambda node_id: (-degree.get(node_id, 0.0), node_id))


def _ensure_type_floors(kept, ordered, nodes, wanted_types, minima, node_limit,
                        center_id=None):
    """截断后保证每种请求类型达到其数字下限。

    无中心默认视图按加权度截断时，类型节点的度通常低于热门电影/用户，会被
    全部挤出前 N 个；三列视图于是出现“类型 0”。这里先按类型保留下限，再用
    高加权度候选替换重复类型的末位节点；总节点上限不变。实际候选不足时
    保留实际数量，不补假节点。
    """
    out = list(kept)

    def count_type(entity_type):
        return sum(1 for node_id in out
                   if nodes[node_id]["entity_type"] == entity_type)

    def replace_slot(entity_type):
        """找一个可替换的末位节点，不碰中心、不碰低于自身下限的类型。"""
        for index in range(len(out) - 1, -1, -1):
            node_id = out[index]
            if center_id is not None and node_id == center_id:
                continue
            node_type = nodes[node_id]["entity_type"]
            floor = minima.get(node_type, 0)
            if count_type(node_type) > max(1, floor):
                return index
        return None

    for entity_type in wanted_types:
        required = minima.get(entity_type, 0)
        while count_type(entity_type) < required:
            replacement = next(
                (node_id for node_id in ordered
                 if node_id not in out
                 and nodes[node_id]["entity_type"] == entity_type),
                None,
            )
            if replacement is None:
                break
            if len(out) < node_limit:
                out.append(replacement)
                continue
            slot = replace_slot(entity_type)
            if slot is None:
                break
            out[slot] = replacement
    return out


def _subgraph_edge(edge):
    rated = edge["type"] == "rated"
    return {
        "edge_id": "%s:%s:%s" % (edge["type"], edge["src"], edge["dst"]),
        "type": edge["type"],
        "source_node": edge["src"],
        "target_node": edge["dst"],
        "weight": edge.get("weight"),
        "rating": edge.get("rating") if rated else None,
        "ts": edge.get("ts") if rated else None,
        "is_high": bool(edge.get("is_high")) if rated else None,
        "source": edge.get("source"),
    }


def _subgraph_edge_order(edge):
    return (0 if edge["type"] == "rated" else 1,
            edge["src"], edge["dst"], edge.get("ts") or 0)


def subgraph(repo_root, center_entity_type=None, center_entity_id=None,
             node_types=DEFAULT_NODE_TYPES, depth=DEFAULT_DEPTH,
             node_limit=DEFAULT_NODE_LIMIT, min_rating=DEFAULT_MIN_RATING,
             min_users=DEFAULT_MIN_PER_TYPE, min_movies=DEFAULT_MIN_PER_TYPE,
             min_genres=DEFAULT_MIN_PER_TYPE, kg_version=None):
    """图谱浏览子图（契约 §4.11）：事实层过滤 → 候选节点 → 截断 → 诱导边。"""
    has_type, has_id = _has_value(center_entity_type), _has_value(center_entity_id)
    if has_type != has_id:
        raise _usage("center_entity_type",
                     "中心类型与中心编号同时给出，或同时留空",
                     "中心参数只给了一个：center_entity_type=%r、center_entity_id=%r"
                     % (center_entity_type, center_entity_id))
    wanted_types = _parse_node_types(node_types)
    depth = _bounded_int(depth, "depth", DEPTH_RANGE, DEFAULT_DEPTH)
    node_limit = _bounded_int(node_limit, "node_limit", NODE_LIMIT_RANGE, DEFAULT_NODE_LIMIT)
    min_rating = _bounded_int(min_rating, "min_rating", MIN_RATING_RANGE, DEFAULT_MIN_RATING)
    minima = {
        "user": _bounded_int(min_users, "min_users", (0, node_limit),
                             DEFAULT_MIN_PER_TYPE),
        "movie": _bounded_int(min_movies, "min_movies", (0, node_limit),
                              DEFAULT_MIN_PER_TYPE),
        "genre": _bounded_int(min_genres, "min_genres", (0, node_limit),
                              DEFAULT_MIN_PER_TYPE),
    }
    requested_floors = sum(minima[entity_type] for entity_type in wanted_types)
    if requested_floors > node_limit:
        raise _usage(
            "min_users",
            "各请求类型的下限之和不能超过 node_limit",
            "下限之和 %d 超过节点上限 %d；请调小下限或调大 node_limit"
            % (requested_floors, node_limit),
        )

    graph = load_graph(repo_root, kg_version)

    center_node = None
    if has_type:
        center_type = _entity_type(center_entity_type, "center_entity_type")
        center_node = _resolve_center(graph, repo_root, center_type,
                                      _required_text(center_entity_id, "center_entity_id"))

    # 第一步：事实层过滤——类型边全留，评分边留 `rating >= min_rating`。
    facts = [edge for edge in graph.edges
             if edge["type"] == "belongs"
             or (edge["type"] == "rated" and edge["rating"] >= min_rating)]
    degree = _weighted_degrees(facts)

    # 第二步：候选节点。有中心时沿两类边双向走 `depth` 跳，无中心时取指定类型的全部节点。
    if center_node is not None:
        center_id = center_node["node_id"]
        reached = _reachable(facts, center_id, depth)
        candidates = [node_id for node_id in reached
                      if node_id in graph.nodes
                      and graph.nodes[node_id]["entity_type"] in wanted_types]
        if center_id not in candidates:
            candidates.append(center_id)     # 中心始终保留，即使类型不在 node_types 里
        center = {"entity_type": center_node["entity_type"],
                  "entity_id": center_node["entity_id"],
                  "node_id": center_id}
    else:
        center_id = None
        candidates = [node_id for node_id, node in graph.nodes.items()
                      if node["entity_type"] in wanted_types]
        center = None

    # 第三步：超上限时先保留中心，再按加权度降序、node_id 升序截断。
    ordered = _by_degree(candidates, degree)
    if center_id is not None and center_id in ordered:
        ordered.remove(center_id)
        ordered.insert(0, center_id)
    truncated = len(ordered) > node_limit
    kept = ordered[:node_limit]
    kept = _ensure_type_floors(
        kept, ordered, graph.nodes, wanted_types, minima, node_limit,
        center_id=center_id)

    if not kept:
        raise KGError("NO_VALID_CONNECTION", "在这个图谱版本上取不到可浏览的子图",
                      suggested_action="换一个中心实体，或放宽 min_rating、扩大 node_types 后再试",
                      candidate_count=0, neighbor_count=0)

    # 第四步：边取两端都在保留集合内的诱导边。
    kept_set = set(kept)
    kept_edges = sorted((edge for edge in facts
                         if edge["src"] in kept_set and edge["dst"] in kept_set),
                        key=_subgraph_edge_order)

    nodes = []
    for node_id in kept:
        node = graph.nodes[node_id]
        nodes.append({"node_id": node_id,
                      "entity_type": node["entity_type"],
                      "entity_id": node["entity_id"],
                      "label": _label(node),
                      "attributes": _attributes(node, node["entity_type"],
                                                SUBGRAPH_ATTRIBUTES[node["entity_type"]])})

    entity_counts = {entity_type: 0 for entity_type in spec.ENTITY_TYPES}
    for node in nodes:
        entity_counts[node["entity_type"]] += 1
    relation_counts = {"rated": 0, "belongs": 0}
    for edge in kept_edges:
        relation_counts[edge["type"]] += 1

    return {"task_type": "kg_subgraph",
            "kg_subgraph": {
                "kg_version": graph.version,
                "data_version": graph.data_version,
                "view": VIEW_FACTS,
                "center": center,
                "nodes": nodes,
                "edges": [_subgraph_edge(edge) for edge in kept_edges],
                "stats": {
                    "node_count": len(nodes),
                    "edge_count": len(kept_edges),
                    "entity_counts": entity_counts,
                    "relation_counts": relation_counts,
                    "truncated": truncated,
                    "node_limit": node_limit,
                    "min_rating": min_rating,
                    "depth": depth,
                    "minima": dict(minima),
                },
                "params": {
                    "center": center,
                    "node_types": ",".join(wanted_types),
                    "depth": depth,
                    "node_limit": node_limit,
                    "min_rating": min_rating,
                    "min_users": minima["user"],
                    "min_movies": minima["movie"],
                    "min_genres": minima["genre"],
                },
                "source_note": SOURCE_NOTE,
            }}
