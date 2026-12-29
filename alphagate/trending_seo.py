"""Hourly Auto-SEO Trending Solana Token Harvester (0 AI Quota, No Telegram Posting)."""

from __future__ import annotations

import json
import os
import re
import ssl
import threading
import time
import urllib.request
from typing import Any

from .config import Settings
from .solana_pay import is_valid_solana_address
from .store import AlphaGateStore

SAFE_SYMBOL_RE = re.compile(r"^[A-Za-z0-9._-]{2,18}$")
SKIP_MINTS = {
    "So11111111111111111111111111111111111111112",
    "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v",
    "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB",
}


def _ssl_context() -> ssl.SSLContext:
    for candidate in ("/etc/ssl/cert.pem", "/etc/ssl/certs/ca-certificates.crt"):
        if os.path.exists(candidate):
            return ssl.create_default_context(cafile=candidate)
    return ssl.create_default_context()


def _safe_float(val: Any, default: float = 0.0) -> float:
    try:
        if val is None or val == "":
            return default
        return float(val)
    except (TypeError, ValueError):
        return default


def _default_fetch_json(url: str) -> Any:
    req = urllib.request.Request(
        url,
        headers={
            "Accept": "application/json",
            "User-Agent": "Mozilla/5.0 (compatible; AlphaGate/1.0)",
        },
    )
    with urllib.request.urlopen(req, timeout=12, context=_ssl_context()) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _harvest_dexscreener_boosts(
    fetch_fn: Any,
    discovered: dict[str, dict[str, Any]],
    errors: list[str],
) -> None:
    """Pull real-time DexScreener boosted & profiled Solana new coins and enrich in <=30-mint batches."""
    boost_urls = (
        "https://api.dexscreener.com/token-boosts/top/v1",
        "https://api.dexscreener.com/token-profiles/latest/v1",
        "https://api.dexscreener.com/token-boosts/latest/v1",
    )
    candidate_mints: list[str] = []
    seen_mints: set[str] = set()
    for b_url in boost_urls:
        try:
            raw = fetch_fn(b_url)
        except Exception as exc:
            errors.append(str(exc))
            continue
        if not isinstance(raw, list):
            continue
        for item in raw:
            if not isinstance(item, dict) or str(item.get("chainId") or "").lower() != "solana":
                continue
            mint = str(item.get("tokenAddress") or "").strip()
            if not mint or mint in seen_mints or mint in SKIP_MINTS or not is_valid_solana_address(mint):
                continue
            seen_mints.add(mint)
            candidate_mints.append(mint)
            if len(candidate_mints) >= 60:
                break
        if len(candidate_mints) >= 60:
            break

    if not candidate_mints:
        return

    pairs: list[dict[str, Any]] = []
    for idx in range(0, len(candidate_mints), 30):
        chunk = candidate_mints[idx : idx + 30]
        try:
            batch = fetch_fn(f"https://api.dexscreener.com/tokens/v1/solana/{','.join(chunk)}")
        except Exception as exc:
            errors.append(str(exc))
            continue
        if isinstance(batch, list):
            pairs.extend(p for p in batch if isinstance(p, dict))
    if not pairs:
        return

    for pair in pairs:
        if not isinstance(pair, dict) or str(pair.get("chainId") or "").lower() != "solana":
            continue
        base_tok = pair.get("baseToken") or {}
        mint = str(base_tok.get("address") or "").strip()
        if not mint or mint in SKIP_MINTS or not is_valid_solana_address(mint):
            continue
        tvl = _safe_float((pair.get("liquidity") or {}).get("usd"))
        if tvl < 3000.0:
            continue
        vol24 = _safe_float((pair.get("volume") or {}).get("h24"))
        price = _safe_float(pair.get("priceUsd"))
        raw_sym = str(base_tok.get("symbol") or "").strip()
        clean_sym = re.sub(r"[^A-Za-z0-9._-]", "", raw_sym)[:18]
        if not SAFE_SYMBOL_RE.match(clean_sym):
            clean_sym = mint[:8]
        name = str(base_tok.get("name") or clean_sym).strip()
        prev = discovered.get(mint)
        if prev is None or tvl > prev["tvl_usd"]:
            discovered[mint] = {
                "mint": mint,
                "symbol": clean_sym,
                "name": name,
                "price_usd": price,
                "tvl_usd": round(tvl, 2),
                "volume_24h_usd": round(vol24, 2),
            }


def harvest_trending_solana_tokens(
    settings: Settings,
    store: AlphaGateStore,
    fetcher: Any = None,
) -> dict[str, Any]:
    """Fetch trending & new Solana pools from GeckoTerminal and store high-intent SEO tokens."""
    fetch_fn = fetcher or _default_fetch_json
    endpoints = (
        "https://api.geckoterminal.com/api/v2/networks/solana/trending_pools?include=base_token",
        "https://api.geckoterminal.com/api/v2/networks/solana/new_pools?include=base_token",
    )

    discovered: dict[str, dict[str, Any]] = {}
    errors: list[str] = []

    for url in endpoints:
        try:
            raw = fetch_fn(url)
        except Exception as exc:
            errors.append(str(exc))
            continue

        token_meta: dict[str, dict[str, Any]] = {}
        for inc in raw.get("included") or []:
            if inc.get("type") == "token":
                token_meta[str(inc.get("id") or "")] = inc.get("attributes") or {}

        for pool in raw.get("data") or []:
            attrs = pool.get("attributes") or {}
            tvl = _safe_float(attrs.get("reserve_in_usd"))
            if tvl < 3000.0:
                continue
            rel = ((pool.get("relationships") or {}).get("base_token") or {}).get("data") or {}
            tid = str(rel.get("id") or "")
            mint = tid.split("_", 1)[1] if tid.startswith("solana_") else tid
            if not is_valid_solana_address(mint) or mint in SKIP_MINTS:
                continue

            t_attr = token_meta.get(tid) or {}
            raw_sym = str(t_attr.get("symbol") or "").strip()
            if not raw_sym:
                pool_name = str(attrs.get("name") or "")
                raw_sym = pool_name.split("/")[0].strip() if "/" in pool_name else mint[:6]
            clean_sym = re.sub(r"[^A-Za-z0-9._-]", "", raw_sym)[:18]
            if not SAFE_SYMBOL_RE.match(clean_sym):
                clean_sym = mint[:8]

            vol24 = _safe_float((attrs.get("volume_usd") or {}).get("h24"))
            price = _safe_float(attrs.get("base_token_price_usd"), _safe_float(t_attr.get("price_usd")))
            name = str(t_attr.get("name") or clean_sym).strip()

            prev = discovered.get(mint)
            if prev is None or tvl > prev["tvl_usd"]:
                discovered[mint] = {
                    "mint": mint,
                    "symbol": clean_sym,
                    "name": name,
                    "price_usd": price,
                    "tvl_usd": round(tvl, 2),
                    "volume_24h_usd": round(vol24, 2),
                }

    _harvest_dexscreener_boosts(fetch_fn, discovered, errors)
    upserted = store.upsert_discovered_tokens(list(discovered.values()))
    if hasattr(store, "prune_expired"):
        try:
            store.prune_expired()
        except Exception:
            pass
    if fetcher is None and settings.public_base_url.startswith("https://"):
        try:
            from .growth_jobs import submit_indexnow_batch

            submit_indexnow_batch(settings, store)
        except Exception:
            pass
    total_stored = len(store.list_discovered_tokens(limit=350))
    return {
        "harvested": upserted,
        "total_discovered_tokens": total_stored,
        "errors": errors,
    }


def start_hourly_seo_harvester(settings: Settings, store: AlphaGateStore) -> threading.Thread:
    """Start lightweight background daemon harvesting trending Solana tokens once per hour."""

    def _loop() -> None:
        time.sleep(3.0)
        while True:
            try:
                harvest_trending_solana_tokens(settings, store)
            except Exception:
                pass
            time.sleep(3600.0)

    t = threading.Thread(target=_loop, name="alphagate-seo-harvester", daemon=True)
    t.start()
    return t
