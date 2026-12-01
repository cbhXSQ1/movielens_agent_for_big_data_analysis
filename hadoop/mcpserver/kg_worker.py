# -*- coding: utf-8 -*-
"""mcpserver/kg_worker.py —— 构图的工作进程。

为什么单独一个进程：构图会连续跑读取、建节点、建边、挂派生、校验、落盘与登记，期间要能被
**取消**、能被**查进度**。服务以独立会话拉起它，取消按进程组终止就不会把服务一起带走；
进度写进与清洗任务同构的状态文件，于是既有四个能力无需改动就能看见构图任务。

用法：

    python -m mcpserver.kg_worker --task-id kg-20261201-120000-a1b2 \\
        --data-version ml1m-clean-v1 --cluster-model-id ml-... --reduction-model-id ml-... \\
        --projection-params '{}' --tag demo

退出码：0 成功；3 结构化失败（失败原因写进状态文件的 `errors`，含错误码）。
"""

import argparse
import json
import os
import sys
import traceback

# 工作进程可能被单独拉起（排障时手敲），这里自己把仓库根与 hadoop 目录补进导入路径。
_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_HADOOP_ROOT = os.path.join(_REPO_ROOT, "hadoop")
for _path in (_HADOOP_ROOT, _REPO_ROOT):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from kg import spec                                                    # noqa: E402
from mcpserver.contract import CODE_INTERNAL_ERROR, CODE_TASK_FAILED  # noqa: E402


def _driver():
    """执行侧的状态读写：状态文件字段结构由它统一，两边不各写一套。"""
    from driver import run_task
    return run_task


def _write(rt, task_id, stage, **fields):
    """写一次状态：阶段名与序号由执行侧的写入函数统一算（阶段序列用构图那一份）。"""
    return rt.write_status(task_id, stage_list=spec.STAGES, stage=stage,
                           message=fields.pop("message", "running %s" % stage), **fields)


def _fail(rt, task_id, stage, code, message, extra=None):
    """写失败终态：错误记录带结构化码，排查时一眼看出是校验不过还是别的原因。"""
    record = {"stage": stage, "message": message, "code": code}
    for key, value in (extra or {}).items():
        if value is not None:
            record[key] = value
    rt.write_status(task_id, stage_list=spec.STAGES, status="failed", stage=stage,
                    message=message, errors=[record], finished_at=rt.now_utc(),
                    task_type="knowledge_graph")
    return record


def _run(args):
    rt = _driver()
    task_id = args.task_id
    projection_params = json.loads(args.projection_params) if args.projection_params else {}

    _write(rt, task_id, "load_data", status="running", task_type="knowledge_graph",
           data_version=args.data_version,
           params=projection_params,
           error_code=None)

    state = {"stage": "load_data"}

    def progress(stage, **fields):
        """核心回调：写阶段与进度；认不出的阶段保持当前进度，只更新说明。

        写状态是**观测**，不是构图的一部分：写失败时把原因打到标准错误并继续构图，
        不能让一次进度写入把已经算完的图谱判成失败（实测踩到过一次类似的顺序问题）。
        """
        try:
            index = spec.STAGES.index(stage) if stage in spec.STAGES else spec.STAGES.index(state["stage"])
            state["stage"] = stage if stage in spec.STAGES else state["stage"]
            percent = int(round(100.0 * index / (len(spec.STAGES) - 1)))
            # 进度百分比由这里按阶段序号算，核心回调里若也带了同名键就去掉，
            # 否则重复传参会直接报 TypeError（实测踩到）。
            extra = {key: value for key, value in fields.items()
                     if value is not None and key not in ("progress_percent", "stage", "status")}
            _write(rt, task_id, state["stage"], status="running",
                   progress_percent=percent, **extra)
        except Exception as exc:                   # noqa: BLE001 —— 观测失败不影响构图
            sys.stderr.write("写构图进度失败（已忽略，构图继续）：%s: %s\n"
                             % (type(exc).__name__, exc))
            sys.stderr.flush()

    from kg import api
    from kg.errors import KGError

    try:
        payload = api.build_graph(
            _REPO_ROOT, ctx=None, task_id=task_id,
            data_version=args.data_version,
            cluster_model_id=args.cluster_model_id,
            reduction_model_id=args.reduction_model_id,
            projection_params=projection_params,
            tag=args.tag, progress=progress)
    except KGError as exc:
        code = exc.code if exc.code else CODE_TASK_FAILED
        _fail(rt, task_id, state["stage"], code, exc.message, exc.details)
        return 3
    except Exception as exc:                       # noqa: BLE001 —— 兜底保留信息
        _fail(rt, task_id, state["stage"], CODE_INTERNAL_ERROR,
              "构图出现未预期的错误：%s: %s" % (type(exc).__name__, exc),
              {"traceback": traceback.format_exc()[-1500:]})
        return 3

    result = dict(payload or {})
    result.setdefault("task_id", task_id)
    result.setdefault("kg_version", task_id)
    result.setdefault("task_type", "knowledge_graph")
    result["finished_at"] = rt.now_utc()

    # 先落结果、再写终态：顺序反过来会出现"状态说成功、结果还没写完"的窗口。
    result_path = os.path.join(rt.task_dir(task_id), "result.json")
    with open(result_path, "w", encoding="utf-8") as handle:
        handle.write(json.dumps(result, ensure_ascii=False, indent=2))
        handle.write("\n")

    _write(rt, task_id, "done", status="succeeded",
           finished_at=result["finished_at"], message="done",
           params=result.get("params") or projection_params,
           error_code=None)
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(prog="kg_worker", description="知识图谱构图工作进程")
    parser.add_argument("--task-id", required=True, help="任务编号，与图谱版本同值")
    parser.add_argument("--data-version", default=spec.DEFAULT_DATA_VERSION)
    parser.add_argument("--cluster-model-id", required=True)
    parser.add_argument("--reduction-model-id", required=True)
    parser.add_argument("--projection-params", default="{}")
    parser.add_argument("--tag", default="")
    return _run(parser.parse_args(argv))


if __name__ == "__main__":
    sys.exit(main())
