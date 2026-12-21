# -*- coding: utf-8 -*-
"""iter4/config.py —— 迭代四实验的常量、路径与时间边界。

口径来源：《大数据分析第四次作业》任务 2.1 / 2.2 / 3.1 / 3.2。

  * 18 个电影类型按英文名升序（画像特征顺序）；
  * 批量任务固定十类；
  * 画像只用 ≤T1 的评分；
  * 全局划分种子固定 42，切点 floor(0.64N)、floor(0.80N)；
  * 类型内筛选阈值：该类型高分（≥4）次数 ≥5。

本模块不依赖任何三方包，也不读写文件。
"""

import os

# ---------------------------------------------------------------------------
# 路径
# ---------------------------------------------------------------------------

#: 仓库根（hadoop/iter4/config.py → 上三级）
REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

#: 实验缓存与结果目录（都在 var/ 下，已被 .gitignore 忽略）
VAR_ROOT = os.path.join(REPO_ROOT, "var", "iter4")
CACHE_ROOT = os.path.join(VAR_ROOT, "cache")
RESULT_ROOT = os.path.join(VAR_ROOT, "results")

#: 画像缓存与划分清单
PROFILE_CACHE = os.path.join(CACHE_ROOT, "profile.npz")
SPLIT_CACHE = os.path.join(CACHE_ROOT, "split.json")
CACHE_META = os.path.join(CACHE_ROOT, "meta.json")

#: 数据目录环境变量（默认依次找仓库内、仓库同级的 ml-1m/ml-1m）
ENV_DATA_DIR = "ITER4_DATA_DIR"

# ---------------------------------------------------------------------------
# 时间边界与数据
# ---------------------------------------------------------------------------

#: 训练期截止（画像只用 ts ≤ T1 的评分）
T1 = "2001-12-31T23:59:59Z"
T1_EPOCH = 1009843199          # datetime(2001,12,31,23,59,59, tzinfo=utc).timestamp()

#: ML-1M 的全部 18 个类型（按英文名升序）
ALL_GENRES = (
    "Action", "Adventure", "Animation", "Children's", "Comedy", "Crime",
    "Documentary", "Drama", "Fantasy", "Film-Noir", "Horror", "Musical",
    "Mystery", "Romance", "Sci-Fi", "Thriller", "War", "Western",
)

#: 批量任务固定十类（顺序即批量执行顺序）
TARGET_GENRES = (
    "Action", "Adventure", "Animation", "Comedy", "Crime",
    "Drama", "Horror", "Romance", "Sci-Fi", "Thriller",
)

#: 画像构造门槛
MIN_RATINGS = 20               # 有效评分不少于 20 条
HIGH_RATING = 4.0              # 高分阈值（≥4）
MIN_GENRE_HIGH = 5             # 类型内筛选：该类型高分次数 ≥5

# ---------------------------------------------------------------------------
# 划分
# ---------------------------------------------------------------------------

SPLIT_SEED = 42
FIT_FRACTION = 0.64
VALID_FRACTION = 0.80

# ---------------------------------------------------------------------------
# 降维（任务 2.x）
# ---------------------------------------------------------------------------

PCA_DIMS = (2, 4, 6, 8, 10, 12)
NEIGHBOR_K = 10
TARGET_EXPLAINED = 0.80
TARGET_RETENTION = 0.80
FALLBACK_RETENTION = 8         # 抽查用户保留近邻少于 8 人 → 回退候选
SAMPLE_LIMIT = 32

# ---------------------------------------------------------------------------
# 聚类（任务 3.x）
# ---------------------------------------------------------------------------

K_CANDIDATES = (2, 3, 4, 5, 6)
KMEANS_PARAMS = {
    "init": "k-means++",
    "random_state": 42,
    "n_init": 20,
    "max_iter": 300,
    "tol": 1e-4,
    "algorithm": "lloyd",
}
K_TIE_EPS = 1e-12


def genre_index():
    """类型名 → 画像列下标。"""
    return {name: i for i, name in enumerate(ALL_GENRES)}


def ensure_genre(genre):
    """校验类型名；返回规范化后的英文名。"""
    if not isinstance(genre, str):
        raise ValueError("genre 必须是字符串")
    text = genre.strip()
    if text not in ALL_GENRES:
        raise ValueError("未知电影类型：%r（可选：%s）"
                         % (genre, ", ".join(ALL_GENRES)))
    return text
