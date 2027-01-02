"""HTTP Router for AlphaGate: 8-Lang Storefront, x402 Paid APIs, Solana Blinks, SEO & MCP."""

from __future__ import annotations

import base64
import json
import mimetypes
import secrets
import time
import urllib.parse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from typing import Any

from .broadcaster import render_multilang_alert_pack
from .config import BASE_DIR, SOL_MINT, Settings
from .engines import KNOWN_TOKENS, AlphaGateEngines
from .growth_jobs import get_indexnow_key
from .i18n import SUPPORTED_LANGS, UI_STRINGS, get_ui_strings, resolve_lang
from .mcp_server import MCP_TOOLS, authorize_paid_access, handle_mcp_jsonrpc
from .notifier import OwnerTelegramNotifier
from .polyquant_bridge import PolyQuantBridge
from .public_tg_bot import PublicTelegramCheckBot
from .seo import render_localized_index_html, render_seo_token_report_html, render_sitemap_xml
from .social_autopost import SocialAutoPoster
from .solana_pay import (
    SolanaRPCClient,
    b58decode,
    build_unsigned_create_ata_tx,
    build_unsigned_sol_checkout_tx,
    build_unsigned_usdc_checkout_tx,
    build_x402_challenge,
    build_x402_gasless_usdc_tx,
    build_x402_v2_header_payload,
    derive_associated_token_address,
    encode_x402_header_b64,
    extract_api_key,
    hash_claim_token,
    is_valid_solana_address,
    verify_solana_payment,
)
from .store import AlphaGateStore
from .trending_seo import harvest_trending_solana_tokens

STATIC_DIR = BASE_DIR / "static"


class AlphaGateApp:
    def __init__(
        self,
        settings: Settings,
        store: AlphaGateStore | None = None,
        rpc_client: SolanaRPCClient | None = None,
        engines: AlphaGateEngines | None = None,
        polyquant: PolyQuantBridge | None = None,
        notifier: OwnerTelegramNotifier | None = None,
        public_tg_bot: PublicTelegramCheckBot | None = None,
        social_autopost: SocialAutoPoster | None = None,
        facilitator_post_fn: Any = None,
        facilitator_supported_fn: Any = None,
    ) -> None:
        self.settings = settings
        self.store = store or AlphaGateStore(settings.database_path)
        self.rpc = rpc_client or SolanaRPCClient(settings.solana_rpc_url)
        self.engines = engines or AlphaGateEngines(settings, self.store, rpc_client=self.rpc)
        self.polyquant = polyquant or PolyQuantBridge(settings)
        self.notifier = notifier or OwnerTelegramNotifier(settings)
        self.facilitator_post_fn = facilitator_post_fn
        self.facilitator_supported_fn = facilitator_supported_fn
        self.public_tg_bot = public_tg_bot or PublicTelegramCheckBot(
            settings,
            self.engines,
            notifier=self.notifier,
            store=self.store,
        )
        self.social_autopost = social_autopost or SocialAutoPoster(
            settings,
            self.store,
            self.engines,
            public_tg_bot=self.public_tg_bot,
        )


def make_handler(app: AlphaGateApp):
    class Handler(BaseHTTPRequestHandler):
        _suppress_body: bool = False

        def log_message(self, fmt: str, *args: Any) -> None:
            return

        def _headers_dict(self) -> dict[str, str]:
            return {k: v for k, v in self.headers.items()}

        def _client_ip(self) -> str:
            forwarded = self.headers.get("X-Forwarded-For") or self.headers.get("X-Real-IP")
            if forwarded:
                return forwarded.split(",")[0].strip()
            return str(self.client_address[0] if self.client_address else "127.0.0.1")

        def _has_payment_attempt_headers(self) -> bool:
            for h in ("PAYMENT-SIGNATURE", "X-PAYMENT", "X-Payment-Signature", "Authorization", "X-API-Key"):
                if (self.headers.get(h) or "").strip():
                    return True
            return False

        def _read_json(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0") or 0)
            if length <= 0:
                return {}
            raw = self.rfile.read(min(length, 512_000))
            try:
                parsed = json.loads(raw.decode("utf-8"))
                return parsed if isinstance(parsed, dict) else {}
            except Exception:
                return {}

        def _send_bytes(
            self,
            status: int,
            data: bytes,
            content_type: str,
            extra_headers: dict[str, str] | None = None,
        ) -> None:
            try:
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header(
                    "Access-Control-Expose-Headers",
                    "X-Payment-Required, PAYMENT-REQUIRED, PAYMENT-RESPONSE, X-PAYMENT-RESPONSE, X-Action-Version, X-Blockchain-Ids",
                )
                has_cc = bool(extra_headers and any(k.lower() == "cache-control" for k in extra_headers))
                if not has_cc:
                    self.send_header("Cache-Control", "no-store")
                if extra_headers:
                    for k, v in extra_headers.items():
                        self.send_header(k, v)
                self.end_headers()
                if not getattr(self, "_suppress_body", False):
                    self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError):
                return

        def _send_json(
            self,
            status: int,
            payload: dict[str, Any],
            extra_headers: dict[str, str] | None = None,
        ) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self._send_bytes(status, raw, "application/json; charset=utf-8", extra_headers=extra_headers)

        def _send_file(self, path: Path) -> None:
            if not path.exists() or not path.is_file():
                self._send_json(404, {"error": "File not found"})
                return
            mime, _ = mimetypes.guess_type(str(path))
            self._send_bytes(
                200,
                path.read_bytes(),
                mime or "application/octet-stream",
                extra_headers={"Cache-Control": "public, max-age=300"},
            )

        def do_OPTIONS(self) -> None:
            self.send_response(HTTPStatus.NO_CONTENT)
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods", "GET, HEAD, POST, OPTIONS")
            self.send_header(
                "Access-Control-Allow-Headers",
                "Content-Type, Authorization, X-API-Key, X-PAYMENT, PAYMENT-SIGNATURE, X-Payment-Signature, X-Payment-Claim, X-AlphaGate-Lang, X-Action-Version, X-Blockchain-Ids",
            )
            self.send_header(
                "Access-Control-Expose-Headers",
                "X-Payment-Required, PAYMENT-REQUIRED, PAYMENT-RESPONSE, X-PAYMENT-RESPONSE, X-Action-Version, X-Blockchain-Ids",
            )
            self.end_headers()

        def _resolve_req_lang(self, qs: dict[str, list[str]], path_lang: str | None = None) -> str:
            q_lang = (qs.get("lang") or [None])[0]
            h_lang = self.headers.get("X-AlphaGate-Lang")
            acc = self.headers.get("Accept-Language")
            return resolve_lang(query_lang=q_lang or h_lang, path_lang=path_lang, accept_language=acc)

        def do_HEAD(self) -> None:
            self._suppress_body = True
            try:
                self.do_GET()
            finally:
                self._suppress_body = False

        def do_GET(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            qs = urllib.parse.parse_qs(parsed.query)

            # Canonicalize trailing slashes on storefront language paths & SSR report paths
            if path != "/" and path.endswith("/"):
                clean_p = path.rstrip("/")
                if clean_p.strip("/") in SUPPORTED_LANGS or clean_p.startswith("/report/"):
                    dest = f"{clean_p}?{parsed.query}" if parsed.query else clean_p
                    self._send_bytes(301, b"", "text/plain; charset=utf-8", extra_headers={"Location": dest})
                    return

            # Storefront root & 8-language paths (/en, /zh-TW, /ko, /vi, ...)
            stripped = path.strip("/")
            if path == "/" or stripped in SUPPORTED_LANGS:
                idx_path = STATIC_DIR / "index.html"
                if idx_path.exists() and idx_path.is_file():
                    page_lang = "en" if path == "/" else stripped
                    doc = render_localized_index_html(
                        idx_path.read_text(encoding="utf-8"),
                        page_lang,
                        app.settings.public_base_url,
                    )
                    self._send_bytes(200, doc.encode("utf-8"), "text/html; charset=utf-8")
                else:
                    self._send_json(404, {"error": "File not found"})
                return

            if path.startswith("/static/"):
                rel = path[len("/static/") :]
                target = (STATIC_DIR / rel).resolve()
                if STATIC_DIR.resolve() not in target.parents and target != STATIC_DIR.resolve():
                    self._send_json(403, {"error": "Forbidden"})
                    return
                self._send_file(target)
                return

            # Programmatic 8-Language SSR SEO Pages: /report/<lang>/<token>
            if path.startswith("/report/"):
                parts = [p for p in path.split("/") if p]
                if len(parts) == 3:
                    lang = resolve_lang(path_lang=parts[1])
                    token_q = urllib.parse.unquote(parts[2])
                    seo_cache_key = f"seo_html:{lang}:{token_q.upper()}"
                    cached_html = app.store.cache_get(seo_cache_key)
                    if isinstance(cached_html, str) and cached_html:
                        self._send_bytes(
                            200,
                            cached_html.encode("utf-8"),
                            "text/html; charset=utf-8",
                            extra_headers={"Cache-Control": "public, max-age=300"},
                        )
                        return
                    try:
                        preview = app.engines.quick_risk_preview(token_q, lang=lang)
                        if not getattr(self, "_suppress_body", False):
                            app.notifier.notify_visitor_scan(
                                preview["symbol"],
                                preview["swap_guard"],
                                int(preview["safety_score"]),
                                lang,
                                self._client_ip(),
                                self.headers.get("User-Agent", ""),
                                via="SEO 報告頁",
                            )
                        html_doc = render_seo_token_report_html(
                            preview,
                            lang=lang,
                            base_url=app.settings.public_base_url,
                            url_token=token_q,
                        )
                        if (preview.get("data_quality") or {}).get("mint_verified"):
                            app.store.cache_set(seo_cache_key, html_doc, ttl_sec=900.0)
                        self._send_bytes(
                            200,
                            html_doc.encode("utf-8"),
                            "text/html; charset=utf-8",
                            extra_headers={"Cache-Control": "public, max-age=300"},
                        )
                    except Exception as exc:
                        self._send_json(400, {"error": str(exc)})
                    return

            if path == "/sitemap.xml":
                curated = [v["symbol"] for v in KNOWN_TOKENS.values()]
                seen = {s.upper() for s in curated}
                for item in app.store.list_discovered_tokens(limit=250):
                    sym = str(item.get("symbol") or "").strip()
                    if sym and sym.upper() not in seen:
                        curated.append(sym)
                        seen.add(sym.upper())
                xml = render_sitemap_xml(app.settings.public_base_url, curated)
                self._send_bytes(
                    200,
                    xml.encode("utf-8"),
                    "application/xml; charset=utf-8",
                    extra_headers={"Cache-Control": "public, max-age=300"},
                )
                return

            if path == "/robots.txt":
                txt = f"User-agent: *\nAllow: /\nSitemap: {app.settings.public_base_url}/sitemap.xml\n"
                self._send_bytes(
                    200,
                    txt.encode("utf-8"),
                    "text/plain; charset=utf-8",
                    extra_headers={"Cache-Control": "public, max-age=300"},
                )
                return

            if path in ("/llms.txt", "/.well-known/llms.txt"):
                s = app.settings
                base = s.public_base_url.rstrip("/")
                llms_doc = (
                    "# AlphaGate — Solana Token-2022 Risk Guard & x402 V2 Forensics API\n\n"
                    "> 8-language Solana Token-2022 trap audit, Helius insider bundle forensics, "
                    "live 4-tier Jupiter exit slippage ladder, and CLMM LP range optimizer.\n\n"
                    "## x402 V2 Gasless Paid Endpoints (PayAI Facilitator · Solana Mainnet)\n"
                    f"- Network: `{s.x402_caip2_network}`\n"
                    f"- Facilitator: `{s.x402_facilitator_url}` (0 SOL gas for payers via USDC)\n"
                    f"- Asset: `{s.usdc_mint}` (USDC)\n"
                    f"- PayTo: `{s.effective_merchant_wallet}`\n"
                    f"- `GET {base}/api/pro/dossier?token=<MINT>&lang=en` — "
                    f"${s.x402_price_dossier_usdc:.2f} USDC: Full Token-2022 audit, non-LP Top-10 holders, "
                    "Helius shared-funder insider bundle trace, and live $500-$10K Jupiter exit ladder.\n"
                    f"- `GET {base}/api/pro/clmm-range?token=SOL&capital_usd=2000&lang=en` — "
                    f"${s.x402_price_alpha_usdc:.2f} USDC: 7-width CLMM optimal LP range & 7-day survival frontier.\n"
                    f"- `POST {base}/api/pro/batch-audit` — "
                    "$0.03 USDC: Batch Solana Token-2022 & whale risk scan for up to 10 tokens in 1 call ($0.003/token).\n\n"
                    "## Free Discovery & Agent Endpoints\n"
                    f"- `GET {base}/api/free/quick-audit?token=<MINT>&lang=en` — Free 6-point Solana safety preview.\n"
                    f"- `POST {base}/mcp` — MCP JSON-RPC 2.0 server (3 free tools + 3 x402 paid tools).\n"
                    f"- `GET {base}/.well-known/agent-card.json` — A2A Agent Card.\n"
                    f"- `GET {base}/.well-known/x402.json` — x402 V2 discovery manifest.\n"
                    f"- `GET {base}/openapi.json` — OpenAPI 3.1.0 schema.\n"
                    f"- `GET {base}/.well-known/mcp.json` — MCP manifest.\n"
                    f"- `GET {base}/actions.json` — Solana Actions (Blinks) manifest.\n"
                )
                self._send_bytes(200, llms_doc.encode("utf-8"), "text/plain; charset=utf-8")
                return

            idx_key = get_indexnow_key(app.settings)
            if path == f"/{idx_key}.txt":
                self._send_bytes(200, idx_key.encode("ascii"), "text/plain; charset=utf-8")
                return

            if path == "/callback":
                err = (qs.get("error") or [""])[0].strip()
                if err:
                    err_desc = (qs.get("error_description") or [err])[0]
                    html_err = f"<!doctype html><html><body style='background:#070c16;color:#fca5a5;font-family:sans-serif;padding:40px'><h2>❌ X OAuth Error</h2><p>{err_desc}</p></body></html>"
                    self._send_bytes(400, html_err.encode("utf-8"), "text/html; charset=utf-8")
                    return
                state_q = (qs.get("state") or [""])[0]
                code_q = (qs.get("code") or [""])[0]
                ok, msg = app.social_autopost.complete_pkce_callback(state_q, code_q)
                if ok:
                    html_ok = (
                        "<!doctype html><html><body style='background:#070c16;color:#d1fae5;font-family:sans-serif;padding:40px'>"
                        "<h2>✅ @AlphaGateSol X OAuth 2.0 授權成功！</h2>"
                        f"<p>{msg}</p><p>你可以關閉呢個分頁並返去 Antigravity 對話視窗。</p></body></html>"
                    )
                    self._send_bytes(200, html_ok.encode("utf-8"), "text/html; charset=utf-8")
                else:
                    html_fail = f"<!doctype html><html><body style='background:#070c16;color:#fca5a5;font-family:sans-serif;padding:40px'><h2>⚠️ OAuth Callback Rejected</h2><p>{msg}</p></body></html>"
                    self._send_bytes(403, html_fail.encode("utf-8"), "text/html; charset=utf-8")
                return

            # RFC 9116 security.txt
            if path == "/.well-known/security.txt":
                base = app.settings.public_base_url.rstrip("/")
                sec_txt = (
                    "Contact: https://github.com/yaka612-jpg/alphagate/security/advisories\n"
                    "Contact: https://x.com/AlphaGateSol\n"
                    "Expires: 2028-01-01T00:00:00.000Z\n"
                    f"Canonical: {base}/.well-known/security.txt\n"
                    "Preferred-Languages: en, zh-TW\n"
                )
                self._send_bytes(
                    200,
                    sec_txt.encode("utf-8"),
                    "text/plain; charset=utf-8",
                    extra_headers={"Cache-Control": "public, max-age=86400"},
                )
                return

            # Standard A2A v1.0 Agent Card for Autonomous Agent & Bazaar Discovery
            if path in ("/.well-known/agent-card.json", "/.well-known/agent.json"):
                s = app.settings
                base = s.public_base_url.rstrip("/")
                self._send_json(
                    200,
                    {
                        "name": "AlphaGate Solana Risk & x402 Forensics Agent",
                        "description": "Real-time Solana Token-2022 honeypot guard, Helius insider bundle forensics, batch risk scanner, and CLMM LP optimizer with x402 V2 gasless USDC settlement.",
                        "url": base,
                        "version": "1.1.0",
                        "protocolVersion": "1.0",
                        "provider": {"organization": "AlphaGate", "url": base},
                        "documentationUrl": f"{base}/llms.txt",
                        "supportedInterfaces": [
                            {
                                "url": f"{base}/mcp",
                                "protocolBinding": "JSONRPC",
                                "protocolVersion": "1.0",
                            },
                            {
                                "url": f"{base}/api/pro/dossier",
                                "protocolBinding": "HTTP+JSON",
                                "protocolVersion": "1.0",
                            },
                        ],
                        "capabilities": {
                            "streaming": False,
                            "pushNotifications": False,
                            "extensions": [
                                {
                                    "uri": "https://x402.org/extensions/v2",
                                    "description": "x402 V2 gasless Solana USDC micropayments via PayAI Facilitator",
                                    "required": False,
                                    "params": {
                                        "network": s.x402_caip2_network,
                                        "facilitatorUrl": s.x402_facilitator_url,
                                        "asset": s.usdc_mint,
                                        "payTo": s.effective_merchant_wallet,
                                        "manifestUrl": f"{base}/.well-known/x402.json",
                                    },
                                }
                            ],
                        },
                        "defaultInputModes": ["application/json"],
                        "defaultOutputModes": ["application/json"],
                        "payment": {
                            "protocol": "x402",
                            "x402Version": 2,
                            "network": s.x402_caip2_network,
                            "facilitatorUrl": s.x402_facilitator_url,
                            "asset": s.usdc_mint,
                            "payTo": s.effective_merchant_wallet,
                        },
                        "skills": [
                            {
                                "id": "solana_full_trap_dossier",
                                "name": "Solana Token-2022 & Insider Bundle Forensics Dossier",
                                "description": "Full Token-2022 audit, non-LP Top-10 whales, Helius shared-funder bundle detection & 4-tier Jupiter exit ladder ($0.02 USDC via x402).",
                                "tags": ["solana", "token-2022", "security", "x402", "forensics"],
                                "examples": ["Audit Solana mint DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263 for insider bundles"],
                            },
                            {
                                "id": "solana_batch_risk_audit",
                                "name": "Batch Solana Token Risk Scanner (Up to 10 Tokens)",
                                "description": "Scan up to 10 Solana token mints in a single $0.03 USDC x402 call ($0.003/token) for sniper bots & autonomous agents.",
                                "tags": ["solana", "batch", "risk-scan", "x402"],
                                "examples": ["Batch scan BONK, WIF, and JUP safety scores"],
                            },
                            {
                                "id": "solana_clmm_range_optimizer",
                                "name": "7-Width CLMM LP Range & Survival Optimizer",
                                "description": "Computes optimal concentrated liquidity width and 7-day out-of-range survival frontier ($0.01 USDC via x402).",
                                "tags": ["solana", "clmm", "defi", "lp", "x402"],
                                "examples": ["Optimize SOL CLMM LP range for $2000 capital"],
                            },
                        ],
                    },
                    extra_headers={"Cache-Control": "public, max-age=300"},
                )
                return

            # Standard x402 Bazaar & MCP Discovery Manifests
            if path in ("/.well-known/x402.json", "/.well-known/x402", "/discovery/resources"):
                s = app.settings
                sol_px = app.engines.get_sol_price_usd()
                dos_chal = build_x402_challenge(
                    s, "/api/pro/dossier", s.x402_price_dossier_usdc,
                    "Full Solana Token-2022, LP-vs-EOA whale & Helius insider bundle forensics dossier",
                    sol_price_usd=sol_px,
                )
                clmm_chal = build_x402_challenge(
                    s, "/api/pro/clmm-range", s.x402_price_alpha_usdc,
                    "7-width CLMM optimal LP range & 7d survival frontier",
                    sol_price_usd=sol_px,
                )
                batch_chal = build_x402_challenge(
                    s, "/api/pro/batch-audit", 0.03,
                    "Batch Solana Token-2022, whale & slippage risk scan for up to 10 tokens ($0.003/token)",
                    sol_price_usd=sol_px,
                )
                self._send_json(
                    200,
                    {
                        "x402Version": 2,
                        "service": "AlphaGate",
                        "description": "8-Language Solana Token-2022 Risk Guard, Helius Insider Bundle Forensics, Batch Token Scanner & CLMM Optimizer",
                        "network": s.x402_caip2_network,
                        "legacyNetwork": s.x402_network,
                        "facilitatorUrl": s.x402_facilitator_url,
                        "feePayer": s.effective_x402_fee_payer,
                        "asset": s.usdc_mint,
                        "acceptedAssets": [s.usdc_mint, SOL_MINT],
                        "payTo": s.effective_merchant_wallet,
                        "languages": list(SUPPORTED_LANGS),
                        "endpoints": [
                            {"path": "/api/pro/dossier", "method": "GET", "priceUsdc": s.x402_price_dossier_usdc, "description": "Full Token-2022, LP-vs-EOA whale, Helius funder bundle & 4-tier Jupiter exit audit", "accepts": build_x402_v2_header_payload(dos_chal)["accepts"]},
                            {"path": "/api/pro/clmm-range", "method": "GET", "priceUsdc": s.x402_price_alpha_usdc, "description": "7-width CLMM optimal LP range & 7d survival frontier", "accepts": build_x402_v2_header_payload(clmm_chal)["accepts"]},
                            {"path": "/api/pro/batch-audit", "method": "POST", "priceUsdc": 0.03, "description": "Batch Solana risk audit for up to 10 tokens in 1 call ($0.003/token)", "accepts": build_x402_v2_header_payload(batch_chal)["accepts"]},
                        ],
                        "resources": [dos_chal, clmm_chal, batch_chal],
                        "openapiUrl": f"{s.public_base_url}/openapi.json",
                        "agentCardUrl": f"{s.public_base_url}/.well-known/agent-card.json",
                        "llmsTxtUrl": f"{s.public_base_url}/llms.txt",
                        "mcpEndpoint": f"{s.public_base_url}/mcp",
                    },
                )
                return

            if path == "/favicon.ico":
                fav_p = STATIC_DIR / "favicon.ico"
                if fav_p.exists() and fav_p.is_file():
                    self._send_bytes(
                        200,
                        fav_p.read_bytes(),
                        "image/x-icon",
                        extra_headers={"Cache-Control": "public, max-age=86400"},
                    )
                else:
                    self._send_json(404, {"error": "favicon not found"})
                return

            if path in ("/openapi.json", "/.well-known/openapi.json"):
                s = app.settings
                self._send_json(
                    200,
                    {
                        "openapi": "3.1.0",
                        "info": {
                            "title": "AlphaGate Solana Risk & x402 Forensics API",
                            "version": "1.0.0",
                            "description": "8-Language Solana Token-2022 Risk Guard, Helius Insider Bundle Forensics, Live Jupiter Exit Ladder & CLMM Optimizer via x402 V2 (PayAI gasless facilitator supported).",
                            "contact": {"name": "AlphaGate", "url": "https://x.com/AlphaGateSol"},
                            "x-logo": {"url": f"{s.public_base_url}/static/logo.png"},
                        },
                        "servers": [{"url": s.public_base_url}],
                        "paths": {
                            "/api/pro/dossier": {
                                "get": {
                                    "summary": "Full Token-2022, LP-vs-EOA Whale & Helius Insider Bundle Forensics Dossier",
                                    "description": "Returns non-LP top-10 holders, Helius shared-funder bundle detection, and 4-tier ($500-$10K) live Jupiter sell exit ladder.",
                                    "parameters": [
                                        {
                                            "name": "token",
                                            "in": "query",
                                            "required": True,
                                            "description": "Solana token symbol or Mint address",
                                            "schema": {"type": "string"},
                                            "example": "DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263",
                                        },
                                        {
                                            "name": "size_usd",
                                            "in": "query",
                                            "required": False,
                                            "description": "Simulated exit trade size in USD",
                                            "schema": {"type": "number"},
                                            "example": 5000,
                                        },
                                        {
                                            "name": "lang",
                                            "in": "query",
                                            "required": False,
                                            "schema": {"type": "string", "enum": list(SUPPORTED_LANGS)},
                                            "example": "en",
                                        },
                                    ],
                                    "x-payment-info": {
                                        "protocols": ["x402"],
                                        "price": f"${s.x402_price_dossier_usdc:.2f}",
                                        "network": s.x402_caip2_network,
                                        "currency": "USDC",
                                        "payTo": s.effective_merchant_wallet,
                                    },
                                    "responses": {
                                        "200": {
                                            "description": "Full Solana token risk dossier JSON",
                                            "content": {
                                                "application/json": {
                                                    "schema": {
                                                        "type": "object",
                                                        "properties": {
                                                            "mint": {"type": "string"},
                                                            "symbol": {"type": "string"},
                                                            "safety_score": {"type": "integer"},
                                                            "swap_guard": {"type": "string", "enum": ["ALLOW", "WARN", "BLOCK"]},
                                                            "top10_whales_pct": {"type": "number"},
                                                            "lp_locked_pct": {"type": "number"},
                                                            "burner_whale_count": {"type": "integer"},
                                                            "risk_flag_keys": {"type": "array", "items": {"type": "string"}},
                                                            "insider_forensics": {"type": "object"},
                                                            "top10_whales": {"type": "array", "items": {"type": "object"}},
                                                            "exit_slippage_ladder": {"type": "array", "items": {"type": "object"}},
                                                        },
                                                    }
                                                }
                                            },
                                        },
                                        "402": {"description": "Payment Required (x402 V2 challenge)"},
                                    },
                                }
                            },
                            "/api/pro/clmm-range": {
                                "get": {
                                    "summary": "7-Width CLMM Optimal LP Range & 7-Day Survival Frontier",
                                    "description": "Calculates optimal concentrated liquidity ranges and 7-day out-of-range survival probabilities.",
                                    "parameters": [
                                        {
                                            "name": "token",
                                            "in": "query",
                                            "required": True,
                                            "description": "Solana token symbol or Mint address",
                                            "schema": {"type": "string"},
                                            "example": "SOL",
                                        },
                                        {
                                            "name": "capital_usd",
                                            "in": "query",
                                            "required": False,
                                            "schema": {"type": "number"},
                                            "example": 2000,
                                        },
                                        {
                                            "name": "lang",
                                            "in": "query",
                                            "required": False,
                                            "schema": {"type": "string", "enum": list(SUPPORTED_LANGS)},
                                            "example": "en",
                                        },
                                    ],
                                    "x-payment-info": {
                                        "protocols": ["x402"],
                                        "price": f"${s.x402_price_alpha_usdc:.2f}",
                                        "network": s.x402_caip2_network,
                                        "currency": "USDC",
                                        "payTo": s.effective_merchant_wallet,
                                    },
                                    "responses": {
                                        "200": {
                                            "description": "CLMM LP range optimization JSON",
                                            "content": {
                                                "application/json": {
                                                    "schema": {
                                                        "type": "object",
                                                        "properties": {
                                                            "mint": {"type": "string"},
                                                            "symbol": {"type": "string"},
                                                            "capital_usd": {"type": "number"},
                                                            "annualized_vol_pct": {"type": "number"},
                                                            "optimal_range": {"type": "object"},
                                                            "frontier": {"type": "array", "items": {"type": "object"}},
                                                        },
                                                    }
                                                }
                                            },
                                        },
                                        "402": {"description": "Payment Required (x402 V2 challenge)"},
                                    },
                                }
                            },
                            "/api/pro/batch-audit": {
                                "post": {
                                    "summary": "Batch Solana Token-2022, Whale & Slippage Risk Scan (Up to 10 Tokens)",
                                    "description": "Audits up to 10 Solana token symbols or mint addresses in a single $0.03 USDC x402 V2 gasless call ($0.003/token) for sniper bots and autonomous AI agents.",
                                    "requestBody": {
                                        "required": True,
                                        "content": {
                                            "application/json": {
                                                "schema": {
                                                    "type": "object",
                                                    "required": ["tokens"],
                                                    "properties": {
                                                        "tokens": {
                                                            "type": "array",
                                                            "items": {"type": "string"},
                                                            "minItems": 1,
                                                            "maxItems": 10,
                                                            "example": ["BONK", "WIF"],
                                                        },
                                                        "lang": {
                                                            "type": "string",
                                                            "enum": list(SUPPORTED_LANGS),
                                                            "example": "en",
                                                        },
                                                    },
                                                }
                                            }
                                        },
                                    },
                                    "x-payment-info": {
                                        "protocols": ["x402"],
                                        "price": "$0.03",
                                        "network": s.x402_caip2_network,
                                        "currency": "USDC",
                                        "payTo": s.effective_merchant_wallet,
                                    },
                                    "responses": {
                                        "200": {
                                            "description": "Batch Solana token risk audit results",
                                            "content": {
                                                "application/json": {
                                                    "schema": {
                                                        "type": "object",
                                                        "properties": {
                                                            "count": {"type": "integer"},
                                                            "lang": {"type": "string"},
                                                            "results": {"type": "array", "items": {"type": "object"}},
                                                        },
                                                    }
                                                }
                                            },
                                        },
                                        "402": {"description": "Payment Required (x402 V2 challenge)"},
                                    },
                                }
                            },
                            "/api/free/quick-audit": {
                                "get": {
                                    "summary": "Free 6-Point Solana Token Safety Preview",
                                    "security": [],
                                    "parameters": [
                                        {
                                            "name": "token",
                                            "in": "query",
                                            "required": False,
                                            "schema": {"type": "string"},
                                            "example": "BONK",
                                        }
                                    ],
                                    "responses": {
                                        "200": {
                                            "description": "Free 6-point safety audit JSON",
                                            "content": {
                                                "application/json": {
                                                    "schema": {
                                                        "type": "object",
                                                        "properties": {
                                                            "mint": {"type": "string"},
                                                            "symbol": {"type": "string"},
                                                            "safety_score": {"type": "integer"},
                                                            "swap_guard": {"type": "string"},
                                                            "tvl_usd": {"type": "number"},
                                                            "volume_24h_usd": {"type": "number"},
                                                            "top10_whales_pct": {"type": "number"},
                                                            "risk_flag_keys": {"type": "array", "items": {"type": "string"}},
                                                        },
                                                    }
                                                }
                                            },
                                        },
                                    },
                                }
                            },
                        },
                    },
                )
                return

            if path == "/.well-known/mcp.json":
                self._send_json(
                    200,
                    {
                        "name": "alphagate-mcp",
                        "version": "1.0.0",
                        "transport": "http-jsonrpc",
                        "endpoint": f"{app.settings.public_base_url}/mcp",
                        "payment": {
                            "protocol": "x402",
                            "network": app.settings.x402_caip2_network,
                            "legacyNetwork": app.settings.x402_network,
                            "facilitatorUrl": app.settings.x402_facilitator_url,
                            "asset": app.settings.usdc_mint,
                        },
                        "languages": list(SUPPORTED_LANGS),
                        "tools": MCP_TOOLS,
                    },
                )
                return

            # Solana Actions (Blinks) Discovery & Metadata
            if path == "/actions.json":
                self._send_json(
                    200,
                    {
                        "rules": [
                            {"pathPattern": "/blink/swap*", "apiPath": "/api/actions/swap*"},
                            {"pathPattern": "/api/actions/swap*", "apiPath": "/api/actions/swap*"},
                            {"pathPattern": "/api/actions/subscribe*", "apiPath": "/api/actions/subscribe*"},
                        ]
                    },
                )
                return

            if path == "/api/actions/swap":
                lang = self._resolve_req_lang(qs)
                mint = (qs.get("mint") or [KNOWN_TOKENS["SOL"]["mint"]])[0].strip()
                amount_usd = float((qs.get("amount_usd") or ["50"])[0])
                ui = UI_STRINGS[lang]
                try:
                    preview = app.engines.quick_risk_preview(mint, lang=lang)
                    q_mint = urllib.parse.quote(preview.get("mint") or mint)
                    is_blocked = preview["swap_guard"] == "BLOCK"
                    dossier_url = f"{app.settings.public_base_url}/{lang}?token={q_mint}&unlock=1"
                    action_payload: dict[str, Any] = {
                        "type": "action",
                        "icon": f"{app.settings.public_base_url}/static/logo.png",
                        "title": f"AlphaGate {ui['cta_swap_safe']}: ${preview['symbol']} ({preview['safety_score']}/100)",
                        "description": (
                            f"{preview['localized_summary']} · 0.5% AlphaGate Jupiter fee · "
                            f"$0.02 Insider Dossier: {dossier_url}"
                        ),
                        "label": f"{ui['cta_swap_safe']} (0.1 SOL / ${amount_usd:.0f} USDC)",
                        "disabled": is_blocked,
                    }
                    if not is_blocked:
                        action_payload["links"] = {
                            "actions": [
                                {
                                    "type": "transaction",
                                    "label": "⚡ Buy 0.1 SOL",
                                    "href": f"/api/actions/swap?mint={q_mint}&input_token=SOL&input_amount=0.1&lang={lang}",
                                },
                                {
                                    "type": "transaction",
                                    "label": "⚡ Buy 0.5 SOL",
                                    "href": f"/api/actions/swap?mint={q_mint}&input_token=SOL&input_amount=0.5&lang={lang}",
                                },
                                {
                                    "type": "transaction",
                                    "label": "💵 Buy $50 USDC",
                                    "href": f"/api/actions/swap?mint={q_mint}&input_token=USDC&amount_usd=50&lang={lang}",
                                },
                                {
                                    "type": "transaction",
                                    "label": "⚡ Custom SOL",
                                    "href": f"/api/actions/swap?mint={q_mint}&input_token=SOL&input_amount={{amount}}&lang={lang}",
                                    "parameters": [
                                        {"name": "amount", "label": "SOL amount (e.g. 0.25)", "required": True}
                                    ],
                                },
                            ]
                        }
                    self._send_json(
                        200,
                        action_payload,
                        extra_headers={"X-Action-Version": "2.1.3", "X-Blockchain-Ids": "solana:5eykt4UsFv8P8NJdTREpY1vzqKqZKvdp"},
                    )
                except Exception as exc:
                    self._send_json(400, {"error": str(exc)})
                return

            if path == "/api/actions/subscribe":
                lang = self._resolve_req_lang(qs)
                plan = (qs.get("plan") or ["pro_monthly"])[0].strip()
                ui = UI_STRINGS[lang]
                is_pro = plan == "pro_monthly"
                usdc = app.settings.pro_monthly_usdc if is_pro else app.settings.credit_pack_usdc
                label = ui["cta_buy_pro"] if is_pro else ui["cta_buy_credits"]
                self._send_json(
                    200,
                    {
                        "type": "action",
                        "icon": f"{app.settings.public_base_url}/static/logo.png",
                        "title": f"AlphaGate — {label}",
                        "description": f"Instant Solana USDC checkout ({usdc:.2f} USDC) for AlphaGate API Key & VIP signals.",
                        "label": label,
                    },
                    extra_headers={"X-Action-Version": "2.1.3", "X-Blockchain-Ids": "solana:5eykt4UsFv8P8NJdTREpY1vzqKqZKvdp"},
                )
                return

            # Health & i18n
            if path == "/api/health":
                s = app.settings
                self._send_json(
                    200,
                    {
                        "status": "ok",
                        "service": "AlphaGate",
                        "version": "1.0.0",
                        "cluster": s.solana_cluster,
                        "live_wallet_configured": s.live_wallet_configured,
                        "merchant_wallet": s.effective_merchant_wallet,
                        "merchant_wsol_ata": (
                            derive_associated_token_address(s.effective_merchant_wallet, SOL_MINT)
                            if is_valid_solana_address(s.effective_merchant_wallet)
                            else ""
                        ),
                        "jupiter_fee_bps": s.jupiter_fee_bps,
                        "x402_caip2_network": s.x402_caip2_network,
                        "x402_facilitator_url": s.x402_facilitator_url,
                        "supported_langs": list(SUPPORTED_LANGS),
                        "public_tg_bot_enabled": app.public_tg_bot.enabled,
                        "social_autopost_enabled": app.social_autopost.enabled,
                        "pricing": {
                            "x402_dossier_usdc": s.x402_price_dossier_usdc,
                            "x402_alpha_usdc": s.x402_price_alpha_usdc,
                            "x402_polyquant_usdc": s.x402_price_polyquant_usdc,
                            "credit_pack_usdc": s.credit_pack_usdc,
                            "credit_pack_credits": s.credit_pack_credits,
                            "pro_monthly_usdc": s.pro_monthly_usdc,
                            "pro_monthly_credits": s.pro_monthly_credits,
                        },
                        "curated_tokens": [v["symbol"] for v in KNOWN_TOKENS.values()],
                    },
                )
                return

            if path == "/api/i18n":
                lang = self._resolve_req_lang(qs)
                self._send_json(200, get_ui_strings(lang))
                return

            if path == "/api/boost/check":
                lang = self._resolve_req_lang(qs)
                tok = (qs.get("token") or [""])[0].strip()
                if not tok:
                    self._send_json(400, {"error": "token query parameter is required."})
                    return
                try:
                    self._send_json(200, app.engines.check_boost_eligibility(tok, lang=lang))
                except Exception as exc:
                    self._send_json(400, {"error": str(exc)})
                return

            # FREE Lead Funnel Endpoints
            if path == "/api/free/quick-audit":
                is_head = getattr(self, "_suppress_body", False)
                is_auto = (qs.get("auto") or ["0"])[0] == "1"
                raw_ua = self.headers.get("User-Agent", "")
                is_internal_cron = (
                    is_auto
                    and not self.headers.get("X-Forwarded-For")
                    and not self.headers.get("X-Real-IP")
                    and self._client_ip() in ("127.0.0.1", "::1")
                    and "AlphaGate" in raw_ua
                )
                if is_head or is_internal_cron:
                    allowed, remaining = True, app.settings.free_daily_limit_per_ip
                else:
                    allowed, remaining = app.store.check_free_quota(self._client_ip(), app.settings.free_daily_limit_per_ip)
                lang = self._resolve_req_lang(qs)
                if not allowed:
                    self._send_json(
                        429,
                        {
                            "error": "Daily free preview limit reached. Upgrade via x402 (0.02 USDC/call) or buy 800 Credits (10 USDC).",
                            "upgrade_endpoint": "/api/keys/purchase",
                        },
                    )
                    return
                raw_tok = (qs.get("token") or [""])[0].strip()
                if not raw_tok:
                    spot = app.engines.pick_spotlight_tokens(limit=1)
                    token_q = spot[0]["mint"] if spot else "BONK"
                else:
                    token_q = raw_tok
                try:
                    res = app.engines.quick_risk_preview(token_q, lang=lang)
                    res["free_quota_remaining_today"] = remaining
                    if not is_head:
                        app.notifier.notify_visitor_scan(
                            res["symbol"],
                            res["swap_guard"],
                            int(res["safety_score"]),
                            lang,
                            self._client_ip(),
                            self.headers.get("User-Agent", ""),
                            via="Web 掃描",
                            is_auto=is_auto,
                        )
                    self._send_json(200, res)
                except Exception as exc:
                    self._send_json(400, {"error": str(exc)})
                return

            if path == "/api/free/rwa-preview":
                lang = self._resolve_req_lang(qs)
                self._send_json(200, app.engines.scan_rwa_arbitrage(lang=lang, paid=True))
                return

            if path == "/api/free/polyquant-proof":
                lang = self._resolve_req_lang(qs)
                self._send_json(200, app.polyquant.get_public_track_record(lang=lang))
                return

            if path == "/api/wallet/token-balance":
                wallet = (qs.get("wallet") or [""])[0].strip()
                mint = (qs.get("mint") or [""])[0].strip()
                if not is_valid_solana_address(wallet) or not is_valid_solana_address(mint):
                    self._send_json(400, {"error": "Valid Solana wallet and mint addresses are required."})
                    return
                try:
                    if mint == SOL_MINT:
                        bal_res = app.rpc.call("getBalance", [wallet, {"commitment": "confirmed"}])
                        lamports = int((bal_res or {}).get("value") or 0)
                        self._send_json(
                            200,
                            {
                                "wallet": wallet,
                                "mint": mint,
                                "amount_raw": str(lamports),
                                "decimals": 9,
                                "ui_amount": round(lamports / 1e9, 6),
                            },
                        )
                        return
                    acct = app.rpc.find_token_account(wallet, mint)
                    if not acct:
                        self._send_json(
                            200,
                            {"wallet": wallet, "mint": mint, "amount_raw": "0", "decimals": 6, "ui_amount": 0.0},
                        )
                        return
                    self._send_json(
                        200,
                        {
                            "wallet": wallet,
                            "mint": mint,
                            "amount_raw": str(acct["amount_raw"]),
                            "decimals": int(acct["decimals"]),
                            "ui_amount": float(acct.get("ui_amount", 0.0)),
                        },
                    )
                except Exception as exc:
                    self._send_json(400, {"error": str(exc)})
                return

            if path == "/api/swap/quote":
                lang = self._resolve_req_lang(qs)
                out_token = (qs.get("output_token") or qs.get("token") or ["BONK"])[0].strip()
                in_token = (qs.get("input_token") or ["SOL"])[0].strip()
                raw_amt = (qs.get("amount") or [None])[0]
                in_amt = float(raw_amt) if raw_amt not in (None, "") else None
                raw_in_raw = (qs.get("input_amount_raw") or [None])[0]
                in_amt_raw = int(raw_in_raw) if raw_in_raw not in (None, "") else None
                amt_usd = float((qs.get("amount_usd") or ["25"])[0])
                slip_bps = int((qs.get("slippage_bps") or ["150"])[0])
                try:
                    preview = app.engines.quick_risk_preview(out_token, lang=lang)
                    if preview["swap_guard"] == "BLOCK":
                        self._send_json(403, {"blocked": True, "error": "Token blocked by AlphaGate Pre-Trade Guard.", "preview": preview})
                        return
                    swap = app.engines.build_swap_quote(
                        out_token,
                        amount_usd=amt_usd,
                        user_public_key=None,
                        lang=lang,
                        input_token=in_token,
                        input_amount=in_amt,
                        input_amount_raw=in_amt_raw,
                        slippage_bps=slip_bps,
                        record_intent=False,
                    )
                    self._send_json(200, {"guard": preview["swap_guard"], "safety_score": preview["safety_score"], "swap": swap})
                except Exception as exc:
                    self._send_json(400, {"error": str(exc)})
                return

            if path == "/api/broadcast/preview":
                token_q = (qs.get("token") or ["BONK"])[0]
                try:
                    preview = app.engines.quick_risk_preview(token_q, lang="en")
                    pack = render_multilang_alert_pack(preview, app.settings.public_base_url)
                    self._send_json(200, {"token": preview["symbol"], "languages": list(SUPPORTED_LANGS), "messages": pack})
                except Exception as exc:
                    self._send_json(400, {"error": str(exc)})
                return

            if path == "/api/seo/trending":
                lang = self._resolve_req_lang(qs)
                disc = app.store.list_discovered_tokens(limit=50)
                curated_cnt = len(KNOWN_TOKENS)
                total_tokens = curated_cnt + len(app.store.list_discovered_tokens(limit=350))
                enriched = []
                for it in disc[:20]:
                    sym = it["symbol"]
                    enriched.append(
                        {
                            **it,
                            "seo_url": f"{app.settings.public_base_url}/report/{lang}/{sym}",
                            "blink_url": f"{app.settings.public_base_url}/api/actions/swap?mint={it['mint']}&amount_usd=100&lang={lang}",
                        }
                    )
                spotlight_raw = app.engines.pick_spotlight_tokens(limit=8)
                spotlight_enriched = [
                    {
                        **it,
                        "seo_url": f"{app.settings.public_base_url}/report/{lang}/{it['symbol']}",
                        "blink_url": f"{app.settings.public_base_url}/api/actions/swap?mint={it['mint']}&amount_usd=100&lang={lang}",
                    }
                    for it in spotlight_raw
                ]
                self._send_json(
                    200,
                    {
                        "lang": lang,
                        "curated_tokens": curated_cnt,
                        "discovered_tokens_count": len(disc),
                        "total_indexed_seo_pages": len(SUPPORTED_LANGS) * (1 + total_tokens) + 1,
                        "sol_price_usd": app.engines.get_sol_price_usd(),
                        "spotlight_tokens": spotlight_enriched,
                        "tokens": enriched,
                    },
                )
                return

            if path == "/api/keys/status":
                raw_key = extract_api_key(self._headers_dict(), {"api_key": (qs.get("api_key") or [""])[0]})
                info = app.store.inspect_api_key(raw_key or "")
                if not info:
                    self._send_json(404, {"error": "API key not found."})
                    return
                self._send_json(200, info)
                return

            # PAID x402 / Bearer API Key Endpoints
            if path == "/api/pro/dossier":
                lang = self._resolve_req_lang(qs)
                token_q = (qs.get("token") or ["BONK"])[0]
                size_usd = float((qs.get("size_usd") or ["5000"])[0])
                ok, info = authorize_paid_access(
                    app.settings, app.store, app.rpc, self._headers_dict(), {},
                    price_usdc=app.settings.x402_price_dossier_usdc,
                    credit_cost=1,
                    endpoint="/api/pro/dossier",
                    description="Full Solana Token-2022, LP-vs-EOA whale & Helius insider bundle risk dossier",
                    lang=lang,
                    sol_price_usd=app.engines.get_sol_price_usd(),
                    facilitator_post_fn=app.facilitator_post_fn,
                )
                if not ok:
                    if self._has_payment_attempt_headers():
                        print(f"[x402-attempt-failed] path={path} ip={self._client_ip()} err={info.get('error')}", flush=True)
                        app.notifier.notify_payment_failed(
                            f"/api/pro/dossier ({token_q})",
                            app.settings.x402_price_dossier_usdc,
                            str(info.get("error") or "Payment verification failed"),
                            lang,
                            self._client_ip(),
                            self.headers.get("User-Agent", ""),
                        )
                    else:
                        app.notifier.notify_x402_quote_probe(
                            f"/api/pro/dossier ({token_q})",
                            app.settings.x402_price_dossier_usdc,
                            lang,
                            self._client_ip(),
                            self.headers.get("User-Agent", ""),
                        )
                    self._send_json(
                        402,
                        info,
                        extra_headers={
                            "X-Payment-Required": "x402",
                            "PAYMENT-REQUIRED": encode_x402_header_b64(build_x402_v2_header_payload(info)),
                        },
                    )
                    return
                if info.get("auth_mode") in ("x402_usdc", "x402_sol", "x402_facilitator"):
                    app.notifier.notify_revenue(
                        "x402_call",
                        float(info.get("amount_usdc") or app.settings.x402_price_dossier_usdc),
                        str(info.get("payer") or ""),
                        f"/api/pro/dossier ({token_q})",
                        lang,
                        currency=str(info.get("currency") or "USDC"),
                        amount_sol=float(info.get("amount_sol") or 0.0),
                    )
                try:
                    res = app.engines.full_trap_dossier(token_q, trade_size_usd=size_usd, lang=lang)
                    res["billing"] = info
                    ok_hdrs: dict[str, str] = {}
                    if info.get("settlement_response"):
                        b64_settle = encode_x402_header_b64(info["settlement_response"])
                        ok_hdrs["PAYMENT-RESPONSE"] = b64_settle
                        ok_hdrs["X-PAYMENT-RESPONSE"] = b64_settle
                    self._send_json(200, res, extra_headers=ok_hdrs or None)
                except Exception as exc:
                    self._send_json(400, {"error": str(exc)})
                return

            if path == "/api/pro/rwa-arb":
                lang = self._resolve_req_lang(qs)
                res = app.engines.scan_rwa_arbitrage(lang=lang, paid=True)
                self._send_json(200, res)
                return

            if path == "/api/pro/clmm-range":
                lang = self._resolve_req_lang(qs)
                token_q = (qs.get("token") or ["SOL"])[0]
                cap = float((qs.get("capital_usd") or ["2000"])[0])
                ok, info = authorize_paid_access(
                    app.settings, app.store, app.rpc, self._headers_dict(), {},
                    price_usdc=app.settings.x402_price_alpha_usdc,
                    credit_cost=1,
                    endpoint="/api/pro/clmm-range",
                    description="7-width CLMM optimal LP range & 7-day survival frontier",
                    lang=lang,
                    sol_price_usd=app.engines.get_sol_price_usd(),
                    facilitator_post_fn=app.facilitator_post_fn,
                )
                if not ok:
                    if self._has_payment_attempt_headers():
                        print(f"[x402-attempt-failed] path={path} ip={self._client_ip()} err={info.get('error')}", flush=True)
                        app.notifier.notify_payment_failed(
                            f"/api/pro/clmm-range ({token_q})",
                            app.settings.x402_price_alpha_usdc,
                            str(info.get("error") or "Payment verification failed"),
                            lang,
                            self._client_ip(),
                            self.headers.get("User-Agent", ""),
                        )
                    else:
                        app.notifier.notify_x402_quote_probe(
                            f"/api/pro/clmm-range ({token_q})",
                            app.settings.x402_price_alpha_usdc,
                            lang,
                            self._client_ip(),
                            self.headers.get("User-Agent", ""),
                        )
                    self._send_json(
                        402,
                        info,
                        extra_headers={
                            "X-Payment-Required": "x402",
                            "PAYMENT-REQUIRED": encode_x402_header_b64(build_x402_v2_header_payload(info)),
                        },
                    )
                    return
                if info.get("auth_mode") in ("x402_usdc", "x402_sol", "x402_facilitator"):
                    app.notifier.notify_revenue(
                        "x402_call",
                        float(info.get("amount_usdc") or app.settings.x402_price_alpha_usdc),
                        str(info.get("payer") or ""),
                        f"/api/pro/clmm-range ({token_q})",
                        lang,
                        currency=str(info.get("currency") or "USDC"),
                        amount_sol=float(info.get("amount_sol") or 0.0),
                    )
                try:
                    res = app.engines.optimize_clmm_range(token_q, capital_usd=cap, lang=lang)
                    res["billing"] = info
                    ok_hdrs2: dict[str, str] = {}
                    if info.get("settlement_response"):
                        b64_settle2 = encode_x402_header_b64(info["settlement_response"])
                        ok_hdrs2["PAYMENT-RESPONSE"] = b64_settle2
                        ok_hdrs2["X-PAYMENT-RESPONSE"] = b64_settle2
                    self._send_json(200, res, extra_headers=ok_hdrs2 or None)
                except Exception as exc:
                    self._send_json(400, {"error": str(exc)})
                return

            if path == "/api/pro/polyquant-live":
                self._send_json(
                    403,
                    {
                        "disabled": True,
                        "error": "Live PolyQuant signal feed is private and currently closed for public unlocking.",
                    },
                )
                return

            self._send_json(404, {"error": f"Unknown route: {path}"})

        def do_POST(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            qs = urllib.parse.parse_qs(parsed.query)
            body = self._read_json()
            lang = self._resolve_req_lang(qs)
            if body.get("lang"):
                lang = resolve_lang(query_lang=str(body.get("lang")))

            if path == "/api/pro/batch-audit":
                batch_price = 0.03
                raw_tokens = body.get("tokens")
                if not isinstance(raw_tokens, list):
                    raw_tokens = []
                tokens = [str(t).strip() for t in raw_tokens if str(t).strip()][:10]
                ok, info = authorize_paid_access(
                    app.settings, app.store, app.rpc, self._headers_dict(), body,
                    price_usdc=batch_price,
                    credit_cost=2,
                    endpoint="/api/pro/batch-audit",
                    description="Batch Solana Token-2022, whale & slippage risk scan for up to 10 tokens ($0.003/token)",
                    lang=lang,
                    sol_price_usd=app.engines.get_sol_price_usd(),
                    facilitator_post_fn=app.facilitator_post_fn,
                )
                if not ok:
                    if self._has_payment_attempt_headers():
                        print(f"[x402-attempt-failed] path={path} ip={self._client_ip()} err={info.get('error')}", flush=True)
                        app.notifier.notify_payment_failed(
                            f"/api/pro/batch-audit ({len(tokens)} tokens)",
                            batch_price,
                            str(info.get("error") or "Payment verification failed"),
                            lang,
                            self._client_ip(),
                            self.headers.get("User-Agent", ""),
                        )
                    else:
                        app.notifier.notify_x402_quote_probe(
                            f"/api/pro/batch-audit ({len(tokens)} tokens)",
                            batch_price,
                            lang,
                            self._client_ip(),
                            self.headers.get("User-Agent", ""),
                        )
                    self._send_json(
                        402,
                        info,
                        extra_headers={
                            "X-Payment-Required": "x402",
                            "PAYMENT-REQUIRED": encode_x402_header_b64(build_x402_v2_header_payload(info)),
                        },
                    )
                    return
                if not tokens:
                    self._send_json(400, {"error": "tokens must be a non-empty JSON array of up to 10 Solana symbols or mint addresses."})
                    return
                if info.get("auth_mode") in ("x402_usdc", "x402_sol", "x402_facilitator"):
                    app.notifier.notify_revenue(
                        "x402_batch",
                        float(info.get("amount_usdc") or batch_price),
                        str(info.get("payer") or ""),
                        f"/api/pro/batch-audit ({len(tokens)} tokens)",
                        lang,
                        currency=str(info.get("currency") or "USDC"),
                        amount_sol=float(info.get("amount_sol") or 0.0),
                    )
                results: list[dict[str, Any]] = []
                for tok in tokens:
                    try:
                        results.append({"query": tok, "ok": True, "audit": app.engines.quick_risk_preview(tok, lang=lang)})
                    except Exception as exc:
                        results.append({"query": tok, "ok": False, "error": str(exc)})
                ok_hdrs_b: dict[str, str] = {}
                if info.get("settlement_response"):
                    b64_settle_b = encode_x402_header_b64(info["settlement_response"])
                    ok_hdrs_b["PAYMENT-RESPONSE"] = b64_settle_b
                    ok_hdrs_b["X-PAYMENT-RESPONSE"] = b64_settle_b
                self._send_json(
                    200,
                    {"count": len(results), "lang": lang, "billing": info, "results": results},
                    extra_headers=ok_hdrs_b or None,
                )
                return

            if path == "/api/tg/public-webhook":
                if not app.public_tg_bot.enabled:
                    self._send_json(503, {"ok": False, "error": "Public Telegram bot not configured."})
                    return
                sec_hdr = self.headers.get("X-Telegram-Bot-Api-Secret-Token", "")
                if not app.public_tg_bot.verify_secret(sec_hdr):
                    self._send_json(403, {"ok": False, "error": "Invalid webhook secret token."})
                    return
                res = app.public_tg_bot.handle_update(body)
                self._send_json(200, {"ok": True, **res})
                return

            if path == "/mcp":
                resp = handle_mcp_jsonrpc(
                    app.settings,
                    app.store,
                    app.engines,
                    app.polyquant,
                    app.rpc,
                    body,
                    headers=self._headers_dict(),
                    notifier=app.notifier,
                    client_ip=self._client_ip(),
                    user_agent=self.headers.get("User-Agent", ""),
                    facilitator_post_fn=app.facilitator_post_fn,
                )
                self._send_json(200, resp)
                return

            if path == "/api/pay/build-wsol-ata-tx":
                payer = str(body.get("payer") or body.get("account") or "").strip()
                merchant = app.settings.effective_merchant_wallet
                if not is_valid_solana_address(payer):
                    self._send_json(400, {"error": "Valid payer wallet public key is required."})
                    return
                expected_ata = derive_associated_token_address(merchant, SOL_MINT)
                try:
                    existing = app.rpc.find_token_account(merchant, SOL_MINT)
                    if existing and existing.get("pubkey"):
                        self._send_json(200, {"already_initialized": True, "wsol_ata": existing["pubkey"], "merchant": merchant})
                        return
                except Exception:
                    pass
                try:
                    bh = app.rpc.get_latest_blockhash()
                    tx_b64, ata_addr = build_unsigned_create_ata_tx(
                        payer_pubkey=payer,
                        owner_pubkey=merchant,
                        mint_pubkey=SOL_MINT,
                        recent_blockhash=bh,
                    )
                    self._send_json(
                        200,
                        {
                            "already_initialized": False,
                            "wsol_ata": ata_addr,
                            "merchant": merchant,
                            "transaction": tx_b64,
                            "est_rent_sol": 0.00204,
                        },
                    )
                except Exception as exc:
                    self._send_json(400, {"error": str(exc), "wsol_ata": expected_ata})
                return

            if path == "/api/solana/send-raw-tx":
                signed_b64 = str(body.get("signed_tx_b64") or body.get("transaction") or "").strip()
                if not signed_b64:
                    self._send_json(400, {"error": "signed_tx_b64 is required."})
                    return
                try:
                    raw_tx = base64.b64decode(signed_b64, validate=True)
                except Exception:
                    self._send_json(400, {"error": "Invalid Base64 signed transaction."})
                    return
                if not (64 <= len(raw_tx) <= 1644):
                    self._send_json(400, {"error": "Signed transaction length out of valid Solana bounds."})
                    return
                try:
                    sig = app.rpc.call(
                        "sendTransaction",
                        [
                            signed_b64,
                            {
                                "encoding": "base64",
                                "skipPreflight": False,
                                "preflightCommitment": "confirmed",
                                "maxRetries": 3,
                            },
                        ],
                    )
                    if not isinstance(sig, str) or not sig.strip():
                        self._send_json(400, {"error": "Solana RPC did not return a transaction signature."})
                        return
                    sig_s = sig.strip()
                    self._send_json(200, {"ok": True, "signature": sig_s, "solscan_url": f"https://solscan.io/tx/{sig_s}"})
                except Exception as exc:
                    self._send_json(400, {"error": str(exc)})
                return

            if path == "/api/boost/purchase":
                token_q = str(body.get("token") or "").strip()
                tx_sig = str(body.get("tx_signature") or body.get("signature") or "").strip()
                claim_tok = str(body.get("claim_token") or self.headers.get("X-Payment-Claim", "") or "")
                if not token_q or not tx_sig:
                    self._send_json(400, {"error": "token and tx_signature are required."})
                    return
                try:
                    elig = app.engines.check_boost_eligibility(token_q, lang=lang)
                except Exception as exc:
                    self._send_json(400, {"error": str(exc)})
                    return
                if not elig.get("eligible"):
                    self._send_json(403, {"ok": False, "error": elig.get("reason"), "eligibility": elig})
                    return
                if app.store.is_signature_used(tx_sig):
                    self._send_json(409, {"error": "Replay rejected: transaction signature already used."})
                    return

                min_usdc = float(app.settings.spotlight_boost_usdc)
                ver = verify_solana_payment(
                    rpc_client=app.rpc,
                    signature=tx_sig,
                    expected_recipient=app.settings.effective_merchant_wallet,
                    expected_usdc_mint=app.settings.usdc_mint,
                    min_usdc=min_usdc,
                    sol_price_usd=app.engines.get_sol_price_usd(),
                    quote_lookup=lambda qid: app.store.cache_get(f"payquote:{qid}"),
                    claim_token=claim_tok,
                )
                if not ver.get("verified"):
                    self._send_json(402, {"verified": False, "error": ver.get("reason", "Payment verification failed.")})
                    return

                claimed = app.store.claim_payment_signature(
                    signature=tx_sig,
                    kind="spotlight_boost",
                    payer=str(ver.get("payer") or "unknown"),
                    amount_usdc=float(ver.get("amount_usdc") or min_usdc),
                    endpoint="/api/boost/purchase",
                    lang=lang,
                )
                if not claimed:
                    self._send_json(409, {"error": "Replay rejected: transaction signature already used."})
                    return

                boost_rec = app.store.add_spotlight_boost(
                    mint=elig["mint"],
                    symbol=elig["symbol"],
                    name=elig["name"],
                    safety_score=int(elig["safety_score"]),
                    swap_guard=elig["swap_guard"],
                    price_usd=float(elig["price_usd"]),
                    tvl_usd=float(elig["tvl_usd"]),
                    volume_24h_usd=float(elig["volume_24h_usd"]),
                    duration_hours=app.settings.spotlight_boost_hours,
                    payer=str(ver.get("payer") or ""),
                    tx_signature=tx_sig,
                )
                app.notifier.notify_revenue(
                    "spotlight_boost",
                    float(ver.get("amount_usdc") or min_usdc),
                    str(ver.get("payer") or ""),
                    f"Boost:{elig['symbol']}",
                    lang,
                    currency=str(ver.get("currency") or "SOL"),
                    amount_sol=float(ver.get("amount_sol") or 0.0),
                )
                self._send_json(200, {"ok": True, "boost": boost_rec})
                return

            if path == "/api/swap/build":
                out_token = str(body.get("output_token") or body.get("token") or "SOL")
                in_token = str(body.get("input_token") or "USDC")
                raw_in_amt = body.get("input_amount")
                in_amt = float(raw_in_amt) if raw_in_amt not in (None, "") else None
                raw_in_raw = body.get("input_amount_raw")
                in_amt_raw = int(raw_in_raw) if raw_in_raw not in (None, "") else None
                amount_usd = float(body.get("amount_usd") or 100.0)
                slip_bps = int(body.get("slippage_bps") or 150)
                user_pk = body.get("user_public_key") or body.get("account")
                try:
                    preview = app.engines.quick_risk_preview(out_token, lang=lang)
                    if preview["swap_guard"] == "BLOCK":
                        self._send_json(403, {"blocked": True, "error": "Token blocked by AlphaGate Pre-Trade Guard.", "preview": preview})
                        return
                    swap = app.engines.build_swap_quote(
                        out_token,
                        amount_usd=amount_usd,
                        user_public_key=user_pk,
                        lang=lang,
                        input_token=in_token,
                        input_amount=in_amt,
                        input_amount_raw=in_amt_raw,
                        slippage_bps=slip_bps,
                        record_intent=True,
                    )
                    app.notifier.notify_swap_intent(
                        swap["output_symbol"],
                        float(swap.get("amount_usd") or amount_usd),
                        float(swap.get("est_net_integrator_fee_usd") or 0.0),
                        lang,
                        self._client_ip(),
                        channel="Web",
                        input_symbol=str(swap.get("input_symbol") or "USDC"),
                        input_amount=float(swap.get("input_amount") or amount_usd),
                        has_wallet=bool(user_pk),
                    )
                    self._send_json(200, {"guard": preview["swap_guard"], "safety_score": preview["safety_score"], "swap": swap})
                except Exception as exc:
                    self._send_json(400, {"error": str(exc)})
                return

            if path == "/api/swap/submitted":
                sig = str(body.get("tx_signature") or "").strip()
                if not (64 <= len(sig) <= 96):
                    self._send_json(400, {"error": "Invalid Solana transaction signature."})
                    return
                try:
                    b58decode(sig)
                except ValueError:
                    self._send_json(400, {"error": "Invalid Base58 transaction signature."})
                    return
                app.notifier.notify_swap_executed(
                    input_symbol=str(body.get("input_symbol") or "SOL")[:12],
                    input_amount=float(body.get("input_amount") or 0.0),
                    output_symbol=str(body.get("output_symbol") or "TOKEN")[:18],
                    amount_usd=float(body.get("amount_usd") or 0.0),
                    tx_signature=sig,
                    wallet=str(body.get("wallet") or ""),
                    lang=lang,
                    client_ip=self._client_ip(),
                    user_agent=self.headers.get("User-Agent", ""),
                )
                self._send_json(200, {"ok": True, "solscan_url": f"https://solscan.io/tx/{sig}"})
                return

            if path == "/api/actions/swap":
                mint = (qs.get("mint") or [body.get("mint") or KNOWN_TOKENS["SOL"]["mint"]])[0]
                amount_usd = float((qs.get("amount_usd") or [body.get("amount_usd") or "50"])[0])
                account = str(body.get("account") or "")
                raw_in_tok = str((qs.get("input_token") or [body.get("input_token") or ""])[0] or "").strip().upper()
                body_data = body.get("data") if isinstance(body.get("data"), dict) else {}
                raw_in_amt = str(
                    (qs.get("input_amount") or [body.get("input_amount") or body_data.get("amount") or ""])[0] or ""
                ).strip()
                in_amt: float | None = None
                if raw_in_amt and raw_in_amt != "{amount}":
                    try:
                        parsed_amt = float(raw_in_amt)
                        if parsed_amt > 0:
                            in_amt = parsed_amt
                    except ValueError:
                        in_amt = None
                in_tok = raw_in_tok or ("SOL" if in_amt is not None else "USDC")
                try:
                    preview = app.engines.quick_risk_preview(mint, lang=lang)
                    if preview["swap_guard"] == "BLOCK":
                        self._send_json(403, {"message": "Blocked by AlphaGate Pre-Trade Guard."})
                        return
                    swap = app.engines.build_swap_quote(
                        mint,
                        amount_usd=amount_usd,
                        user_public_key=account,
                        lang=lang,
                        input_token=in_tok,
                        input_amount=in_amt,
                    )
                    eff_usd = float(swap.get("amount_usd") or amount_usd)
                    eff_in_sym = str(swap.get("input_symbol") or in_tok)
                    eff_in_amt = float(swap.get("input_amount") or (in_amt if in_amt is not None else eff_usd))
                    app.notifier.notify_swap_intent(
                        swap["output_symbol"],
                        eff_usd,
                        float(swap.get("est_net_integrator_fee_usd") or 0.0),
                        lang,
                        self._client_ip(),
                        channel="Blink",
                        input_symbol=eff_in_sym,
                        input_amount=eff_in_amt,
                        has_wallet=bool(account),
                    )
                    self._send_json(
                        200,
                        {
                            "transaction": swap.get("swap_transaction_b64") or "",
                            "message": (
                                f"AlphaGate Safe Swap: {eff_in_amt:g} {eff_in_sym} -> {swap['output_symbol']} "
                                f"({swap['platform_fee_bps']} bps referral guard)."
                            ),
                            "jupiter_web_url": swap["jupiter_web_url"],
                        },
                        extra_headers={"X-Action-Version": "2.1.3", "X-Blockchain-Ids": "solana:5eykt4UsFv8P8NJdTREpY1vzqKqZKvdp"},
                    )
                except Exception as exc:
                    self._send_json(400, {"error": str(exc)})
                return

            if path == "/api/seo/harvest":
                if app.store.cache_get("seo_harvest_cooldown"):
                    self._send_json(
                        200,
                        {
                            "status": "cached_cooldown",
                            "total_discovered_tokens": len(app.store.list_discovered_tokens(limit=350)),
                        },
                    )
                    return
                res = harvest_trending_solana_tokens(app.settings, app.store)
                app.store.cache_set("seo_harvest_cooldown", True, ttl_sec=120.0)
                self._send_json(200, {"status": "ok", **res})
                return

            if path == "/api/x402/build-gasless-tx":
                payer = str(body.get("payer") or body.get("account") or "").strip()
                endpoint = str(body.get("endpoint") or "/api/pro/clmm-range").strip()
                price_usdc = (
                    app.settings.x402_price_dossier_usdc
                    if endpoint == "/api/pro/dossier"
                    else app.settings.x402_price_alpha_usdc
                )
                res = build_x402_gasless_usdc_tx(
                    app.settings,
                    app.rpc,
                    payer,
                    price_usdc,
                    supported_fetcher_fn=app.facilitator_supported_fn,
                )
                self._send_json(200 if res.get("ok") else 400, res)
                return

            if path in ("/api/pay/build-tx", "/api/actions/subscribe"):
                plan = str(body.get("plan") or (qs.get("plan") or ["pro_monthly"])[0]).strip()
                payer = str(body.get("payer") or body.get("account") or "").strip()
                explicit_cur = str(body.get("currency") or (qs.get("currency") or [""])[0]).strip().upper()
                currency = explicit_cur or ("SOL" if path == "/api/actions/subscribe" else "USDC")
                plan_prices = {
                    "x402_dossier": app.settings.x402_price_dossier_usdc,
                    "x402_alpha": app.settings.x402_price_alpha_usdc,
                    "x402_polyquant": app.settings.x402_price_polyquant_usdc,
                    "credit_pack": app.settings.credit_pack_usdc,
                    "pro_monthly": app.settings.pro_monthly_usdc,
                    "spotlight_boost": app.settings.spotlight_boost_usdc,
                }
                amount_usdc = float(plan_prices.get(plan, app.settings.credit_pack_usdc))
                sol_price_usd = app.engines.get_sol_price_usd()
                quote_id = secrets.token_hex(6)
                claim_token = secrets.token_urlsafe(18)
                memo = f"AlphaGate:{plan}:{quote_id}"
                if currency == "SOL":
                    tx_pack = build_unsigned_sol_checkout_tx(
                        rpc_client=app.rpc,
                        payer_pubkey=payer,
                        recipient_pubkey=app.settings.effective_merchant_wallet,
                        amount_usdc=amount_usdc,
                        sol_price_usd=sol_price_usd,
                        memo=memo,
                    )
                    msg_text = f"Pay {tx_pack['amount_sol']:.4f} SOL (~{amount_usdc:.2f} USDC) for AlphaGate {plan}"
                else:
                    tx_pack = build_unsigned_usdc_checkout_tx(
                        rpc_client=app.rpc,
                        payer_pubkey=payer,
                        recipient_pubkey=app.settings.effective_merchant_wallet,
                        usdc_mint=app.settings.usdc_mint,
                        amount_usdc=amount_usdc,
                        memo=memo,
                    )
                    if path == "/api/actions/subscribe" and not tx_pack.get("transaction"):
                        tx_pack = build_unsigned_sol_checkout_tx(
                            rpc_client=app.rpc,
                            payer_pubkey=payer,
                            recipient_pubkey=app.settings.effective_merchant_wallet,
                            amount_usdc=amount_usdc,
                            sol_price_usd=sol_price_usd,
                            memo=memo,
                        )
                        msg_text = f"Pay {tx_pack['amount_sol']:.4f} SOL (~{amount_usdc:.2f} USDC) for AlphaGate {plan}"
                    else:
                        tx_pack["currency"] = "USDC"
                        tx_pack["amount_sol"] = round(amount_usdc / sol_price_usd, 6)
                        tx_pack["sol_price_usd"] = sol_price_usd
                        msg_text = f"Pay {amount_usdc:.2f} USDC for AlphaGate {plan}"
                tx_pack.update(
                    {
                        "plan": plan,
                        "amount_usdc": amount_usdc,
                        "recipient": app.settings.effective_merchant_wallet,
                        "usdc_mint": app.settings.usdc_mint,
                        "message": msg_text,
                        "quote_id": quote_id,
                        "claim_token": claim_token,
                        "memo": memo,
                    }
                )
                app.store.cache_set(
                    f"payquote:{quote_id}",
                    {
                        "plan": plan,
                        "currency": tx_pack.get("currency") or currency,
                        "amount_usdc": amount_usdc,
                        "lamports": int(tx_pack.get("lamports") or 0),
                        "claim_hash": hash_claim_token(claim_token),
                        "payer": payer,
                        "created_at": time.time(),
                    },
                    ttl_sec=86400.0,
                )
                app.notifier.notify_checkout_intent(
                    f"{plan} [{tx_pack['currency']}]",
                    amount_usdc,
                    lang,
                    self._client_ip(),
                    self.headers.get("User-Agent", ""),
                )
                blink_hdrs = (
                    {"X-Action-Version": "2.1.3", "X-Blockchain-Ids": "solana:5eykt4UsFv8P8NJdTREpY1vzqKqZKvdp"}
                    if path == "/api/actions/subscribe"
                    else None
                )
                self._send_json(200, tx_pack, extra_headers=blink_hdrs)
                return

            if path == "/api/keys/purchase":
                plan = str(body.get("plan") or "credit_pack").strip()
                tx_sig = str(body.get("tx_signature") or body.get("signature") or "").strip()
                if plan not in ("credit_pack", "pro_monthly"):
                    self._send_json(400, {"error": "plan must be 'credit_pack' or 'pro_monthly'."})
                    return
                if not tx_sig:
                    self._send_json(400, {"error": "tx_signature is required."})
                    return
                if app.store.is_signature_used(tx_sig):
                    self._send_json(409, {"error": "Replay rejected: transaction signature already used."})
                    return

                min_usdc = app.settings.pro_monthly_usdc if plan == "pro_monthly" else app.settings.credit_pack_usdc
                credits = app.settings.pro_monthly_credits if plan == "pro_monthly" else app.settings.credit_pack_credits
                duration_days = 30 if plan == "pro_monthly" else None

                ver = verify_solana_payment(
                    rpc_client=app.rpc,
                    signature=tx_sig,
                    expected_recipient=app.settings.effective_merchant_wallet,
                    expected_usdc_mint=app.settings.usdc_mint,
                    min_usdc=min_usdc,
                    sol_price_usd=app.engines.get_sol_price_usd(),
                    quote_lookup=lambda qid: app.store.cache_get(f"payquote:{qid}"),
                    claim_token=str(body.get("claim_token") or self.headers.get("X-Payment-Claim", "") or ""),
                )
                if not ver.get("verified"):
                    self._send_json(402, {"verified": False, "error": ver.get("reason", "Payment verification failed.")})
                    return

                claimed = app.store.claim_payment_signature(
                    signature=tx_sig,
                    kind=plan,
                    payer=str(ver.get("payer") or "unknown"),
                    amount_usdc=float(ver.get("amount_usdc") or min_usdc),
                    endpoint="/api/keys/purchase",
                    lang=lang,
                )
                if not claimed:
                    self._send_json(409, {"error": "Replay rejected: transaction signature already used."})
                    return

                issued = app.store.issue_api_key(
                    plan=plan,
                    wallet=str(ver.get("payer") or ""),
                    credits=credits,
                    duration_days=duration_days,
                    tx_signature=tx_sig,
                    telegram_chat_id=str(body.get("telegram_chat_id") or ""),
                    webhook_url=str(body.get("webhook_url") or ""),
                )
                app.notifier.notify_revenue(
                    plan,
                    float(ver.get("amount_usdc") or min_usdc),
                    str(ver.get("payer") or ""),
                    "/api/keys/purchase",
                    lang,
                    currency=str(ver.get("currency") or "USDC"),
                    amount_sol=float(ver.get("amount_sol") or 0.0),
                )
                self._send_json(201, {"verified": True, "currency": ver.get("currency", "USDC"), **issued})
                return

            self._send_json(404, {"error": f"Unknown POST route: {path}"})

    return Handler
