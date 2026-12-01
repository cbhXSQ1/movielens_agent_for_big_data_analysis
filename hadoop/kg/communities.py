# -*- coding: utf-8 -*-
"""kg/communities.py —— 图挖掘的两项社区发现（契约 §4.6 / §4.7）。

两项算法读同一份 `proj-mm-v1`（电影—电影相似度）、写同一套结果字段，差别只在划分方式：

  * ``modularity``：本端编写的 Louvain，两阶段反复执行（局部移动 → 聚合）。模块度按
    ``Q = 1/(2m)·Σ[A_ij − γ·k_i·k_j/(2m)]·δ`` 计算；节点按电影编号顺序遍历，
    不使用随机数，同一输入两次运行得到同一划分。
  * ``kmeans``：相似度行向量上的稀疏 Lloyd。``structure`` 直接用结构相似度；
    ``structure_attribute`` 先按 ``tf=1/|G(m)|``、``idf=ln(N/n_g)`` 算类型 TF-IDF 余弦，
    再与结构相似度加权合并。距离在稀疏矩阵上按 ``‖x‖²−2x·c+‖c‖²`` 计算，
    不把稠密矩阵交给 sklearn（实测慢四十倍）。

两处写错的后果不会报错、只会给出"看起来合理"的结果，因此各自有专门的小图单测：

  * **聚合阶段自环**：社区内部边累加成新节点的自环（权重按双向求和，即内部边权的两倍），
    分母 ``2m`` 保持全局边权之和。漏掉内部边时分母逐层变小，最终塌成一个社区；
  * **两套合并规则**：Louvain 按"与各社区的边权和"降序合并，K-Means 按"质心欧氏距离"
    最近合并，不能写成同一套。

结果按契约 §4.6 / §4.7 组装：``communities``、``assignments``、``target``、``stats``、
``metrics``、``subgraph``、``resource``、``params``、``params_hash``；产物写
``communities.json``、``subgraph.json``、``metrics.json``，并在索引的 ``results`` 登记一条。
"""

import io
import json
import math
import time

import numpy as np
from scipy import sparse

from . import artifacts, cache, existence, ids, ki, spec, store
from .errors import KGError

# ---- 常量（进结果、进 params_hash，改动即换算法版本）----

GRAPH_MINING = "graph_mining"
LOUVAIN = "louvain"
KMEANS = "kmeans_similarity"

#: 社区标签规则（契约点名的版本化常量 `community_label_rules_v1`）。
#: 标签 = Top 类型 + 规模档位；档位按"社区规模 / 投影节点数"分三档。
COMMUNITY_LABEL_RULES_V1 = {
    "version": "community_label_rules_v1",
    "dominant_share": 0.5,      # 占比达到该值：主流社区，标签不带类型名
    "dominant_label": "主流类型偏好",
    "minor_share": 0.1,         # 低于该值：细分社区，后缀取 minor_suffix
    "default_suffix": "偏好",
    "minor_suffix": "细分偏好",
    "empty_label": "无类型社区",
    "genres_used": 2,           # 标签里最多出现几个类型名
}

#: 聚合层数、局部移动轮数与增量比较容差（防止浮点噪声导致反复搬动）。
MAX_LOUVAIN_LEVELS = 100
MAX_LOCAL_PASSES = 100
GAIN_EPS = 1e-12

#: 子图口径：规模前 5 个社区、每社区加权度前 20 个节点（契约 §4.6）。
SUBGRAPH_TOP_COMMUNITIES = 5
SUBGRAPH_TOP_NODES = 20

#: 代表电影条数（契约 §4.6：社区内加权度前 3 部）。
REPRESENTATIVE_MOVIES = 3


# ---- 参数校验 ----------------------------------------------------------------

def _usage(param, values, message, action):
    raise KGError("USAGE", message, suggested_action=action, param=param, values=values)


def _check_float(param, value, low, high, values, action):
    try:
        number = float(value)
    except (TypeError, ValueError):
        _usage(param, values, "%s 需要是数值，收到 %r" % (param, value), action)
    if not low <= number <= high:
        _usage(param, values, "%s 取 %s，收到 %r" % (param, values, value), action)
    return number


def _check_int(param, value, low, high, values, action):
    try:
        number = int(value)
    except (TypeError, ValueError):
        _usage(param, values, "%s 需要是整数，收到 %r" % (param, value), action)
    if isinstance(value, float) and float(value) != float(number):
        _usage(param, values, "%s 需要是整数，收到 %r" % (param, value), action)
    if not low <= number <= high:
        _usage(param, values, "%s 取 %s，收到 %r" % (param, values, value), action)
    return number


def _check_scope(scope):
    text = "top" if scope is None else str(scope).strip()
    if text not in ("top", "target"):
        _usage("subgraph_scope", "top / target",
               "subgraph_scope 只能取 top 或 target，收到 %r" % (scope,),
               "把 subgraph_scope 改成 top 或 target 后重试")
    return text


def _normalize_movie_id(value):
    """目标电影编号统一成字符串；接受 ``260``、``"260"``、``"m:260"`` 三种写法。"""
    if value is None:
        return None
    text = str(value).strip()
    if text.startswith("m:"):
        text = text[2:]
    return text or None


def _normalize_targets(target_movie_id, target_community_id):
    movie = _normalize_movie_id(target_movie_id)
    community = None
    if target_community_id is not None and str(target_community_id).strip() != "":
        community = _check_int("target_community_id", target_community_id, 0, 2147483647,
                               "非负整数社区编号",
                               "用结果里的 community_id 作为 target_community_id 后重试")
    return movie, community


# ---- 读入与矩阵整理 ----------------------------------------------------------

def _load(repo_root, kg_version):
    """共同步骤：就绪版本 → 相似度投影 → 电影节点（标题与类型）。"""
    version, manifest = ki.require_ready(repo_root, kg_version)
    matrix, node_ids, extra = cache.load_projection(repo_root, version, spec.PROJECTION_MM)
    movies = store.read_nodes(repo_root, version, "movie")
    return version, manifest, matrix, node_ids, extra, movies


def _node_key(node_id):
    """节点编号的排序键：`m:260` 按数值 260 排，非数值编号排在后面。"""
    try:
        _entity, tail = spec.split_node_id(str(node_id))
    except ValueError:
        return (2, 0, str(node_id))
    if tail.isdigit():
        return (0, int(tail), "")
    return (1, 0, tail)


def _movie_text(node_id):
    """`m:260` → `"260"`；形状不对时原样返回。"""
    try:
        return spec.split_node_id(str(node_id))[1]
    except ValueError:
        return str(node_id)


def _movie_order(text):
    return (0, int(text), "") if str(text).isdigit() else (1, 0, str(text))


def _prepare(matrix, node_ids):
    """把投影整理成对称 CSR，并按节点编号顺序重排（Louvain 的遍历顺序由此固定）。"""
    matrix = sparse.csr_matrix(matrix, dtype=np.float64)
    matrix.sum_duplicates()
    matrix.eliminate_zeros()
    order = sorted(range(len(node_ids)), key=lambda position: _node_key(node_ids[position]))
    if order != list(range(len(node_ids))):
        matrix = matrix[order][:, order].tocsr()
        node_ids = [node_ids[position] for position in order]
    return matrix, node_ids


def _require_edges(matrix):
    if matrix.shape[0] == 0 or matrix.nnz == 0:
        raise KGError("NO_VALID_CONNECTION",
                      "投影 %s 的边集为空，无法划分社区" % spec.PROJECTION_MM,
                      suggested_action="重新构建一次知识图谱，或放宽 mm_min_similarity 后重建",
                      candidate_count=int(matrix.shape[0]), neighbor_count=0)


def _weighted_degrees(matrix):
    return np.asarray(matrix.sum(axis=1)).ravel().astype(np.float64)


def _movies_index(movies):
    return {str(row.get("movie_id")): row for row in movies}


def _genre_counts(movies):
    counts = {}
    for row in movies:
        for genre in row.get("genres") or []:
            counts[genre] = counts.get(genre, 0) + 1
    return counts


# ---- 指标 --------------------------------------------------------------------

def _compact(labels, keep_negative=False):
    """把社区编号压成 0..k-1（按节点顺序首次出现），负编号原样保留（K-Means 的 −1）。"""
    mapping = {}
    output = np.empty(labels.shape, dtype=np.int64)
    for position, value in enumerate(labels):
        value = int(value)
        if keep_negative and value < 0:
            output[position] = value
            continue
        if value not in mapping:
            mapping[value] = len(mapping)
        output[position] = mapping[value]
    return output


def _modularity(matrix, degree, two_m, resolution, labels):
    """契约 §4.6 的 Q：``1/(2m)·Σ[A_ij − γ·k_i·k_j/(2m)]·δ``。"""
    if two_m <= 0.0:
        return 0.0
    total = 0.0
    for community in np.unique(labels):
        if community < 0:                       # K-Means 的 −1 不是社区
            continue
        indexes = np.flatnonzero(labels == community)
        internal = float(matrix[indexes][:, indexes].sum())
        volume = float(degree[indexes].sum())
        total += internal - resolution * volume * volume / two_m
    return float(total / two_m)


def _conductance_stats(matrix, degree, labels):
    """各社区 ``cut(S)/(min(vol(S), vol(V\\S)))`` 的均值；vol 为 0 的社区跳过并计数。"""
    values = []
    skipped = 0
    total_volume = float(degree.sum())
    for community in np.unique(labels):
        if community < 0:
            continue
        indexes = np.flatnonzero(labels == community)
        volume = float(degree[indexes].sum())
        if volume <= 0.0:
            skipped += 1
            continue
        internal = float(matrix[indexes][:, indexes].sum())
        cut = max(0.0, volume - internal)
        outside = total_volume - volume
        denominator = min(volume, outside)
        if denominator <= 0.0:
            skipped += 1
            continue
        values.append(cut / denominator)
    return (float(np.mean(values)) if values else 0.0), skipped


def _genre_profile(indexes, node_ids, movies_by_id, genre_counts, n_train_movies, genre_total):
    """社区的类型分布：归一化熵 + 偏离训练期均值最大的 2～3 个类型。"""
    counts = {}
    for position in indexes:
        row = movies_by_id.get(_movie_text(node_ids[position])) or {}
        for genre in row.get("genres") or []:
            counts[genre] = counts.get(genre, 0) + 1
    total = sum(counts.values())
    if total <= 0:
        return [], 0.0
    entropy = 0.0
    for value in counts.values():
        share = value / float(total)
        entropy -= share * math.log(share)
    entropy = entropy / math.log(genre_total) if genre_total > 1 else 0.0
    entropy = min(1.0, max(0.0, entropy))

    denominator = float(n_train_movies) if n_train_movies else 1.0
    baseline = {name: genre_counts.get(name, 0) / denominator for name in counts}

    def deviation(name):
        return counts[name] / float(total) - baseline[name]

    ranked = sorted(counts, key=lambda name: (-deviation(name), -counts[name], name))
    positive = [name for name in ranked if deviation(name) > 0.0][:3]
    top = positive if len(positive) >= 2 else ranked[:3]
    return top[:3], entropy


def _community_label(top_genres, size, node_total):
    """`community_label_rules_v1`：Top 类型 + 规模档位 → 中文标签。"""
    rules = COMMUNITY_LABEL_RULES_V1
    share = float(size) / float(node_total) if node_total else 0.0
    if share >= rules["dominant_share"]:
        return rules["dominant_label"]
    if not top_genres:
        return rules["empty_label"]
    names = "/".join(top_genres[:rules["genres_used"]])
    suffix = (rules["default_suffix"] if share >= rules["minor_share"]
              else rules["minor_suffix"])
    return names + suffix


# ---- Louvain ----------------------------------------------------------------

def _local_move(matrix, degree, two_m, resolution, labels):
    """第一阶段：按节点顺序逐个移到模块度增量最大的相邻社区，一轮无移动即结束。"""
    labels = np.asarray(labels, dtype=np.int64).copy()
    node_count = matrix.shape[0]
    if node_count == 0 or two_m <= 0.0:
        return _compact(labels)
    community_count = int(labels.max()) + 1
    total_degree = np.bincount(labels, weights=degree, minlength=community_count).astype(np.float64)
    indptr, indices, data = matrix.indptr, matrix.indices, matrix.data

    for _ in range(MAX_LOCAL_PASSES):
        moved = 0
        for node in range(node_count):
            node_degree = float(degree[node])
            if node_degree <= 0.0:
                continue
            start, stop = indptr[node], indptr[node + 1]
            columns = indices[start:stop]
            weights = data[start:stop]
            keep = columns != node                     # 自环不算"到邻居的边"
            if not keep.any():
                continue
            columns = columns[keep]
            weights = weights[keep]
            communities, inverse = np.unique(labels[columns], return_inverse=True)
            to_community = np.bincount(inverse, weights=weights)
            current = int(labels[node])
            current_position = np.searchsorted(communities, current)
            if current_position < communities.size and communities[current_position] == current:
                in_current = float(to_community[current_position])
            else:
                in_current = 0.0

            # g(C) = k_i,in(C) − γ·k_i·tot(C)/(2m)；
            # ΔQ = (2/2m)·[g(B) − g(A) − γ·k_i²/(2m)]
            current_gain = (in_current
                            - resolution * node_degree * total_degree[current] / two_m)
            best, best_gain = current, current_gain
            for position in range(communities.size):
                community = int(communities[position])
                gain = (float(to_community[position])
                        - resolution * node_degree * total_degree[community] / two_m)
                if (gain > best_gain + GAIN_EPS
                        or (abs(gain - best_gain) <= GAIN_EPS and community < best)):
                    best, best_gain = community, gain
            delta = (2.0 / two_m) * (
                best_gain - current_gain - resolution * node_degree * node_degree / two_m)
            if best != current and delta > GAIN_EPS:
                labels[node] = best
                total_degree[current] -= node_degree
                total_degree[best] += node_degree
                moved += 1
        if moved == 0:
            break
    return _compact(labels)


def _aggregate(matrix, labels):
    """第二阶段：社区缩成新节点，社区内部边累加成新节点的自环（双向求和）。

    对称 CSR 上按 ``(labels[row], labels[col])`` 落位后求和，对角元即
    ``Σ_{i,j∈c} A_ij``（内部边权的两倍）；行和仍等于社区的加权度之和，
    因此 ``Σ 行和 = 2m`` 在每一层保持不变。这一条是"自环按两份计入加权度、
    分母保持全局边权之和"的落点：漏掉对角元时分母逐层变小，最后塌成一个社区。
    """
    coo = matrix.tocoo()
    keep = coo.data != 0.0
    rows = labels[coo.row[keep]]
    cols = labels[coo.col[keep]]
    size = int(labels.max()) + 1
    aggregated = sparse.coo_matrix((coo.data[keep], (rows, cols)), shape=(size, size)).tocsr()
    aggregated.sum_duplicates()
    return aggregated


def louvain_partition(matrix, resolution=1.0):
    """Louvain 两阶段反复执行，返回 (每个节点的社区编号, 模块度)。

    节点遍历顺序固定、无随机数，同一输入两次运行给出同一划分。
    """
    node_count = matrix.shape[0]
    labels = np.arange(node_count, dtype=np.int64)
    two_m = float(matrix.sum())
    if node_count == 0 or two_m <= 0.0:
        return labels, 0.0

    current = matrix
    mapping = labels.copy()                    # 原始节点 → 当前层节点
    for _ in range(MAX_LOUVAIN_LEVELS):
        degree = _weighted_degrees(current)
        level = _local_move(current, degree, two_m, resolution,
                            np.arange(current.shape[0], dtype=np.int64))
        mapping = level[mapping]
        community_count = int(level.max()) + 1
        if community_count >= current.shape[0]:
            break
        current = _aggregate(current, level)

    degree = _weighted_degrees(matrix)
    return mapping, _modularity(matrix, degree, two_m, resolution, mapping)


def merge_by_edge_weight(matrix, labels, min_size):
    """Louvain 的 `min_size` 合并：规模 < min_size 且最小的社区并入边权和最大的相邻社区。

    边权和并列时取编号小者；只剩一个社区时停止。没有外部边的社区与各社区的边权和都是 0，
    按同一条规则并入编号最小的其他社区（移动零加权度的社区不改变模块度），
    因此不会出现"小于 min_size 却无法合并"的悬空状态。
    返回 (新划分, 被合并掉的社区数)。
    """
    labels = np.asarray(labels, dtype=np.int64).copy()
    if min_size <= 1 or labels.size == 0:
        return labels, 0
    community_count = int(labels.max()) + 1
    sizes = np.bincount(labels, minlength=community_count)
    merged = 0
    while True:
        candidates = [community for community in range(community_count)
                      if 0 < sizes[community] < min_size]
        if not candidates or int(np.count_nonzero(sizes > 0)) <= 1:
            break
        source = min(candidates, key=lambda community: (int(sizes[community]), community))
        indexes = np.flatnonzero(labels == source)
        block = matrix[indexes]
        neighbor_communities = labels[block.indices]
        weights = np.bincount(neighbor_communities, weights=block.data,
                              minlength=community_count)

        target, target_weight = None, 0.0
        for community in range(community_count):
            if community == source or sizes[community] <= 0:
                continue
            weight = float(weights[community])
            if target is None or weight > target_weight + GAIN_EPS:
                target, target_weight = community, weight

        labels[indexes] = target
        sizes[target] += sizes[source]
        sizes[source] = 0
        merged += 1
    return _compact(labels), merged


# ---- 稀疏 K-Means ------------------------------------------------------------

def _row_normalize(matrix):
    """行 L2 归一化；返回 (归一化矩阵, 非全零行的掩码, 每行平方范数)。"""
    matrix = sparse.csr_matrix(matrix, dtype=np.float64)
    matrix.sum_duplicates()
    matrix.eliminate_zeros()
    squared = np.asarray(matrix.multiply(matrix).sum(axis=1)).ravel()
    norms = np.sqrt(np.maximum(squared, 0.0))
    active = norms > 0.0
    scale = np.zeros_like(norms)
    scale[active] = 1.0 / norms[active]
    normalized = sparse.diags(scale).dot(matrix).tocsr()
    normalized.eliminate_zeros()
    return normalized, active, squared


def _sq_distances(matrix, centers, x_sq):
    """``‖x‖² − 2x·c + ‖c‖²``：只对非零元素做乘法，不生成稠密输入矩阵。"""
    centers = np.asarray(centers, dtype=np.float64)
    cross = np.asarray(matrix.dot(centers.T), dtype=np.float64)
    center_sq = np.einsum("ij,ij->i", centers, centers)
    distances = x_sq[:, None] - 2.0 * cross + center_sq[None, :]
    np.maximum(distances, 0.0, out=distances)
    return distances


def _kmeans_plusplus(matrix, k, rng, x_sq):
    """k-means++ 初值：首个中心均匀抽，之后按"离已有中心越远概率越大"抽。"""
    node_count = matrix.shape[0]
    first = int(rng.randint(node_count))
    centers = [np.asarray(matrix[first].toarray(), dtype=np.float64).ravel()]
    closest = _sq_distances(matrix, np.vstack(centers), x_sq)[:, 0]
    for _ in range(1, k):
        total = float(closest.sum())
        if total <= 0.0:
            index = int(rng.randint(node_count))
        else:
            cumulative = np.cumsum(closest / total)
            draw = float(rng.random_sample()) * float(cumulative[-1])
            index = int(np.searchsorted(cumulative, draw))
            index = min(max(index, 0), node_count - 1)
        centers.append(np.asarray(matrix[index].toarray(), dtype=np.float64).ravel())
        distance = _sq_distances(matrix, np.vstack([centers[-1]]), x_sq)[:, 0]
        closest = np.minimum(closest, distance)
    return np.vstack(centers)


def _lloyd(matrix, centers, max_iter, x_sq):
    """稀疏 Lloyd：分组 → 重算中心 → 再分组，归组结果不变时结束。"""
    centers = np.array(centers, dtype=np.float64, copy=True)
    cluster_count = centers.shape[0]
    previous = None
    labels = None
    for _ in range(max_iter):
        labels = np.argmin(_sq_distances(matrix, centers, x_sq), axis=1)
        if previous is not None and np.array_equal(labels, previous):
            break
        previous = labels
        for cluster in range(cluster_count):
            mask = labels == cluster
            if mask.any():
                centers[cluster] = np.asarray(matrix[mask].mean(axis=0),
                                              dtype=np.float64).ravel()
    distances = _sq_distances(matrix, centers, x_sq)
    labels = np.argmin(distances, axis=1)
    inertia = float(distances[np.arange(matrix.shape[0]), labels].sum())
    return labels, centers, inertia


def sparse_kmeans(matrix, k, max_iter=300, n_init=10, random_state=42):
    """``n_init`` 组 k-means++ 初值各跑一次 Lloyd，取 inertia 最小的一组。"""
    x_sq = np.asarray(matrix.multiply(matrix).sum(axis=1)).ravel()
    rng = np.random.RandomState(int(random_state) % (2 ** 32))
    best = None
    for _ in range(int(n_init)):
        centers = _kmeans_plusplus(matrix, k, rng, x_sq)
        labels, centers, inertia = _lloyd(matrix, centers, int(max_iter), x_sq)
        if best is None or inertia < best[2] - GAIN_EPS:
            best = (labels, centers, inertia)
    return best


def _cluster_sums(matrix, labels, cluster_count):
    sums = np.zeros((cluster_count, matrix.shape[1]), dtype=np.float64)
    for cluster in range(cluster_count):
        mask = labels == cluster
        if mask.any():
            sums[cluster] = np.asarray(matrix[mask].sum(axis=0), dtype=np.float64).ravel()
    return sums


def merge_by_centroid(labels, sums, min_size):
    """K-Means 的 `min_size` 合并：按质心欧氏距离并入最近的社区（并列取编号小者）。"""
    labels = np.asarray(labels, dtype=np.int64).copy()
    sums = np.array(sums, dtype=np.float64, copy=True)
    cluster_count = sums.shape[0]
    sizes = np.bincount(labels, minlength=cluster_count).astype(np.int64)
    if min_size <= 1 or labels.size == 0:
        return labels, 0
    merged = 0
    while True:
        candidates = [cluster for cluster in range(cluster_count) if 0 < sizes[cluster] < min_size]
        if not candidates or int(np.count_nonzero(sizes > 0)) <= 1:
            break
        source = min(candidates, key=lambda cluster: (int(sizes[cluster]), cluster))
        centroid = sums[source] / sizes[source]
        target, best_distance = None, None
        for cluster in range(cluster_count):
            if cluster == source or sizes[cluster] <= 0:
                continue
            distance = float(np.linalg.norm(sums[cluster] / sizes[cluster] - centroid))
            if (best_distance is None or distance < best_distance - GAIN_EPS
                    or (abs(distance - best_distance) <= GAIN_EPS and cluster < target)):
                target, best_distance = cluster, distance
        if target is None:
            break
        labels[labels == source] = target
        sums[target] += sums[source]
        sizes[target] += sizes[source]
        sums[source] = 0.0
        sizes[source] = 0
        merged += 1
    return labels, merged


def _attribute_similarity(node_ids, movies_by_id, genre_counts, n_train_movies):
    """类型 TF-IDF 余弦：``tf=1/|G(m)|``、``idf=ln(N/n_g)``，行归一化后取内积。"""
    names = sorted(genre_counts)
    index = {name: position for position, name in enumerate(names)}
    rows, cols, values = [], [], []
    for position, node_id in enumerate(node_ids):
        row = movies_by_id.get(_movie_text(node_id)) or {}
        genres = [name for name in (row.get("genres") or []) if name in index]
        if not genres:
            continue
        term = 1.0 / len(genres)
        weights = []
        for name in genres:
            count = genre_counts.get(name, 0)
            idf = math.log(float(n_train_movies) / count) if count > 0 and n_train_movies > 0 else 0.0
            weights.append(term * idf)
        norm = math.sqrt(sum(value * value for value in weights))
        if norm <= 0.0:
            continue
        for name, value in zip(genres, weights):
            rows.append(position)
            cols.append(index[name])
            values.append(value / norm)
    if not values:
        return sparse.csr_matrix((len(node_ids), len(names)), dtype=np.float64)
    tfidf = sparse.csr_matrix((values, (rows, cols)),
                              shape=(len(node_ids), len(names)), dtype=np.float64)
    return (tfidf.dot(tfidf.T)).tocsr()


# ---- 结果组装 ----------------------------------------------------------------

def _community_blocks(labels, node_ids, degree, movies_by_id, genre_counts,
                      n_train_movies, genre_total):
    """`communities[]` 与 `assignments[]`，并返回各社区类型熵的均值。"""
    node_total = len(node_ids)
    communities = []
    entropies = []
    for community in sorted(int(value) for value in np.unique(labels) if value >= 0):
        indexes = np.flatnonzero(labels == community)
        members = sorted(((float(degree[position]), _movie_text(node_ids[position]))
                          for position in indexes),
                         key=lambda pair: (-pair[0], _movie_order(pair[1])))
        top_genres, entropy = _genre_profile(indexes, node_ids, movies_by_id,
                                             genre_counts, n_train_movies, genre_total)
        representatives = []
        for weight, movie_text in members[:REPRESENTATIVE_MOVIES]:
            row = movies_by_id.get(movie_text) or {}
            representatives.append({"movie_id": movie_text,
                                    "title": row.get("title", ""),
                                    "weighted_degree": ids.r4(weight)})
        entropies.append(entropy)
        communities.append({
            "community_id": community,
            "size": int(indexes.size),
            "label": _community_label(top_genres, int(indexes.size), node_total),
            "top_genres": top_genres,
            "representative_movies": representatives,
            "genre_entropy": ids.r4(entropy),
        })
    assignments = [{"movie_id": _movie_text(node_ids[position]),
                    "community_id": int(labels[position])}
                   for position in range(node_total)]
    entropy_mean = float(np.mean(entropies)) if entropies else 0.0
    return communities, assignments, entropy_mean


def _top_communities(communities, limit=SUBGRAPH_TOP_COMMUNITIES):
    ordered = sorted(communities, key=lambda item: (-item["size"], item["community_id"]))
    return sorted(item["community_id"] for item in ordered[:limit])


def _subgraph_payload(labels, node_ids, degree, matrix, scope, community_ids):
    """每社区取加权度前 20 个节点及这些节点之间的边（契约 §4.6）。"""
    selected = []
    for community in community_ids:
        indexes = [int(position) for position in np.flatnonzero(labels == community)]
        indexes.sort(key=lambda position: (-float(degree[position]),
                                           _movie_order(_movie_text(node_ids[position]))))
        selected.extend(indexes[:SUBGRAPH_TOP_NODES])
    selected = sorted(set(selected),
                      key=lambda position: (int(labels[position]),
                                            -float(degree[position]),
                                            _movie_order(_movie_text(node_ids[position]))))
    chosen = set(selected)
    nodes = [{"community_id": int(labels[position]),
              "node_id": str(node_ids[position])} for position in selected]
    edges = []
    for position in selected:
        start, stop = matrix.indptr[position], matrix.indptr[position + 1]
        for offset in range(start, stop):
            other = int(matrix.indices[offset])
            if other <= position or other not in chosen:
                continue
            edges.append({"weight": ids.r6(float(matrix.data[offset])),
                          "source_node": str(node_ids[position]),
                          "target_node": str(node_ids[other])})
    edges.sort(key=lambda item: (_movie_order(_movie_text(item["source_node"])),
                                 _movie_order(_movie_text(item["target_node"]))))
    return {"scope": scope,
            "community_ids": [int(value) for value in community_ids],
            "nodes": nodes,
            "edges": edges,
            "node_count": len(nodes),
            "edge_count": len(edges)}


def _target_payload(target_movie, target_community, labels, node_ids,
                    community_index, movies_by_id, kg_version,
                    repo_root=None, data_version=None):
    """按契约 §4.6 组装 `target`：先按电影定位社区，再与 `target_community_id` 比对。"""
    projection_index = {}
    for position, node_id in enumerate(node_ids):
        projection_index[_movie_text(node_id)] = position

    if target_movie is not None:
        if target_movie not in movies_by_id:
            verdict = existence.classify(repo_root, data_version, "movie",
                                         target_movie, in_graph=False) if repo_root else None
            if verdict == "not_in_graph":
                raise KGError("MOVIE_NOT_IN_GRAPH",
                              "电影 %s 存在，但训练期评分边数为 0" % target_movie,
                              suggested_action="换一部训练期有评分的电影后重试",
                              movie_id=target_movie, kg_version=kg_version)
            if verdict == "not_found_unknown":
                raise KGError("MOVIE_NOT_FOUND",
                              "电影 %s 不在图谱里（本机没有发布数据缓存，未能核对原始表）"
                              % target_movie,
                              suggested_action="核对电影编号；如需核对原始表，先取一次发布数据",
                              movie_id=target_movie, verified_against="node_file_only")
            raise KGError("MOVIE_NOT_FOUND",
                          "电影 %s 不在 movies.dat 里" % target_movie,
                          suggested_action="换一个在 movies.dat 里的电影编号后重试",
                          movie_id=target_movie)
        if target_movie not in projection_index:
            raise KGError("MOVIE_NOT_IN_GRAPH",
                          "电影 %s 在训练期没有进入相似度投影" % target_movie,
                          suggested_action="换一部训练期有高分评分的电影后重试",
                          movie_id=target_movie, kg_version=kg_version)
        movie_community = int(labels[projection_index[target_movie]])
        if target_community is not None and target_community != movie_community:
            _usage("target_community_id",
                   [movie_community],
                   "target_movie_id 落在社区 %d，与 target_community_id=%d 不一致"
                   % (movie_community, target_community),
                   "去掉其中一个目标参数，或把 target_community_id 改成 %d 后重试"
                   % movie_community)
    else:
        movie_community = None

    if target_community is not None:
        if target_community not in community_index:
            _usage("target_community_id",
                   sorted(community_index),
                   "社区编号 %d 不存在" % target_community,
                   "用结果 communities[].community_id 里的编号后重试")

    community_id = target_community if target_community is not None else movie_community
    payload = {}
    if target_movie is not None:
        payload["movie_id"] = target_movie
    payload["community_id"] = community_id
    payload["community"] = community_index.get(community_id)
    return payload, community_id


def _peak_memory_mb():
    try:
        with io.open("/proc/self/status", encoding="utf-8") as handle:
            for line in handle:
                if line.startswith("VmHWM:"):
                    return round(int(line.split()[1]) / 1024.0, 1)
    except (OSError, ValueError, IndexError):
        return None
    return None


def _resource(started_at):
    peak = _peak_memory_mb()
    note = ("由虚拟机 /proc 读取进程峰值内存" if peak is not None
            else "当前环境不提供进程峰值内存")
    return {"run_seconds": round(time.time() - started_at, 4),
            "peak_memory_mb": peak,
            "resource_note": note}


def _utc_now():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _dump(payload):
    return json.dumps(payload, ensure_ascii=False, indent=2) + "\n"


def _publish(repo_root, block, manifest):
    """写结果目录（三份附加文件 + result.json + artifacts.json）并在索引登记。"""
    result_id = block["result_id"]
    metrics_document = dict(block["metrics"])
    for key in ("silhouette", "inertia"):
        if block.get(key) is not None:
            metrics_document[key] = block[key]
    files = {
        spec.COMMUNITIES_JSON: _dump({
            "result_id": result_id,
            "algorithm": block["algorithm"],
            "algorithm_version": block["algorithm_version"],
            "kg_version": block["kg_version"],
            "communities": block["communities"],
            "assignments": block["assignments"],
        }),
        spec.SUBGRAPH_JSON: _dump(block["subgraph"]),
        spec.METRICS_JSON: _dump(metrics_document),
    }
    payload = {
        "task_type": GRAPH_MINING,
        "status": "succeeded",
        "result_id": result_id,
        "kg_version": block["kg_version"],
        "data_version": block["data_version"],
        "graph_mining": block,
        "params": block["params"],
        "time_boundaries": (manifest or {}).get("time_boundaries"),
    }
    entries = artifacts.write_result(repo_root, result_id, payload, files)
    summary = {key: block["metrics"][key]
               for key in ("modularity", "conductance_mean", "genre_entropy_mean")}
    for key in ("silhouette", "inertia"):
        if block.get(key) is not None:
            summary[key] = block[key]
    ki.append_result(repo_root, {
        "result_id": result_id,
        "task_type": GRAPH_MINING,
        "algorithm": block["algorithm"],
        "algorithm_version": block["algorithm_version"],
        "kg_version": block["kg_version"],
        "projection_version": block["projection_version"],
        "data_version": block["data_version"],
        "params_hash": block["params_hash"],
        "params": block["params"],
        "status": "succeeded",
        "created_at": _utc_now(),
        "metrics_summary": summary,
    })
    result = dict(payload)
    result["artifacts"] = entries
    return result


def _stats_block(labels, node_ids, movie_total, merged, conductance_skipped, zero_rows):
    counts = np.bincount(labels[labels >= 0], minlength=0) if labels.size else np.array([])
    sizes = [int(value) for value in counts if value > 0]
    return {
        "community_count": len(sizes),
        "projection_node_count": len(node_ids),
        "unassigned_movies": max(0, int(movie_total) - len(node_ids)),
        "zero_rows": int(zero_rows),
        "size_min": min(sizes) if sizes else 0,
        "size_median": ids.r1(float(np.median(sizes))) if sizes else 0.0,
        "size_max": max(sizes) if sizes else 0,
        "merged_small": int(merged),
        "conductance_skipped": int(conductance_skipped),
    }


# ---- 两个对外入口 ------------------------------------------------------------

def modularity(repo_root, resolution=1.0, min_size=2, target_movie_id=None,
               target_community_id=None, subgraph_scope="top", kg_version=None):
    """`mine_communities_modularity`：Louvain 模块度最大化社区（契约 §4.6）。"""
    started_at = time.time()
    resolution = _check_float("resolution", resolution, 0.1, 5.0, "0.1～5.0",
                              "把 resolution 取在 0.1 到 5.0 之间后重试")
    min_size = _check_int("min_size", min_size, 1, 1000, "1～1000",
                          "把 min_size 取在 1 到 1000 之间后重试")
    scope = _check_scope(subgraph_scope)
    target_movie, target_community = _normalize_targets(target_movie_id, target_community_id)
    if scope == "target" and target_movie is None and target_community is None:
        _usage("subgraph_scope", "target 需要目标电影或目标社区",
               "subgraph_scope=target 但没有给目标电影或目标社区",
               "补上 target_movie_id 或 target_community_id，或把 scope 改回 top")

    version, manifest, matrix, node_ids, _extra, movies = _load(repo_root, kg_version)
    matrix, node_ids = _prepare(matrix, node_ids)
    _require_edges(matrix)

    degree = _weighted_degrees(matrix)
    two_m = float(matrix.sum())
    labels, _ = louvain_partition(matrix, resolution)
    labels, merged = merge_by_edge_weight(matrix, labels, min_size)

    movies_by_id = _movies_index(movies)
    genre_counts = _genre_counts(movies)
    genre_total = max(2, len(genre_counts))
    communities, assignments, entropy_mean = _community_blocks(
        labels, node_ids, degree, movies_by_id, genre_counts, len(movies), genre_total)

    conductance_mean, skipped = _conductance_stats(matrix, degree, labels)
    metrics = {"modularity": ids.r4(_modularity(matrix, degree, two_m, resolution, labels)),
               "conductance_mean": ids.r4(conductance_mean),
               "genre_entropy_mean": ids.r4(entropy_mean)}

    community_index = {item["community_id"]: item for item in communities}
    target = None
    target_community_id_value = None
    if target_movie is not None or target_community is not None:
        target, target_community_id_value = _target_payload(
            target_movie, target_community, labels, node_ids, community_index,
            movies_by_id, version, repo_root,
            (manifest or {}).get("data_version") or spec.DEFAULT_DATA_VERSION)

    if scope == "target":
        selected = [target_community_id_value]
    else:
        selected = _top_communities(communities)
    subgraph = _subgraph_payload(labels, node_ids, degree, matrix, scope, selected)

    params = {"resolution": round(resolution, 6), "min_size": int(min_size),
              "subgraph_scope": scope, "kg_version": version}
    if target_movie is not None:
        params["target_movie_id"] = target_movie
    if target_community is not None:
        params["target_community_id"] = int(target_community)
    algorithm_version = spec.ALGORITHM_VERSION[LOUVAIN]
    params_hash = ids.params_hash(version, spec.PROJECTION_MM, LOUVAIN,
                                  algorithm_version, params)

    result_id = ids.new_result_id(LOUVAIN)
    block = {
        "result_id": result_id,
        "algorithm": LOUVAIN,
        "algorithm_version": algorithm_version,
        "kg_version": version,
        "projection_version": spec.PROJECTION_MM,
        "data_version": (manifest or {}).get("data_version") or spec.DEFAULT_DATA_VERSION,
        "communities": communities,
        "assignments": assignments,
        "stats": _stats_block(labels, node_ids, len(movies), merged, skipped, 0),
        "metrics": metrics,
        "subgraph": subgraph,
        "resource": _resource(started_at),
        "params": params,
        "params_hash": params_hash,
    }
    if target is not None:
        block["target"] = target
    return _publish(repo_root, block, manifest)


def kmeans(repo_root, k, similarity="structure", attr_weight=0.7, min_size=2, max_iter=300,
           n_init=10, random_state=42, target_movie_id=None, target_community_id=None,
           subgraph_scope="top", kg_version=None):
    """`mine_communities_kmeans`：相似度矩阵上的稀疏 K-Means 社区（契约 §4.7）。"""
    started_at = time.time()
    k = _check_int("k", k, 2, 50, "2～50 且小于投影节点数",
                   "把 k 取在 2 到 50 之间且小于投影节点数后重试")
    if similarity not in ("structure", "structure_attribute"):
        _usage("similarity", "structure / structure_attribute",
               "similarity 只能取 structure 或 structure_attribute，收到 %r" % (similarity,),
               "把 similarity 改成 structure 或 structure_attribute 后重试")
    if similarity == "structure_attribute":
        weight = _check_float("attr_weight", attr_weight, 0.0, 1.0, "0～1",
                              "把 attr_weight 取在 0 到 1 之间后重试")
    else:
        weight = None
    min_size = _check_int("min_size", min_size, 1, 1000, "1～1000",
                          "把 min_size 取在 1 到 1000 之间后重试")
    max_iter = _check_int("max_iter", max_iter, 50, 2000, "50～2000",
                          "把 max_iter 取在 50 到 2000 之间后重试")
    n_init = _check_int("n_init", n_init, 1, 50, "1～50",
                        "把 n_init 取在 1 到 50 之间后重试")
    random_state = _check_int("random_state", random_state, 0, 2 ** 31 - 1, "0～2³¹−1",
                              "把 random_state 取在 0 到 2³¹−1 之间后重试")
    scope = _check_scope(subgraph_scope)
    target_movie, target_community = _normalize_targets(target_movie_id, target_community_id)
    if scope == "target" and target_movie is None and target_community is None:
        _usage("subgraph_scope", "target 需要目标电影或目标社区",
               "subgraph_scope=target 但没有给目标电影或目标社区",
               "补上 target_movie_id 或 target_community_id，或把 scope 改回 top")

    version, manifest, structure, node_ids, _extra, movies = _load(repo_root, kg_version)
    structure, node_ids = _prepare(structure, node_ids)
    _require_edges(structure)
    if k >= len(node_ids):
        _usage("k", "2～50 且小于投影节点数",
               "k=%d 不小于投影节点数 %d" % (k, len(node_ids)),
               "把 k 取到 2～50 之间且小于投影节点数后重试")

    movies_by_id = _movies_index(movies)
    genre_counts = _genre_counts(movies)
    genre_total = max(2, len(genre_counts))

    if similarity == "structure_attribute":
        attribute = _attribute_similarity(node_ids, movies_by_id, genre_counts, len(movies))
        blended = (weight * structure + (1.0 - weight) * attribute).tocsr()
    else:
        blended = structure
    normalized, active, _squared = _row_normalize(blended)
    active_rows = np.flatnonzero(active)
    if active_rows.size < k:
        _usage("k", "2～50 且小于参与聚类的投影节点数",
               "参与聚类的投影节点只有 %d 个，少于 k=%d" % (active_rows.size, k),
               "把 k 取小一些后重试")
    input_matrix = normalized[active_rows]

    labels_active, _centers, _inertia = sparse_kmeans(input_matrix, k, max_iter=max_iter,
                                                     n_init=n_init, random_state=random_state)
    sums = _cluster_sums(input_matrix, labels_active, k)
    labels_active, merged = merge_by_centroid(labels_active, sums, min_size)

    labels = np.full(len(node_ids), -1, dtype=np.int64)
    labels[active_rows] = labels_active
    labels = _compact(labels, keep_negative=True)
    labels_active = labels[active_rows]        # 合并 + 压号后的编号，供轮廓与惯性使用

    degree = _weighted_degrees(structure)
    two_m = float(structure.sum())
    communities, assignments, entropy_mean = _community_blocks(
        labels, node_ids, degree, movies_by_id, genre_counts, len(movies), genre_total)

    conductance_mean, skipped = _conductance_stats(structure, degree, labels)
    metrics = {"modularity": ids.r4(_modularity(structure, degree, two_m, 1.0, labels)),
               "conductance_mean": ids.r4(conductance_mean),
               "genre_entropy_mean": ids.r4(entropy_mean)}

    cluster_count = len(communities)
    silhouette = None
    inertia = None
    x_sq = np.asarray(input_matrix.multiply(input_matrix).sum(axis=1)).ravel()
    if cluster_count > 0:
        centroids = np.zeros((cluster_count, input_matrix.shape[1]), dtype=np.float64)
        for community in range(cluster_count):
            mask = labels_active == community
            if mask.any():
                centroids[community] = np.asarray(input_matrix[mask].mean(axis=0),
                                                  dtype=np.float64).ravel()
        distances = _sq_distances(input_matrix, centroids, x_sq)
        inertia = ids.r4(float(distances[np.arange(input_matrix.shape[0]), labels_active].sum()))
    if 2 <= cluster_count < input_matrix.shape[0]:
        try:
            from sklearn.metrics import silhouette_score

            silhouette = ids.r4(float(silhouette_score(input_matrix, labels_active)))
        except (ImportError, ValueError):
            silhouette = None

    community_index = {item["community_id"]: item for item in communities}
    target = None
    target_community_id_value = None
    if target_movie is not None or target_community is not None:
        target, target_community_id_value = _target_payload(
            target_movie, target_community, labels, node_ids, community_index,
            movies_by_id, version, repo_root,
            (manifest or {}).get("data_version") or spec.DEFAULT_DATA_VERSION)
        if target_community_id_value < 0:
            target["community"] = None

    if scope == "target":
        selected = [target_community_id_value]
        selected = [value for value in selected if value is not None and value >= 0]
    else:
        selected = _top_communities(communities)
    subgraph = _subgraph_payload(labels, node_ids, degree, structure, scope, selected)

    params = {"k": int(k), "similarity": similarity,
              "attr_weight": (round(weight, 6) if weight is not None else None),
              "min_size": int(min_size), "max_iter": int(max_iter),
              "n_init": int(n_init), "random_state": int(random_state),
              "subgraph_scope": scope, "kg_version": version}
    if target_movie is not None:
        params["target_movie_id"] = target_movie
    if target_community is not None:
        params["target_community_id"] = int(target_community)
    algorithm_version = spec.ALGORITHM_VERSION[KMEANS]
    params_hash = ids.params_hash(version, spec.PROJECTION_MM, KMEANS,
                                  algorithm_version, params)

    result_id = ids.new_result_id(KMEANS)
    block = {
        "result_id": result_id,
        "algorithm": KMEANS,
        "algorithm_version": algorithm_version,
        "kg_version": version,
        "projection_version": spec.PROJECTION_MM,
        "data_version": (manifest or {}).get("data_version") or spec.DEFAULT_DATA_VERSION,
        "similarity": similarity,
        "attr_weight": (round(weight, 6) if weight is not None else None),
        "k_requested": int(k),
        "k_actual": int(len(communities)),
        "silhouette": silhouette,
        "inertia": inertia,
        "communities": communities,
        "assignments": assignments,
        "stats": _stats_block(labels, node_ids, len(movies), merged, skipped,
                              int(np.count_nonzero(labels < 0))),
        "metrics": metrics,
        "subgraph": subgraph,
        "resource": _resource(started_at),
        "params": params,
        "params_hash": params_hash,
    }
    if target is not None:
        block["target"] = target
    return _publish(repo_root, block, manifest)
