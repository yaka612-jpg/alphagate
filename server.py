#!/usr/bin/env python3
"""AlphaGate HTTP server entrypoint (zero external dependencies, <60 MB RAM)."""

from __future__ import annotations

import os
import threading
import time
from http.server import ThreadingHTTPServer

from alphagate.app import AlphaGateApp, make_handler
from alphagate.config import load_settings
from alphagate.public_tg_bot import start_watchlist_monitor
from alphagate.social_autopost import start_social_autoposter
from alphagate.trending_seo import start_hourly_seo_harvester


def main() -> None:
    settings = load_settings()
    app = AlphaGateApp(settings)
    if os.environ.get("ENABLE_SEO_HARVESTER", "true").lower() != "false":
        start_hourly_seo_harvester(settings, app.store)
    if app.public_tg_bot.enabled and settings.public_base_url.startswith("https://"):
        def _reg_wh() -> None:
            time.sleep(2.0)
            app.public_tg_bot.register_webhook()
        threading.Thread(target=_reg_wh, name="alphagate-tg-webhook-reg", daemon=True).start()
    if app.public_tg_bot.enabled:
        start_watchlist_monitor(app.public_tg_bot, interval_sec=600)
    if app.social_autopost.enabled and settings.social_autopost_enabled:
        start_social_autoposter(app.social_autopost, settings.social_autopost_interval_sec)
    else:
        print("Social autoposter paused (ENABLE_SOCIAL_AUTOPOST=false or not configured)")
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
