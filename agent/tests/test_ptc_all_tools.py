# -*- coding: utf-8 -*-
"""PTC 全工具路径测试：通用摘要/提示、远程 MCP 路由、结果落库与历史挂载。

覆盖：
  * generic_valid_summary 的 dict/list/大小校验；
  * ptc_system_prompt 目录包含全部本地 + 远端工具（含 ptc_run_program）；
  * run_program 父进程工具桥（正常 / 抛错 / 超时 / 缺摘要 / 默认 iter4 执行器）；
  * Runtime.run_ptc_turn 经假 McpClient 调用远端工具、参数不被丢弃、
    返回 ptc 载荷并持久化到 context.ptc_by_node；
  * GET /api/conversations/{cid}/messages 为对应助手消息挂上 ptc；
  * 失败回合不留下残留 ptc，旧回合的 ptc 不受影响。
"""
import http.client
import json
import os
import sys
import tempfile
import threading
import types
import unittest
from unittest import mock

AGENT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPO_ROOT = os.path.dirname(AGENT_DIR)
sys.path.insert(0, REPO_ROOT)

from agent import http_api, tool_policy, tool_specs  # noqa: E402
from agent.llm.events import StreamEnd, TextDelta, Usage  # noqa: E402
from agent.runtime import Runtime  # noqa: E402
from agent.runtime.ptc import (PTC_SYSTEM, generic_valid_summary,  # noqa: E402
                               ptc_system_prompt, run_program, run_ptc)


def _fake_hadoop_tasks(module_name="hadoop.iter4.tasks"):
    """构造假 hadoop.iter4.tasks 模块（避免测试依赖 sklearn / 真实数据）。"""
    tasks = types.ModuleType(module_name)
    tasks.TOOL_NAMES = ("iter4_reduce_genre", "iter4_cluster_genre")

    def run_tool(name, args):
        return {"ok": True, "task": "2.1", "genre": (args or {}).get("genre"),
                "selected_dim": 10, "test_retention": 0.81, "tool": name}

    tasks.run_tool = run_tool
    hadoop = types.ModuleType("hadoop")
    iter4 = types.ModuleType("hadoop.iter4")
    iter4.tasks = tasks
    hadoop.iter4 = iter4
    return {"hadoop": hadoop, "hadoop.iter4": iter4,
            "hadoop.iter4.tasks": tasks}


class _ScriptedProvider(object):
    """按脚本逐次返回事件序列；记录每次请求供断言。"""

    def __init__(self, responses):
        self._responses = list(responses)
        self._cursor = 0
        self.requests = []

    def stream_chat(self, messages, tools=None, options=None):
        self.requests.append({"messages": messages, "tools": tools,
                              "options": options})
        if self._cursor < len(self._responses):
            events = self._responses[self._cursor]
            self._cursor += 1
        else:
            events = [TextDelta("（假模型）脚本已用尽"), Usage(10, 5),
                      StreamEnd()]
        return iter(events)


def _reply(text, prompt_tokens=10, completion_tokens=5):
    return [TextDelta(text), Usage(prompt_tokens, completion_tokens),
            StreamEnd("stop")]


def _ptc_code_block(code):
    return "```python\n%s\n```" % code


class TestGenericSummary(unittest.TestCase):
    def test_accepts_non_empty_dict_and_list(self):
        self.assertTrue(generic_valid_summary({"a": 1}))
        self.assertTrue(generic_valid_summary([{"genre": "Action"}]))
        self.assertTrue(generic_valid_summary(
            {"rows": [{"id": "m1", "score": 4.5}]}))

    def test_rejects_non_json_container_and_empty(self):
        for bad in ("text", None, 12, 3.14, True, {}, []):
            with self.subTest(value=bad):
                self.assertFalse(generic_valid_summary(bad))

    def test_size_limit_8000(self):
        fits = {"x": "a" * 7900}          # JSON 总长度 <= 8000
        self.assertTrue(generic_valid_summary(fits))
        too_big = {"x": "a" * 8100}
        self.assertFalse(generic_valid_summary(too_big))
        self.assertFalse(generic_valid_summary(
            [{"blob": "b" * 4000}, {"blob": "c" * 4000}]))

    def test_array_limit(self):
        """刚好 8000 字符的数组可接受，超过则拒绝。"""
        # [ "xxx...x" ] 的 JSON 长度 = len + 4
        ok_list = ["x" * (8000 - 4)]
        self.assertTrue(generic_valid_summary(ok_list))
        self.assertFalse(generic_valid_summary(["x" * (8000 - 3)]))


class TestSystemPrompt(unittest.TestCase):
    def test_prompt_lists_every_tool(self):
        names = list(tool_specs.tool_names())
        prompt = ptc_system_prompt(names)
        for name in names:
            with self.subTest(tool=name):
                self.assertIn("- %s(" % name, prompt)

    def test_prompt_includes_local_and_remote_tools(self):
        prompt = ptc_system_prompt(tool_specs.tool_names())
        for name in ("iter4_reduce_genre", "quick_clean_demo",
                     "get_task_result", "get_samples", "ptc_run_program"):
            self.assertIn(name, prompt)
        self.assertIn("ptc_run_program(code*: string", prompt)
        self.assertIn("timeout_sec: integer", prompt)

    def test_catalog_is_compact_and_skips_unknown(self):
        prompt = ptc_system_prompt(["get_task_status", "no_such_tool"])
        self.assertIn("- get_task_status(task_id*: string)", prompt)
        self.assertNotIn("no_such_tool", prompt)
        # 不把全部工具描述无限制堆入：单项描述截断
        self.assertLess(len(prompt), 40000)

    def test_policy_entry_for_ptc_run_program(self):
        rule = tool_policy.rule_for("ptc_run_program")
        self.assertEqual({}, rule)
        self.assertTrue(tool_policy.check_call("ptc_run_program", {})[0])


class TestRunProgramBridge(unittest.TestCase):
    def _workdir(self):
        tmp = tempfile.mkdtemp(prefix="ptc_test_")
        self.addCleanup(lambda: __import__("shutil").rmtree(tmp, True))
        return tmp

    def test_parent_executor_used_for_every_call(self):
        seen = []

        def executor(name, args):
            seen.append((name, args))
            return {"ok": True, "value": args["x"] + args["y"]}

        code = (
            "import json\n"
            "a = call_tool('remote_a', {'x': 1, 'y': 2})\n"
            "b = call_tool('remote_b', {'x': 10, 'y': 20})\n"
            "print(json.dumps({'sum': a['value'] + b['value']}))\n"
        )
        result = run_program(code, timeout=30, workdir=self._workdir(),
                             tool_executor=executor)
        self.assertTrue(result["ok"], result)
        self.assertEqual({"sum": 33}, result["summary"])
        self.assertEqual([("remote_a", {"x": 1, "y": 2}),
                          ("remote_b", {"x": 10, "y": 20})], seen)
        self.assertEqual(2, len(result["calls"]))
        self.assertTrue(all(call["ok"] for call in result["calls"]))
        self.assertIsNone(result["error"])

    def test_executor_exception_becomes_structured_error(self):
        def executor(name, args):
            raise RuntimeError("kaboom")

        code = (
            "import json\n"
            "r = call_tool('boom', {})\n"
            "print(json.dumps({'ok': r.get('ok'),"
            " 'code': (r.get('error') or {}).get('code'),"
            " 'msg': (r.get('error') or {}).get('message')}))\n"
        )
        result = run_program(code, timeout=30, workdir=self._workdir(),
                             tool_executor=executor)
        self.assertTrue(result["ok"], result)
        self.assertFalse(result["summary"]["ok"])
        self.assertEqual("TOOL_ERROR", result["summary"]["code"])
        self.assertIn("kaboom", result["summary"]["msg"])
        self.assertFalse(result["calls"][0]["ok"])

    def test_timeout_is_structured(self):
        code = "import json\nwhile True:\n    pass\n"
        result = run_program(code, timeout=0.4, workdir=self._workdir(),
                             tool_executor=lambda name, args: {"ok": True})
        self.assertFalse(result["ok"])
        self.assertEqual("TIMEOUT", result["error"])
        self.assertIsNone(result["summary"])

    def test_missing_summary_is_structured(self):
        result = run_program("x = 1\n", timeout=30,
                             workdir=self._workdir(),
                             tool_executor=lambda name, args: {"ok": True})
        self.assertFalse(result["ok"])
        self.assertEqual("NO_SUMMARY", result["error"])

    def test_empty_program_is_structured(self):
        result = run_program("   ", timeout=30,
                             tool_executor=lambda name, args: {"ok": True})
        self.assertFalse(result["ok"])
        self.assertEqual("EMPTY_PROGRAM", result["error"])

    def test_default_executor_is_iter4_only(self):
        code = (
            "import json\n"
            "ok = call_tool('iter4_reduce_genre', {'genre': 'Action'})\n"
            "bad = call_tool('get_task_status', {'task_id': 'T-1'})\n"
            "print(json.dumps({'ok': ok.get('ok'), 'genre': ok.get('genre'),"
            " 'bad': bad.get('ok'),"
            " 'bad_code': (bad.get('error') or {}).get('code')}))\n"
        )
        with mock.patch.dict(sys.modules, _fake_hadoop_tasks()):
            result = run_program(code, timeout=30, workdir=self._workdir())
        self.assertTrue(result["ok"], result)
        self.assertEqual({"ok": True, "genre": "Action", "bad": False,
                          "bad_code": "USAGE"}, result["summary"])
        self.assertEqual(2, len(result["calls"]))

    def test_run_ptc_explicit_system_prompt_and_default_executor(self):
        """实验 harness 的调用形状（显式 PTC_SYSTEM + 默认执行器）保持可用。"""
        code = _ptc_code_block(
            "import json\n"
            "r = call_tool('iter4_reduce_genre', {'genre': 'Action'})\n"
            "print(json.dumps({'genre': r.get('genre'),"
            " 'selected_dim': r.get('selected_dim')}))"
        )
        provider = _ScriptedProvider([
            _reply(code), _reply("最终回答：Action 选定 10 维。")])
        with mock.patch.dict(sys.modules, _fake_hadoop_tasks()):
            result = run_ptc(provider, "对 Action 做降维", timeout=30,
                             system_prompt=PTC_SYSTEM)
        self.assertTrue(result["ok"], result)
        self.assertEqual({"genre": "Action", "selected_dim": 10},
                         result["summary"])
        self.assertEqual("最终回答：Action 选定 10 维。", result["final"])
        self.assertEqual(2, result["model_requests"])
        self.assertEqual(PTC_SYSTEM,
                         provider.requests[0]["messages"][0]["content"])
        self.assertEqual([("iter4_reduce_genre", {"genre": "Action"})],
                         [(c["name"], c["args"]) for c in result["tool_calls"]])


class _FakeMcpClient(object):
    """假 MCP 客户端：记录调用并返回预置信封（不连网）。"""

    def __init__(self, responses):
        self.responses = dict(responses)
        self.calls = []

    def call_tool(self, name, args):
        self.calls.append((name, dict(args or {})))
        envelope = self.responses.get(name)
        if envelope is None:
            return {"ok": False, "error": {
                "code": "USAGE", "message": "未配置假响应：%s" % name}}
        return envelope


class PtcRuntimeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ptc_runtime_")
        self.db_path = os.path.join(self.tmp, "rt.sqlite")
        self.artifact_dir = os.path.join(self.tmp, "art")
        self.client = _FakeMcpClient({
            "get_task_status": {"ok": True, "task_id": "T-1",
                                "status": "succeeded",
                                "echo_extra": True},
            "ptc_run_program": {"ok": True, "summary": {"value": 42}},
        })
        self.rt = Runtime(db_path=self.db_path,
                          artifact_dir=self.artifact_dir,
                          mcp_client=self.client)
        self.addCleanup(self._close)

    def _close(self):
        try:
            self.rt.close()
        except Exception:
            pass

    def test_remote_tool_call_routes_args_and_persists_ptc(self):
        code = _ptc_code_block(
            "import json\n"
            "r = call_tool('get_task_status',"
            " {'task_id': 'T-1', 'echo_extra': True})\n"
            "p = call_tool('ptc_run_program', {'code': 'print(1)',"
            " 'timeout_sec': 120})\n"
            "u = call_tool('no_such_tool', {})\n"
            "print(json.dumps({'status': r.get('status'),"
            " 'extra': r.get('echo_extra'),"
            " 'nested': p.get('summary'),"
            " 'unknown': u.get('ok'),"
            " 'unknown_code': (u.get('error') or {}).get('code')},"
            " ensure_ascii=False))"
        )
        provider = _ScriptedProvider([
            _reply(code, 100, 50), _reply("最终总结：任务已成功。", 80, 20)])
        cid = self.rt.create_conversation(title="PTC 远程")
        result = self.rt.run_ptc_turn(cid, "查任务状态", provider=provider,
                                      facts={})
        self.assertTrue(result["ok"], result)
        self.assertEqual("ptc", result["engine"])
        self.assertEqual("最终总结：任务已成功。", result["final"])

        # 远端工具参数不因本地 schema 裁剪而丢失（收尾产物收集另会调 list_schemes）
        self.assertEqual([("get_task_status",
                           {"task_id": "T-1", "echo_extra": True}),
                          ("ptc_run_program",
                           {"code": "print(1)", "timeout_sec": 120})],
                         self.client.calls[:2])
        self.assertNotIn("no_such_tool",
                         [name for name, _ in self.client.calls])
        expected_summary = {"status": "succeeded", "extra": True,
                            "nested": {"value": 42},
                            "unknown": False,
                            "unknown_code": "POLICY_REJECTED"}
        self.assertEqual(expected_summary, result["ptc"]["summary"])
        self.assertEqual(expected_summary,
                         result["steps"][0]["envelope"]["summary"])

        info = result["ptc"]
        for key in ("code", "summary", "tool_calls", "usage",
                    "model_requests", "repairs", "trace"):
            self.assertIn(key, info)
        self.assertEqual(expected_summary, info["summary"])
        self.assertEqual(2, info["model_requests"])
        self.assertEqual(0, info["repairs"])
        self.assertEqual(3, len(info["tool_calls"]))
        self.assertEqual([True, True, False],
                         [c["ok"] for c in info["tool_calls"]])
        self.assertEqual(180, info["usage"]["prompt_tokens"])
        self.assertEqual(70, info["usage"]["completion_tokens"])
        self.assertIn("call_tool", info["code"])
        self.assertTrue(info["trace"])

        # 提示词覆盖本地 + 远端工具
        system_prompt = provider.requests[0]["messages"][0]["content"]
        self.assertIn("get_task_status(", system_prompt)
        self.assertIn("ptc_run_program(", system_prompt)
        self.assertIn("iter4_reduce_genre(", system_prompt)

        # 持久化到 context.ptc_by_node，重开 Runtime 仍在
        node_id = result["node_id"]
        conv = self.rt.get_conversation(cid)
        self.assertEqual(info, conv["context"]["ptc_by_node"][str(node_id)])

        self.rt.close()
        reopened = Runtime(db_path=self.db_path,
                           artifact_dir=self.artifact_dir)
        self.addCleanup(reopened.close)
        conv2 = reopened.get_conversation(cid)
        self.assertEqual(info,
                         conv2["context"]["ptc_by_node"][str(node_id)])
        self.rt = reopened

    def test_failed_turn_leaves_no_stale_ptc(self):
        ok_code = _ptc_code_block(
            "import json\n"
            "r = call_tool('get_task_status', {'task_id': 'T-1'})\n"
            "print(json.dumps({'status': r.get('status')}))"
        )
        bad_code = _ptc_code_block("raise RuntimeError('bad program')")
        provider = _ScriptedProvider([
            _reply(ok_code), _reply("第一轮完成。"),
            _reply(bad_code), _reply(bad_code),      # 初次 + 一次修复均失败
        ])
        cid = self.rt.create_conversation(title="PTC 失败路径")
        first = self.rt.run_ptc_turn(cid, "第一轮", provider=provider, facts={})
        self.assertTrue(first["ok"], first)
        first_node = first["node_id"]

        second = self.rt.run_ptc_turn(cid, "第二轮", provider=provider,
                                      facts={})
        self.assertFalse(second["ok"])
        self.assertEqual("PTC_FAILED", second["error"]["code"])
        self.assertNotIn("ptc", second)

        ptc_map = (self.rt.get_conversation(cid)["context"] or {}).get(
            "ptc_by_node") or {}
        self.assertIn(str(first_node), ptc_map)
        self.assertNotIn(str(second["node_id"]), ptc_map)

    def test_corrupt_ptc_map_is_replaced_safely(self):
        cid = self.rt.create_conversation(
            title="损坏上下文", context={"ptc_by_node": "not-a-dict"})
        code = _ptc_code_block(
            "import json\n"
            "r = call_tool('get_task_status', {'task_id': 'T-1'})\n"
            "print(json.dumps({'status': r.get('status')}))"
        )
        provider = _ScriptedProvider([_reply(code), _reply("完成。")])
        result = self.rt.run_ptc_turn(cid, "查状态", provider=provider,
                                      facts={})
        self.assertTrue(result["ok"], result)
        ptc_map = (self.rt.get_conversation(cid)["context"] or {}).get(
            "ptc_by_node")
        self.assertIsInstance(ptc_map, dict)
        self.assertEqual(result["ptc"], ptc_map[str(result["node_id"])])


class PtcMessagesApiTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ptc_messages_")
        self.rt = Runtime(db_path=os.path.join(self.tmp, "rt.sqlite"),
                          artifact_dir=os.path.join(self.tmp, "art"),
                          mcp_client=_FakeMcpClient({
                              "get_task_status": {"ok": True,
                                                  "status": "succeeded"}}))
        self.addCleanup(self._close)
        self._saved_runtime = http_api._RUNTIME
        self.addCleanup(lambda: setattr(http_api, "_RUNTIME",
                                        self._saved_runtime))
        self.srv = http_api.create_server("127.0.0.1", 0, runtime=self.rt)
        self.thread = threading.Thread(target=self.srv.serve_forever,
                                       daemon=True)
        self.thread.start()
        self.addCleanup(self._stop_server)
        self.port = self.srv.server_address[1]

    def _close(self):
        try:
            self.rt.close()
        except Exception:
            pass

    def _stop_server(self):
        try:
            self.srv.shutdown()
        except Exception:
            pass
        try:
            self.srv.server_close()
        except Exception:
            pass

    def _get(self, path):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=15)
        try:
            conn.request("GET", path)
            resp = conn.getresponse()
            return resp.status, json.loads(resp.read().decode("utf-8"))
        finally:
            conn.close()

    def test_messages_attach_ptc_to_assistant_node_only(self):
        code = _ptc_code_block(
            "import json\n"
            "r = call_tool('get_task_status', {'task_id': 'T-1'})\n"
            "print(json.dumps({'status': r.get('status')}))"
        )
        provider = _ScriptedProvider([_reply(code), _reply("任务已完成。")])
        cid = self.rt.create_conversation(title="PTC 历史")
        result = self.rt.run_ptc_turn(cid, "看任务状态", provider=provider,
                                      facts={})
        self.assertTrue(result["ok"], result)

        status, env = self._get("/api/conversations/%s/messages" % cid)
        self.assertEqual(200, status)
        self.assertTrue(env["ok"], env)
        msgs = env["messages"]
        self.assertEqual(2, len(msgs))
        user_msg, assistant_msg = msgs[0], msgs[1]
        self.assertEqual("user", user_msg["role"])
        self.assertNotIn("ptc", user_msg)
        self.assertEqual("assistant", assistant_msg["role"])
        self.assertEqual(result["node_id"], assistant_msg["node_id"])
        self.assertEqual(result["ptc"], assistant_msg["ptc"])
        self.assertEqual({"status": "succeeded"},
                         assistant_msg["ptc"]["summary"])


if __name__ == "__main__":
    unittest.main()
