# -*- coding: utf-8 -*-
"""tests/test_kg_communities.py —— 社区发现的两项工具（Louvain 与相似度 K-Means）。

覆盖契约 §4.6 / §4.7 与算法决策说明 §3 的几处硬约束：

  1. 两个团 + 一条桥的小图得到 2 个社区、模块度 5/14；
  2. 聚合阶段自环规则：社区内部边累加成新节点的自环、分母保持全局边权之和
     （丢掉内部边时同一张图会塌成一个社区，这里用断言锁住正确行为）；
  3. `min_size` 合并的两套规则：Louvain 按边权和、K-Means 按质心欧氏距离；
  4. 稀疏与稠密 K-Means 在同一初值下 inertia 一致（只换计算路径，不换算法）；
  5. 全零行不参与聚类，取 `community_id=-1`；
  6. 三条跨参数错误：`k` 越界、两个 target 冲突、`subgraph_scope=target` 无目标；
  7. 结果目录（communities / subgraph / metrics）与索引登记。

缺依赖时跳过并写明原因：
    PYTHONPATH=hadoop .venv/bin/python -m unittest hadoop.tests.test_kg_communities -v
"""

import json
import os
import shutil
import sys
import tempfile
import unittest

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
for _p in (os.path.join(_REPO_ROOT, "hadoop"), os.path.join(_REPO_ROOT, "hadoop", "tests")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

try:
    import numpy as np
    from scipy import sparse
    import sklearn  # noqa: F401  （轮廓系数用）
    import kg_fixtures
    from kg import artifacts, cache, communities, errors, ki, spec
    HAVE_COMMUNITIES = True
    _IMPORT_ERROR = ""
except Exception as exc:                      # noqa: BLE001
    HAVE_COMMUNITIES = False
    _IMPORT_ERROR = str(exc)

SKIP_REASON = ("缺少社区发现依赖（numpy / scipy / scikit-learn）："
               "PYTHONPATH=hadoop .venv/bin/python -m unittest hadoop.tests.test_kg_communities"
               "；导入错误：%s" % _IMPORT_ERROR)

#: 两个三角形 + 一条桥：6 个节点、14 的加权度之和，期望 2 个社区、模块度 5/14。
TWO_CLIQUES = [(0, 1, 1.0), (0, 2, 1.0), (1, 2, 1.0),
               (3, 4, 1.0), (3, 5, 1.0), (4, 5, 1.0), (2, 3, 1.0)]

#: 端到端用的 5 节点小图：3 团 + 2 团 + 0.05 的弱桥，Louvain 稳定给出 2 个社区。
FIVE_NODE_GRAPH = [(0, 1, 1.0), (0, 2, 1.0), (1, 2, 1.0), (3, 4, 1.0), (2, 3, 0.05)]

#: 5 节点、4 号孤立：K-Means 里 4 号是零行，应取 community_id=-1。
GRAPH_WITH_ISOLATED = [(0, 1, 1.0), (0, 2, 1.0), (1, 2, 1.0), (2, 3, 1.0)]


def _matrix(edges, node_count):
    rows, cols, values = [], [], []
    for left, right, weight in edges:
        rows += [left, right]
        cols += [right, left]
        values += [weight, weight]
    return sparse.csr_matrix((values, (rows, cols)), shape=(node_count, node_count))


def _dense_lloyd(matrix, centers, max_iter):
    """测试自带的稠密 Lloyd：与稀疏路径同一初值，用来核对 inertia 与归组。"""
    centers = np.array(centers, dtype=np.float64, copy=True)
    dense = matrix.toarray() if sparse.issparse(matrix) else np.asarray(matrix)
    previous = None
    labels = None
    for _ in range(max_iter):
        distances = ((dense[:, None, :] - centers[None, :, :]) ** 2).sum(axis=2)
        labels = np.argmin(distances, axis=1)
        if previous is not None and np.array_equal(labels, previous):
            break
        previous = labels
        for position in range(centers.shape[0]):
            mask = labels == position
            if mask.any():
                centers[position] = dense[mask].mean(axis=0)
    distances = ((dense[:, None, :] - centers[None, :, :]) ** 2).sum(axis=2)
    labels = np.argmin(distances, axis=1)
    inertia = float(distances[np.arange(dense.shape[0]), labels].sum())
    return labels, inertia


class CommunitiesTestBase(unittest.TestCase):
    """每个用例一份独立仓库：`var/kg` 全套图谱文件都由夹具现算。"""

    def setUp(self):
        if not HAVE_COMMUNITIES:
            self.skipTest(SKIP_REASON)
        self.root = tempfile.mkdtemp(prefix="kg-communities-")
        self.addCleanup(shutil.rmtree, self.root, True)
        self.fixture = kg_fixtures.build(self.root)

    def write_projection(self, edges, node_count, node_ids=None):
        matrix = _matrix(edges, node_count)
        node_ids = node_ids or ["m:%d" % (position + 1) for position in range(node_count)]
        cache.write_matrix(
            cache.projection_path(self.root, kg_fixtures.KG_VERSION, spec.PROJECTION_MM),
            matrix, node_ids,
            {"mm_top_k": 50, "mm_min_similarity": 0.01, "min_support": 0,
             "high_rating_threshold": kg_fixtures.HIGH})
        return matrix


class LouvainTest(CommunitiesTestBase):
    """模块度最大化：局部移动 + 聚合，以及 `min_size` 的边权和合并规则。"""

    def test_two_cliques_with_bridge_gives_two_communities(self):
        """两个三角形 + 一条桥 → 2 个社区，模块度 5/14（可手算）。"""
        matrix = _matrix(TWO_CLIQUES, 6)
        labels, modularity = communities.louvain_partition(matrix, 1.0)

        self.assertEqual(len(set(labels.tolist())), 2)
        left = set(labels[:3].tolist())
        right = set(labels[3:].tolist())
        self.assertEqual(len(left), 1)
        self.assertEqual(len(right), 1)
        self.assertNotEqual(left, right)
        self.assertAlmostEqual(modularity, 5.0 / 14.0, places=12)

        degree = communities._weighted_degrees(matrix)
        self.assertAlmostEqual(
            communities._modularity(matrix, degree, float(matrix.sum()), 1.0, labels),
            5.0 / 14.0, places=12)

    def test_aggregation_keeps_internal_edges_as_self_loops(self):
        """聚合时内部边累加成自环：自环取双向和，分母在每层保持不变。

        写错（把对角元丢掉）时聚合图只剩桥这条边，下一层会把两个社区并成一个；
        上面的小图用例正是这个错误的守门测试。
        """
        matrix = _matrix([(0, 1, 3.0), (2, 3, 2.0), (1, 2, 1.0)], 4)
        aggregated = communities._aggregate(matrix, np.array([0, 0, 1, 1]))

        # 社区内部边 0–1 权重 3，双向求和后自环为 6；2–3 权重 2 → 自环为 4。
        self.assertAlmostEqual(float(aggregated[0, 0]), 6.0)
        self.assertAlmostEqual(float(aggregated[1, 1]), 4.0)
        self.assertAlmostEqual(float(aggregated[0, 1]), 1.0)
        self.assertAlmostEqual(float(aggregated[1, 0]), 1.0)
        # 2m 是全局边权之和，不随聚合层数变小；行和等于各社区的加权度。
        self.assertAlmostEqual(float(aggregated.sum()), float(matrix.sum()))
        row_sums = np.asarray(aggregated.sum(axis=1)).ravel()
        self.assertAlmostEqual(float(row_sums[0]), 7.0)
        self.assertAlmostEqual(float(row_sums[1]), 5.0)

    def test_min_size_merges_smallest_into_largest_edge_weight(self):
        """`min_size`：规模最小的社区并入边权和最大的相邻社区。"""
        matrix = _matrix([(0, 1, 1.0), (0, 2, 1.0), (1, 2, 1.0),
                          (3, 4, 1.0), (5, 0, 0.1), (5, 3, 0.9)], 6)
        labels = np.array([0, 0, 0, 1, 1, 2])
        merged_labels, merged = communities.merge_by_edge_weight(matrix, labels, 2)

        self.assertEqual(merged, 1)
        self.assertEqual(int(np.bincount(merged_labels).min()), 3)
        self.assertEqual(merged_labels[5], merged_labels[3])

    def test_min_size_merge_tie_takes_smaller_community_id(self):
        """边权和相同时取编号较小的社区。"""
        matrix = _matrix([(0, 1, 1.0), (0, 2, 1.0), (1, 2, 1.0),
                          (3, 4, 1.0), (5, 0, 0.5), (5, 3, 0.5)], 6)
        labels = np.array([0, 0, 0, 1, 1, 2])
        merged_labels, merged = communities.merge_by_edge_weight(matrix, labels, 2)

        self.assertEqual(merged, 1)
        self.assertEqual(merged_labels[5], 0)
        self.assertEqual(merged_labels[0], 0)

    def test_min_size_merge_end_to_end(self):
        """端到端：`min_size=4` 时规模 2 的社区并入规模 3 的社区，`merged_small` 记 1。"""
        self.write_projection(FIVE_NODE_GRAPH, 5)
        block = communities.modularity(self.root, min_size=4)["graph_mining"]

        self.assertEqual(block["stats"]["community_count"], 1)
        self.assertEqual(block["stats"]["merged_small"], 1)
        self.assertEqual(block["stats"]["size_min"], 5)
        self.assertEqual(len(block["communities"]), 1)

    def test_end_to_end_partition_and_payload(self):
        """端到端：5 节点小图 → 2 个社区、2m/度量/子图/参数齐全。"""
        self.write_projection(FIVE_NODE_GRAPH, 5)
        result = communities.modularity(self.root)
        block = result["graph_mining"]

        self.assertEqual(result["task_type"], "graph_mining")
        self.assertEqual(result["status"], "succeeded")
        self.assertEqual(block["algorithm"], "louvain")
        self.assertEqual(block["algorithm_version"], "louvain-v1")
        self.assertEqual(block["projection_version"], spec.PROJECTION_MM)
        self.assertEqual(block["kg_version"], kg_fixtures.KG_VERSION)
        self.assertTrue(block["result_id"].startswith("cm-lv-"))
        self.assertEqual(len(block["params_hash"]), 12)
        self.assertEqual(block["params"]["kg_version"], kg_fixtures.KG_VERSION)

        self.assertEqual(block["stats"]["community_count"], 2)
        self.assertEqual(block["stats"]["projection_node_count"], 5)
        self.assertEqual(block["stats"]["merged_small"], 0)
        self.assertEqual(len(block["assignments"]), 5)
        self.assertEqual(sum(item["size"] for item in block["communities"]), 5)
        for community in block["communities"]:
            self.assertTrue(community["label"])
            self.assertGreaterEqual(community["size"], 2)
            self.assertLessEqual(len(community["representative_movies"]), 3)
            self.assertGreaterEqual(community["genre_entropy"], 0.0)
            self.assertLessEqual(community["genre_entropy"], 1.0)

        self.assertAlmostEqual(block["metrics"]["modularity"], 0.3657, places=4)
        self.assertIn("conductance_mean", block["metrics"])
        self.assertIn("genre_entropy_mean", block["metrics"])

        subgraph = block["subgraph"]
        self.assertEqual(subgraph["scope"], "top")
        self.assertEqual(sorted(subgraph["community_ids"]), [0, 1])
        self.assertEqual(subgraph["node_count"], 5)
        self.assertEqual(subgraph["edge_count"], 5)
        self.assertEqual(len(subgraph["nodes"]), subgraph["node_count"])
        for edge in subgraph["edges"]:
            self.assertIn(edge["source_node"], {node["node_id"] for node in subgraph["nodes"]})
            self.assertIn(edge["target_node"], {node["node_id"] for node in subgraph["nodes"]})
        self.assertIn("run_seconds", block["resource"])
        self.assertIn("peak_memory_mb", block["resource"])
        self.assertIn("resource_note", block["resource"])
        self.assertEqual(result["result_id"], block["result_id"])
        self.assertEqual(result["data_version"], kg_fixtures.DATA_VERSION)

    def test_target_movie_and_target_community(self):
        self.write_projection(FIVE_NODE_GRAPH, 5)
        by_movie = communities.modularity(self.root, target_movie_id="1")["graph_mining"]
        self.assertEqual(by_movie["target"]["movie_id"], "1")
        community_id = by_movie["target"]["community_id"]
        self.assertEqual(by_movie["target"]["community"]["community_id"], community_id)

        by_community = communities.modularity(
            self.root, target_movie_id="1", target_community_id=community_id,
            subgraph_scope="target")["graph_mining"]
        self.assertEqual(by_community["target"]["community_id"], community_id)
        self.assertEqual(by_community["subgraph"]["scope"], "target")
        self.assertEqual(by_community["subgraph"]["community_ids"], [community_id])
        self.assertEqual(by_community["subgraph"]["node_count"],
                         by_community["target"]["community"]["size"])

    def test_deterministic_partition(self):
        self.write_projection(FIVE_NODE_GRAPH, 5)
        first = communities.modularity(self.root)["graph_mining"]
        second = communities.modularity(self.root)["graph_mining"]
        self.assertEqual(first["assignments"], second["assignments"])
        self.assertEqual(first["communities"], second["communities"])
        self.assertEqual(first["params_hash"], second["params_hash"])

    def test_result_directory_and_index_registration(self):
        """结果目录写 communities / subgraph / metrics 与 result/artifacts，并登记索引。"""
        self.write_projection(FIVE_NODE_GRAPH, 5)
        result = communities.modularity(self.root)
        block = result["graph_mining"]
        result_dir = spec.result_dir(self.root, block["result_id"])

        for name in (spec.RESULT_JSON, spec.ARTIFACTS_JSON,
                     spec.COMMUNITIES_JSON, spec.SUBGRAPH_JSON, spec.METRICS_JSON):
            self.assertTrue(os.path.isfile(os.path.join(result_dir, name)), name)

        entries = artifacts.read_artifacts(self.root, block["result_id"])
        roles = {entry["role"] for entry in entries}
        self.assertLessEqual({"communities", "subgraph", "metrics", "result"}, roles)
        self.assertLessEqual({entry["path"] for entry in entries},
                             {spec.COMMUNITIES_JSON, spec.SUBGRAPH_JSON,
                              spec.METRICS_JSON, spec.RESULT_JSON, spec.ARTIFACTS_JSON})

        with open(os.path.join(result_dir, spec.COMMUNITIES_JSON), encoding="utf-8") as handle:
            saved = json.load(handle)
        self.assertEqual(saved["communities"], block["communities"])
        self.assertEqual(saved["assignments"], block["assignments"])

        with open(os.path.join(result_dir, spec.METRICS_JSON), encoding="utf-8") as handle:
            metrics = json.load(handle)
        self.assertAlmostEqual(metrics["modularity"], block["metrics"]["modularity"])

        registered = [entry for entry in ki.read_index(self.root)["results"]
                      if entry["result_id"] == block["result_id"]]
        self.assertEqual(len(registered), 1)
        self.assertEqual(registered[0]["kg_version"], kg_fixtures.KG_VERSION)
        self.assertEqual(registered[0]["algorithm"], "louvain")
        self.assertEqual(registered[0]["params_hash"], block["params_hash"])
        self.assertIn("created_at", registered[0])

    def test_result_id_is_unique_per_run(self):
        first = communities.modularity(self.root)["graph_mining"]["result_id"]
        second = communities.modularity(self.root)["graph_mining"]["result_id"]
        self.assertNotEqual(first, second)


class KMeansTest(CommunitiesTestBase):
    """相似度 K-Means：稀疏 Lloyd、零行、轮廓、质心合并与参数校验。"""

    def test_sparse_distances_match_dense(self):
        matrix = sparse.random(7, 7, density=0.5, random_state=1, format="csr")
        matrix = (matrix + matrix.T).tocsr()
        matrix.setdiag(0.0)
        matrix.eliminate_zeros()
        normalized, _active, _squared = communities._row_normalize(matrix)
        x_sq = np.asarray(normalized.multiply(normalized).sum(axis=1)).ravel()
        centers = np.array([[0.5, 0.0, 0.0, 0.0, 0.0, 0.0, 0.5],
                            [0.0, 0.9, 0.1, 0.0, 0.0, 0.0, 0.0]])
        sparse_distances = communities._sq_distances(normalized, centers, x_sq)
        dense = normalized.toarray()
        dense_distances = ((dense[:, None, :] - centers[None, :, :]) ** 2).sum(axis=2)
        self.assertLess(float(np.max(np.abs(sparse_distances - dense_distances))), 1e-12)

    def test_sparse_kmeans_matches_dense_inertia(self):
        """同一初值下稀疏 Lloyd 与稠密 Lloyd 的归组和 inertia 一致。"""
        matrix = sparse.random(8, 8, density=0.6, random_state=3, format="csr")
        matrix = (matrix + matrix.T).tocsr()
        matrix.setdiag(0.0)
        matrix.eliminate_zeros()
        normalized, active, _squared = communities._row_normalize(matrix)
        input_matrix = normalized[active]
        x_sq = np.asarray(input_matrix.multiply(input_matrix).sum(axis=1)).ravel()

        rng = np.random.RandomState(7)
        centers = communities._kmeans_plusplus(input_matrix, 3, rng, x_sq)
        sparse_labels, _centers, sparse_inertia = communities._lloyd(
            input_matrix, centers, 100, x_sq)
        dense_labels, dense_inertia = _dense_lloyd(input_matrix, centers, 100)

        self.assertTrue(np.array_equal(sparse_labels, dense_labels))
        self.assertAlmostEqual(sparse_inertia, dense_inertia, places=9)

    def test_zero_row_gets_minus_one(self):
        """全零行不参与聚类：`community_id=-1`，`zero_rows` 计数，不计入社区规模。"""
        self.write_projection(GRAPH_WITH_ISOLATED, 5)
        block = communities.kmeans(self.root, 2, min_size=1)["graph_mining"]

        assignment = {item["movie_id"]: item["community_id"] for item in block["assignments"]}
        self.assertEqual(assignment["5"], -1)
        self.assertEqual(block["stats"]["zero_rows"], 1)
        self.assertEqual(sum(item["size"] for item in block["communities"]), 4)
        for community in block["communities"]:
            self.assertNotIn(-1, [community["community_id"]])
        self.assertEqual(block["k_actual"], block["stats"]["community_count"])

    def test_min_size_merge_uses_centroid_distance(self):
        """K-Means 的合并按质心欧氏距离：小簇并入最近的簇，而不是边权和最大的簇。"""
        labels = np.array([0, 0, 1, 1, 2])
        sums = np.array([[0.0, 0.0], [4.0, 0.0], [1.0, 0.5]])
        sizes = np.array([2, 2, 1])
        merged_labels, merged = communities.merge_by_centroid(labels, sums, 2)

        self.assertEqual(merged, 1)
        self.assertEqual(merged_labels[4], 0)          # 到簇 0 的质心 1.0，到簇 1 的质心 √2.25
        self.assertEqual(sorted(set(merged_labels.tolist())), [0, 1])

    def test_structure_attribute_similarity_is_genre_tfidf_cosine(self):
        """`structure_attribute` 的类型 TF-IDF 余弦：tf=1/|G(m)|、idf=ln(N/n_g)。"""
        self.write_projection(FIVE_NODE_GRAPH, 5)
        movies = [{"movie_id": 1, "genres": ["A", "B"]}, {"movie_id": 2, "genres": ["A"]},
                  {"movie_id": 3, "genres": ["B"]}, {"movie_id": 4, "genres": ["C"]},
                  {"movie_id": 5, "genres": ["A"]}]
        movies_by_id = {str(item["movie_id"]): item for item in movies}
        counts = communities._genre_counts(movies)
        self.assertEqual(counts, {"A": 3, "B": 2, "C": 1})

        similarity = communities._attribute_similarity(
            ["m:%d" % position for position in range(1, 6)], movies_by_id, counts, 5)
        cosine = similarity.toarray()
        # 电影 1（A、B）与电影 2（A）、电影 3（B）的余弦；对称且对角为 1。
        self.assertAlmostEqual(float(cosine[0, 1]), 0.486935, places=5)
        self.assertAlmostEqual(float(cosine[0, 2]), 0.873438, places=5)
        self.assertAlmostEqual(float(cosine[1, 2]), 0.0, places=12)
        self.assertAlmostEqual(float(cosine[0, 0]), 1.0, places=12)
        self.assertAlmostEqual(float(cosine[0, 1]), float(cosine[1, 0]), places=12)

    def test_end_to_end_structure_and_structure_attribute(self):
        self.write_projection(FIVE_NODE_GRAPH, 5)
        result = communities.kmeans(self.root, 2, min_size=1)
        block = result["graph_mining"]

        self.assertEqual(block["algorithm"], "kmeans_similarity")
        self.assertEqual(block["algorithm_version"], "kmeans-sim-v1")
        self.assertTrue(block["result_id"].startswith("cm-km-"))
        self.assertEqual(block["similarity"], "structure")
        self.assertIsNone(block["attr_weight"])
        self.assertIsNone(block["params"]["attr_weight"])
        self.assertEqual(block["k_requested"], 2)
        self.assertEqual(block["k_actual"], block["stats"]["community_count"])
        self.assertEqual(block["k_actual"], 2)
        self.assertIn("silhouette", block)
        self.assertIn("inertia", block)
        self.assertGreaterEqual(block["silhouette"], -1.0)
        self.assertLessEqual(block["silhouette"], 1.0)
        self.assertGreaterEqual(block["inertia"], 0.0)
        self.assertEqual(set(block["metrics"]),
                         {"modularity", "conductance_mean", "genre_entropy_mean"})

        attributes = communities.kmeans(
            self.root, 2, similarity="structure_attribute", attr_weight=0.6,
            min_size=1)["graph_mining"]
        self.assertEqual(attributes["similarity"], "structure_attribute")
        self.assertAlmostEqual(attributes["attr_weight"], 0.6)
        self.assertAlmostEqual(attributes["params"]["attr_weight"], 0.6)
        self.assertEqual(attributes["stats"]["zero_rows"], 0)

    def test_min_size_merge_end_to_end(self):
        """端到端：`min_size=2` 时小于下限的簇按质心距离并入，`k_actual` 随之变小。"""
        self.write_projection(FIVE_NODE_GRAPH, 5)
        block = communities.kmeans(self.root, 3, min_size=2)["graph_mining"]

        self.assertLess(block["k_actual"], block["k_requested"])
        self.assertEqual(block["k_actual"], block["stats"]["community_count"])
        self.assertGreaterEqual(block["stats"]["merged_small"], 1)
        if block["k_actual"] > 1:
            self.assertGreaterEqual(block["stats"]["size_min"], 2)

    def test_deterministic_partition(self):
        self.write_projection(FIVE_NODE_GRAPH, 5)
        first = communities.kmeans(self.root, 3, min_size=1)["graph_mining"]
        second = communities.kmeans(self.root, 3, min_size=1)["graph_mining"]
        self.assertEqual(first["assignments"], second["assignments"])
        self.assertEqual(first["inertia"], second["inertia"])

    def test_k_out_of_range(self):
        for value in (1, 51):
            with self.assertRaises(errors.KGError) as caught:
                communities.kmeans(self.root, value)
            self.assertEqual(caught.exception.code, "USAGE")
            self.assertEqual(caught.exception.details["param"], "k")
            self.assertEqual(caught.exception.details["values"], "2～50 且小于投影节点数")

        with self.assertRaises(errors.KGError) as caught:
            communities.kmeans(self.root, 4)          # 投影节点共 4 个
        self.assertEqual(caught.exception.code, "USAGE")
        self.assertEqual(caught.exception.details["param"], "k")

    def test_parameter_range_errors(self):
        with self.assertRaises(errors.KGError) as caught:
            communities.modularity(self.root, resolution=0.05)
        self.assertEqual(caught.exception.code, "USAGE")
        self.assertEqual(caught.exception.details["param"], "resolution")

        with self.assertRaises(errors.KGError) as caught:
            communities.kmeans(self.root, 2, similarity="attribute")
        self.assertEqual(caught.exception.code, "USAGE")
        self.assertEqual(caught.exception.details["param"], "similarity")

        with self.assertRaises(errors.KGError) as caught:
            communities.kmeans(self.root, 2, max_iter=10)
        self.assertEqual(caught.exception.code, "USAGE")
        self.assertEqual(caught.exception.details["param"], "max_iter")

        with self.assertRaises(errors.KGError) as caught:
            communities.modularity(self.root, subgraph_scope="all")
        self.assertEqual(caught.exception.code, "USAGE")
        self.assertEqual(caught.exception.details["param"], "subgraph_scope")

    def test_empty_projection_has_no_valid_connection(self):
        self.write_projection([], 4)
        for call in (lambda: communities.modularity(self.root),
                     lambda: communities.kmeans(self.root, 2)):
            with self.assertRaises(errors.KGError) as caught:
                call()
            self.assertEqual(caught.exception.code, "NO_VALID_CONNECTION")


class TargetErrorTest(CommunitiesTestBase):
    """契约 §4.6 的 target 规则与 `subgraph_scope=target` 的跨参数校验。"""

    def test_movie_not_found(self):
        with self.assertRaises(errors.KGError) as caught:
            communities.modularity(self.root, target_movie_id="999")
        self.assertEqual(caught.exception.code, "MOVIE_NOT_FOUND")
        self.assertEqual(caught.exception.details["movie_id"], "999")

    def test_movie_in_movies_but_not_in_projection(self):
        # 夹具里电影 5 在 movies.dat 中、但训练期没有高分评分，因此不在 proj-mm-v1 里。
        for call in (lambda: communities.modularity(self.root, target_movie_id="5"),
                     lambda: communities.kmeans(self.root, 2, target_movie_id="5")):
            with self.assertRaises(errors.KGError) as caught:
                call()
            self.assertEqual(caught.exception.code, "MOVIE_NOT_IN_GRAPH")
            self.assertEqual(caught.exception.details["movie_id"], "5")
            self.assertEqual(caught.exception.details["kg_version"], kg_fixtures.KG_VERSION)

    def test_target_community_missing(self):
        with self.assertRaises(errors.KGError) as caught:
            communities.modularity(self.root, target_community_id=9)
        self.assertEqual(caught.exception.code, "USAGE")
        self.assertEqual(caught.exception.details["param"], "target_community_id")
        self.assertIsInstance(caught.exception.details["values"], list)

    def test_two_targets_conflict(self):
        self.write_projection(FIVE_NODE_GRAPH, 5)
        block = communities.modularity(self.root, target_movie_id="1")["graph_mining"]
        other = 1 - block["target"]["community_id"]
        with self.assertRaises(errors.KGError) as caught:
            communities.modularity(self.root, target_movie_id="1",
                                   target_community_id=other)
        self.assertEqual(caught.exception.code, "USAGE")
        self.assertEqual(caught.exception.details["param"], "target_community_id")

    def test_target_scope_without_target(self):
        for call in (lambda: communities.modularity(self.root, subgraph_scope="target"),
                     lambda: communities.kmeans(self.root, 2, subgraph_scope="target")):
            with self.assertRaises(errors.KGError) as caught:
                call()
            self.assertEqual(caught.exception.code, "USAGE")
            self.assertEqual(caught.exception.details["param"], "subgraph_scope")

    def test_error_message_and_suggested_action_are_chinese(self):
        with self.assertRaises(errors.KGError) as caught:
            communities.modularity(self.root, target_movie_id="999")
        error = caught.exception
        self.assertTrue(error.message)
        self.assertTrue(error.suggested_action)
        self.assertTrue(any("\u4e00" <= char <= "\u9fff" for char in error.suggested_action))


if __name__ == "__main__":
    unittest.main()
