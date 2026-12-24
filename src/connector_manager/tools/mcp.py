"""Sessions for MCP servers that insist on one.

Most hosted servers answer ``tools/list`` and ``tools/call`` on their own. The
stateful ones first want ``initialize``, and then the ``Mcp-Session-Id`` it
returned on every request. :func:`mcp_flow` finds out which kind it is talking
to by asking: only a server that refuses the bare call costs the extra round
trips.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from ..flows import Flow
from ..http import HttpResponse, Request

PROTOCOL_VERSION = "2025-06-18"

_INITIALIZE = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": PROTOCOL_VERSION,
        "capabilities": {},
        "clientInfo": {"name": "connector-manager", "version": "1"},
    },
}
_INITIALIZED = {"jsonrpc": "2.0", "method": "notifications/initialized"}


def _is_json_rpc(request: Request) -> bool:
    return isinstance(request.json_body, dict) and "jsonrpc" in request.json_body


def _wants_session(response: HttpResponse) -> bool:
    """Whether the server refused the call for want of a session.

    The specification asks for a 400 here but not for any wording, so this looks
    for what servers say. The call was refused, so sending it again is safe.
    """
    if response.status not in (400, 404, 409, 422):
        return False
    text = response.text.lower()
    return "session" in text or "initializ" in text


def mcp_flow(request: Request) -> Flow[HttpResponse]:
    """Send ``request``, opening an MCP session first if the server requires it."""
    response = yield request
    if not (_is_json_rpc(request) and _wants_session(response)):
        return response

    def with_body(body: Any, headers: dict[str, str]) -> Request:
        return replace(request, json_body=body, headers={**request.headers, **headers})

    opened = yield with_body(_INITIALIZE, {})
    session = opened.headers.get("mcp-session-id")
    if not (opened.ok and session):
        return response
    answer = opened.json()
    result = answer.get("result") if isinstance(answer, dict) else None
    version = result.get("protocolVersion") if isinstance(result, dict) else None
    headers = {"mcp-session-id": session, "mcp-protocol-version": str(version or PROTOCOL_VERSION)}
    yield with_body(_INITIALIZED, headers)
    return (yield with_body(request.json_body, headers))
