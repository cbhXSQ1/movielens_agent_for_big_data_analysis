# -*- coding: utf-8 -*-
"""迭代四：Harness 对照实验用的两个单类工具（降维 / 聚类）。

只做任务 2.x 与 3.x 的固定口径计算，不依赖 Hadoop、不依赖虚拟机：
  * 18 维用户画像（≤T1 的高分次数占比）；
  * 全局用户划分清单（种子 42）；
  * 单类 PCA 选维与近邻验收；
  * 单类 K-Means 选 K 与边界核查。

批量任务不提供批量工具，必须由调用方（模型或 PTC 程序）循环调用十次。
"""

from . import clustering, config, data, reduction, tasks  # noqa: F401
