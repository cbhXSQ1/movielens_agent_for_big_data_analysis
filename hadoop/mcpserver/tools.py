# -*- coding: utf-8 -*-
"""mcpserver/tools.py —— 对外能力清单（二十项）与能力自描述。

这份清单是**对端工具表的权威来源**：对端据 `describe_capabilities` 刷新自己的
工具表，不需要两端各维护一份。因此每条都必须写全：名称、中文标题、一句话说明、
参数（类型/必填/默认值/取值范围）、来源、只读还是写入、是否长耗时、预计耗时。

清单与 `docs/hadoop/迭代一重构_MCP_实现方案.md` §3 一一对应：
  * §3.1 十项：与现有 driver 动作一一对应；
  * §3.2 六项：取证与自描述；
  * §3.3 四项：等待、取消、占用状态、健康检查（要求文档点名要、但没单列成工具）。

参数取值的枚举一律与 driver 真实实现对齐（`values` 即 driver 接受的字面量），
测试里会与 driver 常量逐项比对，防止两边漂移。

本模块只用标准库，不导入官方协议包 —— 契约表要能在裸解释器里被列出与断言。
"""

from .contract import (
    INTERFACE_VERSION,
    DRIVER_INTERFACE_VERSION,
    STATUSES,
    STATUS_LABELS,
    STRUCTURED_ERROR_CODES,
)

# ---------------------------------------------------------------------------
# 参数构造小工具（把重复的字段说明收敛，避免二十条表里各写一遍）
# ---------------------------------------------------------------------------

#: 参数类型：string / int / bool / enum
PARAM_STRING = "string"
PARAM_INT = "int"
PARAM_BOOL = "bool"
PARAM_ENUM = "enum"
PARAM_OBJECT = "object"
PARAM_NUMBER = "number"


def _p(name, type_, description, required=False, default=None,
       values=None, minimum=None, maximum=None):
    """一条参数说明。`values` 仅对枚举有意义；`minimum`/`maximum` 仅对整数有意义。"""
    item = {
        "name": name,
        "type": type_,
        "description": description,
        "required": bool(required),
        "default": default,
    }
    if values is not None:
        item["values"] = tuple(values)
    if minimum is not None:
        item["minimum"] = minimum
    if maximum is not None:
        item["maximum"] = maximum
    return item


TASK_ID = lambda desc="任务编号。": _p("task_id", PARAM_STRING, desc, required=True)  # noqa: E731

SCOPE = _p(
    "scope", PARAM_ENUM,
    "数据范围。全部：完整数据，正式用途；小样本：仅联调，且不会进入发布区。",
    default="full", values=("full", "sample"),
)

RULES = _p(
    "rules", PARAM_STRING,
    "清洗方案文件路径。缺省用已登记的默认方案；自定义方案请先校验再执行。",
)

SCORING = _p(
    "scoring", PARAM_STRING,
    "评分方案文件路径。缺省用已登记的默认方案；自定义方案请先校验再执行。",
)

DATA_VERSION = _p(
    "data_version", PARAM_STRING,
    "数据版本号。缺省取方案里声明的版本；与方案声明不一致会被拒绝。",
)

TAG = _p("tag", PARAM_STRING, "任务标签，便于人辨认，不影响执行结果。")

FORCE = _p(
    "force", PARAM_BOOL,
    "忽略「已有任务在运行」的冲突。默认关闭；开启后返回里会提示风险。",
    default=False,
)

# ---------------------------------------------------------------------------
# 二十项能力
# ---------------------------------------------------------------------------

TOOLS = (
    # ---- §3.1 与现有动作一一对应（十项）----
    {
        "name": "validate_config",
        "title": "校验方案",
        "description": "校验清洗方案与评分方案是否合法，不读取也不改动任何数据。自定义方案必须先过这一步。",
        "params": (RULES, SCORING),
        "read_only": True,
        "long_running": False,
        "estimated_seconds": 3,
    },
    {
        "name": "list_schemes",
        "title": "列方案",
        "description": "列出已登记的清洗方案与评分方案（含默认方案与已上传的自定义方案）。",
        "params": (),
        "read_only": True,
        "long_running": False,
        "estimated_seconds": 1,
    },
    {
        "name": "start_cleaning_task",
        "title": "发起全流程",
        "description": "发起完整流程：清洗、清洗前后评分、发布。异步受理，立即返回任务编号。",
        "params": (SCOPE, DATA_VERSION, TAG, FORCE, RULES, SCORING),
        "read_only": False,
        "long_running": True,
        "estimated_seconds": 1500,
    },
    {
        "name": "start_clean_task",
        "title": "只清洗",
        "description": "只跑清洗链，不评分、不发布。适合先看清洗结果再决定是否评分。",
        "params": (SCOPE, DATA_VERSION, TAG, FORCE, RULES, SCORING),
        "read_only": False,
        "long_running": True,
        "estimated_seconds": 900,
    },
    {
        "name": "score_task",
        "title": "独立评分",
        "description": "单独评分：可对原始数据、某个任务的清洗产物、或已发布数据评分。不发布任何数据。",
        "params": (
            _p("source", PARAM_ENUM,
               "评分对象。原始：对原始三表评分；已发布：对发布区某个数据版本评分；指定任务：对某个任务的清洗产物评分。",
               required=True, values=("raw", "published", "task")),
            _p("from_task", PARAM_STRING,
               "来源任务编号。评分对象为「指定任务」时必填，且该任务必须是成功状态、清洗产物存在。"),
            SCORING, TAG,
        ),
        "read_only": False,
        "long_running": True,
        "estimated_seconds": 300,
    },
    {
        "name": "get_task_status",
        "title": "查任务状态",
        "description": "查询任务的当前状态、所处阶段与进度百分比；有版本与时间边界时一并返回。",
        "params": (TASK_ID(),),
        "read_only": True,
        "long_running": False,
        "estimated_seconds": 1,
    },
    {
        "name": "get_task_result",
        "title": "取任务结果",
        "description": "取一个已成功任务的权威结果：评分对比、数据量变化、隔离统计、版本与时间边界。未完成时会明确拒绝。",
        "params": (TASK_ID(),),
        "read_only": True,
        "long_running": False,
        "estimated_seconds": 1,
    },
    {
        "name": "get_samples",
        "title": "取样例",
        "description": "取清洗后的样本，或隔离区的样本（带命中规则与原因）。",
        "params": (
            TASK_ID(),
            # 默认值与执行侧保持一致（缺省取"清洗后"的"电影表"），避免同一句话
            # 经本服务调用与直接调执行侧得到不同的结果。
            _p("sample_type", PARAM_ENUM, "样本类型。清洗后：清洗产物里的记录；隔离区：被隔离的记录。",
               default="cleaned", values=("cleaned", "quarantine")),
            _p("table", PARAM_ENUM, "表名。", default="movies",
               values=("movies", "ratings", "users")),
            # 执行侧对条数只要求非负、没有上限；这里保留一个上限作为保护（一次拉几十万行
            # 会把内存吃满），并在说明里写明，属于刻意的加性收紧。
            _p("limit", PARAM_INT, "返回条数（本端上限 2000，执行侧无上限）。",
               default=5, minimum=0, maximum=2000),
        ),
        "read_only": True,
        "long_running": False,
        "estimated_seconds": 1,
    },
    {
        "name": "get_report",
        "title": "取报告",
        "description": "取评估报告：全文版或结构化版。",
        "params": (
            TASK_ID(),
            # 默认值与执行侧一致（缺省给结构化数据）；要 Markdown 全文请显式指定。
            _p("format", PARAM_ENUM, "报告格式。全文：Markdown 全文；结构化：结构化数据。",
               default="json", values=("md", "json")),
        ),
        "read_only": True,
        "long_running": False,
        "estimated_seconds": 1,
    },
    {
        "name": "list_tasks",
        "title": "列任务",
        "description": "列出最近的任务及其状态、开始时间与数据版本。",
        "params": (),
        "read_only": True,
        "long_running": False,
        "estimated_seconds": 1,
    },

    # ---- §3.2 取证与自描述（六项）----
    {
        "name": "list_published_versions",
        "title": "列已发布版本",
        "description": "列出发布区里的数据版本：版本名、来源任务、三表文件与大小、发布时间。没有发布过就返回空列表。",
        "params": (),
        "read_only": True,
        "long_running": False,
        "estimated_seconds": 2,
    },
    {
        "name": "list_task_files",
        "title": "列任务产物文件",
        "description": "列出某个任务目录下的产物文件：相对路径、大小、类型。",
        "params": (TASK_ID(),),
        "read_only": True,
        "long_running": False,
        "estimated_seconds": 1,
    },
    {
        "name": "read_task_file",
        "title": "读产物文件",
        "description": "读取某个任务产物的内容。只对文本、结构化数据与 Markdown 返回内容，且有大小上限；其余类型只回不可预览。",
        "params": (
            TASK_ID(),
            _p("path", PARAM_STRING, "产物文件的相对路径，取自「列任务产物文件」的结果。", required=True),
            _p("max_bytes", PARAM_INT, "最多读取多少字节。", default=262144, minimum=1, maximum=1048576),
        ),
        "read_only": True,
        "long_running": False,
        "estimated_seconds": 1,
    },
    {
        "name": "get_job_counters",
        "title": "取作业计数",
        "description": "取某个任务里隔离、去重、修复等计数，全部来自该任务真实产物。",
        "params": (TASK_ID(),),
        "read_only": True,
        "long_running": False,
        "estimated_seconds": 1,
    },
    {
        "name": "get_job_logs",
        "title": "取作业日志",
        "description": "取某个任务运行时的日志尾部片段，用于排查失败原因；有行数上限。",
        "params": (
            TASK_ID(),
            _p("kind", PARAM_ENUM, "日志来源。执行日志：驱动整体流程的日志；作业日志：具体作业的日志；全部：两者都取。",
               default="driver", values=("driver", "job", "all")),
            _p("lines", PARAM_INT, "返回尾部多少行。", default=100, minimum=1, maximum=2000),
        ),
        "read_only": True,
        "long_running": False,
        "estimated_seconds": 1,
    },
    {
        "name": "list_raw_datasets",
        "title": "列原始数据",
        "description": "列出原始区里已有的数据集与文件（名称、大小、更新时间）。原始数据只由运维放到这台机器上，本服务不提供上传。",
        "params": (),
        "read_only": True,
        "long_running": False,
        "estimated_seconds": 2,
    },
    {
        "name": "upload_scheme",
        "title": "上传方案",
        "description": ("上传自定义的清洗规则或评分方案：**先校验、再落盘** —— 校验不通过不会写入任何文件；"
                        "通过后写进与已登记方案同一个目录；同名文件已存在时默认拒绝，"
                        "需要显式允许覆盖才会替换。上传成功后可直接用于「校验方案」「发起全流程」与「独立评分」。"),
        "params": (
            _p("name", PARAM_STRING,
               "目标文件名：单层文件名、必须以 .json 结尾（例如 my_rules.v2.json），不得包含路径分隔符。",
               required=True),
            _p("content", PARAM_STRING,
               "方案的 JSON 内容（文本）。内容里的类型字段决定它是清洗规则还是评分方案。",
               required=True),
            _p("type", PARAM_ENUM,
               "方案类型。缺省由内容里的类型字段判定；显式给出时必须与内容一致，否则拒绝。",
               values=("cleaning_rules", "scoring_scheme")),
            _p("overwrite", PARAM_BOOL,
               "同名文件已存在时是否覆盖。缺省拒绝；允许覆盖时同样是「先校验通过才替换」，"
               "校验不过不会破坏原文件。",
               default=False),
        ),
        "read_only": False,
        "long_running": False,
        "estimated_seconds": 3,
    },
    {
        "name": "delete_scheme",
        "title": "删除方案",
        "description": ("删除一个**自定义**方案文件（与「上传方案」成对）。"
                        "两道护栏：**随仓库交付的两份默认方案永远不可删除**；"
                        "**当前有任务在跑时先不删**（避免删掉正在被使用的方案）。"
                        "删除不可恢复，调用前请确认。"),
        "params": (
            _p("name", PARAM_STRING,
               "要删除的方案文件名：单层文件名、以 .json 结尾（取自「列方案」的结果）。",
               required=True),
        ),
        "read_only": False,
        "long_running": False,
        "estimated_seconds": 2,
    },
    {
        "name": "get_scheme_content",
        "title": "取方案内容",
        "description": "取清洗规则或评分方案的完整内容（供「评分依据」展示）。只允许读取已登记的方案文件。",
        "params": (
            _p("name", PARAM_STRING, "方案文件名，取自「列方案」的结果（例如 scoring_scheme.v1.json）。",
               required=True),
        ),
        "read_only": True,
        "long_running": False,
        "estimated_seconds": 1,
    },
    # ---- 迭代二 · 机器学习（三类分析各一个训练能力，算法由参数选）----
    {
        "name": "train_classifier",
        "title": "训练与评估分类模型",
        "description": ("训练「某用户对某电影评分是否不低于四分」的二分类模型并给出评估指标。"
                        "两种算法：朴素贝叶斯、随机森林（由 algorithm 选择）；同数据范围、同时间划分、同指标，便于比较。"
                        "异步受理、立即返回模型编号；进度用「查任务状态」或「等任务结束」，可取消。"),
        "params": (
            _p("algorithm", PARAM_ENUM, "分类算法：朴素贝叶斯 / 随机森林。",
               required=True, values=("naive_bayes", "random_forest")),
            DATA_VERSION, TAG,
            _p("params", PARAM_OBJECT, "算法超参（键值对）。未知键会被拒绝并列出可用键；生效值会在返回里回显。"),
        ),
        "read_only": False,
        "long_running": True,
        "estimated_seconds": 480,
    },
    {
        "name": "cluster_users",
        "title": "训练用户群体聚类",
        "description": ("用用户偏好画像做聚类，给出群体画像与自动生成的中文群体标签。"
                        "两种算法：K-Means、凝聚层次（Ward），由 algorithm 选择；两种算法使用同一个簇数。"
                        "异步受理，进度与取消同其他长任务。"),
        "params": (
            _p("algorithm", PARAM_ENUM, "聚类算法：K-Means / 凝聚层次（Ward）。",
               required=True, values=("kmeans", "hierarchical")),
            _p("k", PARAM_INT, "簇数。不传时由端侧按轮廓系数与肘部法选定；两种聚类共用同一个 k。",
               minimum=2, maximum=50),
            DATA_VERSION, TAG,
            _p("params", PARAM_OBJECT, "算法超参（键值对）。未知键会被拒绝并列出可用键；生效值会在返回里回显。"),
        ),
        "read_only": False,
        "long_running": True,
        "estimated_seconds": 180,
    },
    {
        "name": "reduce_dimensions",
        "title": "训练降维模型",
        "description": ("对用户偏好画像做降维，并给出「降维前后聚类一致性」对比（同一聚类算法下的分组一致性、信息保留、资源开销）。"
                        "两种算法：主成分分析（PCA）、非负矩阵分解（NMF），由 algorithm 选择。异步受理。"),
        "params": (
            _p("algorithm", PARAM_ENUM, "降维算法：PCA / NMF。",
               required=True, values=("pca", "nmf")),
            _p("n_components", PARAM_INT, "目标维度。不传时由端侧选定。",
               minimum=2, maximum=20),
            DATA_VERSION, TAG,
            _p("params", PARAM_OBJECT, "算法超参（键值对）。未知键会被拒绝并列出可用键；生效值会在返回里回显。"),
        ),
        "read_only": False,
        "long_running": True,
        "estimated_seconds": 180,
    },
    {
        "name": "predict_high_rating",
        "title": "预测评分是否偏高",
        "description": ("用已训练的分类模型，预测某个用户对某部电影的评分是否不低于四分。"
                        "同步短调用，不占用执行位。"),
        "params": (
            _p("model_id", PARAM_STRING, "分类模型编号（取自「列模型」）。", required=True),
            _p("user_id", PARAM_STRING, "用户编号。", required=True),
            _p("movie_id", PARAM_STRING, "电影编号。", required=True),
        ),
        "read_only": True,
        "long_running": False,
        "estimated_seconds": 2,
    },
    {
        "name": "list_ml_models",
        "title": "列模型",
        "description": "列出已训练的模型：编号、任务类型、算法、数据版本、创建时间与关键指标摘要。",
        "params": (),
        "read_only": True,
        "long_running": False,
        "estimated_seconds": 1,
    },
    {
        "name": "get_ml_model",
        "title": "取模型元数据",
        "description": "取某个模型的完整元数据与指标（超参、训练窗口、数据版本、产物清单、评估结果）。",
        "params": (
            _p("model_id", PARAM_STRING, "模型编号（取自「列模型」）。", required=True),
        ),
        "read_only": True,
        "long_running": False,
        "estimated_seconds": 1,
    },
    # ---- 迭代三 · 知识图谱（构图与状态三项、推荐两项、图挖掘两项、链接两项、查询两项）----
    {
        "name": "build_knowledge_graph",
        "title": "构图",
        "description": "构图、校验与登记：读取发布区三表，写入用户、电影、类型三类节点与两类边，挂上聚类群体与降维坐标，校验后登记图谱版本。异步受理，立即返回图谱版本编号。",
        "params": (
            _p("data_version", PARAM_STRING, "数据版本。缺省取发布区当前版本。"),
            _p("cluster_model_id", PARAM_STRING, "聚类模型编号，供用户派生属性使用。缺省取最近一次聚类模型。"),
            _p("reduction_model_id", PARAM_STRING, "降维模型编号，供用户坐标使用。缺省取最近一次降维模型。"),
            _p("projection_params", PARAM_OBJECT, "投影参数（键值对），键与范围见图谱参数配置。缺省取配置登记值。"),
            _p("tag", PARAM_STRING, "任务标签，便于人辨认，不影响计算。"),
        ),
        "read_only": False,
        "long_running": True,
        "estimated_seconds": 60,
    },
    {
        "name": "get_kg_status",
        "title": "查图谱状态",
        "description": "查询某个图谱版本的状态、计数、覆盖、校验结论与三份投影的参数。缺省查最近一次通过校验的版本。",
        "params": (
            _p("kg_version", PARAM_STRING,
               "图谱版本编号，形如 kg-20261201-120000-a1b2。缺省取最近一次通过校验的版本。"),
        ),
        "read_only": True,
        "long_running": False,
        "estimated_seconds": 1,
    },
    {
        "name": "list_kg_versions",
        "title": "列图谱版本",
        "description": "列出已登记的图谱版本与最近一次通过校验的版本。",
        "params": (
        ),
        "read_only": True,
        "long_running": False,
        "estimated_seconds": 1,
    },
    {
        "name": "recommend_content_tfidf",
        "title": "内容推荐",
        "description": "按电影的类型与标题构建文档画像，用余弦相似度推荐电影，并给出共享词与来源电影作为依据。",
        "params": (
            _p("user_id", PARAM_STRING, "用户编号。", required=True),
            _p("top_n", PARAM_INT, "返回条数。", default=10, minimum=1, maximum=50),
            _p("exclude_movie_ids", PARAM_STRING, "要排除的电影编号，英文逗号分隔，最多 200 个。"),
            _p("kg_version", PARAM_STRING,
               "图谱版本编号，形如 kg-20261201-120000-a1b2。缺省取最近一次通过校验的版本。"),
        ),
        "read_only": True,
        "long_running": False,
        "estimated_seconds": 2,
    },
    {
        "name": "recommend_user_cf",
        "title": "协同过滤推荐",
        "description": "按用户之间的口味相似度推荐电影，给出相似用户与共同评分作为依据。",
        "params": (
            _p("user_id", PARAM_STRING, "用户编号。", required=True),
            _p("top_n", PARAM_INT, "返回条数。", default=10, minimum=1, maximum=50),
            _p("neighbor_k", PARAM_INT, "参与预测的邻居个数。", default=30, minimum=5, maximum=200),
            _p("min_common", PARAM_INT, "共同评分下限，低于此值的用户对不参与。", default=5, minimum=1, maximum=50),
            _p("exclude_movie_ids", PARAM_STRING, "要排除的电影编号，英文逗号分隔，最多 200 个。"),
            _p("kg_version", PARAM_STRING,
               "图谱版本编号，形如 kg-20261201-120000-a1b2。缺省取最近一次通过校验的版本。"),
        ),
        "read_only": True,
        "long_running": False,
        "estimated_seconds": 5,
    },
    {
        "name": "mine_communities_modularity",
        "title": "模块度社区",
        "description": "在电影相似度图上做模块度最大化的社区划分，给出社区规模、代表电影与自动标签，并给出代表性子图。",
        "params": (
            _p("resolution", PARAM_NUMBER, "分辨率参数，调大时社区变多、每个社区变小。", default=1.0, minimum=0.1, maximum=5.0),
            _p("min_size", PARAM_INT, "社区规模下限，小于该值的社区并入相邻社区。", default=2, minimum=1, maximum=1000),
            _p("target_movie_id", PARAM_STRING, "目标电影编号，给出该电影所属社区。"),
            _p("target_community_id", PARAM_INT, "目标社区编号，给出该社区摘要。", minimum=0),
            _p("subgraph_scope", PARAM_ENUM, "子图取法：规模前五个社区，或只取目标社区。", values=("top", "target"), default="top"),
            _p("kg_version", PARAM_STRING,
               "图谱版本编号，形如 kg-20261201-120000-a1b2。缺省取最近一次通过校验的版本。"),
        ),
        "read_only": True,
        "long_running": False,
        "estimated_seconds": 10,
    },
    {
        "name": "mine_communities_kmeans",
        "title": "相似度社区",
        "description": "在电影相似度图上做 K-Means 社区划分，给出社区规模、代表电影、轮廓系数与代表性子图。",
        "params": (
            _p("k", PARAM_INT, "社区数量。", required=True, minimum=2, maximum=50),
            _p("similarity", PARAM_ENUM, "相似度取法：只用结构相似度，或叠加类型属性相似度。", values=("structure", "structure_attribute"), default="structure"),
            _p("attr_weight", PARAM_NUMBER, "类型属性相似度的权重，叠加模式时生效。", default=0.7, minimum=0.0, maximum=1.0),
            _p("min_size", PARAM_INT, "社区规模下限。", default=2, minimum=1, maximum=1000),
            _p("max_iter", PARAM_INT, "迭代上限。", default=300, minimum=50, maximum=2000),
            _p("n_init", PARAM_INT, "初始化次数，取组内平方和最小的一组。", default=10, minimum=1, maximum=50),
            _p("random_state", PARAM_INT, "随机种子。", default=42, minimum=0, maximum=2147483647),
            _p("target_movie_id", PARAM_STRING, "目标电影编号，给出该电影所属社区。"),
            _p("target_community_id", PARAM_INT, "目标社区编号，给出该社区摘要。", minimum=0),
            _p("subgraph_scope", PARAM_ENUM, "子图取法：规模前五个社区，或只取目标社区。", values=("top", "target"), default="top"),
            _p("kg_version", PARAM_STRING,
               "图谱版本编号，形如 kg-20261201-120000-a1b2。缺省取最近一次通过校验的版本。"),
        ),
        "read_only": True,
        "long_running": False,
        "estimated_seconds": 10,
    },
    {
        "name": "rank_movies_pagerank",
        "title": "全局重要性排序",
        "description": "在用户、电影、类型三类节点组成的图上做随机游走，按电影节点的质量占比排序。",
        "params": (
            _p("damping", PARAM_NUMBER, "阻尼系数，继续沿边走的质量比例。", default=0.85, minimum=0.5, maximum=0.95),
            _p("tolerance", PARAM_NUMBER, "收敛容差，相邻两轮残差小于该值时停止。", default=1e-12, minimum=1e-15, maximum=1e-06),
            _p("max_iter", PARAM_INT, "迭代上限。", default=300, minimum=50, maximum=1000),
            _p("top_k", PARAM_INT, "返回条数。", default=20, minimum=1, maximum=200),
            _p("kg_version", PARAM_STRING,
               "图谱版本编号，形如 kg-20261201-120000-a1b2。缺省取最近一次通过校验的版本。"),
        ),
        "read_only": True,
        "long_running": False,
        "estimated_seconds": 8,
    },
    {
        "name": "rank_movies_topic_pagerank",
        "title": "主题关联排序",
        "description": "把随机跳转集中在种子集合上，按电影在候选集中的质量占比排序，并给出与全局排序的名次变化。",
        "params": (
            _p("topic", PARAM_STRING, "主题（类型名），多个用英文逗号分隔，最多 5 个。"),
            _p("seed_movies", PARAM_STRING, "种子电影编号，英文逗号分隔，最多 200 个。"),
            _p("user_id", PARAM_STRING, "用户编号，种子取该用户训练期高评分电影。"),
            _p("seed_mode", PARAM_ENUM, "类型种子的取法：全部成员，或按高评分次数取前若干。", values=("all", "top_n"), default="all"),
            _p("seed_n", PARAM_INT, "按高评分次数取前若干部，种子取法为前若干时生效。", default=50, minimum=1, maximum=200),
            _p("seed_weight", PARAM_ENUM, "种子权重：每个种子取 1，或按电影类型数取倒数。", values=("uniform", "fractional"), default="uniform"),
            _p("candidate_scope", PARAM_ENUM, "候选集：主题成员，或多主题成员并集。", values=("topic", "mixed"), default="topic"),
            _p("damping", PARAM_NUMBER, "阻尼系数。", default=0.85, minimum=0.5, maximum=0.95),
            _p("tolerance", PARAM_NUMBER, "收敛容差。", default=1e-12, minimum=1e-15, maximum=1e-06),
            _p("max_iter", PARAM_INT, "迭代上限。", default=300, minimum=50, maximum=1000),
            _p("top_k", PARAM_INT, "返回条数。", default=20, minimum=1, maximum=200),
            _p("kg_version", PARAM_STRING,
               "图谱版本编号，形如 kg-20261201-120000-a1b2。缺省取最近一次通过校验的版本。"),
        ),
        "read_only": True,
        "long_running": False,
        "estimated_seconds": 8,
    },
    {
        "name": "get_graph_evidence",
        "title": "取实体证据",
        "description": "取一个实体的属性、入边与出边、以及用户的群体与坐标，作为推荐与排序结论的依据。",
        "params": (
            _p("entity_type", PARAM_ENUM, "实体类型。", required=True, values=("user", "movie", "genre")),
            _p("entity_id", PARAM_STRING, "原始编号或类型名。", required=True),
            _p("limit", PARAM_INT, "每个方向返回的边数上限。", default=10, minimum=1, maximum=50),
            _p("kg_version", PARAM_STRING,
               "图谱版本编号，形如 kg-20261201-120000-a1b2。缺省取最近一次通过校验的版本。"),
        ),
        "read_only": True,
        "long_running": False,
        "estimated_seconds": 1,
    },
    {
        "name": "get_graph_subgraph",
        "title": "取图谱子图",
        "description": "按中心与深度取一张局部图，供图谱浏览；无中心时按加权度取节点。",
        "params": (
            _p("center_entity_type", PARAM_ENUM, "中心实体类型。", values=("user", "movie", "genre")),
            _p("center_entity_id", PARAM_STRING, "中心实体编号或类型名。"),
            _p("node_types", PARAM_STRING, "保留的实体类型，英文逗号分隔，缺省三类全取。"),
            _p("depth", PARAM_INT, "从中心出发的跳数。", default=2, minimum=1, maximum=2),
            _p("node_limit", PARAM_INT, "节点数上限。", default=65, minimum=10, maximum=500),
            _p("min_rating", PARAM_INT, "评分边下限，低于该评分的评分边不参与。", default=1, minimum=1, maximum=5),
            _p("min_users", PARAM_INT, "用户节点下限；与 min_movies/min_genres 之和不得超过 node_limit。", default=1, minimum=0, maximum=500),
            _p("min_movies", PARAM_INT, "电影节点下限；与 min_users/min_genres 之和不得超过 node_limit。", default=1, minimum=0, maximum=500),
            _p("min_genres", PARAM_INT, "类型节点下限；与 min_users/min_movies 之和不得超过 node_limit。", default=1, minimum=0, maximum=500),
            _p("kg_version", PARAM_STRING,
               "图谱版本编号，形如 kg-20261201-120000-a1b2。缺省取最近一次通过校验的版本。"),
        ),
        "read_only": True,
        "long_running": False,
        "estimated_seconds": 2,
    },
    {
        "name": "describe_capabilities",
        "title": "能力自描述",
        "description": "返回本端全部能力、各自参数、读写属性、是否长耗时与预计耗时，以及契约版本。对端据此刷新工具表。",
        "params": (),
        "read_only": True,
        "long_running": False,
        "estimated_seconds": 1,
    },

    # ---- §3.3 补充的四项 ----
    {
        "name": "wait_for_task",
        "title": "等任务结束",
        "description": ("挂起等待，直到任务进入终态或到达等待上限（单次上限三十分钟）。"
                        "超时如实回仍在运行、不算失败；建议一次等几分钟（例如 120～300 秒），"
                        "超时后再调一次。"),
        "params": (
            TASK_ID(),
            # 上限从两小时收窄到半小时：等待占住一条工作线程，长时间挂起会把服务拖瘦。
            # 超出上限不是拒绝，而是按上限执行并在返回里注明被压缩（timeout_clamped）。
            _p("timeout_seconds", PARAM_INT,
               "最多等待多少秒（本端上限 1800，超出按上限执行并在返回里注明）。",
               default=300, minimum=0, maximum=1800),
        ),
        "read_only": True,
        "long_running": True,
        "estimated_seconds": 300,
    },
    {
        "name": "cancel_task",
        "title": "取消任务",
        "description": "请求中止一个正在排队或运行的任务。会如实回报是否真的停住，并把任务状态落成已中止。",
        "params": (TASK_ID(),),
        "read_only": False,
        "long_running": False,
        "estimated_seconds": 5,
    },
    {
        "name": "get_scheduler_state",
        "title": "查占用状态",
        "description": "当前有没有任务在占用执行位、占用者是谁、如何解除。用于向用户解释「现在为什么发不出去」。",
        "params": (),
        "read_only": True,
        "long_running": False,
        "estimated_seconds": 1,
    },
    {
        "name": "health_check",
        "title": "健康检查",
        "description": "探活：返回服务是否正常、契约版本与启动时间。不触发任何任务。",
        "params": (),
        "read_only": True,
        "long_running": False,
        "estimated_seconds": 1,
    },

    # ---- 程序化工具调用（PTC）：在虚拟机内运行一段 Python 程序 ----
    {
        "name": "ptc_run_program",
        "title": "运行 PTC 程序",
        "description": (
            "在 Hadoop 虚拟机内运行一段 PTC（Programmatic Tool Calling）Python 程序。"
            "程序里通过 call_tool(name, args) 调用本服务的其他 Hadoop 工具（不能递归调用本工具），"
            "可完成循环、筛选与汇总；仅允许导入 json/math/statistics/collections/itertools。"
            "程序最后必须 print 一个 JSON 对象或数组作为摘要，本工具只返回该摘要与调用轨迹，"
            "不回传中间完整结果。"),
        "params": (
            _p("code", PARAM_STRING,
               "PTC Python 程序。通过 call_tool(name, args) 调用 Hadoop 工具，"
               "最后用 print(json.dumps(summary, ensure_ascii=False)) 输出 JSON 摘要。",
               required=True),
            _p("timeout_sec", PARAM_INT, "程序运行超时秒数，超时会终止子进程。",
               default=300, minimum=1, maximum=900),
        ),
        "read_only": False,
        "long_running": True,
        "estimated_seconds": 300,
    },
)

#: 名称 → 条目，便于按名称取参数定义。
TOOL_INDEX = {tool["name"]: tool for tool in TOOLS}

#: 每条工具都必须有的字段（测试据此逐条断言）。
REQUIRED_TOOL_FIELDS = (
    "name", "title", "description", "params", "read_only",
    "long_running", "estimated_seconds",
)


def tool_names():
    """按清单顺序返回全部工具名称。"""
    return tuple(tool["name"] for tool in TOOLS)


def get_tool(name):
    """按名称取工具定义；不存在返回 None（调用方负责回 UNKNOWN_TOOL 类错误）。"""
    return TOOL_INDEX.get(name)


def as_public_entry(tool):
    """把一条工具定义转成对外条目（补齐对端工具表需要的字段）。

    `source` 固定为 `mcp`：这些能力都由远端（本端）执行，与本机直调的工具区分开。
    """
    entry = {
        "name": tool["name"],
        "title": tool["title"],
        "description": tool["description"],
        "source": "mcp",
        "read_only": tool["read_only"],
        "long_running": tool["long_running"],
        "estimated_seconds": tool["estimated_seconds"],
        "params": [
            {k: v for k, v in param.items() if v is not None}
            for param in tool["params"]
        ],
    }
    return entry


def describe_capabilities(server_info=None):
    """能力自描述 —— 对端工具表的权威来源。

    `server_info` 由服务层传入（名称、版本、启动时间等）；契约层不编造这些值，
    没传就不给这个字段，绝不用占位数据冒充。
    """
    payload = {
        "ok": True,
        "interface_version": INTERFACE_VERSION,
        "driver_interface_version": DRIVER_INTERFACE_VERSION,
        "tools": [as_public_entry(tool) for tool in TOOLS],
        "read_only_tools": [t["name"] for t in TOOLS if t["read_only"]],
        "write_tools": [t["name"] for t in TOOLS if not t["read_only"]],
        "long_running_tools": [t["name"] for t in TOOLS if t["long_running"]],
        "statuses": [
            {"value": status, "label": STATUS_LABELS[status]} for status in STATUSES
        ],
        "error_codes": list(STRUCTURED_ERROR_CODES),
    }
    if server_info:
        payload["server"] = server_info
    return payload
