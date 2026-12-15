"""Ban-Safe Hourly X (Twitter) API v2 Free Tier & Public TG Channel Auto-Poster (0 External Deps).

Posts ORIGINAL timeline safety alerts only (never automated unsolicited @replies).
Default interval: every 2 hours (~360 posts/mo), staying safely within X Free Tier's 500 posts/mo cap.
Includes $SYMBOL cashtag + full Contract Address (CA) so traders searching X find the live report.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import ssl
import threading
import time
import urllib.parse
import urllib.request
from typing import Any, Callable

from .config import Settings
from .engines import AlphaGateEngines
from .public_tg_bot import PublicTelegramCheckBot, _fmt_usd, format_tg_report_card
from .store import AlphaGateStore

X_TWEETS_URL = "https://api.x.com/2/tweets"


def _ssl_context() -> ssl.SSLContext:
    for candidate in ("/etc/ssl/cert.pem", "/etc/ssl/certs/ca-certificates.crt"):
        if os.path.exists(candidate):
            return ssl.create_default_context(cafile=candidate)
    return ssl.create_default_context()


def _pct(val: str) -> str:
    return urllib.parse.quote(str(val), safe="~-._")


def build_oauth1_auth_header(
    method: str,
    url: str,
    consumer_key: str,
    consumer_secret: str,
    token: str,
    token_secret: str,
    timestamp: str | None = None,
    nonce: str | None = None,
) -> str:
    """Build RFC 5849 OAuth 1.0a HMAC-SHA1 Authorization header for X API v2 JSON POST."""
    oauth_params = {
        "oauth_consumer_key": consumer_key.strip(),
        "oauth_nonce": nonce or secrets.token_hex(16),
        "oauth_signature_method": "HMAC-SHA1",
        "oauth_timestamp": timestamp or str(int(time.time())),
        "oauth_token": token.strip(),
        "oauth_version": "1.0",
    }
    param_str = "&".join(f"{_pct(k)}={_pct(v)}" for k, v in sorted(oauth_params.items()))
    base_str = f"{method.upper()}&{_pct(url)}&{_pct(param_str)}"
    signing_key = f"{_pct(consumer_secret.strip())}&{_pct(token_secret.strip())}"
    digest = hmac.new(signing_key.encode("utf-8"), base_str.encode("utf-8"), hashlib.sha1).digest()
    oauth_params["oauth_signature"] = base64.b64encode(digest).decode("ascii")
    header_parts = ", ".join(f'{_pct(k)}="{_pct(v)}"' for k, v in sorted(oauth_params.items()))
    return f"OAuth {header_parts}"


def format_x_spotlight_post(rep: dict[str, Any], base_url: str) -> str:
    """Format a <275 char high-search-intent X post with $SYMBOL cashtag + full CA."""
    guard = str(rep.get("swap_guard") or "WARN")
    emoji = "🟢" if guard == "ALLOW" else ("⚠️" if guard == "WARN" else "🚨")
    sym = str(rep.get("symbol") or "TOKEN").strip()
    mint = str(rep.get("mint") or "").strip()
    score = int(rep.get("safety_score") or 0)
    mint_ok = "✅" if not rep.get("mint_authority") else "⚠️"
    freeze_ok = "✅" if not rep.get("freeze_authority") else "⚠️"
    whales = float(rep.get("top10_whales_pct") or 0.0)
    tvl_s = _fmt_usd(rep.get("tvl_usd", 0.0))
    vol_s = _fmt_usd(rep.get("volume_24h_usd", 0.0))
    url = f"{base_url.rstrip('/')}/?token={mint}"
    text = (
        f"{emoji} ${sym} Solana Safety Check: {score}/100 ({guard})\n"
        f"CA: {mint}\n"
        f"Mint:{mint_ok} Freeze:{freeze_ok} | Top10: {whales:.0f}%\n"
        f"TVL: {tvl_s} | 24h Vol: {vol_s}\n"
        f"Free check + Safe Swap 👇\n{url}"
    )
    return text[:278]


class SocialAutoPoster:
    """Posts deduplicated trending Solana token safety alerts to X API v2 and/or Public TG Channel."""

    def __init__(
        self,
        settings: Settings,
        store: AlphaGateStore,
        engines: AlphaGateEngines,
        public_tg_bot: PublicTelegramCheckBot | None = None,
        x_poster_fn: Callable[[str], bool] | None = None,
    ) -> None:
        self.settings = settings
        self.store = store
        self.engines = engines
        self.public_tg_bot = public_tg_bot
        self._x_poster_fn = x_poster_fn
        self._ctx = _ssl_context()

    @property
    def x_enabled(self) -> bool:
        if self._x_poster_fn is not None:
            return True
        s = self.settings
        return bool(s.x_api_key and s.x_api_secret and s.x_access_token and s.x_access_secret)

    @property
    def tg_channel_enabled(self) -> bool:
        return bool(self.settings.public_tg_channel_id and self.public_tg_bot and self.public_tg_bot.enabled)

    @property
    def enabled(self) -> bool:
        return self.x_enabled or self.tg_channel_enabled

    def post_to_x(self, text: str) -> bool:
        if self._x_poster_fn is not None:
            return bool(self._x_poster_fn(text))
        if not self.x_enabled:
            return False
        s = self.settings
        auth_hdr = build_oauth1_auth_header(
            "POST",
            X_TWEETS_URL,
            s.x_api_key,
            s.x_api_secret,
            s.x_access_token,
            s.x_access_secret,
        )
        req = urllib.request.Request(
            X_TWEETS_URL,
            data=json.dumps({"text": text}).encode("utf-8"),
            headers={
                "Authorization": auth_hdr,
                "Content-Type": "application/json",
                "User-Agent": "AlphaGate/1.0",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=10, context=self._ctx) as resp:
                return 200 <= resp.status < 300
        except Exception:
            return False

    def post_next_spotlight(self) -> dict[str, Any]:
        if not self.enabled:
            return {"posted": False, "reason": "disabled"}

        candidates = self.engines.pick_spotlight_tokens(limit=12)
        chosen: dict[str, Any] | None = None
        for item in candidates:
            mint = str(item.get("mint") or "").strip()
            if not mint:
                continue
            if self.store.cache_get(f"autoposted:{mint}"):
                continue
            chosen = item
            break

        if not chosen:
            return {"posted": False, "reason": "all_candidates_recently_posted"}

        mint = str(chosen["mint"])
        rep = self.engines.quick_risk_preview(mint, lang="en")
        self.store.cache_set(f"autoposted:{mint}", True, ttl_sec=86400.0)

        x_ok = False
        tg_ok = False
        x_text = format_x_spotlight_post(rep, self.settings.public_base_url)
        if self.x_enabled:
            x_ok = self.post_to_x(x_text)
        if self.tg_channel_enabled and self.public_tg_bot is not None:
            card_text, markup = format_tg_report_card(rep, lang="en", base_url=self.settings.public_base_url)
            tg_ok = self.public_tg_bot.send_message(self.settings.public_tg_channel_id, card_text, reply_markup=markup)

        return {
            "posted": bool(x_ok or tg_ok),
            "symbol": rep["symbol"],
            "mint": mint,
            "x_ok": x_ok,
            "tg_ok": tg_ok,
            "x_text": x_text,
        }


def start_social_autoposter(poster: SocialAutoPoster, interval_sec: int = 7200) -> threading.Thread:
    """Start lightweight daemon thread posting 1 trending coin alert every interval_sec."""
    sleep_sec = max(1800, int(interval_sec or 7200))

    def _loop() -> None:
        time.sleep(25.0)
        while True:
            try:
                poster.post_next_spotlight()
            except Exception:
                pass
            time.sleep(float(sleep_sec))

    t = threading.Thread(target=_loop, name="alphagate-social-autopost", daemon=True)
    t.start()
    return t
