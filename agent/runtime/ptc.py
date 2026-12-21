# -*- coding: utf-8 -*-
"""agent/runtime/ptc.py —— 程序化工具调用（PTC）运行路径。

与标准模式的区别：
  * 标准模式：模型直接发工具调用，Harness 执行后把**完整结果**回灌模型；
  * PTC 模式：模型先生成一段 Python 程序，程序里通过 `call_tool(name, args)`
    循环/筛选/汇总，只把程序最后 print 的 JSON 摘要回灌模型。

这里的程序在**子进程**里执行，限制可调用工具、超时、限制内置函数；
它不是安全沙箱（课程实验环境），但能防止程序直接碰文件/网络/主进程。
"""

import json
import os
import re
import subprocess
import sys
import tempfile
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
_REPO_ROOT = os.path.dirname(os.path.dirname(_HERE))

PTC_SYSTEM = """你是数据分析 Agent 的 PTC（Programmatic Tool Calling）执行器。
你可以写一段 Python 程序，通过程序组织多次工具调用。

可用工具（只能调用这两个）：
- iter4_reduce_genre(genre: str) -> dict
  任务 2.1：对一个电影类型做 PCA 选维、近邻保留率与测试验收，返回完整报告。
- iter4_cluster_genre(genre: str) -> dict
  任务 3.1：对一个电影类型做 K-Means 选 K、测试评价与边界核查，返回完整报告。

程序运行环境已提供：call_tool(name, args)、compact_report(report)、json、math、statistics、collections、itertools。
其中 compact_report(report) 会把一份完整报告压成任务需要的关键字段摘要，
建议批量任务直接用它构造汇总，避免把完整报告回传给模型。
compact_report 的返回字段：
- 降维：genre, counts{fit,valid,test}, selected_dim, compression_ratio,
  test_retention, test_rmse, status, fallback_candidates, sample_count,
  worst_user_id, worst_retained。
- 聚类：genre, counts{fit,valid,test}, selected_k, validation_silhouette,
  test_silhouette, mean_squared_centroid_distance, need_check_count,
  sample_count, worst_user_id, worst_silhouette。
要求：
1. 只输出一个 ```python 代码块，不要输出代码块以外的文字；
2. 必须用 call_tool 调用工具；只调用上面两个工具；
3. 程序最后用 print(json.dumps(summary, ensure_ascii=False)) 输出汇总；
4. 汇总只保留任务需要的字段，不要把完整报告原样打印；
5. 批量任务必须用循环对十类各调用一次，不要合并成一次调用；
6. 程序要处理单个类型失败的情况（记录 error，继续下一类）；
7. 直接使用 compact_report(report) 的返回值，不要自己遍历或猜测完整报告结构。

单类调用的最小示例：
```python
import json
report = call_tool("iter4_reduce_genre", {"genre": "Action"})
print(json.dumps(compact_report(report), ensure_ascii=False))
```
批量任务在此基础上加循环即可。
"""

_SAFE_BUILTINS = {
    "abs": abs, "all": all, "any": any, "bool": bool, "dict": dict,
    "enumerate": enumerate, "filter": filter, "float": float, "int": int,
    "isinstance": isinstance, "len": len, "list": list, "map": map,
    "max": max, "min": min, "print": print, "range": range, "round": round,
    "set": set, "sorted": sorted, "str": str, "sum": sum, "tuple": tuple,
    "zip": zip, "Exception": Exception, "ValueError": ValueError,
    "KeyError": KeyError, "TypeError": TypeError,
}

_WORKER = r'''# -*- coding: utf-8 -*-
import json
import math
import os
import statistics
import sys
import traceback

import collections
import itertools

try:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
except Exception:
    pass

repo = os.environ.get("PTC_REPO_ROOT")
if repo and repo not in sys.path:
    sys.path.insert(0, repo)
from hadoop.iter4 import tasks

CALLS = []
ALLOWED = set(tasks.TOOL_NAMES)


def call_tool(name, args=None):
    if name not in ALLOWED:
        return {"ok": False, "error": {"code": "USAGE",
                                       "message": "PTC 不允许调用工具：%s" % name}}
    args = dict(args or {})
    started = __import__("time").time()
    result = tasks.run_tool(name, args)
    CALLS.append({
        "name": name,
        "args": args,
        "ok": bool(isinstance(result, dict) and result.get("ok")),
        "elapsed_sec": round(__import__("time").time() - started, 3),
        "result_bytes": len(json.dumps(result, ensure_ascii=False, default=str)),
    })
    return result


def compact_report(report):
    return tasks.compact(report)


SAFE_BUILTINS = __SAFE_BUILTINS__


def _safe_import(name, globals=None, locals=None, fromlist=(), level=0):
    if name.split(".")[0] not in ("json", "math", "statistics",
                                   "collections", "itertools"):
        raise ImportError("PTC 不允许导入模块：%s" % name)
    return __import__(name, globals, locals, fromlist, level)


SAFE_BUILTINS["__import__"] = _safe_import
code_path = sys.argv[1]
with open(code_path, "r", encoding="utf-8") as fh:
    code = fh.read()
env = {"__builtins__": SAFE_BUILTINS, "call_tool": call_tool,
       "compact_report": compact_report,
       "json": json, "math": math, "statistics": statistics,
       "collections": collections, "itertools": itertools,
       "__name__": "__ptc__"}
status = 0
try:
    exec(compile(code, code_path, "exec"), env)
except Exception:
    traceback.print_exc()
    status = 1
finally:
    with open(os.path.join(os.path.dirname(code_path), "calls.json"),
              "w", encoding="utf-8") as fh:
        json.dump(CALLS, fh, ensure_ascii=False)
sys.exit(status)
'''


def _safe_builtins_repr():
    # 子进程里无法直接序列化函数对象，改为在 worker 里按名字重建。
    return "{" + ", ".join('"%s": %s' % (name, name)
                           for name in sorted(_SAFE_BUILTINS)) + "}"


_WORKER = _WORKER.replace("__SAFE_BUILTINS__", _safe_builtins_repr())


def extract_code(text):
    """从模型回答里取 python 代码块；没有围栏时，若像程序则整体返回。"""
    text = text or ""
    blocks = re.findall(r"```(?:python|py)?\s*\n(.*?)```", text, flags=re.S | re.I)
    if blocks:
        return blocks[-1].strip()
    if "call_tool" in text:
        return text.strip()
    return ""


def extract_summary(stdout):
    """从程序 stdout 里取最后一个可解析的 JSON 对象/数组。"""
    text = (stdout or "").strip()
    if not text:
        return None
    decoder = json.JSONDecoder()
    best = None
    best_end = -1
    for index, char in enumerate(text):
        if char not in "[{":
            continue
        try:
            value, end = decoder.raw_decode(text[index:])
        except ValueError:
            continue
        if not isinstance(value, (dict, list)):
            continue
        absolute_end = index + end
        if absolute_end > best_end:
            best = value
            best_end = absolute_end
    return best


def valid_summary(summary):
    """校验 PTC 回传的是 compact_report 摘要，而不是完整报告。"""
    if isinstance(summary, dict) and summary.get("error"):
        return True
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
    for row in rows:
        if not isinstance(row, dict):
            return False
        if row.get("error"):
            continue
        if not row.get("genre"):
            return False
        if "selected_dim" in row or "test_retention" in row:
            if "selected_dim" not in row or "test_retention" not in row:
                return False
            if "candidates" in row or "params" in row:
                return False
        elif "selected_k" in row or "test_silhouette" in row:
            if "selected_k" not in row or "test_silhouette" not in row:
                return False
            if "preferences" in row or "candidates" in row:
                return False
        else:
            return False
    return True


def run_program(code, timeout=900, workdir=None):
    """在子进程里执行 PTC 程序，返回 {ok, summary, calls, stdout, stderr, ...}。"""
    if not (code or "").strip():
        return {"ok": False, "summary": None, "calls": [],
                "stdout": "", "stderr": "空程序", "error": "EMPTY_PROGRAM"}
    workdir = workdir or tempfile.mkdtemp(prefix="ptc-", dir=None)
    os.makedirs(workdir, exist_ok=True)
    program_path = os.path.join(workdir, "program.py")
    worker_path = os.path.join(workdir, "worker.py")
    with open(program_path, "w", encoding="utf-8") as fh:
        fh.write(code)
    with open(worker_path, "w", encoding="utf-8") as fh:
        fh.write(_WORKER)

    env = dict(os.environ)
    env["PTC_REPO_ROOT"] = _REPO_ROOT
    env["PYTHONIOENCODING"] = "utf-8"
    started = time.time()
    try:
        proc = subprocess.run([sys.executable, worker_path, program_path],
                              cwd=workdir, env=env, capture_output=True,
                              timeout=timeout)
        stdout = proc.stdout.decode("utf-8", "replace")
        stderr = proc.stderr.decode("utf-8", "replace")
        returncode = proc.returncode
    except subprocess.TimeoutExpired as exc:
        stdout = (exc.stdout or b"").decode("utf-8", "replace") if exc.stdout else ""
        stderr = (exc.stderr or b"").decode("utf-8", "replace") if exc.stderr else ""
        return {"ok": False, "summary": None, "calls": [],
                "stdout": stdout[-4000:], "stderr": (stderr + "\n程序超时")[-4000:],
                "elapsed_sec": round(time.time() - started, 3),
                "error": "TIMEOUT", "workdir": workdir}

    calls = []
    calls_path = os.path.join(workdir, "calls.json")
    if os.path.isfile(calls_path):
        try:
            with open(calls_path, "r", encoding="utf-8") as fh:
                calls = json.load(fh)
        except Exception:
            calls = []
    summary = extract_summary(stdout)
    ok = returncode == 0 and summary is not None
    return {
        "ok": ok,
        "summary": summary,
        "calls": calls,
        "stdout": stdout[-8000:],
        "stderr": stderr[-4000:],
        "returncode": int(returncode),
        "elapsed_sec": round(time.time() - started, 3),
        "error": None if ok else ("PROGRAM_FAILED" if returncode else "NO_SUMMARY"),
        "workdir": workdir,
    }


def _usage_from_events(events):
    """把一次模型流的 usage 事件累加成 dict。"""
    total = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0,
             "cached_tokens": 0, "reasoning_tokens": 0}
    for event in events:
        if getattr(event, "kind", None) == "usage":
            payload = event.to_dict()
            for key in total:
                total[key] += int(payload.get(key) or 0)
    return total


def _stream(provider, messages, options=None, tools=None):
    """发一次请求并聚合 (text, usage)。"""
    events = list(provider.stream_chat(messages, tools=tools, options=options))
    text = "".join(getattr(event, "text", "") or ""
                   for event in events
                   if getattr(event, "kind", None) == "text_delta")
    return text, _usage_from_events(events)


def run_ptc(provider, task_prompt, system_prompt=None, options=None,
            max_repairs=1, timeout=900, summary_validator=None):
    """跑一轮 PTC：生成程序 → 执行 → 把摘要交给模型写最终回答。

    返回：
      * `usage`：所有模型请求的 token 合计；
      * `model_requests`：模型请求次数（代码生成 + 修复 + 最终回答）；
      * `tool_calls`：程序里实际调用工具的轨迹；
      * `summary` / `final` / `code` / `program`。
    """
    system_prompt = system_prompt or PTC_SYSTEM
    base = [{"role": "system", "content": system_prompt},
            {"role": "user", "content": task_prompt}]
    messages = list(base)
    usage = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0,
             "cached_tokens": 0, "reasoning_tokens": 0}
    requests = 0
    trace = []

    code = ""
    program = None
    for attempt in range(max_repairs + 1):
        text, spent = _stream(provider, messages, options=options)
        requests += 1
        for key in usage:
            usage[key] += spent.get(key, 0)
        trace.append({"phase": "codegen" if attempt == 0 else "repair",
                      "attempt": attempt, "usage": spent,
                      "chars": len(text or "")})
        code = extract_code(text)
        if not code:
            messages += [{"role": "assistant", "content": text or ""},
                         {"role": "user", "content":
                          "没有找到 ```python 代码块。请只输出一个 ```python 代码块。"}]
            continue
        program = run_program(code, timeout=timeout)
        if program.get("ok") and summary_validator is not None:
            try:
                valid = bool(summary_validator(program.get("summary")))
            except Exception:
                valid = False
            if not valid:
                program = dict(program)
                program["ok"] = False
                program["error"] = "SUMMARY_INVALID"
                program["stderr"] = (
                    "程序输出的汇总不合格：没有按 compact_report 的字段输出，"
                    "或包含了完整报告/候选/明细。请只 print compact_report(report) "
                    "的字段（批量时把每类的 compact_report 放进 rows）。")
        if program.get("ok"):
            break
        messages += [
            {"role": "assistant", "content": text or ""},
            {"role": "user", "content":
             "程序执行失败或汇总不合格：\n%s\n请修复后只输出一个 ```python 代码块。"
             % (program.get("stderr") or program.get("error") or "未知错误")},
        ]
    if program is None or not program.get("ok"):
        return {
            "ok": False,
            "final": None,
            "code": code,
            "program": program,
            "summary": (program or {}).get("summary"),
            "tool_calls": (program or {}).get("calls") or [],
            "usage": usage,
            "model_requests": requests,
            "trace": trace,
            "error": {"code": "PTC_FAILED",
                      "message": "PTC 程序未能成功执行"},
        }

    summary = program["summary"]
    final_messages = list(base) + [
        {"role": "assistant", "content": "```python\n%s\n```" % code},
        {"role": "user", "content":
         "程序已执行，汇总结果如下（JSON）：\n%s\n\n"
         "请用中文写最终总结，只依据这份汇总，不要编造数字。"
         % json.dumps(summary, ensure_ascii=False)},
    ]
    final_text, spent = _stream(provider, final_messages, options=options)
    requests += 1
    for key in usage:
        usage[key] += spent.get(key, 0)
    trace.append({"phase": "final", "usage": spent,
                  "chars": len(final_text or "")})
    return {
        "ok": True,
        "final": final_text,
        "code": code,
        "program": program,
        "summary": summary,
        "tool_calls": program.get("calls") or [],
        "usage": usage,
        "model_requests": requests,
        "trace": trace,
        "error": None,
    }
