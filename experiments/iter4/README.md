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

模型从 `config/llm.providers.json` 读取（默认 `deepseek-v4.1-flash`，opencode-go 网关）。
任务库也可以用 `hadoop.iter4.runner` 单独跑：

```bash
.venv\Scripts\python.exe -m hadoop.iter4.runner prepare
.venv\Scripts\python.exe -m hadoop.iter4.runner reduce Action
.venv\Scripts\python.exe -m hadoop.iter4.runner cluster Action
```

## 本次结果

模型 `deepseek-v4.1-flash`，数据 `ml1m-clean-v1`。每组独立重复 3 次（聚类专项 PTC
另加 6 次补充重跑，共 9 次），取总 Token 中位数；Token 为网关真实 usage。

| 任务 | 标准模式（中位数/范围） | PTC（中位数/范围） | 节省率（中位数） |
|---|---:|---:|---:|
| 降维专项（Action） | 6,029 / 5,920–6,324 | 4,237 / 3,244–4,953 | 29.7% |
| 降维批量（十类） | 44,547 / 44,168–45,043 | 7,866 / 7,176–8,462 | 82.3% |
| 聚类专项（Action） | 3,767 / 3,757–4,082 | 4,181 / 3,002–18,589 | -11.0% |
| 聚类批量（十类） | 22,719 / 22,595–23,348 | 7,573 / 7,478–8,198 | 66.7% |

批量任务 PTC 节省最明显；专项任务取决于单份报告大小。聚类专项原始单次主表为
14,223（-277.6%），由首版 8,528 字符的长程序加一次修复造成；9 次试验中无修复
4 次，总 Token 3,002–18,589（中位数 3,711），说明修复不是唯一原因，模型生成
程序长度波动才是根因。完整分析见 `report/report.pdf`。

## 两种模式的口径

- 任务提示词完全相同；只有 Harness 系统指令不同。
- 标准模式：模型直接发工具调用，工具结果**完整**回灌（上限 30,000 字符/次）。
- PTC 模式：模型生成 Python 程序，程序用 `call_tool(name, args)` 调用同一个工具，
  用 `compact_report(report)` 取摘要，只把摘要 `print` 给模型。程序在子进程执行，
  限制可导入模块、可调用工具，并设超时。
- Token 来自网关真实 `usage`（输入/输出/总），不是估算；同时记录模型请求次数、
  实际工具调用次数、耗时与程序轨迹。

## 关于 DeepSeek Harness

课程示例的 PTC 是 TypeScript；本仓库的 Harness 与工具是 Python，所以 PTC 程序用
Python，机制相同。DeepSeek Harness 只作为可选的附加探索：如果要把本仓库的工具
接进去，需要额外的工具桥接；不接也不影响 8 组主实验。报告里的绝对 Token 数
只在本仓库 Harness 内部可比，不能与 DeepSeek Harness 直接对比。
