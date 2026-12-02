# -*- coding: utf-8 -*-
"""迭代三「知识图谱」Agent 落地层：把远端 KG 能力收成 7 条 REST 的**薄封装**。

前端 `frontend/src/api/kg.ts` 只要 7 条入口（spec §4）：

    GET  /api/kg/versions           ← 远端 `list_kg_versions`
    GET  /api/kg/status             ← 远端 `get_kg_status`
    GET  /api/kg/evidence           ← 远端 `get_graph_evidence`
    GET  /api/kg/subgraph           ← 远端 `get_graph_subgraph`
    POST /api/kg/build              ← 远端 `build_knowledge_graph`
    GET  /api/kg/download           ← 远端 `/download/kg/{kg_version}/{path}`（见 mcp_download）
    GET  /api/kg/results/download   ← 远端 `/download/kg-result/{result_id}/{path}`

本层只做**参数整形 + 字段透传**：不产生任何业务数字、不重算指标、不补占位值。
查询类（evidence / subgraph）出参键名由远端给（`kg_evidence` / `kg_subgraph`），
与前端 `KgEvidenceResponse` / `KgSubgraphResponse` 对齐；构图与状态的信封字段
（`task_id` / `kg_version` / `status` / `stage` / `progress_percent` / `artifacts` …）
也全部原样透传，前端 `KgBuildResponse` / `KgStatusResponse` 直接消费。

错误语义复用 `agent/resources.py` 的 `_remote`（与模型、方案、数据端点完全一致）：
  * 未接入远端 → `MCP_UNAVAILABLE`，不发任何网络请求；
  * 远端 `ok=false` → **原样转述** `error.code` / `error.message` 与其余细节
    （如 `reason_kind`、`suggested_action`），不换结论、不改措辞；
  * 本地能判死的用法错误（缺必填、中心只给一半、数字不是数字）→ `USAGE`，
    在发请求前就拒掉，省一次往返也便于前端定位。
"""

from .resources import ResourceError, _remote


def _clean(args):
    """去掉 `None` 与空串：远端工具对“没给”和“给了空值”处理不同，别混。"""
    return {k: v for k, v in (args or {}).items()
            if v is not None and not (isinstance(v, str) and v.strip() == "")}


def _as_int(value, name, minimum=None, maximum=None):
    """query 里取来的是字符串；本机先转成整数，非法值直接判 `USAGE`。"""
    if value is None:
        return None
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        raise ResourceError(
            "USAGE", "%s 必须是整数，收到：%r" % (name, value),
            suggested_action="传整数，例如 10")
    if minimum is not None and number < minimum:
        raise ResourceError(
            "USAGE", "%s 不能小于 %d，收到：%d" % (name, minimum, number))
    if maximum is not None and number > maximum:
        raise ResourceError(
            "USAGE", "%s 不能大于 %d，收到：%d" % (name, maximum, number))
    return number


# ---------------------------------------------------------------------------
# 版本与状态
# ---------------------------------------------------------------------------

def list_versions(client):
    """列图谱版本（远端 `list_kg_versions`）→ `{"versions":[...], "latest_ready":…}`。

    远端已按创建时间倒序，并在没有就绪版本时给 `latest_ready: null`；两者都原样保留，
    本层不排序、不挑“最新”，也不在后端为空时编一个空版本。
    """
    env = _remote(client, "list_kg_versions")
    # 远端把结果包在 `kg_versions` 里（契约 §4.3）：
    #   {"ok":true,"task_type":"kg_versions","kg_versions":{"versions":[...],"latest_ready":…}}
    # 早期实现只看顶层 `versions`，导致「图谱已就绪但版本列表为空」，联调时必现。
    body = env.get("kg_versions")
    if not isinstance(body, dict):
        body = env
    versions = body.get("versions")
    versions = [dict(item) for item in versions if isinstance(item, dict)] \
        if isinstance(versions, list) else []
    latest = body.get("latest_ready")
    return {"versions": versions,
            "latest_ready": latest if isinstance(latest, str) else None}


def get_status(client, kg_version=None):
    """查图谱状态（远端 `get_kg_status`）；不给版本时由远端取最近就绪版本。

    返回远端信封里除 `ok` 外的**全部字段**：`kg_status`、`task_id`、`status`、
    `stage`、`progress_percent`、`artifacts`、`error` 等。构图排队/运行中时
    `kg_status` 可能为 `null`，前端据此显示进度而不是空表——本层不把它填成对象。
    """
    env = _remote(client, "get_kg_status",
                  _clean({"kg_version": kg_version}))
    payload = {k: v for k, v in env.items() if k != "ok"}
    payload.setdefault("kg_status", None)
    return payload


# ---------------------------------------------------------------------------
# 依据与子图
# ---------------------------------------------------------------------------

def get_evidence(client, entity_type, entity_id, limit=None, kg_version=None):
    """取实体依据（远端 `get_graph_evidence`）→ `{"kg_evidence":{...}}`。"""
    entity_type = (entity_type or "").strip()
    if not entity_type:
        raise ResourceError(
            "USAGE", "缺少 entity_type（user / movie / genre）",
            suggested_action="传 entity_type=movie 与 entity_id")
    entity_id = "" if entity_id is None else str(entity_id).strip()
    if not entity_id:
        raise ResourceError(
            "USAGE", "缺少 entity_id（原始编号或类型名）",
            suggested_action="传 entity_id，例如 1193 或 Drama")
    env = _remote(client, "get_graph_evidence", _clean({
        "entity_type": entity_type,
        "entity_id": entity_id,
        "limit": _as_int(limit, "limit", 1, 50),
        "kg_version": kg_version,
    }))
    return {"kg_evidence": env.get("kg_evidence")}


def get_subgraph(client, center_entity_type=None, center_entity_id=None,
                 node_types=None, depth=None, node_limit=None,
                 min_rating=None, min_users=None, min_movies=None,
                 min_genres=None, kg_version=None):
    """取局部子图（远端 `get_graph_subgraph`）→ `{"kg_subgraph":{...}}`。

    契约要求“中心的两个参数同给或同不给”（spec §4）：只给一半时本机直接判 `USAGE`，
    不发请求——否则远端会按“无中心、按加权度取节点”处理，用户看到的图跟他点的节点无关。
    """
    ctype = (center_entity_type or "").strip()
    cid = "" if center_entity_id is None else str(center_entity_id).strip()
    if bool(ctype) != bool(cid):
        raise ResourceError(
            "USAGE", "center_entity_type 与 center_entity_id 必须同时给或同时不给",
            suggested_action="要聚焦某个实体就两个都给；要不带中心浏览就两个都不给")
    env = _remote(client, "get_graph_subgraph", _clean({
        "center_entity_type": ctype,
        "center_entity_id": cid,
        "node_types": node_types,
        "depth": _as_int(depth, "depth", 1, 2),
        "node_limit": _as_int(node_limit, "node_limit", 10, 500),
        "min_rating": _as_int(min_rating, "min_rating", 1, 5),
        "min_users": _as_int(min_users, "min_users", 0, 500),
        "min_movies": _as_int(min_movies, "min_movies", 0, 500),
        "min_genres": _as_int(min_genres, "min_genres", 0, 500),
        "kg_version": kg_version,
    }))
    return {"kg_subgraph": env.get("kg_subgraph")}


# ---------------------------------------------------------------------------
# 构图
# ---------------------------------------------------------------------------

def build(client, body=None):
    """受理构图（远端 `build_knowledge_graph`）→ 立即返回 `task_id` / `kg_version`。

    异步语义由远端保证：本层只把 body 的五个可选键整形后转过去，**不等构图完成**，
    也不预生成版本号。`projection_params` 必须是对象，其余必须是字符串。
    """
    body = body if isinstance(body, dict) else {}
    projection = body.get("projection_params")
    if projection is not None and not isinstance(projection, dict):
        raise ResourceError(
            "USAGE", "projection_params 必须是对象（键值对）",
            suggested_action="例如 {\"sup\": 5, \"topk\": 10}")
    env = _remote(client, "build_knowledge_graph", _clean({
        "data_version": body.get("data_version"),
        "cluster_model_id": body.get("cluster_model_id"),
        "reduction_model_id": body.get("reduction_model_id"),
        "projection_params": projection,
        "tag": body.get("tag"),
    }))
    payload = {k: v for k, v in env.items() if k != "ok"}
    return payload
