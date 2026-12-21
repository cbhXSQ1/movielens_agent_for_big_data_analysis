# -*- coding: utf-8 -*-
"""迭代四：画像构造与全局划分的最小单测（不依赖真实 MovieLens）。"""

import unittest

import numpy as np

from hadoop.iter4 import config, data


def _ratings(user, movie, rating):
    return {
        "user": np.asarray(user, dtype=np.int32),
        "movie": np.asarray(movie, dtype=np.int32),
        "rating": np.asarray(rating, dtype=np.float32),
        "ts": np.arange(len(user), dtype=np.int64),
    }


class TestProfile(unittest.TestCase):
    def setUp(self):
        self.movies = {
            1: {"title": "A", "genres": ["Action"]},
            2: {"title": "B", "genres": ["Comedy"]},
            3: {"title": "C", "genres": ["Action", "Comedy"]},
            4: {"title": "D", "genres": ["Drama"]},
        }

    def test_eligible_and_share(self):
        user, movie, rating = [], [], []
        for _ in range(20):
            user.append(1); movie.append(1); rating.append(5)
            user.append(2); movie.append(2); rating.append(4)
        # 用户 3：19 条，不足 20
        for _ in range(19):
            user.append(3); movie.append(1); rating.append(5)
        # 用户 4：20 条，但没有高分
        for _ in range(20):
            user.append(4); movie.append(4); rating.append(2)

        profile = data.build_profile(_ratings(user, movie, rating),
                                     self.movies)
        self.assertEqual([1, 2], profile["user_ids"].tolist())
        # 用户 1：20 条 Action 高分 → Action 占比 1.0
        self.assertAlmostEqual(1.0, float(profile["matrix"][0, 0]), places=6)
        # 用户 2：20 条 Comedy 高分 → Comedy 占比 1.0
        comedy = config.ALL_GENRES.index("Comedy")
        self.assertAlmostEqual(1.0, float(profile["matrix"][1, comedy]),
                               places=6)
        self.assertEqual(20, int(profile["genre_high"][0, 0]))
        self.assertEqual(20, int(profile["genre_high"][1, comedy]))

    def test_multi_genre_counts_both(self):
        user, movie, rating = [], [], []
        for _ in range(20):
            user.append(1); movie.append(3); rating.append(5)
        profile = data.build_profile(_ratings(user, movie, rating),
                                     self.movies)
        action = config.ALL_GENRES.index("Action")
        comedy = config.ALL_GENRES.index("Comedy")
        self.assertEqual(20, int(profile["genre_high"][0, action]))
        self.assertEqual(20, int(profile["genre_high"][0, comedy]))
        # 多类型分别计数，两者占比各 0.5
        self.assertAlmostEqual(0.5, float(profile["matrix"][0, action]),
                               places=6)
        self.assertAlmostEqual(0.5, float(profile["matrix"][0, comedy]),
                               places=6)

    def test_split_is_deterministic_and_sorted(self):
        ids = np.arange(1, 101, dtype=np.int64)
        first = data.split_users(ids, seed=42)
        second = data.split_users(ids, seed=42)
        self.assertEqual(first, second)
        self.assertEqual(64, len(first["fit"]))
        self.assertEqual(16, len(first["valid"]))
        self.assertEqual(20, len(first["test"]))
        self.assertEqual(sorted(first["fit"]), first["fit"])
        self.assertEqual(sorted(first["valid"]), first["valid"])
        self.assertEqual(sorted(first["test"]), first["test"])
        all_ids = sorted(first["fit"] + first["valid"] + first["test"])
        self.assertEqual(list(range(100)), all_ids)


if __name__ == "__main__":
    unittest.main()
