"""Non-blocking 1-way Telegram Owner Usage & Revenue Notifier (never calls getUpdates)."""

from __future__ import annotations

import json
import os
import queue
import ssl
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from typing import Any, Callable

from .config import Settings

_IGNORED_IPS = {"", "127.0.0.1", "::1", "localhost", "70.34.214.8", "unknown"}
_BOT_UA_TOKENS = (
    "googlebot",
    "bingbot",
    "bingpreview",
    "adidxbot",
    "applebot",
    "twitterbot",
    "telegrambot",
    "discordbot",
    "slackbot",
    "whatsapp",
    "facebookexternalhit",
    "meta-externalagent",
    "seznambot",
    "yeti",
    "naver",
    "indexnow",
    "ahrefsbot",
    "semrushbot",
    "yandex",
    "baiduspider",
    "bytespider",
    "petalbot",
    "uptimerobot",
    "glama",
    "duckduckbot",
    "mj12bot",
    "dotbot",
    "headlesschrome",
    "x402lint",
    "crawler",
    "spider",
)


def _ssl_context() -> ssl.SSLContext:
    for candidate in ("/etc/ssl/cert.pem", "/etc/ssl/certs/ca-certificates.crt"):
        if os.path.exists(candidate):
            return ssl.create_default_context(cafile=candidate)
    return ssl.create_default_context()


def _mask_ip(ip: str) -> str:
    s = (ip or "").strip()
    parts = s.split(".")
    if len(parts) == 4:
        return f"{parts[0]}.{parts[1]}.{parts[2]}.*"
    return s[:16] or "unknown"


def _short_ua(ua: str) -> str:
    low = (ua or "").lower()
    if not low:
        return "API/Agent"
    if "iphone" in low or "android" in low or "mobile" in low:
        return "Mobile"
    if "chrome" in low or "safari" in low or "firefox" in low or "mozilla" in low:
        return "Browser"
    if "python" in low or "curl" in low or "node" in low or "httpx" in low:
        return "Script/Agent"
    return ua.strip()[:24]


class OwnerTelegramNotifier:
    """Sends concise 1-way Telegram alerts to owner when real users/agents use AlphaGate."""

    def __init__(
        self,
        settings: Settings,
        sender_fn: Callable[[str], bool] | None = None,
    ) -> None:
        self.settings = settings
        self._sender_fn = sender_fn
        self._ctx = _ssl_context()
        self._lock = threading.Lock()
        self._cooldowns: dict[str, float] = {}
        self._unique_ips: dict[str, set[str]] = {}
        self._hour_bucket: int = 0
        self._free_alerts_this_hour: int = 0
        self.last_reply_markup: dict[str, Any] | None = None
        self.last_message_id: int | None = None
        self._queue: queue.Queue[str] | None = None

        if self._sender_fn is None and self.enabled:
            self._queue = queue.Queue(maxsize=128)
            t = threading.Thread(target=self._worker, name="alphagate-tg-notify", daemon=True)
            t.start()

    @property
    def enabled(self) -> bool:
        if self._sender_fn is not None:
            return True
        return bool(self.settings.telegram_bot_token and self.settings.telegram_chat_id)

    def _is_ignored_actor(self, client_ip: str, user_agent: str) -> bool:
        ip = (client_ip or "").strip()
        if ip.startswith("tg:"):
            return False
        if ip in _IGNORED_IPS or ip.startswith("17."):
            return True
        low_ua = (user_agent or "").lower()
        return any(tok in low_ua for tok in _BOT_UA_TOKENS)

    def _check_cooldown(self, key: str, cooldown_sec: float, is_free_tier: bool = False) -> bool:
        now = time.time()
        with self._lock:
            if len(self._cooldowns) > 1000:
                self._cooldowns = {k: v for k, v in self._cooldowns.items() if v > now}
            if now < self._cooldowns.get(key, 0.0):
                return False
            if is_free_tier:
                hb = int(now // 3600)
                if hb != self._hour_bucket:
                    self._hour_bucket = hb
                    self._free_alerts_this_hour = 0
                if self._free_alerts_this_hour >= 15:
                    return False
                self._free_alerts_this_hour += 1
            self._cooldowns[key] = now + cooldown_sec
            return True

    def _record_unique_ip(self, client_ip: str) -> int:
        day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        with self._lock:
            if day not in self._unique_ips:
                self._unique_ips.clear()
                self._unique_ips[day] = set()
            self._unique_ips[day].add(client_ip)
            return len(self._unique_ips[day])

    def send_direct(self, text: str, reply_markup: dict[str, Any] | None = None) -> bool:
        self.last_reply_markup = reply_markup
        self.last_message_id = None
        if self._sender_fn is not None:
            try:
                return bool(self._sender_fn(text))
            except Exception:
                return False
        if not self.settings.telegram_bot_token or not self.settings.telegram_chat_id:
            return False
        url = f"https://api.telegram.org/bot{self.settings.telegram_bot_token}/sendMessage"
        body_obj: dict[str, Any] = {
            "chat_id": self.settings.telegram_chat_id,
            "text": text,
            "disable_web_page_preview": True,
        }
        if reply_markup:
            body_obj["reply_markup"] = reply_markup
        payload = json.dumps(body_obj).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=6, context=self._ctx) as resp:
                raw = resp.read().decode("utf-8", errors="ignore")
                try:
                    data = json.loads(raw) if raw else {}
                except Exception:
                    data = {}
                mid = ((data.get("result") or {}).get("message_id")) if isinstance(data, dict) else None
                if mid:
                    self.last_message_id = int(mid)
                return bool(resp.status == 200 and (data.get("ok", True) if isinstance(data, dict) else True))
        except Exception:
            return False

    def edit_direct(
        self,
        message_id: int,
        text: str,
        reply_markup: dict[str, Any] | None = None,
    ) -> bool:
        self.last_reply_markup = reply_markup
        if self._sender_fn is not None:
            try:
                return bool(self._sender_fn(text))
            except Exception:
                return False
        if not self.settings.telegram_bot_token or not self.settings.telegram_chat_id:
            return False
        url = f"https://api.telegram.org/bot{self.settings.telegram_bot_token}/editMessageText"
        body_obj: dict[str, Any] = {
            "chat_id": self.settings.telegram_chat_id,
            "message_id": int(message_id),
            "text": text,
            "disable_web_page_preview": True,
        }
        if reply_markup:
            body_obj["reply_markup"] = reply_markup
        payload = json.dumps(body_obj).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=6, context=self._ctx) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                return bool(resp.status == 200 and data.get("ok", True))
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

    def _enqueue(self, text: str) -> None:
        if not self.enabled:
            return
        if self._sender_fn is not None:
            self.send_direct(text)
            return
        if self._queue is not None:
            try:
                self._queue.put_nowait(text)
            except queue.Full:
                pass

    def _worker(self) -> None:
        assert self._queue is not None
        while True:
            text = self._queue.get()
            try:
                self.send_direct(text)
            finally:
                self._queue.task_done()

    # ---------------- Event Triggers ----------------

    def notify_revenue(
        self,
        kind: str,
        amount_usdc: float,
        payer: str,
        endpoint: str,
        lang: str = "en",
        currency: str = "USDC",
        amount_sol: float = 0.0,
    ) -> None:
        if not self.enabled:
            return
        p = (payer or "unknown").strip()
        p_short = f"{p[:6]}...{p[-4:]}" if len(p) > 12 else p
        if str(currency).upper() == "SOL" and float(amount_sol or 0.0) > 0:
            amt_label = f"+{float(amount_sol):.4f} SOL (~${float(amount_usdc):.2f})"
        else:
            amt_label = f"+{float(amount_usdc):.2f} USDC"
        msg = (
            f"💰 [AlphaGate 真錢入帳] {amt_label} ({kind})\n"
            f"端點: {endpoint} · 語系: {lang}\n"
            f"付款銀包: {p_short}"
        )
        self._enqueue(msg)

    def notify_checkout_intent(
        self,
        plan_or_endpoint: str,
        amount_usdc: float,
        lang: str,
        client_ip: str,
        user_agent: str,
    ) -> None:
        if not self.enabled or self._is_ignored_actor(client_ip, user_agent):
            return
        if not self._check_cooldown(f"checkout:{client_ip}:{plan_or_endpoint}", 600.0, is_free_tier=False):
            return
        msg = (
            f"🔔 [AlphaGate 付費意圖] 有人觸發 {float(amount_usdc):.2f} USDC 帳單 ({plan_or_endpoint})\n"
            f"語系: {lang} · 來源: {_mask_ip(client_ip)} ({_short_ua(user_agent)})"
        )
        self._enqueue(msg)

    def notify_x402_quote_probe(
        self,
        endpoint_label: str,
        amount_usdc: float,
        lang: str,
        client_ip: str,
        user_agent: str,
    ) -> None:
        if not self.enabled or self.settings.owner_quiet_mode or self._is_ignored_actor(client_ip, user_agent):
            return
        if not self._check_cooldown(f"x402_probe:{client_ip}:{endpoint_label}", 3600.0, is_free_tier=True):
            return
        msg = (
            f"🤖 [AlphaGate x402 API 詢價] 外部 Agent/目錄讀取 {float(amount_usdc):.2f} USDC 報價單 ({endpoint_label})\n"
            f"語系: {lang} · 來源: {_mask_ip(client_ip)} ({_short_ua(user_agent)})"
        )
        self._enqueue(msg)

    def notify_payment_failed(
        self,
        endpoint_label: str,
        amount_usdc: float,
        reason: str,
        lang: str,
        client_ip: str,
        user_agent: str,
    ) -> None:
        if not self.enabled or self._is_ignored_actor(client_ip, user_agent):
            return
        if not self._check_cooldown(f"pay_fail:{client_ip}:{endpoint_label}", 120.0, is_free_tier=False):
            return
        msg = (
            f"⚠️ [AlphaGate 付款結算失敗] 收到 {float(amount_usdc):.2f} USDC 付款憑證但未通過 ({endpoint_label})\n"
            f"原因: {str(reason or 'unknown')[:160]}\n"
            f"來源: {_mask_ip(client_ip)} ({_short_ua(user_agent)})"
        )
        self._enqueue(msg)

    def notify_swap_intent(
        self,
        symbol: str,
        amount_usd: float,
        est_fee_usd: float,
        lang: str,
        client_ip: str,
        channel: str = "Web",
        input_symbol: str = "USDC",
        input_amount: float | None = None,
        has_wallet: bool = False,
    ) -> None:
        if not self.enabled or self._is_ignored_actor(client_ip, ""):
            return
        if self.settings.owner_quiet_mode and not has_wallet:
            return
        if not self._check_cooldown(f"swap:{client_ip}:{symbol}", 120.0, is_free_tier=False):
            return
        if str(input_symbol).upper() == "SOL" and input_amount is not None:
            in_str = f"{float(input_amount):g} SOL (~${float(amount_usd):.2f})"
        else:
            in_str = f"${float(amount_usd):.0f} USDC"
        wallet_tag = " [Phantom 直連]" if has_wallet else ""
        fee_part = f" (預估抽水 ~${float(est_fee_usd):.2f})" if float(est_fee_usd or 0.0) > 0 else ""
        msg = (
            f"⚡ [AlphaGate Swap 報價]{wallet_tag} {in_str} → {symbol}{fee_part}\n"
            f"渠道: {channel} · 語系: {lang} · 來源: {_mask_ip(client_ip)}"
        )
        self._enqueue(msg)

    def notify_swap_executed(
        self,
        input_symbol: str,
        input_amount: float,
        output_symbol: str,
        amount_usd: float,
        tx_signature: str,
        wallet: str,
        lang: str,
        client_ip: str,
        user_agent: str = "",
    ) -> None:
        if not self.enabled or self._is_ignored_actor(client_ip, user_agent):
            return
        sig = (tx_signature or "").strip()
        if not self._check_cooldown(f"swap_tx:{sig[:32]}", 60.0, is_free_tier=False):
            return
        w = (wallet or "unknown").strip()
        w_short = f"{w[:6]}...{w[-4:]}" if len(w) > 12 else w
        msg = (
            f"🎉 [AlphaGate Swap 已簽名上鏈] {float(input_amount):g} {input_symbol} (~${float(amount_usd):.2f}) → {output_symbol}\n"
            f"銀包: {w_short} · 語系: {lang}\n"
            f"Solscan: https://solscan.io/tx/{sig}"
        )
        self._enqueue(msg)

    def notify_mcp_call(
        self,
        tool_name: str,
        token_or_arg: str,
        paid: bool,
        lang: str,
        client_ip: str,
        user_agent: str,
    ) -> None:
        if not self.enabled or self._is_ignored_actor(client_ip, user_agent):
            return
        if not paid and self.settings.owner_quiet_mode:
            return
        if not paid and not self._check_cooldown(f"mcp:{client_ip}:{tool_name}", 600.0, is_free_tier=True):
            return
        tag = "付費" if paid else "免費"
        msg = (
            f"🤖 [AlphaGate MCP 呼叫] 外部 AI Agent 執行 {tool_name} ({token_or_arg or 'default'}) [{tag}]\n"
            f"語系: {lang} · 來源: {_mask_ip(client_ip)} ({_short_ua(user_agent)})"
        )
        self._enqueue(msg)

    def notify_visitor_scan(
        self,
        token: str,
        guard: str,
        score: int,
        lang: str,
        client_ip: str,
        user_agent: str,
        via: str = "Web",
        is_auto: bool = False,
    ) -> None:
        if not self.enabled or self.settings.owner_quiet_mode or self._is_ignored_actor(client_ip, user_agent):
            return
        cd_key = f"scan:{client_ip}:auto_home" if is_auto else f"scan:{client_ip}:{token.upper()}"
        cd_sec = 1800.0 if is_auto else 120.0
        if not self._check_cooldown(cd_key, cd_sec, is_free_tier=True):
            return
        uniq_cnt = self._record_unique_ip(client_ip)
        if is_auto:
            msg = (
                f"🌐 [AlphaGate 訪客入站] 打開首頁 (自動預覽新幣 {token} · {guard} {score}/100)\n"
                f"語系: {lang} · 來源: {_mask_ip(client_ip)} ({_short_ua(user_agent)}) · 今日獨立訪客: {uniq_cnt}"
            )
        else:
            msg = (
                f"🔎 [AlphaGate 真人查幣] 主動查詢 {token} ({guard} {score}/100)\n"
                f"入口: {via} · 語系: {lang} · 來源: {_mask_ip(client_ip)} ({_short_ua(user_agent)}) · 今日獨立訪客: {uniq_cnt}"
            )
        self._enqueue(msg)
