#!/usr/bin/env python3
"""AlphaGate HTTP server entrypoint (zero external dependencies, <60 MB RAM)."""

from __future__ import annotations

from http.server import ThreadingHTTPServer

from alphagate.app import AlphaGateApp, make_handler
from alphagate.config import load_settings


def main() -> None:
    settings = load_settings()
    app = AlphaGateApp(settings)
    httpd = ThreadingHTTPServer((settings.host, settings.port), make_handler(app))
    print(f"AlphaGate listening on http://{settings.host}:{settings.port}")
    print(f"Cluster: {settings.solana_cluster} | Live wallet configured: {settings.live_wallet_configured}")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()


if __name__ == "__main__":
    main()
