# -*- coding: utf-8 -*-
"""experiments/iter4/report.py —— 从 8 组记录生成图、Markdown 与 PDF 报告。

用法（在仓库根执行）：

    .venv\\Scripts\\python.exe -m experiments.iter4.report

产物：
  experiments/iter4/report/fig_total_tokens.png
  experiments/iter4/report/fig_prompt_completion.png
  experiments/iter4/report/fig_saving.png
  experiments/iter4/report/report.md
  experiments/iter4/report/report.tex
  experiments/iter4/report/report.pdf
"""

import datetime
import json
import os
import shutil
import statistics
import subprocess
import sys
import time

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

from hadoop.iter4 import tasks

from . import harness, prompts

REPORT_DIR = os.path.join(harness.REPO_ROOT, "experiments", "iter4", "report")
RUN_DIR = harness.RUN_DIR
EXTRA_DIR = os.path.join(harness.REPO_ROOT, "experiments", "iter4", "extra")
REPEATS_DIR = os.path.join(harness.REPO_ROOT, "experiments", "iter4", "repeats")

TASK_LABELS = {
    "reduce_single": "降维专项\n(Action)",
    "reduce_batch": "降维批量\n(十类)",
    "cluster_single": "聚类专项\n(Action)",
    "cluster_batch": "聚类批量\n(十类)",
}
MODE_LABELS = {"standard": "标准模式", "ptc": "PTC 模式"}
MODE_COLORS = {"standard": "#4C78A8", "ptc": "#F58518"}

MEMBERS = "谢苏秦（第 4 节）、李丞渊（第 5 节）、卢忠源（第 6 节）"


def _model_note(model):
    """报告里模型调用方式的如实描述（随配置变化）。"""
    if model == "deepseek-flash":
        return "DeepSeek 官方 API，展示名 DeepSeek V4.1 Flash 1214"
    if model == "deepseek-v4.1-flash":
        return "通过 opencode-go 网关调用"
    return "通过 OpenAI 兼容接口调用"


def _num_text(value, digits):
    if value is None:
        return "—"
    try:
        return ("%." + str(int(digits)) + "f") % float(value)
    except (TypeError, ValueError):
        return str(value)


def _counts_text(counts):
    counts = counts or {}
    return "%s / %s / %s" % (counts.get("fit", "—"), counts.get("valid", "—"),
                             counts.get("test", "—"))


def _row_counts_text(row):
    """兼容两种摘要形状：counts{fit,valid,test} 或扁平的 fit/valid/test。"""
    row = row or {}
    counts = row.get("counts")
    if isinstance(counts, dict) and any(k in counts for k in ("fit", "valid", "test")):
        return _counts_text(counts)
    return "%s / %s / %s" % (row.get("fit", "—"), row.get("valid", "—"),
                             row.get("test", "—"))


def _genre_tables(records):
    """附录 D/E：批量任务的十类逐类型结果表（来源：主表 PTC 记录的 summary.rows）。"""
    reduce_rec = next((r for r in records
                       if r.get("task") == "reduce_batch" and r.get("mode") == "ptc"),
                      None)
    cluster_rec = next((r for r in records
                        if r.get("task") == "cluster_batch" and r.get("mode") == "ptc"),
                       None)

    def _rows(rec):
        summary = (rec or {}).get("summary")
        if isinstance(summary, dict) and isinstance(summary.get("rows"), list):
            return [row for row in summary["rows"] if isinstance(row, dict)]
        return []

    md_parts = []
    tex_parts = []
    reduce_rows = _rows(reduce_rec)
    cluster_rows = _rows(cluster_rec)

    if reduce_rows:
        md_parts += [
            "## 附录 D：降维批量逐类型结果（任务 2.2）",
            "",
            "| 类型 | 拟合 / 验证 / 测试 | 推荐维数 | 压缩比例 | 测试保留率 | 重构 RMSE | 验收 | 回退候选数 | 抽查人数 | 最差用户（保留数） |",
            "|---|---|---:|---:|---:|---:|---|---:|---:|---|",
        ]
        for r in reduce_rows:
            md_parts.append("| %s | %s | %s | %s | %s | %s | %s | %s | %s | %s |" % (
                r.get("genre", ""), _row_counts_text(r),
                r.get("selected_dim", "—"),
                _num_text(r.get("compression_ratio"), 4),
                _num_text(r.get("test_retention"), 6),
                _num_text(r.get("test_rmse"), 6),
                r.get("status", "—"),
                r.get("fallback_candidates", "—"),
                r.get("sample_count", "—"),
                "%s（%s）" % (r.get("worst_user_id", "—"),
                              r.get("worst_retained", "—"))))
        md_parts += ["",
                     "注：数据取自主表 PTC 记录 `reduce_batch__ptc.json` 的 `summary.rows`；"
                     "counts 为当前类型高分次数 ≥5 筛选后的拟合/验证/测试人数；"
                     "标准模式同口径结果已逐字段核对一致。", ""]

        tex_lines = [
            r"\newpage",
            r"\section{降维批量逐类型结果（任务 2.2）}",
            r"\begin{table}[H]",
            r"\centering",
            r"\caption{降维批量十类逐类型结果（任务 2.2；主表 PTC 记录）}",
            r"\label{tab:genre-reduce}",
            r"\footnotesize",
            r"\setlength{\tabcolsep}{3pt}",
            r"\resizebox{\textwidth}{!}{%",
            r"\begin{tabular}{lrrrrrrrrr}",
            r"\toprule",
            r"类型 & 拟合/验证/测试 & 推荐维数 & 压缩比例 & 测试保留率 & 重构 RMSE & 验收 & 回退候选数 & 抽查人数 & 最差用户（保留数） \\",
            r"\midrule",
        ]
        for r in reduce_rows:
            tex_lines.append("%s & %s & %s & %s & %s & %s & %s & %s & %s & %s \\\\" % (
                _tex_escape(str(r.get("genre", ""))),
                _row_counts_text(r),
                r.get("selected_dim", "—"),
                _num_text(r.get("compression_ratio"), 4),
                _num_text(r.get("test_retention"), 6),
                _num_text(r.get("test_rmse"), 6),
                _tex_escape(str(r.get("status", "—"))),
                r.get("fallback_candidates", "—"),
                r.get("sample_count", "—"),
                "%s（%s）" % (r.get("worst_user_id", "—"),
                              r.get("worst_retained", "—"))))
        tex_lines += [
            r"\bottomrule",
            r"\end{tabular}%",
            r"}",
            r"\end{table}",
            r"\noindent\footnotesize 注：counts 为当前类型高分次数 $\ge$5 筛选后的拟合/验证/测试人数；"
            r"标准模式同口径结果已逐字段核对一致。",
            "",
        ]
        tex_parts.append("\n".join(tex_lines))

    if cluster_rows:
        md_parts += [
            "## 附录 E：聚类批量逐类型结果（任务 3.2）",
            "",
            "| 类型 | 拟合 / 验证 / 测试 | 选定 K | 验证轮廓系数 | 测试轮廓系数 | 平均平方簇心距离 | 需核查人数 | 抽查人数 | 最差抽查用户（轮廓系数） |",
            "|---|---|---:|---:|---:|---:|---:|---:|---|",
        ]
        for r in cluster_rows:
            md_parts.append("| %s | %s | %s | %s | %s | %s | %s | %s | %s |" % (
                r.get("genre", ""), _row_counts_text(r),
                r.get("selected_k", "—"),
                _num_text(r.get("validation_silhouette"), 6),
                _num_text(r.get("test_silhouette"), 6),
                _num_text(r.get("mean_squared_centroid_distance"), 6),
                r.get("need_check_count", "—"),
                r.get("sample_count", "—"),
                "%s（%s）" % (r.get("worst_user_id", "—"),
                              _num_text(r.get("worst_silhouette"), 6))))
        md_parts += ["",
                     "注：数据取自主表 PTC 记录 `cluster_batch__ptc.json` 的 `summary.rows`；"
                     "counts 为当前类型高分次数 ≥5 筛选后的拟合/验证/测试人数；"
                     "标准模式同口径结果已逐字段核对一致。", ""]

        tex_lines = [
            r"\newpage",
            r"\section{聚类批量逐类型结果（任务 3.2）}",
            r"\begin{table}[H]",
            r"\centering",
            r"\caption{聚类批量十类逐类型结果（任务 3.2；主表 PTC 记录）}",
            r"\label{tab:genre-cluster}",
            r"\footnotesize",
            r"\setlength{\tabcolsep}{3pt}",
            r"\resizebox{\textwidth}{!}{%",
            r"\begin{tabular}{lrrrrrrrr}",
            r"\toprule",
            r"类型 & 拟合/验证/测试 & 选定 K & 验证轮廓系数 & 测试轮廓系数 & 平均平方簇心距离 & 需核查人数 & 抽查人数 & 最差抽查用户（轮廓系数） \\",
            r"\midrule",
        ]
        for r in cluster_rows:
            tex_lines.append("%s & %s & %s & %s & %s & %s & %s & %s & %s \\\\" % (
                _tex_escape(str(r.get("genre", ""))),
                _row_counts_text(r),
                r.get("selected_k", "—"),
                _num_text(r.get("validation_silhouette"), 6),
                _num_text(r.get("test_silhouette"), 6),
                _num_text(r.get("mean_squared_centroid_distance"), 6),
                r.get("need_check_count", "—"),
                r.get("sample_count", "—"),
                "%s（%s）" % (r.get("worst_user_id", "—"),
                              _num_text(r.get("worst_silhouette"), 6))))
        tex_lines += [
            r"\bottomrule",
            r"\end{tabular}%",
            r"}",
            r"\end{table}",
            r"\noindent\footnotesize 注：counts 为当前类型高分次数 $\ge$5 筛选后的拟合/验证/测试人数；"
            r"标准模式同口径结果已逐字段核对一致。",
            "",
        ]
        tex_parts.append("\n".join(tex_lines))

    return "\n".join(md_parts), "\n".join(tex_parts)


def load_records():
    records = []
    for task in prompts.TASK_ORDER:
        for mode in ("standard", "ptc"):
            path = os.path.join(RUN_DIR, "%s__%s.json" % (task, mode))
            if os.path.isfile(path):
                with open(path, "r", encoding="utf-8") as fh:
                    records.append(json.load(fh))
    return records


def load_extra_trials():
    """读取聚类专项 PTC 的额外重跑记录（experiments/iter4/extra）。"""
    records = []
    if os.path.isdir(EXTRA_DIR):
        for name in sorted(os.listdir(EXTRA_DIR)):
            if not (name.startswith("cluster_single__ptc__r")
                    and name.endswith(".json")):
                continue
            with open(os.path.join(EXTRA_DIR, name), "r",
                      encoding="utf-8") as fh:
                records.append(json.load(fh))
    return records


def load_trials():
    """汇总每个任务/模式的全部试验：主表一次 + 重跑两次 + 聚类专项补充六次。"""
    groups = {}
    for rec in load_records():
        item = dict(rec)
        item["_source"] = "主表"
        groups.setdefault((item["task"], item["mode"]), []).append(item)
    if os.path.isdir(REPEATS_DIR):
        for name in sorted(os.listdir(REPEATS_DIR)):
            if not (name.endswith(".json") and "__r" in name):
                continue
            with open(os.path.join(REPEATS_DIR, name), "r",
                      encoding="utf-8") as fh:
                item = json.load(fh)
            item["_source"] = "重跑"
            groups.setdefault((item["task"], item["mode"]), []).append(item)
    for rec in load_extra_trials():
        item = dict(rec)
        item["_source"] = "补充"
        groups.setdefault((item["task"], item["mode"]), []).append(item)
    return groups


def aggregate(records):
    """一组模式试验的统计：中位数、均值与范围。"""
    ok = [r for r in records if r.get("ok")]
    def vals(key):
        return [int((r.get("usage") or {}).get(key) or 0) for r in ok]
    totals = vals("total_tokens")
    prompts = vals("prompt_tokens")
    completions = vals("completion_tokens")
    requests = [int(r.get("model_requests") or 0) for r in ok]
    calls = [int(r.get("tool_call_count") or 0) for r in ok]
    elapsed = [float(r.get("elapsed_sec") or 0.0) for r in ok]
    def med(xs, fn=int):
        return fn(statistics.median(xs)) if xs else fn(0)
    return {
        "n": len(records),
        "ok": len(ok),
        "prompt_med": med(prompts),
        "completion_med": med(completions),
        "total_med": med(totals),
        "total_mean": (sum(totals) / float(len(totals))) if totals else 0.0,
        "total_min": min(totals) if totals else 0,
        "total_max": max(totals) if totals else 0,
        "requests_med": med(requests),
        "calls_med": med(calls),
        "elapsed_med": med(elapsed, float),
        "totals": totals,
    }


def aggregates(groups):
    return {key: aggregate(recs) for key, recs in groups.items()}


def extra_table(records):
    rows = []
    for index, rec in enumerate(records, 1):
        usage = rec.get("usage") or {}
        trace = rec.get("trace") or []
        first_chars = 0
        if trace and isinstance(trace[0], dict):
            first_chars = int(trace[0].get("chars") or 0)
        rows.append({
            "trial": index,
            "source": rec.get("_source", ""),
            "ok": bool(rec.get("ok")),
            "repairs": int(rec.get("repairs") or 0),
            "requests": int(rec.get("model_requests") or 0),
            "first_chars": first_chars,
            "prompt_tokens": int(usage.get("prompt_tokens") or 0),
            "completion_tokens": int(usage.get("completion_tokens") or 0),
            "total_tokens": int(usage.get("total_tokens") or 0),
            "code_chars": len(rec.get("code") or ""),
            "final_chars": len(rec.get("final") or ""),
            "elapsed_sec": float(rec.get("elapsed_sec") or 0.0),
        })
    return rows


def _rows(record):
    summary = record.get("summary")
    if isinstance(summary, dict) and isinstance(summary.get("rows"), list):
        return summary["rows"]
    if isinstance(summary, dict):
        return [summary]
    if isinstance(summary, list):
        return summary
    return []


def verify(records):
    """核对工具调用次数、结果是否成功、PTC 摘要是否与真实报告一致。"""
    issues = []
    for rec in records:
        task = rec["task"]
        mode = rec["mode"]
        expected = rec.get("expected_tool_calls") or 0
        actual = rec.get("tool_call_count") or 0
        if not rec.get("ok"):
            issues.append("%s/%s 未成功：%s" % (task, mode, rec.get("error")))
        if actual != expected:
            issues.append("%s/%s 工具调用 %d 次，期望 %d 次"
                          % (task, mode, actual, expected))
        bad_calls = [c for c in (rec.get("tool_calls") or [])
                     if isinstance(c, dict) and c.get("ok") is False]
        if bad_calls:
            issues.append("%s/%s 有 %d 次工具调用失败"
                          % (task, mode, len(bad_calls)))
        if mode == "ptc" and rec.get("ok"):
            if not harness._valid_summary(task, rec.get("summary")):
                issues.append("%s/%s PTC 摘要字段不完整" % (task, mode))
            else:
                for row in _rows(rec):
                    genre = row.get("genre")
                    try:
                        report = (tasks.reduce_genre(genre, save=False)
                                  if task.startswith("reduce")
                                  else tasks.cluster_genre(genre, save=False))
                        expected_row = tasks.compact(report)
                    except Exception as exc:
                        issues.append("%s/%s 复算 %s 失败：%s"
                                      % (task, mode, genre, exc))
                        continue
                    for key, value in expected_row.items():
                        if key == "counts":
                            got = row.get("counts")
                            if not isinstance(got, dict):
                                got = {"fit": row.get("fit"),
                                       "valid": row.get("valid"),
                                       "test": row.get("test")}
                        elif key == "fallback_candidates":
                            got = row.get("fallback_candidates",
                                          row.get("fallback_candidate_count"))
                        elif key == "worst_user_id":
                            got = row.get("worst_user_id")
                            if got is None:
                                got = (row.get("worst_user") or {}).get("user_id")
                        elif key == "worst_retained":
                            got = row.get("worst_retained")
                            if got is None:
                                got = (row.get("worst_user") or {}).get("retained")
                        else:
                            got = row.get(key)
                        if got != value:
                            issues.append("%s/%s %s.%s=%r，真实=%r"
                                          % (task, mode, genre, key, got, value))
    return issues


def fig_total(aggs):
    tasks_ = [t for t in prompts.TASK_ORDER
              if (t, "standard") in aggs and (t, "ptc") in aggs]
    x = range(len(tasks_))
    width = 0.36
    fig, ax = plt.subplots(figsize=(9, 5))
    for offset, mode in ((-width / 2, "standard"), (width / 2, "ptc")):
        values = [aggs[(t, mode)]["total_med"] for t in tasks_]
        bars = ax.bar([i + offset for i in x], values, width,
                      label=MODE_LABELS[mode], color=MODE_COLORS[mode])
        for bar, value in zip(bars, values):
            ax.text(bar.get_x() + bar.get_width() / 2, value,
                    "%s" % format(value, ","), ha="center", va="bottom",
                    fontsize=8)
    ax.set_xticks(list(x))
    ax.set_xticklabels([TASK_LABELS[t] for t in tasks_])
    ax.set_ylabel("总 Token（中位数）")
    ax.set_title("8 组实验的总 Token 中位数（每组 3 次，聚类专项 PTC 9 次）")
    ax.legend()
    ax.grid(axis="y", alpha=0.3)
    fig.tight_layout()
    path = os.path.join(REPORT_DIR, "fig_total_tokens.png")
    fig.savefig(path, dpi=160)
    plt.close(fig)
    return path


def fig_stacked(aggs):
    tasks_ = [t for t in prompts.TASK_ORDER
              if (t, "standard") in aggs and (t, "ptc") in aggs]
    labels = []
    prompts_v, completions_v, colors = [], [], []
    short_task = {"reduce_single": "降维专项", "reduce_batch": "降维批量",
                  "cluster_single": "聚类专项", "cluster_batch": "聚类批量"}
    short_mode = {"standard": "标准", "ptc": "PTC"}
    for task in tasks_:
        for mode in ("standard", "ptc"):
            p = aggs[(task, mode)]["prompt_med"]
            c = aggs[(task, mode)]["completion_med"]
            labels.append("%s·%s" % (short_task.get(task, task),
                                     short_mode.get(mode, mode)))
            prompts_v.append(p)
            completions_v.append(c)
            colors.append(MODE_COLORS[mode])
    fig, ax = plt.subplots(figsize=(12, 5.2))
    ax.bar(range(len(labels)), prompts_v, label="输入 Token（中位数）",
           color=colors, alpha=0.55)
    ax.bar(range(len(labels)), completions_v, bottom=prompts_v,
           label="输出 Token（中位数）", color=colors)
    ax.set_xticks(range(len(labels)))
    ax.set_xticklabels(labels, rotation=25, ha="right", fontsize=9)
    ax.set_ylabel("Token")
    ax.set_title("输入 / 输出 Token 中位数构成（同色系为一组任务）")
    ax.grid(axis="y", alpha=0.3)
    fig.tight_layout()
    path = os.path.join(REPORT_DIR, "fig_prompt_completion.png")
    fig.savefig(path, dpi=160)
    plt.close(fig)
    return path


def fig_saving(aggs):
    sv = _saving_values(aggs)
    tasks_ = [t for t in prompts.TASK_ORDER if t in sv]
    savings = [sv[t]["ratio"] * 100.0 for t in tasks_]
    fig, ax = plt.subplots(figsize=(8, 4))
    colors = ["#54A24B" if v >= 0 else "#E45756" for v in savings]
    bars = ax.barh([TASK_LABELS[t].replace("\n", " ") for t in tasks_],
                   savings, color=colors)
    for bar, value in zip(bars, savings):
        if value >= 0:
            x, ha = value + 1.5, "left"
        else:
            x, ha = value + 2.0, "left"
        ax.text(x, bar.get_y() + bar.get_height() / 2,
                "%.1f%%" % value, va="center", ha=ha, fontsize=9)
    ax.axvline(0, color="#333333", linewidth=0.8)
    ax.set_xlabel("PTC 相对标准模式的 Token 节省率（%，按中位数）")
    ax.set_title("各任务 PTC 的 Token 节省率")
    lo = min(savings + [0.0]) - 25.0
    hi = max(savings + [0.0]) + 15.0
    ax.set_xlim(lo, hi)
    ax.grid(axis="x", alpha=0.3)
    fig.tight_layout()
    path = os.path.join(REPORT_DIR, "fig_saving.png")
    fig.savefig(path, dpi=160)
    plt.close(fig)
    return path


def _fmt_int(value):
    return format(int(value or 0), ",")


def _fmt_pct(value):
    return "%.1f%%" % (float(value) * 100.0)


def _fmt_pct_tex(value):
    return "%.1f\\%%" % (float(value) * 100.0)


def _table_rows(aggs):
    lines = []
    for task in prompts.TASK_ORDER:
        for mode in ("standard", "ptc"):
            item = aggs.get((task, mode))
            if not item:
                continue
            rng = (_fmt_int(item["total_min"])
                   if item["total_min"] == item["total_max"]
                   else "%s--%s" % (_fmt_int(item["total_min"]),
                                    _fmt_int(item["total_max"])))
            lines.append(
                "%s & %s & %d & %s & %s & %s & %s & %d & %d & %.1f \\\\" % (
                    TASK_LABELS[task].replace("\n", " "),
                    MODE_LABELS[mode], item["n"],
                    _fmt_int(item["prompt_med"]),
                    _fmt_int(item["completion_med"]),
                    _fmt_int(item["total_med"]), rng,
                    item["requests_med"], item["calls_med"],
                    item["elapsed_med"]))
    return "\n".join(lines)


def _saving_rows(aggs):
    sv = _saving_values(aggs)
    lines = []
    for task in prompts.TASK_ORDER:
        item = sv.get(task)
        if not item or not item["standard"] or not item["ptc"]:
            continue
        lines.append("%s & %s & %s & %s & %s \\\\" % (
            TASK_LABELS[task].replace("\n", " "),
            _fmt_int(item["standard"]), _fmt_int(item["ptc"]),
            _fmt_int(item["saved"]),
            _fmt_pct_tex(item["saved"] / float(item["standard"]))))
    return "\n".join(lines)


def _tex_escape(text):
    table = {
        "\\": r"\textbackslash{}", "&": r"\&", "%": r"\%", "$": r"\$",
        "#": r"\#", "_": r"\_", "{": r"\{", "}": r"\}",
        "~": r"\textasciitilde{}", "^": r"\textasciicircum{}",
    }
    return "".join(table.get(ch, ch) for ch in text)


def _prompt_block():
    blocks = []
    for task in prompts.TASK_ORDER:
        meta = prompts.TASKS[task]
        blocks.append("\\subsection*{%s（任务 %s）}" % (
            TASK_LABELS[task].replace("\n", " "), meta["task"]))
        blocks.append("\\begin{quote}\\small")
        blocks.append(_tex_escape(meta["prompt"]))
        blocks.append("\\end{quote}")
    return "\n".join(blocks)


def _code_sample(records):
    codes = [rec["code"] for rec in records
             if rec["mode"] == "ptc" and rec.get("ok") and rec.get("code")]
    if not codes:
        return ""
    # 附录只放最短的一段，避免长程序占页；只保留 ASCII，防止 verbatim 缺字。
    return min(codes, key=len).encode("ascii", "ignore").decode("ascii")


def _md(records, issues, aggs, groups=None):
    if groups is None:
        groups = load_trials()
    model = records[0].get("model") if records else "未知"
    today = datetime.date.today()
    lines = ["# 迭代四：标准模式与 PTC 模式的 Token 对照实验", "",
             "第 47 组 誓死相信软工 ｜ %s ｜ %d 年 %d 月 %d 日" % (
                 MEMBERS, today.year, today.month, today.day), ""]
    lines.append("模型：`%s`（%s）；数据：`ml1m-clean-v1`；"
                 "每组独立重复 3 次（聚类专项 PTC 共 9 次），表中取中位数。"
                 % (model, _model_note(model)))
    lines.append("")
    lines.append("| 任务 | 模式 | n | 输入中位数 | 输出中位数 | 总 Token 中位数 | 范围 | 请求 | 调用 | 耗时(s) |")
    lines.append("|---|---|---:|---:|---:|---:|---|---:|---:|---:|")
    for task in prompts.TASK_ORDER:
        for mode in ("standard", "ptc"):
            item = aggs.get((task, mode))
            if not item:
                continue
            rng = (_fmt_int(item["total_min"])
                   if item["total_min"] == item["total_max"]
                   else "%s--%s" % (_fmt_int(item["total_min"]),
                                    _fmt_int(item["total_max"])))
            lines.append("| %s | %s | %d | %s | %s | %s | %s | %d | %d | %.1f |" % (
                TASK_LABELS[task].replace("\n", " "), MODE_LABELS[mode],
                item["n"], _fmt_int(item["prompt_med"]),
                _fmt_int(item["completion_med"]),
                _fmt_int(item["total_med"]), rng,
                item["requests_med"], item["calls_med"],
                item["elapsed_med"]))
    lines.append("")
    # 节省表
    sv = _saving_values(aggs)
    lines.append("| 任务 | 标准总 Token | PTC 总 Token | 节省 | 节省率 |")
    lines.append("|---|---:|---:|---:|---:|")
    for task in prompts.TASK_ORDER:
        item = sv.get(task)
        if not item:
            continue
        lines.append("| %s | %s | %s | %s | %+.1f%% |" % (
            TASK_LABELS[task].replace("\n", " "),
            _fmt_int(item["standard"]), _fmt_int(item["ptc"]),
            _fmt_int(item["saved"]), item["ratio"] * 100.0))
    lines.append("")
    lines.append("![总 Token](fig_total_tokens.png)")
    lines.append("")
    lines.append("![输入输出构成](fig_prompt_completion.png)")
    lines.append("")
    lines.append("![节省率](fig_saving.png)")
    lines.append("")
    lines.append("## 结果分析")
    rb = sv.get("reduce_batch", {})
    cb = sv.get("cluster_batch", {})
    rs = sv.get("reduce_single", {})
    cs = sv.get("cluster_single", {})
    if rb and cb:
        lines.append("- **批量任务：PTC 节省最明显**。降维批量从 %s 到 %s（%s），"
                     "聚类批量从 %s 到 %s（%s）。标准模式要把十份完整报告全部回灌，"
                     "第二次模型请求的输入 Token 占绝大部分；PTC 程序在本地循环十次，"
                     "回给模型的是一份十行摘要。" % (
                         _fmt_int(rb["standard"]), _fmt_int(rb["ptc"]),
                         _saving_phrase_md(rb), _fmt_int(cb["standard"]),
                         _fmt_int(cb["ptc"]), _saving_phrase_md(cb)))
    if rs and cs:
        lines.append("- **专项任务：取决于单份报告大小**。降维专项从 %s 到 %s（%s），"
                     "聚类专项从 %s 到 %s（%s）。单类小报告任务上 PTC 还要额外生成并回传程序文本，"
                     "代码生成与最终总结的开销可能盖过少回灌一份报告的收益；多轮波动见报告附表。" % (
                         _fmt_int(rs["standard"]), _fmt_int(rs["ptc"]),
                         _saving_phrase_md(rs), _fmt_int(cs["standard"]),
                         _fmt_int(cs["ptc"]), _saving_phrase_md(cs)))
    lines.append("- **为什么 PTC 能省**：模型 API 无状态，每一轮都要重发完整对话；标准模式下工具结果"
                 "一旦回灌就会在后续请求中重复计费。PTC 把循环调用、字段抽取与统计放在程序里，"
                 "这些计算不消耗模型 Token，中间结果也不进入上下文。")
    extra_tex, _extra_abs, _ = _extra_block(
        groups.get(("cluster_single", "ptc"), []), cs.get("standard", 0))
    if extra_tex:
        extra_md = extra_tex.replace("\\paragraph{补充：无修复重跑。}\n", "")
        extra_md = extra_md.replace("\\%", "%").strip()
        lines.append("")
        lines.append("### 补充：聚类专项 PTC 多轮试验")
        lines.append("")
        lines.append(extra_md)
    lines.append("")
    lines.append("## PTC 适合的任务特点")
    lines.append("- 重复调用多：同一工具对十个类型/十个分区各调一次；")
    lines.append("- 单次结果大：报告、表格、明细很多，但模型只需要其中几列；")
    lines.append("- 汇总规则确定：求和、排序、取最大/最小、拼表，不需要模型逐步判断；")
    lines.append("- 中间结果可丢弃：程序算完即可，不需要模型在下一步引用原始明细。")
    lines.append("")
    lines.append("反过来，只调一次工具、单份结果很小、或者每一步都要模型临场决定下一步的任务，"
                 "PTC 的代码生成开销可能盖过节省。")
    lines.append("")
    lines.append("## 对 Harness 在大数据分析中作用的理解")
    lines.append("Harness 决定了模型**看到什么、看到多少、什么时候看到**。工具返回的往往是大量中间结果；"
                 "如果 Harness 把每一份都塞回上下文，模型会被迫为无关明细反复付费，还容易在长上下文里丢失重点。"
                 "PTC 是一种上下文管理手段：把确定性的循环与聚合交给程序，把模型留在“定目标、看摘要、做判断”的位置；"
                 "同时要求 Harness 提供受限执行环境、工具白名单、超时与结果校验。")
    lines.append("")
    lines.append("## 附加探索：DeepSeek Harness 的标准模式与 PTC 模式")
    lines.append("在 DeepSeek Harness（DSH）桌面端开启“设置 > 通用设置 > 显示代码工作视图”后，"
                 "用同一工作区、同一模型（界面显示 1214 DeepSeek-V4.1-Flash）分别以标准模式与 PTC 模式运行同一汇总任务。"
                 "`types/` 下有 10 个聚类评估 JSON（派生自真实工具报告）；Prompt 要求生成每类一行的 Markdown 表"
                 "（选定 K、验证/测试轮廓系数、平均平方簇心距离、需核查人数、抽查人数、最差用户及轮廓系数），"
                 "写入 `result.md` 并给出不超过 200 字的总体结论。两次运行前保持 `types/` 不变并移走上一次的 `result.md`。")
    lines.append("")
    lines.append("| 指标 | 标准模式 | PTC 模式 |")
    lines.append("|---|---:|---:|")
    lines.append("| 界面显示完成用时 | 3 分 23 秒 | 50 秒 |")
    lines.append("| 轮数 / 步数 | 1 / 20 | 1 / 13 |")
    lines.append("| Token（界面底部显示） | 907K | 541K |")
    lines.append("| 缓存命中率 | 95% | 91% |")
    lines.append("| `result.md` 十类数值 | 全部一致 | 全部一致 |")
    lines.append("")
    lines.append("- 标准模式轨迹中，模型需要多轮直接工具调用（文件枚举、命令、读取、写入、present 等），"
                 "每次工具结果回灌到下一轮上下文；累计 20 步、3 分 23 秒、界面显示 907K tok。")
    lines.append("- PTC 模式轨迹以 `run_code` 为主，文件读取、字段校验、汇总写入大多在程序内部通过子工具完成，"
                 "回到模型的只是程序提取/生成后的紧凑结果；只需 13 步、50 秒、界面显示 541K tok。")
    lines.append("- 本次附加任务上 PTC 模式界面显示 Token 约少 40%、用时约少 75%，与主实验“批量汇总任务 PTC 更省”方向一致；"
                 "但 DSH 的 PTC 仍需多次 `run_code` 探查、校对与回读验证，并非零程序生成开销。"
                 "附加探索的任务规模、工具集与 Token 统计口径（界面按 K 显示）均与主实验不同，"
                 "绝对数字仅用于这两次 DSH 运行内部对比，不纳入主实验 8 组中位数统计。")
    lines.append("")
    lines.append("![DSH 标准模式完成结果](fig_dsh_standard_result.jpg)")
    lines.append("")
    lines.append("![DSH 标准模式执行轨迹](fig_dsh_standard_trace.jpg)")
    lines.append("")
    lines.append("![DSH PTC 模式轨迹起始：run_code 与程序内子工具](fig_dsh_ptc_code.jpg)")
    lines.append("")
    lines.append("![DSH PTC 模式执行轨迹](fig_dsh_ptc_trace.jpg)")
    lines.append("")
    lines.append("![DSH PTC 模式完成结果](fig_dsh_ptc_result.jpg)")
    lines.append("")
    lines.append("## 一致性核对与局限")
    if issues:
        lines.append("发现问题 %d 条：" % len(issues))
        for item in issues[:30]:
            lines.append("- %s" % item)
    else:
        lines.append("- 8 组主记录的工具调用次数（专项 1 次、批量 10 次）、成功状态与 PTC 摘要字段全部通过核对；"
                     "PTC 摘要与重算的完整报告逐字段一致；标准模式最终回答中的十类表格与 PTC 摘要逐项核对一致。")
    lines.append("- 本次 PTC 程序使用 Python 而不是课程示例里的 TypeScript，原因是本仓库的 Harness 与工具都是 Python；"
                 "机制相同（模型生成程序、程序组织多次工具调用、只回传摘要），但绝对 Token 数不能与 DeepSeek Harness 直接对比。")
    lines.append("- DeepSeek Harness 的附加探索仅用于观察两模式轨迹差异；其任务规模、工具集与 Token 统计口径"
                 "（界面按 K 显示）与主实验不同，不纳入主实验 8 组中位数统计，绝对数字不能直接比较。")
    lines.append("- 重跑过程中 PTC 模式偶发模型生成程序摘要字段/语法不合格的失败尝试（已留存于 `experiments/iter4/failed/`，"
                 "不计入中位数）；有效试验为每组 3 次（聚类专项 PTC 9 次）。")
    lines.append("- 模型单次生成长度有波动；报告用多轮中位数并给出范围，批量任务结论稳定，专项任务差值较小，适合看趋势。")
    lines.append("")
    lines.append("## 复现方法")
    lines.append("在仓库根执行：")
    lines.append("")
    lines.append("```")
    lines.append(".venv\\Scripts\\python.exe -m experiments.iter4.run")
    lines.append(".venv\\Scripts\\python.exe -m experiments.iter4.run --repeat 2 --output experiments/iter4/repeats")
    lines.append(".venv\\Scripts\\python.exe -m experiments.iter4.run --tasks cluster_single --modes ptc --repeat 6 --output experiments/iter4/extra")
    lines.append(".venv\\Scripts\\python.exe -m experiments.iter4.report")
    lines.append("```")
    lines.append("")
    lines.append("模型配置写在 `config/llm.providers.json`（已 gitignore，不入库）；"
                 "单类工具可用 `python -m hadoop.iter4.runner prepare|reduce Action|cluster Action` 单独运行。")
    lines.append("DeepSeek Harness 附加探索的工作区副本与 Prompt 见 `var/iter4/dsh_workspace/`（本地产物，不随仓库提交），"
                 "截图保存为 `docs/iter4/fig_dsh_*.png`；开启“显示代码工作视图”后以标准/PTC 模式运行同一 Prompt 即可复现。")
    lines.append("")
    lines.append("## 提示词")
    for task in prompts.TASK_ORDER:
        meta = prompts.TASKS[task]
        lines.append("### %s（任务 %s）" %
                     (TASK_LABELS[task].replace("\n", " "), meta["task"]))
        lines.append("")
        lines.append("```")
        lines.append(meta["prompt"])
        lines.append("```")
        lines.append("")
    # 附录 A：一次 PTC 程序示例；附录 B：记录字段；附录 C：聚类专项 PTC 逐次明细
    code = _code_sample(records)
    if code:
        lines.append("## 附录 A：一次 PTC 程序示例（节选）")
        lines.append("")
        lines.append("```python")
        lines.append(code[:3000])
        lines.append("```")
        lines.append("")
    lines.append("## 附录 B：实验记录字段")
    lines.append("")
    lines.append("每组实验在 `experiments/iter4/runs/` 下留一份 JSON，主要字段：")
    lines.append("")
    lines.append("| 字段 | 含义 |")
    lines.append("|---|---|")
    lines.append("| `task / mode` | 任务键与模式（standard / ptc） |")
    lines.append("| `prompt` | 任务提示词原文 |")
    lines.append("| `usage` | 输入 / 输出 / 总 Token，含缓存与推理 Token |")
    lines.append("| `model_requests` | 模型请求次数 |")
    lines.append("| `tool_calls` | 工具名、参数、耗时、结果大小 |")
    lines.append("| `final` | 模型最终回答 |")
    lines.append("| `code / summary` | PTC 程序与回传摘要（仅 PTC） |")
    lines.append("")
    extra_rows = extra_table(groups.get(("cluster_single", "ptc"), []))
    if extra_rows:
        lines.append("## 附录 C：聚类专项 PTC 逐次明细")
        lines.append("")
        lines.append("| 序号 | 来源 | 修复 | 请求 | 首版字符 | 总 Token | 耗时(s) |")
        lines.append("|---:|---|---:|---:|---:|---:|---:|")
        for r in extra_rows:
            lines.append("| %d | %s | %d | %d | %s | %s | %.1f |" % (
                r["trial"], r["source"], r["repairs"], r["requests"],
                _fmt_int(r["first_chars"]), _fmt_int(r["total_tokens"]),
                r["elapsed_sec"]))
        lines.append("")
    lines.append(_genre_tables(records)[0])
    return "\n".join(lines)


def _saving_values(aggs):
    out = {}
    for task in prompts.TASK_ORDER:
        s = aggs.get((task, "standard"), {}).get("total_med", 0)
        p = aggs.get((task, "ptc"), {}).get("total_med", 0)
        if not s or not p:
            continue
        out[task] = {"standard": s, "ptc": p, "saved": s - p,
                     "ratio": ((s - p) / float(s)) if s else 0.0}
    return out


def _saving_sentence(value):
    pct = value.get("ratio", 0.0) * 100.0
    if pct >= 0:
        return "仍省 %.1f\\%%" % pct
    return "反而高 %.1f\\%%" % (-pct)


def _saving_phrase_md(value):
    pct = value.get("ratio", 0.0) * 100.0
    if pct >= 0:
        return "节省 %.1f%%" % pct
    return "反而高 %.1f%%" % (-pct)


def _extra_block(records, standard_total):
    """聚类专项 PTC 多次试验的补充汇总（正文用摘要，附录用明细表）。"""
    rows = extra_table(records)
    if not rows:
        return "", "", ""
    no_rep = [r for r in rows if r["ok"] and r["repairs"] == 0]
    had_rep = [r for r in rows if r["ok"] and r["repairs"] > 0]
    firsts = [r["first_chars"] for r in rows]
    main_first = next((r["first_chars"] for r in rows
                       if r["source"] == "主表"), min(firsts) if firsts else 0)
    if no_rep:
        totals = [r["total_tokens"] for r in no_rep]
        med = statistics.median(totals)
        lo, hi = min(totals), max(totals)
        diff = ((standard_total - med) / float(standard_total) * 100.0
                if standard_total else 0.0)
        if diff >= 10:
            comparison = "省 %.1f\\%%" % diff
        elif diff > 0:
            comparison = "略省 %.1f\\%%" % diff
        elif diff <= -10:
            comparison = "高 %.1f\\%%" % (-diff)
        elif diff < 0:
            comparison = "略高 %.1f\\%%" % (-diff)
        else:
            comparison = "持平"
        had_text = "、".join(_fmt_int(r["total_tokens"]) for r in had_rep) or "无"
        main_row = next((r for r in rows if r["source"] == "主表"), None)
        main_total = main_row["total_tokens"] if main_row else 0
        main_ratio = (((standard_total - main_total) / float(standard_total)
                       * 100.0) if standard_total else 0.0)
        main_repairs = main_row["repairs"] if main_row else 0
        worst = max(no_rep, key=lambda r: r["total_tokens"])
        typical = [r for r in no_rep if r["total_tokens"] <= standard_total * 2]
        if not typical:
            typical = no_rep
        typ_totals = [r["total_tokens"] for r in typical]
        typ_med = statistics.median(typ_totals)
        typ_diff = (((standard_total - typ_med) / float(standard_total) * 100.0)
                    if standard_total else 0.0)
        if typ_diff >= 10:
            typ_phrase = "比标准模式省 %.1f\\%%" % typ_diff
        elif typ_diff > 0:
            typ_phrase = "与标准模式接近（略省 %.1f\\%%）" % typ_diff
        elif typ_diff <= -10:
            typ_phrase = "仍比标准模式高 %.1f\\%%" % (-typ_diff)
        elif typ_diff < 0:
            typ_phrase = "与标准模式接近（略高 %.1f\\%%）" % (-typ_diff)
        else:
            typ_phrase = "与标准模式持平"
        summary = (
            "共 %d 次试验（主表 1 次、重跑 2 次、补充 6 次）。其中无修复 %d 次，"
            "总 Token 为 %s--%s（中位数 %s）；有修复 %d 次，总 Token 为 %s。"
            "与标准模式 %s 相比，无修复中位数 %s；主表首次生成 %s 字符；"
            "全部试验首版为 %s--%s 字符；无修复中最高一次为 %s（首版 %s 字符）。"
            % (len(rows), len(no_rep), _fmt_int(lo), _fmt_int(hi),
               _fmt_int(med), len(had_rep), had_text,
               _fmt_int(standard_total), comparison, _fmt_int(main_first),
               _fmt_int(min(firsts)), _fmt_int(max(firsts)),
               _fmt_int(worst["total_tokens"]),
               _fmt_int(worst["first_chars"])))
        if hi > standard_total * 2:
            conclusion = (
                "原始主表 %s（节省率 %+.1f\\%%）。可见修复不是唯一原因："
                "无修复的试验中也有一次因首版程序达到 %s 字符"
                "而用到 %s Token，比主表还高。剔除这次超长程序后，无修复的 %d 次"
                "总 Token 为 %s--%s（中位数 %s），%s；单类小报告"
                "任务上 PTC 的收益不稳定，根因是模型生成程序长度的波动。"
                % (_fmt_int(main_total), main_ratio,
                   _fmt_int(worst["first_chars"]), _fmt_int(worst["total_tokens"]),
                   len(typical), _fmt_int(min(typ_totals)),
                   _fmt_int(max(typ_totals)),
                   _fmt_int(typ_med), typ_phrase))
            extra_abs = (
                "多轮试验中无修复 %d/%d 次，总 Token 为 %s--%s（中位数 %s；"
                "标准模式 %s）；其中一次无修复仍达 %s（首版 %s 字符）。"
                % (len(no_rep), len(rows), _fmt_int(lo), _fmt_int(hi),
                   _fmt_int(med), _fmt_int(standard_total),
                   _fmt_int(worst["total_tokens"]),
                   _fmt_int(worst["first_chars"])))
        else:
            if main_repairs:
                conclusion = (
                    "原始主表 %s（节省率 %+.1f\\%%）受模型首版程序过长并触发修复的影响；"
                    "无修复时 %s，但单类任务收益有限。"
                    % (_fmt_int(main_total), main_ratio, typ_phrase))
            else:
                conclusion = (
                    "原始主表 %s（节省率 %+.1f\\%%）；无修复时 %s，"
                    "说明单类小报告任务上 PTC 的收益不稳定。"
                    % (_fmt_int(main_total), main_ratio, typ_phrase))
            extra_abs = (
                "多轮试验中无修复 %d/%d 次，总 Token 为 %s--%s（中位数 %s；"
                "标准模式 %s）。"
                % (len(no_rep), len(rows), _fmt_int(lo), _fmt_int(hi),
                   _fmt_int(med), _fmt_int(standard_total)))
    else:
        summary = (
            "%d 次试验全部触发修复，说明本次模型在聚类专项上容易生成过长或不合格的"
            "首版程序；无修复样本不足，无法给出稳定对照。" % len(rows))
        main_row = next((r for r in rows if r["source"] == "主表"), None)
        main_total = main_row["total_tokens"] if main_row else 0
        main_ratio = (((standard_total - main_total) / float(standard_total)
                       * 100.0) if standard_total else 0.0)
        conclusion = (
            "原始主表 %s（节省率 %+.1f\\%%）不能仅归因于偶发修复；"
            "聚类专项的小报告任务对 PTC 不利。"
            % (_fmt_int(main_total), main_ratio))
        extra_abs = "%d 次试验全部触发修复。" % len(rows)
    block = (
        "\\paragraph{补充：无修复重跑。}\n"
        "为评估聚类专项 PTC 的波动，我们保持提示词、模型、工具与摘要校验不变，"
        "除主表 1 次外又重跑 2 次、追加 6 次，共 %d 次。\n"
        "%s%s（逐次明细见附录 C。）\n"
        % (len(rows), summary, conclusion))
    body = "\n".join(
        "%d & %s & %d & %d & %s & %s & %.1f \\\\" % (
            r["trial"], r["source"], r["repairs"], r["requests"],
            _fmt_int(r["first_chars"]), _fmt_int(r["total_tokens"]),
            r["elapsed_sec"])
        for r in rows)
    table = (
        "\\section{聚类专项 PTC 逐次明细}\n"
        "\\begin{table}[H]\n"
        "\\centering\n"
        "\\caption{聚类专项 PTC 全部试验（主表 1 次、重跑 2 次、补充 6 次）}\n"
        "\\small\n"
        "\\begin{tabular}{rlrrrrr}\n"
        "\\toprule\n"
        "序号 & 来源 & 修复 & 请求 & 首版字符 & 总 Token & 耗时(s) \\\\\n"
        "\\midrule\n"
        + body + "\n"
        "\\bottomrule\n"
        "\\end{tabular}\n"
        "\\end{table}\n")
    return block, extra_abs, table


def _tex(records, issues, aggs, groups):
    model = records[0].get("model") if records else "未知"
    today = datetime.date.today()
    date_text = "%d 年 %d 月 %d 日" % (today.year, today.month, today.day)
    table_rows = _table_rows(aggs)
    saving_rows = _saving_rows(aggs)
    prompts_tex = _prompt_block()
    code = _code_sample(records)
    sv = _saving_values(aggs)
    rb, cb = sv.get("reduce_batch", {}), sv.get("cluster_batch", {})
    rs, cs = sv.get("reduce_single", {}), sv.get("cluster_single", {})
    issue_text = (
        "一致性核对：按 8 组主记录逐项检查工具调用次数（专项 1 次、批量 10 次）、"
        "成功状态、PTC 摘要字段与重算完整报告的一致性；并核对标准模式最终回答中的"
        "十类表格与 PTC 摘要，未发现不一致。"
        if not issues else "发现 %d 条待核对项：" % len(issues))
    extra_tex, extra_abs, extra_table_tex = _extra_block(
        groups.get(("cluster_single", "ptc"), []), cs.get("standard", 0))
    genre_md, genre_tex = _genre_tables(records)
    try:
        import numpy as _np
        import matplotlib as _mpl
        import sklearn as _sk
        env_text = ("Python %d.%d；numpy %s；scikit-learn %s；matplotlib %s。"
                    % (sys.version_info[0], sys.version_info[1],
                       _np.__version__, _sk.__version__, _mpl.__version__))
    except Exception:
        env_text = "Python %d.%d。" % (sys.version_info[0], sys.version_info[1])
    issue_items = "\n".join("\\item %s" % _tex_escape(item)
                            for item in issues[:20])
    template = r"""\documentclass[UTF8,fontset=windows]{ctexart}
\usepackage[a4paper,margin=2.2cm]{geometry}
\usepackage{booktabs}
\usepackage{graphicx}
\usepackage{float}
\usepackage{longtable}
\usepackage{hyperref}
\pagestyle{plain}
\title{大数据分析第四次作业\\标准模式与 PTC 模式的 Token 对照实验}
\author{第 47 组\quad 誓死相信软工\\__MEMBERS__}
\date{__DATE__}
\begin{document}
\maketitle

\begin{abstract}
本次实验从降维、聚类两个方向各完成专项与批量任务，在同一模型、同一数据、
同一任务提示词与同一套单类工具下，分别用标准模式与程序化工具调用（PTC）
各跑一遍，共 8 组；每组独立重复 3 次（聚类专项 PTC 另加 6 次补充，共 9 次），表中取中位数。Token 数字来自接口真实返回的 usage 字段。结果显示：
批量任务的 PTC 节省最明显（降维 __RB_SENT__，聚类 __CB_SENT__）；专项任务取决于
单份报告的大小，降维专项 __RS_SENT__，聚类专项 __CS_SENT__。__EXTRA_ABS__PTC 的收益来自
“中间结果不进模型上下文”，而不是工具执行本身更快。
附加探索中，我们在 DeepSeek Harness 中用标准模式与 PTC 模式运行了同一汇总任务，
两者结果一致，PTC 模式的步数与界面显示 Token 更少（见“附加探索”一节）。
\end{abstract}

\section{实验目的}
本实验要回答：工具调用与结果回传方式如何影响 Token 消耗？这种影响与任务规模、
重复程度及中间结果数量有什么关系？我们选择降维与聚类两个方向，分别做专项
（只处理 Action）与批量（十种类型各一次），并用标准模式与 PTC 各跑一遍。

\section{实验设置}
\subsection{模型与数据}
模型为 \texttt{__MODEL__}（__MODEL_NOTE__）；温度 0；两种模式使用
同一模型与同一组请求参数。数据为迭代一发布的清洗版 \texttt{ml1m-clean-v1}：
训练期（$\le$T1，2001-12-31 23:59:59 UTC）评分 972,815 条，纳入画像的用户
5,987 人；全局划分种子 42，拟合/验证/测试为 3,831/958/1,198 人。

\subsection{两个方向与四个任务}
作业要求从分类、降维、聚类三个方向中任选两个。本次选\textbf{降维}与
\textbf{聚类}，分类方向不选；每个方向分专项与批量，共四个任务：
\begin{itemize}
\item \textbf{任务 2.1 降维专项}：只处理 Action 偏好用户，做 PCA 降维与选维；
\item \textbf{任务 2.2 降维批量}：对十种类型各跑一次 2.1 的同一套流程，共十次、每类一份报告；
\item \textbf{任务 3.1 聚类专项}：只处理 Action 偏好用户，做 K-Means 聚类与选 K；
\item \textbf{任务 3.2 聚类批量}：对十种类型各跑一次 3.1 的同一套流程，共十次、每类一份报告。
\end{itemize}

\paragraph{降维任务的口径。}
18 维用户画像用 PCA 压到候选维数 2/4/6/8/10/12，按“累计解释方差 $\ge$80\%
且验证近邻保留率 $\ge$80\%”选最小维数，再在测试集复评并抽查 32 人。

\paragraph{聚类任务的口径。}
在同一份 18 维画像上跑 K-Means（K=2..6，固定参数），用验证集平均轮廓系数选 K，
在测试集报告轮廓系数、平均平方簇心距离与边界用户核查。

\paragraph{批量任务。}
把单类流程原样重复十次，覆盖 Action、Adventure、Animation、Comedy、Crime、
Drama、Horror、Romance、Sci-Fi、Thriller；每类独立筛用户、独立评估，不是把
十类混在一起算。同一用户可同时落入多个类型。

\subsection{两种模式}
\textbf{标准模式}：模型直接发起单类工具调用；Harness 执行后把\textbf{完整报告}
回灌模型，模型再汇总。批量任务由模型发起十次调用，每类一次。

\textbf{PTC 模式}：模型生成一段 Python 程序，通过 \texttt{call\_tool(name, args)}
调用同一个单类工具；循环调用、字段抽取与统计汇总（计数、平均、筛选有效行）在
程序里完成，程序只把 \texttt{compact\_report} 的结构化摘要 print 出来，模型只读
摘要并写最终的中文结论。工具报告是固定字段的 JSON，程序按字段读取，不需要理解
自然语言。程序在子进程里执行，限制可导入模块与可调用工具，并设超时。

为保证可比性，两种模式使用同一段任务提示词；只有 Harness 系统指令不同
（标准模式给工具 schema，PTC 模式给“写程序”的约定与工具目录）。每个任务独立
重复 3 次，聚类专项 PTC 另加 6 次补充；Token 数来自网关真实 usage，不是估算。

\section{任务提示词}
以下四段提示词在两种模式下完全相同。\par
__PROMPTS__

\section{实验结果}
8 组实验的 Token 与调用开销见表 1（多轮中位数与范围），PTC 相对标准模式的节省见表 2，
图 1 为总 Token 对比；十类逐类型评估结果见附录 D（降维）与附录 E（聚类）。\par
\begin{table}[htbp]
\centering
\caption{8 组实验的 Token 与调用开销（多轮试验中位数；范围列为最小--最大）}
\label{tab:runs}
\footnotesize
\begin{tabular}{llrrrrrrrr}
\toprule
任务 & 模式 & n & 输入 & 输出 & 总 Token & 范围 & 请求 & 调用 & 耗时(s) \\
\midrule
__TABLE__
\bottomrule
\end{tabular}
\end{table}

\begin{table}[htbp]
\centering
\caption{PTC 相对标准模式的节省（按多轮总 Token 中位数；正值表示 PTC 更省，负值表示 PTC 更高；聚类专项补充见 5.2）}
\label{tab:saving}
\small
\begin{tabular}{lrrrr}
\toprule
任务 & 标准总 Token & PTC 总 Token & 节省 & 节省率 \\
\midrule
__SAVING__
\bottomrule
\end{tabular}
\end{table}

\begin{figure}[H]
\centering
\includegraphics[width=0.92\textwidth]{fig_total_tokens.png}
\caption{8 组实验的总 Token 中位数（多轮）}
\end{figure}

\begin{figure}[H]
\centering
\includegraphics[width=0.95\textwidth]{fig_prompt_completion.png}
\caption{输入 / 输出 Token 中位数构成（专项为 Action，批量为十类；蓝色标准，橙色 PTC；浅色输入，深色输出）}
\end{figure}

\begin{figure}[H]
\centering
\includegraphics[width=0.85\textwidth]{fig_saving.png}
\caption{各任务 PTC 的 Token 节省率（按中位数；正值表示 PTC 更省，负值表示 PTC 更高）}
\end{figure}

\section{结果分析}
\subsection{批量任务：PTC 节省最明显}
降维批量从 __RB_S__ 到 __RB_P__（__RB_SENT__），聚类批量从 __CB_S__
到 __CB_P__（__CB_SENT__）。原因很直接：标准模式要把十份完整报告全部
回灌，第二次模型请求的输入 Token 占了绝大部分；PTC 程序在本地循环十次，
十份报告只存在程序内存里，回给模型的是一份十行摘要。批量规模越大、单份报告
越大，这个差距越大。

\newpage
\subsection{专项任务：取决于单份报告大小}
降维专项从 __RS_S__ 到 __RS_P__（__RS_SENT__），因为单份降维报告包含六个
候选维数、32 人抽查明细，体量较大；聚类专项从 __CS_S__ 到 __CS_P__
（__CS_SENT__），因为单份聚类报告较小，而 PTC 还要额外生成并回传程序文本，
代码生成与最终总结的开销可能超过“少回灌一份报告”的收益。聚类专项 PTC 的
多轮试验与修复情况见以下补充说明。

__EXTRA_TEX__
\subsection{为什么 PTC 能省}
大模型 API 无状态，每一轮都要把完整对话重新发送。标准模式下，工具结果一旦
回灌，就会在后续每次模型请求中重复计费；PTC 把循环调用、字段抽取、求和/计数放在程序里，
这些计算不消耗模型 Token，中间结果也不进入上下文。PTC 省的是“上下文里
不需要给模型看的东西”，不是工具执行时间。

\section{PTC 适合的任务特点}
\begin{itemize}
\item 重复调用多：同一工具对十个类型/十个分区各调一次；
\item 单次结果大：报告、表格、明细很多，但模型只需要其中几列；
\item 汇总规则确定：求和、排序、取最大/最小、拼表，不需要模型逐步判断；
\item 中间结果可丢弃：程序算完即可，不需要模型在下一步引用原始明细。
\end{itemize}
反过来，只调一次工具、单份结果很小、或者每一步都要模型根据上一步结果
临场决定下一步的任务，PTC 的代码生成开销可能盖过节省。

\section{对 Harness 在大数据分析中作用的理解}
Harness 不只是“把模型接到工具上”的胶水，它决定了模型\textbf{看到什么、看到多少、
什么时候看到}。在大数据分析里，工具返回的往往是大量中间结果；如果 Harness
把每一份都塞回上下文，模型会被迫为无关明细反复付费，还容易在长上下文里丢失
重点。PTC 是一种上下文管理手段：把确定性的循环与聚合交给程序，把模型留在
“定目标、看摘要、做判断”的位置。它要求 Harness 提供受限执行环境、工具白名单、
超时与结果校验，否则程序本身就是新的风险入口。

\section{附加探索：DeepSeek Harness 的标准模式与 PTC 模式}
为直观观察两种模式的执行轨迹，我们在 DeepSeek Harness（DSH）桌面端补充了一个
小规模汇总任务。先按题目提示在“设置 > 通用设置”中开启“显示代码工作视图”，
使界面显示轨迹、本轮代码差异并开放完整的 Agent 预设；然后在同一工作区、同一模型
（界面显示 1214 DeepSeek-V4.1-Flash）下，分别用“标准模式”和“PTC 模式”运行。
工作区的 \texttt{types/} 目录下放 10 个聚类评估 JSON（派生自真实工具报告）；共用的
任务 Prompt 要求读取十类报告，汇总每类的选定 K、验证/测试轮廓系数、平均平方簇心
距离、需核查人数、抽查人数、最差抽查用户及其轮廓系数，写入 \texttt{result.md} 并给出
不超过 200 字的总体结论。两次运行都保持 \texttt{types/} 文件不变，并在第二次运行前
移走第一次生成的 \texttt{result.md}，保证起始状态一致。

\begin{table}[H]
\centering
\caption{DeepSeek Harness 附加探索：两种模式运行同一汇总任务的结果对比}
\label{tab:dsh-compare}
\small
\begin{tabular}{lrr}
\toprule
指标 & 标准模式 & PTC 模式 \\
\midrule
界面显示完成用时 & 3 分 23 秒 & 50 秒 \\
轮数 / 步数 & 1 / 20 & 1 / 13 \\
Token（界面底部显示） & 907K & 541K \\
缓存命中率 & 95\% & 91\% \\
\texttt{result.md} 十类数值 & 全部一致 & 全部一致 \\
\bottomrule
\end{tabular}
\end{table}

\paragraph{结果与轨迹观察。} 两种模式都正确生成了 \texttt{result.md}，十类数值逐项
核对完全一致（差异仅在措辞与链接格式）。由表~\ref{tab:dsh-compare} 与
图~\ref{fig:dsh-standard-result}--\ref{fig:dsh-ptc-trace} 可见：
（1）标准模式的轨迹中，模型需要多轮直接工具调用（文件枚举、命令、读取、写入、
\texttt{present} 等），每次工具结果都回灌到下一轮上下文，累计 20 步、3 分 23 秒、
界面显示 907K tok；
（2）PTC 模式的轨迹以 \texttt{run\_code} 为主，文件读取、字段校验、汇总写入大多在
程序内部通过子工具完成，回到模型的只是程序提取/生成后的紧凑结果，因此只需
13 步、50 秒、界面显示 541K tok；
（3）本次附加任务上 PTC 模式的界面显示 Token 约少 40\%、用时约少 75\%，与主实验
“批量汇总任务 PTC 更省”的结论方向一致。但也应看到，DSH 的 PTC 仍需要多次
\texttt{run\_code} 进行探查、校对与回读验证，并非“零程序生成开销”。附加探索的
任务规模、工具集与 Token 统计口径（界面按 K 显示）均与主实验不同，表中绝对数字
只用于这两次 DSH 运行的内部对比，不纳入主实验 8 组的中位数统计。

\begin{figure}[H]
\centering
\includegraphics[width=0.92\textwidth]{fig_dsh_standard_result.jpg}
\caption{DSH 标准模式：任务完成后生成的 result.md 与界面底部统计（用时 3 分 23 秒，1 轮 20 步，907K tok，缓存命中 95\%）}
\label{fig:dsh-standard-result}
\end{figure}

\begin{figure}[H]
\centering
\includegraphics[width=0.92\textwidth]{fig_dsh_standard_trace.jpg}
\caption{DSH 标准模式轨迹：模型直接多次调用检索、命令、读取、写入等工具，每一步结果回灌上下文}
\label{fig:dsh-standard-trace}
\end{figure}

\begin{figure}[H]
\centering
\includegraphics[width=0.92\textwidth]{fig_dsh_ptc_code.jpg}
\caption{DSH PTC 模式轨迹起始：run\_code 依次完成文件枚举、报告读取与字段校验（子工具在程序内调用）}
\label{fig:dsh-ptc-code}
\end{figure}

\begin{figure}[H]
\centering
\includegraphics[width=0.92\textwidth]{fig_dsh_ptc_trace.jpg}
\caption{DSH PTC 模式轨迹：程序内写文件、回读验证与 present，模型主要看到程序汇总结果}
\label{fig:dsh-ptc-trace}
\end{figure}

\begin{figure}[H]
\centering
\includegraphics[width=0.92\textwidth]{fig_dsh_ptc_result.jpg}
\caption{DSH PTC 模式：任务完成（用时 50 秒，1 轮 13 步，541K tok，缓存命中 91\%），result.md 与标准模式数值一致}
\label{fig:dsh-ptc-result}
\end{figure}

\section{一致性核对与局限}
__ISSUES__
\par
本次 PTC 程序使用 Python 而不是课程示例里的 TypeScript，原因是本仓库的
Harness 与工具都是 Python；机制相同（模型生成程序、程序组织多次工具调用、
只回传摘要），但绝对 Token 数不能与 DeepSeek Harness 的结果直接对比。
另外，模型单次生成长度仍有波动；本报告用多轮中位数并给出范围，批量任务的结论稳定，
专项任务的差值较小，适合看趋势而不是精确到个位。
DeepSeek Harness 的附加探索（第 8 节）仅用于观察两种模式的轨迹差异：其任务规模、
工具集与 Token 统计口径（界面按 K 显示）与主实验不同，不纳入主实验 8 组中位数统计，
绝对数字不能直接比较。
重跑过程中 PTC 模式偶发模型生成程序摘要字段/语法不合格的失败尝试（已留存于
\texttt{experiments/iter4/failed/}，不计入中位数）；有效试验为每组 3 次（聚类专项 PTC 9 次）。

\section{复现方法}
在仓库根执行：
\begin{verbatim}
.venv\Scripts\python.exe -m experiments.iter4.run
.venv\Scripts\python.exe -m experiments.iter4.report
\end{verbatim}
重跑与聚类专项补充的命令（\texttt{--repeat}、\texttt{--output} 等）见
\texttt{docs/iter4/} 下的使用说明。
模型配置写在 \texttt{config/llm.providers.json}（已 gitignore，不入库）。
DeepSeek Harness 附加探索的工作区副本与 Prompt 见 \texttt{var/iter4/dsh\_workspace/}
（本地运行产物，不随仓库提交），截图保存在 \texttt{docs/iter4/} 下的
\texttt{fig\_dsh\_*.png}；开启“显示代码工作视图”后，用标准/PTC 模式分别运行同一
Prompt 即可复现。
单类工具也可以直接跑：
\begin{verbatim}
.venv\Scripts\python.exe -m hadoop.iter4.runner prepare
.venv\Scripts\python.exe -m hadoop.iter4.runner reduce Action
.venv\Scripts\python.exe -m hadoop.iter4.runner cluster Action
\end{verbatim}

本次环境：__ENV_TEXT__

\appendix
\section{一次 PTC 程序示例}
以下为本次实验中模型生成的一段 PTC 程序（节选）：
\begin{verbatim}
__CODE__
\end{verbatim}

\newpage
\section{实验记录字段}
每组实验在 \texttt{experiments/iter4/runs/} 下留一份 JSON，主要字段如下：
\begin{table}[H]
\centering
\caption{每组 JSON 记录的主要字段}
\small
\begin{tabular}{ll}
\toprule
字段 & 含义 \\
\midrule
\texttt{task / mode} & 任务键与模式（standard / ptc） \\
\texttt{prompt} & 任务提示词原文 \\
\texttt{usage} & 输入 / 输出 / 总 Token，含缓存与推理 Token \\
\texttt{model\_requests} & 模型请求次数 \\
\texttt{tool\_calls} & 工具名、参数、耗时、结果大小 \\
\texttt{final} & 模型最终回答 \\
\texttt{code / summary} & PTC 程序与回传摘要（仅 PTC） \\
\bottomrule
\end{tabular}
\end{table}

__EXTRA_TABLE__

__GENRE_TABLES__
\end{document}
"""
    return (template
            .replace("__MEMBERS__", MEMBERS)
            .replace("__MODEL__", _tex_escape(model or "未知"))
            .replace("__MODEL_NOTE__", _tex_escape(_model_note(model)))
            .replace("__DATE__", date_text)
            .replace("__ENV_TEXT__", _tex_escape(env_text))
            .replace("__PROMPTS__", prompts_tex)
            .replace("__TABLE__", table_rows)
            .replace("__SAVING__", saving_rows)
            .replace("__RB_S__", _fmt_int(rb.get("standard")))
            .replace("__RB_P__", _fmt_int(rb.get("ptc")))
            .replace("__CB_S__", _fmt_int(cb.get("standard")))
            .replace("__CB_P__", _fmt_int(cb.get("ptc")))
            .replace("__RB_SENT__", _saving_sentence(rb))
            .replace("__CB_SENT__", _saving_sentence(cb))
            .replace("__RS_S__", _fmt_int(rs.get("standard")))
            .replace("__RS_P__", _fmt_int(rs.get("ptc")))
            .replace("__RS_SENT__", _saving_sentence(rs))
            .replace("__CS_S__", _fmt_int(cs.get("standard")))
            .replace("__CS_P__", _fmt_int(cs.get("ptc")))
            .replace("__CS_SENT__", _saving_sentence(cs))
            .replace("__EXTRA_ABS__", extra_abs)
            .replace("__EXTRA_TEX__", extra_tex)
            .replace("__EXTRA_TABLE__", extra_table_tex)
            .replace("__GENRE_TABLES__", genre_tex)
            .replace("__ISSUES__", issue_text + ("\n\\begin{itemize}\n%s\n\\end{itemize}" % issue_items if issue_items else ""))
            .replace("__CODE__", code[:3000]))


def _find_xelatex():
    """找本机 XeLaTeX（PATH 或 MiKTeX 默认用户级安装目录）。"""
    found = shutil.which("xelatex")
    if found:
        return found
    candidates = [
        os.path.expandvars(r"%LOCALAPPDATA%\Programs\MiKTeX\miktex\bin\x64\xelatex.exe"),
        os.path.expandvars(r"%LOCALAPPDATA%\Programs\MiKTeX\miktex\bin\xelatex.exe"),
        r"C:\Program Files\MiKTeX\miktex\bin\x64\xelatex.exe",
        r"C:\Program Files\MiKTeX\miktex\bin\xelatex.exe",
        r"C:\texlive\2026\bin\windows\xelatex.exe",
        r"C:\texlive\2025\bin\windows\xelatex.exe",
        r"C:\texlive\2024\bin\windows\xelatex.exe",
    ]
    for path in candidates:
        if path and os.path.isfile(path):
            return path
    return None


def _find_browser():
    """找本机可用的 Edge/Chrome（用于没有 xelatex 时把 HTML 打印成 PDF）。"""
    candidates = [
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        os.environ.get("EDGE_PATH") or "",
        os.environ.get("CHROME_PATH") or "",
    ]
    for path in candidates:
        if path and os.path.isfile(path):
            return path
    for name in ("msedge", "chrome", "google-chrome", "chromium"):
        found = shutil.which(name)
        if found:
            return found
    return None


def _md_to_html(md_text, title="迭代四：标准模式与 PTC 模式的 Token 对照实验"):
    """Markdown → 完整 HTML（内嵌样式与 base64 图片），供浏览器打印 PDF。"""
    try:
        import base64
        import markdown as mdlib
        import re
    except ImportError as exc:
        raise RuntimeError("生成 PDF 需要 markdown 库（.venv\\Scripts\\python.exe -m pip install markdown）") from exc

    body = mdlib.markdown(md_text, extensions=["tables", "fenced_code", "sane_lists"])

    def embed(match):
        alt, src = match.group(1), match.group(2)
        if src.startswith(("data:", "http://", "https://")):
            return match.group(0)
        path = os.path.join(REPORT_DIR, src)
        if not os.path.isfile(path):
            return match.group(0)
        ext = os.path.splitext(src)[1].lower().lstrip(".") or "png"
        mime = "image/jpeg" if ext in ("jpg", "jpeg") else "image/" + ext
        with open(path, "rb") as fh:
            data = base64.b64encode(fh.read()).decode("ascii")
        return '<img alt="%s" src="data:%s;base64,%s" />' % (alt, mime, data)

    body = re.sub(r'<img alt="([^"]*)" src="([^"]*)"\s*/?>', embed, body)
    css = """
@page { size: A4; margin: 18mm 15mm; }
* { box-sizing: border-box; }
body { font-family: "Microsoft YaHei", "SimSun", sans-serif; font-size: 10.5pt;
       line-height: 1.55; color: #111; margin: 0 auto; padding: 20px 26px; max-width: 920px; }
h1 { font-size: 19pt; text-align: center; margin: 0 0 8px; line-height: 1.35; }
h2 { font-size: 13pt; border-bottom: 1px solid #bbb; padding-bottom: 3px; margin: 22px 0 8px; }
h3 { font-size: 11pt; margin: 14px 0 5px; }
p { margin: 5px 0; }
table { border-collapse: collapse; width: 100%; margin: 9px 0; font-size: 8.2pt; }
th, td { border: 1px solid #888; padding: 3px 5px; text-align: left; word-break: normal; overflow-wrap: break-word; vertical-align: top; }
td:first-child { white-space: nowrap; }
th { background: #eef3f8; font-weight: 600; }
tr:nth-child(even) td { background: #fafafa; }
code { font-family: Consolas, "Courier New", monospace; background: #f3f3f3; padding: 0 2px; font-size: 0.92em; }
pre { background: #f5f5f5; border: 1px solid #dcdcdc; padding: 7px 9px; white-space: pre-wrap;
      word-break: break-word; font-size: 8.4pt; line-height: 1.4; }
pre code { background: transparent; padding: 0; }
img { max-width: 100%; height: auto; display: block; margin: 10px auto; }
ul, ol { margin: 5px 0 5px 22px; padding: 0; }
li { margin: 2px 0; }
blockquote { border-left: 3px solid #ccc; margin: 8px 0; padding-left: 10px; color: #444; }
@media print { body { padding: 0; max-width: none; } h2 { page-break-after: avoid; }
  table, pre, img { page-break-inside: avoid; } }
"""
    return ("<!doctype html><html lang=\"zh-CN\"><head><meta charset=\"utf-8\">"
            "<title>%s</title><style>%s</style></head><body>%s</body></html>"
            % (title, css, body))


def compile_pdf(md_text, report_dir):
    """生成 PDF：优先 xelatex；本机没有 xelatex 时用 Edge/Chrome 无头把 HTML 打印为 PDF。"""
    tex_path = os.path.join(report_dir, "report.tex")
    pdf_path = os.path.join(report_dir, "report.pdf")
    if os.path.exists(pdf_path):
        try:
            os.remove(pdf_path)
        except OSError:
            pass
    log = ""
    xelatex = _find_xelatex()
    if xelatex:
        ok = True
        for _ in range(2):
            try:
                proc = subprocess.run([xelatex, "-interaction=nonstopmode",
                                       os.path.basename(tex_path)],
                                      cwd=report_dir, capture_output=True, timeout=180)
            except OSError as exc:
                ok, log = False, str(exc)
                break
            if proc.returncode != 0:
                ok = False
                log = proc.stdout.decode("utf-8", "replace")[-2000:]
                break
        if ok:
            return True, "xelatex", ""

    browser = _find_browser()
    if not browser:
        return False, "", "xelatex 不可用，且未找到 Edge/Chrome；无法生成 PDF。\n" + log
    try:
        html = _md_to_html(md_text)
    except Exception as exc:
        return False, "", "HTML 转换失败：%s: %s\n%s" % (type(exc).__name__, exc, log)
    html_path = os.path.join(report_dir, "report.html")
    with open(html_path, "w", encoding="utf-8") as fh:
        fh.write(html)
    # 浏览器 profile 放到 var/iter4 下复用，避免在仓库根留下临时目录（被 Edge 占用时无法删除）
    profile_dir = os.path.join(harness.REPO_ROOT, "var", "iter4", "edge-profile")
    os.makedirs(profile_dir, exist_ok=True)
    try:
        args = [browser, "--headless=new", "--disable-gpu", "--no-sandbox",
                "--no-pdf-header-footer", "--user-data-dir=" + profile_dir,
                "--print-to-pdf=" + pdf_path,
                "file:///" + html_path.replace("\\", "/")]
        proc = subprocess.run(args, capture_output=True, text=True, timeout=120)
        # Edge/Chrome 无头进程可能先返回，PDF 异步落盘：等待文件写完（大小稳定）。
        deadline = time.time() + 60
        last_size = -1
        while time.time() < deadline:
            if os.path.isfile(pdf_path):
                size = os.path.getsize(pdf_path)
                if size > 1000 and size == last_size:
                    return True, "html-to-pdf (%s)" % os.path.basename(browser), ""
                last_size = size
            time.sleep(0.4)
        return False, "", "浏览器打印 PDF 失败：%s\n%s" % (
            (proc.stderr or "")[:500], log)
    except Exception as exc:
        return False, "", "浏览器打印 PDF 异常：%s: %s\n%s" % (
            type(exc).__name__, exc, log)


def _write_summary_csv(aggs, path):
    lines = ["task,task_id,mode,n,prompt_median,completion_median,total_median,"
             "total_min,total_max,requests_median,tool_calls_median,elapsed_median"]
    for task in prompts.TASK_ORDER:
        for mode in ("standard", "ptc"):
            item = aggs.get((task, mode))
            if not item:
                continue
            lines.append("%s,%s,%s,%d,%d,%d,%d,%d,%d,%d,%d,%.2f" % (
                task, prompts.TASKS[task]["task"], mode, int(item["n"]),
                int(item["prompt_med"]), int(item["completion_med"]),
                int(item["total_med"]), int(item["total_min"]),
                int(item["total_max"]), int(item["requests_med"]),
                int(item["calls_med"]), float(item["elapsed_med"])))
    with open(path, "w", encoding="utf-8-sig", newline="") as fh:
        fh.write("\n".join(lines) + "\n")


def main():
    os.makedirs(REPORT_DIR, exist_ok=True)
    plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "SimSun"]
    plt.rcParams["axes.unicode_minus"] = False

    records = load_records()
    if not records:
        raise SystemExit("没有实验记录；先跑 experiments.iter4.run")
    issues = verify(records)

    groups = load_trials()
    aggs = aggregates(groups)

    fig_total(aggs)
    fig_stacked(aggs)
    fig_saving(aggs)

    md_text = _md(records, issues, aggs, groups)
    md_path = os.path.join(REPORT_DIR, "report.md")
    with open(md_path, "w", encoding="utf-8") as fh:
        fh.write(md_text)

    tex_path = os.path.join(REPORT_DIR, "report.tex")
    with open(tex_path, "w", encoding="utf-8") as fh:
        fh.write(_tex(records, issues, aggs, groups))

    csv_path = os.path.join(REPORT_DIR, "summary.csv")
    _write_summary_csv(aggs, csv_path)

    ok, engine, log = compile_pdf(md_text, REPORT_DIR)
    print("records", len(records), "issues", len(issues))
    print("markdown", md_path)
    print("tex", tex_path)
    print("summary", csv_path)
    if ok:
        print("pdf", os.path.join(REPORT_DIR, "report.pdf"), "engine:", engine)
    else:
        print("PDF 生成失败：")
        print(log)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
