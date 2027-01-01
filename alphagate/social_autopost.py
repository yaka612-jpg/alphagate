"""Ban-Safe Hourly X (Twitter) API v2 Free Tier & Public TG Channel Auto-Poster (0 External Deps).

Supports both OAuth 2.0 User Context (with persistent SQLite auto-refresh) and OAuth 1.0a.
Posts ORIGINAL timeline safety alerts only (never automated unsolicited @replies).
Default interval: every 2 hours (~360 posts/mo), staying safely within X Free Tier's 500 posts/mo cap.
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
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable

from .config import Settings
from .engines import AlphaGateEngines
from .public_tg_bot import PublicTelegramCheckBot, _fmt_usd, format_tg_report_card
from .store import AlphaGateStore

X_TWEETS_URL = "https://api.x.com/2/tweets"
X_OAUTH2_TOKEN_URL = "https://api.x.com/2/oauth2/token"
X_OAUTH2_AUTH_URL = "https://x.com/i/oauth2/authorize"
X_OAUTH2_SCOPES = "tweet.read tweet.write users.read offline.access"


def _ssl_context() -> ssl.SSLContext:
    for candidate in ("/etc/ssl/cert.pem", "/etc/ssl/certs/ca-certificates.crt"):
        if os.path.exists(candidate):
            return ssl.create_default_context(cafile=candidate)
    return ssl.create_default_context()


def _pct(val: str) -> str:
    return urllib.parse.quote(str(val), safe="~-._")


def extract_oauth2_client_id(token: str) -> str:
    """Extract embedded X OAuth 2.0 client_id prefix from a base64-encoded user access/refresh token."""
    raw_t = (token or "").strip()
    if not raw_t:
        return ""
    try:
        padded = raw_t + "=" * ((4 - len(raw_t) % 4) % 4)
        decoded = base64.b64decode(padded).decode("utf-8", errors="ignore")
        if ":" in decoded:
            return decoded.split(":", 1)[0].strip()
    except Exception:
        pass
    return ""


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


def x_weighted_len(text: str) -> int:
    """Compute conservative X weighted length (ASCII/Latin=1, CJK/Hangul/emoji/wide=2)."""
    total = 0
    for ch in text:
        total += 1 if ord(ch) <= 0x024F else 2
    return total


_X_RISK_NOTES: dict[str, tuple[str, str, str]] = {
    "permanent_delegate": ("Seizure risk", "沒收權限高危", "회수권한 위험"),
    "non_transferable": ("Honeypot lock", "無法賣出貔貅", "매도불가 허니팟"),
    "transfer_fee": ("Hidden tax", "隱藏轉帳稅", "숨은 세금 주의"),
    "mint_authority_active": ("Mint active", "增發權未放棄", "민트권한 활성"),
    "freeze_authority_active": ("Freeze active", "凍結權未放棄", "동결권한 활성"),
    "wash_volume_anomaly": ("Wash-vol flag", "異常刷量警示", "워시거래 주의"),
    "whale_concentration_high": ("High whale %", "莊家高度控盤", "고래 집중 주의"),
    "high_exit_slippage": ("Thin exit liq", "賣出滑點偏高", "슬리피지 높음"),
    "onchain_unverified": ("Unverified", "未能驗證", "미검증"),
    "whales_unverified": ("Holders unverified", "持倉未驗證", "보유자 미검증"),
    "market_data_unverified": ("No live market data", "池數據未驗證", "시장데이터 없음"),
    "burner_cluster_suspected": ("Split burner cluster", "疑似分倉老鼠倉", "세력 분산지갑 의심"),
    "shared_funder_cluster": ("Bundled insiders", "同源母錢包老鼠倉", "동일 자금원 번들"),
    "bundler_launcher_detected": ("Bundler launch tool", "批量發幣工具生成", "번들러 발행 도구"),
    "copycat_impersonator": ("Copycat ticker trap", "疑似同名仿盤假幣", "사칭 모방 코인 주의"),
    "dead_illiquid_pool": ("Dead illiquid pool", "極低成交死池", "거래실종 데드풀"),
    "thin_pool_liquidity": ("Thin micro-pool (<$8K)", "池淺高波動 (<$8K)", "소규모 유동성 주의"),
    "ALLOW": ("Clean on-chain", "暫無高危陷阱", "온체인 안전"),
    "WARN": ("Caution flags", "中度風險留意", "리스크 주의"),
    "BLOCK": ("High risk trap", "極高危勿亂衝", "고위험 스캠"),
}

_HEADLINE_FLAG_PRIORITY: tuple[str, ...] = (
    "permanent_delegate",
    "non_transferable",
    "copycat_impersonator",
    "freeze_authority_active",
    "mint_authority_active",
    "transfer_fee",
    "shared_funder_cluster",
    "burner_cluster_suspected",
    "bundler_launcher_detected",
    "whale_concentration_high",
    "wash_volume_anomaly",
    "dead_illiquid_pool",
    "high_exit_slippage",
    "thin_pool_liquidity",
    "onchain_unverified",
    "whales_unverified",
    "market_data_unverified",
)


def pick_headline_flag(flags: list[str] | None, guard: str) -> str:
    """Select the highest-signal contract/forensic risk flag for social headlines over generic liquidity notes."""
    flag_set = set(flags or [])
    for key in _HEADLINE_FLAG_PRIORITY:
        if key in flag_set and key in _X_RISK_NOTES:
            return key
    for key in (flags or []):
        if key in _X_RISK_NOTES:
            return key
    return guard if guard in _X_RISK_NOTES else "WARN"


def build_radar_monetization_links(mint_or_sym: str, lang: str, base_url: str) -> dict[str, str]:
    """Build 50 bps Jupiter Safe Swap Blink URL + $0.02 Gasless Deep Dossier URL + Phantom deep link."""
    base = base_url.rstrip("/")
    norm = (lang or "en").strip() or "en"
    q_tok = urllib.parse.quote((mint_or_sym or "").strip())
    blink_action_url = f"{base}/api/actions/swap?mint={q_tok}&input_token=SOL&input_amount=0.1&lang={norm}"
    blink_dial_url = f"https://dial.to/?action=solana-action:{urllib.parse.quote(blink_action_url, safe='')}"
    dossier_unlock_url = f"{base}/{norm}?token={q_tok}&unlock=1"
    terminal_swap_url = f"{base}/{norm}?token={q_tok}"
    phantom_deep_url = (
        f"https://phantom.app/ul/browse/{urllib.parse.quote(terminal_swap_url + '&inapp=1', safe='')}"
        f"?ref={urllib.parse.quote(base, safe='')}"
    )
    return {
        "blink_action_url": blink_action_url,
        "blink_dial_url": blink_dial_url,
        "dossier_unlock_url": dossier_unlock_url,
        "terminal_swap_url": terminal_swap_url,
        "phantom_deep_url": phantom_deep_url,
    }


def format_x_radar_links_reply(rep: dict[str, Any], base_url: str) -> str:
    """Format a 1st-floor X self-reply attaching 50 bps Jupiter Safe Swap Blink + $0.02 Deep Dossier links."""
    guard = str(rep.get("swap_guard") or "WARN")
    sym = str(rep.get("symbol") or "TOKEN").strip().lstrip("$") or "TOKEN"
    mint = str(rep.get("mint") or "").strip()
    links = build_radar_monetization_links(mint or sym, "en", base_url)
    # X API v2 enforces max 1 cashtag ($SYMBOL) per post; use plain {sym} on any second mention
    if guard == "BLOCK":
        return (
            f"🚨 ${sym} flagged HIGH RISK — Safe Buy Blink disabled.\n\n"
            f"🕵️ Expose hidden {sym} insider bundle wallets & 500–10K USD net exit table (0.02 USDC · 0 SOL gas):\n"
            f"{links['dossier_unlock_url']}\n\n"
            f"NFA / DYOR"
        )
    return (
        f"🕵️ Expose hidden ${sym} insider bundle wallets & 500–10K USD net exit table (0.02 USDC · 0 SOL gas):\n"
        f"{links['dossier_unlock_url']}\n\n"
        f"⚡ 1-Click {sym} Safe Swap Blink (0.5% Jupiter fee):\n"
        f"{links['blink_dial_url']}"
    )


def format_x_spotlight_post(rep: dict[str, Any], base_url: str, include_links: bool = False) -> str:
    """Format a clean trilingual (EN + 繁中 + KR) X post with optional inline Blink + $0.02 Dossier links."""
    guard = str(rep.get("swap_guard") or "WARN")
    emoji = "🟢" if guard == "ALLOW" else ("⚠️" if guard == "WARN" else "🚨")
    sym = str(rep.get("symbol") or "TOKEN").strip().lstrip("$") or "TOKEN"
    mint = str(rep.get("mint") or "").strip()
    score = int(rep.get("safety_score") or 0)
    mint_ok = "✅" if not rep.get("mint_authority") else "⚠️"
    freeze_ok = "✅" if not rep.get("freeze_authority") else "⚠️"
    slip_pct = float(rep.get("est_exit_slippage_bps") or 0.0) / 100.0
    tvl_s = _fmt_usd(rep.get("tvl_usd", 0.0))
    vol_s = _fmt_usd(rep.get("volume_24h_usd", 0.0))

    flags = list(rep.get("risk_flag_keys") or [])
    top_key = pick_headline_flag(flags, guard)
    en_note, zh_note, ko_note = _X_RISK_NOTES.get(top_key, _X_RISK_NOTES["WARN"])

    if include_links:
        links = build_radar_monetization_links(mint or sym, "en", base_url)
        lines = [
            f"{emoji} ${sym[:12]} · Solana Audit {score}/100 ({guard})",
            f"TVL {tvl_s} | Vol {vol_s} | Mint {mint_ok} Freeze {freeze_ok} | {en_note}",
            f"CA: {mint}",
        ]
        if guard != "BLOCK":
            lines.append(f"⚡ Blink Swap (0.5%): {links['blink_dial_url']}")
        lines.append(f"🔓 $0.02 Dossier: {links['dossier_unlock_url']}")
        return "\n".join(lines)

    def _render(display_sym: str, spaced: bool = True) -> str:
        sep = "\n\n" if spaced else "\n"
        # Strictly zero HTTP URLs or domain strings so X bills the plain-text rate (~$0.02 vs $0.20 link tax)
        return (
            f"{emoji} ${display_sym} · Solana Audit Score {score}/100"
            f"{sep}"
            f"TVL {tvl_s} | Vol {vol_s}\n"
            f"Mint {mint_ok} | Freeze {freeze_ok} | Slip {slip_pct:.1f}%"
            f"{sep}"
            f"EN: {en_note}\n"
            f"繁: {zh_note}\n"
            f"KR: {ko_note}"
            f"{sep}"
            f"CA: {mint}"
            f"{sep}"
            f"TG Bot: AlphaGateSol_bot · Link in Bio · NFA/DYOR"
        )

    text = _render(sym, spaced=True)
    if x_weighted_len(text) > 276:
        text = _render(sym[:12], spaced=True)
    if x_weighted_len(text) > 276:
        text = _render(sym[:10], spaced=False)
    return text


def format_tg_channel_post(rep: dict[str, Any], base_url: str) -> tuple[str, dict[str, Any]]:
    """Build rich trilingual (EN/繁/KR) Telegram channel alert card with 50 bps Blink + $0.02 Dossier buttons."""
    guard = str(rep.get("swap_guard") or "WARN")
    emoji = "🟢" if guard == "ALLOW" else ("⚠️" if guard == "WARN" else "🚨")
    sym = str(rep.get("symbol") or "TOKEN").strip().lstrip("$") or "TOKEN"
    name = str(rep.get("name") or sym).strip()
    mint = str(rep.get("mint") or "").strip()
    score = int(rep.get("safety_score") or 0)
    mint_ok = "✅ Revoked" if not rep.get("mint_authority") else "⚠️ Active"
    freeze_ok = "✅ Revoked" if not rep.get("freeze_authority") else "⚠️ Active"
    whales = float(rep.get("top10_whales_pct") or 0.0)
    slip_pct = float(rep.get("est_exit_slippage_bps") or 0.0) / 100.0
    tvl_s = _fmt_usd(rep.get("tvl_usd", 0.0))
    vol_s = _fmt_usd(rep.get("volume_24h_usd", 0.0))
    prog = str(rep.get("token_program") or "spl-token")

    flags = list(rep.get("risk_flag_keys") or [])
    top_key = pick_headline_flag(flags, guard)
    en_note, zh_note, ko_note = _X_RISK_NOTES.get(top_key, _X_RISK_NOTES["WARN"])

    text = (
        f"{emoji} ${sym} ({name}) · Solana Audit Score {score}/100\n\n"
        f"• Program: {prog}\n"
        f"• TVL: {tvl_s} | 24h Vol: {vol_s}\n"
        f"• Mint: {mint_ok} | Freeze: {freeze_ok}\n"
        f"• Top-10 Whales: {whales:.1f}% | Exit Slip ($5K): {slip_pct:.1f}%\n\n"
        f"EN: {en_note}\n"
        f"繁: {zh_note}\n"
        f"KR: {ko_note}\n\n"
        f"CA: {mint}\n\n"
        f"⚠️ NFA / DYOR · AlphaGate swaps include a 0.5% platform fee / 經 AlphaGate Swap 收 0.5% 平台費"
    )

    base = base_url.rstrip("/")
    links = build_radar_monetization_links(mint or sym, "en", base)
    term_url = f"{base}/?token={urllib.parse.quote(mint or sym)}"
    dossier_url = f"{base}/?token={urllib.parse.quote(mint or sym)}&unlock=1"
    phantom_url = (
        f"https://phantom.app/ul/browse/{urllib.parse.quote(term_url + '&inapp=1', safe='')}"
        f"?ref={urllib.parse.quote(base, safe='')}"
    )
    row1 = (
        [{"text": "🏃 Sell / 逃生賣出", "url": term_url}]
        if guard == "BLOCK"
        else [
            {"text": f"🟢 Buy ${sym} / 安全買入", "url": term_url},
            {"text": "🏃 Sell / 逃生賣出", "url": term_url},
        ]
    )
    plinks = rep.get("partner_links") or {}
    cfg_refs = plinks.get("configured") or plinks.get("referral_codes_configured") or {}
    partner_row: list[dict[str, str]] = []
    if cfg_refs.get("axiom"):
        partner_row.append({"text": "💠 Axiom (-10% 費)", "url": str(plinks.get("axiom_web_url") or f"https://axiom.trade/t/{mint}")})
    if cfg_refs.get("trojan"):
        partner_row.append({"text": "🐴 Trojan (-10% 費)", "url": str(plinks.get("trojan_tg_url") or "https://t.me/solana_trojanbot")})
    if cfg_refs.get("gmgn"):
        partner_row.append({"text": f"⚡ GMGN 看線買入 ${sym}", "url": str(plinks.get("gmgn_web_url") or f"https://gmgn.ai/sol/token/{mint}")})
    if cfg_refs.get("bullx"):
        partner_row.append({"text": "🐂 BullX (-10% 費)", "url": str(plinks.get("bullx_web_url") or f"https://neo.bullx.io/terminal?chainId=1399811149&address={mint}")})

    kb_rows: list[list[dict[str, str]]] = []
    if guard != "BLOCK":
        kb_rows.append(
            [
                {"text": "⚡ Safe Swap Blink (50bps)", "url": links["blink_dial_url"]},
                {"text": f"👻 Phantom (${sym})", "url": phantom_url},
            ]
        )
    else:
        kb_rows.append([{"text": f"👻 Phantom App 一鍵逃生 (${sym})", "url": phantom_url}])

    kb_rows.append([{"text": "🔓 $0.02 免 Gas 莊家老鼠倉深度報告 (Dossier)", "url": dossier_url}])

    if guard != "BLOCK" and partner_row:
        for i in range(0, len(partner_row), 2):
            kb_rows.append(partner_row[i : i + 2])
    kb_rows.append(row1)
    kb_rows.append(
        [
            {"text": "🤖 Check Any Coin Bot", "url": "https://t.me/AlphaGateSol_bot"},
            {"text": "📊 DexScreener", "url": f"https://dexscreener.com/solana/{mint}"},
        ]
    )
    markup = {"inline_keyboard": kb_rows}
    return text, markup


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
        self.last_x_info: dict[str, Any] = {}

    @property
    def _has_oauth1(self) -> bool:
        s = self.settings
        return bool(s.x_api_key and s.x_api_secret and s.x_access_token and s.x_access_secret)

    @property
    def _has_oauth2(self) -> bool:
        s = self.settings
        if s.x_oauth2_access_token or s.x_oauth2_refresh_token:
            return True
        return bool(self.store.kv_get("x_oauth2"))

    @property
    def x_enabled(self) -> bool:
        if self._x_poster_fn is not None:
            return True
        return self._has_oauth2 or self._has_oauth1

    @property
    def tg_channel_enabled(self) -> bool:
        return bool(self.settings.public_tg_channel_id and self.public_tg_bot and self.public_tg_bot.enabled)

    @property
    def enabled(self) -> bool:
        return self.x_enabled or self.tg_channel_enabled

    def _get_oauth2_state(self) -> dict[str, Any]:
        s = self.settings
        saved = self.store.kv_get("x_oauth2")
        if (
            isinstance(saved, dict)
            and saved.get("access_token")
            and (saved.get("source") == "pkce" or saved.get("seed_hash") == "pkce")
        ):
            return saved
        seed_src = (s.x_oauth2_refresh_token or s.x_oauth2_access_token or "").strip()
        seed_hash = hashlib.sha256(seed_src.encode("utf-8")).hexdigest()[:16] if seed_src else ""
        if isinstance(saved, dict) and (not seed_hash or saved.get("seed_hash") == seed_hash):
            return saved
        if seed_src:
            cid = s.x_oauth2_client_id or extract_oauth2_client_id(s.x_oauth2_access_token or s.x_oauth2_refresh_token)
            state = {
                "source": "env",
                "seed_hash": seed_hash,
                "client_id": cid,
                "access_token": s.x_oauth2_access_token,
                "refresh_token": s.x_oauth2_refresh_token,
                "expires_at": time.time() + 6600.0,
            }
            self.store.kv_set("x_oauth2", state)
            return state
        return {}

    def create_pkce_authorize_url(self) -> str:
        """Create a one-time OAuth 2.0 PKCE authorization URL requesting tweet.write + offline.access."""
        cid = self.settings.x_oauth2_client_id.strip()
        if not cid:
            raise ValueError("X_OAUTH2_CLIENT_ID is not configured.")
        state = secrets.token_urlsafe(24)
        verifier = secrets.token_urlsafe(48)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).decode("ascii").rstrip("=")
        redirect_uri = f"{self.settings.public_base_url.rstrip('/')}/callback"
        self.store.kv_set(
            "x_oauth2_pending",
            {
                "state": state,
                "code_verifier": verifier,
                "redirect_uri": redirect_uri,
                "expires_at": time.time() + 1800.0,
            },
        )
        qs = urllib.parse.urlencode(
            {
                "response_type": "code",
                "client_id": cid,
                "redirect_uri": redirect_uri,
                "scope": X_OAUTH2_SCOPES,
                "state": state,
                "code_challenge": challenge,
                "code_challenge_method": "S256",
            }
        )
        return f"{X_OAUTH2_AUTH_URL}?{qs}"

    def complete_pkce_callback(self, state: str, code: str) -> tuple[bool, str]:
        """Validate one-time state, exchange authorization code for tokens, and persist in SQLite."""
        pending = self.store.kv_get("x_oauth2_pending")
        if not isinstance(pending, dict) or not pending.get("state"):
            return False, "No active OAuth authorization session."
        if time.time() >= float(pending.get("expires_at") or 0.0):
            self.store.kv_set("x_oauth2_pending", {})
            return False, "OAuth authorization session expired."
        if not hmac.compare_digest(str(pending["state"]), str(state or "").strip()):
            return False, "Invalid OAuth state token."
        if not (code or "").strip():
            return False, "Missing authorization code."

        # Strictly consume one-time nonce before token exchange
        self.store.kv_set("x_oauth2_pending", {})
        cid = self.settings.x_oauth2_client_id.strip()
        if not cid:
            return False, "X_OAUTH2_CLIENT_ID is not configured."

        form_body = urllib.parse.urlencode(
            {
                "code": code.strip(),
                "grant_type": "authorization_code",
                "client_id": cid,
                "redirect_uri": str(pending["redirect_uri"]),
                "code_verifier": str(pending["code_verifier"]),
            }
        ).encode("utf-8")
        hdrs = {
            "Content-Type": "application/x-www-form-urlencoded",
            "User-Agent": "AlphaGate/1.0",
        }
        if self.settings.x_oauth2_client_secret:
            basic = base64.b64encode(
                f"{cid}:{self.settings.x_oauth2_client_secret.strip()}".encode("utf-8")
            ).decode("ascii")
            hdrs["Authorization"] = f"Basic {basic}"

        req = urllib.request.Request(X_OAUTH2_TOKEN_URL, data=form_body, headers=hdrs, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=12, context=self._ctx) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            try:
                err_txt = exc.read().decode("utf-8", errors="ignore")[:240]
            except Exception:
                err_txt = str(exc)
            return False, f"X token exchange failed (HTTP {exc.code}): {err_txt}"
        except Exception as exc:
            return False, f"X token exchange error: {exc}"

        new_at = str(data.get("access_token") or "").strip()
        new_rt = str(data.get("refresh_token") or "").strip()
        exp_in = int(data.get("expires_in") or 7200)
        scope = str(data.get("scope") or "")
        if not new_at:
            return False, "X did not return an access_token."

        self.store.kv_set(
            "x_oauth2",
            {
                "source": "pkce",
                "seed_hash": "pkce",
                "client_id": cid,
                "access_token": new_at,
                "refresh_token": new_rt,
                "scope": scope,
                "expires_at": time.time() + max(300, exp_in - 180),
            },
        )
        return True, f"Authorized scopes: {scope}"

    def refresh_oauth2_token(self) -> tuple[bool, str]:
        state = self._get_oauth2_state()
        rt = str(state.get("refresh_token") or "").strip()
        cid = str(state.get("client_id") or self.settings.x_oauth2_client_id or extract_oauth2_client_id(rt)).strip()
        if not rt or not cid:
            return False, "missing_refresh_token_or_client_id"

        form_body = urllib.parse.urlencode(
            {"grant_type": "refresh_token", "refresh_token": rt, "client_id": cid}
        ).encode("utf-8")

        attempts: list[dict[str, str]] = []
        if self.settings.x_oauth2_client_secret:
            basic = base64.b64encode(f"{cid}:{self.settings.x_oauth2_client_secret}".encode("utf-8")).decode("ascii")
            attempts.append({"Authorization": f"Basic {basic}"})
        attempts.append({})

        last_err = "refresh_failed"
        for extra_hdr in attempts:
            hdrs = {
                "Content-Type": "application/x-www-form-urlencoded",
                "User-Agent": "AlphaGate/1.0",
                **extra_hdr,
            }
            req = urllib.request.Request(X_OAUTH2_TOKEN_URL, data=form_body, headers=hdrs, method="POST")
            try:
                with urllib.request.urlopen(req, timeout=10, context=self._ctx) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                new_at = str(data.get("access_token") or "").strip()
                new_rt = str(data.get("refresh_token") or rt).strip()
                exp_in = int(data.get("expires_in") or 7200)
                if new_at:
                    new_state = {
                        "source": state.get("source") or ("pkce" if state.get("seed_hash") == "pkce" else "env"),
                        "seed_hash": state.get("seed_hash", ""),
                        "client_id": cid,
                        "access_token": new_at,
                        "refresh_token": new_rt,
                        "scope": state.get("scope", ""),
                        "expires_at": time.time() + max(300, exp_in - 180),
                    }
                    self.store.kv_set("x_oauth2", new_state)
                    return True, "refreshed"
            except urllib.error.HTTPError as exc:
                try:
                    last_err = f"HTTP {exc.code}: {exc.read().decode('utf-8', errors='ignore')[:180]}"
                except Exception:
                    last_err = f"HTTP {exc.code}"
            except Exception as exc:
                last_err = str(exc)
        return False, last_err

    def _send_tweet_request(
        self,
        auth_header: str,
        text: str,
        reply_to_tweet_id: str | None = None,
    ) -> tuple[bool, int, dict[str, Any]]:
        payload: dict[str, Any] = {"text": text}
        if reply_to_tweet_id:
            payload["reply"] = {"in_reply_to_tweet_id": str(reply_to_tweet_id)}
        req = urllib.request.Request(
            X_TWEETS_URL,
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Authorization": auth_header,
                "Content-Type": "application/json",
                "User-Agent": "AlphaGate/1.0",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=10, context=self._ctx) as resp:
                body = json.loads(resp.read().decode("utf-8"))
                return True, resp.status, body
        except urllib.error.HTTPError as exc:
            try:
                err_txt = exc.read().decode("utf-8", errors="ignore")[:240]
            except Exception:
                err_txt = str(exc)
            return False, exc.code, {"error": err_txt}
        except Exception as exc:
            return False, 0, {"error": str(exc)}

    def post_to_x(self, text: str, reply_to_tweet_id: str | None = None) -> bool:
        if self._x_poster_fn is not None:
            ok = bool(self._x_poster_fn(text))
            self.last_x_info = {"mode": "mock", "ok": ok, "tweet_id": "mock_tweet_123"}
            return ok
        if not self.x_enabled:
            return False

        # Mode A: OAuth 2.0 User Context Bearer + Auto-Refresh
        if self._has_oauth2:
            state = self._get_oauth2_state()
            if state.get("refresh_token") and time.time() >= float(state.get("expires_at") or 0.0):
                self.refresh_oauth2_token()
                state = self._get_oauth2_state()
            at = str(state.get("access_token") or "").strip()
            if at:
                ok, code, body = self._send_tweet_request(f"Bearer {at}", text, reply_to_tweet_id=reply_to_tweet_id)
                if not ok and code == 401 and state.get("refresh_token"):
                    ref_ok, _ = self.refresh_oauth2_token()
                    if ref_ok:
                        state = self._get_oauth2_state()
                        at2 = str(state.get("access_token") or "").strip()
                        if at2:
                            ok, code, body = self._send_tweet_request(
                                f"Bearer {at2}", text, reply_to_tweet_id=reply_to_tweet_id
                            )
                self.last_x_info = {
                    "mode": "oauth2",
                    "status": code,
                    "tweet_id": ((body.get("data") or {}).get("id") if isinstance(body, dict) else None),
                    "error": body.get("error") if not ok else None,
                }
                if ok:
                    return True
                if not self._has_oauth1:
                    return False

        # Mode B: OAuth 1.0a
        if self._has_oauth1:
            s = self.settings
            auth_hdr = build_oauth1_auth_header(
                "POST",
                X_TWEETS_URL,
                s.x_api_key,
                s.x_api_secret,
                s.x_access_token,
                s.x_access_secret,
            )
            ok, code, body = self._send_tweet_request(auth_hdr, text, reply_to_tweet_id=reply_to_tweet_id)
            self.last_x_info = {
                "mode": "oauth1",
                "status": code,
                "tweet_id": ((body.get("data") or {}).get("id") if isinstance(body, dict) else None),
                "error": body.get("error") if not ok else None,
            }
            return ok
        return False

    def _delete_tweet_request(
        self,
        auth_header: str,
        tweet_id: str,
    ) -> tuple[bool, int, dict[str, Any]]:
        url = f"{X_TWEETS_URL}/{str(tweet_id).strip()}"
        req = urllib.request.Request(
            url,
            headers={
                "Authorization": auth_header,
                "User-Agent": "AlphaGate/1.0",
            },
            method="DELETE",
        )
        try:
            with urllib.request.urlopen(req, timeout=10, context=self._ctx) as resp:
                body = json.loads(resp.read().decode("utf-8"))
                deleted = bool((body.get("data") or {}).get("deleted", True)) if isinstance(body, dict) else True
                return deleted, resp.status, body
        except urllib.error.HTTPError as exc:
            try:
                err_txt = exc.read().decode("utf-8", errors="ignore")[:240]
            except Exception:
                err_txt = str(exc)
            return False, exc.code, {"error": err_txt}
        except Exception as exc:
            return False, 0, {"error": str(exc)}

    def delete_from_x(self, tweet_id: str) -> bool:
        tid = str(tweet_id or "").strip()
        if not tid or not self.x_enabled:
            return False
        if self._x_poster_fn is not None:
            self.last_x_info = {"mode": "mock", "ok": True, "deleted_id": tid}
            return True

        # Mode A: OAuth 2.0 User Context Bearer + Auto-Refresh
        if self._has_oauth2:
            state = self._get_oauth2_state()
            if state.get("refresh_token") and time.time() >= float(state.get("expires_at") or 0.0):
                self.refresh_oauth2_token()
                state = self._get_oauth2_state()
            at = str(state.get("access_token") or "").strip()
            if at:
                ok, code, body = self._delete_tweet_request(f"Bearer {at}", tid)
                if not ok and code == 401 and state.get("refresh_token"):
                    ref_ok, _ = self.refresh_oauth2_token()
                    if ref_ok:
                        state = self._get_oauth2_state()
                        at2 = str(state.get("access_token") or "").strip()
                        if at2:
                            ok, code, body = self._delete_tweet_request(f"Bearer {at2}", tid)
                self.last_x_info = {
                    "mode": "oauth2",
                    "status": code,
                    "deleted_id": tid if ok else None,
                    "error": body.get("error") if not ok else None,
                }
                if ok:
                    return True
                if not self._has_oauth1:
                    return False

        # Mode B: OAuth 1.0a fallback
        if self._has_oauth1:
            s = self.settings
            url = f"{X_TWEETS_URL}/{tid}"
            auth_hdr = build_oauth1_auth_header(
                "DELETE",
                url,
                s.x_api_key,
                s.x_api_secret,
                s.x_access_token,
                s.x_access_secret,
            )
            ok, code, body = self._delete_tweet_request(auth_hdr, tid)
            self.last_x_info = {
                "mode": "oauth1",
                "status": code,
                "deleted_id": tid if ok else None,
                "error": body.get("error") if not ok else None,
            }
            return ok
        return False

    def post_next_spotlight(self, min_x_volume_usd: float = 25_000.0) -> dict[str, Any]:
        if not self.enabled:
            return {"posted": False, "reason": "disabled"}

        candidates = self.engines.pick_spotlight_tokens(limit=18)
        verified_pool: list[tuple[tuple[int, float], dict[str, Any], dict[str, Any]]] = []
        audited = 0
        juicy_flags = {
            "copycat_impersonator",
            "shared_funder_cluster",
            "burner_cluster_suspected",
            "bundler_launcher_detected",
            "permanent_delegate",
            "transfer_fee",
            "whale_concentration_high",
            "mint_authority_active",
            "freeze_authority_active",
        }
        for item in candidates:
            mint = str(item.get("mint") or "").strip()
            if not mint or mint == "So11111111111111111111111111111111111111112":
                continue
            sym_key = str(item.get("symbol") or "").strip().lstrip("$").upper()
            if self.store.cache_get(f"autoposted:{mint}"):
                continue
            if sym_key and self.store.cache_get(f"autoposted_sym:{sym_key}"):
                continue
            max_audit = 10 if (item.get("is_new_pool") or item.get("is_boosted")) else 5
            if audited >= max_audit:
                break
            audited += 1
            try:
                cand_rep = self.engines.quick_risk_preview(mint, lang="en")
            except Exception:
                continue
            # Never publish a coin whose on-chain / holder / market data could not be verified
            if not (cand_rep.get("data_quality") or {}).get("fully_verified"):
                continue
            rep_sym_key = str(cand_rep.get("symbol") or "").strip().upper()
            if rep_sym_key and self.store.cache_get(f"autoposted_sym:{rep_sym_key}"):
                continue
            vol = float(cand_rep.get("volume_24h_usd") or 0.0)
            flags = set(cand_rep.get("risk_flag_keys") or [])
            has_juicy = bool(flags & juicy_flags)
            rank_score = vol * (2.5 if (has_juicy and vol >= 10_000.0) else 1.0) + (25_000.0 if has_juicy else 0.0)
            is_fresh = 1 if (item.get("is_new_pool") or item.get("is_boosted")) else 0
            verified_pool.append(((is_fresh, rank_score), item, cand_rep))

        if not verified_pool:
            return {"posted": False, "reason": "no_fully_verified_candidate"}

        verified_pool.sort(key=lambda entry: entry[0], reverse=True)
        _, chosen, rep = verified_pool[0]

        mint = str(chosen["mint"])
        rep_sym = str(rep.get("symbol") or chosen.get("symbol") or "").strip().upper()
        # 7-day mint dedup + 3-day symbol dedup prevents repeating yesterday's coins on X & TG
        self.store.cache_set(f"autoposted:{mint}", True, ttl_sec=604800.0)
        if rep_sym:
            self.store.cache_set(f"autoposted_sym:{rep_sym}", True, ttl_sec=259200.0)

        x_ok = False
        x_reply_ok = False
        x_skipped_low_vol = False
        tg_ok = False
        parent_x_info: dict[str, Any] = {}
        link_mode = str(getattr(self.settings, "x_radar_link_mode", "bio") or "bio").strip().lower()
        x_text = format_x_spotlight_post(rep, self.settings.public_base_url, include_links=(link_mode == "inline"))
        chosen_vol = float(rep.get("volume_24h_usd") or 0.0)
        if self.x_enabled:
            if chosen_vol < float(min_x_volume_usd or 0.0):
                x_skipped_low_vol = True
            else:
                x_ok = self.post_to_x(x_text)
                parent_x_info = dict(self.last_x_info)
                if x_ok and link_mode == "reply":
                    parent_tid = str(parent_x_info.get("tweet_id") or "").strip() or None
                    reply_txt = format_x_radar_links_reply(rep, self.settings.public_base_url)
                    x_reply_ok = self.post_to_x(reply_txt, reply_to_tweet_id=parent_tid)
                    if not x_reply_ok and self.last_x_info.get("error"):
                        parent_x_info["reply_error"] = self.last_x_info.get("error")
        if self.tg_channel_enabled and self.public_tg_bot is not None:
            card_text, markup = format_tg_channel_post(rep, base_url=self.settings.public_base_url)
            tg_ok = self.public_tg_bot.send_message(self.settings.public_tg_channel_id, card_text, reply_markup=markup)

        if x_ok or tg_ok:
            self.store.kv_set("last_autopost_ts", {"ts": time.time(), "symbol": rep["symbol"]})

        return {
            "posted": bool(x_ok or tg_ok),
            "symbol": rep["symbol"],
            "mint": mint,
            "x_ok": x_ok,
            "x_reply_ok": x_reply_ok,
            "x_skipped_low_vol": x_skipped_low_vol,
            "x_info": parent_x_info or dict(self.last_x_info),
            "tg_ok": tg_ok,
            "x_text": x_text,
        }


def start_social_autoposter(poster: SocialAutoPoster, interval_sec: int = 7200) -> threading.Thread:
    """Start lightweight daemon thread posting 1 trending coin alert every interval_sec."""
    sleep_sec = max(1800, int(interval_sec or 7200))

    def _loop() -> None:
        time.sleep(25.0)
        try:
            last_state = poster.store.kv_get("last_autopost_ts") or {}
            last_ts = float(last_state.get("ts") or 0.0) if isinstance(last_state, dict) else 0.0
            elapsed = time.time() - last_ts
            if last_ts > 0.0 and elapsed < (sleep_sec * 0.85):
                wait_rem = max(30.0, float(sleep_sec) - elapsed)
                print(
                    f"[autopost] restart cooldown active ({int(elapsed)}s since last post); waiting {int(wait_rem)}s",
                    flush=True,
                )
                time.sleep(wait_rem)
        except Exception:
            pass
        while True:
            try:
                res = poster.post_next_spotlight()
                print(
                    f"[autopost] posted={res.get('posted')} symbol={res.get('symbol')} "
                    f"x_ok={res.get('x_ok')} x_reply_ok={res.get('x_reply_ok')} tg_ok={res.get('tg_ok')} reason={res.get('reason', '')}",
                    flush=True,
                )
            except Exception as exc:
                print(f"[autopost] error={exc}", flush=True)
            time.sleep(float(sleep_sec))

    t = threading.Thread(target=_loop, name="alphagate-social-autopost", daemon=True)
    t.start()
    return t
