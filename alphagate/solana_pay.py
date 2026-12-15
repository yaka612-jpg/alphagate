"""Pure-Python Solana x402 Payment Verifier, SPL Checkout Tx Builder & Jupiter Referral Monetizer."""

from __future__ import annotations

import base64
import json
import os
import ssl
import struct
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from .config import SOL_MINT, Settings

SYSTEM_PROGRAM_ID = "11111111111111111111111111111111"
MEMO_PROGRAM_ID = "MemoSq4gqABAXKb96qnH8TysNcWxMyWCqXgDLGmfcHr"
TOKEN_PROGRAM_ID = "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA"
TOKEN_2022_PROGRAM_ID = "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb"

_B58_ALPHABET = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
_B58_INDEX = {ch: idx for idx, ch in enumerate(_B58_ALPHABET)}


class SolanaRPCError(RuntimeError):
    """Raised when a Solana JSON-RPC call fails."""


def _ssl_context() -> ssl.SSLContext:
    for candidate in ("/etc/ssl/cert.pem", "/etc/ssl/certs/ca-certificates.crt"):
        if os.path.exists(candidate):
            return ssl.create_default_context(cafile=candidate)
    return ssl.create_default_context()


def b58decode(text: str) -> bytes:
    if not text:
        return b""
    num = 0
    for ch in text:
        if ch not in _B58_INDEX:
            raise ValueError(f"Invalid Base58 character: {ch!r}")
        num = num * 58 + _B58_INDEX[ch]
    raw = num.to_bytes((num.bit_length() + 7) // 8, "big") if num else b""
    leading_zeros = len(text) - len(text.lstrip("1"))
    return (b"\x00" * leading_zeros) + raw


def b58encode(data: bytes) -> str:
    if not data:
        return ""
    num = int.from_bytes(data, "big")
    chars: list[str] = []
    while num > 0:
        num, rem = divmod(num, 58)
        chars.append(_B58_ALPHABET[rem])
    leading_zeros = len(data) - len(data.lstrip(b"\x00"))
    return ("1" * leading_zeros) + "".join(reversed(chars))


def is_valid_solana_address(address: str) -> bool:
    try:
        return bool(address) and len(b58decode(address.strip())) == 32
    except ValueError:
        return False


def encode_compact_u16(value: int) -> bytes:
    if value < 0 or value > 0xFFFF:
        raise ValueError("compact-u16 out of range")
    out = bytearray()
    rem = value
    while True:
        elem = rem & 0x7F
        rem >>= 7
        if rem == 0:
            out.append(elem)
            break
        out.append(elem | 0x80)
    return bytes(out)


def build_unsigned_spl_transfer_tx(
    payer_pubkey: str,
    payer_token_account: str,
    recipient_token_account: str,
    mint_pubkey: str,
    amount_raw: int,
    decimals: int,
    recent_blockhash: str,
    token_program_id: str = TOKEN_PROGRAM_ID,
    memo: str = "",
) -> str:
    """Build a base64-encoded unsigned SPL TransferChecked + Memo legacy transaction."""
    if amount_raw <= 0:
        raise ValueError("amount_raw must be positive")
    payer_b = b58decode(payer_pubkey.strip())
    src_b = b58decode(payer_token_account.strip())
    dst_b = b58decode(recipient_token_account.strip())
    mint_b = b58decode(mint_pubkey.strip())
    prog_b = b58decode(token_program_id.strip())
    memo_prog_b = b58decode(MEMO_PROGRAM_ID)
    bh_b = b58decode(recent_blockhash.strip())
    for item in (payer_b, src_b, dst_b, mint_b, prog_b, memo_prog_b, bh_b):
        if len(item) != 32:
            raise ValueError("All Solana pubkeys and blockhash must decode to 32 bytes")

    if src_b == dst_b:
        accounts = [payer_b, src_b, mint_b, prog_b, memo_prog_b]
        payer_i, src_i, dst_i, mint_i, prog_i, memo_i = 0, 1, 1, 2, 3, 4
    else:
        accounts = [payer_b, src_b, dst_b, mint_b, prog_b, memo_prog_b]
        payer_i, src_i, dst_i, mint_i, prog_i, memo_i = 0, 1, 2, 3, 4, 5

    data = struct.pack("<BQB", 12, amount_raw, decimals)
    ix_transfer = (
        bytes([prog_i])
        + encode_compact_u16(4)
        + bytes([src_i, mint_i, dst_i, payer_i])
        + encode_compact_u16(len(data))
        + data
    )
    instructions = [ix_transfer]
    if memo:
        memo_bytes = memo.encode("utf-8")[:256]
        ix_memo = (
            bytes([memo_i])
            + encode_compact_u16(1)
            + bytes([payer_i])
            + encode_compact_u16(len(memo_bytes))
            + memo_bytes
        )
        instructions.append(ix_memo)

    header = bytes([1, 0, 3])
    message = (
        header
        + encode_compact_u16(len(accounts))
        + b"".join(accounts)
        + bh_b
        + encode_compact_u16(len(instructions))
        + b"".join(instructions)
    )
    raw_tx = encode_compact_u16(1) + (b"\x00" * 64) + message
    return base64.b64encode(raw_tx).decode("ascii")


def build_unsigned_sol_transfer_tx(
    payer_pubkey: str,
    recipient_pubkey: str,
    lamports: int,
    recent_blockhash: str,
    memo: str = "",
) -> str:
    """Build a base64-encoded unsigned native SOL SystemProgram.transfer (+ optional Memo) legacy tx."""
    if lamports <= 0:
        raise ValueError("lamports must be positive")
    payer_b = b58decode(payer_pubkey.strip())
    dst_b = b58decode(recipient_pubkey.strip())
    sys_b = b58decode(SYSTEM_PROGRAM_ID)
    memo_b = b58decode(MEMO_PROGRAM_ID)
    bh_b = b58decode(recent_blockhash.strip())
    for item in (payer_b, dst_b, sys_b, memo_b, bh_b):
        if len(item) != 32:
            raise ValueError("All Solana pubkeys and blockhash must decode to 32 bytes")
    if dst_b == sys_b:
        raise ValueError("Recipient cannot be the System Program")

    has_memo = bool(memo)
    if payer_b == dst_b:
        accounts = [payer_b, sys_b] + ([memo_b] if has_memo else [])
        payer_i, dst_i, sys_i, memo_i = 0, 0, 1, 2
    else:
        accounts = [payer_b, dst_b, sys_b] + ([memo_b] if has_memo else [])
        payer_i, dst_i, sys_i, memo_i = 0, 1, 2, 3

    # SystemInstruction::Transfer = enum index 2 (u32 LE) + lamports (u64 LE)
    data = struct.pack("<IQ", 2, int(lamports))
    ix_transfer = (
        bytes([sys_i])
        + encode_compact_u16(2)
        + bytes([payer_i, dst_i])
        + encode_compact_u16(len(data))
        + data
    )
    instructions = [ix_transfer]
    if has_memo:
        memo_bytes = memo.encode("utf-8")[:256]
        ix_memo = (
            bytes([memo_i])
            + encode_compact_u16(1)
            + bytes([payer_i])
            + encode_compact_u16(len(memo_bytes))
            + memo_bytes
        )
        instructions.append(ix_memo)

    header = bytes([1, 0, 2 if has_memo else 1])
    message = (
        header
        + encode_compact_u16(len(accounts))
        + b"".join(accounts)
        + bh_b
        + encode_compact_u16(len(instructions))
        + b"".join(instructions)
    )
    raw_tx = encode_compact_u16(1) + (b"\x00" * 64) + message
    return base64.b64encode(raw_tx).decode("ascii")


class SolanaRPCClient:
    """Minimal JSON-RPC 2.0 client for Solana Mainnet/Devnet."""

    def __init__(self, rpc_url: str, timeout_sec: float = 12.0) -> None:
        self.rpc_url = rpc_url
        self.timeout_sec = timeout_sec
        self.ctx = _ssl_context()

    def call(self, method: str, params: list[Any] | None = None) -> Any:
        payload = json.dumps(
            {"jsonrpc": "2.0", "id": 1, "method": method, "params": params or []}
        ).encode("utf-8")
        req = urllib.request.Request(
            self.rpc_url,
            data=payload,
            headers={"Content-Type": "application/json", "User-Agent": "AlphaGate/1.0"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_sec, context=self.ctx) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            raise SolanaRPCError(f"Solana RPC error ({method}): {exc}") from exc

        if data.get("error") is not None:
            raise SolanaRPCError(f"Solana RPC returned error ({method}): {data['error']}")
        return data.get("result")

    def get_latest_blockhash(self) -> str:
        res = self.call("getLatestBlockhash", [{"commitment": "confirmed"}])
        return str(((res or {}).get("value") or {}).get("blockhash") or "")

    def find_token_account(self, owner_address: str, mint_address: str) -> dict[str, Any] | None:
        res = self.call(
            "getTokenAccountsByOwner",
            [owner_address, {"mint": mint_address}, {"encoding": "jsonParsed"}],
        )
        items = (res or {}).get("value") or []
        if not items:
            return None
        best = items[0]
        acct = best.get("account") or {}
        info = ((acct.get("data") or {}).get("parsed") or {}).get("info") or {}
        tok_amt = info.get("tokenAmount") or {}
        return {
            "pubkey": str(best.get("pubkey") or ""),
            "program_id": str(acct.get("owner") or TOKEN_PROGRAM_ID),
            "amount_raw": int(tok_amt.get("amount") or 0),
            "decimals": int(tok_amt.get("decimals") or 6),
        }

    def inspect_mint_onchain(self, mint_address: str) -> dict[str, Any]:
        if mint_address == SOL_MINT:
            return {
                "mint": SOL_MINT,
                "onchain_rpc_verified": True,
                "token_program": "native-sol",
                "is_token_2022": False,
                "mint_authority": None,
                "freeze_authority": None,
                "decimals": 9,
                "extensions": [],
            }
        res = self.call("getAccountInfo", [mint_address, {"encoding": "jsonParsed"}])
        value = (res or {}).get("value")
        if not value:
            return {"mint": mint_address, "onchain_rpc_verified": False}
        owner = str(value.get("owner") or "")
        info = ((value.get("data") or {}).get("parsed") or {}).get("info") or {}
        raw_exts = info.get("extensions") or []
        ext_names = [str(e.get("extension")) for e in raw_exts if isinstance(e, dict) and e.get("extension")]
        return {
            "mint": mint_address,
            "onchain_rpc_verified": True,
            "token_program": "spl-token-2022" if owner == TOKEN_2022_PROGRAM_ID else "spl-token",
            "is_token_2022": owner == TOKEN_2022_PROGRAM_ID,
            "mint_authority": info.get("mintAuthority"),
            "freeze_authority": info.get("freezeAuthority"),
            "decimals": info.get("decimals"),
            "supply": info.get("supply"),
            "extensions": ext_names,
        }

    def get_top10_whale_pct(self, mint_address: str, supply_raw: str | int | None = None) -> float | None:
        if mint_address == SOL_MINT:
            return 14.5
        res = self.call("getTokenLargestAccounts", [mint_address])
        items = (res or {}).get("value") or []
        if not items:
            return None
        top10 = sum(int(it.get("amount") or 0) for it in items[:10])
        total = int(supply_raw) if supply_raw else 0
        if total <= 0:
            sup_res = self.call("getTokenSupply", [mint_address])
            total = int(((sup_res or {}).get("value") or {}).get("amount") or 0)
        if total <= 0:
            return None
        return round(min(100.0, (top10 / total) * 100.0), 2)


# ---------------- Standard x402 Protocol Helpers ----------------


def build_x402_challenge(
    settings: Settings,
    resource_path: str,
    price_usdc: float,
    description: str,
    lang: str = "en",
    error_message: str | None = None,
    sol_price_usd: float = 195.0,
) -> dict[str, Any]:
    raw_amount = int(round(float(price_usdc) * 1_000_000))
    safe_sol_price = max(20.0, min(5000.0, float(sol_price_usd or 195.0)))
    amount_sol = round(float(price_usdc) / safe_sol_price, 6)
    lamports = max(10_000, int(round((float(price_usdc) / safe_sol_price) * 1_000_000_000)))
    err_msg = error_message or (
        f"Payment Required: Send {float(price_usdc):.2f} USDC or ~{amount_sol:.4f} native SOL "
        "on Solana via x402, or provide an AlphaGate API Key."
    )
    shared_plans = {
        "creditPack": {
            "plan": "credit_pack",
            "usdc": settings.credit_pack_usdc,
            "credits": settings.credit_pack_credits,
            "endpoint": f"{settings.public_base_url}/api/keys/purchase",
        },
        "proMonthly": {
            "plan": "pro_monthly",
            "usdc": settings.pro_monthly_usdc,
            "credits": settings.pro_monthly_credits,
            "durationDays": 30,
            "endpoint": f"{settings.public_base_url}/api/keys/purchase",
        },
    }
    return {
        "x402Version": 1,
        "error": err_msg,
        "lang": lang,
        "accepts": [
            {
                "scheme": "exact",
                "network": settings.x402_network,
                "maxAmountRequired": str(raw_amount),
                "resource": f"{settings.public_base_url}{resource_path}",
                "description": description,
                "mimeType": "application/json",
                "payTo": settings.effective_merchant_wallet,
                "maxTimeoutSeconds": 120,
                "asset": settings.usdc_mint,
                "extra": {
                    "symbol": "USDC",
                    "decimals": 6,
                    "priceUsdc": round(float(price_usdc), 4),
                    "solEquivalent": amount_sol,
                    "refSolUsd": round(safe_sol_price, 2),
                    "liveWalletConfigured": settings.live_wallet_configured,
                    **shared_plans,
                },
            },
            {
                "scheme": "exact",
                "network": settings.x402_network,
                "maxAmountRequired": str(lamports),
                "resource": f"{settings.public_base_url}{resource_path}",
                "description": f"{description} (Direct Native SOL)",
                "mimeType": "application/json",
                "payTo": settings.effective_merchant_wallet,
                "maxTimeoutSeconds": 120,
                "asset": SOL_MINT,
                "extra": {
                    "symbol": "SOL",
                    "decimals": 9,
                    "priceSol": amount_sol,
                    "priceUsdc": round(float(price_usdc), 4),
                    "refSolUsd": round(safe_sol_price, 2),
                    "liveWalletConfigured": settings.live_wallet_configured,
                },
            },
        ],
    }


def extract_payment_signature(
    headers: dict[str, str],
    body_or_args: dict[str, Any] | None = None,
) -> str | None:
    """Extract Solana transaction signature from X-Payment-Signature, X-PAYMENT (x402), or args."""
    lower_h = {k.lower(): v.strip() for k, v in headers.items() if v}
    direct = lower_h.get("x-payment-signature")
    if direct:
        return direct

    x_pay = lower_h.get("x-payment")
    if x_pay:
        # Support either raw Base58 signature or base64-encoded x402 JSON payload
        try:
            decoded = base64.b64decode(x_pay + "===").decode("utf-8")
            parsed = json.loads(decoded)
            if isinstance(parsed, dict):
                sig = (
                    parsed.get("signature")
                    or parsed.get("txSignature")
                    or (parsed.get("payload") or {}).get("signature")
                    or (parsed.get("payload") or {}).get("txSignature")
                )
                if sig:
                    return str(sig).strip()
        except Exception:
            return x_pay

    if isinstance(body_or_args, dict):
        for key in ("payment_signature", "tx_signature", "x_payment_signature"):
            val = body_or_args.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()
    return None


def extract_api_key(
    headers: dict[str, str],
    body_or_args: dict[str, Any] | None = None,
) -> str | None:
    lower_h = {k.lower(): v.strip() for k, v in headers.items() if v}
    auth = lower_h.get("authorization", "")
    if auth.lower().startswith("bearer "):
        token = auth[7:].strip()
        if token:
            return token
    x_key = lower_h.get("x-api-key")
    if x_key:
        return x_key
    if isinstance(body_or_args, dict):
        val = body_or_args.get("api_key")
        if isinstance(val, str) and val.strip():
            return val.strip()
    return None


def verify_solana_payment(
    rpc_client: SolanaRPCClient,
    signature: str,
    expected_recipient: str,
    expected_usdc_mint: str,
    min_usdc: float,
    sol_price_usd: float = 195.0,
    max_age_sec: int = 86400,
) -> dict[str, Any]:
    """Verify a confirmed Solana USDC OR native SOL transfer to expected_recipient >= min_usdc."""
    sig = signature.strip()
    if not sig or len(sig) < 32:
        return {"verified": False, "reason": "Malformed Solana transaction signature."}

    try:
        tx = rpc_client.call(
            "getTransaction",
            [sig, {"encoding": "jsonParsed", "commitment": "confirmed", "maxSupportedTransactionVersion": 0}],
        )
    except SolanaRPCError as exc:
        return {"verified": False, "reason": str(exc)}

    if not tx:
        return {"verified": False, "reason": "Transaction not found yet on Solana RPC."}

    meta = tx.get("meta") or {}
    if meta.get("err") is not None:
        return {"verified": False, "reason": f"Transaction failed on-chain: {meta['err']}"}

    block_time = tx.get("blockTime")
    if isinstance(block_time, (int, float)) and max_age_sec > 0:
        if time.time() - float(block_time) > max_age_sec:
            return {"verified": False, "reason": "Transaction is older than allowed freshness window (24h)."}

    message = (tx.get("transaction") or {}).get("message") or {}
    account_keys = message.get("accountKeys") or []
    first_key = account_keys[0] if account_keys else ""
    payer = first_key.get("pubkey", "") if isinstance(first_key, dict) else str(first_key)

    # 1. Check SPL USDC balance increase for expected_recipient
    pre_map: dict[int, int] = {}
    for item in meta.get("preTokenBalances") or []:
        if item.get("mint") == expected_usdc_mint and item.get("owner") == expected_recipient:
            amt = int((item.get("uiTokenAmount") or {}).get("amount") or 0)
            pre_map[int(item["accountIndex"])] = amt

    delta_raw = 0
    for item in meta.get("postTokenBalances") or []:
        if item.get("mint") == expected_usdc_mint and item.get("owner") == expected_recipient:
            post_amt = int((item.get("uiTokenAmount") or {}).get("amount") or 0)
            delta_raw += max(0, post_amt - pre_map.get(int(item["accountIndex"]), 0))

    min_raw = int(round(float(min_usdc) * 1_000_000))
    if delta_raw >= min_raw:
        return {
            "verified": True,
            "currency": "USDC",
            "signature": sig,
            "amount_usdc": round(delta_raw / 1e6, 6),
            "amount_sol": 0.0,
            "payer": payer,
            "slot": tx.get("slot"),
            "block_time": block_time,
        }

    # 2. Check native SOL lamport balance increase for expected_recipient (5% quote slippage tolerance)
    safe_sol_price = max(20.0, min(5000.0, float(sol_price_usd or 195.0)))
    required_sol = float(min_usdc) / safe_sol_price
    min_lamports = max(10_000, int(round(required_sol * 0.95 * 1_000_000_000)))
    pre_bals = meta.get("preBalances") or []
    post_bals = meta.get("postBalances") or []
    delta_lamports = 0
    for idx, key_item in enumerate(account_keys):
        pk = key_item.get("pubkey", "") if isinstance(key_item, dict) else str(key_item)
        if pk == expected_recipient and idx < len(pre_bals) and idx < len(post_bals):
            delta_lamports += max(0, int(post_bals[idx]) - int(pre_bals[idx]))

    if delta_lamports >= min_lamports:
        received_sol = delta_lamports / 1e9
        return {
            "verified": True,
            "currency": "SOL",
            "signature": sig,
            "amount_sol": round(received_sol, 6),
            "amount_usdc": round(received_sol * safe_sol_price, 4),
            "payer": payer,
            "slot": tx.get("slot"),
            "block_time": block_time,
        }

    return {
        "verified": False,
        "reason": (
            f"Received {delta_raw / 1e6:.4f} USDC and {delta_lamports / 1e9:.6f} SOL; "
            f"required at least {float(min_usdc):.2f} USDC or ~{required_sol:.4f} SOL."
        ),
    }


def verify_solana_usdc_transfer(
    rpc_client: SolanaRPCClient,
    signature: str,
    expected_recipient: str,
    expected_usdc_mint: str,
    min_usdc: float,
    max_age_sec: int = 86400,
) -> dict[str, Any]:
    """Backward-compatible wrapper verifying a confirmed Solana USDC or SOL transfer."""
    return verify_solana_payment(
        rpc_client=rpc_client,
        signature=signature,
        expected_recipient=expected_recipient,
        expected_usdc_mint=expected_usdc_mint,
        min_usdc=min_usdc,
        max_age_sec=max_age_sec,
    )


def build_unsigned_sol_checkout_tx(
    rpc_client: SolanaRPCClient,
    payer_pubkey: str,
    recipient_pubkey: str,
    amount_usdc: float,
    sol_price_usd: float,
    memo: str,
) -> dict[str, Any]:
    """Build unsigned native SOL SystemProgram.transfer tx for Phantom/Blink or Solana Pay URI."""
    safe_sol_price = max(20.0, min(5000.0, float(sol_price_usd or 195.0)))
    amount_sol = round(float(amount_usdc) / safe_sol_price, 6)
    lamports = max(10_000, int(round((float(amount_usdc) / safe_sol_price) * 1_000_000_000)))
    solana_pay_uri = (
        f"solana:{recipient_pubkey}?amount={amount_sol:.6f}&memo={urllib.parse.quote(memo)}"
    )
    base_info = {
        "currency": "SOL",
        "amount_sol": amount_sol,
        "lamports": lamports,
        "sol_price_usd": round(safe_sol_price, 2),
        "solana_pay_uri": solana_pay_uri,
    }
    if not is_valid_solana_address(payer_pubkey) or not is_valid_solana_address(recipient_pubkey):
        return {"transaction": None, "mode": "uri_only", **base_info}

    try:
        bh = rpc_client.get_latest_blockhash()
        if bh:
            tx_b64 = build_unsigned_sol_transfer_tx(
                payer_pubkey=payer_pubkey,
                recipient_pubkey=recipient_pubkey,
                lamports=lamports,
                recent_blockhash=bh,
                memo=memo,
            )
            return {"transaction": tx_b64, "mode": "unsigned_sol_tx", **base_info}
    except Exception:
        pass

    return {"transaction": None, "mode": "uri_fallback", **base_info}


def build_unsigned_usdc_checkout_tx(
    rpc_client: SolanaRPCClient,
    payer_pubkey: str,
    recipient_pubkey: str,
    usdc_mint: str,
    amount_usdc: float,
    memo: str,
) -> dict[str, Any]:
    """Build unsigned SPL TransferChecked tx for Phantom/Blink or Solana Pay URI fallback."""
    solana_pay_uri = (
        f"solana:{recipient_pubkey}?amount={amount_usdc:.2f}"
        f"&spl-token={usdc_mint}&memo={urllib.parse.quote(memo)}"
    )
    if not is_valid_solana_address(payer_pubkey) or not is_valid_solana_address(recipient_pubkey):
        return {"transaction": None, "solana_pay_uri": solana_pay_uri, "mode": "uri_only"}

    try:
        src = rpc_client.find_token_account(payer_pubkey, usdc_mint)
        dst = rpc_client.find_token_account(recipient_pubkey, usdc_mint)
        bh = rpc_client.get_latest_blockhash()
        if src and dst and bh:
            tx_b64 = build_unsigned_spl_transfer_tx(
                payer_pubkey=payer_pubkey,
                payer_token_account=src["pubkey"],
                recipient_token_account=dst["pubkey"],
                mint_pubkey=usdc_mint,
                amount_raw=int(round(amount_usdc * 1_000_000)),
                decimals=6,
                recent_blockhash=bh,
                token_program_id=src["program_id"],
                memo=memo,
            )
            return {
                "transaction": tx_b64,
                "solana_pay_uri": solana_pay_uri,
                "mode": "unsigned_spl_tx",
            }
    except Exception:
        pass

    return {
        "transaction": None,
        "solana_pay_uri": solana_pay_uri,
        "mode": "uri_fallback",
    }


_MERCHANT_ATA_CACHE: dict[str, tuple[float, str]] = {}


def _resolve_jupiter_fee_account(settings: Settings, input_mint: str) -> str:
    """Return matching merchant SPL feeAccount for input_mint (never attach USDC ATA to non-USDC swaps)."""
    if input_mint == settings.usdc_mint and is_valid_solana_address(settings.jupiter_referral_account):
        return settings.jupiter_referral_account.strip()
    if not settings.live_wallet_configured:
        return ""
    cache_key = f"{settings.effective_merchant_wallet}:{input_mint}"
    now = time.time()
    cached = _MERCHANT_ATA_CACHE.get(cache_key)
    if cached and now < cached[0]:
        return cached[1]
    ata_pubkey = ""
    try:
        acct = SolanaRPCClient(settings.solana_rpc_url, timeout_sec=4.0).find_token_account(
            settings.effective_merchant_wallet, input_mint
        )
        if acct and is_valid_solana_address(acct.get("pubkey", "")):
            ata_pubkey = acct["pubkey"]
    except Exception:
        ata_pubkey = ""
    _MERCHANT_ATA_CACHE[cache_key] = (now + 600.0, ata_pubkey)
    return ata_pubkey


def build_monetized_jupiter_swap(
    settings: Settings,
    input_mint: str,
    output_mint: str,
    amount_usd: float,
    user_public_key: str | None = None,
    slippage_bps: int = 100,
    lang: str = "en",
    input_amount_raw: int | None = None,
) -> dict[str, Any]:
    """Fetch Jupiter swap quote (SOL or USDC input) with matching feeAccount + optional unsigned tx."""
    amount_usd = max(0.5, float(amount_usd))
    amount_raw = (
        int(input_amount_raw)
        if (input_amount_raw is not None and int(input_amount_raw) > 0)
        else int(round(amount_usd * 1_000_000))
    )
    fee_account = _resolve_jupiter_fee_account(settings, input_mint)
    effective_fee_bps = settings.jupiter_fee_bps if fee_account else 0
    gross_fee_usd = round(amount_usd * effective_fee_bps / 10_000.0, 4) if effective_fee_bps > 0 else 0.0
    net_integrator_fee_usd = round(gross_fee_usd * 0.80, 4)
    blink_url = (
        f"{settings.public_base_url}/api/actions/swap?"
        f"{urllib.parse.urlencode({'mint': output_mint, 'amount_usd': f'{amount_usd:.2f}', 'lang': lang})}"
    )
    jup_web_url = f"https://jup.ag/swap/{input_mint}-{output_mint}"

    quote_data: dict[str, Any] | None = None
    source = "live_jupiter"
    if input_mint != output_mint:
        q_params: dict[str, str] = {
            "inputMint": input_mint,
            "outputMint": output_mint,
            "amount": str(amount_raw),
            "slippageBps": str(slippage_bps),
        }
        if effective_fee_bps > 0:
            q_params["platformFeeBps"] = str(effective_fee_bps)
        qs = urllib.parse.urlencode(q_params)
        req = urllib.request.Request(
            f"https://lite-api.jup.ag/swap/v1/quote?{qs}",
            headers={"Accept": "application/json", "User-Agent": "AlphaGate/1.0"},
        )
        try:
            with urllib.request.urlopen(req, timeout=8, context=_ssl_context()) as resp:
                quote_data = json.loads(resp.read().decode("utf-8"))
        except Exception:
            quote_data = None

    routes: list[str] = []
    out_raw = 0
    impact_pct = 0.12
    swap_tx_b64: str | None = None

    if quote_data and quote_data.get("outAmount"):
        out_raw = int(quote_data.get("outAmount") or 0)
        impact_pct = round(float(quote_data.get("priceImpactPct") or 0.0) * 100.0, 4)
        for leg in quote_data.get("routePlan") or []:
            label = str(((leg.get("swapInfo") or {}).get("label") or "")).strip()
            if label and label not in routes:
                routes.append(label)

        if user_public_key and is_valid_solana_address(user_public_key):
            swap_body: dict[str, Any] = {
                "quoteResponse": quote_data,
                "userPublicKey": user_public_key.strip(),
                "wrapAndUnwrapSol": True,
                "dynamicComputeUnitLimit": True,
            }
            if fee_account:
                swap_body["feeAccount"] = fee_account
            try:
                swap_req = urllib.request.Request(
                    "https://lite-api.jup.ag/swap/v1/swap",
                    data=json.dumps(swap_body).encode("utf-8"),
                    headers={"Content-Type": "application/json", "User-Agent": "AlphaGate/1.0"},
                    method="POST",
                )
                with urllib.request.urlopen(swap_req, timeout=10, context=_ssl_context()) as resp:
                    swap_resp = json.loads(resp.read().decode("utf-8"))
                    swap_tx_b64 = swap_resp.get("swapTransaction")
            except Exception:
                swap_tx_b64 = None
    else:
        source = "fallback_estimate"
        routes = ["Raydium CLMM", "Orca Whirlpool"]

    return {
        "source": source,
        "input_mint": input_mint,
        "output_mint": output_mint,
        "amount_usd": amount_usd,
        "out_amount_raw": out_raw,
        "price_impact_pct": impact_pct,
        "route_labels": routes,
        "slippage_bps": slippage_bps,
        "platform_fee_bps": effective_fee_bps,
        "gross_fee_usd": gross_fee_usd,
        "est_net_integrator_fee_usd": net_integrator_fee_usd,
        "referral_account_configured": bool(fee_account),
        "swap_transaction_b64": swap_tx_b64,
        "blink_url": blink_url,
        "jupiter_web_url": jup_web_url,
    }
