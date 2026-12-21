# -*- coding: utf-8 -*-
"""迭代四 PTC：摘要校验与解析的单元测试。"""

import unittest

from agent.runtime.ptc import (extract_code, extract_summary,
                               valid_summary)


class TestPtcSummary(unittest.TestCase):
    def test_accepts_compact_reduce_summary(self):
        summary = {
            "genre": "Action", "selected_dim": 10,
            "test_retention": 0.817143, "test_rmse": 0.009065,
            "status": "通过", "fallback_candidates": 7,
            "sample_count": 32, "worst_user_id": 5170,
            "worst_retained": 6,
        }
        self.assertTrue(valid_summary(summary))

    def test_accepts_compact_cluster_rows(self):
        summary = {"rows": [
            {"genre": "Action", "selected_k": 2,
             "test_silhouette": 0.2375},
            {"genre": "Adventure", "selected_k": 2,
             "test_silhouette": 0.2562},
        ]}
        self.assertTrue(valid_summary(summary))

    def test_rejects_full_report_markers(self):
        full = {
            "genre": "Action", "selected_dim": 10,
            "test_retention": 0.817143, "candidates": [],
            "params": {},
        }
        self.assertFalse(valid_summary(full))
        cluster_full = {
            "genre": "Action", "selected_k": 2, "test_silhouette": 0.2375,
            "preferences": {},
        }
        self.assertFalse(valid_summary(cluster_full))

    def test_rejects_rows_without_expected_fields(self):
        self.assertFalse(valid_summary({"genre": "Action"}))
        self.assertFalse(valid_summary({"rows": []}))
        self.assertFalse(valid_summary("not-json"))

    def test_extract_code_takes_last_python_block(self):
        text = "说明\n```python\nprint(1)\n```\n```python\nprint(2)\n```"
        self.assertEqual("print(2)", extract_code(text))

    def test_extract_summary_takes_last_json(self):
        out = 'debug\n[{"genre": "Action", "total": 1}]\n'
        self.assertEqual([{"genre": "Action", "total": 1}],
                         extract_summary(out))


if __name__ == "__main__":
    unittest.main()
