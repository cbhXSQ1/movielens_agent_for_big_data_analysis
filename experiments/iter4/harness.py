# -*- coding: utf-8 -*-
"""experiments/iter4/harness.py —— 标准模式与 PTC 模式的统一执行器。

标准模式复用仓库的 LangGraph 运行时（`agent.runtime.graph.build_graph`），
但只暴露本次任务的一个单类工具，并让工具结果完整回灌；
PTC 模式走 `agent.runtime.ptc.run_ptc`，由程序循环调用同一个工具。

两种模式使用同一段任务提示词（`prompts.TASKS[...]["prompt"]`）。
"""

import json
import os
import time

from langchain_core.messages import HumanMessage
from langgraph.checkpoint.memory import MemorySaver

from agent import llm
from agent.llm.errors import (HTTP_ERROR, ModelError, NETWORK_UNREACHABLE,
                              RATE_LIMITED, TIMEOUT, UPSTREAM_ERROR)
from agent.runtime.artifacts import ArtifactStore
from agent.runtime.graph import build_graph
from agent.runtime.ptc import PTC_SYSTEM, run_ptc
from agent.runtime.tool_exec import LocalToolBackend

from . import prompts

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RUN_DIR = os.path.join(REPO_ROOT, "experiments", "iter4", "runs")
ARTIFACT_DIR = os.path.join(REPO_ROOT, "var", "iter4", "artifacts")

#: 标准模式要让模型看到完整报告，故放宽工具结果回灌上限与步数上限。
TOOL_RESULT_LIMIT = 30000
MAX_STEPS = 16
MAX_SECONDS = 1800

#: 可重试的模型错误（网络抖动 / 超时 / 限流 / 上游 5xx）。
TRANSIENT_CODES = {NETWORK_UNREACHABLE, TIMEOUT, RATE_LIMITED,
                   UPSTREAM_ERROR, HTTP_ERROR}


class RetryingProvider(object):
    """包一层重试：只在**还没产出任何事件**时重试，避免重复文本/工具调用。"""

    def __init__(self, inner, attempts=4, base_delay=3.0):
        self._inner = inner
        self._attempts = max(1, int(attempts))
        self._base_delay = float(base_delay)
        self.retries = 0

    def stream_chat(self, messages, tools=None, options=None):
        for attempt in range(self._attempts):
            produced = False
            try:
                for event in self._inner.stream_chat(messages, tools=tools,
                                                     options=options):
                    produced = True
                    yield event
                return
            except ModelError as exc:
                if (produced or exc.code not in TRANSIENT_CODES
                        or attempt >= self._attempts - 1):
                    raise
                self.retries += 1
                time.sleep(self._base_delay * (attempt + 1))


def load_provider(config_path=None, model=None):
    """从 config/llm.providers.json 装一个真实 provider（不打印密钥）。"""
    path = config_path or os.path.join(REPO_ROOT, "config", "llm.providers.json")
    with open(path, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    providers = data.get("providers") or {}
    if not providers:
        raise RuntimeError("provider 配置为空：%s" % path)
    _name, first = next(iter(providers.items()))
    base = str(first.get("api_base") or "")
    os.environ["AGENT_LLM_SUPPORTED"] = "1"
    os.environ["AGENT_LLM_ENABLED"] = "1"
    os.environ["AGENT_LLM_API_BASE"] = base
    os.environ["AGENT_LLM_API_KEY"] = str(first.get("api_key") or "")
    os.environ["AGENT_LLM_MODEL"] = str(model or first.get("model") or "")
    os.environ["AGENT_LLM_PROVIDER"] = (
        "opencode" if "opencode.ai" in base.lower() else "openai")
    os.environ.setdefault("AGENT_LLM_MODE", "always")
    os.environ.setdefault("AGENT_LLM_TIMEOUT", "600")
    os.environ.setdefault("AGENT_LLM_MAX_TOKENS", "0")
    os.environ.setdefault("AGENT_LLM_TEMPERATURE", "0")
    config = llm.load()
    if not config.usable:
        raise RuntimeError("模型配置不可用（检查 api_base / api_key / model）")
    return RetryingProvider(llm.build_provider(config)), config


def _empty_usage():
    return {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0,
            "cached_tokens": 0, "reasoning_tokens": 0}


def run_standard(task_key, provider, model="unknown", options=None):
    """标准模式：模型直接调用单类工具，Harness 把完整报告回灌。"""
    meta = prompts.TASKS[task_key]
    started = time.time()
    artifacts = ArtifactStore(os.path.join(ARTIFACT_DIR, "%s-standard"
                                           % task_key))
    graph = build_graph(
        provider, LocalToolBackend(), artifacts, MemorySaver(), {},
        system_prompt=prompts.STANDARD_SYSTEM,
        tool_names=[meta["tool"]],
        tool_result_limit=TOOL_RESULT_LIMIT,
        max_steps=MAX_STEPS,
        options=options)
    state = {
        "messages": [HumanMessage(content=meta["prompt"])],
        "steps": [], "calls": 0, "plan_retries": 0, "final_retries": 0,
        "usage": {}, "model_requests": 0,
        "deadline": time.time() + MAX_SECONDS,
        "question": meta["prompt"],
        "conversation_id": "iter4-%s-standard" % task_key,
        "limit_reached": False, "blocked": None, "final": None, "error": None,
    }
    error = None
    try:
        result = graph.invoke(state, {"configurable": {
            "thread_id": "iter4-%s-standard-%d" % (task_key, int(started))}})
    except Exception as exc:                       # 运行时异常如实记录
        result = {"error": {"code": "RUNTIME_ERROR",
                            "message": "%s: %s" % (type(exc).__name__, exc)}}
    steps = list(result.get("steps") or [])
    if result.get("error"):
        error = result["error"]
    elif result.get("limit_reached"):
        error = {"code": "LOOP_LIMIT", "message": "达到步数/时长上限"}
    record = {
        "task": task_key,
        "task_id": meta["task"],
        "mode": "standard",
        "model": model,
        "prompt": meta["prompt"],
        "system_prompt": prompts.STANDARD_SYSTEM,
        "ok": error is None,
        "error": error,
        "usage": result.get("usage") or _empty_usage(),
        "model_requests": int(result.get("model_requests") or 0),
        "tool_call_count": len(steps),
        "tool_calls": [{"tool": note.get("tool"), "ok": note.get("ok")}
                       for note in steps],
        "final": result.get("final") or "",
        "elapsed_sec": round(time.time() - started, 3),
        "expected_tool_calls": 1 if not meta["batch"] else len(meta["genres"]),
        "expected_genres": list(meta["genres"]),
    }
    return record


def _valid_summary(task_key, summary):
    """检查 PTC 程序输出是不是 compact_report 的字段，而不是完整报告。"""
    meta = prompts.TASKS[task_key]
    if isinstance(summary, dict) and isinstance(summary.get("rows"), list):
        rows = summary["rows"]
    elif isinstance(summary, dict):
        rows = [summary]
    elif isinstance(summary, list):
        rows = summary
    else:
        return False
    if not rows:
        return False
    if meta["batch"] and len(rows) != len(meta["genres"]):
        return False
    for row in rows:
        if not isinstance(row, dict) or not row.get("genre"):
            return False
        if "reduce" in task_key:
            if "selected_dim" not in row or "test_retention" not in row:
                return False
            if ("worst_user_id" not in row
                    and not isinstance(row.get("worst_user"), dict)):
                return False
            if "candidates" in row or "params" in row:
                return False
        else:
            if "selected_k" not in row or "test_silhouette" not in row:
                return False
            if "preferences" in row or "candidates" in row:
                return False
    return True


def run_ptc_mode(task_key, provider, model="unknown", options=None):
    """PTC 模式：模型生成程序，程序循环调用工具，只回摘要。"""
    meta = prompts.TASKS[task_key]
    started = time.time()
    try:
        result = run_ptc(provider, meta["prompt"], system_prompt=PTC_SYSTEM,
                         options=options, timeout=MAX_SECONDS,
                         summary_validator=lambda summary: _valid_summary(
                             task_key, summary))
    except Exception as exc:                       # 网络/网关异常：记失败，继续下一组
        result = {"ok": False, "error": {
            "code": getattr(exc, "code", type(exc).__name__),
            "message": "%s: %s" % (type(exc).__name__, exc)},
            "usage": _empty_usage(), "model_requests": 0, "tool_calls": [],
            "final": "", "code": "", "summary": None,
            "program": {"stdout": "", "stderr": ""}, "trace": []}
    record = {
        "task": task_key,
        "task_id": meta["task"],
        "mode": "ptc",
        "model": model,
        "prompt": meta["prompt"],
        "system_prompt": PTC_SYSTEM,
        "ok": bool(result.get("ok")),
        "error": result.get("error"),
        "usage": result.get("usage") or _empty_usage(),
        "model_requests": int(result.get("model_requests") or 0),
        "tool_call_count": len(result.get("tool_calls") or []),
        "tool_calls": result.get("tool_calls") or [],
        "final": result.get("final") or "",
        "code": result.get("code") or "",
        "summary": result.get("summary"),
        "program_stdout": ((result.get("program") or {}).get("stdout") or "")[-4000:],
        "program_stderr": ((result.get("program") or {}).get("stderr") or "")[-2000:],
        "trace": result.get("trace") or [],
        "repairs": sum(1 for item in (result.get("trace") or [])
                       if item.get("phase") == "repair"),
        "elapsed_sec": round(time.time() - started, 3),
        "expected_tool_calls": 1 if not meta["batch"] else len(meta["genres"]),
        "expected_genres": list(meta["genres"]),
    }
    return record


def run_one(task_key, mode, provider, model="unknown", options=None):
    if mode == "standard":
        return run_standard(task_key, provider, model=model, options=options)
    if mode == "ptc":
        return run_ptc_mode(task_key, provider, model=model, options=options)
    raise ValueError("未知模式：%s" % mode)


def save_record(record, folder=None, suffix=""):
    folder = folder or RUN_DIR
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, "%s__%s%s.json"
                        % (record["task"], record["mode"], suffix))
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(record, fh, ensure_ascii=False, indent=2)
    return path


def summarize(records):
    """把 8 组记录压成一张对照表（报告与命令行共用）。"""
    rows = []
    for rec in records:
        usage = rec.get("usage") or {}
        rows.append({
            "task": rec["task"],
            "task_id": rec.get("task_id"),
            "mode": rec["mode"],
            "ok": rec.get("ok"),
            "prompt_tokens": usage.get("prompt_tokens", 0),
            "completion_tokens": usage.get("completion_tokens", 0),
            "total_tokens": usage.get("total_tokens", 0),
            "model_requests": rec.get("model_requests", 0),
            "tool_calls": rec.get("tool_call_count", 0),
            "expected_tool_calls": rec.get("expected_tool_calls"),
            "elapsed_sec": rec.get("elapsed_sec"),
        })
    # 同任务两模式并排，给节省率
    by_task = {}
    for row in rows:
        by_task.setdefault(row["task"], {})[row["mode"]] = row
    for task, pair in by_task.items():
        standard = pair.get("standard", {})
        ptc = pair.get("ptc", {})
        total_s = standard.get("total_tokens") or 0
        total_p = ptc.get("total_tokens") or 0
        if total_s and total_p:
            pair["saving"] = {
                "task": task,
                "standard_total": total_s,
                "ptc_total": total_p,
                "saved": total_s - total_p,
                "saving_ratio": round((total_s - total_p) / float(total_s), 4),
            }
    return {"rows": rows,
            "savings": [v["saving"] for v in by_task.values()
                        if "saving" in v]}
