# -*- coding: utf-8 -*-
"""tests/test_kg_build.py —— 构图（`kg.build`）与状态（`kg.status`）。

覆盖契约 §1、§2、§3.4、§4.2、§4.3 里可离线核对的部分：

  * **真实数据计数**：用 `var/ml-cache/ml1m-clean-v1` 构图，逐项对齐契约参考值
    （972,815 / 558,472 / 6,180 / 3,522 / 173 / 33），`coverage` 十项与三表复算一致；
  * **计数由文件复算**：`facts.counts_from_files` 与清单逐项相等，且与手数文件行数一致；
  * **`checksums.sha256` 覆盖范围**：列出图谱目录里除自身外的全部文件（含 `manifest.json`），
    每条哈希与文件内容一致；
  * **`manifest_hash` 在投影缓存之后**：清单里的 `cache_sha256` 与 `.npz` 文件内容一致，
    `manifest_hash` 可复算；
  * **七项校验两条路径**：重复实体/缺端点边写隔离清单并继续；空图与计数不一致写
    `failed_checks` 并抛 `GRAPH_VALIDATION_FAILED`，不留清单；
  * **投影**：`proj-umg-v1` 每个有出边的源节点概率和为 1、悬空节点出度为 0；
    `proj-mm-v1` 对称、对角为 0；
  * **状态三种形态**：就绪、失败、排队/运行中；版本列表按 `created_at` 倒序。

小图用例在临时仓库里造三表与两份模型产物，不碰真实 `var/`；真实数据用例把
`var/ml-cache` 与 `var/ml` 以符号链接挂进临时仓库，构图产物也落在临时目录。

缺依赖时跳过：

    PYTHONPATH=hadoop .venv/bin/python -m unittest hadoop.tests.test_kg_build -v
"""

import hashlib
import io
import json
import os
import re
import shutil
import sys
import tempfile
import unittest
from unittest import mock

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
for _path in (os.path.join(_REPO_ROOT, "hadoop"),
              os.path.join(_REPO_ROOT, "hadoop", "tests")):
    if _path not in sys.path:
        sys.path.insert(0, _path)

try:
    import numpy as np

    from kg import build, cache, facts, ids, ki, projections, spec, status, store
    from kg.errors import KGError

    HAVE_KG = True
    _IMPORT_ERROR = ""
except Exception as _exc:                      # noqa: BLE001
    HAVE_KG = False
    _IMPORT_ERROR = str(_exc)

SKIP_REASON = ("缺少构图依赖（numpy / scipy / 图谱模块）："
               "PYTHONPATH=hadoop .venv/bin/python -m unittest hadoop.tests.test_kg_build"
               "；导入错误：%s" % _IMPORT_ERROR)

#: 真实数据缓存与模型目录（本机已在库）。
REAL_CACHE_ROOT = os.path.join(_REPO_ROOT, "var", "ml-cache")
REAL_CACHE = os.path.join(REAL_CACHE_ROOT, "ml1m-clean-v1")
REAL_MODELS = os.path.join(_REPO_ROOT, "var", "ml")
HAVE_REAL_DATA = (os.path.isdir(REAL_CACHE)
                  and os.path.isfile(os.path.join(REAL_MODELS, "index.json")))
REAL_SKIP_REASON = ("缺少真实数据缓存或模型目录（var/ml-cache/ml1m-clean-v1、var/ml）："
                    "先跑一次迭代一发布与迭代二训练，再执行本用例")

#: 契约附录 B 的参考值。
REFERENCE_COUNTS = {"users": 6038, "movies": 3695, "genres": 18,
                    "rated_edges": 972815, "high_rated_edges": 558472,
                    "belongs_edges": 6180, "dangling_nodes": 33}
REFERENCE_PROJECTION_NODES = 3522
REFERENCE_UNASSIGNED = 173

#: 小图：4 用户 5 电影 3 类型，8 条训练期评分（6 条高分）。
SMALL_USERS = ("1::F::1::10::48067\n"
               "2::M::56::16::70072\n"
               "3::M::25::15::55117\n"
               "4::F::18::20::40004\n")
SMALL_MOVIES = ("1::Alpha Action (1995)::A|B\n"
                "2::Beta Drama (1996)::A\n"
                "3::Gamma Comedy (1997)::B\n"
                "4::Delta Crime (1998)::C\n"
                "5::Epsilon Western (1999)::A\n")
SMALL_RATINGS = ("1::1::5::978300760\n"
                 "1::2::4::978301000\n"
                 "2::1::5::978302000\n"
                 "2::3::4::978303000\n"
                 "3::2::3::978304000\n"
                 "3::4::5::978305000\n"
                 "4::3::4::978306000\n"
                 "4::5::2::978307000\n")
SMALL_LABELS = "user_id,cluster_id\n1,0\n2,1\n3,0\n4,1\n"
SMALL_PROFILE = json.dumps({
    "model_id": "ml-test-cluster", "k": 2,
    "clusters": [{"cluster_id": 0, "label": "群体零"},
                 {"cluster_id": 1, "label": "群体一"}],
})
SMALL_COORDS = ("user_id,component_1,component_2\n"
                "1,0.5,-0.5\n2,0.1,0.2\n3,0.3,0.4\n4,0.5,0.6\n")


# ---------------------------------------------------------------------------
# 造临时仓库
# ---------------------------------------------------------------------------

def _write_text(path, text, encoding="utf-8"):
    folder = os.path.dirname(path)
    if folder and not os.path.isdir(folder):
        os.makedirs(folder)
    with io.open(path, "w", encoding=encoding, newline="") as handle:
        handle.write(text)


def _write_json(path, payload):
    _write_text(path, json.dumps(payload, ensure_ascii=False, indent=2) + "\n")


def _add_model(repo_root, model_id, task_type, algorithm, fingerprint, data_version,
               created_at, params=None):
    folder = os.path.join(repo_root, "var", "ml", model_id)
    meta = {"model_id": model_id, "task_type": task_type, "algorithm": algorithm,
            "data_version": data_version, "created_at": created_at,
            "version_fingerprint": fingerprint,
            "params": dict(params or {})}
    _write_json(os.path.join(folder, "meta.json"), meta)
    return folder


def _make_repo(users=SMALL_USERS, movies=SMALL_MOVIES, ratings=SMALL_RATINGS,
               data_version=None, labels=SMALL_LABELS,
               profile=SMALL_PROFILE, coords=SMALL_COORDS,
               cluster_version=None, reduction_version=None, extra_index=()):
    """在临时目录里造一份可构图的仓库：三表缓存、两份模型产物与方案配置。

    `data_version` 的缺省值在函数体内取：写在参数默认值里会在模块导入时求值，
    而 `spec` 只在依赖齐全时才导入 —— 系统解释器下会变成导入错误（实测踩到）。
    """
    data_version = data_version or spec.DEFAULT_DATA_VERSION
    repo = tempfile.mkdtemp(prefix="kg-build-")
    data_dir = os.path.join(repo, "var", "ml-cache", data_version)
    _write_text(os.path.join(data_dir, "users.dat"), users, encoding="iso-8859-1")
    _write_text(os.path.join(data_dir, "movies.dat"), movies, encoding="iso-8859-1")
    _write_text(os.path.join(data_dir, "ratings.dat"), ratings, encoding="iso-8859-1")
    _write_json(os.path.join(data_dir, "source_hashes.json"),
                {"users": "u", "movies": "m", "ratings": "r"})

    cluster_folder = _add_model(repo, "ml-test-cluster", "clustering", "hierarchical",
                                "fp-cluster", cluster_version or data_version,
                                "2026-01-01T00:00:00Z", {"k": 2})
    _write_text(os.path.join(cluster_folder, "labels.csv"), labels)
    _write_text(os.path.join(cluster_folder, "profile.json"), profile)
    _add_model(repo, "ml-test-reduce", "dimensionality_reduction", "pca",
               "fp-reduce", reduction_version or data_version,
               "2026-01-01T00:00:00Z", {"n_components": 2})
    _write_text(os.path.join(os.path.join(repo, "var", "ml", "ml-test-reduce"),
                             "coords.csv"), coords)

    index = [
        {"model_id": "ml-test-cluster", "task_type": "clustering",
         "data_version": cluster_version or data_version,
         "created_at": "2026-01-01T00:00:00Z", "version_fingerprint": "fp-cluster"},
        {"model_id": "ml-test-reduce", "task_type": "dimensionality_reduction",
         "data_version": reduction_version or data_version,
         "created_at": "2026-01-01T00:00:00Z", "version_fingerprint": "fp-reduce"},
    ]
    index.extend(extra_index)
    _write_json(os.path.join(repo, "var", "ml", "index.json"), index)

    config_dir = os.path.join(repo, "config")
    os.makedirs(config_dir)
    for name in ("kg_params.v1.json", "cleaning_rules.v1.json",
                 "scoring_scheme.v1.json"):
        shutil.copy(os.path.join(_REPO_ROOT, "config", name),
                    os.path.join(config_dir, name))
    return repo


def _sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _list_files(base):
    found = set()
    for folder, _dirs, files in os.walk(base):
        for name in files:
            relpath = os.path.relpath(os.path.join(folder, name), base)
            found.add(relpath.replace(os.sep, "/"))
    return found


def _read_checksums(base):
    path = os.path.join(base, spec.CHECKSUMS_NAME)
    entries = {}
    with io.open(path, encoding="utf-8") as handle:
        for line in handle:
            line = line.rstrip("\n")
            if not line:
                continue
            digest, _, relpath = line.partition("  ")
            entries[relpath] = digest
    return entries


def _make_status_file(repo, version, payload):
    _write_json(os.path.join(repo, "var", "tasks", version, "status.json"), payload)


# ---------------------------------------------------------------------------
# 小图：构图主流程
# ---------------------------------------------------------------------------

@unittest.skipUnless(HAVE_KG, SKIP_REASON)
class _BuildCase(unittest.TestCase):
    """每个用例一份临时仓库；临时目录与 `ML_VAR_DIR` 都在用例结束时复原。"""

    def setUp(self):
        self.repo = _make_repo()
        self.addCleanup(shutil.rmtree, self.repo, True)
        env = mock.patch.dict(os.environ, {"ML_VAR_DIR": os.path.join(self.repo, "var")})
        env.start()
        self.addCleanup(env.stop)

    # ---- 便捷读取 ----

    def _build(self, version="kg-test-0001", **kwargs):
        kwargs.setdefault("data_version", spec.DEFAULT_DATA_VERSION)
        return build.run(self.repo, task_id=version, **kwargs)

    def _kg_file(self, relpath, version="kg-test-0001"):
        return os.path.join(spec.kg_dir(self.repo, version), relpath)

    def _manifest(self, version="kg-test-0001"):
        return ki.read_manifest(self.repo, version)

    # ---- 用例 ----

    def test_small_graph_counts_and_manifest(self):
        result = self._build()
        manifest = self._manifest()
        self.assertEqual(manifest["counts"], {
            "users": 4, "movies": 5, "genres": 3,
            "rated_edges": 8, "high_rated_edges": 6,
            "belongs_edges": 6, "dangling_nodes": 0,
        })
        self.assertEqual(manifest["coverage"]["users_total"], 4)
        self.assertEqual(manifest["coverage"]["movies_total"], 5)
        self.assertEqual(manifest["coverage"]["users_with_profiles"], 4)
        self.assertEqual(manifest["coverage"]["validation_ratings"], 0)
        self.assertEqual(manifest["coverage"]["test_ratings"], 0)
        # 契约 §2.4 的十七个字段一个不少。
        self.assertEqual(len(manifest), 17)
        self.assertEqual(manifest["kg_version"], "kg-test-0001")
        self.assertEqual(manifest["train_cutoff"], spec.T1_ISO)
        self.assertEqual(manifest["time_boundaries"],
                         {"T1": spec.T1_ISO, "T2": spec.T2_ISO})
        # 七项校验按契约顺序给出且全部通过。
        self.assertEqual([item["name"] for item in manifest["validation"]["checks"]],
                         list(build.CHECKS))
        self.assertEqual(manifest["validation"]["status"], "passed")
        self.assertEqual(manifest["validation"]["failed_checks"], [])
        # 返回的终态字段与产物角色。
        self.assertEqual(result["kg_status"]["ready"], True)
        roles = {entry["role"] for entry in result["artifacts"]}
        self.assertEqual(roles, {"manifest", "checksums", "nodes", "edges",
                                 "quarantine", "derived", "projection"})
        for entry in result["artifacts"]:
            self.assertEqual(entry["id"], "kg-test-0001:%s" % entry["path"])
            self.assertGreaterEqual(entry["size"], 0)
        # 类型节点的高分边权占比在类型间求和为 1；用户节点带来源说明与局限说明。
        genre_rows = store.read_nodes(self.repo, "kg-test-0001", "genre")
        self.assertAlmostEqual(sum(row["train_high_weight_share"]
                                   for row in genre_rows), 1.0, delta=1e-5)
        user_rows = store.read_nodes(self.repo, "kg-test-0001", "user")
        self.assertEqual(set(user_rows[0]["attribute_provenance"]),
                         {"gender", "age", "occupation", "zip"})
        self.assertTrue(user_rows[0]["limitation_note"])
        # 索引登记成功版本。
        entry = ki.read_index(self.repo)["kg_versions"][0]
        self.assertEqual(entry["kg_version"], "kg-test-0001")
        self.assertTrue(entry["ready"])
        self.assertEqual(entry["status"], "succeeded")
        self.assertEqual(entry["manifest_hash"], manifest["manifest_hash"])

    def test_labels_and_coords_missing_columns_are_filled(self):
        self._build()
        clusters = store.read_clusters(self.repo, "kg-test-0001")
        self.assertEqual(len(clusters), 4)
        self.assertEqual(clusters[1]["cluster_label"], "群体零")
        self.assertEqual(clusters[2]["cluster_label"], "群体一")
        self.assertEqual(clusters[1]["k"], 2)
        self.assertEqual(clusters[1]["model_id"], "ml-test-cluster")
        self.assertEqual(clusters[1]["algorithm"], "hierarchical")
        self.assertEqual(clusters[1]["version_fingerprint"], "fp-cluster")
        coords = store.read_coords(self.repo, "kg-test-0001")
        self.assertEqual(coords[1]["n_components"], 2)
        self.assertEqual(coords[1]["model_id"], "ml-test-reduce")
        self.assertEqual(coords[1]["algorithm"], "pca")
        self.assertEqual([round(value, 6) for value in coords[1]["values"]],
                         [0.5, -0.5])

    def test_counts_are_recomputed_from_files(self):
        self._build()
        manifest = self._manifest()
        self.assertEqual(facts.counts_from_files(self.repo, "kg-test-0001"),
                         manifest["counts"])
        # 再手数一遍：节点行数与边文件数据行数。
        with io.open(self._kg_file(spec.NODE_FILES["user"]), encoding="utf-8") as handle:
            users = [json.loads(line) for line in handle if line.strip()]
        with io.open(self._kg_file(spec.EDGE_FILES["rated"]), encoding="utf-8") as handle:
            rated_rows = [line for line in handle.read().split("\n")[1:] if line]
        self.assertEqual(len(users), manifest["counts"]["users"])
        self.assertEqual(len(rated_rows), manifest["counts"]["rated_edges"])
        self.assertEqual(sum(1 for row in rated_rows if row.split("\t")[5] == "1"),
                         manifest["counts"]["high_rated_edges"])
        # 悬空节点口径：有评分但没有高分出边的用户。
        high_users = {row.split("\t")[0] for row in rated_rows
                      if row.split("\t")[5] == "1"}
        dangling = sum(1 for row in users
                       if spec.node_id("user", row["user_id"]) not in high_users)
        self.assertEqual(dangling, manifest["counts"]["dangling_nodes"])

    def test_checksums_cover_all_files_except_itself(self):
        self._build()
        base = spec.kg_dir(self.repo, "kg-test-0001")
        listed = _read_checksums(base)
        actual = _list_files(base) - {spec.CHECKSUMS_NAME}
        self.assertEqual(set(listed), actual)
        self.assertIn(spec.MANIFEST_NAME, listed)
        for relpath, digest in listed.items():
            self.assertEqual(_sha256(os.path.join(base, relpath)), digest, relpath)

    def test_manifest_hash_is_computed_after_projection_caches(self):
        self._build()
        manifest = self._manifest()
        self.assertEqual(manifest["manifest_hash"], ids.manifest_hash(manifest))
        for name in (spec.PROJECTION_UMG, spec.PROJECTION_MM):
            entry = manifest["projections"][name]
            self.assertEqual(entry["kind"], "cached")
            self.assertTrue(entry["cache_file"])
            self.assertTrue(os.path.isfile(os.path.join(
                spec.kg_dir(self.repo, "kg-test-0001"), entry["cache_file"])))
            self.assertEqual(
                _sha256(os.path.join(spec.kg_dir(self.repo, "kg-test-0001"),
                                     entry["cache_file"])),
                entry["cache_sha256"])
            self.assertGreater(entry["node_count"], 0)
            self.assertGreater(entry["edge_count"], 0)
        self.assertEqual(manifest["projections"][spec.PROJECTION_UM]["kind"], "logical")
        self.assertIsNone(manifest["projections"][spec.PROJECTION_UM]["cache_file"])
        # 清单里的输入哈希必须是三表内容算出来的。
        files = {"users": "users.dat", "movies": "movies.dat", "ratings": "ratings.dat"}
        for key, name in files.items():
            path = os.path.join(self.repo, "var", "ml-cache",
                                spec.DEFAULT_DATA_VERSION, name)
            self.assertEqual(manifest["inputs"][key]["sha256"], _sha256(path))
        self.assertTrue(manifest["inputs"]["kg_params_sha256"])

    def test_umg_rows_sum_to_one(self):
        self._build()
        matrix, node_ids, extra = cache.load_projection(
            self.repo, "kg-test-0001", spec.PROJECTION_UMG)
        self.assertEqual(matrix.shape[0], len(node_ids))
        self.assertEqual(matrix.shape[0], 4 + 5 + 3)
        self.assertEqual(extra["relation_weight"], 0.7)
        self.assertEqual(extra["high_rating_threshold"], 4)
        row_sums = np.asarray(matrix.sum(axis=1)).ravel()
        nonempty = np.diff(matrix.indptr) > 0
        self.assertTrue(np.all(np.abs(row_sums[nonempty] - 1.0) < 1e-12))
        # 没有高分出边的用户保留为悬空节点（出度为 0）。
        dangling = [position for position, node in enumerate(node_ids)
                    if node.startswith("u:") and not nonempty[position]]
        self.assertEqual(dangling, [])

    def test_mm_projection_is_symmetric(self):
        self._build()
        matrix, node_ids, extra = cache.load_projection(
            self.repo, "kg-test-0001", spec.PROJECTION_MM)
        self.assertEqual(len(node_ids), 4)          # m:5 没有高分评分
        difference = matrix - matrix.transpose()
        self.assertEqual(difference.nnz, 0)
        self.assertEqual(matrix.diagonal().sum(), 0.0)
        self.assertEqual(extra["mm_top_k"], 50)
        self.assertEqual(extra["mm_min_similarity"], 0.01)
        self.assertEqual(extra["min_support"], 0)

    def test_quarantine_path_keeps_going(self):
        repo = _make_repo(
            users=SMALL_USERS + "1::F::1::10::48067\n",
            movies=SMALL_MOVIES + "1::Alpha Action duplicate::A|B\n",
            ratings=SMALL_RATINGS + "9::1::5::978308000\n")
        self.addCleanup(shutil.rmtree, repo, True)
        result = build.run(repo, task_id="kg-dup-0001",
                           data_version=spec.DEFAULT_DATA_VERSION)
        self.assertEqual(result["kg_status"]["counts"], {
            "users": 4, "movies": 5, "genres": 3,
            "rated_edges": 8, "high_rated_edges": 6,
            "belongs_edges": 6, "dangling_nodes": 0,
        })
        anomalies = result["kg_status"]["anomalies"]
        self.assertEqual(anomalies["duplicate_entities"], 2)
        self.assertEqual(anomalies["missing_endpoints"], 1)
        self.assertEqual(anomalies["quarantined_edges"], 1)
        with io.open(os.path.join(spec.kg_dir(repo, "kg-dup-0001"),
                                  spec.QUARANTINE_ENTITIES), encoding="utf-8") as handle:
            entities = handle.read()
        self.assertIn("duplicate_entity", entities)
        self.assertIn("user\t1", entities)
        self.assertIn("movie\t1", entities)
        with io.open(os.path.join(spec.kg_dir(repo, "kg-dup-0001"),
                                  spec.QUARANTINE_EDGES), encoding="utf-8") as handle:
            edges = handle.read()
        self.assertIn("missing_endpoint", edges)
        self.assertIn("u:9\tm:1", edges)
        # 七项校验仍全部 passed：隔离项只进 anomalies。
        manifest = ki.read_manifest(repo, "kg-dup-0001")
        self.assertEqual(manifest["validation"]["status"], "passed")
        self.assertEqual(manifest["validation"]["failed_checks"], [])

    def test_graph_integrity_failure_stops_before_manifest(self):
        repo = _make_repo(ratings="1::1::5::1100000000\n")
        self.addCleanup(shutil.rmtree, repo, True)
        # 服务受理时先写一条 queued；构图失败后要回填成 failed。
        ki.upsert_kg_version(repo, {
            "kg_version": "kg-empty-0001", "data_version": spec.DEFAULT_DATA_VERSION,
            "status": "queued", "ready": False,
            "created_at": "2026-12-01T00:00:00Z", "manifest_hash": None})
        with self.assertRaises(KGError) as caught:
            build.run(repo, task_id="kg-empty-0001",
                      data_version=spec.DEFAULT_DATA_VERSION)
        self.assertEqual(caught.exception.code, "GRAPH_VALIDATION_FAILED")
        failed = caught.exception.details["failed_checks"]
        self.assertEqual([item["name"] for item in failed], ["graph_integrity"])
        self.assertTrue(caught.exception.suggested_action)
        base = spec.kg_dir(repo, "kg-empty-0001")
        self.assertFalse(os.path.isfile(os.path.join(base, spec.MANIFEST_NAME)))
        self.assertFalse(os.path.isfile(os.path.join(base, spec.CHECKSUMS_NAME)))
        entry = ki.read_index(repo)["kg_versions"][0]
        self.assertEqual(entry["status"], "failed")
        self.assertFalse(entry["ready"])
        self.assertIsNone(entry["manifest_hash"])

    def test_count_integrity_failure_stops_before_manifest(self):
        wrong = {"users": 0, "movies": 0, "genres": 0, "rated_edges": 0,
                 "high_rated_edges": 0, "belongs_edges": 0, "dangling_nodes": 0}
        with mock.patch.object(facts, "counts_from_files", return_value=wrong):
            with self.assertRaises(KGError) as caught:
                self._build()
        self.assertEqual(caught.exception.code, "GRAPH_VALIDATION_FAILED")
        failed = caught.exception.details["failed_checks"]
        self.assertEqual([item["name"] for item in failed], ["count_integrity"])
        base = spec.kg_dir(self.repo, "kg-test-0001")
        self.assertFalse(os.path.isfile(os.path.join(base, spec.MANIFEST_NAME)))

    def test_version_conflict_with_dependency_model(self):
        repo = _make_repo(cluster_version="ml-other-v1")
        self.addCleanup(shutil.rmtree, repo, True)
        with self.assertRaises(KGError) as caught:
            build.run(repo, task_id="kg-conflict-01",
                      data_version=spec.DEFAULT_DATA_VERSION)
        self.assertEqual(caught.exception.code, "VERSION_CONFLICT")
        self.assertEqual(caught.exception.details["field"],
                         "dependencies.clustering.data_version")
        self.assertEqual(caught.exception.details["expected"], spec.DEFAULT_DATA_VERSION)
        self.assertEqual(caught.exception.details["actual"], "ml-other-v1")

    def test_model_not_found_and_dependency_missing(self):
        with self.assertRaises(KGError) as caught:
            build.run(self.repo, task_id="kg-model-01",
                      data_version=spec.DEFAULT_DATA_VERSION,
                      cluster_model_id="ml-not-exist")
        self.assertEqual(caught.exception.code, "MODEL_NOT_FOUND")
        self.assertEqual(caught.exception.details["model_id"], "ml-not-exist")

        with mock.patch.object(build, "_model_entries", return_value=[]):
            with self.assertRaises(KGError) as caught:
                build.run(self.repo, task_id="kg-missing-01",
                          data_version=spec.DEFAULT_DATA_VERSION)
        self.assertEqual(caught.exception.code, "DEPENDENCY_MISSING")
        self.assertEqual(caught.exception.details["task_type"], "clustering")
        self.assertEqual(caught.exception.details["available"], [])

    def test_unknown_projection_param_is_usage(self):
        with self.assertRaises(KGError) as caught:
            build.run(self.repo, task_id="kg-usage-01",
                      data_version=spec.DEFAULT_DATA_VERSION,
                      projection_params={"mm_top_k": 20, "unknown_key": 1})
        self.assertEqual(caught.exception.code, "USAGE")
        self.assertEqual(caught.exception.details["param"], "unknown_key")

        with self.assertRaises(KGError) as caught:
            build.run(self.repo, task_id="kg-usage-02",
                      data_version=spec.DEFAULT_DATA_VERSION,
                      projection_params={"mm_top_k": 5})
        self.assertEqual(caught.exception.code, "USAGE")
        self.assertEqual(caught.exception.details["param"], "mm_top_k")

    def test_projection_params_effective_values(self):
        params = projections.resolve_params(self.repo, {"mm_top_k": 20,
                                                        "high_rating_threshold": 5})
        self.assertEqual(params["mm_top_k"], 20)
        self.assertEqual(params["high_rating_threshold"], 5)
        self.assertEqual(params["relation_weight"], 0.7)
        self.assertEqual(params["min_support"], 0)
        self.assertEqual(projections.effective_min_support({"min_support": 0}), 1)
        self.assertEqual(projections.effective_min_support({"min_support": 3}), 3)

    # ---- 状态 ----

    def test_status_ready_shape(self):
        self._build()
        payload = status.kg_status(self.repo)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["task_type"], "knowledge_graph")
        block = payload["kg_status"]
        self.assertEqual(block["kg_version"], "kg-test-0001")
        self.assertTrue(block["ready"])
        self.assertEqual(block["counts"]["users"], 4)
        self.assertEqual(block["coverage"]["movies_total"], 5)
        self.assertEqual(block["validation"]["status"], "passed")
        self.assertEqual(block["manifest_hash"], self._manifest()["manifest_hash"])
        self.assertEqual(payload["status"], "succeeded")
        self.assertEqual(payload["task_id"], "kg-test-0001")
        self.assertEqual(payload["stage"], "done")
        self.assertEqual(payload["progress_percent"], 100)
        self.assertEqual({item["role"] for item in payload["artifacts"]},
                         {"manifest", "checksums", "projection"})

    def test_status_pending_shape(self):
        version = "kg-queued-0001"
        ki.upsert_kg_version(self.repo, {
            "kg_version": version, "data_version": spec.DEFAULT_DATA_VERSION,
            "status": "running", "ready": False,
            "created_at": "2026-12-01T00:00:00Z", "manifest_hash": None})
        _make_status_file(self.repo, version, {
            "status": "running", "stage": "validate", "stage_index": 4,
            "stage_total": 8, "progress_percent": 55,
            "task_type": "knowledge_graph", "started_at": "2026-12-01T00:00:01Z"})
        payload = status.kg_status(self.repo, version)
        block = payload["kg_status"]
        self.assertFalse(block["ready"])
        self.assertEqual(block["validation"]["status"], "pending")
        self.assertIsNone(block["counts"])
        self.assertIsNone(block["coverage"])
        self.assertEqual(payload["status"], "running")
        self.assertEqual(payload["stage"], "validate")
        self.assertEqual(payload["progress_percent"], 55)
        self.assertEqual(payload["started_at"], "2026-12-01T00:00:01Z")
        self.assertEqual(payload["artifacts"], [])

    def test_status_failed_shape(self):
        version = "kg-failed-0001"
        failed = [{"name": "graph_integrity", "status": "failed",
                   "expected": "non_empty", "actual": "empty", "detail": ""}]
        ki.upsert_kg_version(self.repo, {
            "kg_version": version, "data_version": spec.DEFAULT_DATA_VERSION,
            "status": "failed", "ready": False,
            "created_at": "2026-12-01T00:00:00Z", "manifest_hash": None})
        # 工作进程把 `KGError.details` 平铺进错误记录，这里按实际形态造状态文件。
        _make_status_file(self.repo, version, {
            "status": "failed", "stage": "validate", "progress_percent": 60,
            "task_type": "knowledge_graph",
            "errors": [{"code": "GRAPH_VALIDATION_FAILED",
                        "message": "构图校验未通过",
                        "failed_checks": failed}]})
        payload = status.kg_status(self.repo, version)
        block = payload["kg_status"]
        self.assertFalse(block["ready"])
        self.assertEqual(block["validation"]["status"], "failed")
        self.assertEqual(block["validation"]["failed_checks"], failed)
        self.assertEqual(payload["status"], "failed")
        self.assertEqual(payload["error"]["code"], "GRAPH_VALIDATION_FAILED")
        self.assertEqual(payload["error"]["details"]["failed_checks"], failed)

    def test_status_without_ready_version(self):
        ki.upsert_kg_version(self.repo, {
            "kg_version": "kg-only-queued", "data_version": spec.DEFAULT_DATA_VERSION,
            "status": "queued", "ready": False,
            "created_at": "2026-12-01T00:00:00Z", "manifest_hash": None})
        with self.assertRaises(KGError) as caught:
            status.kg_status(self.repo)
        self.assertEqual(caught.exception.code, "GRAPH_NOT_READY")
        self.assertEqual(caught.exception.details["available"], ["kg-only-queued"])

    def test_status_unknown_version(self):
        with self.assertRaises(KGError) as caught:
            status.kg_status(self.repo, "kg-nope-0001")
        self.assertEqual(caught.exception.code, "TASK_NOT_FOUND")
        self.assertEqual(caught.exception.details["task_id"], "kg-nope-0001")

    def test_list_versions_is_created_desc(self):
        ki.upsert_kg_version(self.repo, {
            "kg_version": "kg-old-0001", "data_version": spec.DEFAULT_DATA_VERSION,
            "status": "failed", "ready": False,
            "created_at": "2026-11-01T00:00:00Z", "manifest_hash": None})
        ki.upsert_kg_version(self.repo, {
            "kg_version": "kg-new-0001", "data_version": spec.DEFAULT_DATA_VERSION,
            "status": "succeeded", "ready": True,
            "created_at": "2026-12-02T00:00:00Z", "manifest_hash": "abcd"})
        payload = status.list_versions(self.repo)
        self.assertEqual(payload["task_type"], "kg_versions")
        versions = payload["kg_versions"]["versions"]
        self.assertEqual([item["kg_version"] for item in versions],
                         ["kg-new-0001", "kg-old-0001"])
        self.assertEqual(set(versions[0]), {"kg_version", "data_version", "status",
                                            "ready", "created_at", "manifest_hash"})
        self.assertEqual(payload["kg_versions"]["latest_ready"], "kg-new-0001")

    def test_published_ids(self):
        users, movies = facts.published_ids(self.repo, spec.DEFAULT_DATA_VERSION)
        self.assertEqual(users, {1, 2, 3, 4})
        self.assertEqual(movies, {1, 2, 3, 4, 5})


# ---------------------------------------------------------------------------
# 真实数据：契约参考值、文件复算、校验和、投影
# ---------------------------------------------------------------------------

@unittest.skipUnless(HAVE_KG and HAVE_REAL_DATA, SKIP_REASON + "；" + REAL_SKIP_REASON)
class RealDataCase(unittest.TestCase):
    """把真实缓存与模型目录符号链接进临时仓库，构图一次后逐项核对。"""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.mkdtemp(prefix="kg-real-")
        cls.repo = cls._tmp
        os.makedirs(os.path.join(cls.repo, "var"))
        os.symlink(os.path.abspath(REAL_CACHE_ROOT),
                   os.path.join(cls.repo, "var", "ml-cache"))
        os.symlink(os.path.abspath(REAL_MODELS),
                   os.path.join(cls.repo, "var", "ml"))
        os.makedirs(os.path.join(cls.repo, "config"))
        for name in ("kg_params.v1.json", "cleaning_rules.v1.json",
                     "scoring_scheme.v1.json"):
            shutil.copy(os.path.join(_REPO_ROOT, "config", name),
                        os.path.join(cls.repo, "config", name))
        cls._env = mock.patch.dict(os.environ,
                                   {"ML_VAR_DIR": os.path.join(cls.repo, "var")})
        cls._env.start()
        cls.version = "kg-real-0001"
        cls.result = build.run(cls.repo, task_id=cls.version,
                               data_version=spec.DEFAULT_DATA_VERSION)
        cls.manifest = ki.read_manifest(cls.repo, cls.version)

    @classmethod
    def tearDownClass(cls):
        cls._env.stop()
        shutil.rmtree(cls._tmp, ignore_errors=True)

    def test_reference_counts(self):
        self.assertEqual(self.manifest["counts"], REFERENCE_COUNTS)
        self.assertEqual(self.manifest["coverage"]["users_total"], 6040)
        self.assertEqual(self.manifest["coverage"]["movies_total"], 3883)
        self.assertEqual(self.manifest["coverage"]["users_without_training_ratings"], 2)
        self.assertEqual(self.manifest["coverage"]["movies_without_training_ratings"], 188)
        self.assertEqual(self.manifest["coverage"]["users_with_profiles"], 6038)
        self.assertEqual(self.manifest["coverage"]["validation_ratings"], 14551)
        self.assertEqual(self.manifest["coverage"]["test_ratings"], 12843)
        projections_block = self.manifest["projections"]
        self.assertEqual(projections_block[spec.PROJECTION_MM]["node_count"],
                         REFERENCE_PROJECTION_NODES)
        self.assertEqual(self.manifest["counts"]["movies"]
                         - projections_block[spec.PROJECTION_MM]["node_count"],
                         REFERENCE_UNASSIGNED)
        # 邮编无效数独立复算：`^\d{5}(-\d{4})?$`。
        pattern = re.compile(r"^\d{5}(-\d{4})?$")
        invalid = 0
        with io.open(os.path.join(REAL_CACHE, "users.dat"),
                     encoding="iso-8859-1") as handle:
            for line in handle:
                parts = line.rstrip("\n").split("::")
                if len(parts) == 5 and not pattern.match(parts[4].strip()):
                    invalid += 1
        self.assertEqual(self.manifest["coverage"]["zip_invalid_format"], invalid)

    def test_counts_recomputed_from_files(self):
        self.assertEqual(facts.counts_from_files(self.repo, self.version),
                         self.manifest["counts"])
        # 校验和文件里的投影条数与实际缓存一致。
        block = self.manifest["projections"]
        self.assertGreater(block[spec.PROJECTION_UMG]["edge_count"], 1000000)
        self.assertGreater(block[spec.PROJECTION_MM]["edge_count"], 100000)

    def test_checksums_cover_real_graph(self):
        base = spec.kg_dir(self.repo, self.version)
        listed = _read_checksums(base)
        self.assertEqual(set(listed), _list_files(base) - {spec.CHECKSUMS_NAME})
        self.assertIn(spec.MANIFEST_NAME, listed)
        for relpath, digest in listed.items():
            self.assertEqual(_sha256(os.path.join(base, relpath)), digest, relpath)

    def test_manifest_hash_after_caches(self):
        self.assertEqual(self.manifest["manifest_hash"],
                         ids.manifest_hash(self.manifest))
        for name in (spec.PROJECTION_UMG, spec.PROJECTION_MM):
            entry = self.manifest["projections"][name]
            path = os.path.join(spec.kg_dir(self.repo, self.version),
                                entry["cache_file"])
            self.assertEqual(_sha256(path), entry["cache_sha256"])

    def test_umg_row_probabilities(self):
        matrix, node_ids, extra = cache.load_projection(
            self.repo, self.version, spec.PROJECTION_UMG)
        self.assertEqual(len(node_ids), 9751)
        self.assertEqual(matrix.shape, (9751, 9751))
        row_sums = np.asarray(matrix.sum(axis=1)).ravel()
        nonempty = np.diff(matrix.indptr) > 0
        self.assertTrue(np.all(np.abs(row_sums[nonempty] - 1.0) < 1e-12))
        self.assertEqual(int((~nonempty).sum()), REFERENCE_COUNTS["dangling_nodes"])
        self.assertEqual(extra["relation_weight"], 0.7)
        self.assertEqual(extra["high_rating_threshold"], 4)
        # 悬空用户只出现在用户段，且没有任何出边。
        dangling_ids = [node_ids[position] for position in np.nonzero(~nonempty)[0]]
        self.assertTrue(all(node.startswith("u:") for node in dangling_ids))

    def test_mm_symmetry(self):
        matrix, node_ids, extra = cache.load_projection(
            self.repo, self.version, spec.PROJECTION_MM)
        self.assertEqual(len(node_ids), REFERENCE_PROJECTION_NODES)
        self.assertEqual(matrix.shape, (len(node_ids), len(node_ids)))
        difference = matrix - matrix.transpose()
        self.assertEqual(difference.nnz, 0)
        self.assertEqual(matrix.diagonal().sum(), 0.0)
        self.assertEqual(extra["mm_top_k"], 50)
        self.assertEqual(extra["mm_min_similarity"], 0.01)
        self.assertEqual(extra["min_support"], 0)

    def test_status_ready_and_versions(self):
        payload = status.kg_status(self.repo, self.version)
        self.assertTrue(payload["ok"])
        block = payload["kg_status"]
        self.assertTrue(block["ready"])
        self.assertEqual(block["validation"]["status"], "passed")
        self.assertEqual(block["counts"], REFERENCE_COUNTS)
        self.assertEqual(payload["status"], "succeeded")
        self.assertEqual(len(payload["artifacts"]), 4)
        listing = status.list_versions(self.repo)["kg_versions"]
        self.assertEqual(listing["latest_ready"], self.version)
        self.assertIn(self.version, [item["kg_version"] for item in listing["versions"]])


if __name__ == "__main__":
    unittest.main()
