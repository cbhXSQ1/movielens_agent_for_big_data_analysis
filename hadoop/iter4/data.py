# -*- coding: utf-8 -*-
"""iter4/data.py —— 读取 ML-1M、构造 18 维画像、做全局用户划分。

纪律：
  * 画像只用 ts ≤ T1 的评分；
  * 纳入用户：有效评分 ≥20 条且至少 1 条高分（≥4）；
  * 画像 = 各类型高分次数占该用户全部类型高分次数的比例，多类型分别计数；
  * 类型顺序按英文名升序，不做逐维标准化；
  * 全局划分只做一次：用户按编号升序，种子 42 随机排列，
    在 floor(0.64N)、floor(0.80N) 处切拟合/验证/测试，清单落盘复用。
"""

import json
import os

import numpy as np

from . import config

_Array = np.ndarray


# ---------------------------------------------------------------------------
# 原始数据
# ---------------------------------------------------------------------------

#: 作业要求「有效评分」，优先用迭代一发布的清洗版 ml1m-clean-v1；
#: 找不到时才退回原始 ml-1m（原始文件含重复/无效行，不是官方 1,000,209 条）。
DEFAULT_CLEANED = os.path.join("var", "tasks", "20261017-114332-c15ad5",
                               "cleaned", "ml1m-clean-v1")


def _find_cleaned_in_var(root):
    tasks = os.path.join(root, "var", "tasks")
    if not os.path.isdir(tasks):
        return None
    for name in sorted(os.listdir(tasks), reverse=True):
        candidate = os.path.join(tasks, name, "cleaned", "ml1m-clean-v1")
        if (os.path.isfile(os.path.join(candidate, "ratings.dat"))
                and os.path.isfile(os.path.join(candidate, "movies.dat"))):
            return candidate
    return None


def data_dir(explicit=None):
    """定位 ml-1m 目录（含 ratings.dat 与 movies.dat）。

    优先级：显式参数 > 环境变量 > 仓库内清洗版 > 仓库同级清洗版 >
    仓库内原始版 > 仓库同级原始版。
    """
    here = config.REPO_ROOT
    candidates = [
        explicit,
        os.environ.get(config.ENV_DATA_DIR),
        os.path.join(here, DEFAULT_CLEANED),
        _find_cleaned_in_var(here),
        os.path.join(os.path.dirname(here), "ml-1m-clean"),
        os.path.join(here, "ml-1m", "ml-1m"),
        os.path.join(os.path.dirname(here), "ml-1m", "ml-1m"),
        os.path.join(here, "ml-1m"),
        os.path.join(os.path.dirname(here), "ml-1m"),
    ]
    for path in candidates:
        if not path:
            continue
        path = os.path.abspath(path)
        if (os.path.isfile(os.path.join(path, "ratings.dat"))
                and os.path.isfile(os.path.join(path, "movies.dat"))):
            return path
    raise FileNotFoundError(
        "找不到 ml-1m 数据目录；请把清洗后的 ratings.dat / movies.dat 放进 "
        "var/tasks/<task>/cleaned/ml1m-clean-v1，或设置环境变量 %s"
        % config.ENV_DATA_DIR)


def load_movies(directory=None):
    """读取 movies.dat：{movie_id: {"title": str, "genres": [str]}}。

    MovieLens 1M 的 movies.dat 使用 ISO-8859-1 编码（标题含重音字符），
    故这里用 latin-1 读取，避免 Windows 默认 GBK 解码失败。
    """
    path = os.path.join(data_dir(directory), "movies.dat")
    movies = {}
    with open(path, "r", encoding="latin-1") as fh:
        for line in fh:
            parts = line.rstrip("\n").split("::")
            if len(parts) < 3:
                continue
            try:
                mid = int(parts[0])
            except ValueError:
                continue
            genres = [g for g in parts[2].split("|") if g]
            movies[mid] = {"title": parts[1], "genres": genres}
    return movies


def load_ratings(directory=None):
    """读取 ratings.dat，返回四个等长 numpy 数组。"""
    path = os.path.join(data_dir(directory), "ratings.dat")
    users, movies, ratings, stamps = [], [], [], []
    with open(path, "r", encoding="ascii", errors="replace") as fh:
        for line in fh:
            parts = line.rstrip("\n").split("::")
            if len(parts) < 4:
                continue
            try:
                user_id = int(parts[0])
                movie_id = int(parts[1])
                value = float(parts[2])
                stamp = int(parts[3])
            except ValueError:
                continue
            users.append(user_id)
            movies.append(movie_id)
            ratings.append(value)
            stamps.append(stamp)
    return {
        "user": np.asarray(users, dtype=np.int32),
        "movie": np.asarray(movies, dtype=np.int32),
        "rating": np.asarray(ratings, dtype=np.float32),
        "ts": np.asarray(stamps, dtype=np.int64),
    }


# ---------------------------------------------------------------------------
# 画像
# ---------------------------------------------------------------------------

def build_profile(ratings, movies, t1_epoch=None, genres=None):
    """构造 18 维用户画像与每用户各类型高分次数。

    返回 dict：
      * `user_ids`：纳入画像的用户编号（升序）；
      * `matrix`：(用户数, 18) 高分次数占比；
      * `genre_high`：(用户数, 18) 各类型高分次数（用于类型内筛选）；
      * `total_ratings`：每用户训练期评分条数；
      * `window`：训练期统计。
    """
    t1_epoch = config.T1_EPOCH if t1_epoch is None else int(t1_epoch)
    genres = tuple(config.ALL_GENRES if genres is None else genres)
    genre_pos = {name: i for i, name in enumerate(genres)}

    mask = ratings["ts"] <= t1_epoch
    user = ratings["user"][mask]
    movie = ratings["movie"][mask]
    rating = ratings["rating"][mask]
    if user.size == 0:
        raise ValueError("训练期（≤T1）没有任何评分记录")

    uniq, inverse, counts = np.unique(user, return_inverse=True,
                                      return_counts=True)
    high = rating >= config.HIGH_RATING

    # 至少一条高分的用户
    high_user = np.zeros(len(uniq), dtype=bool)
    high_user[inverse[high]] = True
    eligible = (counts >= config.MIN_RATINGS) & high_user

    # 预先展开电影类型（只保留 18 类里的）
    movie_genres = {}
    for mid, attrs in movies.items():
        idx = [genre_pos[g] for g in (attrs.get("genres") or ())
               if g in genre_pos]
        if idx:
            movie_genres[mid] = idx

    genre_high = np.zeros((len(uniq), len(genres)), dtype=np.int64)
    for row in np.nonzero(high)[0]:
        uid = int(inverse[row])
        mid = int(movie[row])
        for col in movie_genres.get(mid, ()):
            genre_high[uid, col] += 1

    user_ids = uniq[eligible]
    genre_high = genre_high[eligible]
    totals = genre_high.sum(axis=1)
    matrix = np.zeros(genre_high.shape, dtype=np.float32)
    nonzero = totals > 0
    matrix[nonzero] = (genre_high[nonzero].astype(np.float64)
                       / totals[nonzero, None]).astype(np.float32)

    return {
        "user_ids": user_ids.astype(np.int64),
        "matrix": matrix,
        "genre_high": genre_high.astype(np.int64),
        "total_ratings": counts[eligible].astype(np.int64),
        "genres": list(genres),
        "window": {
            "t1_epoch": int(t1_epoch),
            "ratings": int(user.size),
            "users": int(len(uniq)),
            "eligible_users": int(len(user_ids)),
        },
    }


def split_users(user_ids, seed=None):
    """全局划分：升序用户 → 种子 42 随机排列 → 三份下标（各自升序）。"""
    seed = config.SPLIT_SEED if seed is None else int(seed)
    n = len(user_ids)
    perm = np.random.RandomState(seed).permutation(n)
    cut1 = int(np.floor(config.FIT_FRACTION * n))
    cut2 = int(np.floor(config.VALID_FRACTION * n))
    return {
        "seed": seed,
        "n": int(n),
        "cut_fit": cut1,
        "cut_valid": cut2,
        "fit": sorted(int(i) for i in perm[:cut1]),
        "valid": sorted(int(i) for i in perm[cut1:cut2]),
        "test": sorted(int(i) for i in perm[cut2:]),
    }


# ---------------------------------------------------------------------------
# 缓存
# ---------------------------------------------------------------------------

def _cache_signature(directory):
    return {
        "data_dir": os.path.abspath(directory),
        "t1_epoch": int(config.T1_EPOCH),
        "genres": list(config.ALL_GENRES),
        "min_ratings": int(config.MIN_RATINGS),
        "high_rating": float(config.HIGH_RATING),
        "seed": int(config.SPLIT_SEED),
        "fit_fraction": float(config.FIT_FRACTION),
        "valid_fraction": float(config.VALID_FRACTION),
    }


def _load_cache(signature):
    if not (os.path.isfile(config.PROFILE_CACHE)
            and os.path.isfile(config.SPLIT_CACHE)
            and os.path.isfile(config.CACHE_META)):
        return None
    try:
        with open(config.CACHE_META, "r", encoding="utf-8") as fh:
            meta = json.load(fh)
        if meta.get("signature") != signature:
            return None
        with np.load(config.PROFILE_CACHE, allow_pickle=False) as bundle:
            profile = {
                "user_ids": bundle["user_ids"],
                "matrix": bundle["matrix"],
                "genre_high": bundle["genre_high"],
                "total_ratings": bundle["total_ratings"],
                "genres": list(bundle["genres"].tolist()),
                "window": json.loads(str(bundle["window"].tolist())),
            }
        with open(config.SPLIT_CACHE, "r", encoding="utf-8") as fh:
            split = json.load(fh)
        meta["data_dir"] = signature["data_dir"]
        meta["data_version"] = ("ml1m-clean-v1"
                                if "clean" in signature["data_dir"].lower()
                                else "ml-1m-raw")
        return {"profile": profile, "split": split, "meta": meta}
    except Exception:
        return None


def _save_cache(profile, split, signature):
    os.makedirs(config.CACHE_ROOT, exist_ok=True)
    np.savez_compressed(
        config.PROFILE_CACHE,
        user_ids=profile["user_ids"],
        matrix=profile["matrix"],
        genre_high=profile["genre_high"],
        total_ratings=profile["total_ratings"],
        genres=np.asarray(profile["genres"], dtype=object),
        window=np.asarray(json.dumps(profile["window"], ensure_ascii=False)),
    )
    with open(config.SPLIT_CACHE, "w", encoding="utf-8") as fh:
        json.dump(split, fh, ensure_ascii=False, indent=2)
    meta = {"signature": signature, "window": profile["window"],
            "split": {"n": split["n"], "fit": len(split["fit"]),
                      "valid": len(split["valid"]),
                      "test": len(split["test"])}}
    with open(config.CACHE_META, "w", encoding="utf-8") as fh:
        json.dump(meta, fh, ensure_ascii=False, indent=2)


def load_prepared(directory=None, force=False):
    """读取（或首次构造）画像与全局划分。"""
    directory = data_dir(directory)
    signature = _cache_signature(directory)
    if not force:
        cached = _load_cache(signature)
        if cached is not None:
            return cached

    movies = load_movies(directory)
    ratings = load_ratings(directory)
    profile = build_profile(ratings, movies)
    split = split_users(profile["user_ids"])
    _save_cache(profile, split, signature)
    return {"profile": profile, "split": split,
            "meta": {"signature": signature, "window": profile["window"],
                     "data_dir": directory,
                     "data_version": ("ml1m-clean-v1"
                                      if "clean" in directory.lower()
                                      else "ml-1m-raw")}}


def genre_user_indices(prepared, genre, split_name="fit"):
    """某划分集合中，该类型高分次数 ≥5 的用户下标（指向 profile 数组）。"""
    genre = config.ensure_genre(genre)
    col = config.genre_index()[genre]
    indices = np.asarray(prepared["split"][split_name], dtype=np.int64)
    if indices.size == 0:
        return indices
    high = prepared["profile"]["genre_high"][indices, col]
    return indices[high >= config.MIN_GENRE_HIGH]


def genre_split(prepared, genre):
    """返回该类型的 fit / valid / test 三组下标与用户编号。"""
    genre = config.ensure_genre(genre)
    out = {}
    for name in ("fit", "valid", "test"):
        idx = genre_user_indices(prepared, genre, name)
        out[name] = {
            "index": idx,
            "user_ids": prepared["profile"]["user_ids"][idx],
        }
    return out
