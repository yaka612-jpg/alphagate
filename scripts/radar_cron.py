#!/usr/bin/env python3
"""Pipeline D: Lightweight Standalone Solana Hot-Coin Risk Radar Cron Bot (0 External Deps).

Scans trending & boosted new Solana tokens (DexScreener Boosts + AlphaGate /api/seo/trending),
calls AlphaGate's free preview API (/api/free/quick-audit?auto=1) to generate a verified risk
flash report, and posts to X (@AlphaGateSol) and Telegram (@AlphaGateAlerts) with:
  1) 50 bps Jupiter Safe Swap Blink URL (SOL & USDC multi-action)
  2) $0.02 USDC Gasless Deep Dossier URL (?token=<MINT>&unlock=1)

Shares SQLite dedup state (7-day mint / 3-day symbol TTL) with alphagate.service so manual or
--tg-only cron runs never double-post already-published coins.

Examples:
  python3 scripts/radar_cron.py --dry-run
  python3 scripts/radar_cron.py --tg-only
  python3 scripts/radar_cron.py --token <SOLANA_MINT> --x-link-mode reply
"""

from __future__ import annotations

import argparse
import json
import os
import ssl
import sys
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from alphagate.config import Settings, load_settings
from alphagate.engines import AlphaGateEngines
from alphagate.public_tg_bot import PublicTelegramCheckBot
from alphagate.social_autopost import (
    SocialAutoPoster,
    build_radar_monetization_links,
    format_tg_channel_post,
    format_x_radar_links_reply,
    format_x_spotlight_post,
)
from alphagate.solana_pay import is_valid_solana_address
from alphagate.store import AlphaGateStore

SKIP_MINTS = {
    "So11111111111111111111111111111111111111112",
    "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v",
    "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB",
}

JUICY_FLAGS = {
    "copycat_impersonator",
    "shared_funder_cluster",
    "burner_cluster_suspected",
    "permanent_delegate",
    "transfer_fee",
    "whale_concentration_high",
    "mint_authority_active",
    "freeze_authority_active",
}


def _ssl_context() -> ssl.SSLContext:
    for candidate in ("/etc/ssl/cert.pem", "/etc/ssl/certs/ca-certificates.crt"):
        if os.path.exists(candidate):
            return ssl.create_default_context(cafile=candidate)
    return ssl.create_default_context()


def _http_get_json(url: str, timeout: float = 12.0) -> Any:
    req = urllib.request.Request(
        url,
        headers={
            "Accept": "application/json",
            "User-Agent": "Mozilla/5.0 (compatible; AlphaGate-RadarCron/1.0)",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout, context=_ssl_context()) as resp:
        return json.loads(resp.read().decode("utf-8"))


def discover_hot_solana_candidates(api_base: str, max_items: int = 24) -> list[dict[str, Any]]:
    """Collect fresh hot Solana candidate mints from AlphaGate liquid spotlight + DexScreener Boosts."""
    candidates: list[dict[str, Any]] = []
    seen: set[str] = set()

    # 1. AlphaGate /api/seo/trending spotlight & harvested tokens (already filtered for real pool liquidity)
    try:
        trend = _http_get_json(f"{api_base.rstrip('/')}/api/seo/trending", timeout=10.0)
        if isinstance(trend, dict):
            for bucket in (trend.get("spotlight_tokens") or [], trend.get("tokens") or []):
                for item in bucket:
                    if not isinstance(item, dict):
                        continue
                    mint = str(item.get("mint") or "").strip()
                    if not mint or mint in seen or mint in SKIP_MINTS or not is_valid_solana_address(mint):
                        continue
                    seen.add(mint)
                    candidates.append(
                        {
                            "mint": mint,
                            "symbol": str(item.get("symbol") or "").strip(),
                            "is_new_pool": bool(item.get("is_new_pool", True)),
                            "is_boosted": bool(item.get("is_boosted", False)),
                            "source": "alphagate_trending",
                        }
                    )
                    if len(candidates) >= max_items:
                        return candidates
    except Exception:
        pass

    # 2. Live DexScreener Boosted Solana new coins (top first, then latest)
    for boost_url in (
        "https://api.dexscreener.com/token-boosts/top/v1",
        "https://api.dexscreener.com/token-boosts/latest/v1",
    ):
        try:
            raw = _http_get_json(boost_url, timeout=8.0)
        except Exception:
            continue
        if not isinstance(raw, list):
            continue
        for item in raw:
            if not isinstance(item, dict) or str(item.get("chainId") or "").lower() != "solana":
                continue
            mint = str(item.get("tokenAddress") or "").strip()
            if not mint or mint in seen or mint in SKIP_MINTS or not is_valid_solana_address(mint):
                continue
            seen.add(mint)
            candidates.append({"mint": mint, "symbol": "", "is_new_pool": True, "source": "dexscreener_boost"})
            if len(candidates) >= max_items:
                return candidates

    return candidates


def run_radar_once(
    api_base: str | None = None,
    settings: Settings | None = None,
    store: AlphaGateStore | None = None,
    token: str = "",
    lang: str = "en",
    x_link_mode: str | None = None,
    dry_run: bool = False,
    tg_only: bool = False,
    x_only: bool = False,
    force: bool = False,
    max_audit: int = 8,
    min_tvl_usd: float = 5_000.0,
    x_poster_fn: Any = None,
    tg_sender_fn: Any = None,
) -> dict[str, Any]:
    """Execute one lightweight Pipeline D radar scan -> free preview audit -> X/TG publish cycle."""
    cfg = settings or load_settings()
    st = store or AlphaGateStore(cfg.database_path)
    base_api = (api_base or cfg.public_base_url or "https://alphagate402.xyz").rstrip("/")
    public_base = (cfg.public_base_url or base_api).rstrip("/")
    mode = (x_link_mode or getattr(cfg, "x_radar_link_mode", "bio") or "bio").strip().lower()

    if token.strip():
        cand_list = [{"mint": token.strip(), "symbol": token.strip(), "is_new_pool": True, "source": "manual"}]
    else:
        cand_list = discover_hot_solana_candidates(base_api, max_items=18)

    verified_pool: list[tuple[tuple[int, float], dict[str, Any], dict[str, Any]]] = []
    audited = 0
    for item in cand_list:
        mint_q = str(item.get("mint") or "").strip()
        sym_q = str(item.get("symbol") or "").strip().upper()
        if not mint_q:
            continue
        if not force and not token.strip():
            if st.cache_get(f"autoposted:{mint_q}"):
                continue
            if sym_q and st.cache_get(f"autoposted_sym:{sym_q}"):
                continue
        if audited >= max(1, int(max_audit)):
            break
        audited += 1
        try:
            audit_url = (
                f"{base_api}/api/free/quick-audit?"
                f"{urllib.parse.urlencode({'token': mint_q, 'lang': lang, 'auto': '1'})}"
            )
            rep = _http_get_json(audit_url, timeout=15.0)
        except Exception:
            continue
        if not isinstance(rep, dict) or not rep.get("mint"):
            continue
        if not (rep.get("data_quality") or {}).get("fully_verified"):
            continue
        rep_mint = str(rep["mint"]).strip()
        rep_sym = str(rep.get("symbol") or "").strip().upper()
        if not force and not token.strip():
            if st.cache_get(f"autoposted:{rep_mint}") or (rep_sym and st.cache_get(f"autoposted_sym:{rep_sym}")):
                continue
            if float(rep.get("tvl_usd") or 0.0) < min_tvl_usd:
                continue
        vol = float(rep.get("volume_24h_usd") or 0.0)
        flags = set(rep.get("risk_flag_keys") or [])
        has_juicy = bool(flags & JUICY_FLAGS)
        rank_score = vol * (2.5 if (has_juicy and vol >= 10_000.0) else 1.0) + (25_000.0 if has_juicy else 0.0)
        is_fresh = 1 if (item.get("is_new_pool") or item.get("is_boosted")) else 0
        verified_pool.append(((is_fresh, rank_score), item, rep))

    if not verified_pool:
        return {"ok": False, "posted": False, "reason": "no_fully_verified_candidate", "audited": audited}

    verified_pool.sort(key=lambda e: e[0], reverse=True)
    _, chosen_item, rep = verified_pool[0]
    mint = str(rep["mint"]).strip()
    sym = str(rep.get("symbol") or "TOKEN").strip()

    links = build_radar_monetization_links(mint, lang, public_base)
    x_main = format_x_spotlight_post(rep, public_base, include_links=(mode == "inline"))
    x_reply = format_x_radar_links_reply(rep, public_base)
    tg_text, tg_markup = format_tg_channel_post(rep, base_url=public_base)

    result: dict[str, Any] = {
        "ok": True,
        "dry_run": dry_run,
        "posted": False,
        "symbol": sym,
        "mint": mint,
        "safety_score": int(rep.get("safety_score") or 0),
        "swap_guard": str(rep.get("swap_guard") or "WARN"),
        "source": chosen_item.get("source", ""),
        "x_link_mode": mode,
        "blink_action_url": links["blink_action_url"],
        "blink_dial_url": links["blink_dial_url"],
        "dossier_unlock_url": links["dossier_unlock_url"],
        "x_main": x_main,
        "x_reply": x_reply,
        "tg_text": tg_text,
        "tg_markup": tg_markup,
        "x_ok": False,
        "x_reply_ok": False,
        "tg_ok": False,
    }
    if dry_run:
        return result

    engines = AlphaGateEngines(cfg, st)
    tg_bot = PublicTelegramCheckBot(cfg, engines, store=st, sender_fn=tg_sender_fn)
    poster = SocialAutoPoster(cfg, st, engines, public_tg_bot=tg_bot, x_poster_fn=x_poster_fn)

    if not tg_only and poster.x_enabled:
        result["x_ok"] = poster.post_to_x(x_main)
        if result["x_ok"] and mode == "reply":
            parent_tid = str(poster.last_x_info.get("tweet_id") or "").strip() or None
            result["x_reply_ok"] = poster.post_to_x(x_reply, reply_to_tweet_id=parent_tid)

    if not x_only and poster.tg_channel_enabled:
        result["tg_ok"] = tg_bot.send_message(cfg.public_tg_channel_id, tg_text, reply_markup=tg_markup)

    result["posted"] = bool(result["x_ok"] or result["tg_ok"])
    if result["posted"]:
        st.cache_set(f"autoposted:{mint}", True, ttl_sec=604800.0)
        if sym:
            st.cache_set(f"autoposted_sym:{sym.upper()}", True, ttl_sec=259200.0)
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="AlphaGate Pipeline D: Solana Hot-Coin Risk Radar Cron Bot")
    parser.add_argument("--api-base", default="", help="AlphaGate HTTP base URL (default: PUBLIC_BASE_URL from .env)")
    parser.add_argument("--token", default="", help="Target specific Solana mint or symbol immediately")
    parser.add_argument("--lang", default="en", help="Language code for preview audit & links (default: en)")
    parser.add_argument("--x-link-mode", choices=["bio", "reply", "inline"], default=None, help="X link mode (default: bio)")
    parser.add_argument("--dry-run", action="store_true", help="Preview report + Blink & $0.02 Dossier links without posting")
    parser.add_argument("--tg-only", action="store_true", help="Post to Telegram @AlphaGateAlerts only ($0 cost)")
    parser.add_argument("--x-only", action="store_true", help="Post to X @AlphaGateSol only")
    parser.add_argument("--force", action="store_true", help="Ignore 7-day mint / 3-day symbol dedup cache")
    parser.add_argument("--json", action="store_true", help="Output full JSON payload")
    args = parser.parse_args(argv)

    res = run_radar_once(
        api_base=args.api_base or None,
        token=args.token,
        lang=args.lang,
        x_link_mode=args.x_link_mode,
        dry_run=args.dry_run,
        tg_only=args.tg_only,
        x_only=args.x_only,
        force=args.force,
    )
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    elif args.dry_run:
        if not res.get("ok"):
            print(f"[radar-cron] dry_run ok=False reason={res.get('reason')}")
            return 1
        print(f"=== [DRY RUN] ${res['symbol']} ({res['safety_score']}/100 · {res['swap_guard']}) ===")
        print(f"Mint: {res['mint']}")
        print(f"50 bps Safe Swap Blink: {res['blink_dial_url']}")
        print(f"$0.02 Deep Dossier:     {res['dossier_unlock_url']}")
        print("\n--- X Main Tweet ---")
        print(res["x_main"])
        print("\n--- X 1st-Floor Reply (if --x-link-mode=reply) ---")
        print(res["x_reply"])
        print("\n--- Telegram @AlphaGateAlerts Card ---")
        print(res["tg_text"])
    else:
        print(
            f"[radar-cron] posted={res.get('posted')} symbol={res.get('symbol')} "
            f"x_ok={res.get('x_ok')} x_reply_ok={res.get('x_reply_ok')} tg_ok={res.get('tg_ok')} "
            f"reason={res.get('reason', '')}",
            flush=True,
        )
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
