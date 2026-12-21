# -*- coding: utf-8 -*-
"""experiments/iter4/fake_provider.py —— 不联网的脚本化模型（dry-run 用）。

它按任务/模式预置响应：
  * 标准模式：第一条响应发 1 次或 10 次工具调用，第二条写最终总结；
  * PTC 模式：第一条响应给一段 Python 程序，第二条根据程序摘要写总结。

用途：在真跑之前验证 8 组流程、Token 统计、工具调用次数与落盘格式。
"""

from agent.llm.events import StreamEnd, TextDelta, ToolCall, Usage

from . import prompts


def _usage(prompt, completion):
    return Usage(prompt_tokens=prompt, completion_tokens=completion)


def _tool_calls(tool, genres):
    return [ToolCall(tool, {"genre": g}, call_id="call_%02d" % i)
            for i, g in enumerate(genres)]


def _final_text(task, mode):
    meta = prompts.TASKS[task]
    return ("（假模型 dry-run）已按 %s 模式完成 %s：%s 共 %d 个类型。"
            "真实数字见工具返回；本段只用于验证流程与 Token 统计。"
            % (mode, meta["task"], meta["tool"], len(meta["genres"])))


def _ptc_code(task):
    meta = prompts.TASKS[task]
    tool = meta["tool"]
    genres = meta["genres"]
    if "reduce" in task:
        pick = '''        rows.append({
            "genre": genre,
            "counts": report.get("counts"),
            "selected_dim": report.get("selected_dim"),
            "compression_ratio": report.get("compression_ratio"),
            "test_retention": report.get("test", {}).get("retention"),
            "test_rmse": report.get("test", {}).get("rmse"),
            "status": report.get("test", {}).get("status"),
            "fallback_candidates": report.get("fallback_candidates"),
            "sample_count": report.get("sample", {}).get("count"),
            "worst_user_id": report.get("sample", {}).get("worst_user_id"),
            "worst_retained": report.get("sample", {}).get("worst_retained"),
        })
'''
    else:
        pick = '''        rows.append({
            "genre": genre,
            "counts": report.get("counts"),
            "selected_k": report.get("selected_k"),
            "validation_silhouette": report.get("validation_silhouette"),
            "test_silhouette": report.get("test", {}).get("silhouette"),
            "mean_squared_centroid_distance":
                report.get("test", {}).get("mean_squared_centroid_distance"),
            "need_check_count": report.get("check", {}).get("need_check_count"),
            "sample_count": report.get("check", {}).get("sample_count"),
            "worst_user_id": report.get("check", {}).get("worst_user_id"),
            "worst_silhouette": report.get("check", {}).get("worst_silhouette"),
        })
'''
    return (
        "```python\n"
        "import json\n"
        "genres = %r\n"
        "rows = []\n"
        "for genre in genres:\n"
        "    report = call_tool(%r, {\"genre\": genre})\n"
        "    if not report.get(\"ok\"):\n"
        "        rows.append({\"genre\": genre, \"error\": report.get(\"error\")})\n"
        "        continue\n"
        "%s"
        "print(json.dumps(rows, ensure_ascii=False))\n"
        "```\n" % (list(genres), tool, pick)
    )


class ScriptedProvider(object):
    """按脚本产出事件；`requests` 记录每次请求，便于断言。"""

    def __init__(self, responses):
        self._responses = list(responses)
        self._cursor = 0
        self.requests = []

    def stream_chat(self, messages, tools=None, options=None):
        self.requests.append({"messages": messages, "tools": tools})
        if self._cursor < len(self._responses):
            events = self._responses[self._cursor]
            self._cursor += 1
        else:
            events = [TextDelta("（假模型）脚本已用尽"),
                      _usage(10, 5), StreamEnd()]
        return iter(events)

    @classmethod
    def for_task(cls, task, mode):
        meta = prompts.TASKS[task]
        if mode == "standard":
            first = _tool_calls(meta["tool"], meta["genres"])
            first += [_usage(800 if meta["batch"] else 500,
                             300 if meta["batch"] else 80),
                      StreamEnd("tool_calls")]
            second = [TextDelta(_final_text(task, "标准")),
                      _usage(18000 if meta["batch"] else 1800, 600),
                      StreamEnd("stop")]
            return cls([first, second])
        first = [TextDelta(_ptc_code(task)), _usage(1200, 500), StreamEnd("stop")]
        second = [TextDelta(_final_text(task, "PTC")),
                  _usage(1500, 400), StreamEnd("stop")]
        return cls([first, second])
