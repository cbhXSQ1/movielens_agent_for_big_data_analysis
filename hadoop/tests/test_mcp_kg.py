# -*- coding: utf-8 -*-
"""tests/test_mcp_kg.py —— 知识图谱在服务层的行为（分发、错误映射、下载校验）。

覆盖三件事：

  * 八项同步分析经分派层能调通，返回的信封里带对应结果板块；
  * 核心抛 `KGError` 时，服务层给出的错误码、说明与下一步动作原样到信封；
  * 两条下载路由的判定顺序：越界 → 不该外发 → 清单登记 → 存在 → 普通文件。
"""

import io
import json
import os
import shutil
import sys
import tempfile
import unittest

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
for _path in (os.path.join(_REPO_ROOT, "hadoop"), _REPO_ROOT):
    if _path not in sys.path:
        sys.path.insert(0, _path)


def _have_deps():
    try:
        import numpy  # noqa: F401
        import scipy  # noqa: F401
    except Exception:                                   # noqa: BLE001
        return False
    return True


HAVE_DEPS = _have_deps()
SKIP_REASON = "缺少 numpy/scipy：用 PYTHONPATH=hadoop .venv/bin/python 跑这一组用例"


@unittest.skipUnless(HAVE_DEPS, SKIP_REASON)
class KgServiceTest(unittest.TestCase):
    """一张小图谱上跑通分析分发与下载校验。"""

    @classmethod
    def setUpClass(cls):
        from tests import kg_fixtures

        cls.root = tempfile.mkdtemp()
        cls.fixture = kg_fixtures.build(cls.root)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.root, ignore_errors=True)

    def setUp(self):
        from mcpserver import dispatch

        dispatch.load_handlers()
        self.ctx = dispatch.ToolContext(repo_root=self.root)

    # ---- 处理器齐全 ----

    def test_all_eleven_handlers_registered(self):
        from mcpserver import dispatch, tools

        registered = set(dispatch.available_tools())
        expected = {
            "build_knowledge_graph", "get_kg_status", "list_kg_versions",
            "recommend_content_tfidf", "recommend_user_cf",
            "mine_communities_modularity", "mine_communities_kmeans",
            "rank_movies_pagerank", "rank_movies_topic_pagerank",
            "get_graph_evidence", "get_graph_subgraph",
        }
        self.assertTrue(expected.issubset(registered))
        self.assertEqual(len(tools.TOOLS), 41)

    # ---- 八项分析经分派层 ----

    def test_content_recommendation_requires_history(self):
        """小图谱里每位用户只有两条评分，低于下限 5 —— 工具如实回历史不足而不是硬算。"""
        from mcpserver import dispatch

        env = dispatch.call_tool("recommend_content_tfidf",
                                 {"user_id": "1", "top_n": 2}, self.ctx)
        self.assertFalse(env["ok"])
        self.assertEqual(env["error"]["code"], "USER_HISTORY_INSUFFICIENT")
        self.assertEqual(env["error"]["details"]["metric"], "high_rating_count")
        self.assertIn("suggested_action", env["error"])

    def test_user_cf_requires_history(self):
        from mcpserver import dispatch

        env = dispatch.call_tool("recommend_user_cf",
                                 {"user_id": "1", "top_n": 3}, self.ctx)
        self.assertFalse(env["ok"])
        self.assertEqual(env["error"]["code"], "USER_HISTORY_INSUFFICIENT")
        self.assertEqual(env["error"]["details"]["metric"], "rating_count")

    def test_communities_through_dispatch(self):
        from mcpserver import dispatch

        env = dispatch.call_tool("mine_communities_modularity",
                                 {"min_size": 1}, self.ctx)
        self.assertTrue(env["ok"], env)
        block = env["graph_mining"]
        self.assertEqual(block["algorithm"], "louvain")
        self.assertTrue(block["assignments"])

    def test_pagerank_through_dispatch(self):
        from mcpserver import dispatch

        env = dispatch.call_tool("rank_movies_pagerank", {"top_k": 3}, self.ctx)
        self.assertTrue(env["ok"], env)
        block = env["link_analysis"]
        self.assertEqual(block["algorithm"], "pagerank")
        self.assertLessEqual(block["recommended_count"], 3)

    def test_evidence_through_dispatch(self):
        from mcpserver import dispatch

        env = dispatch.call_tool("get_graph_evidence",
                                 {"entity_type": "user", "entity_id": "1"}, self.ctx)
        self.assertTrue(env["ok"], env)
        self.assertEqual(env["kg_evidence"]["entity"]["node_id"], "u:1")

    # ---- 错误映射 ----

    def test_core_error_keeps_code_and_action(self):
        from mcpserver import dispatch

        env = dispatch.call_tool("recommend_content_tfidf",
                                 {"user_id": "999"}, self.ctx)
        self.assertFalse(env["ok"])
        self.assertEqual(env["error"]["code"], "USER_NOT_FOUND")
        self.assertIn("suggested_action", env["error"])
        self.assertTrue(env["error"]["suggested_action"])

    def test_usage_error_from_cross_param(self):
        from mcpserver import dispatch

        env = dispatch.call_tool("rank_movies_topic_pagerank", {}, self.ctx)
        self.assertFalse(env["ok"])
        self.assertEqual(env["error"]["code"], "USAGE")
        self.assertEqual(env["error"]["details"]["param"], "topic")


@unittest.skipUnless(HAVE_DEPS, SKIP_REASON)
class KgDownloadTest(unittest.TestCase):
    """两条下载路由的判定：清单登记才放行，越界与不该外发的文件一律拒绝。"""

    def setUp(self):
        from tests import kg_fixtures

        self.root = tempfile.mkdtemp()
        self.fixture = kg_fixtures.build(self.root)
        self.kg_dir = os.path.join(self.root, "var", "kg", self.fixture["kg_version"])
        # 补一份清单：只登记 manifest.json 与它自己
        listed = {"manifest.json": "a" * 64, "checksums.sha256": "b" * 64}
        lines = ["%s  %s" % (digest, path) for path, digest in listed.items()]
        with io.open(os.path.join(self.kg_dir, "checksums.sha256"), "w",
                     encoding="utf-8", newline="\n") as handle:
            handle.write("\n".join(lines) + "\n")
        self.ctx = type("Ctx", (), {"repo_root": self.root})()

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def test_listed_file_is_downloadable(self):
        from mcpserver import kg

        target, size = kg.downloadable_kg_file(self.ctx, self.fixture["kg_version"],
                                              "manifest.json")
        self.assertTrue(os.path.isfile(target))
        self.assertGreater(size, 0)

    def test_unlisted_file_is_rejected(self):
        from mcpserver import kg
        from mcpserver import contract

        with self.assertRaises(contract.StructuredError) as caught:
            kg.downloadable_kg_file(self.ctx, self.fixture["kg_version"],
                                    "nodes/users.jsonl")
        self.assertEqual(caught.exception.code, contract.CODE_FILE_NOT_FOUND)
        self.assertEqual(caught.exception.extra.get("reason_kind"), "not_listed")

    def test_traversal_is_forbidden(self):
        from mcpserver import kg
        from mcpserver import contract

        with self.assertRaises(contract.StructuredError) as caught:
            kg.downloadable_kg_file(self.ctx, self.fixture["kg_version"],
                                    "../../../etc/passwd")
        self.assertEqual(caught.exception.code, contract.CODE_FORBIDDEN_PATH)

    def test_unknown_version_is_not_found(self):
        from mcpserver import kg
        from mcpserver import contract

        with self.assertRaises(contract.StructuredError) as caught:
            kg.downloadable_kg_file(self.ctx, "kg-20260101-000000-ffff", "manifest.json")
        self.assertEqual(caught.exception.code, contract.CODE_FILE_NOT_FOUND)

    def test_result_file_download_uses_artifacts_manifest(self):
        from kg import artifacts, spec
        from mcpserver import kg

        result_id = "rec-ct-20261201-000000-aaaa"
        artifacts.write_result(self.root, result_id, {"ok": True},
                               {spec.RANKING_CSV: "rank\tmovie_id\n1\t1\n"})
        target, size = kg.downloadable_kg_result_file(self.ctx, result_id, spec.RANKING_CSV)
        self.assertTrue(os.path.isfile(target))
        self.assertGreater(size, 0)

        with self.assertRaises(Exception) as caught:
            kg.downloadable_kg_result_file(self.ctx, result_id, "result.json.bak")
        self.assertEqual(getattr(caught.exception, "code", None), "FILE_NOT_FOUND")

    def test_result_id_shape_is_checked(self):
        from mcpserver import kg
        from mcpserver import contract

        with self.assertRaises(contract.StructuredError) as caught:
            kg.downloadable_kg_result_file(self.ctx, "../evil", "ranking.csv")
        self.assertEqual(caught.exception.code, contract.CODE_FORBIDDEN_PATH)


if __name__ == "__main__":
    unittest.main()
