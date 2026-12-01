# -*- coding: utf-8 -*-
"""kg/errors.py —— 知识图谱侧的结构化错误。

服务层把 `KGError` 原样转成失败信封：错误码、说明、用户下一步动作、机器可读细节各归其位。
码的取值与 `mcpserver/contract.py` 的对外清单一致，不在这里另立一套。
"""


class KGError(Exception):
    """带结构化码的知识图谱错误。

    参数：
      code             对外错误码（如 ``GRAPH_NOT_READY``）
      message          一句中文说明，面向用户，可直接转述
      suggested_action 用户下一步该做什么，写成一句中文（如"先构建一次知识图谱…"）
      details          机器可读的定位信息（编号、字段名、期望值与实际值）
    """

    def __init__(self, code, message, suggested_action=None, **details):
        Exception.__init__(self, message)
        self.code = code
        self.message = message
        self.suggested_action = suggested_action
        self.details = dict(details)
