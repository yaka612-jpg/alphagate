"""Monetized Dual-Mode MCP Server (HTTP POST /mcp + stdio) for AlphaGate.

Exposes 3 FREE funnel/referral tools and 3 PAID (x402 USDC or API Key Credit) tools
across all 8 supported languages.
"""

from __future__ import annotations

import json
from typing import Any

from .config import Settings
from .engines import AlphaGateEngines
from .i18n import SUPPORTED_LANGS, resolve_lang
from .polyquant_bridge import PolyQuantBridge
from .solana_pay import (
    SolanaRPCClient,
    build_x402_challenge,
    extract_api_key,
    extract_payment_signature,
    extract_x402_facilitator_payload,
    settle_via_x402_facilitator,
    verify_solana_payment,
)
from .store import AlphaGateStore

MCP_TOOLS: list[dict[str, Any]] = [
    {
        "name": "alphagate_quick_risk_check",
        "description": "[FREE] Quick Solana token safety score (0-100), ALLOW/WARN/BLOCK guard, and Jupiter referral Safe Swap link. Supports 8 languages (en, zh-TW, zh-CN, vi, ko, es, pt-BR, ru).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "token": {"type": "string", "description": "Token symbol (e.g. BONK, NVDAx, SOL) or Solana mint address"},
                "lang": {"type": "string", "enum": list(SUPPORTED_LANGS), "default": "en"},
            },
            "required": ["token"],
        },
    },
    {
        "name": "alphagate_build_safe_swap",
        "description": "[FREE — Jupiter Referral Monetized] Verifies token is not a BLOCKed honeypot and returns a live Jupiter swap quote + Blink URL / unsigned swap tx with 50 bps referral protection.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "output_token": {"type": "string", "description": "Destination Solana token symbol or mint"},
                "amount_usd": {"type": "number", "default": 100.0},
                "user_public_key": {"type": "string", "description": "Optional Solana wallet pubkey for unsigned tx"},
                "lang": {"type": "string", "enum": list(SUPPORTED_LANGS), "default": "en"},
            },
            "required": ["output_token"],
        },
    },
    {
        "name": "alphagate_polyquant_track_record",
        "description": "[FREE] Returns auto-updated verified closed Polymarket PROFIT_LOCK wins (anonymized ROI & price bands; live copy-feed is private).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "lang": {"type": "string", "enum": list(SUPPORTED_LANGS), "default": "en"},
            },
        },
    },
    {
        "name": "alphagate_full_trap_dossier",
        "description": "[PAID: 0.02 USDC via x402 (PayAI gasless facilitator supported) or ~0.00035 SOL, or 1 API Credit] Full Solana RPC Token-2022 audit, LP-vs-EOA whale separation, Helius fresh-wallet & shared-funder bundle forensics, and 4-tier ($500-$10K) live Jupiter exit slippage ladder.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "token": {"type": "string", "description": "Solana token symbol or mint address"},
                "trade_size_usd": {"type": "number", "default": 5000.0},
                "lang": {"type": "string", "enum": list(SUPPORTED_LANGS), "default": "en"},
                "api_key": {"type": "string", "description": "Optional AlphaGate API Key (ag_live_...)"},
                "payment_signature": {"type": "string", "description": "Optional Solana USDC or native SOL x402 tx signature"},
            },
            "required": ["token"],
        },
    },
    {
        "name": "alphagate_rwa_and_clmm_alpha",
        "description": "[PAID: 0.01 USDC via x402 or 1 API Credit] Live 24/7 Solana tokenized stock (NVDAx/TSLAx/SPYx/AAPLx) parity table AND 7-width CLMM optimal LP range with 7-day survival probability.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "token": {"type": "string", "default": "SOL", "description": "Token for CLMM range optimization"},
                "capital_usd": {"type": "number", "default": 2000.0},
                "lang": {"type": "string", "enum": list(SUPPORTED_LANGS), "default": "en"},
                "api_key": {"type": "string"},
                "payment_signature": {"type": "string"},
            },
        },
    },
    {
        "name": "alphagate_batch_risk_scan",
        "description": "[PAID: 0.03 USDC via x402 (PayAI gasless) or 2 API Credits] Batch-audit up to 10 Solana token mints/symbols in 1 single call ($0.003/token) for sniper bots & autonomous AI agents.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "tokens": {
                    "type": "array",
                    "items": {"type": "string"},
                    "minItems": 1,
                    "maxItems": 10,
                    "description": "Up to 10 Solana token symbols or mint addresses",
                },
                "lang": {"type": "string", "enum": list(SUPPORTED_LANGS), "default": "en"},
                "api_key": {"type": "string"},
                "payment_signature": {"type": "string"},
            },
            "required": ["tokens"],
        },
    },
]


def extract_payment_claim(headers: dict[str, str], args: dict[str, Any] | None = None) -> str:
    """Secret checkout claim token (never on-chain) that binds a quote-memo payment to its buyer."""
    lower_h = {k.lower(): (v or "").strip() for k, v in headers.items()}
    tok = lower_h.get("x-payment-claim") or ""
    if not tok and isinstance(args, dict):
        tok = str(args.get("payment_claim") or args.get("claim_token") or "").strip()
    return tok


def authorize_paid_access(
    settings: Settings,
    store: AlphaGateStore,
    rpc_client: SolanaRPCClient,
    headers: dict[str, str],
    args: dict[str, Any],
    price_usdc: float,
    credit_cost: int,
    endpoint: str,
    description: str,
    lang: str,
    sol_price_usd: float = 195.0,
    facilitator_post_fn: Any = None,
) -> tuple[bool, dict[str, Any]]:
    """Shared authorization gate for both REST (/api/pro/*) and MCP paid tools (API Key, x402 V2 PayAI Facilitator, or direct USDC/SOL tx)."""
    api_key = extract_api_key(headers, args)
    if api_key:
        res = store.consume_api_key(api_key, cost_credits=credit_cost)
        if res.get("valid"):
            return True, {"auth_mode": "api_key", "plan": res["plan"], "credits_remaining": res["credits_remaining"]}
        return False, build_x402_challenge(
            settings,
            resource_path=endpoint,
            price_usdc=price_usdc,
            description=description,
            lang=lang,
            error_message=str(res.get("reason") or "Invalid API Key"),
            sol_price_usd=sol_price_usd,
        )

    fac_payload = extract_x402_facilitator_payload(headers)
    if fac_payload is not None:
        f_ver = settle_via_x402_facilitator(
            settings=settings,
            payment_payload=fac_payload,
            price_usdc=price_usdc,
            resource_path=endpoint,
            description=description,
            facilitator_post_fn=facilitator_post_fn,
        )
        if not f_ver.get("verified"):
            return False, build_x402_challenge(
                settings,
                resource_path=endpoint,
                price_usdc=price_usdc,
                description=description,
                lang=lang,
                error_message=str(f_ver.get("reason") or "x402 facilitator verification failed."),
                sol_price_usd=sol_price_usd,
            )
        f_sig = str(f_ver["signature"])
        claimed = store.claim_payment_signature(
            signature=f_sig,
            kind="x402_facilitator",
            payer=str(f_ver.get("payer") or "x402_agent"),
            amount_usdc=float(f_ver.get("amount_usdc") or price_usdc),
            endpoint=endpoint,
            lang=lang,
        )
        if not claimed:
            return False, build_x402_challenge(
                settings,
                resource_path=endpoint,
                price_usdc=price_usdc,
                description=description,
                lang=lang,
                error_message="Replay rejected: Solana payment signature was already consumed.",
                sol_price_usd=sol_price_usd,
            )
        return True, {
            "auth_mode": "x402_facilitator",
            "currency": "USDC",
            "amount_usdc": f_ver["amount_usdc"],
            "amount_sol": 0.0,
            "payer": f_ver["payer"],
            "signature": f_sig,
            "settlement_response": f_ver.get("settlement_response"),
        }

    pay_sig = extract_payment_signature(headers, args)
    if pay_sig:
        if store.is_signature_used(pay_sig):
            return False, build_x402_challenge(
                settings,
                resource_path=endpoint,
                price_usdc=price_usdc,
                description=description,
                lang=lang,
                error_message="Replay rejected: Solana payment signature was already consumed.",
                sol_price_usd=sol_price_usd,
            )
        ver = verify_solana_payment(
            rpc_client=rpc_client,
            signature=pay_sig,
            expected_recipient=settings.effective_merchant_wallet,
            expected_usdc_mint=settings.usdc_mint,
            min_usdc=price_usdc,
            sol_price_usd=sol_price_usd,
            quote_lookup=lambda qid: store.cache_get(f"payquote:{qid}"),
            claim_token=extract_payment_claim(headers, args),
        )
        if not ver.get("verified"):
            return False, build_x402_challenge(
                settings,
                resource_path=endpoint,
                price_usdc=price_usdc,
                description=description,
                lang=lang,
                error_message=str(ver.get("reason") or "Solana USDC/SOL payment verification failed."),
                sol_price_usd=sol_price_usd,
            )
        currency = str(ver.get("currency") or "USDC").upper()
        claimed = store.claim_payment_signature(
            signature=pay_sig,
            kind="x402_call",
            payer=str(ver.get("payer") or "unknown"),
            amount_usdc=float(ver.get("amount_usdc") or price_usdc),
            endpoint=endpoint,
            lang=lang,
        )
        if not claimed:
            return False, build_x402_challenge(
                settings,
                resource_path=endpoint,
                price_usdc=price_usdc,
                description=description,
                lang=lang,
                error_message="Replay rejected: Solana payment signature was already consumed.",
                sol_price_usd=sol_price_usd,
            )
        return True, {
            "auth_mode": "x402_sol" if currency == "SOL" else "x402_usdc",
            "currency": currency,
            "amount_usdc": ver["amount_usdc"],
            "amount_sol": float(ver.get("amount_sol") or 0.0),
            "payer": ver["payer"],
        }

    return False, build_x402_challenge(
        settings,
        resource_path=endpoint,
        price_usdc=price_usdc,
        description=description,
        lang=lang,
        sol_price_usd=sol_price_usd,
    )


def handle_mcp_jsonrpc(
    settings: Settings,
    store: AlphaGateStore,
    engines: AlphaGateEngines,
    polyquant: PolyQuantBridge,
    rpc_client: SolanaRPCClient,
    payload: dict[str, Any],
    headers: dict[str, str] | None = None,
    notifier: Any = None,
    client_ip: str = "",
    user_agent: str = "",
    facilitator_post_fn: Any = None,
) -> dict[str, Any]:
    req_id = payload.get("id")
    method = payload.get("method", "")
    params = payload.get("params") or {}
    req_headers = headers or {}

    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": "2024-11-05",
                "serverInfo": {"name": "alphagate-mcp", "version": "1.0.0"},
                "capabilities": {"tools": {}},
            },
        }

    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": MCP_TOOLS}}

    if method == "tools/call":
        name = str(params.get("name") or "")
        args = params.get("arguments") or {}
        lang = resolve_lang(query_lang=args.get("lang"))
        try:
            if name == "alphagate_quick_risk_check":
                tok = str(args.get("token") or "BONK")
                res = engines.quick_risk_preview(tok, lang=lang)
                if notifier:
                    notifier.notify_mcp_call(name, tok, False, lang, client_ip, user_agent)
                return {"jsonrpc": "2.0", "id": req_id, "result": {"content": [{"type": "text", "text": json.dumps(res, indent=2, ensure_ascii=False)}]}}

            if name == "alphagate_build_safe_swap":
                out_tok = str(args.get("output_token") or "SOL")
                preview = engines.quick_risk_preview(out_tok, lang=lang)
                if preview["swap_guard"] == "BLOCK":
                    return {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "result": {
                            "isError": True,
                            "content": [{"type": "text", "text": json.dumps({"blocked": True, "preview": preview}, indent=2, ensure_ascii=False)}],
                        },
                    }
                swap = engines.build_swap_quote(
                    output_token=out_tok,
                    amount_usd=float(args.get("amount_usd", 100.0)),
                    user_public_key=args.get("user_public_key"),
                    lang=lang,
                )
                if notifier:
                    notifier.notify_mcp_call(name, out_tok, False, lang, client_ip, user_agent)
                return {"jsonrpc": "2.0", "id": req_id, "result": {"content": [{"type": "text", "text": json.dumps({"guard": preview["swap_guard"], "swap": swap}, indent=2, ensure_ascii=False)}]}}

            if name == "alphagate_polyquant_track_record":
                res = polyquant.get_public_track_record(lang=lang)
                if notifier:
                    notifier.notify_mcp_call(name, "track_record", False, lang, client_ip, user_agent)
                return {"jsonrpc": "2.0", "id": req_id, "result": {"content": [{"type": "text", "text": json.dumps(res, indent=2, ensure_ascii=False)}]}}

            if name == "alphagate_full_trap_dossier":
                tok = str(args.get("token") or "BONK")
                ok, info = authorize_paid_access(
                    settings, store, rpc_client, req_headers, args,
                    price_usdc=settings.x402_price_dossier_usdc,
                    credit_cost=1,
                    endpoint="/api/pro/dossier",
                    description="Full Solana Token-2022, whale & Kyle's Lambda risk dossier",
                    lang=lang,
                    sol_price_usd=engines.get_sol_price_usd(),
                    facilitator_post_fn=facilitator_post_fn,
                )
                if not ok:
                    if notifier:
                        has_cred = bool(
                            extract_api_key(req_headers, args)
                            or extract_x402_facilitator_payload(req_headers) is not None
                            or extract_payment_signature(req_headers, args)
                        )
                        if has_cred and hasattr(notifier, "notify_payment_failed"):
                            notifier.notify_payment_failed(
                                f"MCP:{name} ({tok})",
                                settings.x402_price_dossier_usdc,
                                str(info.get("error") or "Payment verification failed"),
                                lang,
                                client_ip,
                                user_agent,
                            )
                        elif hasattr(notifier, "notify_x402_quote_probe"):
                            notifier.notify_x402_quote_probe(
                                f"MCP:{name} ({tok})",
                                settings.x402_price_dossier_usdc,
                                lang,
                                client_ip,
                                user_agent,
                            )
                    return {"jsonrpc": "2.0", "id": req_id, "result": {"isError": True, "content": [{"type": "text", "text": json.dumps(info, indent=2, ensure_ascii=False)}]}}
                res = engines.full_trap_dossier(
                    tok,
                    trade_size_usd=float(args.get("trade_size_usd", 5000.0)),
                    lang=lang,
                )
                res["billing"] = info
                if notifier:
                    if info.get("auth_mode") in ("x402_usdc", "x402_sol", "x402_facilitator"):
                        notifier.notify_revenue(
                            "mcp_x402",
                            float(info.get("amount_usdc") or settings.x402_price_dossier_usdc),
                            str(info.get("payer") or ""),
                            f"MCP:{name} ({tok})",
                            lang,
                            currency=str(info.get("currency") or "USDC"),
                            amount_sol=float(info.get("amount_sol") or 0.0),
                        )
                    else:
                        notifier.notify_mcp_call(name, tok, True, lang, client_ip, user_agent)
                return {"jsonrpc": "2.0", "id": req_id, "result": {"content": [{"type": "text", "text": json.dumps(res, indent=2, ensure_ascii=False)}]}}

            if name == "alphagate_rwa_and_clmm_alpha":
                tok = str(args.get("token") or "SOL")
                ok, info = authorize_paid_access(
                    settings, store, rpc_client, req_headers, args,
                    price_usdc=settings.x402_price_alpha_usdc,
                    credit_cost=1,
                    endpoint="/api/pro/clmm-range",
                    description="24/7 Solana RWA parity arbitrage + 7-width CLMM LP range optimizer",
                    lang=lang,
                    sol_price_usd=engines.get_sol_price_usd(),
                    facilitator_post_fn=facilitator_post_fn,
                )
                if not ok:
                    if notifier:
                        has_cred = bool(
                            extract_api_key(req_headers, args)
                            or extract_x402_facilitator_payload(req_headers) is not None
                            or extract_payment_signature(req_headers, args)
                        )
                        if has_cred and hasattr(notifier, "notify_payment_failed"):
                            notifier.notify_payment_failed(
                                f"MCP:{name} ({tok})",
                                settings.x402_price_alpha_usdc,
                                str(info.get("error") or "Payment verification failed"),
                                lang,
                                client_ip,
                                user_agent,
                            )
                        elif hasattr(notifier, "notify_x402_quote_probe"):
                            notifier.notify_x402_quote_probe(
                                f"MCP:{name} ({tok})",
                                settings.x402_price_alpha_usdc,
                                lang,
                                client_ip,
                                user_agent,
                            )
                    return {"jsonrpc": "2.0", "id": req_id, "result": {"isError": True, "content": [{"type": "text", "text": json.dumps(info, indent=2, ensure_ascii=False)}]}}
                rwa = engines.scan_rwa_arbitrage(lang=lang, paid=True)
                clmm = engines.optimize_clmm_range(
                    tok,
                    capital_usd=float(args.get("capital_usd", 2000.0)),
                    lang=lang,
                )
                if notifier:
                    if info.get("auth_mode") in ("x402_usdc", "x402_sol", "x402_facilitator"):
                        notifier.notify_revenue(
                            "mcp_x402",
                            float(info.get("amount_usdc") or settings.x402_price_alpha_usdc),
                            str(info.get("payer") or ""),
                            f"MCP:{name} ({tok})",
                            lang,
                            currency=str(info.get("currency") or "USDC"),
                            amount_sol=float(info.get("amount_sol") or 0.0),
                        )
                    else:
                        notifier.notify_mcp_call(name, tok, True, lang, client_ip, user_agent)
                return {"jsonrpc": "2.0", "id": req_id, "result": {"content": [{"type": "text", "text": json.dumps({"billing": info, "rwa_arbitrage": rwa, "clmm_optimizer": clmm}, indent=2, ensure_ascii=False)}]}}

            if name == "alphagate_batch_risk_scan":
                raw_toks = args.get("tokens") if isinstance(args.get("tokens"), list) else []
                toks = [str(t).strip() for t in raw_toks if str(t).strip()][:10]
                ok, info = authorize_paid_access(
                    settings, store, rpc_client, req_headers, args,
                    price_usdc=0.03,
                    credit_cost=2,
                    endpoint="/api/pro/batch-audit",
                    description="Batch Solana Token-2022, whale & slippage risk scan for up to 10 tokens",
                    lang=lang,
                    sol_price_usd=engines.get_sol_price_usd(),
                    facilitator_post_fn=facilitator_post_fn,
                )
                if not ok:
                    if notifier:
                        has_cred = bool(
                            extract_api_key(req_headers, args)
                            or extract_x402_facilitator_payload(req_headers) is not None
                            or extract_payment_signature(req_headers, args)
                        )
                        if has_cred and hasattr(notifier, "notify_payment_failed"):
                            notifier.notify_payment_failed(
                                f"MCP:{name} ({len(toks)} tokens)",
                                0.03,
                                str(info.get("error") or "Payment verification failed"),
                                lang,
                                client_ip,
                                user_agent,
                            )
                        elif hasattr(notifier, "notify_x402_quote_probe"):
                            notifier.notify_x402_quote_probe(
                                f"MCP:{name} ({len(toks)} tokens)",
                                0.03,
                                lang,
                                client_ip,
                                user_agent,
                            )
                    return {"jsonrpc": "2.0", "id": req_id, "result": {"isError": True, "content": [{"type": "text", "text": json.dumps(info, indent=2, ensure_ascii=False)}]}}
                batch_out = []
                for t in toks:
                    try:
                        batch_out.append({"query": t, "ok": True, "audit": engines.quick_risk_preview(t, lang=lang)})
                    except Exception as exc:
                        batch_out.append({"query": t, "ok": False, "error": str(exc)})
                if notifier:
                    if info.get("auth_mode") in ("x402_usdc", "x402_sol", "x402_facilitator"):
                        notifier.notify_revenue(
                            "mcp_x402_batch",
                            float(info.get("amount_usdc") or 0.03),
                            str(info.get("payer") or ""),
                            f"MCP:{name} ({len(toks)} tokens)",
                            lang,
                            currency=str(info.get("currency") or "USDC"),
                            amount_sol=float(info.get("amount_sol") or 0.0),
                        )
                    else:
                        notifier.notify_mcp_call(name, f"{len(toks)} tokens", True, lang, client_ip, user_agent)
                return {"jsonrpc": "2.0", "id": req_id, "result": {"content": [{"type": "text", "text": json.dumps({"count": len(batch_out), "billing": info, "results": batch_out}, indent=2, ensure_ascii=False)}]}}

            if name == "alphagate_polyquant_live_signals":
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "isError": True,
                        "content": [{"type": "text", "text": json.dumps({"disabled": True, "error": "Live PolyQuant signal unlocking is private and currently closed."}, ensure_ascii=False)}],
                    },
                }

            return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"Unknown MCP tool: {name}"}}
        except Exception as exc:
            return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32000, "message": str(exc)}}

    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"Unsupported MCP method: {method}"}}
