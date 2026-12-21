# -*- coding: utf-8 -*-
"""tests/test_mcp_ptc.py —— 服务端 PTC 程序运行器（mcpserver/ptc.py）单元测试。

覆盖：
  1. 程序能经 call_tool 调用真实的轻量 Hadoop 工具（读方案文件），并只返回 JSON 摘要；
  2. 递归调用 ptc_run_program 或调用未知工具被拒绝（USAGE 信封，不执行）；
  3. 程序超时被杀掉并返回结构化 PTC_TIMEOUT；
  4. 不安全程序（import os 等）失败并返回结构化错误；
  5. 工具表登记、参数校验默认值与调用路径（dispatch.call_tool）一致。
"""

import os
import sys
import time
import unittest

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_HADOOP_DIR = os.path.join(_REPO_ROOT, "hadoop")
for _path in (_HADOOP_DIR, _REPO_ROOT):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from mcpserver import contract, dispatch, ptc, tools          # noqa: E402


class PtcProgramTest(unittest.TestCase):
    def setUp(self):
        dispatch.reset_handlers()
        dispatch.load_handlers(("mcpserver.readers", "mcpserver.ptc"))
        self.ctx = dispatch.ToolContext(repo_root=_REPO_ROOT)

    def tearDown(self):
        dispatch.reset_handlers()

    # ---- 1. 调真实轻量工具并回传摘要 ----
    def test_program_calls_real_hadoop_tool_and_returns_summary(self):
        code = """
import json
res = call_tool("get_scheme_content", {"name": "scoring_scheme.v1.json"})
summary = {
    "tool_ok": res.get("ok"),
    "name": res.get("name"),
    "keys": sorted((res.get("content") or {}).keys()),
}
print(json.dumps(summary, ensure_ascii=False))
"""
        result = ptc.run_ptc_program(code, timeout_sec=30, ctx=self.ctx)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["summary"]["tool_ok"], True)
        self.assertEqual(result["summary"]["name"], "scoring_scheme.v1.json")
        self.assertIsInstance(result["summary"]["keys"], list)
        self.assertIsNone(result["error"])
        self.assertEqual(len(result["tool_calls"]), 1)
        call = result["tool_calls"][0]
        self.assertEqual(call["name"], "get_scheme_content")
        self.assertEqual(call["args"], {"name": "scoring_scheme.v1.json"})
        self.assertTrue(call["ok"])
        self.assertGreaterEqual(call["elapsed_sec"], 0)
        self.assertGreater(call["result_bytes"], 0)
        for key in ("ok", "summary", "stdout", "stderr", "tool_calls",
                    "elapsed_sec", "error"):
            self.assertIn(key, result)
        self.assertIn("scoring_scheme.v1.json", result["stdout"])

    def test_tool_call_through_dispatch_envelope(self):
        code = """
import json
res = call_tool("get_scheme_content", {"name": "cleaning_rules.v1.json"})
print(json.dumps({"ok": res.get("ok"), "name": res.get("name")}))
"""
        env = dispatch.call_tool("ptc_run_program", {"code": code}, self.ctx)
        self.assertTrue(env["ok"], env)
        self.assertEqual(env["interface_version"], contract.INTERFACE_VERSION)
        self.assertEqual(env["summary"]["name"], "cleaning_rules.v1.json")
        self.assertEqual(len(env["tool_calls"]), 1)
        self.assertIsNone(env["error"])

    # ---- 2. 递归 / 未知工具被拒 ----
    def test_allowed_tools_exclude_self_and_cover_table(self):
        allowed = ptc.allowed_tool_names()
        self.assertNotIn("ptc_run_program", allowed)
        self.assertIn("get_scheme_content", allowed)
        self.assertEqual(
            allowed, set(tools.tool_names()) - {"ptc_run_program"})

    def test_recursion_and_unknown_tool_return_usage_envelope(self):
        code = """
import json
r1 = call_tool("ptc_run_program", {"code": "print('{}')"})
r2 = call_tool("no_such_tool", {})
print(json.dumps({
    "r1_ok": r1.get("ok"),
    "r1_code": (r1.get("error") or {}).get("code"),
    "r2_ok": r2.get("ok"),
    "r2_code": (r2.get("error") or {}).get("code"),
}))
"""
        result = ptc.run_ptc_program(code, timeout_sec=30, ctx=self.ctx)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["summary"]["r1_ok"], False)
        self.assertEqual(result["summary"]["r1_code"], contract.CODE_USAGE)
        self.assertEqual(result["summary"]["r2_ok"], False)
        self.assertEqual(result["summary"]["r2_code"], contract.CODE_USAGE)
        self.assertEqual(len(result["tool_calls"]), 2)
        self.assertEqual([c["name"] for c in result["tool_calls"]],
                         ["ptc_run_program", "no_such_tool"])
        self.assertTrue(all(not c["ok"] for c in result["tool_calls"]))
        # 被拒的递归调用不会真的执行（没有嵌套工具轨迹）
        self.assertEqual(len(result["tool_calls"]), 2)

    # ---- 3. 超时 ----
    def test_timeout_kills_program_and_returns_structured_error(self):
        started = time.time()
        result = ptc.run_ptc_program(
            "while True:\n    pass\n", timeout_sec=0.5, ctx=self.ctx)
        elapsed_wall = time.time() - started
        self.assertFalse(result["ok"])
        self.assertIsNone(result["summary"])
        self.assertEqual(result["error"]["code"], contract.CODE_PTC_TIMEOUT)
        self.assertTrue(result["error"]["message"])
        self.assertEqual(result["tool_calls"], [])
        self.assertIsInstance(result["elapsed_sec"], float)
        self.assertLess(elapsed_wall, 15)

    # ---- 4. 不安全程序 ----
    def test_unsafe_import_os_fails(self):
        code = "import os\nprint(json.dumps({'x': 1}))\n"
        result = ptc.run_ptc_program(code, timeout_sec=30, ctx=self.ctx)
        self.assertFalse(result["ok"])
        self.assertIsNone(result["summary"])
        self.assertIsNotNone(result["error"])
        self.assertEqual(result["error"]["code"], contract.CODE_PTC_PROGRAM_FAILED)
        self.assertIn("os", result["stderr"])
        self.assertIn("os", result["error"]["message"])

    def test_open_builtin_is_not_available(self):
        code = "print(open('secret.txt').read())\n"
        result = ptc.run_ptc_program(code, timeout_sec=30, ctx=self.ctx)
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"]["code"], contract.CODE_PTC_PROGRAM_FAILED)
        self.assertIn("open", result["stderr"])

    def test_missing_json_summary_is_structured_error(self):
        result = ptc.run_ptc_program("print('hello, no json here')\n",
                                     timeout_sec=30, ctx=self.ctx)
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"]["code"], contract.CODE_PTC_NO_SUMMARY)
        self.assertIn("hello", result["stdout"])

    def test_empty_program_is_usage_error(self):
        result = ptc.run_ptc_program("   ", timeout_sec=30, ctx=self.ctx)
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"]["code"], contract.CODE_USAGE)

    # ---- 5. 工具表与参数校验 ----
    def test_tool_declaration_and_validation(self):
        spec = tools.get_tool("ptc_run_program")
        self.assertIsNotNone(spec)
        params = {p["name"]: p for p in spec["params"]}
        self.assertEqual(list(params), ["code", "timeout_sec"])
        self.assertTrue(params["code"]["required"])
        self.assertEqual(params["code"]["type"], "string")
        self.assertEqual(params["timeout_sec"]["type"], "int")
        self.assertEqual(params["timeout_sec"]["default"], 300)
        self.assertEqual(params["timeout_sec"]["minimum"], 1)
        self.assertEqual(params["timeout_sec"]["maximum"], 900)

        args = dispatch.validate_args(spec, {"code": "print('{}')"})
        self.assertEqual(args["timeout_sec"], 300)
        with self.assertRaises(contract.StructuredError) as cm:
            dispatch.validate_args(spec, {"code": "print('{}')", "timeout_sec": 0})
        self.assertEqual(cm.exception.code, contract.CODE_USAGE)
        with self.assertRaises(contract.StructuredError) as cm:
            dispatch.validate_args(spec, {"code": "print('{}')", "timeout_sec": 901})
        self.assertEqual(cm.exception.code, contract.CODE_USAGE)
        with self.assertRaises(contract.StructuredError) as cm:
            dispatch.validate_args(spec, {})
        self.assertEqual(cm.exception.code, contract.CODE_USAGE)

    def test_timeout_failure_envelope_keeps_error_code(self):
        env = dispatch.call_tool(
            "ptc_run_program",
            {"code": "while True:\n    pass\n", "timeout_sec": 1},
            self.ctx)
        self.assertFalse(env["ok"])
        self.assertEqual(env["error"]["code"], contract.CODE_PTC_TIMEOUT)


if __name__ == "__main__":
    unittest.main()
