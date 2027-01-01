"""Public Paste-to-Check Solana Safety Telegram Bot (Zero-Polling HTTPS Webhook).

Strictly isolated from owner's private PolyQuant bot (@Brido341_bot).
Users DM or add this public bot to any Solana group, paste any Mint address or Pump.fun/DexScreener URL,
and instantly receive the full 6-point safety report + 1-click Buy/Sell web buttons.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable

from .config import Settings, build_partner_trade_links
from .engines import AlphaGateEngines
from .i18n import UI_STRINGS, get_ui_strings, resolve_lang
from .solana_pay import is_valid_solana_address

SOLANA_MINT_RE = re.compile(r"(?<![1-9A-HJ-NP-Za-km-z])([1-9A-HJ-NP-Za-km-z]{32,44})(?![1-9A-HJ-NP-Za-km-z])")
SIMPLE_SYM_RE = re.compile(r"^\$?([A-Za-z0-9._-]{2,16})$")


def _ssl_context() -> ssl.SSLContext:
    for candidate in ("/etc/ssl/cert.pem", "/etc/ssl/certs/ca-certificates.crt"):
        if os.path.exists(candidate):
            return ssl.create_default_context(cafile=candidate)
    return ssl.create_default_context()


def _fmt_usd(val: float) -> str:
    n = float(val or 0.0)
    if n >= 1_000_000:
        return f"${n / 1_000_000:.2f}M"
    if n >= 1_000:
        return f"${n / 1_000:.1f}K"
    return f"${n:,.2f}"


def extract_solana_mint_from_text(text: str) -> str | None:
    """Find first valid Solana Mint address anywhere in text (including pump.fun/dexscreener URLs)."""
    for match in SOLANA_MINT_RE.finditer(text or ""):
        cand = match.group(1)
        if is_valid_solana_address(cand):
            return cand
    return None


def format_tg_report_card(
    rep: dict[str, Any],
    lang: str,
    base_url: str,
    partner_links: dict[str, Any] | None = None,
) -> tuple[str, dict[str, Any]]:
    """Build concise Telegram safety report card + inline Buy/Sell, GMGN/Trojan & verification buttons."""
    norm = resolve_lang(query_lang=lang)
    ui = get_ui_strings(norm)
    guard = str(rep.get("swap_guard") or "WARN")
    emoji = "🟢" if guard == "ALLOW" else ("⚠️" if guard == "WARN" else "🚨")
    verdict = ui["verdict"].get(guard, guard)
    sym = str(rep.get("symbol") or "TOKEN")
    name = str(rep.get("name") or sym)
    mint = str(rep.get("mint") or "")
    score = int(rep.get("safety_score") or 0)
    dq = rep.get("data_quality") or {}
    unv = "⚠️ N/A (unverified)"
    mint_ok_v = dq.get("mint_verified", True)
    market_ok_v = dq.get("market_verified", True)
    mint_st = (ui["status_active"] if rep.get("mint_authority") else ui["status_revoked"]) if mint_ok_v else unv
    freeze_st = (ui["status_active"] if rep.get("freeze_authority") else ui["status_revoked"]) if mint_ok_v else unv
    slip_raw = rep.get("est_exit_slippage_bps")
    slip_s = f"{float(slip_raw) / 100.0:.2f}%" if slip_raw is not None else unv
    t10 = rep.get("top10_whales_pct")
    lp_pct = float(rep.get("lp_locked_pct") or 0.0)
    if t10 is not None:
        whales_s = f"{float(t10):.1f}% (excl. LP {lp_pct:.0f}%)" if lp_pct >= 1.0 else f"{float(t10):.1f}%"
    else:
        whales_s = "N/A" if dq.get("whales_verified") else unv
    liq_s = (
        f"{_fmt_usd(rep.get('tvl_usd', 0))} / {_fmt_usd(rep.get('volume_24h_usd', 0))}" if market_ok_v else unv
    )
    flags = list(rep.get("localized_flags") or [])

    lines = [
        f"{emoji} ${sym} ({name}) — {score}/100 [{verdict}]",
        f"CA: {mint}",
        "",
        f"• {ui['chk_program']}: {rep.get('token_program') or 'unknown'}",
        f"• {ui['chk_mint_auth']} / {ui['chk_freeze_auth']}: {mint_st} / {freeze_st}",
        f"• {ui['chk_whales']}: {whales_s}",
        f"• {ui['lbl_liquidity']} / {ui['lbl_vol24']}: {liq_s}",
        f"• {ui['chk_slippage']}: {slip_s}",
    ]
    if flags:
        lines.append("")
        for fl in flags[:4]:
            lines.append(f"⚠️ {fl}")
    else:
        lines.append("")
        lines.append(ui["no_traps_msg"])
    canon = rep.get("canonical_token")
    if isinstance(canon, dict) and canon.get("mint"):
        lines.append("")
        lines.append(
            f"🚨 Real ${canon['symbol']} (TVL {_fmt_usd(canon.get('tvl_usd', 0))} · 24h Vol {_fmt_usd(canon.get('volume_24h_usd', 0))}):\n{canon['mint']}"
        )
    lines.append("")
    lines.append("NFA / DYOR · 0.5% platform fee on AlphaGate swaps")

    base = base_url.rstrip("/")
    q_tok = urllib.parse.quote(mint or sym)
    term_url = f"{base}/{norm}?token={q_tok}"
    dossier_url = f"{base}/{norm}?token={q_tok}&unlock=1"
    blink_action_url = f"{base}/api/actions/swap?mint={q_tok}&input_token=SOL&input_amount=0.1&lang={norm}"
    blink_dial_url = f"https://dial.to/?action=solana-action:{urllib.parse.quote(blink_action_url, safe='')}"
    phantom_url = (
        f"https://phantom.app/ul/browse/{urllib.parse.quote(term_url + '&inapp=1', safe='')}"
        f"?ref={urllib.parse.quote(base, safe='')}"
    )
    buy_lbl = ui["tab_buy_tpl"].format(symbol=sym)
    sell_lbl = ui["tab_sell_tpl"]
    row1 = (
        [{"text": sell_lbl, "url": term_url}]
        if guard == "BLOCK"
        else [{"text": buy_lbl, "url": term_url}, {"text": sell_lbl, "url": term_url}]
    )
    plinks = partner_links or rep.get("partner_links") or {}
    cfg_refs = plinks.get("configured") or plinks.get("referral_codes_configured") or {}
    partner_row: list[dict[str, str]] = []
    if cfg_refs.get("gmgn"):
        partner_row.append({"text": f"⚡ GMGN ({sym})", "url": str(plinks.get("gmgn_web_url") or f"https://gmgn.ai/sol/token/{mint}")})
    if cfg_refs.get("axiom"):
        partner_row.append({"text": "💠 Axiom (-10%)", "url": str(plinks.get("axiom_web_url") or f"https://axiom.trade/t/{mint}")})
    if cfg_refs.get("trojan"):
        partner_row.append({"text": "🐴 Trojan (-10%)", "url": str(plinks.get("trojan_tg_url") or "https://t.me/solana_trojanbot")})
    if cfg_refs.get("bullx"):
        partner_row.append({"text": "🐂 BullX (-10%)", "url": str(plinks.get("bullx_web_url") or f"https://neo.bullx.io/terminal?chainId=1399811149&address={mint}")})

    rows_kb: list[list[dict[str, str]]] = (
        [[{"text": "⚡ Blink Swap (50bps)", "url": blink_dial_url}, {"text": f"👻 Phantom ({sym})", "url": phantom_url}]]
        if guard != "BLOCK"
        else [[{"text": f"👻 Phantom App ({sym})", "url": phantom_url}]]
    )
    rows_kb.append([{"text": "🔓 $0.02 Insider & Exit Dossier (0 Gas)", "url": dossier_url}])
    if isinstance(canon, dict) and canon.get("mint"):
        rows_kb.insert(
            0,
            [
                {
                    "text": f"✅ Check Real ${canon['symbol']} ({_fmt_usd(canon.get('tvl_usd', 0))} TVL)",
                    "url": f"{base}/{norm}?token={urllib.parse.quote(str(canon['mint']))}",
                }
            ],
        )
    if guard != "BLOCK" and partner_row:
        for i in range(0, len(partner_row), 2):
            rows_kb.append(partner_row[i : i + 2])
    rows_kb.append(row1)
    if mint and len(f"watch:{mint}") <= 64:
        rows_kb.append([{"text": "🔔 Watch Rug / LP Drop Alert", "callback_data": f"watch:{mint}"}])
    rows_kb.append(
        [
            {"text": "📊 DexScreener", "url": f"https://dexscreener.com/solana/{mint}"},
            {"text": "🔎 Solscan", "url": f"https://solscan.io/token/{mint}"},
        ]
    )
    markup = {"inline_keyboard": rows_kb}
    return "\n".join(lines), markup


class PublicTelegramCheckBot:
    """Webhook-driven public Solana risk checker bot (0 polling threads)."""

    def __init__(
        self,
        settings: Settings,
        engines: AlphaGateEngines,
        notifier: Any = None,
        sender_fn: Callable[[Any, str, dict[str, Any] | None], bool] | None = None,
        store: Any = None,
        admin_checker_fn: Callable[[Any, Any], bool] | None = None,
    ) -> None:
        self.settings = settings
        self.engines = engines
        self.notifier = notifier
        self._sender_fn = sender_fn
        self.store = store
        self._admin_checker_fn = admin_checker_fn
        self._ctx = _ssl_context()

    @property
    def enabled(self) -> bool:
        return bool(self.settings.public_tg_bot_token or self._sender_fn)

    @property
    def webhook_secret(self) -> str:
        if self.settings.public_tg_webhook_secret:
            return self.settings.public_tg_webhook_secret.strip()
        if self.settings.public_tg_bot_token:
            return hashlib.sha256((self.settings.public_tg_bot_token + ":ag_wh").encode("utf-8")).hexdigest()[:32]
        return ""

    def verify_secret(self, header_secret: str) -> bool:
        expected = self.webhook_secret
        if not expected:
            return True
        return hmac.compare_digest(expected, (header_secret or "").strip())

    def _api_call(self, method: str, payload: dict[str, Any]) -> dict[str, Any] | None:
        token = self.settings.public_tg_bot_token
        if not token:
            return None
        url = f"https://api.telegram.org/bot{token}/{method}"
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=8, context=self._ctx) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except Exception:
            return None

    def register_webhook(self) -> bool:
        if not self.settings.public_tg_bot_token or not self.settings.public_base_url.startswith("https://"):
            return False
        wh_url = f"{self.settings.public_base_url.rstrip('/')}/api/tg/public-webhook"
        res = self._api_call(
            "setWebhook",
            {
                "url": wh_url,
                "secret_token": self.webhook_secret,
                "allowed_updates": ["message", "callback_query"],
                "drop_pending_updates": False,
            },
        )
        self._api_call(
            "setMyCommands",
            {
                "commands": [
                    {"command": "start", "description": "Free Solana Safety Check & Safe Swap"},
                    {"command": "trending", "description": "Top 5 hot new Solana coins right now"},
                    {"command": "check", "description": "Check a token symbol or Mint address"},
                    {"command": "watch", "description": "Get alert if LP drops >35% or rug triggers"},
                    {"command": "watchlist", "description": "List your watched Solana tokens"},
                    {"command": "unwatch", "description": "Stop watching a token (or /unwatch all)"},
                    {"command": "setref", "description": "Group Admins: 50/50 GMGN & Trojan fee rev-share"},
                ]
            },
        )
        return bool(res and res.get("ok"))

    def send_message(
        self,
        chat_id: Any,
        text: str,
        reply_markup: dict[str, Any] | None = None,
        reply_to_message_id: int | None = None,
    ) -> bool:
        if self._sender_fn is not None:
            return bool(self._sender_fn(chat_id, text, reply_markup))
        payload: dict[str, Any] = {
            "chat_id": chat_id,
            "text": text,
            "disable_web_page_preview": True,
        }
        if reply_markup:
            payload["reply_markup"] = reply_markup
        if reply_to_message_id:
            payload["reply_to_message_id"] = int(reply_to_message_id)
        res = self._api_call("sendMessage", payload)
        return bool(res and res.get("ok"))

    def edit_message(
        self,
        chat_id: Any,
        message_id: int,
        text: str,
        reply_markup: dict[str, Any] | None = None,
    ) -> bool:
        if self._sender_fn is not None:
            return bool(self._sender_fn(chat_id, text, reply_markup))
        token = self.settings.public_tg_bot_token
        if not token:
            return False
        payload: dict[str, Any] = {
            "chat_id": chat_id,
            "message_id": int(message_id),
            "text": text,
            "disable_web_page_preview": True,
        }
        if reply_markup:
            payload["reply_markup"] = reply_markup
        url = f"https://api.telegram.org/bot{token}/editMessageText"
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=8, context=self._ctx) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                return bool(data and data.get("ok"))
        except urllib.error.HTTPError as exc:
            try:
                err_body = exc.read().decode("utf-8", errors="ignore")
                if exc.code == 400 and "message is not modified" in err_body.lower():
                    return True
            except Exception:
                pass
            return False
        except Exception:
            return False

    def is_group_admin(self, chat_id: Any, user_id: Any) -> bool:
        if not user_id:
            return False
        if self._admin_checker_fn is not None:
            return bool(self._admin_checker_fn(chat_id, user_id))
        res = self._api_call("getChatMember", {"chat_id": chat_id, "user_id": user_id})
        status = str(((res or {}).get("result") or {}).get("status") or "")
        return status in ("creator", "administrator")

    def _resolve_group_partner_links(self, chat_id: Any, chat_type: str, mint: str, msg_id: Any) -> dict[str, Any]:
        """50/50 affiliate button split for Telegram groups whose admin configured /setref."""
        if chat_type not in ("group", "supergroup") or self.store is None:
            return build_partner_trade_links(self.settings, mint)
        saved = self.store.kv_get(f"tg_group_ref:{chat_id}")
        if not isinstance(saved, dict) or not (saved.get("gmgn") or saved.get("trojan")):
            return build_partner_trade_links(self.settings, mint)

        g_gmgn = str(saved.get("gmgn") or "").strip()
        g_trojan = str(saved.get("trojan") or "").strip()
        # Fair 50/50 split: if admin set both codes, alternate which slot carries admin's ref vs AlphaGate's ref
        parity = int(msg_id or 0) % 2
        override: dict[str, str] = {}
        if g_gmgn and not g_trojan:
            override["gmgn"] = g_gmgn
        elif g_trojan and not g_gmgn:
            override["trojan"] = g_trojan
        elif g_gmgn and g_trojan:
            if parity == 0:
                override["gmgn"] = g_gmgn
            else:
                override["trojan"] = g_trojan
        return build_partner_trade_links(self.settings, mint, group_override=override)

    def _subscribe_watch(self, chat_id: Any, token_q: str, lang: str) -> tuple[bool, str]:
        if self.store is None:
            return False, "Watchlist store unavailable."
        try:
            rep = self.engines.quick_risk_preview(token_q, lang=lang)
        except Exception:
            return False, f"⚠️ Could not find Solana token '{token_q[:24]}'."
        res = self.store.upsert_token_watch(
            chat_id=chat_id,
            mint=rep["mint"],
            symbol=rep["symbol"],
            tvl_usd=float(rep.get("tvl_usd") or 0.0),
            price_usd=float(rep.get("price_usd") or 0.0),
            swap_guard=str(rep.get("swap_guard") or "WARN"),
            lang=lang,
            max_per_chat=5,
        )
        if not res.get("ok"):
            return False, f"⚠️ Watchlist limit reached ({res.get('limit', 5)} tokens max). Use /unwatch <symbol> first."
        return (
            True,
            f"🔔 Watching ${rep['symbol']} ({rep['safety_score']}/100 · TVL {_fmt_usd(rep.get('tvl_usd', 0))}). "
            "You'll get an instant alert if LP drops ≥35%, price crashes ≥45%, or guard turns BLOCK. (/watchlist)",
        )

    def _is_owner(self, chat_id: Any, user_id: Any) -> bool:
        owner_id = str(self.settings.telegram_chat_id or "").strip()
        if not owner_id:
            return False
        return owner_id in {str(chat_id or "").strip(), str(user_id or "").strip()}

    def _handle_owner_snipe(
        self,
        chat_id: Any,
        count: int = 3,
        reply_to_message_id: int | None = None,
        http_get_fn: Callable[[str], Any] | None = None,
    ) -> dict[str, Any]:
        if self.store is None:
            return {"handled": False, "reason": "no_store"}
        from .growth_jobs import push_manual_x_lead_pack

        res = push_manual_x_lead_pack(
            self.settings,
            self.store,
            audit_fn=lambda m: self.engines.quick_risk_preview(m, lang="en"),
            send_fn=lambda txt, mk: self.send_message(chat_id, txt, reply_markup=mk),
            count=count,
            http_get_fn=http_get_fn,
            extra_button_row=[{"text": "🎯 再抽 3 個新引流目標", "callback_data": "snipe:3"}],
        )
        if int(res.get("sent_count") or 0) == 0:
            self.send_message(
                chat_id,
                "🎯 暫時未搵到全新且符合 TVL ≥ $8K、24h 成交 ≥ $50K 嘅未發目標，隔 15–30 分鐘再按 /snipe 即可。",
                reply_to_message_id=reply_to_message_id,
            )
        return {"handled": True, "action": "owner_snipe", "sent_count": int(res.get("sent_count") or 0)}

    def handle_update(self, update: dict[str, Any]) -> dict[str, Any]:
        cb = update.get("callback_query")
        if isinstance(cb, dict):
            cb_id = cb.get("id")
            data_s = str(cb.get("data") or "").strip()
            cb_msg = cb.get("message") or {}
            chat_id = (cb_msg.get("chat") or {}).get("id")
            from_u = cb.get("from") or {}
            lang = resolve_lang(accept_language=str(from_u.get("language_code") or "en"))
            if chat_id is None:
                return {"handled": False, "reason": "cb_no_chat"}
            if data_s.startswith("watch:"):
                mint_arg = data_s.split(":", 1)[1].strip()
                ok, msg_txt = self._subscribe_watch(chat_id, mint_arg, lang)
                if cb_id and self.settings.public_tg_bot_token:
                    self._api_call("answerCallbackQuery", {"callback_query_id": cb_id, "text": msg_txt[:180], "show_alert": not ok})
                self.send_message(chat_id, msg_txt)
                return {"handled": True, "action": "cb_watch", "ok": ok, "mint": mint_arg}
            if data_s.startswith("unwatch:"):
                mint_arg = data_s.split(":", 1)[1].strip()
                removed = self.store.remove_token_watch(chat_id, mint_arg) if self.store else 0
                ack = f"🔕 Stopped watching ({removed} removed)." if removed else "Token was not in your watchlist."
                if cb_id and self.settings.public_tg_bot_token:
                    self._api_call("answerCallbackQuery", {"callback_query_id": cb_id, "text": ack[:180]})
                self.send_message(chat_id, ack)
                return {"handled": True, "action": "cb_unwatch", "removed": removed}
            if data_s.startswith("snipe:"):
                if not self._is_owner(chat_id, from_u.get("id")):
                    return {"handled": False, "reason": "not_owner"}
                raw_cnt = data_s.split(":", 1)[1].strip()
                try:
                    cnt = max(1, min(int(raw_cnt or "3"), 5))
                except ValueError:
                    cnt = 3
                if cb_id and self.settings.public_tg_bot_token:
                    self._api_call("answerCallbackQuery", {"callback_query_id": cb_id, "text": "🎯 正在掃描最新高流量新幣..."})
                return self._handle_owner_snipe(chat_id, count=cnt)
            return {"handled": False, "reason": "unknown_callback"}

        msg = update.get("message") or {}
        if not isinstance(msg, dict):
            return {"handled": False, "reason": "no_message"}
        chat = msg.get("chat") or {}
        chat_id = chat.get("id")
        if chat_id is None:
            return {"handled": False, "reason": "no_chat_id"}
        chat_type = str(chat.get("type") or "private")
        msg_id = msg.get("message_id")
        text = str(msg.get("text") or msg.get("caption") or "").strip()
        if not text:
            return {"handled": False, "reason": "empty_text"}

        from_u = msg.get("from") or {}
        lang = resolve_lang(accept_language=str(from_u.get("language_code") or "en"))
        base = self.settings.public_base_url.rstrip("/")

        low = text.lower()
        cmd = low.split()[0].split("@")[0] if low.startswith("/") else ""

        if cmd in ("/start", "/help"):
            ui = get_ui_strings(lang)
            spots = self.engines.pick_spotlight_tokens(limit=3)
            hot_line = " · ".join(f"${t['symbol']}" for t in spots)
            welcome = (
                f"⚡ AlphaGate — {ui['simple_hero_title']}\n\n"
                f"{ui['simple_hero_sub']}\n\n"
                f"🔥 Hot now: {hot_line}\n"
                "👉 Paste any Solana Mint address or Pump.fun / DexScreener link (or use /trending).\n"
                "🤝 Group Admins: Add me to your Solana group & run /setref gmgn=CODE trojan=CODE for 50/50 affiliate rev-share!"
            )
            markup = {
                "inline_keyboard": [
                    [{"text": f"⚡ Open AlphaGate ({lang})", "url": f"{base}/{lang}"}],
                    [{"text": "📢 Live Alerts (@AlphaGateAlerts)", "url": "https://t.me/AlphaGateAlerts"}],
                ]
            }
            self.send_message(chat_id, welcome, reply_markup=markup, reply_to_message_id=msg_id)
            return {"handled": True, "action": "start"}

        if cmd in ("/trending", "/hot"):
            spots = self.engines.pick_spotlight_tokens(limit=5)
            lines = ["🔥 Live Trending New Solana Coins (24h Vol):"]
            kb: list[list[dict[str, str]]] = []
            for idx, tok in enumerate(spots, 1):
                tag = "⚡ [Verified Boost] " if tok.get("is_boosted") else ""
                lines.append(f"{idx}. {tag}${tok['symbol']} — Vol {_fmt_usd(tok.get('volume_24h_usd', 0))} | TVL {_fmt_usd(tok.get('tvl_usd', 0))}")
                kb.append([{"text": f"🔍 Check & Swap ${tok['symbol']}", "url": f"{base}/{lang}?token={tok['mint']}"}])
            self.send_message(chat_id, "\n".join(lines), reply_markup={"inline_keyboard": kb}, reply_to_message_id=msg_id)
            return {"handled": True, "action": "trending", "count": len(spots)}

        if cmd in ("/snipe", "/lead", "/leads"):
            if chat_type != "private" or not self._is_owner(chat_id, from_u.get("id")):
                return {"handled": False, "reason": "not_owner"}
            parts = text.split(None, 1)
            cnt = 3
            if len(parts) > 1:
                try:
                    cnt = max(1, min(int(parts[1].strip().split()[0]), 5))
                except ValueError:
                    cnt = 3
            return self._handle_owner_snipe(chat_id, count=cnt, reply_to_message_id=msg_id)

        if cmd == "/watch":
            parts = text.split(None, 1)
            if len(parts) < 2:
                self.send_message(chat_id, "Usage: /watch <Solana Mint or Symbol> (e.g. /watch BONK)", reply_to_message_id=msg_id)
                return {"handled": True, "action": "watch_usage"}
            arg = parts[1].strip()
            tok_q = extract_solana_mint_from_text(arg) or arg.lstrip("$").split()[0]
            ok, msg_txt = self._subscribe_watch(chat_id, tok_q, lang)
            self.send_message(chat_id, msg_txt, reply_to_message_id=msg_id)
            return {"handled": True, "action": "watch", "ok": ok}

        if cmd == "/unwatch":
            if self.store is None:
                return {"handled": False, "reason": "no_store"}
            parts = text.split(None, 1)
            if len(parts) < 2:
                self.send_message(chat_id, "Usage: /unwatch <Symbol or Mint> or /unwatch all", reply_to_message_id=msg_id)
                return {"handled": True, "action": "unwatch_usage"}
            target = parts[1].strip()
            removed = self.store.remove_token_watch(chat_id, target)
            self.send_message(
                chat_id,
                f"🔕 Removed {removed} token(s) from your watchlist." if removed else f"No matching token '{target[:24]}' in watchlist.",
                reply_to_message_id=msg_id,
            )
            return {"handled": True, "action": "unwatch", "removed": removed}

        if cmd == "/watchlist":
            if self.store is None:
                return {"handled": False, "reason": "no_store"}
            watches = self.store.list_chat_watches(chat_id)
            if not watches:
                self.send_message(chat_id, "📭 Your watchlist is empty. Paste any Solana CA or run /watch <mint> to monitor LP drops.", reply_to_message_id=msg_id)
                return {"handled": True, "action": "watchlist", "count": 0}
            w_lines = ["🔔 Your Monitored Solana Tokens:"]
            for idx, w in enumerate(watches, 1):
                w_lines.append(f"{idx}. ${w['symbol']} ({w['baseline_guard']} · TVL {_fmt_usd(w['baseline_tvl'])}) — /unwatch {w['symbol']}")
            self.send_message(chat_id, "\n".join(w_lines), reply_to_message_id=msg_id)
            return {"handled": True, "action": "watchlist", "count": len(watches)}

        if cmd == "/setref":
            if chat_type not in ("group", "supergroup"):
                self.send_message(
                    chat_id,
                    "🤝 Add @AlphaGateSol_bot to your Solana Telegram group first, then run:\n/setref gmgn=YOUR_CODE trojan=YOUR_CODE",
                    reply_to_message_id=msg_id,
                )
                return {"handled": True, "action": "setref_dm_hint"}
            if not self.is_group_admin(chat_id, from_u.get("id")):
                self.send_message(chat_id, "⚠️ Only group administrators can configure /setref.", reply_to_message_id=msg_id)
                return {"handled": True, "action": "setref_denied"}
            if self.store is None:
                return {"handled": False, "reason": "no_store"}
            args_str = text.split(None, 1)[1].strip() if len(text.split(None, 1)) > 1 else ""
            if args_str.lower() in ("reset", "clear"):
                self.store.kv_set(f"tg_group_ref:{chat_id}", {})
                self.send_message(chat_id, "✅ Group referral overrides cleared.", reply_to_message_id=msg_id)
                return {"handled": True, "action": "setref_cleared"}
            parsed_refs: dict[str, str] = {}
            for tok in args_str.replace(",", " ").split():
                if "=" in tok:
                    k, v = tok.split("=", 1)
                    kl = k.strip().lower()
                    vc = "".join(c for c in v.strip() if c.isalnum() or c in ("_", "-"))[:32]
                    if kl in ("gmgn", "trojan") and vc:
                        parsed_refs[kl] = vc
            if not parsed_refs:
                self.send_message(
                    chat_id,
                    "🤝 Usage (Group Admins): /setref gmgn=YOUR_GMGN_CODE trojan=YOUR_TROJAN_CODE\n(50/50 affiliate button share on every CA pasted in this group!)",
                    reply_to_message_id=msg_id,
                )
                return {"handled": True, "action": "setref_usage"}
            parsed_refs["updated_by"] = str(from_u.get("id") or "")
            self.store.kv_set(f"tg_group_ref:{chat_id}", parsed_refs)
            summary_s = ", ".join(f"{k}={v}" for k, v in parsed_refs.items() if k in ("gmgn", "trojan"))
            self.send_message(
                chat_id,
                f"✅ Group 50/50 Affiliate Rev-Share activated ({summary_s})! Paste any Solana CA to test.",
                reply_to_message_id=msg_id,
            )
            return {"handled": True, "action": "setref_saved", "refs": parsed_refs}

        # Extract token target: explicit /check, pasted Mint (works in DMs & groups), or DM ticker
        token_q: str | None = None
        if cmd in ("/check", "/scan"):
            parts = text.split(None, 1)
            if len(parts) > 1:
                arg = parts[1].strip()
                token_q = extract_solana_mint_from_text(arg) or arg.lstrip("$").split()[0]
        else:
            mint_found = extract_solana_mint_from_text(text)
            if mint_found:
                token_q = mint_found
            elif chat_type == "private" and not text.startswith("/"):
                m = SIMPLE_SYM_RE.match(text)
                if m:
                    token_q = m.group(1)

        if not token_q:
            return {"handled": False, "reason": "ignored_chatter"}

        try:
            rep = self.engines.quick_risk_preview(token_q, lang=lang)
        except Exception:
            if chat_type == "private":
                self.send_message(
                    chat_id,
                    f"⚠️ Could not find Solana token '{token_q[:32]}'. Please paste a valid Solana Mint address.",
                    reply_to_message_id=msg_id,
                )
            return {"handled": False, "reason": "token_not_found"}

        plinks = self._resolve_group_partner_links(chat_id, chat_type, rep["mint"], msg_id)
        card_text, markup = format_tg_report_card(rep, lang=lang, base_url=base, partner_links=plinks)
        self.send_message(chat_id, card_text, reply_markup=markup, reply_to_message_id=msg_id)
        if self.notifier is not None:
            self.notifier.notify_visitor_scan(
                rep["symbol"],
                rep["swap_guard"],
                int(rep["safety_score"]),
                lang,
                f"tg:{chat_id}",
                "TelegramBot",
                via="公開 TG 查幣 Bot",
                is_auto=False,
            )
        return {"handled": True, "action": "check", "symbol": rep["symbol"], "mint": rep["mint"]}

    def run_watchlist_alert_sweep(self) -> dict[str, int]:
        """Poll watched mints and alert subscribers if LP drops >=35%, price crashes >=45%, or guard turns BLOCK."""
        if self.store is None:
            return {"mints_checked": 0, "alerts_sent": 0}
        mints = self.store.list_all_watched_mints(limit=30)
        alerts_sent = 0
        now = time.time()
        base = self.settings.public_base_url.rstrip("/")

        for mint in mints:
            try:
                rep = self.engines.quick_risk_preview(mint, lang="en")
            except Exception:
                continue
            dq = rep.get("data_quality") or {}
            if not dq.get("market_verified"):
                continue
            cur_tvl = float(rep.get("tvl_usd") or 0.0)
            cur_px = float(rep.get("price_usd") or 0.0)
            cur_guard = str(rep.get("swap_guard") or "WARN")
            sym = str(rep.get("symbol") or mint[:6])
            plinks = build_partner_trade_links(self.settings, mint)

            for w in self.store.list_watchers_for_mint(mint):
                if now - float(w.get("last_alert_at") or 0.0) < 14400.0:
                    continue
                base_tvl = float(w.get("baseline_tvl") or 0.0)
                base_px = float(w.get("baseline_price") or 0.0)
                base_guard = str(w.get("baseline_guard") or "WARN")

                tvl_drop = ((base_tvl - cur_tvl) / base_tvl * 100.0) if base_tvl >= 3000.0 else 0.0
                px_drop = ((base_px - cur_px) / base_px * 100.0) if base_px > 0.0 else 0.0
                guard_flipped = (cur_guard == "BLOCK" and base_guard != "BLOCK")

                reasons: list[str] = []
                if guard_flipped:
                    reasons.append("🚨 Guard flipped to BLOCK (critical trap detected)")
                if tvl_drop >= 35.0:
                    reasons.append(f"💧 Pool TVL dropped -{tvl_drop:.1f}% ({_fmt_usd(base_tvl)} → {_fmt_usd(cur_tvl)})")
                if px_drop >= 45.0:
                    reasons.append(f"📉 Price crashed -{px_drop:.1f}%")
                if not reasons:
                    continue

                w_lang = resolve_lang(query_lang=str(w.get("lang") or "en"))
                alert_text = (
                    f"🚨 AlphaGate Rug / Dump Alert — ${sym}\n\n"
                    + "\n".join(reasons)
                    + f"\n\nCA: {mint}\n⚡ NFA / DYOR"
                )
                kb = {
                    "inline_keyboard": [
                        [{"text": f"🏃 Emergency Sell ${sym} → SOL", "url": f"{base}/{w_lang}?token={mint}&side=SELL"}],
                        [
                            {"text": f"⚡ GMGN ({sym})", "url": plinks["gmgn_web_url"]},
                            {"text": "🐴 Trojan Bot", "url": plinks["trojan_tg_url"]},
                        ],
                        [{"text": f"🔕 Stop Watching ${sym}", "callback_data": f"unwatch:{mint}"}],
                    ]
                }
                if self.send_message(w["chat_id"], alert_text, reply_markup=kb):
                    self.store.update_watch_after_alert(w["chat_id"], mint, cur_tvl, cur_px, cur_guard)
                    alerts_sent += 1

        return {"mints_checked": len(mints), "alerts_sent": alerts_sent}


def start_watchlist_monitor(bot: PublicTelegramCheckBot, interval_sec: int = 600) -> threading.Thread:
    """Background daemon polling watched Solana tokens every 10 minutes for LP dumps or rug flips."""
    sleep_sec = max(120, int(interval_sec or 600))

    def _loop() -> None:
        time.sleep(45.0)
        while True:
            try:
                bot.run_watchlist_alert_sweep()
            except Exception:
                pass
            time.sleep(sleep_sec)

    t = threading.Thread(target=_loop, name="alphagate-tg-watchlist", daemon=True)
    t.start()
    return t
