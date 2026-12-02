# -*- coding: utf-8 -*-
"""迭代三 · 算法对照（`blocks.comparison`）组装规则。

覆盖（对应 `docs/hadoop/迭代三_对端改造说明.md` 的 P0 验收）：
  * 两个同类不同算法的结果 → 生成对照：`derived_from` 两条、`algorithms` 两条、
    重合度/指标差值/资源差值按真实字段算；
  * 只有一条 / 同算法重复 / 版本不一致 / 投影不一致 → 不生成；
  * `params` 原样带入；`recommended_count` 有才带；
  * 图挖掘两套 `assignments` → 有 NMI / ARI；缺失或共同电影不足 → null；
  * 板块汇总 last-wins，查询类板块原样透传；名称概括只用已有算法名。
"""
import json
import os
import sys
import unittest

AGENT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPO_ROOT = os.path.dirname(AGENT_DIR)
sys.path.insert(0, REPO_ROOT)

from agent.runtime import kg_compare  # noqa: E402

FIXTURES = os.path.join(REPO_ROOT, "docs", "hadoop", "迭代三_契约示例")


def fixture(name):
    with open(os.path.join(FIXTURES, name), encoding="utf-8") as handle:
        return json.load(handle)


def recommendation(algorithm="content_tfidf", version="content-tfidf-v1",
                   result_id="rec-1", movie_ids=("1210", "260"),
                   kg_version="kg-1", projection="proj-um-v1",
                   recall=0.5, ndcg=0.4, mrr=0.25, run_seconds=1.0,
                   params=None):
    """造一封推荐结果信封（形状照抄契约，只保留对照用到的字段）。"""
    block = {
        "result_id": result_id,
        "algorithm": algorithm,
        "algorithm_version": version,
        "projection_version": projection,
        "kg_version": kg_version,
        "recommended_count": len(movie_ids),
        "items": [{"rank": index + 1, "movie_id": movie_id}
                  for index, movie_id in enumerate(movie_ids)],
        "evaluation": {"k": len(movie_ids), "recall_at_k": recall,
                       "ndcg_at_k": ndcg, "mrr_at_k": mrr},
        "resource": {"run_seconds": run_seconds, "peak_memory_mb": 180.0},
        "params": params if params is not None else {
            "top_n": len(movie_ids), "kg_version": kg_version},
    }
    return {"ok": True, "task_type": "recommendation",
            "recommendation": block}


def graph(algorithm="louvain", version="louvain-v1", result_id="cm-1",
          pairs=None, kg_version="kg-1", projection="proj-mm-v1"):
    block = {
        "result_id": result_id,
        "algorithm": algorithm,
        "algorithm_version": version,
        "projection_version": projection,
        "kg_version": kg_version,
        "assignments": [{"movie_id": str(movie), "community_id": community}
                        for movie, community in (pairs or [])],
        "metrics": {"modularity": 0.4},
        "resource": {"run_seconds": 2.0, "peak_memory_mb": 320.0},
        "params": {"kg_version": kg_version},
    }
    return {"ok": True, "task_type": "graph_mining", "graph_mining": block}


class CollectBlocksTest(unittest.TestCase):
    def test_analysis_block_by_task_type(self):
        blocks = kg_compare.collect_blocks([recommendation()])
        self.assertEqual(sorted(blocks), ["recommendation"])
        self.assertEqual(blocks["recommendation"]["algorithm"], "content_tfidf")

    def test_passthrough_blocks_and_last_wins(self):
        first = recommendation(algorithm="content_tfidf", result_id="rec-a")
        second = recommendation(algorithm="user_cf", result_id="rec-b")
        status = {"ok": True, "kg_status": {"kg_version": "kg-1", "ready": True}}
        blocks = kg_compare.collect_blocks([first, second, status])
        # 同一板块后到覆盖先到（与既有 last-wins 一致）
        self.assertEqual(blocks["recommendation"]["result_id"], "rec-b")
        self.assertEqual(blocks["kg_status"]["kg_version"], "kg-1")

    def test_ignore_bad_envelopes(self):
        self.assertEqual(kg_compare.collect_blocks([None, 1, {}, {"ok": False}]), {})


class BuildComparisonTest(unittest.TestCase):
    def test_two_algorithms_make_comparison(self):
        left = recommendation(movie_ids=("1210", "260"), recall=0.5, ndcg=0.4)
        right = recommendation(algorithm="user_cf", version="user-cf-v1",
                               result_id="rec-2", movie_ids=("1210", "318"),
                               recall=0.0, ndcg=0.3, run_seconds=2.5)
        result = kg_compare.build_comparison([left, right])
        self.assertIsNotNone(result)
        self.assertEqual(result["task"], "recommendation")
        self.assertEqual(result["derived_from"], ["rec-1", "rec-2"])
        self.assertEqual([a["algorithm"] for a in result["algorithms"]],
                         ["content_tfidf", "user_cf"])
        # 交集 1 / 较短一侧 2
        self.assertAlmostEqual(result["top_k_overlap"], 0.5)
        self.assertAlmostEqual(result["metric_deltas"]["recall_at_k"]["delta"], -0.5)
        self.assertAlmostEqual(result["resource_deltas"]["run_seconds"]["delta"], 1.5)
        self.assertTrue(result["versions_match"])
        self.assertIn("Top-k 重合度", result["note"])

    def test_params_and_recommended_count_carried(self):
        result = kg_compare.build_comparison([
            recommendation(result_id="rec-1"),
            recommendation(algorithm="user_cf", result_id="rec-2",
                           params={"top_n": 2, "neighbor_k": 30}),
        ])
        self.assertEqual(result["algorithms"][1]["params"]["neighbor_k"], 30)
        self.assertEqual(result["algorithms"][0]["recommended_count"], 2)

    def test_single_result_no_comparison(self):
        self.assertIsNone(kg_compare.build_comparison([recommendation()]))

    def test_same_algorithm_twice_no_comparison(self):
        self.assertIsNone(kg_compare.build_comparison([
            recommendation(result_id="rec-1"),
            recommendation(result_id="rec-2"),
        ]))

    def test_version_mismatch_no_comparison(self):
        self.assertIsNone(kg_compare.build_comparison([
            recommendation(kg_version="kg-1"),
            recommendation(algorithm="user_cf", result_id="rec-2",
                           kg_version="kg-2"),
        ]))

    def test_projection_mismatch_no_comparison(self):
        self.assertIsNone(kg_compare.build_comparison([
            recommendation(projection="proj-um-v1"),
            recommendation(algorithm="user_cf", result_id="rec-2",
                           projection="proj-um-v2"),
        ]))

    def test_different_task_types_not_paired(self):
        self.assertIsNone(kg_compare.build_comparison([
            recommendation(),
            graph(pairs=[("260", 0), ("1210", 1)]),
        ]))

    def test_missing_evaluation_keeps_key_out(self):
        right = recommendation(algorithm="user_cf", result_id="rec-2")
        right["recommendation"].pop("evaluation")
        result = kg_compare.build_comparison([recommendation(), right])
        # 只有一边有值也保留（right 留空），但不凭空补数
        self.assertIsNone(result["metric_deltas"]["recall_at_k"]["right"])
        self.assertIn("只有一侧有值", result["note"])

    def test_fixture_pair_matches_contract(self):
        result = kg_compare.build_comparison([
            fixture("recommend_content_tfidf.json"),
            fixture("recommend_user_cf.json"),
        ])
        self.assertEqual(result["derived_from"],
                         ["rec-ct-20261130-121000-c3d4",
                          "rec-uc-20261130-121500-e5f6"])
        self.assertAlmostEqual(result["top_k_overlap"], 1.0)
        self.assertAlmostEqual(result["metric_deltas"]["ndcg_at_k"]["delta"], -0.01)


class AgreementTest(unittest.TestCase):
    def test_nmi_and_ari_computed(self):
        left = graph(pairs=[("1", 0), ("2", 0), ("3", 1), ("4", 1)])
        right = graph(algorithm="kmeans_similarity", version="kmeans-sim-v1",
                      result_id="cm-2",
                      pairs=[("1", 0), ("2", 0), ("3", 0), ("4", 1)])
        result = kg_compare.build_comparison([left, right])
        self.assertIsNotNone(result["nmi"])
        self.assertIsNotNone(result["ari"])
        self.assertGreaterEqual(result["ari"], 0.0)
        self.assertLessEqual(result["ari"], 1.0)
        self.assertIn("assignments", result["note"])

    def test_identical_partitions_ari_is_one(self):
        pairs = [("1", 0), ("2", 0), ("3", 1), ("4", 1)]
        result = kg_compare.build_comparison([
            graph(pairs=pairs),
            graph(algorithm="kmeans_similarity", result_id="cm-2", pairs=pairs),
        ])
        self.assertAlmostEqual(result["ari"], 1.0)

    def test_missing_assignments_gives_null(self):
        result = kg_compare.build_comparison([graph(), graph(algorithm="kmeans")])
        self.assertIsNone(result["nmi"])
        self.assertIsNone(result["ari"])
        self.assertIn("一致性未计算", result["note"])


class DescribeTest(unittest.TestCase):
    def test_summary_lists_both_algorithms_of_comparison(self):
        blocks = kg_compare.collect_blocks([
            recommendation(), recommendation(algorithm="user_cf", result_id="rec-2")])
        blocks["comparison"] = kg_compare.build_comparison([
            recommendation(), recommendation(algorithm="user_cf", result_id="rec-2")])
        name, summary = kg_compare.describe(blocks)
        self.assertEqual(name, "图谱分析结果")
        self.assertIn("内容推荐（TF-IDF）", summary)
        self.assertIn("协同过滤", summary)
        self.assertIn("算法对照", summary)

    def test_query_only_summary(self):
        name, summary = kg_compare.describe({"kg_status": {"ready": True}})
        self.assertEqual(name, "图谱查询结果")
        self.assertIn("子图", summary)


if __name__ == "__main__":
    unittest.main()
