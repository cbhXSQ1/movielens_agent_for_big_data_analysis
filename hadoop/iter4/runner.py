# -*- coding: utf-8 -*-
"""iter4/runner.py —— 迭代四任务库的命令行入口。

用法（在仓库根执行）：

    .venv\\Scripts\\python.exe -m hadoop.iter4.runner prepare
    .venv\\Scripts\\python.exe -m hadoop.iter4.runner reduce Action
    .venv\\Scripts\\python.exe -m hadoop.iter4.runner cluster Action
    .venv\\Scripts\\python.exe -m hadoop.iter4.runner batch-reduce
    .venv\\Scripts\\python.exe -m hadoop.iter4.runner batch-cluster
"""

import argparse
import json
import sys

from . import config, tasks


def _print(payload):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    print(json.dumps(payload, ensure_ascii=False, indent=2))


def main(argv=None):
    parser = argparse.ArgumentParser(description="迭代四：降维 / 聚类单类工具")
    sub = parser.add_subparsers(dest="command", required=True)

    prep = sub.add_parser("prepare", help="构造画像与全局划分清单")
    prep.add_argument("--force", action="store_true", help="忽略缓存重建")
    prep.add_argument("--data-dir", default=None, help="ml-1m 目录")

    for name, help_text in (("reduce", "跑一个类型的降维评估"),
                            ("cluster", "跑一个类型的聚类评估")):
        item = sub.add_parser(name, help=help_text)
        item.add_argument("genre", help="电影类型英文名，如 Action")
        item.add_argument("--data-dir", default=None)
        item.add_argument("--no-save", action="store_true",
                          help="只打印，不落 report.json")

    for name, task in (("batch-reduce", "reduce"), ("batch-cluster", "cluster")):
        item = sub.add_parser(name, help="十类各跑一遍（参考实现，不是工具）")
        item.add_argument("--data-dir", default=None)
        item.add_argument("--genres", nargs="*", default=None,
                          help="缺省为十类；可传入更少类型做冒烟")

    args = parser.parse_args(argv)

    if args.command == "prepare":
        _print(tasks.prepare(args.data_dir, force=args.force))
        return 0
    if args.command in ("reduce", "cluster"):
        fn = tasks.reduce_genre if args.command == "reduce" else tasks.cluster_genre
        report = fn(args.genre, directory=args.data_dir,
                    save=not args.no_save)
        _print(report)
        return 0 if report.get("ok") else 1
    if args.command in ("batch-reduce", "batch-cluster"):
        task = "reduce" if args.command == "batch-reduce" else "cluster"
        result = tasks.batch(task, genres=args.genres, directory=args.data_dir)
        _print(result)
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
