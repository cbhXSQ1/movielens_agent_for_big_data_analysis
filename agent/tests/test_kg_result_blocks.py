# -*- coding: utf-8 -*-
"""迭代三 KG 结果板块：长任务 / 离线直调 / 运行时同步工具三条路都要透传。

铁律与既有版本板块一致：信封里有什么就放什么，缺席或显式 null 不建空壳。
"""
import os
import sys
import unittest

import pytest

# 本机可能只装了 Agent 的轻量依赖；没有 langchain 时跳过，CI 全量环境会执行。
pytest.importorskip("langchain_core")

AGENT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPO_ROOT = os.path.dirname(AGENT_DIR)
sys.path.insert(0, REPO_ROOT)

from agent.runtime import long_task, offline  # noqa: E402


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


if __name__ == "__main__":
    unittest.main()
