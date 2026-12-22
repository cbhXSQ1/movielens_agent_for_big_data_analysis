# 迭代四：标准模式与 PTC 的 Token 对照实验

本目录是第四次作业（Harness 工具调用机制对照）的实现。选「降维 + 聚类」两个方向，
每个方向做专项（Action）与批量（十类），分别用标准模式与 PTC 跑一遍，共 8 组。

完整使用说明见 `docs/iter4/迭代四_使用说明.md`（含运行命令、模式切换、结果与限制）。

> 本目录的 8 组实验固定只用两个迭代四单类工具；产品版 PTC（Agent + 前端）已适配全部 46 个工具（本地 + MCP/Hadoop）并带结果卡片，详见使用说明。

## 目录

| 路径 | 内容 |
|---|---|
| `prompts.py` | 四个任务的任务提示词与标准模式系统提示 |
| `harness.py` | 标准模式（复用 LangGraph 运行时）与 PTC 模式的执行器 |
| `fake_provider.py` | 不联网的脚本化假模型，用于 dry-run |
| `run.py` | 8 组实验的命令行入口 |
| `report.py` | 生成图、Markdown、LaTeX/PDF 报告 |
| `runs/` | 每组一份 JSON 记录（prompt、usage、工具轨迹、最终回答）+ `summary.json` |
| `report/` | `report.md`、`report.tex`、`report.pdf` 与三张图 |

## 单类工具

任务库在 `hadoop/iter4/`，只提供两个单类工具，**没有**批量工具：

- `iter4_reduce_genre(genre)`：任务 2.1，PCA 选维、近邻保留率、测试验收、抽查；
- `iter4_cluster_genre(genre)`：任务 3.1，K-Means 选 K、测试评价、边界核查。

批量任务必须由调用方循环十次——标准模式由模型发十次调用，PTC 由程序 `for` 循环。

工具也注册进了 Agent（`agent/tools.py`、`agent/tool_specs.py`），来源为 `local`，
所以前端工具表 / 离线直调可以直接看到这三个条目（含 `iter4_prepare`）。

## 运行

```bash
# 数据准备 + 8 组（真实模型）
.venv\Scripts\python.exe -m experiments.iter4.run

# 不联网，只验证流程（工具仍真实执行）
.venv\Scripts\python.exe -m experiments.iter4.run --dry-run

# 只跑一组
.venv\Scripts\python.exe -m experiments.iter4.run --tasks reduce_batch --modes ptc

# 生成报告
.venv\Scripts\python.exe -m experiments.iter4.report
```

模型从 `config/llm.providers.json` 读取（本次使用 DeepSeek 官方 API：`https://api.deepseek.com` +
`deepseek-flash`，展示名 DeepSeek V4.1 Flash 1214；也兼容 opencode-go 网关的 `deepseek-v4.1-flash`）。
报告生成优先用 `xelatex`；没有 `xelatex` 时自动用本机 Edge/Chrome 把 `report.html` 打印为
`report.pdf`（需 `.venv` 中安装 `markdown`）。
任务库也可以用 `hadoop.iter4.runner` 单独跑：

```bash
.venv\Scripts\python.exe -m hadoop.iter4.runner prepare
.venv\Scripts\python.exe -m hadoop.iter4.runner reduce Action
.venv\Scripts\python.exe -m hadoop.iter4.runner cluster Action
```

## 本次结果

模型 `deepseek-flash`（DeepSeek 官方 API，展示名 DeepSeek V4.1 Flash 1214），数据 `ml1m-clean-v1`。
每组独立重复 3 次（聚类专项 PTC 另加 6 次补充重跑，共 9 次），取总 Token 中位数；Token 为接口真实 usage。

| 任务 | 标准模式（中位数/范围） | PTC（中位数/范围） | 节省率（中位数） |
|---|---:|---:|---:|
| 降维专项（Action） | 6,089 / 6,034–6,150 | 2,474 / 1,815–5,648 | 59.4% |
| 降维批量（十类） | 43,921 / 43,776–44,419 | 8,006 / 6,932–9,376 | 81.8% |
| 聚类专项（Action） | 3,977 / 3,868–4,105 | 6,604 / 4,635–10,476 | -66.1% |
| 聚类批量（十类） | 22,844 / 22,529–23,000 | 9,622 / 9,153–9,730 | 57.9% |

批量任务 PTC 节省明显（降维 81.8%、聚类 57.9%）；专项任务取决于单份报告大小。
聚类专项 PTC 9 次中无修复 4 次、有修复 5 次，中位数 6,604，高于标准模式 3,977；
逐次明细见报告附录 C。重跑过程中 PTC 模式偶发模型生成程序摘要字段/语法不合格的
失败尝试（留存于 `experiments/iter4/failed/`），未计入中位数。完整分析见 `report/report.pdf`。

## 两种模式的口径

- 任务提示词完全相同；只有 Harness 系统指令不同。
- 标准模式：模型直接发工具调用，工具结果**完整**回灌（上限 30,000 字符/次）。
- PTC 模式：模型生成 Python 程序，程序用 `call_tool(name, args)` 调用同一个工具，
  用 `compact_report(report)` 取摘要，只把摘要 `print` 给模型。程序在子进程执行，
  限制可导入模块、可调用工具，并设超时。
- Token 来自接口真实 `usage`（输入/输出/总），不是估算；同时记录模型请求次数、
  实际工具调用次数、耗时与程序轨迹。

## 关于 DeepSeek Harness

课程示例的 PTC 是 TypeScript；本仓库的 Harness 与工具是 Python，所以 PTC 程序用
Python，机制相同。DeepSeek Harness 作为选作附加探索：报告第 8 节记录了在 DSH 桌面端
用标准模式与 PTC 模式运行同一聚类报告汇总任务（同一模型/Prompt/工作区）的轨迹对比，
两种模式生成的 `result.md` 数值一致，标准模式 20 步/3 分 23 秒/907K tok，PTC 模式
13 步/50 秒/541K tok（DSH 界面按 K 显示，不纳入主实验 8 组统计）。本仓库自定义工具
未接入 DSH，绝对 Token 数只在本仓库 Harness 内部可比，不能与 DeepSeek Harness 直接对比。
