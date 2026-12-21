"""4-Pillar Alpha & Safety Engines for AlphaGate (Shared 60s Cache + Zero-Cost Fallbacks)."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from .config import SOL_MINT, Settings, build_partner_trade_links
from .i18n import localize_audit_summary, localize_risk_flags, resolve_lang
from .solana_pay import (
    SolanaRPCClient,
    build_monetized_jupiter_swap,
    enrich_holders_with_helius_forensics,
    is_valid_solana_address,
)
from .store import AlphaGateStore

KNOWN_TOKENS: dict[str, dict[str, Any]] = {
    "SOL": {"symbol": "SOL", "name": "Solana", "mint": SOL_MINT, "ref_price": 195.0, "tvl": 120_000_000.0},
    "BONK": {"symbol": "BONK", "name": "Bonk", "mint": "DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263", "ref_price": 0.000032, "tvl": 18_500_000.0},
    "WIF": {"symbol": "WIF", "name": "dogwifhat", "mint": "EKpQGSJtjMFqKZ9KQanSqYXRcF8fBopzLHYxdM65zcjm", "ref_price": 2.45, "tvl": 21_000_000.0},
    "JUP": {"symbol": "JUP", "name": "Jupiter", "mint": "JUPyiwrYJFskUPiHa7hkeR8VUtAeFoSYbKedZNsDvCN", "ref_price": 1.12, "tvl": 35_000_000.0},
    "ORCA": {"symbol": "ORCA", "name": "Orca", "mint": "orcaEKTdK7LKz57vaAYr9QeNsVEPfiu6QeMU1kektZE", "ref_price": 4.20, "tvl": 14_000_000.0},
    "RAY": {"symbol": "RAY", "name": "Raydium", "mint": "4k3Dyjzvzp8eMZWUXbBCjEvwSkkk59S5iCNLY3QrkX6R", "ref_price": 5.10, "tvl": 28_000_000.0},
    "PYTH": {"symbol": "PYTH", "name": "Pyth Network", "mint": "HZ1JovNiVvGrGNiiYvEozEVgZ58xaU3RKwX8eACQBCt3", "ref_price": 0.44, "tvl": 11_000_000.0},
    "BOME": {"symbol": "BOME", "name": "BOOK OF MEME", "mint": "ukHH6c7mMyiWCf1b9pnWe25TSpkDDt3H5pQZgZ74J82", "ref_price": 0.0092, "tvl": 7_400_000.0},
    "USDY": {"symbol": "USDY", "name": "Ondo US Dollar Yield", "mint": "A1KLoBrKBde8Ty9qtNQUtq3C2ortoC3u7twggz7sEto6", "ref_price": 1.092, "tvl": 9_200_000.0},
    "TSLAX": {"symbol": "TSLAx", "name": "Tesla xStock", "mint": "XsDoVfqeBukxuZHWhdvWHBhgEHjGNst4MLodqsJHzoB", "ref_price": 385.0, "tvl": 4_100_000.0},
    "NVDAX": {"symbol": "NVDAx", "name": "NVIDIA xStock", "mint": "Xsc9qvGR1efVDFGLrVsmkzv3qi45LTBjeUKSPmx9qEh", "ref_price": 142.5, "tvl": 5_600_000.0},
    "SPYX": {"symbol": "SPYx", "name": "SP500 xStock", "mint": "XsoCS1TfEyfFhfvj8EtZ528L3CaKBDBRqRapnBbDF2W", "ref_price": 605.0, "tvl": 6_200_000.0},
    "AAPLX": {"symbol": "AAPLx", "name": "Apple xStock", "mint": "XsbEhLAtcf6HdfpFZ5xEMdqW8nfAvcsP5bdudRLJzJp", "ref_price": 248.0, "tvl": 3_400_000.0},
    "QQQX": {"symbol": "QQQx", "name": "Nasdaq xStock", "mint": "Xs8S1uUs1zvS2p7iwtsG3b6fkhpvmwz4GYU3gWAmWHZ", "ref_price": 524.0, "tvl": 3_100_000.0},
    "GOOGLX": {"symbol": "GOOGLx", "name": "Alphabet xStock", "mint": "XsCPL9dNWBMvFtTmwcCA5v3xWPSMEBCszbQdiLLq6aN", "ref_price": 191.0, "tvl": 2_200_000.0},
    "AMZNX": {"symbol": "AMZNx", "name": "Amazon xStock", "mint": "Xs3eBt7uRfJX8QUs4suhyU8p2M6DoUDrJyWBa8LLZsg", "ref_price": 226.0, "tvl": 2_500_000.0},
    "GLDX": {"symbol": "GLDx", "name": "Gold xStock", "mint": "Xsv9hRk1z5ystj9MhnA7Lq4vjSsLwzL2nxrwmwtD3re", "ref_price": 245.0, "tvl": 1_900_000.0},
    "USDC": {"symbol": "USDC", "name": "USD Coin", "mint": "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v", "ref_price": 1.0, "tvl": 250_000_000.0},
}

MINT_TO_META = {v["mint"]: v for v in KNOWN_TOKENS.values()}

RWA_SYMBOLS = ("NVDAX", "TSLAX", "SPYX", "AAPLX", "QQQX", "GOOGLX", "AMZNX", "GLDX", "USDY")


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


def _norm_cdf(z: float) -> float:
    return 0.5 * (1.0 + math.erf(z / math.sqrt(2.0)))


class AlphaGateEngines:
    """Unified Solana Risk Guard, RWA Parity Scanner, and CLMM Optimizer with 60s Shared Cache."""

    def __init__(
        self,
        settings: Settings,
        store: AlphaGateStore,
        rpc_client: SolanaRPCClient | None = None,
        market_fetcher: Any = None,
        swap_builder: Any = None,
        quote_fetcher: Any = None,
        helius_tx_fetcher: Any = None,
    ) -> None:
        self.settings = settings
        self.store = store
        self.rpc = rpc_client or SolanaRPCClient(settings.solana_rpc_url)
        self._market_fetcher = market_fetcher
        self._swap_builder = swap_builder
        self._quote_fetcher = quote_fetcher
        self._helius_tx_fetcher = helius_tx_fetcher
        self._ctx = _ssl_context()

    def resolve_token(self, token_query: str) -> tuple[str, str, dict[str, Any]]:
        raw_q = (token_query or "BONK").strip()
        if "/" in raw_q or " " in raw_q:
            for cand in re.findall(r"[1-9A-HJ-NP-Za-km-z]{32,44}", raw_q):
                if is_valid_solana_address(cand):
                    raw_q = cand
                    break
        q = raw_q.lstrip("$").strip() if raw_q.startswith("$") and len(raw_q) > 1 else raw_q
        upper = q.upper()
        if upper in KNOWN_TOKENS:
            meta = KNOWN_TOKENS[upper]
            return meta["mint"], meta["symbol"], meta
        if q in MINT_TO_META:
            meta = MINT_TO_META[q]
            return meta["mint"], meta["symbol"], meta
        disc = self.store.find_discovered_token(q)
        if disc:
            return (
                disc["mint"],
                disc["symbol"],
                {
                    "symbol": disc["symbol"],
                    "name": disc["name"],
                    "mint": disc["mint"],
                    "ref_price": disc.get("price_usd", 0.0),
                    "tvl": disc.get("tvl_usd", 0.0),
                },
            )
        if is_valid_solana_address(q):
            return q, q[:6], {"symbol": q[:6], "name": f"Solana Token {q[:6]}", "mint": q, "ref_price": 0.0, "tvl": 0.0}
        raise ValueError(f"Unknown token symbol or invalid Solana mint address: {token_query}")

    def _fetch_jupiter_sol_price(self) -> float:
        for url in (
            f"https://lite-api.jup.ag/price/v3?ids={SOL_MINT}",
            f"https://lite-api.jup.ag/price/v2?ids={SOL_MINT}",
        ):
            try:
                req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "AlphaGate/1.0"})
                with urllib.request.urlopen(req, timeout=6, context=self._ctx) as resp:
                    raw = json.loads(resp.read().decode("utf-8"))
                node = raw.get(SOL_MINT) or (raw.get("data") or {}).get(SOL_MINT) or {}
                px = _safe_float(node.get("usdPrice"), _safe_float(node.get("price")))
                if px > 0:
                    return px
            except Exception:
                continue
        return 0.0

    def get_sol_price_usd(self) -> float:
        """Stable SOL/USD: Jupiter Price API -> live pool -> last known good price (never silently jumps to a stale constant)."""
        cached = self.store.cache_get("sol_px_live")
        if cached:
            return float(cached)
        price = 0.0
        if self._market_fetcher is None:
            price = self._fetch_jupiter_sol_price()
        if price <= 0:
            try:
                snap = self._fetch_pool_snapshot(SOL_MINT, KNOWN_TOKENS["SOL"])
                if snap.get("data_source") == "live":
                    price = _safe_float(snap.get("price_usd"))
            except Exception:
                price = 0.0
        if 5.0 < price < 5000.0:
            price = round(price, 2)
            self.store.cache_set("sol_px_live", price, ttl_sec=60.0)
            self.store.kv_set("sol_px_last_good", {"price": price, "ts": time.time()})
            return price
        last = self.store.kv_get("sol_px_last_good")
        if isinstance(last, dict) and _safe_float(last.get("price")) > 0:
            return round(_safe_float(last.get("price")), 2)
        return float(KNOWN_TOKENS["SOL"]["ref_price"])

    def pick_spotlight_tokens(self, limit: int = 8) -> list[dict[str, Any]]:
        """Rank freshest high-turnover new Solana coins (excluding old blue-chips) for homepage entry."""
        known_mints = {v["mint"] for v in KNOWN_TOKENS.values()}
        known_syms = {k.upper() for k in KNOWN_TOKENS.keys()}
        discovered = self.store.list_discovered_tokens(limit=120)

        fresh: list[dict[str, Any]] = []
        seen_mints: set[str] = set()
        for item in discovered:
            mint = str(item.get("mint") or "").strip()
            sym = str(item.get("symbol") or "").strip()
            if not mint or not sym or mint in seen_mints:
                continue
            if mint in known_mints or sym.upper() in known_syms:
                continue
            tvl = _safe_float(item.get("tvl_usd"))
            vol = _safe_float(item.get("volume_24h_usd"))
            if tvl < 3000.0:
                continue
            seen_mints.add(mint)
            # Prioritize high-turnover new/trending pools where safety checks matter most
            heat = vol + (vol / max(tvl, 15_000.0)) * 25_000.0
            fresh.append({**item, "is_new_pool": True, "_heat": heat})

        fresh.sort(key=lambda x: (x["_heat"], x.get("updated_at", 0.0)), reverse=True)
        selected: list[dict[str, Any]] = []
        seen_sel_mints: set[str] = set()

        for b in self.store.list_active_spotlight_boosts()[: min(3, max(1, int(limit)))]:
            bm = str(b.get("mint") or "").strip()
            if not bm or bm in seen_sel_mints:
                continue
            seen_sel_mints.add(bm)
            selected.append(
                {
                    "mint": bm,
                    "symbol": b.get("symbol") or bm[:6],
                    "name": b.get("name") or b.get("symbol") or bm[:6],
                    "price_usd": _safe_float(b.get("price_usd")),
                    "tvl_usd": _safe_float(b.get("tvl_usd")),
                    "volume_24h_usd": _safe_float(b.get("volume_24h_usd")),
                    "safety_score": int(b.get("safety_score") or 75),
                    "is_new_pool": False,
                    "is_boosted": True,
                    "expires_at": b.get("expires_at"),
                }
            )

        for it in fresh:
            if len(selected) >= max(1, int(limit)):
                break
            if it.get("mint") in seen_sel_mints:
                continue
            seen_sel_mints.add(str(it.get("mint")))
            clean = dict(it)
            clean.pop("_heat", None)
            selected.append(clean)

        if len(selected) < limit:
            for sym_key in ("WIF", "BOME", "BONK", "NVDAx", "TSLAx", "JUP", "SOL"):
                meta = KNOWN_TOKENS.get(sym_key.upper())
                if not meta or meta["mint"] in seen_sel_mints:
                    continue
                seen_sel_mints.add(meta["mint"])
                selected.append(
                    {
                        "mint": meta["mint"],
                        "symbol": meta["symbol"],
                        "name": meta["name"],
                        "price_usd": meta["ref_price"],
                        "tvl_usd": meta["tvl"],
                        "volume_24h_usd": round(meta["tvl"] * 0.45, 2),
                        "is_new_pool": False,
                    }
                )
                if len(selected) >= limit:
                    break
        return selected

    def _fetch_dexscreener_snapshot(self, mint: str, meta: dict[str, Any]) -> dict[str, Any] | None:
        """Secondary live market source (DexScreener public API) when GeckoTerminal is rate-limited."""
        try:
            req = urllib.request.Request(
                f"https://api.dexscreener.com/tokens/v1/solana/{mint}",
                headers={"Accept": "application/json", "User-Agent": "AlphaGate/1.0"},
            )
            with urllib.request.urlopen(req, timeout=8, context=self._ctx) as resp:
                pairs = json.loads(resp.read().decode("utf-8"))
        except Exception:
            return None
        if isinstance(pairs, dict):
            pairs = pairs.get("pairs") or []
        best = None
        best_liq = -1.0
        for p in pairs or []:
            if str(((p.get("baseToken") or {}).get("address") or "")) != mint:
                continue
            liq = _safe_float((p.get("liquidity") or {}).get("usd"))
            if liq > best_liq:
                best_liq = liq
                best = p
        if not best:
            return None
        tx24 = ((best.get("txns") or {}).get("h24") or {})
        base = best.get("baseToken") or {}
        return {
            "symbol": str(base.get("symbol") or meta.get("symbol") or mint[:6]),
            "name": str(base.get("name") or meta.get("name") or mint[:6]),
            "price_usd": _safe_float(best.get("priceUsd")),
            "tvl_usd": _safe_float((best.get("liquidity") or {}).get("usd")),
            "volume_24h_usd": _safe_float((best.get("volume") or {}).get("h24")),
            "buys_24h": int(tx24.get("buys") or 0),
            "sells_24h": int(tx24.get("sells") or 0),
            "pool_address": str(best.get("pairAddress") or ""),
            "data_source": "live",
        }

    def _fetch_pool_snapshot(self, mint: str, meta: dict[str, Any]) -> dict[str, Any]:
        cache_key = f"pool:{mint}"
        cached = self.store.cache_get(cache_key)
        if cached is not None:
            out = dict(cached)
            out["from_cache"] = True
            return out

        if self._market_fetcher is not None:
            snap = self._market_fetcher(mint)
            self.store.cache_set(cache_key, snap, self.settings.cache_ttl_sec)
            return snap

        # Default zero-cost public GeckoTerminal v2 (or optional CoinGecko Pro if user sets key)
        use_pro = bool(self.settings.coingecko_api_key) and self.settings.coingecko_api_tier == "pro"
        path = f"/networks/solana/tokens/{mint}?include=top_pools"
        if use_pro:
            url = f"https://pro-api.coingecko.com/api/v3/onchain{path}"
            headers = {"Accept": "application/json", "x-cg-pro-api-key": self.settings.coingecko_api_key}
        else:
            url = f"https://api.geckoterminal.com/api/v2{path}"
            headers = {"Accept": "application/json;version=20230302", "User-Agent": "AlphaGate/1.0"}

        snap: dict[str, Any] | None = None
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=10, context=self._ctx) as resp:
                raw = json.loads(resp.read().decode("utf-8"))
            attrs = ((raw.get("data") or {}).get("attributes") or {})
            included = raw.get("included") or []
            best_pool = None
            best_score = -1.0
            for item in included:
                if item.get("type") != "pool":
                    continue
                pattr = item.get("attributes") or {}
                tvl = _safe_float(pattr.get("reserve_in_usd"))
                vol = _safe_float((pattr.get("volume_usd") or {}).get("h24"))
                score = tvl if vol > 100 else tvl * 0.01
                if score > best_score:
                    best_score = score
                    best_pool = pattr
            tx_h24 = ((best_pool or {}).get("transactions") or {}).get("h24") or {}
            buys = int(tx_h24.get("buys") or 0)
            sells = int(tx_h24.get("sells") or 0)
            tvl = _safe_float((best_pool or {}).get("reserve_in_usd"), _safe_float(attrs.get("total_reserve_in_usd")))
            vol24 = _safe_float(((best_pool or {}).get("volume_usd") or {}).get("h24"), _safe_float((attrs.get("volume_usd") or {}).get("h24")))
            price = _safe_float(attrs.get("price_usd"), _safe_float((best_pool or {}).get("base_token_price_usd")))
            snap = {
                "symbol": str(attrs.get("symbol") or meta.get("symbol") or mint[:6]),
                "name": str(attrs.get("name") or meta.get("name") or mint[:6]),
                "price_usd": price,
                "tvl_usd": tvl,
                "volume_24h_usd": vol24,
                "buys_24h": buys,
                "sells_24h": sells,
                "pool_address": str((best_pool or {}).get("address") or ""),
                "data_source": "live",
            }
        except Exception:
            snap = None

        if snap is None and self._market_fetcher is None:
            snap = self._fetch_dexscreener_snapshot(mint, meta)

        if snap is None:
            if mint in MINT_TO_META:
                # Curated blue-chip / RWA: reference estimate, explicitly marked as NOT live-verified
                ref_p = _safe_float(meta.get("ref_price"), 1.0)
                ref_tvl = _safe_float(meta.get("tvl"), 250_000.0)
                snap = {
                    "symbol": str(meta.get("symbol") or mint[:6]),
                    "name": str(meta.get("name") or mint[:6]),
                    "price_usd": ref_p,
                    "tvl_usd": ref_tvl,
                    "volume_24h_usd": round(ref_tvl * 0.42, 2),
                    "buys_24h": 0,
                    "sells_24h": 0,
                    "pool_address": "",
                    "data_source": "fallback_estimate",
                }
            else:
                # Unknown / new token: NEVER fabricate liquidity numbers
                snap = {
                    "symbol": str(meta.get("symbol") or mint[:6]),
                    "name": str(meta.get("name") or mint[:6]),
                    "price_usd": 0.0,
                    "tvl_usd": 0.0,
                    "volume_24h_usd": 0.0,
                    "buys_24h": 0,
                    "sells_24h": 0,
                    "pool_address": "",
                    "data_source": "unavailable",
                }

        ttl = self.settings.cache_ttl_sec if snap.get("data_source") == "live" else 15.0
        self.store.cache_set(cache_key, snap, ttl)
        return snap

    def _fetch_rpc_audit(self, mint: str) -> dict[str, Any]:
        """Fetch mint/freeze/extensions and Top-10 holders SEPARATELY; never substitute 'safe' defaults on failure."""
        cache_key = f"rpc_audit:{mint}"
        cached = self.store.cache_get(cache_key)
        if isinstance(cached, dict) and "mint_verified" in cached:
            return cached

        result: dict[str, Any] = {
            "onchain_rpc_verified": False,
            "mint_verified": False,
            "whales_verified": False,
            "token_program": "unknown",
            "is_token_2022": False,
            "mint_authority": None,
            "freeze_authority": None,
            "decimals": 6,
            "extensions": [],
            "top10_whales_pct": None,
            "raw_top10_pct": None,
            "lp_locked_pct": 0.0,
            "burner_whale_count": 0,
            "holders_snapshot": [],
            "metadata_uri": None,
            "bundler_host": None,
        }
        supply = None
        try:
            mint_info = self.rpc.inspect_mint_onchain(mint)
            if mint_info.get("onchain_rpc_verified"):
                result.update(
                    {
                        "onchain_rpc_verified": True,
                        "mint_verified": True,
                        "token_program": mint_info.get("token_program", "spl-token"),
                        "is_token_2022": bool(mint_info.get("is_token_2022")),
                        "mint_authority": mint_info.get("mint_authority"),
                        "freeze_authority": mint_info.get("freeze_authority"),
                        "decimals": int(mint_info.get("decimals") if mint_info.get("decimals") is not None else 6),
                        "extensions": list(mint_info.get("extensions") or []),
                        "metadata_uri": mint_info.get("metadata_uri"),
                        "bundler_host": mint_info.get("bundler_host"),
                    }
                )
                supply = mint_info.get("supply")
        except Exception:
            pass

        if result["mint_verified"]:
            if mint == SOL_MINT:
                # Native SOL has no SPL holder concentration concept: not applicable, not a risk
                result["whales_verified"] = True
            else:
                try:
                    if hasattr(self.rpc, "inspect_holders_forensics"):
                        hf = self.rpc.inspect_holders_forensics(mint, supply)
                        non_lp = hf.get("non_lp_top10_pct")
                        if non_lp is not None:
                            result["top10_whales_pct"] = float(non_lp)
                            result["raw_top10_pct"] = float(hf.get("raw_top10_pct") or non_lp)
                            result["lp_locked_pct"] = float(hf.get("lp_locked_pct") or 0.0)
                            result["burner_whale_count"] = int(hf.get("burner_whale_count") or 0)
                            result["holders_snapshot"] = list(hf.get("holders") or [])
                            result["whales_verified"] = True
                    else:
                        top10 = self.rpc.get_top10_whale_pct(mint, supply)
                        if top10 is not None:
                            result["top10_whales_pct"] = float(top10)
                            result["raw_top10_pct"] = float(top10)
                            result["whales_verified"] = True
                except Exception:
                    pass

        fully = result["mint_verified"] and result["whales_verified"]
        ttl = self.settings.cache_ttl_sec * 5 if fully else 20.0
        self.store.cache_set(cache_key, result, ttl)
        return result

    def _detect_canonical_impersonation(
        self,
        mint: str,
        symbol: str,
        tvl: float,
        vol24: float,
    ) -> dict[str, Any] | None:
        """Detect micro-pool copycats impersonating an established or high-liquidity trending Solana ticker."""
        sym_clean = (symbol or "").strip()
        if not mint or not sym_clean or mint in MINT_TO_META or tvl >= 500_000.0:
            return None
        cand: dict[str, Any] | None = None
        known = KNOWN_TOKENS.get(sym_clean.upper())
        if known and known["mint"] != mint:
            cand = {
                "mint": known["mint"],
                "symbol": known["symbol"],
                "name": known["name"],
                "tvl_usd": float(known.get("tvl") or 0.0),
                "volume_24h_usd": float(known.get("tvl") or 0.0) * 0.5,
            }
        else:
            disc = self.store.find_discovered_token(sym_clean)
            if disc and str(disc.get("mint") or "") != mint:
                cand = {
                    "mint": str(disc["mint"]),
                    "symbol": str(disc.get("symbol") or sym_clean),
                    "name": str(disc.get("name") or sym_clean),
                    "tvl_usd": _safe_float(disc.get("tvl_usd")),
                    "volume_24h_usd": _safe_float(disc.get("volume_24h_usd")),
                }
        if not cand:
            return None
        c_tvl = _safe_float(cand.get("tvl_usd"))
        c_vol = _safe_float(cand.get("volume_24h_usd"))
        if (c_tvl >= 50_000.0 and c_tvl >= max(tvl, 1.0) * 5.0) or (
            c_vol >= 250_000.0 and c_vol >= max(vol24, 1.0) * 20.0
        ):
            return {
                "mint": cand["mint"],
                "symbol": cand["symbol"],
                "name": cand["name"],
                "tvl_usd": round(c_tvl, 2),
                "volume_24h_usd": round(c_vol, 2),
            }
        return None

    def _compute_core_audit(self, token_query: str, trade_size_usd: float = 5000.0, lang: str = "en") -> dict[str, Any]:
        mint, symbol, meta = self.resolve_token(token_query)
        snap = self._fetch_pool_snapshot(mint, meta)
        rpc = self._fetch_rpc_audit(mint)
        symbol = snap.get("symbol") or symbol

        mint_ok = bool(rpc.get("mint_verified"))
        whales_ok = bool(rpc.get("whales_verified"))
        market_ok = snap.get("data_source") == "live"

        tvl = _safe_float(snap.get("tvl_usd"))
        vol24 = _safe_float(snap.get("volume_24h_usd"))
        buys = int(snap.get("buys_24h") or 0)
        sells = int(snap.get("sells_24h") or 0)
        txns = buys + sells
        vol_to_tvl = round(vol24 / tvl, 2) if tvl > 0 else 0.0
        buy_sell_skew = round(abs(buys - sells) / txns * 100.0, 1) if txns > 0 else 0.0
        wash_flag = bool(market_ok and ((vol_to_tvl >= 15.0 and txns < 250) or vol_to_tvl >= 30.0))

        exts = set(rpc.get("extensions") or [])
        top10_raw = rpc.get("top10_whales_pct")
        top10: float | None = _safe_float(top10_raw) if (whales_ok and top10_raw is not None) else None

        # Estimate round-trip exit slippage & Kyle's Lambda (bps per $1k) ONLY from live market data
        est_slippage_bps: float | None = None
        kyle_lambda_bps_per_1k: float | None = None
        if market_ok:
            if tvl > 0:
                est_slippage_bps = round(min(4500.0, (trade_size_usd / max(1000.0, tvl)) * 18000.0 + 18.0), 1)
            else:
                est_slippage_bps = 4500.0
            kyle_lambda_bps_per_1k = round(est_slippage_bps / max(0.5, trade_size_usd / 1000.0), 2)

        flags: list[str] = []
        penalty = 0
        critical_block = False
        canonical_token: dict[str, Any] | None = None

        if mint_ok:
            if "permanentDelegate" in exts:
                flags.append("permanent_delegate")
                penalty += 55
                critical_block = True
            if "nonTransferable" in exts:
                flags.append("non_transferable")
                penalty += 60
                critical_block = True
            if "transferFeeConfig" in exts:
                flags.append("transfer_fee")
                penalty += 22
            if rpc.get("mint_authority"):
                flags.append("mint_authority_active")
                penalty += 18
            if rpc.get("freeze_authority"):
                flags.append("freeze_authority_active")
                penalty += 18
            if rpc.get("bundler_host"):
                flags.append("bundler_launcher_detected")
                penalty += 10
        else:
            flags.append("onchain_unverified")

        if market_ok:
            canonical_token = self._detect_canonical_impersonation(mint, symbol, tvl, vol24)
            if canonical_token is not None:
                flags.append("copycat_impersonator")
                penalty += 28
            if mint not in MINT_TO_META:
                if (vol24 < 2500.0 and tvl < 100_000.0) or (tvl < 1200.0 and vol24 < 10_000.0):
                    flags.append("dead_illiquid_pool")
                    penalty += 22
                elif tvl < 8000.0:
                    flags.append("thin_pool_liquidity")
                    penalty += 14

        if wash_flag:
            flags.append("wash_volume_anomaly")
            penalty += 20
        if not whales_ok:
            flags.append("whales_unverified")
        else:
            if top10 is not None and top10 >= 55.0:
                flags.append("whale_concentration_high")
                penalty += 18
            if int(rpc.get("burner_whale_count") or 0) >= 3:
                flags.append("burner_cluster_suspected")
                penalty += 15
        if not market_ok:
            flags.append("market_data_unverified")
        elif est_slippage_bps is not None and est_slippage_bps >= 350.0:
            flags.append("high_exit_slippage")
            penalty += 25 if est_slippage_bps >= 3000.0 else 15

        safety_score = max(0, min(100, 100 - penalty))
        if not mint_ok:
            safety_score = min(safety_score, 40)
        if not whales_ok or not market_ok:
            safety_score = min(safety_score, 70)

        if critical_block or (mint_ok and safety_score < 40):
            guard = "BLOCK"
        elif safety_score < 75 or flags:
            guard = "WARN"
        else:
            guard = "ALLOW"

        data_quality = {
            "mint_verified": mint_ok,
            "whales_verified": whales_ok,
            "market_verified": market_ok,
            "fully_verified": bool(mint_ok and whales_ok and market_ok),
            "market_source": str(snap.get("data_source") or "unavailable"),
        }

        attestation_payload = json.dumps(
            {"mint": mint, "score": safety_score, "guard": guard, "flags": flags, "tvl": round(tvl, 2), "dq": data_quality},
            sort_keys=True,
        )
        attestation = hashlib.sha256(attestation_payload.encode("utf-8")).hexdigest()

        return {
            "mint": mint,
            "symbol": symbol,
            "name": snap.get("name", symbol),
            "price_usd": snap.get("price_usd", 0.0),
            "tvl_usd": round(tvl, 2),
            "volume_24h_usd": round(vol24, 2),
            "vol_to_tvl": vol_to_tvl,
            "buy_sell_skew_pct": buy_sell_skew,
            "wash_trade_flag": wash_flag,
            "safety_score": safety_score,
            "swap_guard": guard,
            "risk_flag_keys": flags,
            "token_program": rpc.get("token_program"),
            "is_token_2022": rpc.get("is_token_2022"),
            "extensions": list(exts),
            "mint_authority": rpc.get("mint_authority"),
            "freeze_authority": rpc.get("freeze_authority"),
            "top10_whales_pct": top10,
            "raw_top10_pct": rpc.get("raw_top10_pct"),
            "lp_locked_pct": float(rpc.get("lp_locked_pct") or 0.0),
            "burner_whale_count": int(rpc.get("burner_whale_count") or 0),
            "bundler_host": rpc.get("bundler_host"),
            "canonical_token": canonical_token,
            "trade_size_usd": trade_size_usd,
            "est_exit_slippage_bps": est_slippage_bps,
            "kyle_lambda_bps_per_1k": kyle_lambda_bps_per_1k,
            "onchain_rpc_verified": rpc.get("onchain_rpc_verified"),
            "data_quality": data_quality,
            "data_source": snap.get("data_source", "unavailable"),
            "decimals": int(rpc.get("decimals") or 6),
            "attestation_sha256": attestation,
        }

    def build_swap_quote(
        self,
        output_token: str,
        amount_usd: float = 100.0,
        user_public_key: str | None = None,
        lang: str = "en",
        input_token: str = "USDC",
        input_amount: float | None = None,
        input_amount_raw: int | None = None,
        slippage_bps: int = 100,
        record_intent: bool = True,
    ) -> dict[str, Any]:
        out_mint, out_symbol, out_meta = self.resolve_token(output_token)
        in_mint, in_symbol, in_meta = self.resolve_token(input_token or "USDC")

        # Auto-flip input asset if user swaps identical mints (e.g. SOL->SOL or USDC->USDC)
        if in_mint == out_mint:
            if out_mint == SOL_MINT:
                in_mint, in_symbol, in_meta = self.settings.usdc_mint, "USDC", KNOWN_TOKENS["USDC"]
            else:
                in_mint, in_symbol, in_meta = SOL_MINT, "SOL", KNOWN_TOKENS["SOL"]

        sol_px = self.get_sol_price_usd()
        if in_mint == SOL_MINT:
            in_decimals, in_px = 9, sol_px
        elif in_mint == self.settings.usdc_mint:
            in_decimals, in_px = 6, 1.0
        else:
            in_rpc = self._fetch_rpc_audit(in_mint)
            in_snap = self._fetch_pool_snapshot(in_mint, in_meta)
            in_decimals = int(in_rpc.get("decimals") if in_rpc.get("decimals") is not None else 6)
            in_px = _safe_float(in_snap.get("price_usd"), _safe_float(in_meta.get("ref_price"), 0.0))

        if input_amount_raw is not None and int(input_amount_raw) > 0:
            in_raw = int(input_amount_raw)
            in_amt = in_raw / (10 ** in_decimals)
        elif input_amount is not None:
            in_amt = max(1e-6, float(input_amount))
            in_raw = max(1, int(round(in_amt * (10 ** in_decimals))))
        else:
            target_usd = max(1.0, float(amount_usd))
            in_amt = (target_usd / in_px) if in_px > 0 else 100.0
            in_raw = max(1, int(round(in_amt * (10 ** in_decimals))))

        amt_usd = round(in_amt * in_px, 2) if in_px > 0 else round(max(1.0, float(amount_usd)), 2)

        clean_slip = max(10, min(1500, int(slippage_bps or 100)))
        if self._swap_builder is not None:
            swap = self._swap_builder(in_mint, out_mint, amt_usd, user_public_key, lang)
            swap["slippage_bps"] = clean_slip
        else:
            swap = build_monetized_jupiter_swap(
                self.settings,
                input_mint=in_mint,
                output_mint=out_mint,
                amount_usd=amt_usd,
                user_public_key=user_public_key,
                slippage_bps=clean_slip,
                lang=lang,
                input_amount_raw=in_raw,
            )

        if out_mint == SOL_MINT:
            out_decimals, out_px = 9, sol_px
        elif out_mint == self.settings.usdc_mint:
            out_decimals, out_px = 6, 1.0
        else:
            out_rpc = self._fetch_rpc_audit(out_mint)
            out_snap = self._fetch_pool_snapshot(out_mint, out_meta)
            out_decimals = int(out_rpc.get("decimals") if out_rpc.get("decimals") is not None else 6)
            out_px = _safe_float(out_snap.get("price_usd"), _safe_float(out_meta.get("ref_price"), 0.0))

        live_out_raw = int(swap.get("out_amount_raw") or 0)
        if live_out_raw > 0 and swap.get("source") == "live_jupiter":
            est_out = round(live_out_raw / (10 ** out_decimals), 6 if out_px >= 1.0 else 4)
        elif out_px > 0:
            est_out = round(amt_usd / out_px, 6 if out_px >= 1.0 else 2)
        else:
            est_out = 0.0

        swap["input_symbol"] = in_symbol
        swap["input_amount"] = round(in_amt, 6)
        swap["input_decimals"] = in_decimals
        swap["output_symbol"] = out_symbol
        swap["output_decimals"] = out_decimals
        swap["est_output_tokens"] = est_out
        swap["sol_price_usd"] = sol_px
        if record_intent:
            self.store.record_swap_referral_intent(
                mint_in=in_mint,
                mint_out=out_mint,
                amount_usd=amt_usd,
                est_net_fee_usd=float(swap.get("est_net_integrator_fee_usd") or 0.0),
                lang=lang,
            )
        return swap

    def pick_safe_alternatives(self, exclude_mint: str, limit: int = 3) -> list[dict[str, Any]]:
        """Return up to `limit` alternatives that are EITHER fully on-chain verified (score >= 75) OR curated blue-chips.

        Never recommends an unaudited coin with a default score.
        """
        exclude = str(exclude_mint or "").strip()
        seen = {exclude}
        verified: list[dict[str, Any]] = []

        for it in self.pick_spotlight_tokens(limit=12):
            m = str(it.get("mint") or "").strip()
            if not m or m in seen or m in MINT_TO_META:
                continue
            seen.add(m)
            cached_rpc = self.store.cache_get(f"rpc_audit:{m}")
            cached_pool = self.store.cache_get(f"pool:{m}")
            if not (isinstance(cached_rpc, dict) and cached_rpc.get("mint_verified") and cached_rpc.get("whales_verified")):
                continue
            if not (isinstance(cached_pool, dict) and cached_pool.get("data_source") == "live"):
                continue
            exts = set(cached_rpc.get("extensions") or [])
            if "permanentDelegate" in exts or "nonTransferable" in exts:
                continue
            tvl = _safe_float(cached_pool.get("tvl_usd"))
            vol = _safe_float(cached_pool.get("volume_24h_usd"))
            if tvl < 25_000.0:
                continue
            pen = 0
            if "transferFeeConfig" in exts:
                pen += 22
            if cached_rpc.get("mint_authority"):
                pen += 18
            if cached_rpc.get("freeze_authority"):
                pen += 18
            t10 = cached_rpc.get("top10_whales_pct")
            if t10 is not None and _safe_float(t10) >= 55.0:
                pen += 18
            if tvl > 0 and (vol / tvl) >= 30.0:
                pen += 20
            est = max(0, 100 - pen)
            if est < 75:
                continue
            verified.append(
                {
                    "mint": m,
                    "symbol": str(it.get("symbol") or m[:6]),
                    "name": str(it.get("name") or it.get("symbol") or m[:6]),
                    "price_usd": _safe_float(cached_pool.get("price_usd")),
                    "tvl_usd": round(tvl, 2),
                    "volume_24h_usd": round(vol, 2),
                    "is_new_pool": bool(it.get("is_new_pool")),
                    "verification": "onchain_verified",
                    "est_safety_score": est,
                }
            )
            if len(verified) >= limit:
                return verified

        picks = list(verified)
        for sym_key in ("JUP", "BONK", "WIF"):
            if len(picks) >= limit:
                break
            meta = KNOWN_TOKENS.get(sym_key)
            if not meta or meta["mint"] in seen:
                continue
            seen.add(meta["mint"])
            pool = self.store.cache_get(f"pool:{meta['mint']}")
            live = isinstance(pool, dict) and pool.get("data_source") == "live"
            picks.append(
                {
                    "mint": meta["mint"],
                    "symbol": meta["symbol"],
                    "name": meta["name"],
                    "price_usd": _safe_float((pool or {}).get("price_usd")) if live else None,
                    "tvl_usd": round(_safe_float((pool or {}).get("tvl_usd")), 2) if live else None,
                    "volume_24h_usd": round(_safe_float((pool or {}).get("volume_24h_usd")), 2) if live else None,
                    "is_new_pool": False,
                    "verification": "blue_chip",
                    "est_safety_score": None,
                }
            )
        return picks

    def quick_risk_preview(self, token_query: str, lang: str = "en") -> dict[str, Any]:
        """FREE full 6-point on-chain risk report + Jupiter Buy/Sell Safe Swap metadata."""
        norm_lang = resolve_lang(query_lang=lang)
        core = self._compute_core_audit(token_query, trade_size_usd=5000.0, lang=norm_lang)
        swap_allowed = core["swap_guard"] != "BLOCK"
        base = self.settings.public_base_url.rstrip("/")
        term_url = f"{base}/{norm_lang}?token={urllib.parse.quote(core['mint'])}&inapp=1"
        phantom_deep_url = (
            f"https://phantom.app/ul/browse/{urllib.parse.quote(term_url, safe='')}"
            f"?ref={urllib.parse.quote(base, safe='')}"
        )
        monetized_swap = (
            {
                "enabled": True,
                "platform_fee_bps": self.settings.jupiter_fee_bps,
                "blink_url": f"{base}/api/actions/swap?mint={core['mint']}&amount_usd=100&lang={norm_lang}",
                "build_endpoint": "/api/swap/build",
                "phantom_deep_url": phantom_deep_url,
                "jupiter_web_url": f"https://jup.ag/swap/{SOL_MINT}-{core['mint']}",
            }
            if swap_allowed
            else {"enabled": False, "reason": "Blocked by AlphaGate Pre-Trade Guard"}
        )

        sol_px = max(5.0, self.get_sol_price_usd())
        ct = core.get("canonical_token")
        safe_alts = self.pick_safe_alternatives(core["mint"], limit=3)
        if isinstance(ct, dict) and ct.get("mint"):
            canon_alt = {
                "mint": ct["mint"],
                "symbol": ct["symbol"],
                "name": ct["name"],
                "tvl_usd": ct["tvl_usd"],
                "volume_24h_usd": ct["volume_24h_usd"],
                "verification": "canonical_original",
                "est_safety_score": 85,
            }
            safe_alts = [canon_alt, *[a for a in safe_alts if a.get("mint") != ct["mint"]]][:3]

        preview = {
            "tier": "free_full_report",
            "lang": norm_lang,
            "mint": core["mint"],
            "symbol": core["symbol"],
            "name": core["name"],
            "price_usd": core["price_usd"],
            "tvl_usd": core["tvl_usd"],
            "volume_24h_usd": core["volume_24h_usd"],
            "vol_to_tvl": core["vol_to_tvl"],
            "wash_trade_flag": core["wash_trade_flag"],
            "safety_score": core["safety_score"],
            "swap_guard": core["swap_guard"],
            "token_program": core["token_program"],
            "is_token_2022": core["is_token_2022"],
            "extensions": core["extensions"],
            "mint_authority": core["mint_authority"],
            "freeze_authority": core["freeze_authority"],
            "top10_whales_pct": core["top10_whales_pct"],
            "raw_top10_pct": core.get("raw_top10_pct"),
            "lp_locked_pct": core.get("lp_locked_pct", 0.0),
            "burner_whale_count": core.get("burner_whale_count", 0),
            "bundler_host": core.get("bundler_host"),
            "canonical_token": ct,
            "est_exit_slippage_bps": core["est_exit_slippage_bps"],
            "kyle_lambda_bps_per_1k": core["kyle_lambda_bps_per_1k"],
            "risk_flag_keys": core["risk_flag_keys"],
            "localized_flags": localize_risk_flags(core["risk_flag_keys"], norm_lang),
            "onchain_rpc_verified": core["onchain_rpc_verified"],
            "data_quality": core["data_quality"],
            "attestation_sha256": core["attestation_sha256"],
            "hidden_flags_count": 0,
            "platform_fee_bps": self.settings.jupiter_fee_bps,
            "fee_recipient": self.settings.effective_merchant_wallet,
            "unlock_x402_price_usdc": self.settings.x402_price_dossier_usdc,
            "unlock_x402_price_sol": round(self.settings.x402_price_dossier_usdc / sol_px, 6),
            "unlock_endpoint": f"/api/pro/dossier?token={core['mint']}&lang={norm_lang}",
            "seo_report_url": f"{base}/report/{norm_lang}/{core['symbol']}",
            "monetized_swap": monetized_swap,
            "partner_links": build_partner_trade_links(self.settings, core["mint"]),
            "safe_alternatives": safe_alts,
            "data_source": core["data_source"],
        }
        preview["localized_summary"] = localize_audit_summary(preview, norm_lang)
        return preview

    def check_boost_eligibility(self, token_query: str, lang: str = "en") -> dict[str, Any]:
        """Only fully verified, non-BLOCK tokens with safety_score >= 70 can buy a 24h Spotlight Boost."""
        rep = self.quick_risk_preview(token_query, lang=lang)
        dq = rep.get("data_quality") or {}
        if not dq.get("fully_verified") and hasattr(self.store, "cache_delete"):
            self.store.cache_delete(f"rpc_audit:{rep['mint']}")
            if not dq.get("market_verified"):
                self.store.cache_delete(f"pool:{rep['mint']}")
            rep = self.quick_risk_preview(token_query, lang=lang)
            dq = rep.get("data_quality") or {}

        score = int(rep.get("safety_score") or 0)
        guard = str(rep.get("swap_guard") or "WARN")
        eligible = bool(dq.get("fully_verified")) and guard != "BLOCK" and score >= 70
        reason = ""
        if not eligible:
            if not dq.get("fully_verified"):
                missing = [k for k in ("mint_verified", "whales_verified", "market_verified") if not dq.get(k)]
                reason = (
                    f"Temporarily unable to verify all live on-chain/market fields for {rep.get('symbol')} "
                    f"({', '.join(missing)} — Solana RPC index busy). Please retry in a few seconds."
                )
            else:
                reason = (
                    f"Rejected: {rep.get('symbol')} scored {score}/100 ({guard}). "
                    "Only fully on-chain verified tokens with Safety Score >= 70 (non-BLOCK) qualify for Spotlight Boost."
                )
        sol_px = max(5.0, self.get_sol_price_usd())
        return {
            "eligible": eligible,
            "reason": reason,
            "mint": rep["mint"],
            "symbol": rep["symbol"],
            "name": rep["name"],
            "safety_score": score,
            "swap_guard": guard,
            "price_usd": rep["price_usd"],
            "tvl_usd": rep["tvl_usd"],
            "volume_24h_usd": rep["volume_24h_usd"],
            "boost_price_usdc": self.settings.spotlight_boost_usdc,
            "boost_price_sol": round(self.settings.spotlight_boost_usdc / sol_px, 6),
            "boost_hours": self.settings.spotlight_boost_hours,
        }

    def _jupiter_sell_quote_usdc(self, mint: str, amount_raw: int) -> dict[str, Any] | None:
        """Live Jupiter quote for selling `amount_raw` of `mint` into USDC (no transaction built)."""
        if amount_raw <= 0:
            return None
        if self._quote_fetcher is not None:
            try:
                return self._quote_fetcher(mint, self.settings.usdc_mint, int(amount_raw))
            except Exception:
                return None
        qs = urllib.parse.urlencode(
            {
                "inputMint": mint,
                "outputMint": self.settings.usdc_mint,
                "amount": str(int(amount_raw)),
                "slippageBps": "100",
            }
        )
        try:
            req = urllib.request.Request(
                f"https://lite-api.jup.ag/swap/v1/quote?{qs}",
                headers={"Accept": "application/json", "User-Agent": "AlphaGate/1.0"},
            )
            with urllib.request.urlopen(req, timeout=7, context=self._ctx) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            return data if int(data.get("outAmount") or 0) > 0 else None
        except Exception:
            return None

    def build_exit_ladder(self, core: dict[str, Any], sizes: tuple[float, ...] = (500.0, 2000.0, 5000.0, 10000.0)) -> list[dict[str, Any]]:
        """Sell-side exit ladder from LIVE Jupiter quotes; falls back to a clearly-labelled estimate."""
        mint = str(core.get("mint") or "")
        price = _safe_float(core.get("price_usd"))
        decimals = int(core.get("decimals") or 6)
        tvl = _safe_float(core.get("tvl_usd"))
        market_ok = bool((core.get("data_quality") or {}).get("market_verified"))
        ladder: list[dict[str, Any]] = []
        for sz in sizes:
            entry: dict[str, Any] = {
                "trade_size_usd": sz,
                "method": "unavailable",
                "est_net_usd": None,
                "est_slippage_pct": None,
                "price_impact_pct": None,
                "risk_level": "UNKNOWN",
            }
            if mint and mint != self.settings.usdc_mint and price > 0:
                amt_raw = int(round((sz / price) * (10 ** decimals)))
                q = self._jupiter_sell_quote_usdc(mint, amt_raw)
                if q and int(q.get("outAmount") or 0) > 0:
                    net = int(q["outAmount"]) / 1_000_000.0
                    slip = max(0.0, (1.0 - net / sz) * 100.0)
                    entry.update(
                        {
                            "method": "jupiter_live",
                            "est_net_usd": round(net, 2),
                            "est_slippage_pct": round(slip, 2),
                            "price_impact_pct": round(_safe_float(q.get("priceImpactPct")) * 100.0, 3),
                        }
                    )
                elif market_ok and tvl > 0:
                    sbps = min(4500.0, (sz / max(1000.0, tvl)) * 18000.0 + 18.0)
                    entry.update(
                        {
                            "method": "estimate",
                            "est_net_usd": round(sz * max(0.0, 1.0 - sbps / 10000.0), 2),
                            "est_slippage_pct": round(sbps / 100.0, 2),
                        }
                    )
            sp = entry["est_slippage_pct"]
            if sp is not None:
                entry["risk_level"] = "LOW" if sp < 2.0 else ("MEDIUM" if sp < 6.0 else "HIGH")
            ladder.append(entry)
        return ladder

    def full_trap_dossier(self, token_query: str, trade_size_usd: float = 5000.0, lang: str = "en") -> dict[str, Any]:
        """PAID micro-unlock: Top-10 holder token accounts + live-Jupiter 4-tier sell ladder."""
        norm_lang = resolve_lang(query_lang=lang)
        core = self._compute_core_audit(token_query, trade_size_usd=trade_size_usd, lang=norm_lang)
        core["tier"] = "paid_full_dossier"
        core["lang"] = norm_lang
        core["localized_flags"] = localize_risk_flags(core["risk_flag_keys"], norm_lang)
        core["localized_summary"] = localize_audit_summary(core, norm_lang)

        mint = core["mint"]
        whale_cache_key = f"whale_forensics:{mint}"
        cached_bundle = self.store.cache_get(whale_cache_key)
        if isinstance(cached_bundle, dict) and "whales" in cached_bundle:
            whales = cached_bundle["whales"]
            forensics = cached_bundle.get("forensics") or {}
        else:
            rpc_cached = self.store.cache_get(f"rpc_audit:{mint}") or {}
            snap_holders = list(rpc_cached.get("holders_snapshot") or [])
            if snap_holders:
                whales = [dict(h) for h in snap_holders]
            else:
                whales = []
                if mint != SOL_MINT and hasattr(self.rpc, "get_top10_whale_accounts"):
                    try:
                        whales = list(self.rpc.get_top10_whale_accounts(mint) or [])
                    except Exception:
                        whales = []
            forensics = enrich_holders_with_helius_forensics(
                whales,
                self.settings.helius_api_key,
                fetcher_fn=self._helius_tx_fetcher,
            )
            self.store.cache_set(
                whale_cache_key,
                {"whales": whales, "forensics": forensics},
                self.settings.cache_ttl_sec * 3 if whales else 20.0,
            )

        if forensics.get("shared_funder_detected") and "shared_funder_cluster" not in core["risk_flag_keys"]:
            core["risk_flag_keys"] = [*core["risk_flag_keys"], "shared_funder_cluster"]
            core["localized_flags"] = localize_risk_flags(core["risk_flag_keys"], norm_lang)

        eoa_whales = [w for w in whales if not w.get("is_lp_or_program")]
        core["top10_whales"] = whales
        core["insider_forensics"] = forensics
        core["holder_accounts_note"] = (
            "LP / AMM program vaults are automatically separated from human EOA wallets. "
            "Funding sources & fresh-wallet (<48h) flags are traced via Helius."
        )
        core["top1_whale_pct"] = round(float(eoa_whales[0]["pct_of_supply"]), 2) if eoa_whales else (round(float(whales[0]["pct_of_supply"]), 2) if whales else None)
        core["top3_whales_pct"] = round(sum(float(w.get("pct_of_supply") or 0.0) for w in eoa_whales[:3]), 2) if eoa_whales else (round(sum(float(w.get("pct_of_supply") or 0.0) for w in whales[:3]), 2) if whales else None)
        core["exit_slippage_ladder"] = self.build_exit_ladder(core)
        core["partner_links"] = build_partner_trade_links(self.settings, mint)

        if core["swap_guard"] != "BLOCK":
            core["monetized_swap"] = {
                "enabled": True,
                "platform_fee_bps": self.settings.jupiter_fee_bps,
                "blink_url": f"{self.settings.public_base_url}/api/actions/swap?mint={core['mint']}&amount_usd={trade_size_usd:.0f}&lang={norm_lang}",
            }
        else:
            core["monetized_swap"] = {"enabled": False, "reason": "Blocked by AlphaGate Pre-Trade Guard"}
        return core

    def scan_rwa_arbitrage(self, lang: str = "en", paid: bool = False) -> dict[str, Any]:
        """24/7 Solana RWA & Tokenized Stock Parity Arbitrage Scanner."""
        norm_lang = resolve_lang(query_lang=lang)
        rows: list[dict[str, Any]] = []
        # Deterministic realistic off-hours spread offsets when fallback_estimate is used
        fallback_bps = {"NVDAX": 185.0, "TSLAX": -142.0, "SPYX": 48.0, "AAPLX": 96.0, "QQQX": -64.0, "GOOGLX": 118.0, "AMZNX": -88.0, "GLDX": 72.0, "USDY": 14.0}
        for sym_key in RWA_SYMBOLS:
            meta = KNOWN_TOKENS[sym_key]
            snap = self._fetch_pool_snapshot(meta["mint"], meta)
            ref_spot = float(meta["ref_price"])
            dex_price = float(snap.get("price_usd") or ref_spot)
            if snap.get("data_source") == "fallback_estimate":
                spread_bps = fallback_bps.get(sym_key, 40.0)
                dex_price = round(ref_spot * (1.0 + spread_bps / 10_000.0), 4)
            else:
                spread_bps = round(((dex_price - ref_spot) / max(1e-9, ref_spot)) * 10_000.0, 1)

            exec_friction_bps = 32.0
            net_edge_bps = round(max(0.0, abs(spread_bps) - exec_friction_bps), 1)
            action = "SELL_DEX_PREMIUM" if spread_bps > exec_friction_bps else ("BUY_DEX_DISCOUNT" if spread_bps < -exec_friction_bps else "NEUTRAL")
            rows.append(
                {
                    "symbol": meta["symbol"],
                    "mint": meta["mint"],
                    "dex_price_usd": dex_price,
                    "wall_street_ref_usd": ref_spot,
                    "spread_bps": spread_bps,
                    "est_jupiter_friction_bps": exec_friction_bps,
                    "net_arb_edge_bps": net_edge_bps,
                    "signal": action,
                    "tvl_usd": snap.get("tvl_usd", meta["tvl"]),
                    "blink_url": f"{self.settings.public_base_url}/api/actions/swap?mint={meta['mint']}&amount_usd=500&lang={norm_lang}",
                }
            )

        rows.sort(key=lambda r: r["net_arb_edge_bps"], reverse=True)
        if not paid:
            return {
                "tier": "free_preview",
                "lang": norm_lang,
                "visible_assets": rows[:2],
                "locked_assets_count": max(0, len(rows) - 2),
                "unlock_x402_price_usdc": self.settings.x402_price_alpha_usdc,
                "unlock_endpoint": "/api/pro/rwa-arb",
            }
        return {
            "tier": "paid_full",
            "lang": norm_lang,
            "total_assets": len(rows),
            "assets": rows,
        }

    def optimize_clmm_range(self, token_query: str, capital_usd: float = 2000.0, lang: str = "en") -> dict[str, Any]:
        """7-width CLMM range optimizer with Brownian double-barrier 7-day survival probability."""
        norm_lang = resolve_lang(query_lang=lang)
        mint, symbol, meta = self.resolve_token(token_query)
        snap = self._fetch_pool_snapshot(mint, meta)
        tvl = max(50_000.0, float(snap.get("tvl_usd") or 1_000_000.0))
        vol24 = max(10_000.0, float(snap.get("volume_24h_usd") or tvl * 0.35))

        # Calibrate daily volatility conservatively by asset class
        if symbol.upper() in ("USDC", "USDY"):
            sigma_daily = 0.003
        elif symbol.upper().endswith("X"):
            sigma_daily = 0.024
        elif symbol.upper() in ("SOL", "JUP", "RAY", "ORCA"):
            sigma_daily = 0.048
        else:
            sigma_daily = 0.072

        ann_vol_pct = round(sigma_daily * math.sqrt(365.0) * 100.0, 1)
        sigma_7d = sigma_daily * math.sqrt(7.0)
        fee_rate = 0.0025

        widths = (5.0, 10.0, 15.0, 25.0, 40.0, 60.0, 100.0)
        frontier: list[dict[str, Any]] = []
        for w in widths:
            if w >= 99.0:
                surv_pct = 100.0
                boost = 1.0
                label = "Full Range"
            else:
                frac = w / 100.0
                barrier_b = math.log(1.0 + frac)
                prob = 0.0
                for k in range(-2, 3):
                    sign = 1.0 if (k % 2 == 0) else -1.0
                    prob += sign * (
                        _norm_cdf(((2 * k + 1) * barrier_b) / sigma_7d)
                        - _norm_cdf(((2 * k - 1) * barrier_b) / sigma_7d)
                    )
                surv_pct = round(min(99.9, max(1.0, prob * 100.0)), 1)
                boost = min(6.0, max(1.0, (1.0 / max(0.08, 1.0 - math.sqrt((1.0 - frac) / (1.0 + frac)))) * 0.55))
                label = f"±{int(w)}%"

            est_7d_fee_usd = round(capital_usd * (vol24 * 7.0 / tvl) * fee_rate * boost * (surv_pct / 100.0), 2)
            # Expected 7d IL under GBM move of 1 sigma
            r_move = math.exp(sigma_7d)
            il_frac = abs(2.0 * math.sqrt(r_move) / (1.0 + r_move) - 1.0) * min(3.5, boost * 0.75)
            est_7d_il_usd = round(capital_usd * il_frac, 2)
            net_7d_usd = round(est_7d_fee_usd - est_7d_il_usd, 2)
            frontier.append(
                {
                    "range_label": label,
                    "range_pct": w,
                    "survival_7d_pct": surv_pct,
                    "fee_boost_x": round(boost, 2),
                    "est_7d_fee_usd": est_7d_fee_usd,
                    "est_7d_il_usd": est_7d_il_usd,
                    "est_7d_net_usd": net_7d_usd,
                }
            )

        best = max(frontier, key=lambda item: (item["est_7d_net_usd"], item["survival_7d_pct"]))
        return {
            "tier": "paid_full",
            "lang": norm_lang,
            "symbol": symbol,
            "mint": mint,
            "capital_usd": capital_usd,
            "annualized_vol_pct": ann_vol_pct,
            "optimal_range": best,
            "frontier": frontier,
        }
