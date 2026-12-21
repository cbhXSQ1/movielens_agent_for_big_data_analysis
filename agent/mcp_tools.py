# -*- coding: utf-8 -*-
"""远端能力服务的工具表（source=mcp）—— Agent 侧工具形状的权威来源。

参数名 / 默认值 / 枚举 / 取值范围以远端能力自描述为准
（`hadoop/mcpserver/tools.py` 的 `TOOLS`）。本表是「对端」（Agent）据以刷新
自己工具表的权威形状；运行时可用能力自描述校验一致性。

只有「快速演示清洗」(`quick_clean_demo`) 留在本机，见 `LOCAL_ONLY_TOOLS`。
"""

SOURCE_MCP = "mcp"

#: 参数类型（与远端 `hadoop/mcpserver/tools.py` 的取值对齐）。
PARAM_STRING = "string"
PARAM_INT = "int"
PARAM_BOOL = "bool"
PARAM_ENUM = "enum"
PARAM_OBJECT = "object"
PARAM_NUMBER = "number"

#: 远端参数类型 → JSON Schema 类型。
_JSON_TYPE = {
    PARAM_STRING: "string",
    PARAM_INT: "integer",
    PARAM_BOOL: "boolean",
    PARAM_ENUM: "string",
    PARAM_OBJECT: "object",
    PARAM_NUMBER: "number",
}


def _param(name, type_, description, required=False, default=None,
           values=None, minimum=None, maximum=None):
    """一条远端参数说明（照 apparat 侧 `_p` 的形状，供 `_schema` 转 JSON Schema）。"""
    return {
        "name": name,
        "type": type_,
        "description": description,
        "required": bool(required),
        "default": default,
        "values": tuple(values) if values is not None else None,
        "minimum": minimum,
        "maximum": maximum,
    }


def _schema(params):
    """把远端参数列表转成 JSON Schema 的 object 形态（properties + required）。"""
    props = {}
    required = []
    for param in params:
        entry = {"type": _JSON_TYPE.get(param["type"], param["type"])}
        if param["description"]:
            entry["description"] = param["description"]
        if param["values"] is not None:
            entry["enum"] = list(param["values"])
        if param["default"] is not None:
            entry["default"] = param["default"]
        if param["minimum"] is not None:
            entry["minimum"] = param["minimum"]
        if param["maximum"] is not None:
            entry["maximum"] = param["maximum"]
        props[param["name"]] = entry
        if param["required"]:
            required.append(param["name"])
    return {"type": "object", "properties": props, "required": required}


def _tool(name, description, params, long_running, estimated_seconds):
    return {
        "name": name,
        "source": SOURCE_MCP,
        "long_running": long_running,
        "estimated_seconds": estimated_seconds,
        "description": description,
        "parameters": _schema(params),
    }


# ---------------------------------------------------------------------------
# 复用参数说明（与远端同名同默认值）
# ---------------------------------------------------------------------------

TASK_ID = _param("task_id", PARAM_STRING, "任务编号。", required=True)

SCOPE = _param(
    "scope", PARAM_ENUM,
    "数据范围。全部：完整数据，正式用途；小样本：仅联调，且不会进入发布区。",
    default="full", values=("full", "sample"))

RULES = _param(
    "rules", PARAM_STRING,
    "清洗方案文件路径。缺省用已登记的默认方案；自定义方案请先校验再执行。")

SCORING = _param(
    "scoring", PARAM_STRING,
    "评分方案文件路径。缺省用已登记的默认方案；自定义方案请先校验再执行。")

DATA_VERSION = _param(
    "data_version", PARAM_STRING,
    "数据版本号。缺省取方案里声明的版本；与方案声明不一致会被拒绝。")

TAG = _param("tag", PARAM_STRING, "任务标签，便于人辨认，不影响执行结果。")

FORCE = _param(
    "force", PARAM_BOOL,
    "忽略「已有任务在运行」的冲突。默认关闭；开启后返回里会提示风险。",
    default=False)


# ---------------------------------------------------------------------------
# 迭代二 ML 参数说明（数据契约 §1；超参白名单见 §1.3）
# ---------------------------------------------------------------------------

ML_DATA_VERSION = _param(
    "data_version", PARAM_STRING,
    "数据版本号。缺省用发布区当前版本；版本不存在时返回 DEPENDENCY_MISSING。")

CLASSIFIER_PARAMS = _param(
    "params", PARAM_OBJECT,
    "算法超参键值对，未知键会被拒绝。可用键：n_estimators（随机森林树数，10～500，"
    "默认 120）、max_depth（随机森林最大深度，2～40，null 表示不限，默认 null）、"
    "min_samples_leaf（随机森林叶最小样本数，1～200，默认 1）、threshold（判定正类的"
    "概率阈值，0.05～0.95，默认 0.5）、alpha（朴素贝叶斯拉普拉斯平滑，0.001～10，"
    "默认 1.0）。")

CLUSTER_PARAMS = _param(
    "params", PARAM_OBJECT,
    "算法超参键值对，未知键会被拒绝。可用键：random_state（可复现种子，默认 42）、"
    "max_iter（迭代上限，50～2000，默认 300）。")

REDUCE_PARAMS = _param(
    "params", PARAM_OBJECT,
    "算法超参键值对，未知键会被拒绝。可用键：random_state（可复现种子，默认 42）；"
    "NMF 另有 init（nndsvda / random，默认 nndsvda）、max_iter（迭代上限，50～2000，"
    "默认 400）。")


# ---------------------------------------------------------------------------
# 30 项远端能力（逐项照 `hadoop/mcpserver/tools.py` 转写）
# ---------------------------------------------------------------------------

REMOTE_TOOL_SPECS = {
    # ---- 与现有动作一一对应 ----
    "validate_config": _tool(
        "validate_config",
        "校验清洗方案与评分方案是否合法，不读取也不改动任何数据。自定义方案必须先过这一步。",
        (RULES, SCORING), False, 3),
    "list_schemes": _tool(
        "list_schemes",
        "列出已登记的清洗方案与评分方案（含默认方案与已上传的自定义方案）。",
        (), False, 1),
    "start_cleaning_task": _tool(
        "start_cleaning_task",
        "发起完整流程：清洗、清洗前后评分、发布。异步受理，立即返回任务编号。",
        (SCOPE, DATA_VERSION, TAG, FORCE, RULES, SCORING), True, 1500),
    "start_clean_task": _tool(
        "start_clean_task",
        "只跑清洗链，不评分、不发布。适合先看清洗结果再决定是否评分。",
        (SCOPE, DATA_VERSION, TAG, FORCE, RULES, SCORING), True, 900),
    "score_task": _tool(
        "score_task",
        "单独评分：可对原始数据、某个任务的清洗产物、或已发布数据评分。不发布任何数据。",
        (
            _param("source", PARAM_ENUM,
                   "评分对象。原始：对原始三表评分；已发布：对发布区某个数据版本评分；"
                   "指定任务：对某个任务的清洗产物评分。",
                   required=True, values=("raw", "published", "task")),
            _param("from_task", PARAM_STRING,
                   "来源任务编号。评分对象为「指定任务」时必填，且该任务必须是成功状态、"
                   "清洗产物存在。"),
            SCORING, TAG,
        ), True, 300),
    "get_task_status": _tool(
        "get_task_status",
        "查询任务的当前状态、所处阶段与进度百分比；有版本与时间边界时一并返回。",
        (TASK_ID,), False, 1),
    "get_task_result": _tool(
        "get_task_result",
        "取一个已成功任务的权威结果：评分对比、数据量变化、隔离统计、版本与时间边界。"
        "未完成时会明确拒绝。",
        (TASK_ID,), False, 1),
    "get_samples": _tool(
        "get_samples",
        "取清洗后的样本，或隔离区的样本（带命中规则与原因）。",
        (
            TASK_ID,
            _param("sample_type", PARAM_ENUM,
                   "样本类型。清洗后：清洗产物里的记录；隔离区：被隔离的记录。",
                   default="cleaned", values=("cleaned", "quarantine")),
            _param("table", PARAM_ENUM, "表名。", default="movies",
                   values=("movies", "ratings", "users")),
            _param("limit", PARAM_INT, "返回条数（本端上限 2000，执行侧无上限）。",
                   default=5, minimum=0, maximum=2000),
        ), False, 1),
    "get_report": _tool(
        "get_report",
        "取评估报告：全文版或结构化版。",
        (
            TASK_ID,
            _param("format", PARAM_ENUM,
                   "报告格式。全文：Markdown 全文；结构化：结构化数据。",
                   default="json", values=("md", "json")),
        ), False, 1),
    "list_tasks": _tool(
        "list_tasks",
        "列出最近的任务及其状态、开始时间与数据版本。",
        (), False, 1),

    # ---- 取证与自描述 ----
    "list_published_versions": _tool(
        "list_published_versions",
        "列出发布区里的数据版本：版本名、来源任务、三表文件与大小、发布时间。"
        "没有发布过就返回空列表。",
        (), False, 2),
    "list_task_files": _tool(
        "list_task_files",
        "列出某个任务目录下的产物文件：相对路径、大小、类型。",
        (TASK_ID,), False, 1),
    "read_task_file": _tool(
        "read_task_file",
        "读取某个任务产物的内容。只对文本、结构化数据与 Markdown 返回内容，且有大小上限；"
        "其余类型只回不可预览。",
        (
            TASK_ID,
            _param("path", PARAM_STRING,
                   "产物文件的相对路径，取自「列任务产物文件」的结果。", required=True),
            _param("max_bytes", PARAM_INT, "最多读取多少字节。",
                   default=262144, minimum=1, maximum=1048576),
        ), False, 1),
    "get_job_counters": _tool(
        "get_job_counters",
        "取某个任务里隔离、去重、修复等计数，全部来自该任务真实产物。",
        (TASK_ID,), False, 1),
    "get_job_logs": _tool(
        "get_job_logs",
        "取某个任务运行时的日志尾部片段，用于排查失败原因；有行数上限。",
        (
            TASK_ID,
            _param("kind", PARAM_ENUM,
                   "日志来源。执行日志：驱动整体流程的日志；作业日志：具体作业的日志；"
                   "全部：两者都取。",
                   default="driver", values=("driver", "job", "all")),
            _param("lines", PARAM_INT, "返回尾部多少行。",
                   default=100, minimum=1, maximum=2000),
        ), False, 1),
    "list_raw_datasets": _tool(
        "list_raw_datasets",
        "列出原始区里已有的数据集与文件（名称、大小、更新时间）。"
        "原始数据只由运维放到这台机器上，本服务不提供上传。",
        (), False, 2),
    "get_scheme_content": _tool(
        "get_scheme_content",
        "取清洗规则或评分方案的完整内容（供「评分依据」展示）。只允许读取已登记的方案文件。",
        (
            _param("name", PARAM_STRING,
                   "方案文件名，取自「列方案」的结果（例如 scoring_scheme.v1.json）。",
                   required=True),
        ), False, 1),
    "upload_scheme": _tool(
        "upload_scheme",
        "上传一份自定义清洗规则或评分方案并登记落盘，随后可用于校验与发起任务。"
        "同名方案默认不覆盖；默认方案不允许被上传覆盖。",
        (
            _param("name", PARAM_STRING,
                   "方案文件名（单层，必须以 .json 结尾，例如 custom_rules.json）。",
                   required=True),
            _param("content", PARAM_STRING,
                   "方案 JSON 文本内容。", required=True),
            _param("type", PARAM_ENUM,
                   "方案类型。清洗规则：清洗方案；评分方案：评分方案。缺省按内容判定。",
                   values=("cleaning_rules", "scoring_scheme")),
            _param("overwrite", PARAM_BOOL,
                   "是否允许覆盖同名方案。默认关闭；默认方案即使开启也不允许覆盖。",
                   default=False),
        ), False, 3),
    "delete_scheme": _tool(
        "delete_scheme",
        "删除一个自定义方案文件（与「上传方案」成对）。两道护栏：随仓库交付的"
        "两份默认方案永远不可删除；当前有任务在跑时先不删。删除不可恢复，调用前请确认。",
        (
            _param("name", PARAM_STRING,
                   "要删除的方案文件名：单层文件名、以 .json 结尾（取自「列方案」的结果）。",
                   required=True),
        ), False, 2),
    "describe_capabilities": _tool(
        "describe_capabilities",
        "返回本端全部能力、各自参数、读写属性、是否长耗时与预计耗时，以及契约版本。"
        "对端据此刷新工具表。",
        (), False, 1),

    # ---- 补充：等待、取消、占用状态、健康检查 ----
    "wait_for_task": _tool(
        "wait_for_task",
        "挂起等待，直到任务进入终态或到达等待上限（单次上限三十分钟）。"
        "超时如实回仍在运行、不算失败；建议一次等几分钟（例如 120～300 秒），超时后再调一次。",
        (
            TASK_ID,
            _param("timeout_seconds", PARAM_INT,
                   "最多等待多少秒（本端上限 1800，超出按上限执行并在返回里注明）。",
                   default=300, minimum=0, maximum=1800),
        ), True, 300),
    "cancel_task": _tool(
        "cancel_task",
        "请求中止一个正在排队或运行的任务。会如实回报是否真的停住，并把任务状态落成已中止。",
        (TASK_ID,), False, 5),
    "get_scheduler_state": _tool(
        "get_scheduler_state",
        "当前有没有任务在占用执行位、占用者是谁、如何解除。"
        "用于向用户解释「现在为什么发不出去」。",
        (), False, 1),
    "health_check": _tool(
        "health_check",
        "探活：返回服务是否正常、契约版本与启动时间。不触发任何任务。",
        (), False, 1),

    # ---- 迭代二：机器学习（分类 / 聚类 / 降维 / 预测 / 模型库）----
    "train_classifier": _tool(
        "train_classifier",
        "训练「某用户对某电影是否高分（≥4）」的分类模型。异步受理，返回模型编号"
        "（与任务编号同值）。",
        (
            _param("algorithm", PARAM_ENUM,
                   "分类算法。朴素贝叶斯：拉普拉斯平滑朴素贝叶斯；"
                   "随机森林：树集成。",
                   required=True, values=("naive_bayes", "random_forest")),
            ML_DATA_VERSION, TAG, CLASSIFIER_PARAMS,
        ), True, 600),
    "cluster_users": _tool(
        "cluster_users",
        "对用户做偏好画像聚类。异步受理，返回模型编号（与任务编号同值）。",
        (
            _param("algorithm", PARAM_ENUM,
                   "聚类算法。K 均值：按距离聚类；层次：凝聚层次聚类。"
                   "两种算法共用同一个 k。",
                   required=True, values=("kmeans", "hierarchical")),
            _param("k", PARAM_INT,
                   "簇数。缺省由端侧按轮廓系数与肘部法选定。",
                   minimum=2, maximum=50),
            ML_DATA_VERSION, TAG, CLUSTER_PARAMS,
        ), True, 300),
    "reduce_dimensions": _tool(
        "reduce_dimensions",
        "对用户画像做降维，并给出降维前后的聚类一致性对比。异步受理，返回模型编号"
        "（与任务编号同值）。",
        (
            _param("algorithm", PARAM_ENUM,
                   "降维算法。主成分分析：线性降维；非负矩阵分解：非负分解。",
                   required=True, values=("pca", "nmf")),
            _param("n_components", PARAM_INT,
                   "目标维度。缺省由端侧选定，且不超过画像维度。",
                   minimum=2, maximum=20),
            ML_DATA_VERSION, TAG, REDUCE_PARAMS,
        ), True, 300),
    "predict_high_rating": _tool(
        "predict_high_rating",
        "用已登记的分类模型对单条「用户 × 电影」预测是否高分。按需加载模型，不常驻内存。",
        (
            _param("model_id", PARAM_STRING,
                   "模型编号，必须是已登记的分类模型；不存在返回 MODEL_NOT_FOUND。",
                   required=True),
            _param("user_id", PARAM_STRING,
                   "用户编号（数字可传，按字符串回显）；不存在于发布数据返回 USAGE。",
                   required=True),
            _param("movie_id", PARAM_STRING,
                   "电影编号（数字可传，按字符串回显）；不存在于发布数据返回 USAGE。",
                   required=True),
        ), False, 3),
    "list_ml_models": _tool(
        "list_ml_models",
        "列出已登记的机器学习模型及其摘要指标。",
        (), False, 1),
    "get_ml_model": _tool(
        "get_ml_model",
        "取一个模型的详情：生效参数、指标、产物清单与时间边界。",
        (
            _param("model_id", PARAM_STRING,
                   "模型编号；不存在返回 MODEL_NOT_FOUND。", required=True),
        ), False, 1),


    # ---- 迭代三 · 知识图谱（构图与状态、推荐、图挖掘、链接、查询）----
    "build_knowledge_graph": _tool(
        "build_knowledge_graph",
        "构图、校验与登记：读取发布区三表，写入用户、电影、类型三类节点与两类边，挂上聚类群体与降维坐标，校验后登记图谱版本。异步受理，立即返回图谱版本编号。",
        (
            _param("data_version", PARAM_STRING,
                   "数据版本。缺省取发布区当前版本。"),
            _param("cluster_model_id", PARAM_STRING,
                   "聚类模型编号，供用户派生属性使用。缺省取最近一次聚类模型。"),
            _param("reduction_model_id", PARAM_STRING,
                   "降维模型编号，供用户坐标使用。缺省取最近一次降维模型。"),
            _param("projection_params", PARAM_OBJECT,
                   "投影参数（键值对），键与范围见图谱参数配置。缺省取配置登记值。"),
            _param("tag", PARAM_STRING,
                   "任务标签，便于人辨认，不影响计算。"),
        ), True, 60),
    "get_kg_status": _tool(
        "get_kg_status",
        "查询某个图谱版本的状态、计数、覆盖、校验结论与三份投影的参数。缺省查最近一次通过校验的版本。",
        (
            _param("kg_version", PARAM_STRING,
                   "图谱版本编号，形如 kg-20261201-120000-a1b2。缺省取最近一次通过校验的版本。"),
        ), False, 1),
    "list_kg_versions": _tool(
        "list_kg_versions",
        "列出已登记的图谱版本与最近一次通过校验的版本。",
        (), False, 1),
    "recommend_content_tfidf": _tool(
        "recommend_content_tfidf",
        "按电影的类型与标题构建文档画像，用余弦相似度推荐电影，并给出共享词与来源电影作为依据。",
        (
            _param("user_id", PARAM_STRING,
                   "用户编号。", required=True),
            _param("top_n", PARAM_INT,
                   "返回条数。", default=10, minimum=1, maximum=50),
            _param("exclude_movie_ids", PARAM_STRING,
                   "要排除的电影编号，英文逗号分隔，最多 200 个。"),
            _param("kg_version", PARAM_STRING,
                   "图谱版本编号，形如 kg-20261201-120000-a1b2。缺省取最近一次通过校验的版本。"),
        ), False, 2),
    "recommend_user_cf": _tool(
        "recommend_user_cf",
        "按用户之间的口味相似度推荐电影，给出相似用户与共同评分作为依据。",
        (
            _param("user_id", PARAM_STRING,
                   "用户编号。", required=True),
            _param("top_n", PARAM_INT,
                   "返回条数。", default=10, minimum=1, maximum=50),
            _param("neighbor_k", PARAM_INT,
                   "参与预测的邻居个数。", default=30, minimum=5, maximum=200),
            _param("min_common", PARAM_INT,
                   "共同评分下限，低于此值的用户对不参与。", default=5, minimum=1, maximum=50),
            _param("exclude_movie_ids", PARAM_STRING,
                   "要排除的电影编号，英文逗号分隔，最多 200 个。"),
            _param("kg_version", PARAM_STRING,
                   "图谱版本编号，形如 kg-20261201-120000-a1b2。缺省取最近一次通过校验的版本。"),
        ), False, 5),
    "mine_communities_modularity": _tool(
        "mine_communities_modularity",
        "在电影相似度图上做模块度最大化的社区划分，给出社区规模、代表电影与自动标签，并给出代表性子图。",
        (
            _param("resolution", PARAM_NUMBER,
                   "分辨率参数，调大时社区变多、每个社区变小。", default=1.0, minimum=0.1, maximum=5.0),
            _param("min_size", PARAM_INT,
                   "社区规模下限，小于该值的社区并入相邻社区。", default=2, minimum=1, maximum=1000),
            _param("target_movie_id", PARAM_STRING,
                   "目标电影编号，给出该电影所属社区。"),
            _param("target_community_id", PARAM_INT,
                   "目标社区编号，给出该社区摘要。", minimum=0),
            _param("subgraph_scope", PARAM_ENUM,
                   "子图取法：规模前五个社区，或只取目标社区。", default='top', values=('top', 'target')),
            _param("kg_version", PARAM_STRING,
                   "图谱版本编号，形如 kg-20261201-120000-a1b2。缺省取最近一次通过校验的版本。"),
        ), False, 10),
    "mine_communities_kmeans": _tool(
        "mine_communities_kmeans",
        "在电影相似度图上做 K-Means 社区划分，给出社区规模、代表电影、轮廓系数与代表性子图。",
        (
            _param("k", PARAM_INT,
                   "社区数量。", required=True, minimum=2, maximum=50),
            _param("similarity", PARAM_ENUM,
                   "相似度取法：只用结构相似度，或叠加类型属性相似度。", default='structure', values=('structure', 'structure_attribute')),
            _param("attr_weight", PARAM_NUMBER,
                   "类型属性相似度的权重，叠加模式时生效。", default=0.7, minimum=0.0, maximum=1.0),
            _param("min_size", PARAM_INT,
                   "社区规模下限。", default=2, minimum=1, maximum=1000),
            _param("max_iter", PARAM_INT,
                   "迭代上限。", default=300, minimum=50, maximum=2000),
            _param("n_init", PARAM_INT,
                   "初始化次数，取组内平方和最小的一组。", default=10, minimum=1, maximum=50),
            _param("random_state", PARAM_INT,
                   "随机种子。", default=42, minimum=0, maximum=2147483647),
            _param("target_movie_id", PARAM_STRING,
                   "目标电影编号，给出该电影所属社区。"),
            _param("target_community_id", PARAM_INT,
                   "目标社区编号，给出该社区摘要。", minimum=0),
            _param("subgraph_scope", PARAM_ENUM,
                   "子图取法：规模前五个社区，或只取目标社区。", default='top', values=('top', 'target')),
            _param("kg_version", PARAM_STRING,
                   "图谱版本编号，形如 kg-20261201-120000-a1b2。缺省取最近一次通过校验的版本。"),
        ), False, 10),
    "rank_movies_pagerank": _tool(
        "rank_movies_pagerank",
        "在用户、电影、类型三类节点组成的图上做随机游走，按电影节点的质量占比排序。",
        (
            _param("damping", PARAM_NUMBER,
                   "阻尼系数，继续沿边走的质量比例。", default=0.85, minimum=0.5, maximum=0.95),
            _param("tolerance", PARAM_NUMBER,
                   "收敛容差，相邻两轮残差小于该值时停止。", default=1e-12, minimum=1e-15, maximum=1e-06),
            _param("max_iter", PARAM_INT,
                   "迭代上限。", default=300, minimum=50, maximum=1000),
            _param("top_k", PARAM_INT,
                   "返回条数。", default=20, minimum=1, maximum=200),
            _param("kg_version", PARAM_STRING,
                   "图谱版本编号，形如 kg-20261201-120000-a1b2。缺省取最近一次通过校验的版本。"),
        ), False, 8),
    "rank_movies_topic_pagerank": _tool(
        "rank_movies_topic_pagerank",
        "把随机跳转集中在种子集合上，按电影在候选集中的质量占比排序，并给出与全局排序的名次变化。",
        (
            _param("topic", PARAM_STRING,
                   "主题（类型名），多个用英文逗号分隔，最多 5 个。"),
            _param("seed_movies", PARAM_STRING,
                   "种子电影编号，英文逗号分隔，最多 200 个。"),
            _param("user_id", PARAM_STRING,
                   "用户编号，种子取该用户训练期高评分电影。"),
            _param("seed_mode", PARAM_ENUM,
                   "类型种子的取法：全部成员，或按高评分次数取前若干。", default='all', values=('all', 'top_n')),
            _param("seed_n", PARAM_INT,
                   "按高评分次数取前若干部，种子取法为前若干时生效。", default=50, minimum=1, maximum=200),
            _param("seed_weight", PARAM_ENUM,
                   "种子权重：每个种子取 1，或按电影类型数取倒数。", default='uniform', values=('uniform', 'fractional')),
            _param("candidate_scope", PARAM_ENUM,
                   "候选集：主题成员，或多主题成员并集。", default='topic', values=('topic', 'mixed')),
            _param("damping", PARAM_NUMBER,
                   "阻尼系数。", default=0.85, minimum=0.5, maximum=0.95),
            _param("tolerance", PARAM_NUMBER,
                   "收敛容差。", default=1e-12, minimum=1e-15, maximum=1e-06),
            _param("max_iter", PARAM_INT,
                   "迭代上限。", default=300, minimum=50, maximum=1000),
            _param("top_k", PARAM_INT,
                   "返回条数。", default=20, minimum=1, maximum=200),
            _param("kg_version", PARAM_STRING,
                   "图谱版本编号，形如 kg-20261201-120000-a1b2。缺省取最近一次通过校验的版本。"),
        ), False, 8),
    "get_graph_evidence": _tool(
        "get_graph_evidence",
        "取一个实体的属性、入边与出边、以及用户的群体与坐标，作为推荐与排序结论的依据。",
        (
            _param("entity_type", PARAM_ENUM,
                   "实体类型。", required=True, values=('user', 'movie', 'genre')),
            _param("entity_id", PARAM_STRING,
                   "原始编号或类型名。", required=True),
            _param("limit", PARAM_INT,
                   "每个方向返回的边数上限。", default=10, minimum=1, maximum=50),
            _param("kg_version", PARAM_STRING,
                   "图谱版本编号，形如 kg-20261201-120000-a1b2。缺省取最近一次通过校验的版本。"),
        ), False, 1),
    "get_graph_subgraph": _tool(
        "get_graph_subgraph",
        "按中心与深度取一张局部图，供图谱浏览；无中心时按加权度取节点。",
        (
            _param("center_entity_type", PARAM_ENUM,
                   "中心实体类型。", values=('user', 'movie', 'genre')),
            _param("center_entity_id", PARAM_STRING,
                   "中心实体编号或类型名。"),
            _param("node_types", PARAM_STRING,
                   "保留的实体类型，英文逗号分隔，缺省三类全取。"),
            _param("depth", PARAM_INT,
                   "从中心出发的跳数。", default=2, minimum=1, maximum=2),
            _param("node_limit", PARAM_INT,
                   "节点数上限。", default=65, minimum=10, maximum=500),
            _param("min_rating", PARAM_INT,
                   "评分边下限，低于该评分的评分边不参与。", default=1, minimum=1, maximum=5),
            _param("min_users", PARAM_INT,
                   "用户节点下限；与 min_movies/min_genres 之和不得超过 node_limit。",
                   default=1, minimum=0, maximum=500),
            _param("min_movies", PARAM_INT,
                   "电影节点下限；与 min_users/min_genres 之和不得超过 node_limit。",
                   default=1, minimum=0, maximum=500),
            _param("min_genres", PARAM_INT,
                   "类型节点下限；与 min_users/min_movies 之和不得超过 node_limit。",
                   default=1, minimum=0, maximum=500),
            _param("kg_version", PARAM_STRING,
                   "图谱版本编号，形如 kg-20261201-120000-a1b2。缺省取最近一次通过校验的版本。"),
        ), False, 2),

    # ---- 程序化工具调用（PTC）：在 Hadoop VM 内执行 Python 程序 ----
    "ptc_run_program": _tool(
        "ptc_run_program",
        "在 Hadoop 虚拟机内运行一段 PTC（程序化工具调用）Python 程序，程序通过 "
        "call_tool(name, args) 调用远端其它工具，只返回程序最后打印的 JSON 摘要。",
        (
            _param("code", PARAM_STRING,
                   "PTC Python 程序源码。程序里通过 call_tool(工具名, 参数字典) "
                   "调用工具，最后 print(json.dumps(summary, ensure_ascii=False))。",
                   required=True),
            _param("timeout_sec", PARAM_INT,
                   "程序执行超时时间（秒）。缺省 300，最小 1，最大 900。",
                   default=300, minimum=1, maximum=900),
        ), True, 300),
}

#: 本机专属能力（不来自远端）：只有快速演示清洗。
LOCAL_ONLY_TOOLS = ("quick_clean_demo",)


def remote_tool_names():
    """全部远端工具名（按清单顺序）。"""
    return tuple(REMOTE_TOOL_SPECS.keys())


def spec_for(name):
    """按名取远端工具定义；不存在（含本机专属）返回 None。"""
    return REMOTE_TOOL_SPECS.get(name)
