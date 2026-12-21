# -*- coding: utf-8 -*-
"""mcpserver/ptc.py —— 服务端程序化工具调用（PTC）运行器。

与普通工具调用的区别：
  * 普通模式：Agent 把每一次工具调用的完整结果回灌给模型；
  * PTC 模式：程序在 Hadoop 虚拟机内的**子进程**里运行，通过 `call_tool(name, args)`
    桥循环/筛选/汇总多次 Hadoop MCP 工具调用，只把程序最后 print 的 JSON 摘要
    回传给 Agent。

安全边界（课程实验环境，不是强沙箱，但足以挡住程序直接碰文件/网络/主进程）：
  * 子进程用受限内置函数执行，不允许 `open` / `eval` / `exec` 等；
  * 只允许导入 json / math / statistics / collections / itertools；
  * 可调用工具名只取 `tools.py` 的 `TOOLS`（排除 `ptc_run_program` 自身，防止递归）；
    越权或未知工具名返回结构化 `USAGE` 错误信封；
  * 子进程有超时，超时立即终止并返回 `PTC_TIMEOUT` 结构化错误。

子进程协议（JSON 行，stdin/stdout）：
  子进程 -> 父进程：{"type":"call","id":1,"name":"...","args":{...}}
  父进程 -> 子进程：{"type":"result","id":1,"result":{...信封...}}
  子进程 -> 父进程：{"type":"done","ok":true,"stdout":"...","stderr":"..."}
程序自己的 print 输出被重定向捕获，不会污染协议通道。

返回形状（`run_ptc_program`）与 MCP 信封约定对齐：
    {"ok": bool, "summary": ..., "stdout": "...", "stderr": "...",
     "tool_calls": [{"name","args","ok","elapsed_sec","result_bytes"}, ...],
     "elapsed_sec": number, "error": {"code","message"} or null}
处理器 `handle_ptc_run_program` 按分派层约定：成功返回业务字段，失败抛
`contract.StructuredError`，由 `dispatch.call_tool` 统一包成失败信封。
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time

from . import contract, dispatch
from .contract import (
    CODE_INTERNAL_ERROR,
    CODE_PTC_NO_SUMMARY,
    CODE_PTC_PROGRAM_FAILED,
    CODE_PTC_TIMEOUT,
    CODE_USAGE,
    StructuredError,
    envelope_error,
)
from .tools import tool_names

#: 本工具自己的名字；程序里不允许递归调用它。
SELF_TOOL_NAME = "ptc_run_program"

#: 默认超时（秒），与工具表默认值保持一致。
DEFAULT_TIMEOUT_SEC = 300

#: 允许程序导入的模块（只看顶层模块名）。
ALLOWED_IMPORTS = frozenset(("json", "math", "statistics", "collections", "itertools"))

#: 输出保留上限（超出只留尾部，避免把巨型输出塞回调用方）。
STDOUT_LIMIT = 8000
STDERR_LIMIT = 4000

#: 工具调用轨迹里 args 的展示上限（避免异常大参数撑爆返回）。
ARGS_LIMIT_CHARS = 2000


# ---------------------------------------------------------------------------
# 可用工具集合（排除自身，防递归）
# ---------------------------------------------------------------------------

def allowed_tool_names():
    """PTC 程序可经 `call_tool` 调用的工具名：工具表全部能力减去本工具自身。"""
    return frozenset(name for name in tool_names() if name != SELF_TOOL_NAME)


# ---------------------------------------------------------------------------
# 子进程 worker 源码
# ---------------------------------------------------------------------------

_WORKER = r'''# -*- coding: utf-8 -*-
import builtins as _builtins
import collections
import contextlib
import io
import itertools
import json
import math
import statistics
import sys
import traceback

try:
    sys.stdin.reconfigure(encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
except Exception:
    pass

_REAL_OUT = sys.stdout
_REAL_IN = sys.stdin
_CALL_ID = 0

_SAFE_NAMES = (
    "abs", "all", "any", "bool", "chr", "dict", "divmod", "enumerate",
    "filter", "float", "format", "frozenset", "int", "isinstance", "len",
    "list", "map", "max", "min", "ord", "pow", "print", "range", "repr",
    "reversed", "round", "set", "slice", "sorted", "str", "sum", "tuple",
    "zip",
    "Exception", "ValueError", "TypeError", "KeyError", "IndexError",
    "ZeroDivisionError", "RuntimeError", "StopIteration",
)


def _send(msg):
    _REAL_OUT.write(json.dumps(msg, ensure_ascii=False) + "\n")
    _REAL_OUT.flush()


def _recv():
    line = _REAL_IN.readline()
    if not line:
        raise RuntimeError("PTC 父进程连接已断开")
    return json.loads(line)


def call_tool(name, args=None):
    global _CALL_ID
    if not isinstance(name, str) or not name:
        raise ValueError("工具名必须是非空字符串")
    if args is None:
        args = {}
    if not isinstance(args, dict):
        raise TypeError("工具参数必须是 dict")
    _CALL_ID += 1
    call_id = _CALL_ID
    _send({"type": "call", "id": call_id, "name": name, "args": args})
    resp = _recv()
    if (not isinstance(resp, dict) or resp.get("type") != "result"
            or resp.get("id") != call_id):
        raise RuntimeError("PTC 工具桥返回了非法响应")
    return resp.get("result")


# 受限内置函数：只暴露白名单里的名字；__import__ 换成只允许白名单模块的版本。
SAFE_BUILTINS = {name: getattr(_builtins, name) for name in _SAFE_NAMES}


def _safe_import(name, globals=None, locals=None, fromlist=(), level=0):
    root = str(name or "").split(".")[0]
    if root not in ("json", "math", "statistics", "collections", "itertools"):
        raise ImportError("PTC 不允许导入模块：%s" % name)
    if level not in (0, None):
        raise ImportError("PTC 不允许相对导入：%s" % name)
    return _builtins.__import__(name, globals, locals, fromlist, level)


SAFE_BUILTINS["__import__"] = _safe_import

code_path = sys.argv[1]
with open(code_path, "r", encoding="utf-8") as fh:
    code = fh.read()

env = {
    "__builtins__": dict(SAFE_BUILTINS),
    "__name__": "__ptc__",
    "call_tool": call_tool,
    "json": json,
    "math": math,
    "statistics": statistics,
    "collections": collections,
    "itertools": itertools,
}
out_buf = io.StringIO()
err_buf = io.StringIO()
ok = True
try:
    with contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
        exec(compile(code, code_path, "exec"), env)
except BaseException:
    ok = False
    err_buf.write(traceback.format_exc())
try:
    _send({"type": "done", "ok": ok, "stdout": out_buf.getvalue(),
           "stderr": err_buf.getvalue()})
except Exception:
    pass
sys.exit(0 if ok else 1)
'''


# ---------------------------------------------------------------------------
# 摘要提取与结构化结果小工具
# ---------------------------------------------------------------------------

def extract_summary(stdout):
    """从程序 stdout 里取最后一个可解析的 JSON 对象/数组；没有返回 None。"""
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


def _last_line(text):
    lines = [line.strip() for line in (text or "").splitlines() if line.strip()]
    if not lines:
        return ""
    line = lines[-1]
    return line[:400]


def _result(ok, started, summary=None, stdout="", stderr="", tool_calls=None,
            error=None):
    return {
        "ok": bool(ok),
        "summary": summary,
        "stdout": stdout or "",
        "stderr": stderr or "",
        "tool_calls": list(tool_calls or []),
        "elapsed_sec": round(time.time() - started, 3),
        "error": error,
    }


def _error(code, message):
    return {"code": code, "message": message}


def _execute_tool_call(name, args, ctx, allowed):
    """执行程序发起的一次工具调用；越权/未知工具名返回结构化 USAGE 信封。"""
    if not isinstance(name, str) or not name or name not in allowed:
        if name == SELF_TOOL_NAME:
            message = ("PTC 不允许递归调用 %s：程序只能调用 Hadoop MCP 工具表里的其他工具"
                       % SELF_TOOL_NAME)
        else:
            message = ("PTC 不允许调用工具：%r（只能调用 Hadoop MCP 工具表里除 %s 之外的工具）"
                       % (name, SELF_TOOL_NAME))
        return envelope_error(
            CODE_USAGE, message,
            suggested_action="检查工具名是否在 Hadoop MCP 工具表中，且不要递归调用 ptc_run_program。",
            tool=name if isinstance(name, str) else repr(name))
    if not isinstance(args, dict):
        return envelope_error(
            CODE_USAGE,
            "调用工具 %s 时参数必须是对象（键值对），收到 %s"
            % (name, type(args).__name__),
            suggested_action="用 call_tool(name, {...}) 传入字典参数。",
            tool=name)
    try:
        return dispatch.call_tool(name, args, ctx)
    except Exception as exc:                      # noqa: BLE001 —— 兜底不得吞掉信息
        return envelope_error(
            CODE_INTERNAL_ERROR,
            "能力 %s 执行时出现未预期的错误：%s: %s"
            % (name, type(exc).__name__, exc))


def _record_args(args):
    """轨迹里保留原始参数；非 JSON 或过大时退化为安全表示。"""
    try:
        text = json.dumps(args, ensure_ascii=False, default=str)
    except Exception:
        return {"_repr": repr(args)[:ARGS_LIMIT_CHARS]}
    if len(text) > ARGS_LIMIT_CHARS:
        return {"_truncated_json": text[:ARGS_LIMIT_CHARS]}
    try:
        return json.loads(text)
    except ValueError:
        return {"_repr": repr(args)[:ARGS_LIMIT_CHARS]}


# ---------------------------------------------------------------------------
# 执行入口
# ---------------------------------------------------------------------------

def run_ptc_program(code, timeout_sec=DEFAULT_TIMEOUT_SEC, ctx=None):
    """在子进程里执行一段 PTC Python 程序，返回结构化结果。

    程序通过 `call_tool(name, args)` 发起工具调用；父进程用
    `dispatch.call_tool(name, args, ctx)` 执行并回传信封。只有白名单工具可调，
    且 `ptc_run_program` 自身被排除（防递归）。
    """
    started = time.time()
    if not isinstance(code, str) or not code.strip():
        return _result(False, started,
                       error=_error(CODE_USAGE, "PTC 程序不能为空"))

    try:
        timeout = float(timeout_sec)
    except (TypeError, ValueError):
        return _result(False, started,
                       error=_error(CODE_USAGE,
                                    "timeout_sec 需要数值，收到 %r" % (timeout_sec,)))
    if timeout <= 0:
        return _result(False, started,
                       error=_error(CODE_USAGE,
                                    "timeout_sec 必须大于 0，收到 %r" % (timeout_sec,)))

    allowed = allowed_tool_names()
    workdir = tempfile.mkdtemp(prefix="mcp-ptc-")
    program_path = os.path.join(workdir, "program.py")
    worker_path = os.path.join(workdir, "worker.py")
    try:
        with open(program_path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(code)
        with open(worker_path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(_WORKER)

        env = dict(os.environ)
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUTF8"] = "1"
        try:
            proc = subprocess.Popen(
                [sys.executable, worker_path, program_path],
                cwd=workdir, env=env,
                stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, text=True, encoding="utf-8",
                errors="replace")
        except Exception as exc:                  # noqa: BLE001 —— 起不来如实回报
            return _result(False, started,
                           error=_error(CODE_PTC_PROGRAM_FAILED,
                                        "无法启动 PTC 子进程：%s: %s"
                                        % (type(exc).__name__, exc)))

        timed_out = {"flag": False}

        def _kill_child():
            timed_out["flag"] = True
            try:
                proc.kill()
            except Exception:
                pass

        timer = threading.Timer(timeout, _kill_child)
        timer.daemon = True
        timer.start()

        tool_calls = []
        done_msg = None
        stderr_tail = ""
        timeout_sec_shown = ("%g" % timeout)
        try:
            while True:
                try:
                    line = proc.stdout.readline()
                except Exception:
                    line = ""
                if not line:
                    break
                try:
                    msg = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(msg, dict):
                    continue
                if msg.get("type") == "call":
                    call_name = msg.get("name")
                    call_args = msg.get("args")
                    if call_args is None:
                        call_args = {}
                    call_started = time.time()
                    result = _execute_tool_call(call_name, call_args, ctx, allowed)
                    if not isinstance(result, dict):
                        result = envelope_error(
                            CODE_INTERNAL_ERROR,
                            "能力 %s 返回了非字典结果" % (call_name,))
                    call_elapsed = round(time.time() - call_started, 3)
                    try:
                        result_bytes = len(json.dumps(
                            result, ensure_ascii=False, default=str).encode("utf-8"))
                    except Exception:
                        result_bytes = 0
                    tool_calls.append({
                        "name": call_name,
                        "args": _record_args(call_args),
                        "ok": bool(result.get("ok")),
                        "elapsed_sec": call_elapsed,
                        "result_bytes": result_bytes,
                    })
                    try:
                        proc.stdin.write(json.dumps(
                            {"type": "result", "id": msg.get("id"),
                             "result": result},
                            ensure_ascii=False, default=str) + "\n")
                        proc.stdin.flush()
                    except Exception:
                        break
                elif msg.get("type") == "done":
                    done_msg = msg
                    break
        finally:
            timer.cancel()
            try:
                proc.stdin.close()
            except Exception:
                pass
            if proc.poll() is None:
                try:
                    proc.wait(timeout=10)
                except Exception:
                    try:
                        proc.kill()
                    except Exception:
                        pass
                    try:
                        proc.wait(timeout=5)
                    except Exception:
                        pass
            try:
                stderr_tail = (proc.stderr.read() or "")[-STDERR_LIMIT:]
            except Exception:
                stderr_tail = ""

        if timed_out["flag"]:
            return _result(
                False, started, tool_calls=tool_calls,
                stdout=((done_msg or {}).get("stdout") or "")[-STDOUT_LIMIT:],
                stderr=("PTC 程序运行超过 %s 秒，子进程已终止" % timeout_sec_shown),
                error=_error(
                    CODE_PTC_TIMEOUT,
                    "PTC 程序运行超时（超过 %s 秒），子进程已终止" % timeout_sec_shown))

        if done_msg is None:
            detail = _last_line(stderr_tail)
            message = "PTC 子进程异常退出（退出码 %s）" % proc.returncode
            if detail:
                message += "：" + detail
            return _result(
                False, started, tool_calls=tool_calls,
                stderr=stderr_tail[-STDERR_LIMIT:],
                error=_error(CODE_PTC_PROGRAM_FAILED, message))

        stdout = done_msg.get("stdout") or ""
        stderr = done_msg.get("stderr") or ""
        if stderr_tail.strip():
            stderr = stderr + ("\n" if stderr and not stderr.endswith("\n") else "") + stderr_tail
        program_ok = bool(done_msg.get("ok"))
        summary = extract_summary(stdout) if program_ok else None

        if not program_ok:
            detail = _last_line(stderr)
            message = "PTC 程序执行失败"
            if detail:
                message += "：" + detail
            return _result(
                False, started, tool_calls=tool_calls,
                stdout=stdout[-STDOUT_LIMIT:], stderr=stderr[-STDERR_LIMIT:],
                error=_error(CODE_PTC_PROGRAM_FAILED, message))

        if summary is None:
            return _result(
                False, started, tool_calls=tool_calls,
                stdout=stdout[-STDOUT_LIMIT:], stderr=stderr[-STDERR_LIMIT:],
                error=_error(
                    CODE_PTC_NO_SUMMARY,
                    "PTC 程序没有输出合法的 JSON 摘要（最后需 print 一个 JSON 对象或数组）"))

        return _result(
            True, started, summary=summary, tool_calls=tool_calls,
            stdout=stdout[-STDOUT_LIMIT:], stderr=stderr[-STDERR_LIMIT:],
            error=None)
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


# ---------------------------------------------------------------------------
# 分派层处理器（dispatch.load_handlers 从 HANDLERS 取）
# ---------------------------------------------------------------------------

def handle_ptc_run_program(args, ctx=None):
    """工具 ptc_run_program 的处理器：成功回业务字段，失败抛结构化错误。"""
    result = run_ptc_program(
        args.get("code") or "",
        args.get("timeout_sec") or DEFAULT_TIMEOUT_SEC,
        ctx)
    if result.get("ok"):
        return {
            "summary": result.get("summary"),
            "stdout": result.get("stdout") or "",
            "stderr": result.get("stderr") or "",
            "tool_calls": result.get("tool_calls") or [],
            "elapsed_sec": result.get("elapsed_sec"),
            "error": None,
        }
    err = result.get("error") or {}
    raise StructuredError(
        err.get("code") or CODE_PTC_PROGRAM_FAILED,
        err.get("message") or "PTC 程序执行失败",
        summary=result.get("summary"),
        stdout=result.get("stdout") or "",
        stderr=result.get("stderr") or "",
        tool_calls=result.get("tool_calls") or [],
        elapsed_sec=result.get("elapsed_sec"))


HANDLERS = {
    SELF_TOOL_NAME: handle_ptc_run_program,
}
