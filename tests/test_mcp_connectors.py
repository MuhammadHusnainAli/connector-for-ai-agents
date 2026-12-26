"""Every connector that fronts an MCP server exposes that server's tools."""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest
import respx

from connector_manager import AsyncConnectorManager, Connection, ConnectorManager
from connector_manager.http import HttpResponse
from connector_manager.registry import CONNECTORS_DIR, ICONS_DIR


def _mcp_connector_ids() -> list[str]:
    ids = []
    for path in sorted(CONNECTORS_DIR.glob("*.json")):
        for key, entry in json.loads(path.read_text(encoding="utf-8")).items():
            if "mcp" in (entry.get("categories") or []):
                ids.append(key)
    return ids


MCP_IDS = _mcp_connector_ids()


@pytest.fixture(scope="module")
def manager() -> ConnectorManager:
    with ConnectorManager() as m:
        yield m


@pytest.mark.parametrize("connector_id", MCP_IDS)
def test_mcp_connector_lists_and_calls_server_tools(manager: ConnectorManager, connector_id: str) -> None:
    if manager.tools.has(connector_id):
        pytest.skip("has its own authored pack")
    names = {tool.name for tool in manager.list_tools(connector_id)}
    assert {"list_server_tools", "call_server_tool"} <= names


@pytest.mark.parametrize("connector_id", MCP_IDS)
def test_mcp_connector_has_an_icon(connector_id: str) -> None:
    assert (ICONS_DIR / f"{connector_id}.svg").is_file()


@pytest.mark.parametrize(
    ("connector_id", "credentials", "config", "url"),
    [
        # The base url is the whole endpoint.
        ("meta-ads-mcp", {"access_token": "t"}, {}, "https://mcp.facebook.com/ads"),
        ("upwork-mcp", {"access_token": "t"}, {}, "https://mcp.upwork.com/mcp"),
        ("apollo-io-mcp", {"access_token": "t"}, {}, "https://mcp.apollo.io/mcp"),
        # Not an MCP_* auth mode: ordinary Google OAuth, and an API key.
        ("gmail-mcp", {"access_token": "t"}, {}, "https://gmailmcp.googleapis.com/mcp/v1"),
        ("firecrawl-mcp", {"apiKey": "t"}, {}, "https://mcp.firecrawl.dev/v2/mcp"),
        # One host per region, chosen by the connection.
        ("datadog-mcp", {"access_token": "t"}, {"mcpHost": "mcp.datadoghq.eu"}, "https://mcp.datadoghq.eu/v1/mcp"),
        # The base url is the origin and proxy.mcp_path finishes it.
        ("notion-mcp", {"access_token": "t"}, {}, "https://mcp.notion.com/mcp"),
        ("linear-mcp", {"access_token": "t"}, {}, "https://mcp.linear.app/mcp"),
        ("render-mcp", {"apiKey": "t"}, {}, "https://mcp.render.com/mcp"),
        ("robinhood-mcp", {"access_token": "t"}, {}, "https://agent.robinhood.com/mcp/trading"),
        # The customer's own host, and a path built from several fields.
        ("okta-mcp", {"access_token": "t"}, {"subdomain": "acme"}, "https://acme.okta.com/mcp"),
        (
            "snowflake-mcp",
            {"access_token": "t"},
            {"account_url": "org-acc.snowflakecomputing.com", "database": "DB", "schema": "PUBLIC", "server_name": "S"},
            "https://org-acc.snowflakecomputing.com/api/v2/databases/DB/schemas/PUBLIC/mcp-servers/S",
        ),
        (
            "databricks-genie-mcp",
            {"access_token": "t"},
            {"workspace_hostname": "dbc-1.cloud.databricks.com", "genie_agent_id": "g1"},
            "https://dbc-1.cloud.databricks.com/api/2.0/mcp/genie/g1",
        ),
        ("tapclicks-mcp", {"access_token": "t"}, {"subdomain": "acme"}, "https://acme.tapclicks.com/server/api/mcp"),
        ("recruitcrm-mcp", {"access_token": "t"}, {}, "https://agent.recruitcrm.io/mcp"),
        ("stack-overflow-mcp", {"access_token": "t"}, {}, "https://mcp.stackoverflow.com"),
        # Two servers on one host, told apart by path.
        ("pabbly-connect-mcp", {"access_token": "t"}, {}, "https://connect.pabbly.com/backend/mcp"),
        (
            "pabbly-connect-integration-builder-mcp",
            {"access_token": "t"},
            {},
            "https://connect.pabbly.com/backend/mcp/integration-builder",
        ),
        ("bocha-mcp", {"apiKey": "t"}, {}, "https://mcp.bochaai.com/mcp"),
        ("resemble-ai-mcp", {"apiKey": "t"}, {}, "https://mcp.resemble.ai/mcp"),
    ],
)
def test_tools_list_reaches_the_server_endpoint(
    manager: ConnectorManager, connector_id: str, credentials: dict, config: dict, url: str
) -> None:
    connection = Connection(
        connection_id="test",
        connector_id=connector_id,
        auth_mode=manager.get_auth_schema(connector_id).auth_mode,
        credentials=credentials,
        connection_config=config,
    )
    with respx.mock:
        route = respx.post(url).mock(return_value=httpx.Response(200, json={"result": {"tools": []}}))
        manager.call_tool(connection, "list_server_tools", {})
    request = route.calls.last.request
    assert json.loads(request.content)["method"] == "tools/list"
    assert request.headers["authorization"] == "Bearer t"


def _event_stream(*messages: str) -> HttpResponse:
    text = "".join(f"event: message\r\ndata: {m}\r\n\r\n" for m in messages)
    return HttpResponse(status=200, headers={"content-type": "text/event-stream"}, text=text, url="https://x.test")


def test_an_event_stream_answer_is_parsed() -> None:
    """Servers may answer tools/list as an event stream, notifications first."""
    response = _event_stream(
        '{"jsonrpc":"2.0","method":"notifications/progress","params":{}}',
        '{"jsonrpc":"2.0","id":1,"result":{"tools":[{"name":"search"}]}}',
    )
    assert response.body()["result"]["tools"][0]["name"] == "search"


def test_other_event_streams_stay_text() -> None:
    response = _event_stream('{"delta":"hello"}')
    assert response.json() is None
    assert response.body() == response.text


@pytest.mark.parametrize(
    ("connector_id", "header", "config"),
    [
        ("rentcast-mcp", "x-api-key", {}),
        ("browser-use-mcp", "x-browser-use-api-key", {}),
        # The key itself, with no "Bearer".
        ("freshservice-mcp", "authorization", {"subdomain": "acme"}),
    ],
)
def test_an_api_key_goes_in_the_header_the_vendor_documents(
    manager: ConnectorManager, connector_id: str, header: str, config: dict
) -> None:
    connection = Connection(
        "test", connector_id, manager.get_auth_schema(connector_id).auth_mode, {"apiKey": "k"}, config
    )
    request = manager.prepare_tool_request(connection, "list_server_tools", {})
    assert request.headers[header] == "k"


def _open_connection(manager: ConnectorManager) -> Connection:
    return Connection("test", "astro-mcp", manager.get_auth_schema("astro-mcp").auth_mode, {}, {})


def _stateful_server(request: httpx.Request) -> httpx.Response:
    """Refuses everything until a session is open, as the specification allows."""
    method = json.loads(request.content)["method"]
    if method == "initialize":
        return httpx.Response(
            200, headers={"Mcp-Session-Id": "s1"}, json={"jsonrpc": "2.0", "id": 1, "result": {"protocolVersion": "2025-03-26"}}
        )
    if request.headers.get("mcp-session-id") != "s1":
        return httpx.Response(400, text="Bad Request: Missing session ID")
    if method == "notifications/initialized":
        return httpx.Response(202)
    return httpx.Response(200, json={"jsonrpc": "2.0", "id": 1, "result": {"tools": [{"name": "search"}]}})


def _methods(router: respx.MockRouter) -> list[str]:
    return [json.loads(c.request.content)["method"] for c in router.calls]


SESSION_CALLS = ["tools/list", "initialize", "notifications/initialized", "tools/list"]


def test_a_session_is_opened_when_the_server_requires_one(manager: ConnectorManager) -> None:
    with respx.mock as router:
        router.post(url__regex=".*").mock(side_effect=_stateful_server)
        result = manager.call_tool(_open_connection(manager), "list_server_tools", {})
        assert _methods(router) == SESSION_CALLS
        assert router.calls.last.request.headers["mcp-protocol-version"] == "2025-03-26"
    assert result.ok and result.data["result"]["tools"][0]["name"] == "search"


def test_a_session_is_opened_by_the_async_manager(manager: ConnectorManager) -> None:
    async def call():
        async with AsyncConnectorManager() as m:
            return await m.call_tool(_open_connection(manager), "list_server_tools", {})

    with respx.mock as router:
        router.post(url__regex=".*").mock(side_effect=_stateful_server)
        result = asyncio.run(call())
        assert _methods(router) == SESSION_CALLS
    assert result.ok


@pytest.mark.parametrize(
    ("status", "text"), [(200, '{"jsonrpc":"2.0","id":1,"result":{}}'), (400, "bad cursor"), (401, "session expired")]
)
def test_no_session_is_opened_otherwise(manager: ConnectorManager, status: int, text: str) -> None:
    with respx.mock as router:
        router.post(url__regex=".*").mock(return_value=httpx.Response(status, text=text))
        result = manager.call_tool(_open_connection(manager), "list_server_tools", {})
        assert _methods(router) == ["tools/list"]
    assert result.status == status
