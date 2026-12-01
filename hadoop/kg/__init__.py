# -*- coding: utf-8 -*-
"""kg —— 迭代三的知识图谱（构图、投影、三类分析、查询）。

分层：本包只做取数、构图、计算与落盘，不依赖 `mcpserver`（服务层反向依赖本包）。
入口在 `kg.list_versions` —— 服务层只调用 `api` 里的函数，不直接碰内部模块。
"""

from .errors import KGError  # noqa: F401
