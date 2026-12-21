# -*- coding: utf-8 -*-
"""experiments/iter4/run.py —— 跑 8 组对照实验并落盘。

用法（在仓库根执行）：

    # 1) 先用假模型把 8 组流程跑通（工具仍是真跑，不花模型 token）
    .venv\\Scripts\\python.exe -m experiments.iter4.run --dry-run

    # 2) 真跑（用 config/llm.providers.json 的 deepseek-v4.1-flash）
    .venv\\Scripts\\python.exe -m experiments.iter4.run

    # 只跑某一组 / 某一模式
    .venv\\Scripts\\python.exe -m experiments.iter4.run --tasks reduce_batch --modes ptc
"""

import argparse
import json
import os
import sys
import time

from . import harness, prompts
from .fake_provider import ScriptedProvider


def _print(text):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    print(text)


def _table(summary):
    lines = [
        "%-16s %-8s %8s %8s %8s %6s %6s %8s" % (
            "task", "mode", "prompt", "completion", "total",
            "reqs", "calls", "elapsed"),
    ]
    for row in summary["rows"]:
        lines.append("%-16s %-8s %8d %8d %8d %6d %6d %8.1f" % (
            row["task"], row["mode"], row["prompt_tokens"],
            row["completion_tokens"], row["total_tokens"],
            row["model_requests"], row["tool_calls"],
            row["elapsed_sec"] or 0.0))
    if summary["savings"]:
        lines.append("")
        lines.append("%-16s %10s %10s %8s" % (
            "task", "standard", "ptc", "saving"))
        for item in summary["savings"]:
            lines.append("%-16s %10d %10d %7.1f%%" % (
                item["task"], item["standard_total"], item["ptc_total"],
                item["saving_ratio"] * 100.0))
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description="迭代四：标准 vs PTC 对照实验")
    parser.add_argument("--tasks", nargs="*", default=list(prompts.TASK_ORDER),
                        choices=list(prompts.TASK_ORDER))
    parser.add_argument("--modes", nargs="*", default=["standard", "ptc"],
                        choices=["standard", "ptc"])
    parser.add_argument("--dry-run", action="store_true",
                        help="用脚本化假模型；工具仍真实执行")
    parser.add_argument("--repeat", type=int, default=1,
                        help="每组重复次数（默认 1）")
    parser.add_argument("--model", default=None, help="覆盖模型名")
    parser.add_argument("--provider-config", default=None,
                        help="provider 配置路径（默认 config/llm.providers.json）")
    parser.add_argument("--output", default=None, help="记录目录")
    args = parser.parse_args(argv)

    # 数据准备只做一次
    from hadoop.iter4 import tasks
    prepared = tasks.prepare()
    _print("数据准备：%s" % json.dumps(prepared.get("counts"), ensure_ascii=False))

    provider = None
    model = args.model or "dry-run-scripted"
    if not args.dry_run:
        provider, config = harness.load_provider(args.provider_config,
                                                 model=args.model)
        model = config.base.model

    records = []
    started = time.time()
    for task_key in args.tasks:
        for mode in args.modes:
            for repeat in range(max(1, args.repeat)):
                active = provider
                if args.dry_run:
                    active = ScriptedProvider.for_task(task_key, mode)
                _print("跑 %s / %s%s ..." % (
                    task_key, mode,
                    "" if args.repeat == 1 else " / #%d" % (repeat + 1)))
                record = harness.run_one(task_key, mode, active, model=model)
                record["repeat"] = repeat
                record["dry_run"] = bool(args.dry_run)
                suffix = ("__r%d" % (repeat + 1)
                          if args.repeat > 1 else "")
                path = harness.save_record(record, folder=args.output,
                                           suffix=suffix)
                records.append(record)
                _print("  ok=%s tokens=%s requests=%s calls=%s -> %s" % (
                    record["ok"],
                    (record.get("usage") or {}).get("total_tokens"),
                    record.get("model_requests"),
                    record.get("tool_call_count"), path))

    summary = harness.summarize(records)
    summary["dry_run"] = bool(args.dry_run)
    summary["model"] = model
    summary["elapsed_sec"] = round(time.time() - started, 3)
    out_dir = args.output or harness.RUN_DIR
    os.makedirs(out_dir, exist_ok=True)
    summary_path = os.path.join(out_dir, "summary.json")
    with open(summary_path, "w", encoding="utf-8") as fh:
        json.dump(summary, fh, ensure_ascii=False, indent=2)
    _print("")
    _print(_table(summary))
    _print("")
    _print("汇总已写入 %s" % summary_path)
    return 0 if all(r.get("ok") for r in records) else 1


if __name__ == "__main__":
    raise SystemExit(main())
