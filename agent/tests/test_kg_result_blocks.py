# -*- coding: utf-8 -*-
"""迭代三 KG 结果进前端的三条路：长任务 / 离线直调 / 运行时同步工具。

铁律与既有版本板块一致：信封里有什么就放什么，缺席或显式 null 不建空壳。

本文件覆盖：
  * 板块透传（`long_task.result_payload` / `offline.result_payload` / `kg_blocks`）；
  * P0 算法对照：一轮两个同类不同算法 → 一条已完成记录，`blocks` 带
    `recommendation` + `comparison`；凑不齐不生成；
  * P1 产物引用：分析信封的 `artifacts[]` → `kg_result_file`，构图 → `kg_file`，
    回合收尾并入产物列表；
  * P2 构图探针：`build_knowledge_graph` 走 `get_kg_status`，不误用 `get_task_status`。
"""
import json
import os
import sys
import tempfile
import unittest

import pytest

# 本机可能只装了 Agent 的轻量依赖；没有 langchain 时跳过，CI 全量环境会执行。
pytest.importorskip("langchain_core")

AGENT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPO_ROOT = os.path.dirname(AGENT_DIR)
sys.path.insert(0, REPO_ROOT)

from agent.runtime import RESULT_PAYLOAD, Runtime, long_task, offline  # noqa: E402
from agent.runtime import artifacts_ref  # noqa: E402
from agent.runtime.long_task import RemoteTaskProbe  # noqa: E402
from agent.tests.stage3_helpers import (FakeToolBackend,  # noqa: E402
                                        make_provider, text_response,
                                        tool_response)

FIXTURES = os.path.join(REPO_ROOT, "docs", "hadoop", "迭代三_契约示例")


def fixture(name):
    with open(os.path.join(FIXTURES, name), encoding="utf-8") as handle:
        return json.load(handle)


def _record(status="succeeded"):
    return {"agent_task_id": "LT-0001", "hadoop_task_id": "kg-1",
            "name": "知识图谱分析", "summary": "", "status": status,
            "stage": "成功", "progress_percent": 100,
            "estimated_seconds": 10, "updated_at": 1.0}


KG = {
    "kg_status": {"kg_version": "kg-1", "ready": True},
    "kg_versions": {"versions": [{"kg_version": "kg-1", "ready": True}],
                    "latest_ready": "kg-1"},
    "recommendation": {"result_id": "rec-1", "items": []},
    "graph_mining": {"result_id": "cm-1", "communities": []},
    "link_analysis": {"result_id": "lk-1", "ranking": []},
    "kg_evidence": {"entity": {"node_id": "m:1"}, "edges": []},
    "kg_subgraph": {"nodes": [], "edges": [], "stats": {}},
    "comparison": {"derived_from": ["a", "b"], "algorithms": []},
}


def recommendation(result_id="rec-1", algorithm="content_tfidf",
                   movie_ids=("1210", "260"), artifacts=None):
    """造一封推荐结果信封（形状照抄契约，只保留对照用到的字段）。"""
    block = {
        "result_id": result_id,
        "algorithm": algorithm,
        "algorithm_version": "v1",
        "projection_version": "proj-um-v1",
        "kg_version": "kg-1",
        "recommended_count": len(movie_ids),
        "items": [{"rank": index + 1, "movie_id": movie_id}
                  for index, movie_id in enumerate(movie_ids)],
        "evaluation": {"recall_at_k": 0.5, "ndcg_at_k": 0.4, "mrr_at_k": 0.25},
        "resource": {"run_seconds": 1.0, "peak_memory_mb": 180.0},
        "params": {"top_n": len(movie_ids), "kg_version": "kg-1"},
    }
    envelope = {"ok": True, "task_type": "recommendation",
                "recommendation": block}
    if artifacts is not None:
        envelope["artifacts"] = artifacts
    return envelope


class TestKgResultBlocks(unittest.TestCase):
    def test_long_task_payload_passes_all_kg_blocks(self):
        blocks = long_task.result_payload(_record(), dict(KG))["blocks"]
        for key in long_task.KG_BLOCK_KEYS:
            self.assertIn(key, blocks)
            self.assertEqual(KG[key], blocks[key])

    def test_absent_or_null_blocks_are_not_fabricated(self):
        result = {"recommendation": None, "kg_subgraph": None}
        blocks = long_task.result_payload(_record(), result)["blocks"]
        self.assertNotIn("recommendation", blocks)
        self.assertNotIn("kg_subgraph", blocks)

    def test_offline_payload_passes_kg_blocks(self):
        envelope = dict({"ok": True, "task_id": "kg-1"}, **KG)
        blocks = offline.result_payload(
            "c1", "recommend_user_cf", {"user_id": "1"}, envelope)["blocks"]
        for key in long_task.KG_BLOCK_KEYS:
            self.assertIn(key, blocks)

    def test_kg_blocks_ignores_unknown_keys(self):
        picked = long_task.kg_blocks({"recommendation": {"items": []},
                                      "unknown": 1, "comparison": None})
        self.assertEqual({"recommendation": {"items": []}}, picked)


class RuntimeKgBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="kg_blocks_")
        self.rt = Runtime(db_path=os.path.join(self.tmp, "rt.sqlite"),
                          artifact_dir=os.path.join(self.tmp, "art"))
        self.addCleanup(self._close)
        self.cid = self.rt.create_conversation(title="图谱结果")
        self.sub = self.rt.open_stream(self.cid)

    def _close(self):
        try:
            self.rt.close()
        except Exception:
            pass


class RecordAnalysisTest(RuntimeKgBase):
    def test_completed_record_pushes_blocks(self):
        view = self.rt.long_tasks.record_analysis(
            self.cid,
            {"recommendation": {"result_id": "rec-1"}},
            name="图谱分析结果", summary="内容推荐（TF-IDF）")
        self.assertEqual(view["status"], "succeeded")
        self.assertEqual(view["progress_percent"], 100)
        tasks = self.rt.long_tasks.tasks_of(self.cid)
        self.assertEqual(len(tasks), 1)
        self.assertEqual(tasks[0]["name"], "图谱分析结果")
        drained = self.sub.drain()
        payload = [event for event in drained
                   if event.get("event") == RESULT_PAYLOAD][0]
        self.assertEqual(payload["data"]["blocks"]["recommendation"]["result_id"],
                         "rec-1")
        # 刷新后能补拉：记录里存着完整结果
        record = self.rt.long_tasks.get(self.cid, view["agent_task_id"])
        self.assertEqual(record["result"]["recommendation"]["result_id"], "rec-1")

    def test_two_algorithms_produce_comparison(self):
        payload = self.rt._record_kg_analysis(self.cid, [
            recommendation(result_id="rec-1"),
            recommendation(result_id="rec-2", algorithm="user_cf",
                           movie_ids=("1210", "318")),
        ])
        self.assertIsNotNone(payload["comparison"])
        self.assertEqual(payload["comparison"]["derived_from"],
                         ["rec-1", "rec-2"])
        blocks = [event for event in self.sub.drain()
                  if event.get("event") == RESULT_PAYLOAD][0]["data"]["blocks"]
        self.assertIn("comparison", blocks)
        self.assertEqual(blocks["recommendation"]["result_id"], "rec-2")

    def test_non_kg_envelopes_record_nothing(self):
        self.assertIsNone(self.rt._record_kg_analysis(
            self.cid, [{"ok": True, "task_id": "2026-1", "counts": {}}]))
        self.assertEqual(self.rt.long_tasks.tasks_of(self.cid), [])

    def test_single_algorithm_has_no_comparison(self):
        payload = self.rt._record_kg_analysis(self.cid, [recommendation()])
        self.assertNotIn("comparison", payload)


class KgArtifactsTest(RuntimeKgBase):
    def test_analysis_artifacts_tagged_kg_result_file(self):
        envelope = recommendation(artifacts=[
            {"id": "rec-1:result.json", "title": "推荐结果", "kind": "json",
             "path": "result.json", "size": 2048, "category": "result"}])
        items = artifacts_ref.collect_kg_artifacts([envelope])
        self.assertEqual(len(items), 1)
        item = items[0]
        self.assertEqual(item["source"], artifacts_ref.SOURCE_KG_RESULT_FILE)
        self.assertEqual(item["result_id"], "rec-1")
        self.assertEqual(item["kg_version"], "kg-1")
        self.assertEqual(item["id"], "kg:rec-1:result.json")

    def test_build_artifacts_tagged_kg_file(self):
        envelope = {"ok": True, "task_type": "knowledge_graph",
                    "kg_status": {"kg_version": "kg-9"},
                    "artifacts": [{"path": "nodes.csv", "title": "节点表"}]}
        items = artifacts_ref.collect_kg_artifacts([envelope])
        self.assertEqual(items[0]["source"], artifacts_ref.SOURCE_KG_FILE)
        self.assertEqual(items[0]["kg_version"], "kg-9")
        self.assertIsNone(items[0]["result_id"])

    def test_duplicates_deduped(self):
        envelope = recommendation(artifacts=[{"path": "result.json"}])
        items = artifacts_ref.collect_kg_artifacts([envelope, envelope])
        self.assertEqual(len(items), 1)

    def test_turn_artifacts_include_kg_refs(self):
        envelope = recommendation(artifacts=[{"path": "result.json"}])
        full, added, _ = self.rt._gather_artifact_refs(
            self.cid, extra_envelopes=[envelope])
        sources = [item.get("source") for item in full]
        self.assertIn(artifacts_ref.SOURCE_KG_RESULT_FILE, sources)
        self.assertEqual(len(added), 1)


class KgBuildProbeTest(unittest.TestCase):
    class StubClient(object):
        def __init__(self, mapping):
            self.mapping = mapping
            self.calls = []

        def call_tool(self, name, args):
            self.calls.append((name, args))
            return self.mapping.get(name)

    def probe(self, mapping):
        client = self.StubClient(mapping)
        seen = RemoteTaskProbe(client).probe(
            {"tool": "build_knowledge_graph", "hadoop_task_id": "kg-9"})
        return seen, client

    def test_queued_maps_to_queued(self):
        seen, client = self.probe({"get_kg_status": {"ok": True, "status": "queued"}})
        self.assertEqual(seen["status"], long_task.QUEUED)
        self.assertEqual(client.calls[0],
                         ("get_kg_status", {"kg_version": "kg-9"}))

    def test_succeeded_carries_result(self):
        envelope = fixture("get_kg_status.json")
        seen, _ = self.probe({"get_kg_status": envelope})
        self.assertEqual(seen["status"], long_task.SUCCEEDED)
        self.assertEqual(seen["result"]["kg_status"]["kg_version"],
                         envelope["kg_status"]["kg_version"])

    def test_missing_status_but_ready_is_succeeded(self):
        seen, _ = self.probe({"get_kg_status": {
            "ok": True, "kg_status": {"ready": True}}})
        self.assertEqual(seen["status"], long_task.SUCCEEDED)

    def test_unreachable_returns_none(self):
        seen, client = self.probe({"get_kg_status": {"ok": False}})
        self.assertIsNone(seen)
        self.assertEqual(len(client.calls), 1)

    def test_build_registered_as_long_task(self):
        self.assertTrue(long_task.creates_task("build_knowledge_graph"))
        self.assertTrue(long_task.describe_task("build_knowledge_graph", {})[0])


class TurnIntegrationTest(RuntimeKgBase):
    def test_two_algorithms_in_one_turn(self):
        """一轮里连调两种推荐 → 记录带对照、产物带分析结果文件。"""
        left = recommendation(result_id="rec-1",
                              artifacts=[{"path": "result.json",
                                          "title": "推荐结果"}])
        right = recommendation(result_id="rec-2", algorithm="user_cf")
        provider = make_provider([
            tool_response("recommend_content_tfidf", {"user_id": "1", "top_n": 2}),
            tool_response("recommend_user_cf", {"user_id": "1", "top_n": 2}),
            text_response("两种推荐算法都跑完了，对照卡已生成。"),
        ])
        backend = FakeToolBackend({"recommend_content_tfidf": left,
                                   "recommend_user_cf": right})
        result = self.rt.run_turn(self.cid, "两种推荐算法各跑一次",
                                  provider=provider, tool_backend=backend)
        self.assertTrue(result["ok"], result.get("error"))
        records = self.rt.long_tasks.tasks_of(self.cid)
        analysis = [r for r in records if r.get("tool") == "kg_analysis"]
        self.assertEqual(len(analysis), 1)
        record = analysis[0]
        self.assertIn("comparison", record["result"])
        self.assertEqual(record["result"]["comparison"]["derived_from"],
                         ["rec-1", "rec-2"])
        sources = [item.get("source") for item in result.get("artifacts") or []]
        self.assertIn(artifacts_ref.SOURCE_KG_RESULT_FILE, sources)
        # 内部携带键不得泄漏到对外信封
        self.assertNotIn("_kg_envelopes", result)


if __name__ == "__main__":
    unittest.main()
