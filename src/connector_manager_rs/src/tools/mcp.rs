//! Sessions for MCP servers that insist on one.
//!
//! Most hosted servers answer `tools/list` and `tools/call` on their own. The
//! stateful ones first want `initialize`, and then the `Mcp-Session-Id` it
//! returned on every request. [`send`] finds out which kind it is talking to by
//! asking: only a server that refuses the bare call costs the extra round trips.

use serde_json::{Value, json};

use crate::error::Result;
use crate::http::{HttpResponse, Request, Transport};

const PROTOCOL_VERSION: &str = "2025-06-18";

fn is_json_rpc(request: &Request) -> bool {
    request.json_body.as_ref().is_some_and(|b| b.get("jsonrpc").is_some())
}

/// Whether the server refused the call for want of a session. The specification
/// asks for a 400 here but not for any wording, so this looks for what servers
/// say. The call was refused, so sending it again is safe.
fn wants_session(response: &HttpResponse) -> bool {
    if !matches!(response.status, 400 | 404 | 409 | 422) {
        return false;
    }
    let text = response.text.to_lowercase();
    text.contains("session") || text.contains("initializ")
}

/// Send `request`, opening an MCP session first if the server requires it.
pub async fn send(transport: &dyn Transport, request: Request) -> Result<HttpResponse> {
    let response = transport.send(request.clone()).await?;
    if !(is_json_rpc(&request) && wants_session(&response)) {
        return Ok(response);
    }

    let mut open = request.clone();
    open.json_body = Some(json!({
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {},
            "clientInfo": {"name": "connector-manager", "version": "1"},
        },
    }));
    let opened = transport.send(open).await?;
    let Some(session) = opened.headers.get("mcp-session-id").filter(|s| opened.ok() && !s.is_empty()) else {
        return Ok(response);
    };
    let version = opened
        .json()
        .and_then(|a| a.pointer("/result/protocolVersion").and_then(Value::as_str).map(str::to_string))
        .unwrap_or_else(|| PROTOCOL_VERSION.to_string());

    let retry = request.header("mcp-session-id", session.as_str()).header("mcp-protocol-version", version);
    let mut ready = retry.clone();
    ready.json_body = Some(json!({"jsonrpc": "2.0", "method": "notifications/initialized"}));
    transport.send(ready).await?;
    transport.send(retry).await
}
