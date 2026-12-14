#!/usr/bin/env python3
"""Standard MCP stdio JSON-RPC 2.0 entrypoint for Claude Desktop / Cursor / Antigravity."""

from __future__ import annotations

import json
import os
import sys

from alphagate.app import AlphaGateApp
from alphagate.config import load_settings
from alphagate.mcp_server import handle_mcp_jsonrpc


def main() -> None:
    settings = load_settings()
    app = AlphaGateApp(settings)
    env_headers: dict[str, str] = {}
    if os.environ.get("ALPHAGATE_API_KEY"):
        env_headers["X-API-Key"] = os.environ["ALPHAGATE_API_KEY"].strip()

    for line in sys.stdin:
        raw = line.strip()
        if not raw:
            continue
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            continue
        resp = handle_mcp_jsonrpc(
            app.settings, app.store, app.engines, app.polyquant, app.rpc, payload, headers=env_headers
        )
        sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    main()
