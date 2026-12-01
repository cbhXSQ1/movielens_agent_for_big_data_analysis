# -*- coding: utf-8 -*-
"""kg/ids.py —— 编号、两处哈希与数值取整（契约 §1 与 §0 的落点）。

三件事集中在这里，避免各模块各写一份：

  * 编号生成：图谱版本 `kg-…`、六种结果编号 `rec-ct-…` 等，同一秒内重号时后缀递增；
  * 两处哈希：`params_hash`（12 位）与 `manifest_hash`（16 位），都基于规范化 JSON；
  * 取整：score 六位、score_permille 三位、轮廓与模块度四位、残差两位有效数字科学计数法。
"""

import hashlib
import json
import os
import secrets
import time

from . import spec


def canonical_json(obj):
    """规范化 JSON：键排序、去掉多余空白、UTF-8。

    契约用同一份规则算两处哈希；两侧只要有一处换了参数（例如缩进、键序），哈希就对不上。
    """
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _sha256_hex(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def params_hash(kg_version, projection_version, algorithm, algorithm_version, params):
    """参数指纹：`sha256(canonical_json({...}))[0:12]`，键集固定，不含 data_version。"""
    payload = {
        "kg_version": kg_version,
        "projection_version": projection_version,
        "algorithm": algorithm,
        "algorithm_version": algorithm_version,
        "params": params or {},
    }
    return _sha256_hex(canonical_json(payload))[:12]


def manifest_hash(manifest_without_hash):
    """清单指纹：`sha256(canonical_json(去掉 manifest_hash 的清单))[0:16]`。"""
    payload = {k: v for k, v in dict(manifest_without_hash).items() if k != "manifest_hash"}
    return _sha256_hex(canonical_json(payload))[:16]


def _stamp(now=None):
    moment = time.gmtime(now) if now is not None else time.gmtime()
    return time.strftime("%Y%m%d-%H%M%S", moment)


def new_kg_version(now=None, suffix=None):
    """图谱版本：`kg-YYYYMMDD-HHMMSS-xxxx`（与世界协调时同一秒内可重号时递增后缀）。"""
    return "%s%s-%s" % (spec.KG_VERSION_PREFIX, _stamp(now), suffix or secrets.token_hex(2))


def new_result_id(algorithm, now=None, suffix=None):
    """结果编号：前缀按算法取（`rec-ct-`、`cm-lv-` 等），后缀规则与图谱版本一致。"""
    prefix = spec.RESULT_PREFIX.get(algorithm)
    if prefix is None:
        raise ValueError("未知算法：%r" % (algorithm,))
    return "%s%s-%s" % (prefix, _stamp(now), suffix or secrets.token_hex(2))


def next_suffix(exists, now=None, width=2, start=1):
    """同一秒内重号时递增后缀：`exists` 是"该编号是否已被占用"的判定函数。

    为什么不用随机后缀：随机后缀在同一毫秒并发下仍有碰撞概率，而递增后缀是确定的；
    契约允许后缀递增，这里把它做成显式行为并配单测。
    """
    base_stamp = _stamp(now)
    for index in range(start, 4096):
        candidate = ("%0*d" % (width, index))
        if not exists(candidate):
            return candidate
    raise RuntimeError("同一秒内编号耗尽：%s" % base_stamp)


# ---- 取整（契约 §0 与 §9 的精度规定）----

def r6(value):
    """score 与协同过滤的 predicted_rating：六位小数。"""
    return round(float(value), 6)


def r4(value):
    """silhouette、modularity、top_k_overlap、指标差值：四位小数。"""
    return round(float(value), 4)


def r3(value):
    """score_permille：三位小数。"""
    return round(float(value), 3)


def r1(value):
    """size_median：一位小数。"""
    return round(float(value), 1)


def sci2(value):
    """residual：两位有效数字的数值。

    契约 §0 要求"两位有效数字的科学计数法"，契约示例里是 JSON 数字（`9.14e-13`）。
    JSON 数字本身不带格式，因此这里取**两位有效数字后的浮点数**：既能满足精度要求，
    又与示例的类型一致。需要显示成科学计数法的字符串时由前端按数值格式化。
    """
    number = float(value)
    if number == 0 or not (abs(number) < float("inf")):
        return number
    return float("%.2g" % number)


def index_by_id(items, key):
    """按某字段建索引；重复键保留首次出现的那条（与契约"重复实体保留最早记录"一致）。"""
    out = {}
    for item in items:
        value = item.get(key)
        if value not in out:
            out[value] = item
    return out


def path_join(*parts):
    return os.path.join(*[p for p in parts if p])
