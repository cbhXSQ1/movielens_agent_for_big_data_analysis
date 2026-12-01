# -*- coding: utf-8 -*-
"""tests/test_kg_links.py —— 链接分析：全局 PageRank 与主题敏感 PageRank。

覆盖契约 §4.8、§4.9 与 §9 里可离线核对的部分：

  * 小图上幂迭代收敛、电影分数份额之和为 1；
  * 悬空节点每轮重新分配、总质量不丢失（与稠密参考实现逐项比对）；
  * `tolerance` 极小（契约下限 1e-15、以及 0）时的行为；
  * `NOT_CONVERGED` 路径：分配 result_id 之前退出，不写索引、不留结果目录；
  * 主题三选一全空报 `USAGE`（details 逐字对齐契约）；
  * 种子与候选集规则（topic / seed_movies / user_id / mixed、top_n、fractional、
    多主题的 topic 与 mixed 两种候选集）；
  * `rank_changes` 的符号方向与名次口径；
  * `score_permille = score × 1000` 的取整关系；
  * 结果目录、`ranking.csv`、`result.json` 与索引登记。

缺依赖时跳过：

    PYTHONPATH=hadoop .venv/bin/python -m unittest hadoop.tests.test_kg_links -v
"""

import csv
import json
import os
import shutil
import sys
import tempfile
import unittest

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
for _path in (os.path.join(_REPO_ROOT, "hadoop"),
              os.path.join(_REPO_ROOT, "hadoop", "tests")):
    if _path not in sys.path:
        sys.path.insert(0, _path)

try:
    import numpy as np
    from scipy.stats import spearmanr

    import kg_fixtures
    from kg import cache, errors, ids, ki, links, spec, store

    HAVE_LINKS = True
    _IMPORT_ERROR = ""
except Exception as _exc:                     # noqa: BLE001
    HAVE_LINKS = False
    _IMPORT_ERROR = str(_exc)

SKIP_REASON = ("缺少链接分析依赖（numpy / scipy / 图谱夹具）："
               "PYTHONPATH=hadoop .venv/bin/python -m unittest hadoop.tests.test_kg_links"
               "；导入错误：%s" % _IMPORT_ERROR)

#: 夹具里每部电影的训练期高分加权度（sum of w(r) over is_high edges）。
POPULARITY = {1: 4.0, 2: 1.0, 3: 1.0, 4: 2.0, 5: 0.0}


@unittest.skipUnless(HAVE_LINKS, SKIP_REASON)
class _LinksCase(unittest.TestCase):
    """每个用例一份独立的小图谱（`kg_fixtures.build`）。"""

    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="kg-links-")
        self.addCleanup(shutil.rmtree, self.root, True)
        self.repo = kg_fixtures.build(self.root)
        self.version = self.repo["kg_version"]

    # ---- 读取夹具 ----

    def _projection(self):
        return cache.load_projection(self.root, self.version, spec.PROJECTION_UMG)

    # ---- 稠密参考实现（只在测试里用；实现侧不构造稠密矩阵）----

    def _dense_vector(self, matrix, jump, damping=0.85, tolerance=1e-12, max_iter=300):
        dense = matrix.toarray()
        size = dense.shape[0]
        jump = np.asarray(jump, dtype=float).copy()
        jump = jump / jump.sum()
        vector = jump.copy()
        dangling = dense.sum(axis=1) == 0.0
        for _ in range(max_iter):
            updated = (1.0 - damping) * jump + damping * (
                dense.T.dot(vector) + vector[dangling].sum() / float(size))
            residual = float(np.abs(updated - vector).sum())
            vector = updated
            if residual < tolerance:
                break
        return vector

    def _dense_shares(self, matrix, node_ids, jump, candidates=None,
                      damping=0.85, tolerance=1e-12, max_iter=300):
        vector = self._dense_vector(matrix, jump, damping, tolerance, max_iter)
        positions = {node: position for position, node in enumerate(node_ids)}
        if candidates is None:
            candidates = [node[2:] for node in node_ids if node.startswith("m:")]
        picked = np.asarray([vector[positions["m:%s" % mid]] for mid in candidates],
                            dtype=float)
        picked = picked / picked.sum()
        return {str(mid): float(value) for mid, value in zip(candidates, picked)}

    def _uniform(self, size):
        return np.full(size, 1.0 / float(size), dtype=float)

    def _scores(self, block):
        return {item["movie_id"]: item["score"] for item in block["ranking"]}

    def _append_jsonl(self, entity_type, row):
        path = os.path.join(spec.kg_dir(self.root, self.version),
                            spec.NODE_FILES[entity_type])
        with open(path, "a", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")

    def _append_edge(self, relation, row):
        path = os.path.join(spec.kg_dir(self.root, self.version),
                            spec.EDGE_FILES[relation])
        columns = store.RATED_COLUMNS if relation == "rated" else store.BELONGS_COLUMNS
        with open(path, "a", encoding="utf-8", newline="\n") as handle:
            handle.write("\t".join(str(row[column]) for column in columns) + "\n")

    def _index_results(self):
        return ki.read_index(self.root)["results"]


class GlobalPageRankTest(_LinksCase):
    """全局 PageRank 的分数、收敛与指标。"""

    def test_ranking_fields_and_share_sum(self):
        result = links.pagerank(self.root, kg_version=self.version)
        self.assertEqual(result["task_type"], "link_analysis")
        self.assertEqual(result["status"], "succeeded")
        block = result["link_analysis"]
        self.assertEqual(result["params"], block["params"])
        self.assertEqual(result["time_boundaries"],
                         {"T1": spec.T1_ISO, "T2": spec.T2_ISO})

        for key in ("result_id", "algorithm", "algorithm_version", "kg_version",
                    "projection_version", "data_version", "score_meaning", "ranking",
                    "recommended_count", "convergence", "metrics", "resource",
                    "params", "params_hash"):
            self.assertIn(key, block)
        self.assertEqual(block["algorithm"], "pagerank")
        self.assertEqual(block["algorithm_version"], "pagerank-v1")
        self.assertEqual(block["projection_version"], "proj-umg-v1")
        self.assertEqual(block["kg_version"], self.version)
        self.assertEqual(block["data_version"], self.repo["data_version"])
        self.assertEqual(block["score_meaning"], "电影节点在全部电影节点中的相对质量份额")
        self.assertEqual(block["recommended_count"], len(block["ranking"]))
        self.assertEqual(block["recommended_count"], 5)

        ranks = [item["rank"] for item in block["ranking"]]
        self.assertEqual(ranks, list(range(1, 6)))
        for item in block["ranking"]:
            for key in ("rank", "movie_id", "title", "score", "score_permille",
                        "score_type", "genres", "high_count"):
                self.assertIn(key, item)
            self.assertEqual(item["score_type"], "pagerank_share")
        self.assertAlmostEqual(sum(item["score"] for item in block["ranking"]),
                               1.0, delta=1e-5)

        convergence = block["convergence"]
        self.assertEqual(convergence["stop_reason"], "tolerance")
        self.assertLess(float(convergence["residual"]), convergence["tolerance"])
        self.assertGreaterEqual(convergence["iterations"], 1)
        self.assertLessEqual(convergence["iterations"], convergence["max_iter"])
        self.assertEqual(convergence["max_iter"], 300)

        # 与独立手算的加权度对照
        popularity = [POPULARITY[int(item["movie_id"])] for item in block["ranking"]]
        expected = ids.r4(float(spearmanr(
            [item["score"] for item in block["ranking"]], popularity)[0]))
        self.assertEqual(block["metrics"]["spearman_with_popularity"], expected)
        self.assertEqual(block["metrics"]["popularity_baseline"], "high_weighted_degree")

    def test_metrics_are_computed_on_all_movies_not_on_top_k(self):
        full = links.pagerank(self.root, top_k=200)["link_analysis"]
        short = links.pagerank(self.root, top_k=2)["link_analysis"]

        self.assertEqual(short["recommended_count"], 2)
        self.assertEqual(len(short["ranking"]), 2)
        # Top-20 与 top_k 解耦：只返回 2 条，指标仍在全部 5 部电影上算
        self.assertEqual(short["metrics"], full["metrics"])

    def test_scores_match_dense_reference(self):
        matrix, node_ids, _extra = self._projection()
        expected = self._dense_shares(matrix, node_ids, self._uniform(matrix.shape[0]))
        block = links.pagerank(self.root, top_k=200)["link_analysis"]
        for item in block["ranking"]:
            self.assertAlmostEqual(item["score"], expected[item["movie_id"]], places=6)

    def test_dangling_mass_is_redistributed(self):
        """把 u:1 的出边全部去掉，让它成为悬空节点：总质量仍为 1，电影分数与稠密参考一致。"""
        matrix, node_ids, extra = self._projection()
        lil = matrix.tolil()
        lil[0, :] = 0
        dangling_matrix = lil.tocsr()
        cache.write_matrix(
            cache.projection_path(self.root, self.version, spec.PROJECTION_UMG),
            dangling_matrix, node_ids, extra)

        graph = links._load_graph(self.root, self.version)
        self.assertTrue(bool(graph["dangling"][0]))
        # 白盒核对：向量总和为 1 —— 悬空节点的分数被重新分配，而不是在迭代中丢失
        vector, _convergence = links._power_iteration(
            graph, self._uniform(dangling_matrix.shape[0]), 0.85, 1e-12, 300)
        self.assertAlmostEqual(float(vector.sum()), 1.0, places=9)
        self.assertGreater(float(vector[0]), 0.0)
        dense = self._dense_vector(dangling_matrix,
                                   self._uniform(dangling_matrix.shape[0]))
        self.assertAlmostEqual(float(np.abs(vector - dense).max()), 0.0, places=9)

        expected = self._dense_shares(dangling_matrix, node_ids,
                                      self._uniform(dangling_matrix.shape[0]))
        block = links.pagerank(self.root, top_k=200)["link_analysis"]
        for item in block["ranking"]:
            self.assertAlmostEqual(item["score"], expected[item["movie_id"]], places=6)
            self.assertAlmostEqual(item["score_permille"],
                                   item["score"] * 1000.0, delta=0.001)

    def test_contract_lower_bound_tolerance_converges(self):
        result = links.pagerank(self.root, tolerance=1e-15)["link_analysis"]
        convergence = result["convergence"]
        self.assertEqual(convergence["stop_reason"], "tolerance")
        self.assertLess(float(convergence["residual"]), 1e-15)
        self.assertAlmostEqual(sum(item["score"] for item in result["ranking"]),
                               1.0, delta=1e-5)

    def test_zero_tolerance_raises_not_converged(self):
        before = len(self._index_results())
        with self.assertRaises(errors.KGError) as caught:
            links.pagerank(self.root, tolerance=0.0)
        error = caught.exception
        self.assertEqual(error.code, "NOT_CONVERGED")
        self.assertEqual(error.details["iterations"], 300)
        self.assertGreaterEqual(float(error.details["residual"]), 0.0)
        self.assertEqual(error.details["tolerance"], 0.0)
        self.assertTrue(error.suggested_action)
        self.assertEqual(len(self._index_results()), before)

    def test_max_iter_one_raises_without_side_effects(self):
        self.assertEqual(self._index_results(), [])
        with self.assertRaises(errors.KGError) as caught:
            links.pagerank(self.root, max_iter=1, tolerance=1e-300)
        error = caught.exception
        self.assertEqual(error.code, "NOT_CONVERGED")
        self.assertEqual(error.details["iterations"], 1)
        self.assertEqual(error.details["tolerance"], 1e-300)
        # 不分配 result_id、不写索引、不留结果目录
        self.assertEqual(self._index_results(), [])
        self.assertFalse(os.path.isdir(spec.results_root(self.root)))

    def test_parameter_validation(self):
        for kwargs in ({"damping": 1.5}, {"damping": 0.1}, {"top_k": 0},
                       {"max_iter": 0}, {"tolerance": -1.0}):
            with self.assertRaises(errors.KGError) as caught:
                links.pagerank(self.root, **kwargs)
            self.assertEqual(caught.exception.code, "USAGE", kwargs)
            self.assertTrue(caught.exception.suggested_action)
        self.assertEqual(self._index_results(), [])

    def test_missing_graph_raises_graph_not_ready(self):
        empty = tempfile.mkdtemp(prefix="kg-links-empty-")
        self.addCleanup(shutil.rmtree, empty, True)
        with self.assertRaises(errors.KGError) as caught:
            links.pagerank(empty)
        self.assertEqual(caught.exception.code, "GRAPH_NOT_READY")

    def test_score_permille_is_score_times_thousand(self):
        block = links.pagerank(self.root, top_k=200)["link_analysis"]
        for item in block["ranking"]:
            # 两次取整（score 六位、permille 三位）之间最多差 0.001
            self.assertLessEqual(abs(item["score_permille"] - item["score"] * 1000.0),
                                 0.0011)


class TopicPageRankTest(_LinksCase):
    """主题敏感 PageRank 的种子合成、候选集与名次变化。"""

    def test_requires_at_least_one_source(self):
        with self.assertRaises(errors.KGError) as caught:
            links.topic_pagerank(self.root)
        error = caught.exception
        self.assertEqual(error.code, "USAGE")
        self.assertEqual(error.details,
                         {"param": "topic",
                          "values": "topic / seed_movies / user_id 至少一项"})
        self.assertTrue(error.suggested_action)
        self.assertEqual(self._index_results(), [])

    def test_topic_membership_and_default_candidate(self):
        block = links.topic_pagerank(self.root, topic="A")["link_analysis"]
        self.assertEqual(block["algorithm"], "topic_pagerank")
        self.assertEqual(block["algorithm_version"], "ppr-topic-v1")
        self.assertEqual(block["score_meaning"], "电影节点在候选集合中的相对质量份额")
        self.assertEqual(block["candidate_count"], 3)
        self.assertEqual(block["topic_definition"]["seed_source"], "topic")
        self.assertEqual(block["topic_definition"]["seed_count"], 3)
        self.assertEqual(block["topic_definition"]["topics"],
                         [{"name": "A", "seed_count": 3, "weight": 1.0}])
        self.assertEqual(block["topic_definition"]["seed_source_detail"],
                         {"sources": [{"source": "topic", "seed_count": 3}]})
        self.assertEqual([item["movie_id"] for item in block["ranking"]],
                         ["1", "2", "5"])
        self.assertEqual(block["topic_purity"], 1.0)
        self.assertEqual(block["topic_purity_baseline"], 1.0)
        self.assertEqual(block["metrics"]["topic_purity"], 1.0)
        self.assertAlmostEqual(sum(item["score"] for item in block["ranking"]),
                               1.0, delta=1e-5)

        # 与稠密参考实现比对：v = A 成员均匀分布，分数在 A 成员内归一化
        matrix, node_ids, _extra = self._projection()
        jump = np.zeros(matrix.shape[0])
        for mid in (1, 2, 5):
            jump[node_ids.index("m:%d" % mid)] = 1.0 / 3.0
        expected = self._dense_shares(matrix, node_ids, jump, candidates=(1, 2, 5))
        for item in block["ranking"]:
            self.assertAlmostEqual(item["score"], expected[item["movie_id"]], places=6)

    def test_enum_and_seed_n_validation(self):
        for kwargs in ({"seed_mode": "bogus"}, {"seed_weight": "bogus"},
                       {"candidate_scope": "bogus"}, {"seed_n": 0}):
            with self.assertRaises(errors.KGError) as caught:
                links.topic_pagerank(self.root, topic="A", **kwargs)
            self.assertEqual(caught.exception.code, "USAGE", kwargs)
        self.assertEqual(self._index_results(), [])

    def test_seed_mode_top_n_and_fractional_weight(self):
        matrix, node_ids, _extra = self._projection()
        size = matrix.shape[0]

        # top_n=2：按训练期高分次数取前两部署名（m:1=2 次，m:2=1 次，m:5=0 次）
        top_block = links.topic_pagerank(
            self.root, topic="A", seed_mode="top_n", seed_n=2)["link_analysis"]
        self.assertEqual(top_block["topic_definition"]["topics"][0]["seed_count"], 2)
        self.assertEqual(top_block["topic_definition"]["seed_count"], 2)
        self.assertEqual(top_block["candidate_count"], 3)
        jump = np.zeros(size)
        jump[node_ids.index("m:1")] = 0.5
        jump[node_ids.index("m:2")] = 0.5
        expected = self._dense_shares(matrix, node_ids, jump, candidates=(1, 2, 5))
        for item in top_block["ranking"]:
            self.assertAlmostEqual(item["score"], expected[item["movie_id"]], places=6)

        # fractional：权重取 1/|G(m)|，m:1 有两个类型，权重减半
        frac_block = links.topic_pagerank(
            self.root, topic="A", seed_weight="fractional")["link_analysis"]
        self.assertEqual(frac_block["topic_definition"]["seed_weight"], "fractional")
        weights = {1: 0.5, 2: 1.0, 5: 1.0}
        total = sum(weights.values())
        jump = np.zeros(size)
        for mid, weight in weights.items():
            jump[node_ids.index("m:%d" % mid)] = weight / total
        expected = self._dense_shares(matrix, node_ids, jump, candidates=(1, 2, 5))
        for item in frac_block["ranking"]:
            self.assertAlmostEqual(item["score"], expected[item["movie_id"]], places=6)

        uniform_block = links.topic_pagerank(self.root, topic="A")["link_analysis"]
        uniform_scores = self._scores(uniform_block)
        fractional_scores = self._scores(frac_block)
        self.assertGreater(uniform_scores["1"], fractional_scores["1"])
        self.assertLess(uniform_scores["5"], fractional_scores["5"])

    def test_seed_movies_and_user_sources(self):
        matrix, node_ids, _extra = self._projection()
        size = matrix.shape[0]

        movie_block = links.topic_pagerank(self.root, seed_movies="1,3")["link_analysis"]
        self.assertEqual(movie_block["topic_definition"]["seed_source"], "seed_movies")
        self.assertEqual(movie_block["topic_definition"]["seed_count"], 2)
        self.assertEqual(movie_block["candidate_count"], 5)   # 没有主题时取训练期全部电影
        jump = np.zeros(size)
        jump[node_ids.index("m:1")] = 0.5
        jump[node_ids.index("m:3")] = 0.5
        expected = self._dense_shares(matrix, node_ids, jump, candidates=(1, 2, 3, 4, 5))
        for item in movie_block["ranking"]:
            self.assertAlmostEqual(item["score"], expected[item["movie_id"]], places=6)

        user_block = links.topic_pagerank(self.root, user_id="1")["link_analysis"]
        self.assertEqual(user_block["topic_definition"]["seed_source"], "user_id")
        self.assertEqual(user_block["topic_definition"]["seed_count"], 2)   # m:1、m:2 高分
        self.assertEqual(user_block["candidate_count"], 5)
        jump = np.zeros(size)
        jump[node_ids.index("m:1")] = 0.5
        jump[node_ids.index("m:2")] = 0.5
        expected = self._dense_shares(matrix, node_ids, jump, candidates=(1, 2, 3, 4, 5))
        for item in user_block["ranking"]:
            self.assertAlmostEqual(item["score"], expected[item["movie_id"]], places=6)

    def test_mixed_sources_are_equal_weighted(self):
        matrix, node_ids, _extra = self._projection()
        size = matrix.shape[0]
        block = links.topic_pagerank(
            self.root, topic="A", user_id="1")["link_analysis"]

        self.assertEqual(block["topic_definition"]["seed_source"], "mixed")
        self.assertEqual(block["topic_definition"]["seed_count"], 3)   # {1,2,5} ∪ {1,2}
        self.assertEqual(block["topic_definition"]["topics"][0]["weight"], 0.5)
        self.assertEqual(block["topic_definition"]["seed_source_detail"]["sources"],
                         [{"source": "topic", "seed_count": 3},
                          {"source": "user_id", "seed_count": 2}])
        self.assertEqual(block["candidate_count"], 3)                 # 主题决定候选集

        # v = 0.5·(A 成员均匀) + 0.5·(用户 1 的高分电影均匀)
        jump = np.zeros(size)
        for mid in (1, 2, 5):
            jump[node_ids.index("m:%d" % mid)] += 0.5 / 3.0
        for mid in (1, 2):
            jump[node_ids.index("m:%d" % mid)] += 0.5 / 2.0
        expected = self._dense_shares(matrix, node_ids, jump, candidates=(1, 2, 5))
        for item in block["ranking"]:
            self.assertAlmostEqual(item["score"], expected[item["movie_id"]], places=6)

    def test_multi_topic_candidate_scopes(self):
        matrix, node_ids, _extra = self._projection()
        size = matrix.shape[0]

        mixed = links.topic_pagerank(
            self.root, topic="A,C", candidate_scope="mixed")["link_analysis"]
        self.assertEqual(mixed["candidate_count"], 4)     # A∪C = {1,2,5}∪{4}
        self.assertEqual(mixed["topic_definition"]["seed_count"], 4)
        self.assertEqual([topic["weight"] for topic in
                          mixed["topic_definition"]["topics"]], [0.5, 0.5])

        # candidate_scope="topic" 与 "mixed" 都取所列主题成员的并集：只取第一个主题会把
        # 用户点名的其余主题丢掉。两者在单主题时一致，多主题时也一致；保留两个取值是为了
        # 与契约的参数表对齐。
        topic_scope = links.topic_pagerank(
            self.root, topic="A,C", candidate_scope="topic")["link_analysis"]
        self.assertEqual(topic_scope["candidate_count"], 4)
        # 排序按分数降序（同分按编号升序），因此这里比对集合而不锁定顺序
        self.assertEqual(sorted(item["movie_id"] for item in topic_scope["ranking"]),
                         ["1", "2", "4", "5"])

        # 同一跳转分布，两种取值的候选集相同，归一化分母也相同
        jump = np.zeros(size)
        for mid in (1, 2, 5):
            jump[node_ids.index("m:%d" % mid)] += 0.5 / 3.0
        jump[node_ids.index("m:4")] = 0.5
        expected_mixed = self._dense_shares(matrix, node_ids, jump,
                                            candidates=(1, 2, 4, 5))
        for item in mixed["ranking"]:
            self.assertAlmostEqual(item["score"], expected_mixed[item["movie_id"]],
                                   places=6)
        expected_topic = self._dense_shares(matrix, node_ids, jump,
                                            candidates=(1, 2, 4, 5))
        for item in topic_scope["ranking"]:
            self.assertAlmostEqual(item["score"], expected_topic[item["movie_id"]],
                                   places=6)

    def test_rank_changes_direction(self):
        global_block = links.pagerank(self.root, top_k=200)["link_analysis"]
        topic_block = links.topic_pagerank(self.root, seed_movies="4")["link_analysis"]

        global_rank = {item["movie_id"]: item["rank"] for item in global_block["ranking"]}
        topic_rank = {item["movie_id"]: item["rank"] for item in topic_block["ranking"]}
        self.assertEqual(len(global_rank), 5)
        self.assertEqual(len(topic_rank), 5)

        changes = topic_block["rank_changes"]
        self.assertTrue(changes)
        for item in changes:
            self.assertEqual(item["change"],
                             item["global_rank"] - item["topic_rank"])
            self.assertEqual(item["global_rank"], global_rank[item["movie_id"]])
            self.assertEqual(item["topic_rank"], topic_rank[item["movie_id"]])
            self.assertNotEqual(item["change"], 0)
            self.assertTrue(item["title"])

        ups = [item for item in changes if item["change"] > 0]
        downs = [item for item in changes if item["change"] < 0]
        self.assertTrue(ups)
        self.assertTrue(downs)
        self.assertLessEqual(len(ups), 5)
        self.assertLessEqual(len(downs), 5)
        for item in ups:
            self.assertGreater(item["topic_rank"], 0)
            self.assertGreater(item["global_rank"], item["topic_rank"])   # 名次上升
        for item in downs:
            self.assertLess(item["global_rank"], item["topic_rank"])      # 名次下降
        magnitudes = [abs(item["change"]) for item in changes]
        self.assertEqual(magnitudes, sorted(magnitudes, reverse=True))

    def test_rank_changes_empty_when_no_movement(self):
        # 候选集只有 A 的成员时，主题 PPR 与全局 PPR 在候选集内名次一致 → 没有升降项
        block = links.topic_pagerank(self.root, topic="A")["link_analysis"]
        self.assertEqual(block["rank_changes"], [])


class ResultPersistenceTest(_LinksCase):
    """结果目录、ranking.csv 与索引登记。"""

    def test_global_result_is_persisted(self):
        result = links.pagerank(self.root, top_k=3)
        block = result["link_analysis"]
        result_id = result["result_id"]
        self.assertTrue(result_id.startswith("lk-pg-"))
        self.assertEqual(block["result_id"], result_id)
        self.assertRegex(block["params_hash"], r"^[0-9a-f]{12}$")

        folder = spec.result_dir(self.root, result_id)
        for name in (spec.RESULT_JSON, spec.ARTIFACTS_JSON, spec.RANKING_CSV):
            self.assertTrue(os.path.isfile(os.path.join(folder, name)), name)

        with open(os.path.join(folder, spec.RANKING_CSV), encoding="utf-8") as handle:
            rows = list(csv.reader(handle))
        self.assertEqual(rows[0], ["rank", "movie_id", "title", "score",
                                   "score_permille", "score_type", "genres",
                                   "high_count"])
        self.assertEqual(len(rows) - 1, block["recommended_count"])
        self.assertEqual(len(rows) - 1, 3)
        self.assertEqual(rows[1][0], "1")

        with open(os.path.join(folder, spec.RESULT_JSON), encoding="utf-8") as handle:
            payload = json.load(handle)
        self.assertEqual(payload["task_type"], "link_analysis")
        self.assertEqual(payload["status"], "succeeded")
        self.assertEqual(payload["link_analysis"]["result_id"], result_id)
        self.assertEqual(payload["kg_version"], self.version)
        self.assertEqual(payload["params"], block["params"])
        self.assertEqual(payload["time_boundaries"],
                         {"T1": spec.T1_ISO, "T2": spec.T2_ISO})

        listing = result["artifacts"]
        paths = {item["path"]: item for item in listing}
        self.assertEqual(paths[spec.RANKING_CSV]["role"], "ranking")
        self.assertEqual(paths[spec.RANKING_CSV]["kind"], "csv")
        self.assertGreater(paths[spec.RANKING_CSV]["size"], 0)
        self.assertEqual(paths[spec.RESULT_JSON]["role"], "result")

        entry = ki.find_result(self.root, result_id)
        self.assertIsNotNone(entry)
        self.assertEqual(entry["task_type"], "link_analysis")
        self.assertEqual(entry["algorithm"], "pagerank")
        self.assertEqual(entry["algorithm_version"], "pagerank-v1")
        self.assertEqual(entry["params_hash"], block["params_hash"])
        self.assertEqual(entry["status"], "succeeded")
        self.assertEqual(entry["kg_version"], self.version)
        self.assertEqual(entry["data_version"], self.repo["data_version"])
        self.assertRegex(entry["created_at"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")

        # 相同参数重算：新编号、同参数指纹（不复用旧编号）
        again = links.pagerank(self.root, top_k=3)
        self.assertNotEqual(again["result_id"], result_id)
        self.assertEqual(again["link_analysis"]["params_hash"], block["params_hash"])

    def test_topic_result_is_persisted(self):
        result = links.topic_pagerank(self.root, topic="A", top_k=2)
        block = result["link_analysis"]
        result_id = result["result_id"]
        self.assertTrue(result_id.startswith("lk-tp-"))
        self.assertEqual(block["algorithm"], "topic_pagerank")
        self.assertEqual(block["algorithm_version"], "ppr-topic-v1")
        self.assertEqual(block["recommended_count"], 2)
        self.assertEqual(block["candidate_count"], 3)
        self.assertIn("topic_purity_baseline", block)
        self.assertIn("rank_changes", block)
        self.assertIn("topic_definition", block)
        self.assertRegex(block["params_hash"], r"^[0-9a-f]{12}$")

        folder = spec.result_dir(self.root, result_id)
        self.assertTrue(os.path.isfile(os.path.join(folder, spec.RANKING_CSV)))
        entry = ki.find_result(self.root, result_id)
        self.assertIsNotNone(entry)
        self.assertEqual(entry["algorithm"], "topic_pagerank")
        self.assertEqual(entry["algorithm_version"], "ppr-topic-v1")

        # params 回显生效值（含默认的枚举）
        params = block["params"]
        self.assertEqual(params["topic"], "A")
        self.assertEqual(params["seed_mode"], "all")
        self.assertEqual(params["seed_n"], 50)
        self.assertEqual(params["seed_weight"], "uniform")
        self.assertEqual(params["candidate_scope"], "topic")
        self.assertEqual(params["damping"], 0.85)
        self.assertEqual(params["top_k"], 2)


class ErrorPathTest(_LinksCase):
    """编号判定顺序与参数错误。"""

    def test_genre_errors(self):
        with self.assertRaises(errors.KGError) as caught:
            links.topic_pagerank(self.root, topic="ZZ")
        self.assertEqual(caught.exception.code, "GENRE_NOT_FOUND")
        self.assertEqual(caught.exception.details["genre"], "ZZ")
        self.assertEqual(caught.exception.details["available_genres"], ["A", "B", "C"])

        # 有效类型但训练期没有成员电影
        self._append_jsonl("genre", {"node_id": "g:D", "genre": "D",
                                     "train_movie_count": 0})
        with self.assertRaises(errors.KGError) as caught:
            links.topic_pagerank(self.root, topic="D")
        self.assertEqual(caught.exception.code, "TOPIC_EMPTY")
        self.assertEqual(caught.exception.details["topic"], "D")
        self.assertNotIn("D", caught.exception.details["available_topics"])
        self.assertEqual(self._index_results(), [])

    def test_movie_lookup_order(self):
        with self.assertRaises(errors.KGError) as caught:
            links.topic_pagerank(self.root, seed_movies="999")
        self.assertEqual(caught.exception.code, "MOVIE_NOT_FOUND")
        self.assertEqual(caught.exception.details["movie_id"], "999")

        # 存在但没有训练期评分边：MOVIE_NOT_IN_GRAPH
        self._append_jsonl("movie", {"node_id": "m:6", "movie_id": 6,
                                     "title": "Zeta Test (2000)", "genres": ["A"],
                                     "train_rating_count": 0, "train_high_count": 0})
        with self.assertRaises(errors.KGError) as caught:
            links.topic_pagerank(self.root, seed_movies="6")
        self.assertEqual(caught.exception.code, "MOVIE_NOT_IN_GRAPH")
        self.assertEqual(caught.exception.details["movie_id"], "6")
        self.assertEqual(caught.exception.details["kg_version"], self.version)

    def test_user_lookup_order_and_no_high_movie(self):
        with self.assertRaises(errors.KGError) as caught:
            links.topic_pagerank(self.root, user_id="999")
        self.assertEqual(caught.exception.code, "USER_NOT_FOUND")
        self.assertEqual(caught.exception.details["user_id"], "999")

        self._append_jsonl("user", {"node_id": "u:5", "user_id": 5,
                                    "gender": "M", "age": 30, "occupation": 0,
                                    "zip": "00000", "train_rating_count": 0,
                                    "train_high_count": 0})
        with self.assertRaises(errors.KGError) as caught:
            links.topic_pagerank(self.root, user_id="5")
        self.assertEqual(caught.exception.code, "USER_NOT_IN_GRAPH")
        self.assertEqual(caught.exception.details["user_id"], "5")

        # 有训练期评分但分数都低于阈值：没有高分电影可作种子
        self._append_jsonl("user", {"node_id": "u:6", "user_id": 6,
                                    "gender": "F", "age": 30, "occupation": 0,
                                    "zip": "00000", "train_rating_count": 1,
                                    "train_high_count": 0})
        self._append_edge("rated", {
            "src": "u:6", "dst": "m:1", "rating": 2, "ts": 978308000,
            "weight": 0, "is_high": 0, "source": "ratings.dat:9",
            "train_cutoff": spec.T1_ISO, "kg_version": self.version,
        })
        with self.assertRaises(errors.KGError) as caught:
            links.topic_pagerank(self.root, user_id="6")
        self.assertEqual(caught.exception.code, "NO_VALID_CONNECTION")
        self.assertEqual(caught.exception.details["candidate_count"], 0)
        self.assertEqual(self._index_results(), [])


if __name__ == "__main__":
    unittest.main()
