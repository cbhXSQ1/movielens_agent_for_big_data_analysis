# -*- coding: utf-8 -*-
"""experiments/iter4/prompts.py —— 8 组实验的任务提示词与系统提示。

两种模式使用**同一段任务提示词**；只有 Harness 系统指令不同：
  * 标准模式：给模型工具 schema，由模型直接发起工具调用；
  * PTC 模式：给模型工具目录与“写程序”的约定，由程序循环调用。
"""

GENRES = (
    "Action", "Adventure", "Animation", "Comedy", "Crime",
    "Drama", "Horror", "Romance", "Sci-Fi", "Thriller",
)

STANDARD_SYSTEM = """你是数据分析 Agent。你只能使用下面两个工具：
- iter4_reduce_genre(genre)：对一个电影类型做 PCA 降维评估，返回完整报告。
- iter4_cluster_genre(genre)：对一个电影类型做 K-Means 聚类评估，返回完整报告。

调用工具获取真实结果，再用中文总结。不要编造数字；工具报错就如实说明。
批量任务允许在同一次响应里并行发起多个独立工具调用；每个类型仍必须单独调用一次。
"""

REDUCE_SINGLE = (
    "请对 Action 类型的偏好用户执行专项降维评估（任务 2.1）。"
    "调用 iter4_reduce_genre，genre=Action，读取完整报告，并用中文总结："
    "拟合/验证/测试三组人数、六个候选维数的解释方差与验证保留率、"
    "推荐维数与压缩比例、测试保留率与重构 RMSE、验收状态、"
    "回退候选数、抽查人数、最差用户及其保留数。"
)

REDUCE_BATCH = (
    "请对以下十种电影类型依次执行降维评估（任务 2.2）："
    "Action、Adventure、Animation、Comedy、Crime、Drama、Horror、Romance、"
    "Sci-Fi、Thriller。每种类型调用一次 iter4_reduce_genre，共十次；"
    "最后汇总成一张每类一行的表，列出三组人数、推荐维数、压缩比例、"
    "测试保留率、重构 RMSE、验收状态、回退候选数、抽查人数、最差用户与保留数，"
    "并给出十类的平均保留率与总体结论。"
)

CLUSTER_SINGLE = (
    "请对 Action 类型的偏好用户执行专项聚类评估（任务 3.1）。"
    "调用 iter4_cluster_genre，genre=Action，读取完整报告，并用中文总结："
    "拟合/验证/测试三组人数、K=2..6 的验证轮廓系数、选定 K、"
    "验证与测试平均轮廓系数、平均平方簇心距离、各簇人数与占比、"
    "各簇偏好前三个类型、需核查人数、抽查人数、最差抽查用户及其轮廓系数。"
)

CLUSTER_BATCH = (
    "请对以下十种电影类型依次执行聚类评估（任务 3.2）："
    "Action、Adventure、Animation、Comedy、Crime、Drama、Horror、Romance、"
    "Sci-Fi、Thriller。每种类型调用一次 iter4_cluster_genre，共十次；"
    "最后汇总成一张每类一行的表，列出三组人数、选定 K、验证与测试平均轮廓系数、"
    "测试平均平方簇心距离、需核查人数、抽查人数、最差抽查用户及其轮廓系数，"
    "并给出总体结论。"
)

TASKS = {
    "reduce_single": {
        "id": "G1/G2",
        "task": "2.1",
        "tool": "iter4_reduce_genre",
        "genres": ["Action"],
        "batch": False,
        "prompt": REDUCE_SINGLE,
    },
    "reduce_batch": {
        "id": "G3/G4",
        "task": "2.2",
        "tool": "iter4_reduce_genre",
        "genres": list(GENRES),
        "batch": True,
        "prompt": REDUCE_BATCH,
    },
    "cluster_single": {
        "id": "G5/G6",
        "task": "3.1",
        "tool": "iter4_cluster_genre",
        "genres": ["Action"],
        "batch": False,
        "prompt": CLUSTER_SINGLE,
    },
    "cluster_batch": {
        "id": "G7/G8",
        "task": "3.2",
        "tool": "iter4_cluster_genre",
        "genres": list(GENRES),
        "batch": True,
        "prompt": CLUSTER_BATCH,
    },
}

TASK_ORDER = ("reduce_single", "reduce_batch", "cluster_single", "cluster_batch")
