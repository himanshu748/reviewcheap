"""Tests for the MCP endpoint (/mcp).

Covers the JSON-RPC 2.0 surface exposed by mcp_server.handle and the FastAPI
POST /mcp route: protocol negotiation, tool listing, tool calls, and error
handling. No network or LLM calls are made.
"""

import json

import pytest
from fastapi.testclient import TestClient

import mcp_server
from agent import ALLOWED_MODELS
from main import app

client = TestClient(app)


def _result_text(resp):
    """Return the parsed ``text`` field of the first content item."""
    result = resp.json()["result"]
    return json.loads(result["content"][0]["text"])


# --- protocol handshake -----------------------------------------------------


def test_initialize_negotiates_protocol_and_advertises_tools():
    r = client.post(
        "/mcp",
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {"protocolVersion": "2025-03-26"},
        },
    )
    assert r.status_code == 200
    body = r.json()
    assert body["jsonrpc"] == "2.0"
    assert body["id"] == 1
    result = body["result"]
    assert result["protocolVersion"] == "2025-03-26"
    assert result["capabilities"] == {"tools": {}}
    assert result["serverInfo"]["name"] == "reviewcheap"


def test_initialize_falls_back_for_unknown_protocol_version():
    r = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "initialize",
              "params": {"protocolVersion": "1999-01-01"}},
    )
    assert r.status_code == 200
    assert r.json()["result"]["protocolVersion"] == "2025-06-18"


# --- tools/list -------------------------------------------------------------


def test_tools_list_returns_both_tools():
    r = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1,
                                  "method": "tools/list"})
    assert r.status_code == 200
    tools = r.json()["result"]["tools"]
    names = {t["name"] for t in tools}
    assert names == {"review_pr", "list_models"}


# --- tools/call -------------------------------------------------------------


def test_tools_call_list_models_returns_allowed_models():
    r = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1,
                                  "method": "tools/call",
                                  "params": {"name": "list_models",
                                             "arguments": {}}})
    assert r.status_code == 200
    data = _result_text(r)
    assert data["models"] == ALLOWED_MODELS
    assert data["default"] in ALLOWED_MODELS


@pytest.mark.asyncio
async def test_tools_call_review_pr_mocks_network(monkeypatch):
    async def fake_fetch(pr_url, token):
        return {
            "title": "Fix bug",
            "author": "alice",
            "base_branch": "main",
            "head_branch": "fix-bug",
            "commits": 1,
            "changed_files": 1,
            "additions": 10,
            "deletions": 2,
            "signals": {"has_tests": True},
        }

    async def fake_review(pr_data, model=None):
        return {"score": 95, "verdict": "APPROVE", "summary": "Looks good"}

    monkeypatch.setattr(mcp_server, "fetch_pr_data", fake_fetch)
    monkeypatch.setattr(mcp_server, "review_pr", fake_review)

    r = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/call",
              "params": {"name": "review_pr",
                         "arguments": {"pr_url": "https://github.com/a/b/pull/1"}}},
    )
    assert r.status_code == 200
    data = _result_text(r)
    assert data["metadata"]["title"] == "Fix bug"
    assert data["review"]["verdict"] == "APPROVE"
    assert isinstance(data["review"]["duration_ms"], int)


def test_tools_call_unknown_tool_returns_error_text():
    r = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1,
                                  "method": "tools/call",
                                  "params": {"name": "nope",
                                             "arguments": {}}})
    assert r.status_code == 200
    content = r.json()["result"]["content"][0]
    assert r.json()["result"]["isError"] is True
    assert "unknown tool" in content["text"]


# --- invalid params (-32602) ------------------------------------------------


def test_params_array_returns_invalid_params():
    r = client.post("/mcp", json={"jsonrpc": "2.0", "id": 7, "method": "initialize",
                                  "params": []})
    assert r.status_code == 200  # never a 500
    body = r.json()
    assert body["id"] == 7
    assert body["error"]["code"] == -32602
    assert "object" in body["error"]["message"]


def test_params_string_returns_invalid_params():
    r = client.post("/mcp", json={"jsonrpc": "2.0", "id": 7, "method": "initialize",
                                  "params": "oops"})
    assert r.status_code == 200
    body = r.json()
    assert body["id"] == 7
    assert body["error"]["code"] == -32602
    assert "object" in body["error"]["message"]


@pytest.mark.parametrize("params", [[], "oops"])
@pytest.mark.parametrize("method", ["initialize", "ping", "tools/list", "tools/call"])
def test_non_object_params_rejected_for_every_method(method, params):
    r = client.post("/mcp", json={"jsonrpc": "2.0", "id": 3, "method": method,
                                  "params": params})
    assert r.status_code == 200
    body = r.json()
    assert body["id"] == 3
    assert body["error"]["code"] == -32602


def test_tools_call_string_arguments_returns_invalid_params():
    r = client.post("/mcp", json={"jsonrpc": "2.0", "id": 4, "method": "tools/call",
                                  "params": {"name": "review_pr",
                                             "arguments": "bad"}})
    assert r.status_code == 200
    body = r.json()
    assert body["id"] == 4
    assert body["error"]["code"] == -32602
    assert "arguments" in body["error"]["message"]


def test_tools_call_missing_name_returns_invalid_params():
    r = client.post("/mcp", json={"jsonrpc": "2.0", "id": 8, "method": "tools/call",
                                  "params": {"arguments": {}}})
    assert r.status_code == 200
    assert r.json()["error"]["code"] == -32602

    r = client.post("/mcp", json={"jsonrpc": "2.0", "id": 10, "method": "tools/call",
                                  "params": {"name": 123, "arguments": {}}})
    assert r.status_code == 200
    assert r.json()["error"]["code"] == -32602


def test_tools_call_missing_pr_url_returns_invalid_params_without_dispatch(monkeypatch):
    """Missing pr_url is rejected with -32602 before any GitHub or LLM work."""
    calls = {"fetch": 0, "review": 0}

    async def fake_fetch(pr_url, token):
        calls["fetch"] += 1
        raise AssertionError("fetch_pr_data must not be called for invalid arguments")

    async def fake_review(pr_data, model=None):
        calls["review"] += 1
        raise AssertionError("review_pr must not be called for invalid arguments")

    monkeypatch.setattr(mcp_server, "fetch_pr_data", fake_fetch)
    monkeypatch.setattr(mcp_server, "review_pr", fake_review)

    r = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 9, "method": "tools/call",
              "params": {"name": "review_pr", "arguments": {}}},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["id"] == 9
    assert body["error"]["code"] == -32602
    assert "pr_url" in body["error"]["message"]
    assert calls == {"fetch": 0, "review": 0}


# --- errors -----------------------------------------------------------------


def test_invalid_jsonrpc_request_returns_rpc_error_not_500():
    r = client.post("/mcp", json={"unexpected": True})
    assert r.status_code == 200  # never a 500
    body = r.json()
    assert body["error"]["code"] == -32600
    assert "invalid json-rpc" in body["error"]["message"].lower()


def test_unknown_method_returns_method_not_found():
    r = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1,
                                  "method": "bogus"})
    assert r.status_code == 200
    assert r.json()["error"]["code"] == -32601


def test_notification_returns_202():
    r = client.post("/mcp", json={"jsonrpc": "2.0", "method": "ping"})
    assert r.status_code == 202


def test_notification_with_malformed_params_still_returns_202():
    r = client.post("/mcp", json={"jsonrpc": "2.0",
                                  "method": "notifications/initialized",
                                  "params": []})
    assert r.status_code == 202
    assert r.text == ""


def test_missing_or_non_string_method_returns_invalid_request():
    r = client.post("/mcp", json={"jsonrpc": "2.0", "id": 5})
    assert r.status_code == 200
    body = r.json()
    assert body["error"]["code"] == -32600
    assert body["id"] == 5

    r = client.post("/mcp", json={"jsonrpc": "2.0", "id": 6, "method": 123})
    assert r.status_code == 200
    body = r.json()
    assert body["error"]["code"] == -32600
    assert body["id"] == 6


def test_null_params_and_null_arguments_remain_valid():
    r = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "initialize",
                                  "params": None})
    assert r.status_code == 200
    assert r.json()["result"]["serverInfo"]["name"] == "reviewcheap"

    r = client.post("/mcp", json={"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                                  "params": {"name": "list_models",
                                             "arguments": None}})
    assert r.status_code == 200
    data = _result_text(r)
    assert data["models"] == ALLOWED_MODELS


def test_malformed_json_body_returns_400():
    r = client.post(
        "/mcp",
        data="{not valid json",
        headers={"Content-Type": "application/json"},
    )
    assert r.status_code == 400
