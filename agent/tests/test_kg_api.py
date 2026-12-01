# -*- coding: utf-8 -*-
"""迭代三「知识图谱」Agent 落地层与 7 条 HTTP 端点。

`agent/kg_api.py` 是远端 KG 能力（`list_kg_versions` / `get_kg_status` /
`get_graph_evidence` / `get_graph_subgraph` / `build_knowledge_graph`）的**薄封装**：
只调远端、只整形参数、只透传字段，**不产生任何业务数字**。

这里用假远端客户端回罐头信封，断言：
  * 出口形状与前端 `api/kg.ts` 的类型一致（`versions` / `kg_status` / `kg_evidence` / `kg_subgraph`）；
  * 参数映射正确（query → 工具参数，缺省键不传、数字转 int）；
  * 本地能判死的用法错误（缺必填、中心只给一半、非法数字）→ `USAGE` 且**不发请求**；
  * 远端结构化错误（含 `reason_kind` 等细节）原样保留，不换结论；
  * 未接入远端 → `MCP_UNAVAILABLE`，不假装成功。

HTTP 端点用标准库 `http.client` 起真服务（`ThreadingHTTPServer`）并注入假运行时；
**不连网、不碰虚拟机**。
"""
import http.client
import json
import os
import sys
import threading
import unittest

import pytest  # noqa: F401  —— 与同目录其它用例保持同一套运行方式

AGENT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPO_ROOT = os.path.dirname(AGENT_DIR)
sys.path.insert(0, REPO_ROOT)

from agent import http_api, kg_api, resources  # noqa: E402
from agent.mcp_contract import NullMcpClient  # noqa: E402

KG_VERSION = "kg-20261201-120000-a1b2"
RESULT_ID = "kg-20261201-120500-c3d4"


class FakeMcpClient(object):
    """假远端客户端：按工具名回罐头信封，并记下每次调用的参数。"""

    def __init__(self, responses=None):
        self.responses = dict(responses or {})
        self.calls = []

    def call_tool(self, name, args):
        self.calls.append((name, dict(args or {})))
        handler = self.responses.get(name)
        if handler is None:
            return {"ok": False, "error": {
                "code": "MCP_UNAVAILABLE",
                "message": "本测试没有为 %s 准备罐头信封" % name}}
        return handler(args or {}) if callable(handler) else handler


# ---------------------------------------------------------------------------
# 模块层：版本与状态
# ---------------------------------------------------------------------------

VERSIONS = [
    {"kg_version": KG_VERSION, "data_version": "dv-20261130", "status": "succeeded",
     "ready": True, "created_at": "2026-12-01T12:00:00", "manifest_hash": "abc"},
    {"kg_version": "kg-20261201-113000-9f8e", "data_version": "dv-20261130",
     "status": "failed", "ready": False, "created_at": "2026-12-01T11:30:00"},
]


def test_list_versions_passes_through_and_drops_non_objects():
    # 远端真实形状：结果包在 `kg_versions` 里（契约 §4.3）
    client = FakeMcpClient({"list_kg_versions": {
        "ok": True, "task_type": "kg_versions",
        "kg_versions": {"versions": VERSIONS + ["脏数据", None],
                        "latest_ready": KG_VERSION}}})
    out = kg_api.list_versions(client)
    assert [v["kg_version"] for v in out["versions"]] == [
        KG_VERSION, "kg-20261201-113000-9f8e"]
    assert out["latest_ready"] == KG_VERSION
    assert client.calls == [("list_kg_versions", {})]


def test_list_versions_keeps_null_latest_ready_as_null():
    client = FakeMcpClient({"list_kg_versions": {
        "ok": True, "task_type": "kg_versions",
        "kg_versions": {"versions": [], "latest_ready": None}}})
    out = kg_api.list_versions(client)
    assert out == {"versions": [], "latest_ready": None}


def test_list_versions_tolerates_flat_shape():
    """回归：只看顶层 `versions` 的旧实现会让「已就绪图谱」显示成空列表。

    远端换成嵌套形状后仍保留对扁平形状的兼容，避免两端口径不一致时静默变空。
    """
    client = FakeMcpClient({"list_kg_versions": {
        "ok": True, "versions": VERSIONS, "latest_ready": KG_VERSION}})
    out = kg_api.list_versions(client)
    assert [v["kg_version"] for v in out["versions"]] == [
        KG_VERSION, "kg-20261201-113000-9f8e"]
    assert out["latest_ready"] == KG_VERSION


def test_get_status_omits_kg_version_when_absent():
    client = FakeMcpClient({"get_kg_status": {
        "ok": True, "kg_status": {"kg_version": KG_VERSION, "ready": True},
        "task_id": KG_VERSION, "status": "succeeded", "progress_percent": 100,
        "artifacts": [{"id": "a", "path": "nodes.csv"}]}})
    out = kg_api.get_status(client, None)
    assert client.calls == [("get_kg_status", {})]          # 空值不传，交给远端取最新
    assert out["kg_status"]["kg_version"] == KG_VERSION
    assert out["task_id"] == KG_VERSION
    assert out["artifacts"][0]["path"] == "nodes.csv"
    assert "ok" not in out                                  # 由 http_api 统一加


def test_get_status_returns_none_kg_status_while_running():
    """构图排队/运行中：远端给 `kg_status: null`，本层不许补成对象。"""
    client = FakeMcpClient({"get_kg_status": {
        "ok": True, "task_id": KG_VERSION, "status": "running",
        "stage": "建节点", "progress_percent": 35}})
    out = kg_api.get_status(client, KG_VERSION)
    assert out["kg_status"] is None
    assert out["progress_percent"] == 35
    assert client.calls == [("get_kg_status", {"kg_version": KG_VERSION})]


def test_get_status_preserves_remote_error_detail():
    client = FakeMcpClient({"get_kg_status": {"ok": False, "error": {
        "code": "KG_NOT_FOUND", "message": "没有该图谱版本",
        "reason_kind": "not_registered", "suggested_action": "先构图"}}})
    with pytest.raises(resources.ResourceError) as excinfo:
        kg_api.get_status(client, KG_VERSION)
    assert excinfo.value.code == "KG_NOT_FOUND"
    assert excinfo.value.detail["reason_kind"] == "not_registered"


# ---------------------------------------------------------------------------
# 模块层：依据与子图
# ---------------------------------------------------------------------------

def test_get_evidence_maps_params_and_returns_block():
    client = FakeMcpClient({"get_graph_evidence": {
        "ok": True, "kg_evidence": {"entity": {"type": "movie", "id": "1193"}}}})
    out = kg_api.get_evidence(client, "movie", 1193, limit="5", kg_version=KG_VERSION)
    assert client.calls == [("get_graph_evidence", {
        "entity_type": "movie", "entity_id": "1193", "limit": 5,
        "kg_version": KG_VERSION})]
    assert out["kg_evidence"]["entity"]["id"] == "1193"


def test_get_evidence_requires_entity_type_without_request():
    client = FakeMcpClient({})
    with pytest.raises(resources.ResourceError) as excinfo:
        kg_api.get_evidence(client, "", "1193")
    assert excinfo.value.code == "USAGE"
    assert client.calls == []                               # 本机先拒，不发请求


def test_get_evidence_rejects_non_integer_limit():
    client = FakeMcpClient({})
    with pytest.raises(resources.ResourceError) as excinfo:
        kg_api.get_evidence(client, "movie", "1193", limit="abc")
    assert excinfo.value.code == "USAGE"
    assert client.calls == []


def test_get_subgraph_requires_center_pair():
    """中心只给一半：本机判 USAGE，不能落到“无中心按加权度取节点”。"""
    client = FakeMcpClient({})
    with pytest.raises(resources.ResourceError) as excinfo:
        kg_api.get_subgraph(client, center_entity_type="movie")
    assert excinfo.value.code == "USAGE"
    assert client.calls == []


def test_get_subgraph_maps_numbers_and_returns_block():
    client = FakeMcpClient({"get_graph_subgraph": {
        "ok": True, "kg_subgraph": {"nodes": [], "edges": []}}})
    out = kg_api.get_subgraph(client, "movie", "1193", node_types="movie,genre",
                              depth="2", node_limit="65", min_rating="4",
                              kg_version=KG_VERSION)
    assert out["kg_subgraph"] == {"nodes": [], "edges": []}
    assert client.calls == [("get_graph_subgraph", {
        "center_entity_type": "movie", "center_entity_id": "1193",
        "node_types": "movie,genre", "depth": 2, "node_limit": 65,
        "min_rating": 4, "kg_version": KG_VERSION})]


def test_get_subgraph_depth_out_of_range_is_usage():
    client = FakeMcpClient({})
    with pytest.raises(resources.ResourceError) as excinfo:
        kg_api.get_subgraph(client, depth="3")
    assert excinfo.value.code == "USAGE"
    assert client.calls == []


# ---------------------------------------------------------------------------
# 模块层：构图
# ---------------------------------------------------------------------------

def test_build_passes_through_accepted_fields():
    client = FakeMcpClient({"build_knowledge_graph": {
        "ok": True, "task_id": KG_VERSION, "kg_version": KG_VERSION,
        "status": "queued", "estimated_seconds": 240}})
    out = kg_api.build(client, {
        "data_version": "dv-20261130", "cluster_model_id": "ml-c1",
        "reduction_model_id": "ml-r1", "projection_params": {"sup": 5},
        "tag": "汇报用"})
    assert client.calls == [("build_knowledge_graph", {
        "data_version": "dv-20261130", "cluster_model_id": "ml-c1",
        "reduction_model_id": "ml-r1", "projection_params": {"sup": 5},
        "tag": "汇报用"})]
    assert out["kg_version"] == KG_VERSION
    assert out["status"] == "queued"


def test_build_rejects_non_object_projection_params():
    client = FakeMcpClient({})
    with pytest.raises(resources.ResourceError) as excinfo:
        kg_api.build(client, {"projection_params": "sup=5"})
    assert excinfo.value.code == "USAGE"
    assert client.calls == []


def test_build_with_empty_body_sends_no_args():
    client = FakeMcpClient({"build_knowledge_graph": {"ok": True, "kg_version": KG_VERSION}})
    kg_api.build(client, {})
    assert client.calls == [("build_knowledge_graph", {})]


def test_no_client_is_mcp_unavailable():
    with pytest.raises(resources.ResourceError) as excinfo:
        kg_api.list_versions(None)
    assert excinfo.value.code == "MCP_UNAVAILABLE"
    with pytest.raises(resources.ResourceError) as excinfo2:
        kg_api.build(None, {})
    assert excinfo2.value.code == "MCP_UNAVAILABLE"


def test_null_client_reports_unavailable_not_fake_success():
    with pytest.raises(resources.ResourceError) as excinfo:
        kg_api.get_status(NullMcpClient(), KG_VERSION)
    assert excinfo.value.code == "MCP_UNAVAILABLE"


# ---------------------------------------------------------------------------
# HTTP 端点：真起服务 + 假运行时（不连网）
# ---------------------------------------------------------------------------

class StubRuntime(object):
    """只暴露 KG 端点需要的 `mcp_client`。"""

    def __init__(self, client):
        self.mcp_client = client


class KgApiTest(unittest.TestCase):
    def setUp(self):
        self._saved_runtime = http_api._RUNTIME
        self.addCleanup(lambda: setattr(http_api, "_RUNTIME", self._saved_runtime))
        self.mcp = FakeMcpClient()
        self.port = self._start(StubRuntime(self.mcp))

    def _start(self, runtime):
        srv = http_api.create_server("127.0.0.1", 0, runtime=runtime)
        thread = threading.Thread(target=srv.serve_forever, daemon=True)
        thread.start()

        def stop():
            try:
                srv.shutdown()
            except Exception:
                pass
            try:
                srv.server_close()
            except Exception:
                pass

        self.addCleanup(stop)
        return srv.server_address[1]

    def request(self, method, path, body=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        try:
            headers = {}
            payload = None
            if body is not None:
                payload = json.dumps(body).encode("utf-8")
                headers["Content-Type"] = "application/json"
                headers["Content-Length"] = str(len(payload))
            conn.request(method, path, body=payload, headers=headers)
            resp = conn.getresponse()
            return resp.status, json.loads(resp.read().decode("utf-8"))
        finally:
            conn.close()

    def test_versions_endpoint(self):
        self.mcp.responses["list_kg_versions"] = {
            "ok": True, "versions": VERSIONS, "latest_ready": KG_VERSION}
        status, payload = self.request("GET", "/api/kg/versions")
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["latest_ready"], KG_VERSION)
        self.assertEqual(len(payload["versions"]), 2)

    def test_status_endpoint_passes_kg_version(self):
        self.mcp.responses["get_kg_status"] = {
            "ok": True, "kg_status": {"kg_version": KG_VERSION, "ready": True}}
        status, payload = self.request(
            "GET", "/api/kg/status?kg_version=" + KG_VERSION)
        self.assertEqual(status, 200)
        self.assertEqual(payload["kg_status"]["kg_version"], KG_VERSION)
        self.assertEqual(self.mcp.calls[-1],
                         ("get_kg_status", {"kg_version": KG_VERSION}))

    def test_evidence_endpoint_usage_error_is_200(self):
        """业务失败按契约走 HTTP 200 + `{ok:false,error}`，不是 4xx。"""
        status, payload = self.request("GET", "/api/kg/evidence?entity_id=1193")
        self.assertEqual(status, 200)
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["error"]["code"], "USAGE")

    def test_subgraph_endpoint_rejects_half_center(self):
        status, payload = self.request(
            "GET", "/api/kg/subgraph?center_entity_type=movie")
        self.assertEqual(status, 200)
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["error"]["code"], "USAGE")

    def test_subgraph_endpoint_returns_block(self):
        self.mcp.responses["get_graph_subgraph"] = {
            "ok": True, "kg_subgraph": {"nodes": [{"id": "m:1193"}], "edges": []}}
        status, payload = self.request(
            "GET", "/api/kg/subgraph?center_entity_type=movie&center_entity_id=1193"
                   "&depth=1&node_limit=40")
        self.assertEqual(status, 200)
        self.assertEqual(payload["kg_subgraph"]["nodes"][0]["id"], "m:1193")
        self.assertEqual(self.mcp.calls[-1][1]["depth"], 1)
        self.assertEqual(self.mcp.calls[-1][1]["node_limit"], 40)

    def test_build_endpoint_is_async(self):
        self.mcp.responses["build_knowledge_graph"] = {
            "ok": True, "task_id": KG_VERSION, "kg_version": KG_VERSION,
            "status": "queued"}
        status, payload = self.request("POST", "/api/kg/build",
                                       {"data_version": "dv-20261130"})
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["kg_version"], KG_VERSION)
        self.assertEqual(payload["status"], "queued")

    def test_download_rejects_bad_kg_version_before_request(self):
        """版本号形状不合法：本机先拒（HTTP 400 + USAGE），不向远端发请求。"""
        status, payload = self.request(
            "GET", "/api/kg/download?kg_version=../etc&path=nodes.csv")
        self.assertEqual(status, 400)
        self.assertEqual(payload["error"]["code"], "USAGE")
        self.assertEqual(self.mcp.calls, [])

    def test_download_rejects_forbidden_relpath(self):
        """越界路径本机先拒；`FORBIDDEN_PATH` 按既有下载映射给 400（与远端一致）。"""
        status, payload = self.request(
            "GET", "/api/kg/download?kg_version=%s&path=../secret.txt" % KG_VERSION)
        self.assertEqual(status, 400)
        self.assertEqual(payload["error"]["code"], "FORBIDDEN_PATH")
        self.assertEqual(self.mcp.calls, [])

    def test_result_download_rejects_bad_result_id(self):
        status, payload = self.request(
            "GET", "/api/kg/results/download?result_id=a/b&path=ranking.json")
        self.assertEqual(status, 400)
        self.assertEqual(payload["error"]["code"], "USAGE")

    def test_unknown_kg_path_is_404(self):
        status, payload = self.request("GET", "/api/kg/nope")
        self.assertEqual(status, 404)
        self.assertEqual(payload["error"]["code"], "USAGE")


class KgApiNoRemoteTest(unittest.TestCase):
    """未接入远端：如实回 MCP_UNAVAILABLE，不回空列表 / 空对象。"""

    def _start(self):
        srv = http_api.create_server("127.0.0.1", 0,
                                     runtime=StubRuntime(NullMcpClient()))
        thread = threading.Thread(target=srv.serve_forever, daemon=True)
        thread.start()
        return srv

    def test_versions_endpoint_reports_unavailable(self):
        srv = self._start()
        try:
            conn = http.client.HTTPConnection("127.0.0.1", srv.server_address[1],
                                              timeout=20)
            try:
                conn.request("GET", "/api/kg/versions")
                resp = conn.getresponse()
                payload = json.loads(resp.read().decode("utf-8"))
            finally:
                conn.close()
            self.assertEqual(resp.status, 200)
            self.assertFalse(payload["ok"])
            self.assertEqual(payload["error"]["code"], "MCP_UNAVAILABLE")
        finally:
            srv.shutdown()
            srv.server_close()


if __name__ == "__main__":
    unittest.main()
