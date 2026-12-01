# -*- coding: utf-8 -*-
"""tests/test_kg_query.py —— 图谱查询两项（`kg.query.evidence` / `kg.query.subgraph`）。

覆盖（对应契约 §4.10、§4.11 与 §7 的错误码）：

  * 证据：三类实体的属性、双向邻边（`in` / `out`）、`limit` **按方向各取**、用户的派生
    属性（群体与坐标）与 `evidence_type` 的两条分支；
  * 证据的四条错误：`USER_NOT_FOUND`、`MOVIE_NOT_FOUND`、`GENRE_NOT_FOUND`（带
    `available_genres`）、`USER_NOT_IN_GRAPH`（另有 `MOVIE_NOT_IN_GRAPH`）；
  * 子图：有中心（1 跳与 2 跳）、无中心（按加权度降序、同分按 `node_id` 升序）、
    `node_types` 限定、`min_rating` 过滤、`node_limit` 截断（`truncated=true` 且中心保留）；
  * 子图的 `USAGE`（中心参数只给一个、`node_types` / `depth` / `node_limit` 越界）与
    `NO_VALID_CONNECTION`（候选节点为空）；
  * 两项都只读：不分配 `result_id`、不写 `var/kg/results/`、不登记索引。

夹具是 `tests/kg_fixtures.py`（4 用户 5 电影 3 类型）。需要"存在但训练期无评分"的实体时，
用例只往**临时目录**里补节点行；需要截断时补一小片电影—类型—用户子图。仓库里的
`var/` 与夹具文件都不动。

缺依赖时跳过（系统解释器没有 numpy / scipy）：
    PYTHONPATH=hadoop .venv/bin/python -m unittest hadoop.tests.test_kg_query -v
"""

import io
import json
import os
import shutil
import sys
import tempfile
import unittest

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
for _p in (os.path.join(_REPO_ROOT, "hadoop"), os.path.join(_REPO_ROOT, "hadoop", "tests")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

try:
    import kg_fixtures
    from kg import ki, query, spec, store
    HAVE_KG = True
    _IMPORT_ERROR = ""
except Exception as exc:                      # noqa: BLE001
    HAVE_KG = False
    _IMPORT_ERROR = str(exc)

SKIP_REASON = ("缺少知识图谱查询依赖（numpy / scipy）："
               "PYTHONPATH=hadoop .venv/bin/python -m unittest hadoop.tests.test_kg_query"
               "；导入错误：%s" % _IMPORT_ERROR)

#: 证据行的字段（契约 §4.10）。少一个下游就没法回溯。
EVIDENCE_EDGE_KEYS = ("type", "direction", "source_node", "target_node", "weight",
                      "rating", "ts", "is_high", "in_projection", "source", "kg_version")
#: 实体对象的字段（契约 §4.10）。
EVIDENCE_ENTITY_KEYS = ("entity_type", "entity_id", "node_id", "attributes", "source",
                        "train_cutoff", "kg_version", "evidence_type")
#: 子图板块的字段（契约 §4.11）。
SUBGRAPH_KEYS = ("kg_version", "data_version", "view", "center", "nodes", "edges",
                 "stats", "params", "source_note")


def _ids(block):
    return [node["node_id"] for node in block["nodes"]]


def _rated(block):
    return [edge for edge in block["edges"] if edge["type"] == "rated"]


def _belongs(block):
    return [edge for edge in block["edges"] if edge["type"] == "belongs"]


class _GraphCase(unittest.TestCase):
    """每个用例一份临时图谱；临时目录在用例结束时删掉。"""

    def setUp(self):
        self._tmp = tempfile.mkdtemp(prefix="kg-query-")
        self.repo = kg_fixtures.build(self._tmp)
        self.root = self.repo["repo_root"]
        self.version = self.repo["kg_version"]

    def tearDown(self):
        shutil.rmtree(self._tmp, ignore_errors=True)

    # ---- 只动临时目录的造数小工具 ----

    def _kg_file(self, relpath):
        return os.path.join(spec.kg_dir(self.root, self.version), relpath)

    def _append_jsonl(self, relpath, rows):
        with io.open(self._kg_file(relpath), "a", encoding="utf-8", newline="\n") as handle:
            for row in rows:
                handle.write(json.dumps(row, ensure_ascii=False) + "\n")

    def _append_tsv(self, relpath, columns, rows):
        with io.open(self._kg_file(relpath), "a", encoding="utf-8", newline="\n") as handle:
            for row in rows:
                handle.write("\t".join(str(row[name]) for name in columns) + "\n")

    def _clear(self, relpath):
        with io.open(self._kg_file(relpath), "w", encoding="utf-8"):
            pass

    def add_user_without_ratings(self, user_id):
        """补一位"在 users.dat 里、训练期没有评分"的用户：节点有、评分边为 0。"""
        self._append_jsonl(spec.NODE_FILES["user"], [{
            "node_id": spec.node_id("user", user_id), "user_id": user_id,
            "gender": "M", "age": 30, "occupation": 1, "zip": "50005",
            "train_rating_count": 0, "train_high_count": 0, "train_avg_rating": 0.0,
            "last_active_ts": 0, "recency_days": 0,
            "source": "users.dat:%d" % user_id,
            "train_cutoff": spec.T1_ISO, "kg_version": self.version,
        }])

    def add_movie_without_ratings(self, movie_id):
        """补一部"在 movies.dat 里、训练期没有评分"的电影。"""
        self._append_jsonl(spec.NODE_FILES["movie"], [{
            "node_id": spec.node_id("movie", movie_id), "movie_id": movie_id,
            "title": "Ghost Movie (%d)" % movie_id, "genres": ["A"],
            "train_rating_count": 0, "train_high_count": 0, "train_avg_rating": 0.0,
            "first_ts": 0, "last_ts": 0,
            "source": "movies.dat:%d" % movie_id,
            "train_cutoff": spec.T1_ISO, "kg_version": self.version,
        }])

    def grow_for_truncation(self):
        """补 12 部电影 + 一个类型 Z + 一位全打 5 分的用户 9。

        中心取 `m:113` 时 2 跳能到 14 个节点，`node_limit=10` 必然截断；而 `m:113` 的加权度
        与其余 11 部电影相同（按 `node_id` 升序会排在后面），因此只有"先保留中心"才会留下它。
        """
        movies = [102 + index for index in range(12)]
        self._append_jsonl(spec.NODE_FILES["movie"], [
            {"node_id": spec.node_id("movie", movie_id), "movie_id": movie_id,
             "title": "Extra %d" % movie_id, "genres": ["Z"],
             "train_rating_count": 1, "train_high_count": 1, "train_avg_rating": 5.0,
             "first_ts": 978400000, "last_ts": 978400000,
             "source": "movies.dat:%d" % movie_id,
             "train_cutoff": spec.T1_ISO, "kg_version": self.version}
            for movie_id in movies])
        self._append_jsonl(spec.NODE_FILES["genre"], [{
            "node_id": spec.node_id("genre", "Z"), "genre": "Z",
            "train_movie_count": len(movies), "train_high_weight_share": 0.1,
            "source": "movies.dat", "train_cutoff": spec.T1_ISO, "kg_version": self.version}])
        self._append_jsonl(spec.NODE_FILES["user"], [{
            "node_id": spec.node_id("user", 9), "user_id": 9,
            "gender": "M", "age": 30, "occupation": 1, "zip": "90009",
            "train_rating_count": len(movies), "train_high_count": len(movies),
            "train_avg_rating": 5.0, "last_active_ts": 978400000, "recency_days": 0,
            "source": "users.dat:9", "train_cutoff": spec.T1_ISO, "kg_version": self.version}])
        self._append_tsv(spec.EDGE_FILES["rated"], store.RATED_COLUMNS, [
            {"src": spec.node_id("user", 9), "dst": spec.node_id("movie", movie_id),
             "rating": 5, "ts": 978400000, "weight": 2, "is_high": 1,
             "source": "ratings.dat:%d" % (100 + movie_id),
             "train_cutoff": spec.T1_ISO, "kg_version": self.version}
            for movie_id in movies])
        self._append_tsv(spec.EDGE_FILES["belongs"], store.BELONGS_COLUMNS, [
            {"src": spec.node_id("movie", movie_id), "dst": spec.node_id("genre", "Z"),
             "weight": 1, "genre_index": 0, "source": "movies.dat:%d" % movie_id,
             "train_cutoff": spec.T1_ISO, "kg_version": self.version}
            for movie_id in movies])

    def write_published_users(self, user_ids):
        """在临时根下落一份发布缓存 `users.dat`（构图取数用的那份）。"""
        folder = os.path.join(self.root, query.DATA_CACHE_REL, kg_fixtures.DATA_VERSION)
        if not os.path.isdir(folder):
            os.makedirs(folder)
        path = os.path.join(folder, "users.dat")
        with io.open(path, "w", encoding="iso-8859-1", newline="\n") as handle:
            for user_id in user_ids:
                handle.write("%d::M::30::12::12345\n" % user_id)

    # ---- 只读断言：两项都不该留下结果目录或索引登记 ----

    def assert_read_only(self):
        self.assertFalse(os.path.exists(os.path.join(self.root, "var", "kg", "results")),
                         "查询工具不该写结果目录")
        self.assertEqual(ki.read_index(self.root).get("results"), [],
                         "查询工具不该登记索引")


@unittest.skipUnless(HAVE_KG, SKIP_REASON)
class EvidenceShapeTest(_GraphCase):
    """证据的形状：实体属性、双向邻边、用户派生属性。"""

    def test_user_evidence_has_out_edges_and_derived(self):
        block = query.evidence(self.root, "user", 1)["kg_evidence"]
        entity = block["entity"]
        self.assertEqual(set(block), {"entity", "edges", "derived"})
        for key in EVIDENCE_ENTITY_KEYS:
            self.assertIn(key, entity)
        self.assertEqual(entity["entity_type"], "user")
        self.assertEqual(entity["entity_id"], "1")
        self.assertEqual(entity["node_id"], "u:1")
        self.assertEqual(entity["source"], "users.dat:1")
        self.assertEqual(entity["train_cutoff"], spec.T1_ISO)
        self.assertEqual(entity["kg_version"], self.version)
        self.assertEqual(entity["attributes"]["gender"], "M")
        self.assertEqual(entity["attributes"]["train_rating_count"], 2)
        self.assertEqual(entity["attributes"]["train_avg_rating"], 4.5)

        # 用户只有出边：u:1 → m:1(5)、u:1 → m:2(4)。
        self.assertEqual(len(block["edges"]), 2)
        self.assertTrue(all(edge["direction"] == "out" for edge in block["edges"]))
        self.assertEqual({edge["target_node"] for edge in block["edges"]}, {"m:1", "m:2"})
        for edge in block["edges"]:
            for key in EVIDENCE_EDGE_KEYS:
                self.assertIn(key, edge)
            self.assertEqual(edge["type"], "rated")
            self.assertIsInstance(edge["is_high"], bool)
            self.assertTrue(edge["in_projection"])

        # 群体与坐标都有 → `mixed`，两个对象都给出。
        self.assertEqual(entity["evidence_type"], "mixed")
        self.assertEqual(block["derived"]["clusters"], {
            "model_id": "ml-test-cluster", "algorithm": "kmeans",
            "cluster_id": 1, "label": "群体1", "k": 2})
        self.assertEqual(block["derived"]["coords"], {
            "model_id": "ml-test-reduce", "algorithm": "pca",
            "n_components": 2, "values": [0.5, -0.5]})

    def test_movie_evidence_has_both_directions(self):
        block = query.evidence(self.root, "movie", 1)["kg_evidence"]
        entity = block["entity"]
        self.assertEqual(entity["entity_type"], "movie")
        self.assertEqual(entity["node_id"], "m:1")
        self.assertEqual(entity["attributes"]["title"], "Alpha Action (1995)")
        self.assertEqual(entity["attributes"]["genres"], ["A", "B"])
        self.assertEqual(entity["evidence_type"], "raw_fact")
        self.assertIsNone(block["derived"])

        incoming = [edge for edge in block["edges"] if edge["direction"] == "in"]
        outgoing = [edge for edge in block["edges"] if edge["direction"] == "out"]
        self.assertEqual({edge["source_node"] for edge in incoming}, {"u:1", "u:2"})
        self.assertEqual({edge["target_node"] for edge in outgoing}, {"g:A", "g:B"})
        self.assertEqual(len(incoming), 2)
        self.assertEqual(len(outgoing), 2)
        # 类型边没有评分与时间：三列取 null。
        for edge in outgoing:
            self.assertEqual(edge["type"], "belongs")
            self.assertIsNone(edge["rating"])
            self.assertIsNone(edge["ts"])
            self.assertIsNone(edge["is_high"])
            self.assertTrue(edge["in_projection"])

    def test_genre_evidence_only_has_incoming_edges(self):
        block = query.evidence(self.root, "genre", "A")["kg_evidence"]
        entity = block["entity"]
        self.assertEqual(entity["entity_type"], "genre")
        self.assertEqual(entity["node_id"], "g:A")
        self.assertEqual(entity["attributes"]["name"], "A")
        self.assertEqual(entity["attributes"]["train_movie_count"], 3)
        self.assertEqual(entity["evidence_type"], "raw_fact")
        self.assertIsNone(block["derived"])
        self.assertEqual(len(block["edges"]), 3)
        self.assertTrue(all(edge["direction"] == "in" for edge in block["edges"]))
        self.assertEqual({edge["source_node"] for edge in block["edges"]},
                         {"m:1", "m:2", "m:5"})

    def test_partial_derived_marks_derived(self):
        """只有一半派生属性（群体或坐标）时取 `derived`，不冒充 `mixed`。"""
        os.remove(os.path.join(spec.kg_dir(self.root, self.version), spec.DERIVED_COORDS))
        block = query.evidence(self.root, "user", 2)["kg_evidence"]
        self.assertEqual(block["entity"]["evidence_type"], "derived")
        self.assertIsNotNone(block["derived"]["clusters"])
        self.assertIsNone(block["derived"]["coords"])


@unittest.skipUnless(HAVE_KG, SKIP_REASON)
class EvidenceBoundaryTest(_GraphCase):
    """证据的 `limit`、四条错误码与只读性质。"""

    def test_limit_applies_per_direction(self):
        # 电影 1 有 2 条入边与 2 条出边：`limit=1` 每个方向各取 1 条，共 2 条。
        block = query.evidence(self.root, "movie", 1, limit=1)["kg_evidence"]
        self.assertEqual(len(block["edges"]), 2)
        self.assertEqual(len([e for e in block["edges"] if e["direction"] == "in"]), 1)
        self.assertEqual(len([e for e in block["edges"] if e["direction"] == "out"]), 1)
        # 默认 `limit=10` 时四条全给。
        self.assertEqual(len(query.evidence(self.root, "movie", 1)["kg_evidence"]["edges"]), 4)
        # 用户只有出边：`limit=1` 只留 1 条。
        user_edges = query.evidence(self.root, "user", 1, limit=1)["kg_evidence"]["edges"]
        self.assertEqual(len(user_edges), 1)
        # 类型只有入边：`limit=1` 只留 1 条。
        genre_edges = query.evidence(self.root, "genre", "A", limit=1)["kg_evidence"]["edges"]
        self.assertEqual(len(genre_edges), 1)

    def test_user_not_found(self):
        with self.assertRaises(query.KGError) as caught:
            query.evidence(self.root, "user", 99)
        self.assertEqual(caught.exception.code, "USER_NOT_FOUND")
        self.assertEqual(caught.exception.details["user_id"], "99")
        self.assertTrue(caught.exception.suggested_action)

    def test_movie_not_found(self):
        with self.assertRaises(query.KGError) as caught:
            query.evidence(self.root, "movie", 99)
        self.assertEqual(caught.exception.code, "MOVIE_NOT_FOUND")
        self.assertEqual(caught.exception.details["movie_id"], "99")

    def test_genre_not_found_lists_available(self):
        with self.assertRaises(query.KGError) as caught:
            query.evidence(self.root, "genre", "Zz")
        self.assertEqual(caught.exception.code, "GENRE_NOT_FOUND")
        self.assertEqual(caught.exception.details["genre"], "Zz")
        self.assertEqual(caught.exception.details["available_genres"], ["A", "B", "C"])

    def test_user_not_in_graph(self):
        self.add_user_without_ratings(5)
        with self.assertRaises(query.KGError) as caught:
            query.evidence(self.root, "user", 5)
        self.assertEqual(caught.exception.code, "USER_NOT_IN_GRAPH")
        self.assertEqual(caught.exception.details["user_id"], "5")
        self.assertEqual(caught.exception.details["kg_version"], self.version)

    def test_movie_not_in_graph(self):
        self.add_movie_without_ratings(9)
        with self.assertRaises(query.KGError) as caught:
            query.evidence(self.root, "movie", 9)
        self.assertEqual(caught.exception.code, "MOVIE_NOT_IN_GRAPH")
        self.assertEqual(caught.exception.details["movie_id"], "9")

    def test_published_table_turns_not_found_into_not_in_graph(self):
        """节点表里没有、但发布缓存里有编号：是"不在图里"，不是"没有记录"。"""
        self.write_published_users([7])
        with self.assertRaises(query.KGError) as caught:
            query.evidence(self.root, "user", 7)
        self.assertEqual(caught.exception.code, "USER_NOT_IN_GRAPH")
        # 缓存里也没有的编号才是 `USER_NOT_FOUND`。
        with self.assertRaises(query.KGError) as caught:
            query.evidence(self.root, "user", 77)
        self.assertEqual(caught.exception.code, "USER_NOT_FOUND")

    def test_usage_errors(self):
        cases = [
            dict(entity_type="actor", entity_id="1"),
            dict(entity_type="user", entity_id=""),
            dict(entity_type="user", entity_id=1, limit=0),
            dict(entity_type="user", entity_id=1, limit=51),
        ]
        for kwargs in cases:
            with self.assertRaises(query.KGError, msg=kwargs) as caught:
                query.evidence(self.root, **kwargs)
            self.assertEqual(caught.exception.code, "USAGE", kwargs)
            self.assertIn("param", caught.exception.details)

    def test_evidence_is_read_only(self):
        block = query.evidence(self.root, "user", 1)["kg_evidence"]
        self.assertNotIn("result_id", block)
        self.assertNotIn("params_hash", block)
        self.assert_read_only()


@unittest.skipUnless(HAVE_KG, SKIP_REASON)
class SubgraphSelectionTest(_GraphCase):
    """子图的取法：有中心 / 无中心、`depth`、`min_rating`、`node_limit` 截断与诱导边。"""

    def test_center_takes_one_hop_and_two_hops(self):
        one = query.subgraph(self.root, center_entity_type="user",
                             center_entity_id=1, depth=1)["kg_subgraph"]
        self.assertEqual(_ids(one), ["u:1", "m:1", "m:2"])
        self.assertEqual(one["center"], {"entity_type": "user", "entity_id": "1",
                                         "node_id": "u:1"})
        self.assertEqual(one["stats"]["depth"], 1)

        two = query.subgraph(self.root, center_entity_type="user",
                             center_entity_id=1, depth=2)["kg_subgraph"]
        self.assertEqual(len(two["nodes"]), 7)
        self.assertEqual(_ids(two)[0], "u:1")
        self.assertEqual(set(_ids(two)),
                         {"u:1", "m:1", "m:2", "u:2", "u:3", "g:A", "g:B"})
        self.assertEqual(two["stats"]["relation_counts"], {"rated": 4, "belongs": 3})

    def test_min_rating_filters_low_edges(self):
        low = query.subgraph(self.root, center_entity_type="user",
                             center_entity_id=1, depth=1, min_rating=1)["kg_subgraph"]
        high = query.subgraph(self.root, center_entity_type="user",
                              center_entity_id=1, depth=1, min_rating=5)["kg_subgraph"]
        self.assertIn("m:2", _ids(low))
        self.assertNotIn("m:2", _ids(high))          # u:1 → m:2 只有 4 分
        self.assertEqual(high["stats"]["min_rating"], 5)
        self.assertLess(high["stats"]["edge_count"], low["stats"]["edge_count"])
        for edge in _rated(high):
            self.assertGreaterEqual(edge["rating"], 5)

    def test_without_center_sorts_by_weighted_degree(self):
        block = query.subgraph(self.root, node_types="movie")["kg_subgraph"]
        # 加权度：m:1=12、m:3=9、m:2=8、m:4=6、m:5=3。
        self.assertEqual(_ids(block), ["m:1", "m:3", "m:2", "m:4", "m:5"])
        self.assertIsNone(block["center"])
        self.assertIsNone(block["params"]["center"])
        self.assertEqual(block["stats"]["entity_counts"],
                         {"user": 0, "movie": 5, "genre": 0})
        self.assertEqual(block["stats"]["edge_count"], 0)     # 电影之间没有边

    def test_without_center_ties_sort_by_node_id(self):
        block = query.subgraph(self.root, node_types="user,movie")["kg_subgraph"]
        # 同为 9 分：m:3 < u:1 < u:2；同为 8 分：m:2 < u:3；同为 6 分：m:4 < u:4。
        self.assertEqual(_ids(block), ["m:1", "m:3", "u:1", "u:2", "m:2", "u:3",
                                       "m:4", "u:4", "m:5"])
        self.assertEqual(block["stats"]["relation_counts"], {"rated": 8, "belongs": 0})
        self.assertEqual(len(_rated(block)), 8)

    def test_truncation_without_center(self):
        block = query.subgraph(self.root, node_limit=10)["kg_subgraph"]
        self.assertTrue(block["stats"]["truncated"])
        self.assertEqual(block["stats"]["node_limit"], 10)
        self.assertEqual(len(block["nodes"]), 10)
        self.assertEqual(_ids(block), ["m:1", "m:3", "u:1", "u:2", "m:2", "u:3",
                                       "m:4", "u:4", "g:A", "m:5"])
        # g:B 与 g:C 被截掉，连带它们的类型边也不进诱导边。
        self.assertNotIn("g:B", _ids(block))
        self.assertNotIn("g:C", _ids(block))
        self.assertEqual(block["stats"]["relation_counts"], {"rated": 8, "belongs": 3})

    def test_truncation_keeps_center(self):
        self.grow_for_truncation()
        block = query.subgraph(self.root, center_entity_type="movie",
                               center_entity_id=113, depth=2,
                               node_limit=10)["kg_subgraph"]
        self.assertTrue(block["stats"]["truncated"])
        self.assertEqual(len(block["nodes"]), 10)
        # 中心加权度只有 6，按 `node_id` 升序本来会被同分的 m:102…m:109 挤掉；
        # 保留中心是截断规则的一部分。
        self.assertEqual(_ids(block)[0], "m:113")
        self.assertIn("u:9", _ids(block))
        self.assertNotIn("m:109", _ids(block))
        self.assertEqual(block["center"]["node_id"], "m:113")

    def test_center_type_not_in_node_types_is_kept(self):
        block = query.subgraph(self.root, center_entity_type="genre",
                               center_entity_id="A", node_types="movie",
                               depth=1)["kg_subgraph"]
        self.assertEqual(_ids(block)[0], "g:A")          # 中心始终保留
        self.assertTrue(all(node["entity_type"] in ("genre", "movie")
                            for node in block["nodes"]))

    def test_block_shape(self):
        block = query.subgraph(self.root)["kg_subgraph"]
        for key in SUBGRAPH_KEYS:
            self.assertIn(key, block)
        self.assertEqual(block["view"], "facts")
        self.assertEqual(block["data_version"], kg_fixtures.DATA_VERSION)
        self.assertEqual(block["source_note"], "仅使用训练期评分与类型关系")
        self.assertEqual(block["kg_version"], self.version)
        for key in ("node_count", "edge_count", "entity_counts", "relation_counts",
                    "truncated", "node_limit", "min_rating", "depth"):
            self.assertIn(key, block["stats"])
        for key in ("center", "node_types", "depth", "node_limit", "min_rating"):
            self.assertIn(key, block["params"])
        for edge in block["edges"]:
            self.assertEqual(edge["edge_id"],
                             "%s:%s:%s" % (edge["type"], edge["source_node"],
                                           edge["target_node"]))

    def test_subgraph_is_read_only(self):
        block = query.subgraph(self.root)["kg_subgraph"]
        self.assertNotIn("result_id", block)
        self.assertNotIn("params_hash", block)
        self.assert_read_only()


@unittest.skipUnless(HAVE_KG, SKIP_REASON)
class SubgraphUsageTest(_GraphCase):
    """子图的参数校验与空图错误。"""

    def test_center_needs_both_params(self):
        for kwargs in (dict(center_entity_type="user"),
                       dict(center_entity_id=1),
                       dict(center_entity_type="user", center_entity_id="")):
            with self.assertRaises(query.KGError, msg=kwargs) as caught:
                query.subgraph(self.root, **kwargs)
            self.assertEqual(caught.exception.code, "USAGE", kwargs)
            self.assertEqual(caught.exception.details["param"], "center_entity_type")

    def test_bad_node_types(self):
        for value in ("actor", "", "user,,actor"):
            with self.assertRaises(query.KGError, msg=value) as caught:
                query.subgraph(self.root, node_types=value)
            self.assertEqual(caught.exception.code, "USAGE", value)
            self.assertEqual(caught.exception.details["param"], "node_types")

    def test_bad_depth_and_limits(self):
        cases = [
            (dict(depth=0), "depth"),
            (dict(depth=3), "depth"),
            (dict(node_limit=9), "node_limit"),
            (dict(node_limit=501), "node_limit"),
            (dict(min_rating=0), "min_rating"),
            (dict(min_rating=6), "min_rating"),
        ]
        for kwargs, param in cases:
            with self.assertRaises(query.KGError, msg=kwargs) as caught:
                query.subgraph(self.root, **kwargs)
            self.assertEqual(caught.exception.code, "USAGE", kwargs)
            self.assertEqual(caught.exception.details["param"], param)

    def test_center_not_found_uses_evidence_rules(self):
        with self.assertRaises(query.KGError) as caught:
            query.subgraph(self.root, center_entity_type="movie", center_entity_id=99)
        self.assertEqual(caught.exception.code, "MOVIE_NOT_FOUND")

    def test_empty_subgraph_raises_no_valid_connection(self):
        self._clear(spec.NODE_FILES["genre"])          # 这张图上没有类型节点
        with self.assertRaises(query.KGError) as caught:
            query.subgraph(self.root, node_types="genre")
        self.assertEqual(caught.exception.code, "NO_VALID_CONNECTION")
        self.assertEqual(caught.exception.details["candidate_count"], 0)
        self.assertTrue(caught.exception.suggested_action)


if __name__ == "__main__":
    unittest.main()
