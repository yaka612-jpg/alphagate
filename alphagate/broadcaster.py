"""8-Language Telegram Supergroup Topic Broadcaster (0 AI Quota)."""

from __future__ import annotations

import json
import urllib.request
from typing import Any

from .config import Settings
from .i18n import LANG_META, SUPPORTED_LANGS, UI_STRINGS, localize_audit_summary


def render_multilang_alert_pack(
    report: dict[str, Any],
    base_url: str,
) -> dict[str, str]:
    """Render a token risk or whale signal alert into all 8 target Solana languages."""
    symbol = str(report.get("symbol") or "TOKEN")
    mint = str(report.get("mint") or "")
    guard = str(report.get("swap_guard") or "ALLOW")
    score = int(report.get("safety_score") or 0)
    badge = "✅" if guard == "ALLOW" else ("⚠️" if guard == "WARN" else "🚨")
    pack: dict[str, str] = {}

    for lang in SUPPORTED_LANGS:
        ui = UI_STRINGS[lang]
        meta = LANG_META[lang]
        summary = localize_audit_summary(report, lang)
        seo_url = f"{base_url.rstrip('/')}/report/{lang}/{symbol}"
        blink_url = f"{base_url.rstrip('/')}/api/actions/swap?mint={mint}&amount_usd=100&lang={lang}"
        pro_url = f"{base_url.rstrip('/')}/{lang}?api=1"

        lines = [
            f"{meta['flag']} {badge} AlphaGate Alert — {symbol} ({score}/100 | {ui['verdict'].get(guard, guard)})",
            summary,
            f"🔎 Report: {seo_url}",
        ]
        if guard != "BLOCK" and mint:
            lines.append(f"⚡ {ui['tg_cta_swap']}: {blink_url}")
        lines.append(f"🔑 {ui['tg_cta_pro']}: {pro_url}")
        pack[lang] = "\n".join(lines)
    return pack


def broadcast_to_telegram_topics(
    settings: Settings,
    alert_pack: dict[str, str],
) -> dict[str, Any]:
    """Send localized alerts to each language's Telegram Supergroup topic thread_id."""
    if not settings.telegram_bot_token or not settings.telegram_chat_id:
        return {"sent": 0, "mode": "dry_run", "reason": "TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID not configured."}

    sent = 0
    errors: list[str] = []
    api_url = f"https://api.telegram.org/bot{settings.telegram_bot_token}/sendMessage"
    for lang, text in alert_pack.items():
        thread_id = settings.telegram_topic_map.get(lang)
        body: dict[str, Any] = {
            "chat_id": settings.telegram_chat_id,
            "text": text,
            "disable_web_page_preview": True,
        }
        if thread_id:
            body["message_thread_id"] = int(thread_id)
        req = urllib.request.Request(
            api_url,
            data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=8) as resp:
                if resp.status == 200:
                    sent += 1
        except Exception as exc:
            errors.append(f"{lang}: {exc}")

    return {"sent": sent, "mode": "live", "errors": errors}
