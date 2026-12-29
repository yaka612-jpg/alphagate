"""Automated 24/7 Zero-Cost Growth & Treasury Jobs (0 External Deps).

Job 1: IndexNow Instant Search Engine Submission (Bing / DuckDuckGo / Yandex / Naver)
Job 2: DexScreener Boosted Hot X Tweet 1-Tap Pre-Filled Reply Sniper ($0 X API cost, 0% ban risk)
Job 3: Nightly 21:00 HKT On-Chain Treasury Balance & Traffic Digest to Owner Telegram
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from .config import SOL_MINT, Settings
from .notifier import OwnerTelegramNotifier
from .public_tg_bot import _fmt_usd
from .social_autopost import _X_RISK_NOTES, pick_headline_flag
from .solana_pay import SolanaRPCClient, is_valid_solana_address
from .store import AlphaGateStore

X_STATUS_URL_RE = re.compile(r"https?://(?:www\.)?(?:x|twitter)\.com/([A-Za-z0-9_]{1,20})/status/(\d{10,25})")
X_PROFILE_OR_COMM_RE = re.compile(
    r"https?://(?:www\.)?(?:x|twitter)\.com/(?:i/communities/\d+|(?!(?:intent|search|home|i|share)\b)[A-Za-z0-9_]{1,20})(?:[/?#].*)?$",
    re.IGNORECASE,
)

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


def _http_get_json(url: str, timeout: float = 12.0) -> Any:
    req = urllib.request.Request(
        url,
        headers={
            "Accept": "application/json",
            "User-Agent": "Mozilla/5.0 (compatible; AlphaGate/1.0)",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout, context=_ssl_context()) as resp:
        return json.loads(resp.read().decode("utf-8"))


# ---------------- Job 1: IndexNow Instant SEO Indexing ----------------


def get_indexnow_key(settings: Settings) -> str:
    """Return deterministic 32-hex IndexNow verification key served at /<key>.txt."""
    seed = f"alphagate_indexnow:{settings.public_base_url.rstrip('/')}"
    return hashlib.sha256(seed.encode("utf-8")).hexdigest()[:32]


def submit_indexnow_batch(
    settings: Settings,
    store: AlphaGateStore,
    symbols: list[str] | None = None,
    poster_fn: Callable[[str, dict[str, Any]], int] | None = None,
) -> dict[str, Any]:
    """Push newly discovered Solana token report URLs to IndexNow (Bing/DuckDuckGo/Yandex/Naver)."""
    base = settings.public_base_url.rstrip("/")
    parsed = urllib.parse.urlparse(base)
    host = (parsed.hostname or "").strip()
    if not host or (host in ("127.0.0.1", "localhost") and poster_fn is None):
        return {"ok": False, "submitted_urls": 0, "reason": "non_public_host"}

    raw_syms = symbols if symbols is not None else [str(it.get("symbol") or "") for it in store.list_discovered_tokens(limit=60)]
    fresh_syms: list[str] = []
    seen_upper: set[str] = set()
    for sym in raw_syms:
        clean = sym.strip()
        up = clean.upper()
        if not clean or up in seen_upper:
            continue
        seen_upper.add(up)
        if store.cache_get(f"indexnow_sym:{up}"):
            continue
        fresh_syms.append(clean)
        if len(fresh_syms) >= 25:
            break

    if not fresh_syms:
        return {"ok": True, "submitted_symbols": 0, "submitted_urls": 0, "reason": "all_up_to_date"}

    langs = ("en", "zh-TW", "ko", "vi")
    url_list = [f"{base}/report/{lg}/{urllib.parse.quote(sym)}" for sym in fresh_syms for lg in langs]
    url_list.append(f"{base}/sitemap.xml")

    key = get_indexnow_key(settings)
    payload = {
        "host": host,
        "key": key,
        "keyLocation": f"{base}/{key}.txt",
        "urlList": url_list,
    }

    status = 0
    try:
        if poster_fn is not None:
            status = int(poster_fn("https://api.indexnow.org/indexnow", payload))
        else:
            req = urllib.request.Request(
                "https://api.indexnow.org/indexnow",
                data=json.dumps(payload).encode("utf-8"),
                headers={
                    "Content-Type": "application/json; charset=utf-8",
                    "User-Agent": "AlphaGate/1.0",
                },
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=10, context=_ssl_context()) as resp:
                status = int(resp.status)
    except urllib.error.HTTPError as exc:
        status = int(exc.code)
        if status not in (200, 202):
            return {"ok": False, "status": status, "submitted_urls": 0, "reason": f"http_{status}"}
    except Exception as exc:
        return {"ok": False, "status": 0, "submitted_urls": 0, "reason": str(exc)}

    if status in (200, 202):
        for sym in fresh_syms:
            store.cache_set(f"indexnow_sym:{sym.upper()}", True, ttl_sec=604800.0)
        return {
            "ok": True,
            "status": status,
            "submitted_symbols": len(fresh_syms),
            "submitted_urls": len(url_list),
        }
    return {"ok": False, "status": status, "submitted_urls": 0, "reason": f"unexpected_status_{status}"}


# ---------------- Job 2: DexScreener Boosted X 1-Tap Reply Sniper ----------------


def format_x_sniper_reply_card(rep: dict[str, Any]) -> str:
    """Format a compact zero-URL, zero-@ on-chain audit reply card so X never hides it as link spam."""
    guard = str(rep.get("swap_guard") or "WARN")
    emoji = "🟢" if guard == "ALLOW" else ("⚠️" if guard == "WARN" else "🚨")
    sym = (str(rep.get("symbol") or "TOKEN").strip().lstrip("$") or "TOKEN")[:12]
    mint = str(rep.get("mint") or "").strip()
    score = int(rep.get("safety_score") or 0)
    mint_ok = "✅" if not rep.get("mint_authority") else "⚠️"
    freeze_ok = "✅" if not rep.get("freeze_authority") else "⚠️"
    whales = float(rep.get("top10_whales_pct") or 0.0)
    slip_pct = float(rep.get("est_exit_slippage_bps") or 0.0) / 100.0
    tvl_s = _fmt_usd(rep.get("tvl_usd", 0.0))
    vol_s = _fmt_usd(rep.get("volume_24h_usd", 0.0))

    flags = list(rep.get("risk_flag_keys") or [])
    top_key = pick_headline_flag(flags, guard)
    en_note, zh_note, _ = _X_RISK_NOTES.get(top_key, _X_RISK_NOTES["WARN"])

    return (
        f"{emoji} ${sym} On-Chain Check: {score}/100 ({guard})\n"
        f"TVL {tvl_s} · Vol {vol_s} · Slip {slip_pct:.1f}%\n"
        f"Mint {mint_ok} · Freeze {freeze_ok} · Whales {whales:.0f}%\n"
        f"{en_note} / {zh_note}\n"
        f"CA: {mint}\n"
        f"TG Bot: AlphaGateSol_bot · NFA"
    )


def build_x_sniper_tg_alert(
    rep: dict[str, Any],
    handle: str,
    tweet_id: str,
    tweet_url: str,
    public_base: str,
    header_prefix: str = "🎯 [X 爆款新幣 2 秒狙擊雷達]",
) -> tuple[str, dict[str, Any], str]:
    """Build owner Telegram sniper card + inline keyboard + pre-filled X Web Intent URL."""
    mint = str(rep.get("mint") or "").strip()
    sym = str(rep.get("symbol") or "TOKEN").strip().lstrip("$") or "TOKEN"
    score = int(rep.get("safety_score") or 0)
    guard = str(rep.get("swap_guard") or "WARN")
    vol_s = _fmt_usd(rep.get("volume_24h_usd", 0.0))
    tvl_s = _fmt_usd(rep.get("tvl_usd", 0.0))

    reply_card = format_x_sniper_reply_card(rep)
    intent_url = (
        f"https://x.com/intent/tweet?in_reply_to={tweet_id}"
        f"&text={urllib.parse.quote(reply_card, safe='')}"
    )
    quote_url = f"https://x.com/intent/tweet?text={urllib.parse.quote(reply_card + chr(10) + tweet_url, safe='')}"
    report_url = f"{public_base.rstrip('/')}/zh-TW?token={urllib.parse.quote(mint)}&unlock=1"

    flags = list(rep.get("risk_flag_keys") or [])
    top_key = pick_headline_flag(flags, guard)
    _, zh_note, _ = _X_RISK_NOTES.get(top_key, _X_RISK_NOTES["WARN"])

    tg_msg = (
        f"{header_prefix} ${sym} ({score}/100 · {guard})\n"
        f"新幣剛買 DexScreener Boost / Profile 並附有宣傳推文 (@{handle})\n"
        f"• 池深 TVL: {tvl_s} · 24h 成交: {vol_s}\n"
        f"• 鏈上診斷: {zh_note}\n"
        f"• CA: {mint}\n\n"
        f"👇 撳第一粒掣直接回覆原帖，或撳第二粒掣「引用轉發 (Quote)」更防限流（零外鏈、$0 API 費）："
    )
    markup = {
        "inline_keyboard": [
            [{"text": "𝕏 一鍵彈開預填回覆 (2秒發送)", "url": intent_url}],
            [{"text": "🔁 一鍵引用轉發 (Quote 更防摺疊)", "url": quote_url}],
            [
                {"text": f"🔎 原推文 (@{handle})", "url": tweet_url},
                {"text": "🛡 AlphaGate 報告", "url": report_url},
            ],
        ]
    }
    return tg_msg, markup, intent_url


def build_x_cashtag_lead_tg_alert(
    rep: dict[str, Any],
    x_url: str,
    public_base: str,
    header_prefix: str = "🔥 [X 熱搜高流量引流卡]",
) -> tuple[str, dict[str, Any], str]:
    """Build 1-tap $TICKER + CA original X post card (0 cold-reply ban risk, $0 API cost) + live CA search link."""
    mint = str(rep.get("mint") or "").strip()
    sym = str(rep.get("symbol") or "TOKEN").strip().lstrip("$") or "TOKEN"
    score = int(rep.get("safety_score") or 0)
    guard = str(rep.get("swap_guard") or "WARN")
    vol_s = _fmt_usd(rep.get("volume_24h_usd", 0.0))
    tvl_s = _fmt_usd(rep.get("tvl_usd", 0.0))

    reply_card = format_x_sniper_reply_card(rep)
    post_intent_url = f"https://x.com/intent/tweet?text={urllib.parse.quote(reply_card, safe='')}"
    search_url = f"https://x.com/search?q={urllib.parse.quote(mint)}&f=live"
    report_url = f"{public_base.rstrip('/')}/zh-TW?token={urllib.parse.quote(mint)}&unlock=1"

    flags = list(rep.get("risk_flag_keys") or [])
    top_key = pick_headline_flag(flags, guard)
    _, zh_note, _ = _X_RISK_NOTES.get(top_key, _X_RISK_NOTES["WARN"])

    tg_msg = (
        f"{header_prefix} ${sym} ({score}/100 · {guard})\n"
        f"高成交熱門幣（散戶正於 X 搜尋 ${sym} / CA）\n"
        f"• 池深 TVL: {tvl_s} · 24h 成交: {vol_s}\n"
        f"• 鏈上診斷: {zh_note}\n"
        f"• CA: {mint}\n\n"
        f"👇 撳第一粒掣發自己主頁「熱搜防伏貼」（零外鏈、$0 API 費、0% 冷回覆封號風險），或撳第二粒掣搵最新熱帖回覆："
    )
    row2: list[dict[str, str]] = [{"text": "🔥 X 搜 CA 搵熱帖回覆", "url": search_url}]
    if x_url:
        row2.append({"text": "📣 項目方 X", "url": x_url})
    markup = {
        "inline_keyboard": [
            [{"text": "𝕏 一鍵發熱搜防伏貼 ($0 API·零封號)", "url": post_intent_url}],
            row2,
            [{"text": "🛡 AlphaGate 報告", "url": report_url}],
        ]
    }
    return tg_msg, markup, post_intent_url


def push_manual_x_lead_pack(
    settings: Settings,
    store: AlphaGateStore,
    audit_fn: Callable[[str], dict[str, Any]],
    send_fn: Callable[[str, dict[str, Any]], bool],
    count: int = 3,
    http_get_fn: Callable[[str], Any] | None = None,
    min_volume_usd: float = 50_000.0,
    min_tvl_usd: float = 8_000.0,
    extra_button_row: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    """On-demand manual X lead-gen pack mixing KOL/promo /status/ replies and mega-volume $TICKER+CA search cards."""
    want = max(1, min(int(count or 3), 5))
    get_fn = http_get_fn or _http_get_json
    public_base = (settings.public_base_url or "https://alphagate402.xyz").rstrip("/")

    status_cands: list[dict[str, str]] = []
    cashtag_cands: list[dict[str, str]] = []
    seen_mints: set[str] = set()

    for b_url in (
        "https://api.dexscreener.com/token-boosts/top/v1",
        "https://api.dexscreener.com/token-profiles/latest/v1",
        "https://api.dexscreener.com/token-boosts/latest/v1",
    ):
        try:
            raw = get_fn(b_url)
        except Exception:
            continue
        if not isinstance(raw, list):
            continue
        for item in raw:
            if not isinstance(item, dict) or str(item.get("chainId") or "").lower() != "solana":
                continue
            mint = str(item.get("tokenAddress") or "").strip()
            if not mint or mint in seen_mints or mint in SKIP_MINTS or not is_valid_solana_address(mint):
                continue
            if store.cache_get(f"manual_lead:{mint}"):
                continue
            links = item.get("links") or []
            matched_handle = ""
            matched_tid = ""
            matched_url = ""
            profile_url = ""
            for lk in links:
                u = str((lk.get("url") if isinstance(lk, dict) else "") or "").strip()
                if not u:
                    continue
                m_st = X_STATUS_URL_RE.search(u)
                if m_st:
                    matched_handle, matched_tid = m_st.group(1), m_st.group(2)
                    matched_url = f"https://x.com/{matched_handle}/status/{matched_tid}"
                    break
                if not profile_url and X_PROFILE_OR_COMM_RE.match(u):
                    profile_url = u
            if matched_tid and len(status_cands) < 10:
                seen_mints.add(mint)
                status_cands.append(
                    {
                        "kind": "status",
                        "mint": mint,
                        "handle": matched_handle,
                        "tweet_id": matched_tid,
                        "tweet_url": matched_url,
                    }
                )
            elif profile_url and len(cashtag_cands) < 10:
                seen_mints.add(mint)
                cashtag_cands.append({"kind": "cashtag", "mint": mint, "x_url": profile_url})

    candidates = status_cands + cashtag_cands
    if not candidates:
        return {"ok": True, "sent_count": 0, "items": [], "reason": "no_fresh_candidates"}

    scored: list[tuple[tuple[int, int, float], dict[str, str], dict[str, Any]]] = []
    audited = 0
    for cand in candidates:
        if audited >= 16:
            break
        audited += 1
        try:
            rep = audit_fn(cand["mint"])
        except Exception:
            continue
        if not isinstance(rep, dict) or not (rep.get("data_quality") or {}).get("fully_verified"):
            continue
        vol = float(rep.get("volume_24h_usd") or 0.0)
        tvl = float(rep.get("tvl_usd") or 0.0)
        if vol < min_volume_usd or tvl < min_tvl_usd:
            continue
        specific_flags = set(rep.get("risk_flag_keys") or []) - {"thin_pool_liquidity", "high_exit_slippage"}
        has_flag = 1 if (rep.get("swap_guard") == "BLOCK" or bool(specific_flags)) else 0
        is_status = 1 if cand["kind"] == "status" else 0
        scored.append(((has_flag, is_status, vol), cand, rep))

    if not scored:
        return {"ok": True, "sent_count": 0, "items": [], "audited": audited, "reason": "no_qualified_targets"}

    scored.sort(key=lambda e: e[0], reverse=True)
    chosen = scored[:want]
    sent_items: list[dict[str, Any]] = []

    for idx, (_, cand, rep) in enumerate(chosen):
        mint = str(rep.get("mint") or cand["mint"])
        sym = str(rep.get("symbol") or "TOKEN")
        score = int(rep.get("safety_score") or 0)
        guard = str(rep.get("swap_guard") or "WARN")
        top_key = pick_headline_flag(rep.get("risk_flag_keys"), guard)
        _, zh_note, _ = _X_RISK_NOTES.get(top_key, _X_RISK_NOTES["WARN"])

        if cand["kind"] == "status":
            tg_msg, markup, intent_url = build_x_sniper_tg_alert(
                rep,
                handle=cand["handle"],
                tweet_id=cand["tweet_id"],
                tweet_url=cand["tweet_url"],
                public_base=public_base,
            )
        else:
            tg_msg, markup, intent_url = build_x_cashtag_lead_tg_alert(
                rep,
                x_url=cand.get("x_url", ""),
                public_base=public_base,
            )

        if extra_button_row and idx == len(chosen) - 1:
            markup = {"inline_keyboard": list(markup.get("inline_keyboard") or []) + [extra_button_row]}

        ok = bool(send_fn(tg_msg, markup))
        if ok:
            store.cache_set(f"manual_lead:{mint}", True, ttl_sec=21600.0)
            sent_items.append(
                {
                    "kind": cand["kind"],
                    "symbol": sym,
                    "mint": mint,
                    "score": score,
                    "guard": guard,
                    "tvl_usd": round(float(rep.get("tvl_usd") or 0.0), 2),
                    "volume_24h_usd": round(float(rep.get("volume_24h_usd") or 0.0), 2),
                    "headline_zh": zh_note,
                    "target_url": cand.get("tweet_url") or cand.get("x_url") or "",
                    "intent_url": intent_url,
                }
            )
            if idx < len(chosen) - 1:
                time.sleep(0.6)

    return {"ok": True, "sent_count": len(sent_items), "audited": audited, "items": sent_items}


def run_x_sniper_job(
    settings: Settings,
    store: AlphaGateStore,
    notifier: OwnerTelegramNotifier,
    api_base: str | None = None,
    http_get_fn: Callable[[str], Any] | None = None,
    max_daily: int = 4,
    min_volume_usd: float = 50_000.0,
    min_tvl_usd: float = 8_000.0,
    force: bool = False,
) -> dict[str, Any]:
    """Scan DexScreener Boosts for active Solana X status tweets and push 1-tap pre-filled reply alert to owner TG."""
    if not notifier.enabled:
        return {"ok": False, "sent": False, "reason": "notifier_disabled"}

    today_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    daily_key = f"sniper_daily:{today_utc}"
    sent_today = int(store.cache_get(daily_key) or 0)
    if not force and sent_today >= max_daily:
        return {"ok": True, "sent": False, "reason": "daily_cap_reached", "sent_today": sent_today}

    get_fn = http_get_fn or _http_get_json
    base_api = (api_base or settings.public_base_url or "http://127.0.0.1:8795").rstrip("/")
    public_base = (settings.public_base_url or base_api).rstrip("/")

    targets: list[dict[str, str]] = []
    seen_mints: set[str] = set()
    for b_url in (
        "https://api.dexscreener.com/token-boosts/top/v1",
        "https://api.dexscreener.com/token-boosts/latest/v1",
        "https://api.dexscreener.com/token-profiles/latest/v1",
    ):
        try:
            raw = get_fn(b_url)
        except Exception:
            continue
        if not isinstance(raw, list):
            continue
        for item in raw:
            if not isinstance(item, dict) or str(item.get("chainId") or "").lower() != "solana":
                continue
            mint = str(item.get("tokenAddress") or "").strip()
            if not mint or mint in seen_mints or mint in SKIP_MINTS or not is_valid_solana_address(mint):
                continue
            links = item.get("links") or []
            matched_handle = ""
            matched_tid = ""
            matched_url = ""
            for lk in links:
                u = str((lk.get("url") if isinstance(lk, dict) else "") or "").strip()
                m = X_STATUS_URL_RE.search(u)
                if m:
                    matched_handle, matched_tid = m.group(1), m.group(2)
                    matched_url = f"https://x.com/{matched_handle}/status/{matched_tid}"
                    break
            if not matched_tid:
                continue
            if not force:
                if store.cache_get(f"sniper_mint:{mint}") or store.cache_get(f"sniper_tweet:{matched_tid}"):
                    continue
            seen_mints.add(mint)
            targets.append({"mint": mint, "handle": matched_handle, "tweet_id": matched_tid, "tweet_url": matched_url})
            if len(targets) >= 14:
                break
        if len(targets) >= 14:
            break

    if not targets:
        return {"ok": True, "sent": False, "reason": "no_fresh_x_status_boosts"}

    scored: list[tuple[tuple[int, float], dict[str, str], dict[str, Any]]] = []
    audited = 0
    for tgt in targets:
        if audited >= 8:
            break
        audited += 1
        try:
            q_url = f"{base_api}/api/free/quick-audit?{urllib.parse.urlencode({'token': tgt['mint'], 'lang': 'en', 'auto': '1'})}"
            rep = get_fn(q_url)
        except Exception:
            continue
        if not isinstance(rep, dict) or not (rep.get("data_quality") or {}).get("fully_verified"):
            continue
        vol = float(rep.get("volume_24h_usd") or 0.0)
        tvl = float(rep.get("tvl_usd") or 0.0)
        if not force and (vol < min_volume_usd or tvl < min_tvl_usd):
            continue
        specific_flags = set(rep.get("risk_flag_keys") or []) - {"thin_pool_liquidity", "high_exit_slippage"}
        has_flag = 1 if (rep.get("swap_guard") == "BLOCK" or bool(specific_flags)) else 0
        scored.append(((has_flag, vol), tgt, rep))

    if not scored:
        return {"ok": True, "sent": False, "reason": "no_qualified_verified_target", "audited": audited}

    scored.sort(key=lambda e: e[0], reverse=True)
    _, best_tgt, best_rep = scored[0]
    mint = str(best_rep["mint"])
    sym = str(best_rep.get("symbol") or "TOKEN")
    score = int(best_rep.get("safety_score") or 0)
    guard = str(best_rep.get("swap_guard") or "WARN")

    tg_msg, markup, intent_url = build_x_sniper_tg_alert(
        best_rep,
        handle=best_tgt["handle"],
        tweet_id=best_tgt["tweet_id"],
        tweet_url=best_tgt["tweet_url"],
        public_base=public_base,
    )
    sent_ok = notifier.send_direct(tg_msg, reply_markup=markup)
    if sent_ok:
        store.cache_set(f"sniper_mint:{mint}", True, ttl_sec=604800.0)
        store.cache_set(f"sniper_tweet:{best_tgt['tweet_id']}", True, ttl_sec=604800.0)
        store.cache_set(daily_key, sent_today + 1, ttl_sec=86400.0)
        hist = store.kv_get("sniper_sent_messages")
        items = list(hist) if isinstance(hist, list) else []
        items.append(
            {
                "ts": int(time.time()),
                "message_id": getattr(notifier, "last_message_id", None),
                "mint": mint,
                "symbol": sym,
                "handle": best_tgt["handle"],
                "tweet_id": best_tgt["tweet_id"],
                "tweet_url": best_tgt["tweet_url"],
            }
        )
        store.kv_set("sniper_sent_messages", items[-15:])

    return {
        "ok": True,
        "sent": sent_ok,
        "symbol": sym,
        "mint": mint,
        "safety_score": score,
        "swap_guard": guard,
        "tweet_id": best_tgt["tweet_id"],
        "tweet_url": best_tgt["tweet_url"],
        "intent_url": intent_url,
    }


# ---------------- Job 3: Nightly 21:00 HKT On-Chain Treasury & Traffic Digest ----------------


def _fmt_delta(val: float, decimals: int = 3) -> str:
    if abs(val) < 10 ** (-decimals - 1):
        return "±0"
    sign = "+" if val > 0 else ""
    return f"{sign}{val:.{decimals}f}"


def _fetch_tg_channel_members(settings: Settings) -> int | None:
    if not settings.public_tg_bot_token or not settings.public_tg_channel_id:
        return None
    q = urllib.parse.urlencode({"chat_id": settings.public_tg_channel_id})
    url = f"https://api.telegram.org/bot{settings.public_tg_bot_token}/getChatMemberCount?{q}"
    try:
        data = _http_get_json(url, timeout=6.0)
        if isinstance(data, dict) and data.get("ok"):
            return int(data["result"])
    except Exception:
        pass
    return None


def run_daily_digest_job(
    settings: Settings,
    store: AlphaGateStore,
    rpc_client: SolanaRPCClient,
    notifier: OwnerTelegramNotifier,
    tg_member_fetcher: Callable[[], int | None] | None = None,
) -> dict[str, Any]:
    """Query live Solana wallet balances + 24h SQLite revenue/traffic metrics and send nightly digest to owner TG."""
    now = time.time()
    wallet = settings.effective_merchant_wallet

    sol_bal = 0.0
    usdc_bal = 0.0
    wsol_bal = 0.0
    try:
        sol_bal = round(int((rpc_client.call("getBalance", [wallet]) or {}).get("value") or 0) / 1e9, 6)
    except Exception:
        pass
    try:
        u_acc = rpc_client.find_token_account(wallet, settings.usdc_mint)
        usdc_bal = round(float((u_acc or {}).get("ui_amount") or 0.0), 4)
    except Exception:
        pass
    try:
        w_acc = rpc_client.find_token_account(wallet, SOL_MINT)
        wsol_bal = round(float((w_acc or {}).get("ui_amount") or 0.0), 6)
    except Exception:
        pass

    prev = store.kv_get("daily_digest_last") or {}
    has_prev = isinstance(prev, dict) and ("usdc" in prev)
    d_usdc = usdc_bal - float(prev.get("usdc", usdc_bal)) if has_prev else 0.0
    d_wsol = wsol_bal - float(prev.get("wsol", wsol_bal)) if has_prev else 0.0
    d_sol = sol_bal - float(prev.get("sol", sol_bal)) if has_prev else 0.0

    today_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    yest_utc = (datetime.now(timezone.utc) - timedelta(days=1)).strftime("%Y-%m-%d")
    hkt_str = (datetime.now(timezone.utc) + timedelta(hours=8)).strftime("%Y-%m-%d %H:%M HKT")

    conn = store._connect()
    try:
        paid_24h_row = conn.execute(
            "SELECT COUNT(*), COALESCE(SUM(amount_usdc), 0.0) FROM revenue_events WHERE created_at >= ? AND currency != 'USD_EST'",
            (now - 86400.0,),
        ).fetchone()
        paid_all_row = conn.execute(
            "SELECT COUNT(*), COALESCE(SUM(amount_usdc), 0.0) FROM revenue_events WHERE currency != 'USD_EST'"
        ).fetchone()
        swap_24h_cnt = int(
            conn.execute(
                "SELECT COUNT(*) FROM revenue_events WHERE created_at >= ? AND kind = 'jupiter_referral_est'",
                (now - 86400.0,),
            ).fetchone()[0]
        )
        today_rl = conn.execute(
            "SELECT COUNT(*), COALESCE(SUM(count), 0) FROM free_rate_limits WHERE substr(ip_day, instr(ip_day, ':') + 1) = ?",
            (today_utc,),
        ).fetchone()
        yest_rl = conn.execute(
            "SELECT COUNT(*), COALESCE(SUM(count), 0) FROM free_rate_limits WHERE substr(ip_day, instr(ip_day, ':') + 1) = ?",
            (yest_utc,),
        ).fetchone()
        watch_cnt = int(conn.execute("SELECT COUNT(*) FROM token_watches").fetchone()[0])
        seo_cnt = int(conn.execute("SELECT COUNT(*) FROM discovered_tokens").fetchone()[0])
        api_key_cnt = int(conn.execute("SELECT COUNT(*) FROM api_keys").fetchone()[0])
    finally:
        conn.close()

    paid_24h_cnt, paid_24h_usd = int(paid_24h_row[0]), round(float(paid_24h_row[1]), 4)
    paid_all_cnt, paid_all_usd = int(paid_all_row[0]), round(float(paid_all_row[1]), 4)
    today_ips, today_scans = int(today_rl[0]), int(today_rl[1])
    yest_ips, yest_scans = int(yest_rl[0]), int(yest_rl[1])

    tg_members = tg_member_fetcher() if tg_member_fetcher is not None else _fetch_tg_channel_members(settings)
    prev_tg = prev.get("tg_members") if isinstance(prev, dict) else None
    d_tg_str = f" ({'+' if (tg_members - int(prev_tg)) >= 0 else ''}{tg_members - int(prev_tg)})" if (tg_members is not None and prev_tg is not None) else ""

    store.kv_set(
        "daily_digest_last",
        {
            "usdc": usdc_bal,
            "wsol": wsol_bal,
            "sol": sol_bal,
            "tg_members": tg_members,
            "ts": now,
        },
    )

    msg = (
        f"📊 [AlphaGate 每日鏈上帳房 & 流量日報]\n"
        f"時間: {hkt_str}\n\n"
        f"💰 鏈上收款錢包 ({wallet[:6]}...{wallet[-4:]})\n"
        f"• USDC: {usdc_bal:.3f} ({_fmt_delta(d_usdc, 3)})\n"
        f"• WSOL (Swap 分潤): {wsol_bal:.5f} ({_fmt_delta(d_wsol, 5)})\n"
        f"• 原生 SOL: {sol_bal:.5f} ({_fmt_delta(d_sol, 5)})\n\n"
        f"🧾 營收與交易動態\n"
        f"• 近 24h 入帳: {paid_24h_cnt} 筆 (${paid_24h_usd:.2f} USDC)\n"
        f"• 累計總入帳: {paid_all_cnt} 筆 (${paid_all_usd:.2f} USDC) · API Keys: {api_key_cnt}\n"
        f"• 近 24h 站內 Swap 報價: {swap_24h_cnt} 次\n\n"
        f"📈 流量與社群指標\n"
        f"• 今日查幣 (UTC): {today_ips} IP / {today_scans} 次 (昨日: {yest_ips} IP / {yest_scans} 次)\n"
        f"• TG 頻道 (@AlphaGateAlerts): {tg_members if tg_members is not None else 'N/A'} 人{d_tg_str}\n"
        f"• TG 活躍監控 (/watch): {watch_cnt} · SEO 收錄幣數: {seo_cnt}"
    )

    sent_ok = notifier.send_direct(msg)
    return {
        "ok": True,
        "sent": sent_ok,
        "usdc": usdc_bal,
        "delta_usdc": round(d_usdc, 4),
        "wsol": wsol_bal,
        "sol": sol_bal,
        "paid_24h_count": paid_24h_cnt,
        "paid_24h_usdc": paid_24h_usd,
        "today_ips": today_ips,
        "today_scans": today_scans,
        "tg_members": tg_members,
    }


def run_automated_radar_wave(
    settings: Settings,
    store: AlphaGateStore,
    engines: Any,
    social_autopost: Any,
    notifier: OwnerTelegramNotifier | None = None,
    count: int = 3,
    pause_sec: float = 35.0,
    harvest_fn: Callable[[], dict[str, Any]] | None = None,
    indexnow_fn: Callable[[], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Harvest freshest DexScreener/GeckoTerminal coins and publish an N-coin wave to X + TG + IndexNow."""
    from .trending_seo import harvest_trending_solana_tokens

    want = max(1, min(int(count or 3), 5))
    try:
        harvest_res = harvest_fn() if harvest_fn is not None else harvest_trending_solana_tokens(settings, store)
    except Exception as exc:
        harvest_res = {"harvested": 0, "error": str(exc)}

    posted_items: list[dict[str, Any]] = []
    stop_reason = ""
    for idx in range(want):
        res = social_autopost.post_next_spotlight()
        if not res.get("posted"):
            stop_reason = str(res.get("reason") or "no_candidate")
            break
        x_info = res.get("x_info") if isinstance(res.get("x_info"), dict) else {}
        tid = str(x_info.get("tweet_id") or "").strip()
        sym = str(res.get("symbol") or "TOKEN").strip().lstrip("$") or "TOKEN"
        posted_items.append(
            {
                "symbol": sym,
                "mint": str(res.get("mint") or ""),
                "x_ok": bool(res.get("x_ok")),
                "x_reply_ok": bool(res.get("x_reply_ok")),
                "tg_ok": bool(res.get("tg_ok")),
                "tweet_id": tid,
                "tweet_url": f"https://x.com/AlphaGateSol/status/{tid}" if tid else "",
                "x_error": x_info.get("error"),
            }
        )
        if idx < want - 1 and float(pause_sec or 0.0) > 0:
            time.sleep(float(pause_sec))

    try:
        idx_res = indexnow_fn() if indexnow_fn is not None else submit_indexnow_batch(settings, store)
    except Exception as exc:
        idx_res = {"ok": False, "error": str(exc)}

    if notifier is not None and posted_items:
        lines = [f"🚀 [AlphaGate 自動導流波次完成] 已連發 {len(posted_items)} 隻熱門新幣至 @AlphaGateSol & @AlphaGateAlerts:"]
        for it in posted_items:
            x_tag = "✅X" if it["x_ok"] else "⚠️X"
            r_tag = "+1樓連結" if it["x_reply_ok"] else ""
            t_tag = "✅TG" if it["tg_ok"] else "⚠️TG"
            url_part = f"\n   {it['tweet_url']}" if it["tweet_url"] else ""
            lines.append(f"• ${it['symbol']} ({x_tag}{r_tag} · {t_tag}){url_part}")
        notifier.send_direct("\n".join(lines))

    return {
        "ok": True,
        "posted_count": len(posted_items),
        "harvested": int(harvest_res.get("harvested") or 0) if isinstance(harvest_res, dict) else 0,
        "indexnow": idx_res,
        "stop_reason": stop_reason,
        "items": posted_items,
    }
