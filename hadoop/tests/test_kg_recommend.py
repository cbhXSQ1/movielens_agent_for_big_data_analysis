# -*- coding: utf-8 -*-
"""tests/test_kg_recommend.py —— 迭代三两项推荐的单元测试。

用 `kg_fixtures` 的小图谱（`kg-test-0001`：4 位用户、5 部电影、3 个类型）做底图，另追加
u:5、u:6、u:7 与 m:6、m:7、m:8 三组数据：契约要求两项推荐的历史下限都是 5，而底图里每人
只有 2 条评分，直接跑只会命中 `USER_HISTORY_INSUFFICIENT`。追加的数据只为把成功路径跑出来，
底图的原有节点与边一条不改：

  * u:5 评过 m:1…m:5（均 ≥4 分）→ 内容推荐的高分来源 5 部、协同过滤有 5 条评分；
  * u:6 评过 m:1、m:2、m:6、m:7、m:8 → 候选电影 m:6…m:8 有邻居评过，且对 m:6 的
    预测原始值超过 5 分，用来锁 `clipped_count`；
  * u:7 在册但没有评分边 → `USER_NOT_IN_GRAPH`；
  * m:6、m:7、m:8 都是「A 类型 + Action 标题词 + 一个独有的标题词」，对 u:5 的画像分数
    完全相同 → 用来锁“并列按电影编号升序”；
  * 另有 `var/ml-cache/<data_version>/ratings.dat` 写三条验证期评分，用来验证 §9 的指标。

断言里的具体数值由契约公式算出（例如 8 部训练期电影、`genre:A` 的 df=6，故
`idf=ln(8/6)=0.287682`；u:5 的画像范数 11.951813，m:6 的文档范数 2.210721，故内容分数
`0.05203`），不是照抄实现输出。

缺依赖（numpy / scipy）时整组跳过并说明原因：

    PYTHONPATH=hadoop .venv/bin/python -m unittest hadoop.tests.test_kg_recommend -v
"""

import csv
import io
import json
import math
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
    import kg_fixtures
    from kg import api, ids, ki, recommend, spec, store
    from kg.errors import KGError

    HAVE_KG = True
    _IMPORT_ERROR = ""
except Exception as _exc:                     # noqa: BLE001 - 缺依赖时整组跳过
    HAVE_KG = False
    _IMPORT_ERROR = str(_exc)

SKIP_REASON = ("缺少知识图谱推荐所需的依赖（numpy / scipy）："
               "PYTHONPATH=hadoop .venv/bin/python -m unittest "
               "hadoop.tests.test_kg_recommend；导入错误：%s" % _IMPORT_ERROR)

#: 追加到夹具里的电影：同类型、同标题词、各自一个独有词，分数必然并列。
EXTRA_MOVIES = (
    {"movie_id": 6, "title": "Zeta Action (2000)", "genres": ["A"]},
    {"movie_id": 7, "title": "Eta Action (2001)", "genres": ["A"]},
    {"movie_id": 8, "title": "Theta Action (2002)", "genres": ["A"]},
)

#: 追加的训练期评分：(用户, 电影, 评分, 时间戳)，时间戳都早于 T1=1009843199。
EXTRA_RATINGS = (
    (5, 1, 5, 1000000001), (5, 2, 4, 1000000002), (5, 3, 5, 1000000003),
    (5, 4, 4, 1000000004), (5, 5, 5, 1000000005),
    (6, 1, 5, 1000000006), (6, 2, 4, 1000000007), (6, 6, 5, 1000000008),
    (6, 7, 4, 1000000009), (6, 8, 4, 1000000010),
)

#: 验证期 (T1,T2] 的评分：(用户, 电影, 评分, 时间戳)。m:5 训练期已评过，不算事件。
VALIDATION_RATINGS = (
    (5, 6, 5, 1009900001), (5, 8, 5, 1009900002), (5, 5, 5, 1009900003),
)


def _append_jsonl(path, rows):
    with io.open(path, "a", encoding="utf-8", newline="\n") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")


def _append_tsv(path, columns, rows):
    with io.open(path, "a", encoding="utf-8", newline="\n") as handle:
        for row in rows:
            handle.write("\t".join(str(row[column]) for column in columns) + "\n")


def _movie_node(item):
    return {
        "node_id": spec.node_id("movie", item["movie_id"]),
        "movie_id": item["movie_id"], "title": item["title"],
        "genres": item["genres"], "train_rating_count": 1, "train_high_count": 1,
        "train_avg_rating": 4.0, "first_ts": 1000000000, "last_ts": 1000000000,
        "source": "movies.dat:%d" % item["movie_id"],
        "train_cutoff": spec.T1_ISO, "kg_version": kg_fixtures.KG_VERSION,
    }


def _user_node(user_id, ratings):
    high = [rating for _u, _m, rating, _ts in ratings if rating >= 4]
    return {
        "node_id": spec.node_id("user", user_id), "user_id": user_id,
        "gender": "M", "age": 30, "occupation": 1, "zip": "%05d" % (user_id * 10000 + 5),
        "train_rating_count": len(ratings), "train_high_count": len(high),
        "train_avg_rating": (round(sum(r for _u, _m, r, _t in ratings)
                                   / len(ratings), 4) if ratings else 0.0),
        "last_active_ts": max((ts for _u, _m, _r, ts in ratings), default=0),
        "recency_days": 0, "source": "users.dat:%d" % user_id,
        "train_cutoff": spec.T1_ISO, "kg_version": kg_fixtures.KG_VERSION,
    }


def _augment(root, with_validation):
    """在夹具落好的图谱上追加 u:5/u:6/u:7、m:6/m:7/m:8 与（可选的）验证期评分。"""
    kg_root = spec.kg_dir(root, kg_fixtures.KG_VERSION)
    _append_jsonl(os.path.join(kg_root, spec.NODE_FILES["movie"]),
                  [_movie_node(item) for item in EXTRA_MOVIES])
    _append_jsonl(os.path.join(kg_root, spec.NODE_FILES["user"]), [
        _user_node(5, [row for row in EXTRA_RATINGS if row[0] == 5]),
        _user_node(6, [row for row in EXTRA_RATINGS if row[0] == 6]),
        _user_node(7, []),
    ])
    rated_rows = []
    for position, (uid, mid, rating, ts) in enumerate(EXTRA_RATINGS, start=100):
        rated_rows.append({
            "src": spec.node_id("user", uid), "dst": spec.node_id("movie", mid),
            "rating": rating, "ts": ts, "weight": max(0, rating - 4 + 1),
            "is_high": 1 if rating >= 4 else 0,
            "source": "ratings.dat:%d" % position,
            "train_cutoff": spec.T1_ISO, "kg_version": kg_fixtures.KG_VERSION,
        })
    _append_tsv(os.path.join(kg_root, spec.EDGE_FILES["rated"]),
                store.RATED_COLUMNS, rated_rows)
    belongs_rows = [{
        "src": spec.node_id("movie", item["movie_id"]),
        "dst": spec.node_id("genre", item["genres"][0]),
        "weight": 1.0, "genre_index": 0,
        "source": "movies.dat:%d" % item["movie_id"],
        "train_cutoff": spec.T1_ISO, "kg_version": kg_fixtures.KG_VERSION,
    } for item in EXTRA_MOVIES]
    _append_tsv(os.path.join(kg_root, spec.EDGE_FILES["belongs"]),
                store.BELONGS_COLUMNS, belongs_rows)
    if with_validation:
        cache = os.path.join(root, recommend.PUBLISHED_CACHE_REL,
                             kg_fixtures.DATA_VERSION)
        os.makedirs(cache)
        with io.open(os.path.join(cache, recommend.RATINGS_TABLE), "w",
                     encoding="iso-8859-1", newline="\n") as handle:
            rows = list(kg_fixtures.RATINGS) + list(EXTRA_RATINGS) + list(VALIDATION_RATINGS)
            for uid, mid, rating, ts in rows:
                handle.write("%d::%d::%d::%d\n" % (uid, mid, rating, ts))


@unittest.skipUnless(HAVE_KG, SKIP_REASON)
class _RecommendRepoTest(unittest.TestCase):
    """每个测试类一份独立图谱（临时目录），避免结果索引互相污染。"""

    WITH_VALIDATION = True

    @classmethod
    def setUpClass(cls):
        cls.root = tempfile.mkdtemp(prefix="kg-rec-")
        cls.info = kg_fixtures.build(cls.root)
        _augment(cls.root, cls.WITH_VALIDATION)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.root, ignore_errors=True)

    def content(self, user_id=5, **kwargs):
        return recommend.content_tfidf(self.root, user_id, **kwargs)

    def cf(self, user_id=5, **kwargs):
        return recommend.user_cf(self.root, user_id, **kwargs)


class ContentTfidfTest(_RecommendRepoTest):
    """内容推荐：版本字段、并列顺序、画像、证据与排除项。"""

    def test_result_envelope_and_versions(self):
        result = self.content(top_n=3)
        for key in ("task_type", "status", "recommendation", "artifacts",
                    "result_id", "kg_version", "data_version", "params",
                    "time_boundaries"):
            self.assertIn(key, result)
        self.assertEqual(result["task_type"], "recommendation")
        self.assertEqual(result["kg_version"], kg_fixtures.KG_VERSION)
        self.assertEqual(result["data_version"], kg_fixtures.DATA_VERSION)
        self.assertEqual(result["time_boundaries"],
                         {"T1": spec.T1_ISO, "T2": spec.T2_ISO})

        block = result["recommendation"]
        self.assertEqual(block["result_id"], result["result_id"])
        self.assertTrue(block["result_id"].startswith("rec-ct-"))
        self.assertEqual(block["user_id"], "5")
        self.assertEqual(block["algorithm"], "content_tfidf")
        self.assertEqual(block["algorithm_version"], "content-tfidf-v1")
        self.assertEqual(block["projection_version"], "proj-um-v1")
        self.assertEqual(block["kg_version"], kg_fixtures.KG_VERSION)
        self.assertEqual(block["data_version"], kg_fixtures.DATA_VERSION)
        self.assertEqual(block["recommended_count"], 3)
        for key in ("profile", "items", "recommended_count", "metrics", "resource",
                    "evaluation", "params", "params_hash"):
            self.assertIn(key, block)
        for item in block["items"]:
            for key in ("rank", "movie_id", "title", "genres", "score",
                        "score_type", "evidence"):
                self.assertIn(key, item)
            self.assertEqual(item["score_type"], "tfidf_cosine")
            self.assertEqual(item["score"], round(item["score"], 6))

    def test_tie_order_and_score(self):
        """m:6/m:7/m:8 的文档词权重完全相同 → 分数相同 → 按编号升序。"""
        block = self.content(top_n=3)["recommendation"]
        self.assertEqual([item["rank"] for item in block["items"]], [1, 2, 3])
        self.assertEqual([item["movie_id"] for item in block["items"]],
                         ["6", "7", "8"])
        self.assertEqual([item["score"] for item in block["items"]],
                         [0.05203, 0.05203, 0.05203])
        again = self.content(top_n=3)["recommendation"]
        self.assertEqual([item["movie_id"] for item in again["items"]],
                         ["6", "7", "8"])
        self.assertEqual([item["score"] for item in again["items"]],
                         [0.05203, 0.05203, 0.05203])

    def test_candidate_count_and_metrics(self):
        block = self.content(top_n=3)["recommendation"]
        metrics = block["metrics"]
        self.assertEqual(metrics["candidate_count"], 3)
        self.assertEqual(metrics["genre_entropy"], 0.0)
        self.assertEqual(metrics["novelty_bits"], 4.1699)
        self.assertEqual(metrics["mean_score"], 0.05203)
        self.assertEqual(block["evaluation"]["k"], 3)
        self.assertEqual(block["evaluation"]["window"],
                         {"start": "2002-01-01T00:00:00Z",
                          "end": "2002-06-30T23:59:59Z"})

    def test_profile_terms(self):
        profile = self.content(top_n=3)["recommendation"]["profile"]
        self.assertEqual(profile["source_movie_count"], 5)
        terms = profile["terms"]
        self.assertEqual(len(terms), 10)
        self.assertEqual(terms[0], {"term": "genre:B", "weight": 0.463968})
        self.assertEqual(terms[1]["term"], "title:alpha")
        weights = [term["weight"] for term in terms]
        self.assertEqual(weights, sorted(weights, reverse=True))
        for term in terms:
            self.assertIn(term["term"].split(":", 1)[0], ("genre", "title"))

    def test_exclude_movie_ids_string(self):
        block = self.content(top_n=3, exclude_movie_ids="6")["recommendation"]
        self.assertEqual(block["metrics"]["candidate_count"], 2)
        self.assertEqual([item["movie_id"] for item in block["items"]], ["7", "8"])
        self.assertEqual(block["params"]["exclude_movie_ids"], ["6"])

    def test_exclude_movie_ids_list_and_dedupe(self):
        block = self.content(top_n=3,
                             exclude_movie_ids=[7, "6", 7])["recommendation"]
        self.assertEqual(block["metrics"]["candidate_count"], 1)
        self.assertEqual([item["movie_id"] for item in block["items"]], ["8"])
        self.assertEqual(block["params"]["exclude_movie_ids"], ["6", "7"])

    def test_shared_terms_evidence(self):
        evidence = self.content(top_n=3)["recommendation"]["items"][0]["evidence"]
        self.assertEqual(evidence["shared_terms"], [
            {"term": "title:action", "user_weight": 0.115992,
             "item_weight": 0.693147},
            {"term": "genre:A", "user_weight": 0.120353, "item_weight": 0.287682},
        ])

    def test_source_movies_evidence(self):
        evidence = self.content(top_n=3)["recommendation"]["items"][0]["evidence"]
        self.assertEqual(evidence["source_movies"], [
            {"movie_id": "1", "rating": 5, "contribution": 0.097632},
            {"movie_id": "5", "rating": 5, "contribution": 0.01267},
            {"movie_id": "2", "rating": 4, "contribution": 0.01267},
        ])

    def test_paths_evidence(self):
        evidence = self.content(top_n=3)["recommendation"]["items"][0]["evidence"]
        paths = evidence["paths"]
        self.assertEqual([path["path_id"] for path in paths],
                         ["content:6:1:A", "content:6:5:A", "content:6:2:A"])
        self.assertEqual({path["path_type"] for path in paths}, {"content_genre"})
        first = paths[0]
        self.assertEqual([node["node_id"] for node in first["nodes"]],
                         ["u:5", "m:1", "g:A", "m:6"])
        self.assertEqual([node["entity_type"] for node in first["nodes"]],
                         ["user", "movie", "genre", "movie"])
        self.assertEqual([edge["type"] for edge in first["edges"]],
                         ["rated", "belongs", "belongs"])
        self.assertEqual(first["edges"][0]["weight"], 2)
        self.assertEqual(first["edges"][0]["rating"], 5)
        self.assertEqual(first["edges"][1]["weight"], 0.5)   # m:1 属于两个类型
        self.assertEqual(first["edges"][2]["weight"], 1)     # m:6 只属于一个类型
        self.assertFalse(first["edges"][0]["derived"])
        self.assertEqual(first["contribution"], 0.195265)
        self.assertIn("A", first["note"])

    def test_evaluation_metrics(self):
        block = self.content(top_n=3)["recommendation"]
        evaluation = block["evaluation"]
        self.assertEqual(evaluation["events"], 2)
        self.assertEqual(evaluation["excluded_events"], 0)
        self.assertEqual(evaluation["recall_at_k"], 1.0)
        self.assertEqual(evaluation["ndcg_at_k"], 0.9197)
        self.assertEqual(evaluation["mrr_at_k"], 1.0)
        # 独立复算：事件 m:6、m:8；推荐顺序 m:6(1)、m:7(2)、m:8(3)
        events = {6, 8}
        ranks = [rank for rank, item in enumerate(block["items"], start=1)
                 if int(item["movie_id"]) in events]
        dcg = sum(1.0 / math.log2(rank + 1) for rank in ranks)
        ideal = sum(1.0 / math.log2(position + 1)
                    for position in range(1, min(len(events), 3) + 1))
        self.assertEqual(round(dcg / ideal, 4), evaluation["ndcg_at_k"])
        self.assertEqual(round(len(ranks) / float(len(events)), 4),
                         evaluation["recall_at_k"])
        self.assertEqual(round(1.0 / ranks[0], 4), evaluation["mrr_at_k"])

    def test_evaluation_excluded_events(self):
        block = self.content(top_n=3,
                             exclude_movie_ids="8")["recommendation"]
        self.assertEqual([item["movie_id"] for item in block["items"]], ["6", "7"])
        evaluation = block["evaluation"]
        self.assertEqual(evaluation["events"], 1)
        self.assertEqual(evaluation["excluded_events"], 1)
        self.assertEqual(evaluation["recall_at_k"], 1.0)
        self.assertEqual(evaluation["ndcg_at_k"], 1.0)
        self.assertEqual(evaluation["mrr_at_k"], 1.0)

    def test_none_uses_defaults(self):
        block = self.content(top_n=None)["recommendation"]
        self.assertEqual(block["params"]["top_n"], 10)
        self.assertEqual(block["recommended_count"], 3)
        cf = self.cf(top_n=2, neighbor_k=None, min_common=2)["recommendation"]
        self.assertEqual(cf["params"]["neighbor_k"], 30)

    def test_result_directory_and_index(self):
        before = len(ki.read_index(self.root)["results"])
        result = self.content(top_n=3)
        self.assertEqual(len(ki.read_index(self.root)["results"]), before + 1)
        entry = ki.find_result(self.root, result["result_id"])
        self.assertIsNotNone(entry)
        self.assertEqual(entry["task_type"], "recommendation")
        self.assertEqual(entry["algorithm"], "content_tfidf")
        self.assertEqual(entry["algorithm_version"], "content-tfidf-v1")
        self.assertEqual(entry["kg_version"], kg_fixtures.KG_VERSION)
        self.assertEqual(entry["data_version"], kg_fixtures.DATA_VERSION)
        self.assertEqual(entry["params_hash"],
                         result["recommendation"]["params_hash"])
        self.assertEqual(entry["status"], "succeeded")
        self.assertTrue(entry["created_at"].endswith("Z"))

        base = spec.result_dir(self.root, result["result_id"])
        for name in (spec.RESULT_JSON, spec.ARTIFACTS_JSON, spec.RANKING_CSV):
            self.assertTrue(os.path.isfile(os.path.join(base, name)), name)
        roles = {artifact["role"] for artifact in result["artifacts"]}
        self.assertEqual(roles, {"ranking", "result"})
        for artifact in result["artifacts"]:
            self.assertTrue(artifact["id"].startswith(result["result_id"] + ":"))
            self.assertEqual(artifact["size"],
                             os.path.getsize(os.path.join(base, artifact["path"])))

        with io.open(os.path.join(base, spec.RANKING_CSV), "r",
                     encoding="utf-8") as handle:
            rows = list(csv.reader(handle))
        self.assertEqual(rows[0], ["rank", "movie_id", "title", "score"])
        self.assertEqual([row[1] for row in rows[1:]], ["6", "7", "8"])
        self.assertEqual(rows[1][3], "0.052030")

        with io.open(os.path.join(base, spec.RESULT_JSON), "r",
                     encoding="utf-8") as handle:
            payload = json.load(handle)
        self.assertEqual(payload["task_type"], "recommendation")
        self.assertEqual(payload["recommendation"]["result_id"],
                         result["result_id"])

    def test_params_hash(self):
        block = self.content(top_n=3)["recommendation"]
        expected = ids.params_hash(block["kg_version"], spec.PROJECTION_UM,
                                   "content_tfidf", "content-tfidf-v1",
                                   block["params"])
        self.assertEqual(block["params_hash"], expected)
        self.assertEqual(block["params_hash"], "b26938f981e3")
        self.assertEqual(len(block["params_hash"]), 12)
        other = self.content(top_n=2)["recommendation"]
        self.assertNotEqual(other["params_hash"], block["params_hash"])

    def test_api_dispatch(self):
        """`kg.api.run_analysis` 按工具名分发到本模块的两个函数（签名与 kwargs 对齐）。"""
        content = api.run_analysis("recommend_content_tfidf", self.root,
                                   user_id=5, top_n=2)
        self.assertEqual(content["recommendation"]["algorithm"], "content_tfidf")
        self.assertEqual(content["recommendation"]["recommended_count"], 2)
        cf = api.run_analysis("recommend_user_cf", self.root, user_id=5,
                              top_n=2, min_common=2)
        self.assertEqual(cf["recommendation"]["algorithm"], "user_cf")
        self.assertEqual(cf["recommendation"]["recommended_count"], 2)

    def test_resource_fields(self):
        resource = self.content(top_n=3)["recommendation"]["resource"]
        self.assertGreaterEqual(resource["run_seconds"], 0.0)
        self.assertIsInstance(resource["resource_note"], str)
        self.assertTrue(resource["resource_note"])
        if resource["peak_memory_mb"] is not None:
            self.assertGreater(resource["peak_memory_mb"], 0.0)

    def test_user_not_found(self):
        with self.assertRaises(KGError) as caught:
            self.content(user_id=999)
        self.assertEqual(caught.exception.code, "USER_NOT_FOUND")
        self.assertEqual(caught.exception.details["user_id"], "999")
        self.assertTrue(caught.exception.suggested_action)

    def test_user_not_in_graph(self):
        with self.assertRaises(KGError) as caught:
            self.content(user_id=7)
        self.assertEqual(caught.exception.code, "USER_NOT_IN_GRAPH")
        self.assertEqual(caught.exception.details["user_id"], "7")
        self.assertEqual(caught.exception.details["kg_version"],
                         kg_fixtures.KG_VERSION)

    def test_history_insufficient(self):
        with self.assertRaises(KGError) as caught:
            self.content(user_id=1)
        error = caught.exception
        self.assertEqual(error.code, "USER_HISTORY_INSUFFICIENT")
        self.assertEqual(error.details["metric"], "high_rating_count")
        self.assertEqual(error.details["required"], 5)
        self.assertEqual(error.details["actual"], 2)
        self.assertTrue(error.suggested_action)

    def test_no_valid_connection(self):
        # u:6 的候选只有 m:3、m:4、m:5，把它们全部排除后候选集为空。
        with self.assertRaises(KGError) as caught:
            self.content(user_id=6, exclude_movie_ids="3,4,5")
        error = caught.exception
        self.assertEqual(error.code, "NO_VALID_CONNECTION")
        self.assertEqual(error.details["candidate_count"], 0)
        self.assertEqual(error.details["neighbor_count"], 0)
        self.assertTrue(error.suggested_action)


class UserCfTest(_RecommendRepoTest):
    """协同过滤：偏置、相似度、邻居、预测、证据与两条错误路径。"""

    def test_neighbors_by_absolute_similarity(self):
        block = self.cf(top_n=3, min_common=2)["recommendation"]
        self.assertEqual(block["neighbors"], [
            {"user_id": "6", "similarity": 0.984621, "common_items": 2},
            {"user_id": "1", "similarity": 0.98301, "common_items": 2},
            {"user_id": "4", "similarity": -0.802762, "common_items": 2},
            {"user_id": "3", "similarity": -0.108654, "common_items": 2},
            {"user_id": "2", "similarity": 0.025815, "common_items": 2},
        ])
        self.assertLessEqual(len(block["neighbors"]), 20)

    def test_predictions_and_tie_order(self):
        block = self.cf(top_n=3, min_common=2)["recommendation"]
        items = block["items"]
        self.assertEqual([item["movie_id"] for item in items], ["6", "7", "8"])
        # m:6 的原始预测超过 5，截断到上界；m:7 与 m:8 同分，按编号升序
        self.assertEqual([item["predicted_rating"] for item in items],
                         [5.0, 4.066667, 4.066667])
        self.assertEqual([item["score"] for item in items],
                         [5.0, 4.066667, 4.066667])
        self.assertEqual([item["baseline"] for item in items],
                         [4.447138, 4.356229, 4.356229])
        for item in items:
            self.assertEqual(item["score_type"], "predicted_rating")
            self.assertEqual(item["score"], item["predicted_rating"])
            self.assertEqual(item["neighbor_contribution"],
                             round(item["predicted_rating"] - item["baseline"], 6))
        # 同分（m:7 与 m:8）按编号升序
        self.assertLess(items[1]["movie_id"], items[2]["movie_id"])
        again = self.cf(top_n=3, min_common=2)["recommendation"]
        self.assertEqual([item["movie_id"] for item in again["items"]],
                         ["6", "7", "8"])

    def test_metrics(self):
        metrics = self.cf(top_n=3, min_common=2)["recommendation"]["metrics"]
        self.assertEqual(metrics["candidate_count"], 3)
        self.assertEqual(metrics["mean_score"], 4.377778)
        self.assertEqual(metrics["clipped_count"], 1)
        self.assertIsInstance(metrics["clipped_count"], int)
        self.assertEqual(metrics["genre_entropy"], 0.0)
        self.assertEqual(metrics["novelty_bits"], 4.1699)

    def test_evidence_neighbors_and_paths(self):
        items = self.cf(top_n=3, min_common=2)["recommendation"]["items"]
        first = items[0]["evidence"]      # 候选 m:6
        self.assertEqual(first["neighbors"],
                         [{"user_id": "6", "similarity": 0.984621, "rating": 5}])
        self.assertEqual(first["common_items"], 2)
        self.assertEqual([path["path_id"] for path in first["paths"]],
                         ["user_cf:6:6:1"])
        path = first["paths"][0]
        self.assertEqual(path["path_type"], "user_cf")
        self.assertEqual([node["node_id"] for node in path["nodes"]],
                         ["u:5", "m:1", "u:6", "m:6"])
        self.assertEqual([edge["type"] for edge in path["edges"]],
                         ["rated", "rated", "rated"])
        self.assertEqual([edge["rating"] for edge in path["edges"]], [5, 5, 5])
        self.assertEqual(path["contribution"], 0.610001)

        third = items[2]["evidence"]      # 候选 m:8
        self.assertEqual([path["path_id"] for path in third["paths"]],
                         ["user_cf:8:6:1"])
        self.assertEqual([edge["rating"] for edge in third["paths"][0]["edges"]],
                         [5, 5, 4])
        self.assertEqual(third["paths"][0]["contribution"], 0.285109)

    def test_evaluation_metrics(self):
        block = self.cf(top_n=3, min_common=2)["recommendation"]
        evaluation = block["evaluation"]
        self.assertEqual(evaluation["events"], 2)
        self.assertEqual(evaluation["excluded_events"], 0)
        self.assertEqual(evaluation["recall_at_k"], 1.0)
        self.assertEqual(evaluation["ndcg_at_k"], 0.9197)
        self.assertEqual(evaluation["mrr_at_k"], 1.0)
        events = {6, 8}
        ranks = [rank for rank, item in enumerate(block["items"], start=1)
                 if int(item["movie_id"]) in events]
        self.assertEqual(ranks, [1, 3])
        dcg = sum(1.0 / math.log2(rank + 1) for rank in ranks)
        ideal = sum(1.0 / math.log2(position + 1)
                    for position in range(1, min(len(events), 3) + 1))
        self.assertEqual(round(dcg / ideal, 4), evaluation["ndcg_at_k"])

    def test_exclude_movie_ids(self):
        block = self.cf(top_n=3, min_common=2,
                        exclude_movie_ids="7")["recommendation"]
        self.assertEqual(block["metrics"]["candidate_count"], 2)
        self.assertEqual([item["movie_id"] for item in block["items"]], ["6", "8"])
        self.assertEqual(block["params"]["exclude_movie_ids"], ["7"])

    def test_params_and_result_directory(self):
        result = self.cf(top_n=3, min_common=2)
        block = result["recommendation"]
        self.assertEqual(block["algorithm"], "user_cf")
        self.assertEqual(block["algorithm_version"], "user-cf-v1")
        self.assertEqual(block["projection_version"], "proj-um-v1")
        self.assertEqual(block["params"], {
            "top_n": 3, "neighbor_k": 30, "min_common": 2,
            "exclude_movie_ids": [], "kg_version": kg_fixtures.KG_VERSION,
        })
        self.assertEqual(block["params_hash"],
                         ids.params_hash(kg_fixtures.KG_VERSION,
                                         spec.PROJECTION_UM, "user_cf",
                                         "user-cf-v1", block["params"]))
        entry = ki.find_result(self.root, result["result_id"])
        self.assertEqual(entry["algorithm"], "user_cf")
        self.assertEqual(entry["algorithm_version"], "user-cf-v1")
        base = spec.result_dir(self.root, result["result_id"])
        with io.open(os.path.join(base, spec.RANKING_CSV), "r",
                     encoding="utf-8") as handle:
            rows = list(csv.reader(handle))
        self.assertEqual(rows[0], ["rank", "movie_id", "title", "score"])
        self.assertEqual(rows[1][3], "5.000000")

    def test_neighbor_insufficient(self):
        with self.assertRaises(KGError) as caught:
            self.cf(top_n=3, min_common=5)
        error = caught.exception
        self.assertEqual(error.code, "NO_VALID_CONNECTION")
        self.assertEqual(error.details["candidate_count"], 3)
        self.assertEqual(error.details["neighbor_count"], 0)
        self.assertTrue(error.suggested_action)

    def test_history_insufficient(self):
        with self.assertRaises(KGError) as caught:
            self.cf(user_id=1)
        error = caught.exception
        self.assertEqual(error.code, "USER_HISTORY_INSUFFICIENT")
        self.assertEqual(error.details["metric"], "rating_count")
        self.assertEqual(error.details["required"], 5)
        self.assertEqual(error.details["actual"], 2)

    def test_user_not_found(self):
        with self.assertRaises(KGError) as caught:
            self.cf(user_id=999)
        self.assertEqual(caught.exception.code, "USER_NOT_FOUND")
        self.assertEqual(caught.exception.details["user_id"], "999")

    def test_user_not_in_graph(self):
        with self.assertRaises(KGError) as caught:
            self.cf(user_id=7)
        self.assertEqual(caught.exception.code, "USER_NOT_IN_GRAPH")
        self.assertEqual(caught.exception.details["kg_version"],
                         kg_fixtures.KG_VERSION)


class EvaluationWithoutTableTest(_RecommendRepoTest):
    """本机没有发布区评分表时，评价如实报 0 事件、三项指标 null，不臆造。"""

    WITH_VALIDATION = False

    def test_content_evaluation_without_table(self):
        block = self.content(top_n=3)["recommendation"]
        evaluation = block["evaluation"]
        self.assertEqual(evaluation["events"], 0)
        self.assertEqual(evaluation["excluded_events"], 0)
        self.assertIsNone(evaluation["recall_at_k"])
        self.assertIsNone(evaluation["ndcg_at_k"])
        self.assertIsNone(evaluation["mrr_at_k"])
        self.assertIn("不可用", evaluation["note"])
        self.assertIn("事件数量按 0", evaluation["note"])
        self.assertEqual(block["recommended_count"], 3)

    def test_cf_evaluation_without_table(self):
        evaluation = self.cf(top_n=3, min_common=2)["recommendation"]["evaluation"]
        self.assertEqual(evaluation["events"], 0)
        self.assertIsNone(evaluation["recall_at_k"])
        self.assertIsNone(evaluation["ndcg_at_k"])
        self.assertIsNone(evaluation["mrr_at_k"])


class ParamValidationTest(_RecommendRepoTest):
    """参数越界按契约 §7 报 USAGE，并带 param 与取值范围。"""

    def _assert_usage(self, func, param, values, **kwargs):
        with self.assertRaises(KGError) as caught:
            func(**kwargs)
        error = caught.exception
        self.assertEqual(error.code, "USAGE")
        self.assertEqual(error.details["param"], param)
        self.assertEqual(error.details["values"], list(values))
        self.assertTrue(error.suggested_action)

    def test_top_n_range(self):
        self._assert_usage(self.content, "top_n", (1, 50), top_n=0)
        self._assert_usage(self.content, "top_n", (1, 50), top_n=51)
        self._assert_usage(self.cf, "top_n", (1, 50), top_n=0)

    def test_neighbor_k_range(self):
        self._assert_usage(self.cf, "neighbor_k", (5, 200), neighbor_k=4)
        self._assert_usage(self.cf, "neighbor_k", (5, 200), neighbor_k=201)

    def test_min_common_range(self):
        self._assert_usage(self.cf, "min_common", (1, 50), min_common=0)
        self._assert_usage(self.cf, "min_common", (1, 50), min_common=51)

    def test_exclude_limit(self):
        too_many = ",".join(str(value) for value in range(1, 202))
        self._assert_usage(self.content, "exclude_movie_ids", (200,),
                           exclude_movie_ids=too_many)

    def test_user_id_shape(self):
        self._assert_usage(self.content, "user_id", (), user_id="abc")


class MetricsFormulaTest(unittest.TestCase):
    """§9 两个指标的公式：类型熵按 18 个类型归一，新颖度按训练期热度取负 log2。"""

    @unittest.skipUnless(HAVE_KG, SKIP_REASON)
    def test_genre_entropy(self):
        items = [{"genres": ["A", "B"]}, {"genres": ["A"]}]
        # 计数 A=2、B=1：H = -(2/3·ln(2/3) + 1/3·ln(1/3)) = 0.636514
        # 归一化：H / ln(18) = 0.636514 / 2.890372 = 0.220218
        self.assertEqual(recommend._genre_entropy(items), 0.2202)
        self.assertEqual(recommend._genre_entropy([{"genres": ["A"]}]), 0.0)

    @unittest.skipUnless(HAVE_KG, SKIP_REASON)
    def test_novelty_bits(self):
        items = [{"movie_id": "1"}, {"movie_id": "2"}]
        # 热度 2/8 与 4/8：均值 = (2 + 1) / 2 = 1.5 bit
        self.assertEqual(recommend._novelty_bits(items, {1: 2, 2: 4}, 8), 1.5)


class ContentTokenizerTest(unittest.TestCase):
    """`content_tokenizer_v1` 的固定输入 → 固定输出（契约点名的版本化常量）。"""

    @unittest.skipUnless(HAVE_KG, SKIP_REASON)
    def test_constant_shape(self):
        rules = recommend.content_tokenizer_v1
        self.assertEqual(rules["version"], spec.ALGORITHM_VERSION["content_tfidf"])
        self.assertEqual(rules["namespace"], {"genre": "genre:", "title": "title:"})
        self.assertEqual(rules["order"], ("genre", "title"))
        self.assertIn("the", rules["stopwords"])

    @unittest.skipUnless(HAVE_KG, SKIP_REASON)
    def test_title_tokens(self):
        self.assertEqual(
            recommend._title_tokens(
                "Star Wars: Episode VI - Return of the Jedi (1983)"),
            ["star", "wars", "episode", "vi", "return", "jedi"])
        self.assertEqual(recommend._title_tokens("The Matrix (1999)"), ["matrix"])
        self.assertEqual(recommend._title_tokens("Spider-Man (2002)"),
                         ["spider", "man"])
        # 重音字母是词的一部分，不能被当标点切开
        self.assertEqual(recommend._title_tokens("Léon / Amélie (1994)"),
                         ["léon", "amélie"])

    @unittest.skipUnless(HAVE_KG, SKIP_REASON)
    def test_document_tokens_use_prefixes(self):
        movie = {"title": "Alpha Action (1995)", "genres": ["A", "B"]}
        self.assertEqual(recommend._document_tokens(movie),
                         ["genre:A", "genre:B", "title:alpha", "title:action"])
