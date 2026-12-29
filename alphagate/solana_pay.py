"""Pure-Python Solana x402 Payment Verifier, SPL Checkout Tx Builder & Jupiter Referral Monetizer."""

from __future__ import annotations

import base64
from concurrent.futures import ThreadPoolExecutor
import hashlib
import hmac
import json
import os
import re
import secrets
import ssl
import struct
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable

from .config import SOL_MINT, Settings

SYSTEM_PROGRAM_ID = "11111111111111111111111111111111"
COMPUTE_BUDGET_PROGRAM_ID = "ComputeBudget111111111111111111111111111111"
MEMO_PROGRAM_ID = "MemoSq4gqABAXKb96qnH8TysNcWxMyWCqXgDLGmfcHr"
TOKEN_PROGRAM_ID = "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA"
TOKEN_2022_PROGRAM_ID = "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb"
ATA_PROGRAM_ID = "ATokenGPvbdGVxr1b2hvZbsiqW5xWH25efTNsLJA8knL"

KNOWN_DEX_LP_PROGRAMS: dict[str, str] = {
    "pAMMBay6oceH9fJKBRHGP5D4bD4sWpmSwMn52FMfXEA": "PumpSwap AMM LP",
    "6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P": "Pump.fun Bonding Curve",
    "675kPX9MHTjS2zt1qfr1NYHuzeLXfQM9H24wFSUt1Mp8": "Raydium AMM LP",
    "CAMMCzo5YL8w4VFF8KVHrK22GGUsp5VTaW7grrKgrWqK": "Raydium CLMM LP",
    "CPMMoo8L3F4NbTegBCKVNunggL7H1ZpdTHKxQB5qKP1C": "Raydium CPMM LP",
    "LBUZKhRxPF3XUpBCjp4YzTKgLccjZhTSDM9YuVaPwxo": "Meteora DLMM LP",
    "Eo7WjKq67rjJQSZxS6z3YkapzY3eMj6Xy8X5EQVn5UaB": "Meteora Dynamic LP",
    "cpamdpZCGKUy5JxQXB4dcpGPiikHawvSWAd6mEn1sGG": "Meteora DAMM LP",
    "whirLbMiicVdio4qvUfM5KAg6Ct8VwpYzGff3uctyCc": "Orca Whirlpool LP",
}

KNOWN_BUNDLER_URI_HOSTS: tuple[str, ...] = (
    "uxento.io",
    "rapidlaunch",
    "vamp.fun",
    "slerf.tools",
    "smithii.io",
    "tokentool",
)

_ED25519_P = (1 << 255) - 19
_ED25519_D = (-121665 * pow(121666, _ED25519_P - 2, _ED25519_P)) % _ED25519_P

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


def _is_on_ed25519_curve(pt: bytes) -> bool:
    if len(pt) != 32:
        return False
    y = int.from_bytes(pt, "little") & ((1 << 255) - 1)
    if y >= _ED25519_P:
        return False
    y2 = (y * y) % _ED25519_P
    u = (y2 - 1) % _ED25519_P
    v = (_ED25519_D * y2 + 1) % _ED25519_P
    x2 = (u * pow(v, _ED25519_P - 2, _ED25519_P)) % _ED25519_P
    if x2 == 0:
        return (pt[31] >> 7) == 0
    return pow(x2, (_ED25519_P - 1) // 2, _ED25519_P) == 1


def find_program_address(seeds: list[bytes], program_id: str) -> tuple[str, int]:
    prog_b = b58decode(program_id.strip())
    for nonce in range(255, -1, -1):
        digest = hashlib.sha256(b"".join(seeds) + bytes([nonce]) + prog_b + b"ProgramDerivedAddress").digest()
        if not _is_on_ed25519_curve(digest):
            return b58encode(digest), nonce
    raise ValueError("Unable to derive valid Solana PDA")


def derive_associated_token_address(
    owner_pubkey: str,
    mint_pubkey: str,
    token_program_id: str = TOKEN_PROGRAM_ID,
) -> str:
    """Deterministically derive the canonical SPL Associated Token Account (ATA) PDA."""
    pda, _ = find_program_address(
        [
            b58decode(owner_pubkey.strip()),
            b58decode(token_program_id.strip()),
            b58decode(mint_pubkey.strip()),
        ],
        ATA_PROGRAM_ID,
    )
    return pda


def build_unsigned_create_ata_tx(
    payer_pubkey: str,
    owner_pubkey: str,
    mint_pubkey: str,
    recent_blockhash: str,
    token_program_id: str = TOKEN_PROGRAM_ID,
) -> tuple[str, str]:
    """Build a base64 unsigned legacy tx invoking AssociatedTokenAccount::CreateIdempotent (ix=1)."""
    ata_pubkey = derive_associated_token_address(owner_pubkey, mint_pubkey, token_program_id)
    payer_b = b58decode(payer_pubkey.strip())
    ata_b = b58decode(ata_pubkey)
    owner_b = b58decode(owner_pubkey.strip())
    mint_b = b58decode(mint_pubkey.strip())
    sys_b = b58decode(SYSTEM_PROGRAM_ID)
    tok_b = b58decode(token_program_id.strip())
    ata_prog_b = b58decode(ATA_PROGRAM_ID)
    bh_b = b58decode(recent_blockhash.strip())

    if payer_b == owner_b:
        accounts = [payer_b, ata_b, mint_b, sys_b, tok_b, ata_prog_b]
        header = bytes([1, 0, 4])
        ix_accs = bytes([0, 1, 0, 2, 3, 4])
        prog_idx = 5
    else:
        accounts = [payer_b, ata_b, owner_b, mint_b, sys_b, tok_b, ata_prog_b]
        header = bytes([1, 0, 5])
        ix_accs = bytes([0, 1, 2, 3, 4, 5])
        prog_idx = 6

    ix = bytes([prog_idx]) + encode_compact_u16(6) + ix_accs + encode_compact_u16(1) + b"\x01"
    message = (
        header
        + encode_compact_u16(len(accounts))
        + b"".join(accounts)
        + bh_b
        + encode_compact_u16(1)
        + ix
    )
    raw_tx = encode_compact_u16(1) + (b"\x00" * 64) + message
    return base64.b64encode(raw_tx).decode("ascii"), ata_pubkey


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
        data: dict[str, Any] = {}
        last_exc: Exception | None = None
        for attempt in range(4):
            req = urllib.request.Request(
                self.rpc_url,
                data=payload,
                headers={"Content-Type": "application/json", "User-Agent": "AlphaGate/1.0"},
                method="POST",
            )
            try:
                with urllib.request.urlopen(req, timeout=self.timeout_sec, context=self.ctx) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                if data.get("error") is not None:
                    err_msg = str(data.get("error"))
                    if ("overloaded" in err_msg.lower() or "rate" in err_msg.lower()) and attempt < 3:
                        time.sleep(0.6 * (attempt + 1))
                        continue
                last_exc = None
                break
            except urllib.error.HTTPError as exc:
                last_exc = exc
                if exc.code in (429, 502, 503) and attempt < 3:
                    time.sleep(0.6 * (attempt + 1))
                    continue
                break
            except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
                last_exc = exc
                break
        if last_exc is not None:
            raise SolanaRPCError(f"Solana RPC error ({method}): {last_exc}") from last_exc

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
        best_amt = -1
        total_raw = 0
        decimals = 6
        for item in items:
            acct = item.get("account") or {}
            info = ((acct.get("data") or {}).get("parsed") or {}).get("info") or {}
            tok_amt = info.get("tokenAmount") or {}
            amt = int(tok_amt.get("amount") or 0)
            dec = int(tok_amt.get("decimals") if tok_amt.get("decimals") is not None else 6)
            total_raw += amt
            if amt > best_amt:
                best_amt = amt
                best = item
                decimals = dec
        acct = best.get("account") or {}
        return {
            "pubkey": str(best.get("pubkey") or ""),
            "program_id": str(acct.get("owner") or TOKEN_PROGRAM_ID),
            "amount_raw": total_raw,
            "decimals": decimals,
            "ui_amount": round(total_raw / (10 ** decimals), 6) if decimals >= 0 else float(total_raw),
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
        meta_uri = ""
        for ext_item in raw_exts:
            if isinstance(ext_item, dict) and ext_item.get("extension") == "tokenMetadata":
                meta_uri = str(((ext_item.get("state") or {}).get("uri") or "")).strip()
                break
        bundler_host = next((h for h in KNOWN_BUNDLER_URI_HOSTS if meta_uri and h in meta_uri.lower()), None)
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
            "metadata_uri": meta_uri or None,
            "bundler_host": bundler_host,
        }

    def get_top10_whale_pct(self, mint_address: str, supply_raw: str | int | None = None) -> float | None:
        if mint_address == SOL_MINT:
            return None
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

    def get_top10_whale_accounts(self, mint_address: str, supply_raw: str | int | None = None) -> list[dict[str, Any]]:
        if mint_address == SOL_MINT:
            return []
        res = self.call("getTokenLargestAccounts", [mint_address])
        items = (res or {}).get("value") or []
        if not items:
            return []
        total = int(supply_raw) if supply_raw else 0
        if total <= 0:
            sup_res = self.call("getTokenSupply", [mint_address])
            total = int(((sup_res or {}).get("value") or {}).get("amount") or 0)
        rows: list[dict[str, Any]] = []
        for idx, it in enumerate(items[:10], start=1):
            addr = str(it.get("address") or "")
            raw_amt = int(it.get("amount") or 0)
            dec = int(it.get("decimals") if it.get("decimals") is not None else 6)
            ui_val = it.get("uiAmount")
            if ui_val is None:
                ui_val = round(raw_amt / (10 ** dec), 4) if dec >= 0 else float(raw_amt)
            pct = round(min(100.0, (raw_amt / total) * 100.0), 2) if total > 0 else 0.0
            rows.append(
                {
                    "rank": idx,
                    "address": addr,
                    "ui_amount": round(float(ui_val), 4),
                    "pct_of_supply": pct,
                    "solscan_url": f"https://solscan.io/account/{addr}" if addr else "https://solscan.io",
                }
            )
        return rows

    def inspect_holders_forensics(
        self,
        mint_address: str,
        supply_raw: str | int | None = None,
    ) -> dict[str, Any]:
        """Separate AMM/LP program vaults from true EOA whale wallets & flag low-SOL (<0.08 SOL) burner clusters."""
        if mint_address == SOL_MINT:
            return {
                "raw_top10_pct": None,
                "non_lp_top10_pct": None,
                "lp_locked_pct": 0.0,
                "burner_whale_count": 0,
                "holders": [],
            }
        res = self.call("getTokenLargestAccounts", [mint_address])
        items = (res or {}).get("value") or []
        if not items:
            return {
                "raw_top10_pct": None,
                "non_lp_top10_pct": None,
                "lp_locked_pct": 0.0,
                "burner_whale_count": 0,
                "holders": [],
            }
        total = int(supply_raw) if supply_raw else 0
        if total <= 0:
            sup_res = self.call("getTokenSupply", [mint_address])
            total = int(((sup_res or {}).get("value") or {}).get("amount") or 0)
        if total <= 0:
            return {
                "raw_top10_pct": None,
                "non_lp_top10_pct": None,
                "lp_locked_pct": 0.0,
                "burner_whale_count": 0,
                "holders": [],
            }

        top_items = items[:10]
        atas = [str(it.get("address") or "") for it in top_items]
        ata_owners: list[str] = [""] * len(atas)
        owner_meta: dict[str, tuple[str, int]] = {}

        try:
            multi_ata = (self.call("getMultipleAccounts", [atas, {"encoding": "jsonParsed"}]) or {}).get("value")
            if isinstance(multi_ata, list) and len(multi_ata) == len(atas):
                for idx, acc in enumerate(multi_ata):
                    ow = str((((acc or {}).get("data") or {}).get("parsed") or {}).get("info", {}).get("owner") or "")
                    ata_owners[idx] = ow
                uniq_owners = [ow for ow in dict.fromkeys(ata_owners) if ow]
                if uniq_owners:
                    multi_ow = (self.call("getMultipleAccounts", [uniq_owners, {"encoding": "base64"}]) or {}).get("value")
                    if isinstance(multi_ow, list) and len(multi_ow) == len(uniq_owners):
                        for ow, oacc in zip(uniq_owners, multi_ow):
                            if isinstance(oacc, dict):
                                owner_meta[ow] = (
                                    str(oacc.get("owner") or SYSTEM_PROGRAM_ID),
                                    int(oacc.get("lamports") or 0),
                                )
        except Exception:
            pass

        rows: list[dict[str, Any]] = []
        raw_sum = 0
        non_lp_sum = 0
        lp_sum = 0
        burner_count = 0

        for idx, it in enumerate(top_items, start=1):
            ata = str(it.get("address") or "")
            raw_amt = int(it.get("amount") or 0)
            dec = int(it.get("decimals") if it.get("decimals") is not None else 6)
            ui_val = it.get("uiAmount")
            if ui_val is None:
                ui_val = round(raw_amt / (10 ** dec), 4) if dec >= 0 else float(raw_amt)
            pct = round(min(100.0, (raw_amt / total) * 100.0), 2)
            raw_sum += raw_amt

            owner_wallet = ata_owners[idx - 1] if idx - 1 < len(ata_owners) else ""
            ow_prog, ow_lamports = owner_meta.get(owner_wallet, ("", -1))
            is_lp = bool(ow_prog and ow_prog != SYSTEM_PROGRAM_ID)
            owner_sol = round(ow_lamports / 1e9, 4) if ow_lamports >= 0 else None
            is_burner = bool((not is_lp) and (ow_lamports >= 0) and (ow_lamports < 80_000_000) and (pct >= 1.0))

            if is_lp:
                lp_sum += raw_amt
                label = KNOWN_DEX_LP_PROGRAMS.get(ow_prog, "Program / LP Vault")
            else:
                non_lp_sum += raw_amt
                if is_burner:
                    burner_count += 1
                    label = "Low-SOL Burner Whale (<0.08 SOL)"
                else:
                    label = "EOA Holder Wallet"

            target_addr = owner_wallet or ata
            rows.append(
                {
                    "rank": idx,
                    "address": ata,
                    "owner_wallet": owner_wallet or None,
                    "owner_program": ow_prog or None,
                    "is_lp_or_program": is_lp,
                    "entity_label": label,
                    "owner_sol_balance": owner_sol,
                    "is_low_sol_burner": is_burner,
                    "ui_amount": round(float(ui_val), 4),
                    "pct_of_supply": pct,
                    "solscan_url": f"https://solscan.io/account/{target_addr}" if target_addr else "https://solscan.io",
                }
            )

        return {
            "raw_top10_pct": round(min(100.0, (raw_sum / total) * 100.0), 2),
            "non_lp_top10_pct": round(min(100.0, (non_lp_sum / total) * 100.0), 2),
            "lp_locked_pct": round(min(100.0, (lp_sum / total) * 100.0), 2),
            "burner_whale_count": burner_count,
            "holders": rows,
        }


def enrich_holders_with_helius_forensics(
    holders: list[dict[str, Any]],
    helius_api_key: str,
    timeout_sec: float = 4.5,
    fetcher_fn: Callable[[str], list[dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    """Use Helius Enhanced Transactions API to detect fresh (<48h) whale wallets & shared SOL funding clusters."""
    api_key = (helius_api_key or "").strip()
    if not holders or (not api_key and fetcher_fn is None):
        return {"enriched": False, "shared_funder_detected": False, "shared_funders": [], "fresh_whale_count": 0}

    eoa_rows = [h for h in holders if not h.get("is_lp_or_program") and (h.get("owner_wallet") or h.get("address"))][:6]
    if not eoa_rows:
        return {"enriched": True, "shared_funder_detected": False, "shared_funders": [], "fresh_whale_count": 0}

    ctx = _ssl_context()

    def _fetch_one(wallet: str) -> tuple[str, dict[str, Any]]:
        try:
            if fetcher_fn is not None:
                txs = fetcher_fn(wallet)
            else:
                url = f"https://api.helius.xyz/v0/addresses/{wallet}/transactions?api-key={urllib.parse.quote(api_key)}&limit=25"
                req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "AlphaGate/1.0"})
                with urllib.request.urlopen(req, timeout=timeout_sec, context=ctx) as resp:
                    txs = json.loads(resp.read().decode("utf-8"))
            if not isinstance(txs, list) or not txs:
                return wallet, {}
            oldest = txs[-1] if isinstance(txs[-1], dict) else {}
            ts = float(oldest.get("timestamp") or 0.0)
            age_h = round(max(0.0, (time.time() - ts) / 3600.0), 1) if ts > 0 else None
            funder = ""
            for tx in reversed(txs):
                for nt in tx.get("nativeTransfers") or []:
                    if nt.get("toUserAccount") == wallet and nt.get("fromUserAccount") and nt.get("fromUserAccount") != wallet:
                        funder = str(nt["fromUserAccount"])
                        break
                if funder:
                    break
            if not funder:
                fp = str(oldest.get("feePayer") or "")
                if fp and fp != wallet:
                    funder = fp
            is_fresh = bool(len(txs) < 25 and age_h is not None and age_h <= 48.0)
            return wallet, {
                "funded_by": funder or None,
                "recent_window_age_hours": age_h,
                "tx_sample_count": len(txs),
                "is_fresh_wallet": is_fresh,
            }
        except Exception:
            return wallet, {}

    targets = [str(h.get("owner_wallet") or h.get("address")) for h in eoa_rows]
    funder_counts: dict[str, list[str]] = {}
    info_by_wallet: dict[str, dict[str, Any]] = {}

    with ThreadPoolExecutor(max_workers=min(5, max(1, len(targets)))) as pool:
        for w, info in pool.map(_fetch_one, targets):
            info_by_wallet[w] = info
            fdr = info.get("funded_by")
            if fdr:
                funder_counts.setdefault(fdr, []).append(w)

    shared_funders = [
        {"funder_wallet": fdr, "funded_holder_count": len(ws), "holders": ws}
        for fdr, ws in funder_counts.items()
        if len(ws) >= 2
    ]
    shared_set = {item["funder_wallet"] for item in shared_funders}
    fresh_cnt = 0

    for h in holders:
        w = str(h.get("owner_wallet") or h.get("address") or "")
        inf = info_by_wallet.get(w)
        if not inf:
            continue
        h["funded_by"] = inf.get("funded_by")
        h["is_fresh_wallet"] = bool(inf.get("is_fresh_wallet"))
        h["recent_window_age_hours"] = inf.get("recent_window_age_hours")
        if h["is_fresh_wallet"]:
            fresh_cnt += 1
        if inf.get("funded_by") in shared_set:
            h["shared_funder_cluster"] = True
            h["entity_label"] = "Shared-Funder Bundle Wallet"
        elif h["is_fresh_wallet"] and not h.get("is_lp_or_program"):
            h["entity_label"] = "Fresh Wallet (<48h)"

    return {
        "enriched": True,
        "shared_funder_detected": bool(shared_funders),
        "shared_funders": shared_funders,
        "fresh_whale_count": fresh_cnt,
    }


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
    safe_sol_price = max(5.0, min(5000.0, float(sol_price_usd or 195.0)))
    amount_sol = round(float(price_usdc) / safe_sol_price, 6)
    lamports = max(10_000, int(round((float(price_usdc) / safe_sol_price) * 1_000_000_000)))
    err_msg = error_message or (
        f"Payment Required: Send {float(price_usdc):.2f} USDC or ~{amount_sol:.4f} native SOL "
        "on Solana via x402 (PayAI gasless facilitator supported), or provide an AlphaGate API Key."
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
    resource_url = f"{settings.public_base_url}{resource_path}"
    fee_payer = settings.effective_x402_fee_payer
    if "/clmm-range" in resource_path:
        query_example = {"token": "SOL", "capital_usd": "2000", "lang": lang}
        query_props = {
            "token": {"type": "string", "description": "Solana token symbol or mint"},
            "capital_usd": {"type": "string", "description": "LP capital in USD"},
            "lang": {"type": "string"},
        }
        req_keys = ["token"]
        out_example: dict[str, Any] = {
            "symbol": "SOL",
            "annualized_vol_pct": 91.7,
            "optimal_range": {"range_label": "±15%", "range_pct": 15.0, "survival_7d_pct": 68.4},
        }
    else:
        query_example = {"token": "DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263", "lang": lang}
        query_props = {
            "token": {"type": "string", "description": "Solana token symbol or Mint address"},
            "size_usd": {"type": "string", "description": "Simulated exit size in USD"},
            "lang": {"type": "string"},
        }
        req_keys = ["token"]
        out_example = {"symbol": "BONK", "safety_score": 88, "swap_guard": "ALLOW", "top10_whales_pct": 18.2}

    bazaar_ext = {
        "bazaar": {
            "info": {
                "input": {"type": "http", "method": "GET", "queryParams": query_example},
                "output": {"type": "json", "example": out_example},
            },
            "schema": {
                "$schema": "https://json-schema.org/draft/2020-12/schema",
                "type": "object",
                "properties": {
                    "input": {
                        "type": "object",
                        "properties": {
                            "type": {"type": "string", "const": "http"},
                            "method": {"type": "string", "enum": ["GET"]},
                            "queryParams": {
                                "type": "object",
                                "properties": query_props,
                                "required": req_keys,
                            },
                        },
                        "required": ["type", "method", "queryParams"],
                    }
                },
            },
        }
    }

    return {
        "x402Version": 2,
        "error": err_msg,
        "lang": lang,
        "resource": {
            "url": resource_url,
            "description": description,
            "mimeType": "application/json",
        },
        "extensions": bazaar_ext,
        "accepts": [
            {
                "scheme": "exact",
                "network": settings.x402_caip2_network,
                "amount": str(raw_amount),
                "maxAmountRequired": str(raw_amount),
                "resource": resource_url,
                "description": description,
                "mimeType": "application/json",
                "payTo": settings.effective_merchant_wallet,
                "maxTimeoutSeconds": 120,
                "asset": settings.usdc_mint,
                "extra": {
                    "feePayer": fee_payer,
                    "facilitatorUrl": settings.x402_facilitator_url,
                    "name": "USD Coin",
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
                "network": settings.x402_caip2_network,
                "amount": str(lamports),
                "maxAmountRequired": str(lamports),
                "resource": resource_url,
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


def encode_x402_header_b64(payload: dict[str, Any]) -> str:
    """Encode an x402 V2 PAYMENT-REQUIRED or PAYMENT-RESPONSE JSON object as compact Base64."""
    raw = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return base64.b64encode(raw).decode("ascii")


def build_x402_v2_header_payload(challenge: dict[str, Any]) -> dict[str, Any]:
    """Return a pure x402 V2 PAYMENT-REQUIRED header object (SVM facilitator-backed options only)."""
    v1_only = {"maxAmountRequired", "resource", "description", "mimeType"}
    raw_accepts = [it for it in (challenge.get("accepts") or []) if isinstance(it, dict)]
    fac_accepts = [
        it
        for it in raw_accepts
        if not str(it.get("network") or "").startswith("solana:")
        or bool((it.get("extra") or {}).get("feePayer"))
    ]
    chosen = fac_accepts or raw_accepts
    clean_accepts = [{k: v for k, v in item.items() if k not in v1_only} for item in chosen]
    return {**challenge, "accepts": clean_accepts}


def extract_x402_facilitator_payload(headers: dict[str, str]) -> dict[str, Any] | None:
    """Extract a client-signed x402 V2 (`PAYMENT-SIGNATURE`) or V1 (`X-PAYMENT`) gasless tx payload."""
    lower_h = {k.lower(): v.strip() for k, v in headers.items() if v}
    for hdr_name in ("payment-signature", "x-payment"):
        raw_hdr = lower_h.get(hdr_name)
        if not raw_hdr:
            continue
        try:
            padded = raw_hdr + "=" * ((4 - len(raw_hdr) % 4) % 4)
            decoded = base64.b64decode(padded).decode("utf-8")
            parsed = json.loads(decoded)
            if isinstance(parsed, dict):
                inner = parsed.get("payload")
                if isinstance(inner, dict) and inner.get("transaction"):
                    return parsed
        except Exception:
            continue
    return None


def settle_via_x402_facilitator(
    settings: Settings,
    payment_payload: dict[str, Any],
    price_usdc: float,
    resource_path: str,
    description: str,
    facilitator_post_fn: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Verify and gaslessly settle a client-signed Solana x402 payload via PayAI Facilitator."""
    raw_amount = str(int(round(float(price_usdc) * 1_000_000)))
    ver_num = int(payment_payload.get("x402Version") or 2)
    accepted_obj = payment_payload.get("accepted") if isinstance(payment_payload.get("accepted"), dict) else {}
    net = str(
        payment_payload.get("network")
        or accepted_obj.get("network")
        or (settings.x402_network if ver_num == 1 else settings.x402_caip2_network)
    )
    if ver_num >= 2:
        requirements: dict[str, Any] = {
            "scheme": "exact",
            "network": net,
            "amount": raw_amount,
            "asset": settings.usdc_mint,
            "payTo": settings.effective_merchant_wallet,
            "maxTimeoutSeconds": 120,
            "extra": {"feePayer": settings.effective_x402_fee_payer},
        }
    else:
        requirements = {
            "scheme": "exact",
            "network": net,
            "maxAmountRequired": raw_amount,
            "resource": f"{settings.public_base_url}{resource_path}",
            "description": description,
            "mimeType": "application/json",
            "payTo": settings.effective_merchant_wallet,
            "maxTimeoutSeconds": 120,
            "asset": settings.usdc_mint,
            "extra": {"feePayer": settings.effective_x402_fee_payer},
        }
    req_body = {
        "x402Version": ver_num,
        "paymentPayload": payment_payload,
        "paymentRequirements": requirements,
    }
    fac_base = (settings.x402_facilitator_url or "https://facilitator.payai.network").rstrip("/")
    ctx = _ssl_context()

    def _post_fac(endpoint: str, body: dict[str, Any]) -> dict[str, Any]:
        if facilitator_post_fn is not None:
            return facilitator_post_fn(endpoint, body)
        req = urllib.request.Request(
            f"{fac_base}{endpoint}",
            data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json", "User-Agent": "AlphaGate/1.0"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=15, context=ctx) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="ignore")
            try:
                parsed_err = json.loads(err_body)
                if isinstance(parsed_err, dict):
                    return parsed_err
            except Exception:
                pass
            raise RuntimeError(f"HTTP {exc.code}: {err_body[:200]}") from exc

    try:
        v_res = _post_fac("/verify", req_body)
    except Exception as exc:
        print(f"[x402] verify_error ver={ver_num} path={resource_path} err={exc}", flush=True)
        return {"verified": False, "reason": f"x402 facilitator verify failed: {exc}"}

    if not v_res.get("isValid"):
        reason = v_res.get("invalidMessage") or v_res.get("invalidReason") or "Invalid x402 payment payload"
        print(f"[x402] verify_rejected ver={ver_num} path={resource_path} reason={reason}", flush=True)
        return {"verified": False, "reason": str(reason)}

    try:
        s_res = _post_fac("/settle", req_body)
    except Exception as exc:
        print(f"[x402] settle_error ver={ver_num} path={resource_path} err={exc}", flush=True)
        return {"verified": False, "reason": f"x402 facilitator settle failed: {exc}"}

    tx_sig = str(s_res.get("transaction") or s_res.get("txHash") or "").strip()
    if not s_res.get("success") or not tx_sig:
        reason = s_res.get("errorMessage") or s_res.get("errorReason") or "Facilitator settlement rejected"
        print(f"[x402] settle_rejected ver={ver_num} path={resource_path} reason={reason}", flush=True)
        return {"verified": False, "reason": str(reason)}

    payer_str = str(s_res.get("payer") or v_res.get("payer") or "x402_agent")
    print(f"[x402] settled ver={ver_num} path={resource_path} tx={tx_sig} payer={payer_str}", flush=True)
    return {
        "verified": True,
        "signature": tx_sig,
        "payer": payer_str,
        "network": str(s_res.get("network") or net),
        "currency": "USDC",
        "amount_usdc": round(float(price_usdc), 6),
        "amount_sol": 0.0,
        "settlement_response": {
            "success": True,
            "transaction": tx_sig,
            "network": str(s_res.get("network") or net),
            "payer": str(s_res.get("payer") or v_res.get("payer") or ""),
        },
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
            padded = x_pay + "=" * ((4 - len(x_pay) % 4) % 4)
            decoded = base64.b64decode(padded).decode("utf-8")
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
                return None
        except Exception:
            if 64 <= len(x_pay) <= 96:
                try:
                    b58decode(x_pay)
                    return x_pay
                except ValueError:
                    pass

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


_QUOTE_MEMO_RE = re.compile(r"AlphaGate:[A-Za-z0-9_]+:([0-9a-f]{12})")


def hash_claim_token(token: str) -> str:
    return hashlib.sha256(("ag_claim:" + (token or "").strip()).encode("utf-8")).hexdigest()


def _extract_tx_memos(tx: dict[str, Any]) -> list[str]:
    memos: list[str] = []
    message = (tx.get("transaction") or {}).get("message") or {}
    for ix in message.get("instructions") or []:
        if not isinstance(ix, dict):
            continue
        if ix.get("program") == "spl-memo" or ix.get("programId") == MEMO_PROGRAM_ID:
            parsed = ix.get("parsed")
            if isinstance(parsed, str):
                memos.append(parsed)
    for line in (tx.get("meta") or {}).get("logMessages") or []:
        mm = re.search(r'Memo \(len \d+\): "(.*)"', str(line))
        if mm:
            memos.append(mm.group(1))
    return memos


def verify_solana_payment(
    rpc_client: SolanaRPCClient,
    signature: str,
    expected_recipient: str,
    expected_usdc_mint: str,
    min_usdc: float,
    sol_price_usd: float = 195.0,
    max_age_sec: int = 86400,
    quote_lookup: Callable[[str], dict[str, Any] | None] | None = None,
    claim_token: str = "",
) -> dict[str, Any]:
    """Verify a confirmed Solana USDC OR native SOL transfer to expected_recipient.

    If the tx memo carries an AlphaGate checkout quote id, the payment is checked against the
    EXACT quoted amount (immune to later SOL price moves) and is bound to the buyer's secret
    claim token, so a third party who sees the signature on-chain cannot redeem it.
    """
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

    # Measure USDC (SPL) and native SOL received by expected_recipient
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

    pre_bals = meta.get("preBalances") or []
    post_bals = meta.get("postBalances") or []
    delta_lamports = 0
    for idx, key_item in enumerate(account_keys):
        pk = key_item.get("pubkey", "") if isinstance(key_item, dict) else str(key_item)
        if pk == expected_recipient and idx < len(pre_bals) and idx < len(post_bals):
            delta_lamports += max(0, int(post_bals[idx]) - int(pre_bals[idx]))

    base_ok = {"signature": sig, "payer": payer, "slot": tx.get("slot"), "block_time": block_time}

    # A. Quote-bound checkout payments (website micro-unlock / key purchase)
    quote_id = ""
    for memo in _extract_tx_memos(tx):
        mm = _QUOTE_MEMO_RE.search(memo)
        if mm:
            quote_id = mm.group(1)
            break
    if quote_id:
        quote = quote_lookup(quote_id) if quote_lookup is not None else None
        if not isinstance(quote, dict):
            return {"verified": False, "reason": "Checkout quote expired or unknown for this payment."}
        if not claim_token or not hmac.compare_digest(str(quote.get("claim_hash") or ""), hash_claim_token(claim_token)):
            return {"verified": False, "reason": "This payment is bound to a different checkout session."}
        quoted_usdc = float(quote.get("amount_usdc") or 0.0)
        if quoted_usdc + 1e-9 < float(min_usdc):
            return {"verified": False, "reason": "This payment was quoted for a cheaper plan."}
        if str(quote.get("currency") or "").upper() == "SOL":
            need = int(quote.get("lamports") or 0)
            if need > 0 and delta_lamports >= need:
                return {
                    "verified": True,
                    "currency": "SOL",
                    "amount_sol": round(delta_lamports / 1e9, 6),
                    "amount_usdc": round(quoted_usdc, 6),
                    "quote_id": quote_id,
                    **base_ok,
                }
            return {"verified": False, "reason": f"Received {delta_lamports / 1e9:.6f} SOL; quoted {need / 1e9:.6f} SOL."}
        need_raw = int(round(quoted_usdc * 1_000_000))
        if delta_raw >= need_raw > 0:
            return {
                "verified": True,
                "currency": "USDC",
                "amount_usdc": round(delta_raw / 1e6, 6),
                "amount_sol": 0.0,
                "quote_id": quote_id,
                **base_ok,
            }
        return {"verified": False, "reason": f"Received {delta_raw / 1e6:.4f} USDC; quoted {quoted_usdc:.2f} USDC."}

    # B. Legacy / x402 agent payments (no AlphaGate quote memo)
    min_raw = int(round(float(min_usdc) * 1_000_000))
    if delta_raw >= min_raw:
        return {
            "verified": True,
            "currency": "USDC",
            "amount_usdc": round(delta_raw / 1e6, 6),
            "amount_sol": 0.0,
            **base_ok,
        }

    safe_sol_price = max(5.0, min(5000.0, float(sol_price_usd or 195.0)))
    required_sol = float(min_usdc) / safe_sol_price
    min_lamports = max(10_000, int(round(required_sol * 0.95 * 1_000_000_000)))
    if delta_lamports >= min_lamports:
        received_sol = delta_lamports / 1e9
        return {
            "verified": True,
            "currency": "SOL",
            "amount_sol": round(received_sol, 6),
            "amount_usdc": round(received_sol * safe_sol_price, 4),
            **base_ok,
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
    safe_sol_price = max(5.0, min(5000.0, float(sol_price_usd or 195.0)))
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


def fetch_payai_solana_v2_extra(
    settings: Settings,
    supported_fetcher_fn: Callable[[], dict[str, Any]] | None = None,
) -> dict[str, str]:
    """Fetch live PayAI Facilitator Solana x402 V2 exact feePayer and recentBlockhash."""
    fallback_fp = settings.effective_x402_fee_payer
    data: dict[str, Any] = {}
    try:
        if supported_fetcher_fn is not None:
            data = supported_fetcher_fn() or {}
        else:
            fac_base = (settings.x402_facilitator_url or "https://facilitator.payai.network").rstrip("/")
            req = urllib.request.Request(
                f"{fac_base}/supported",
                headers={"Accept": "application/json", "User-Agent": "AlphaGate/1.0"},
            )
            with urllib.request.urlopen(req, timeout=6, context=_ssl_context()) as resp:
                parsed = json.loads(resp.read().decode("utf-8"))
                if isinstance(parsed, dict):
                    data = parsed
    except Exception:
        data = {}

    for kind in data.get("kinds") or []:
        if not isinstance(kind, dict):
            continue
        if (
            int(kind.get("x402Version") or 0) == 2
            and str(kind.get("scheme") or "") == "exact"
            and str(kind.get("network") or "") == settings.x402_caip2_network
        ):
            extra = kind.get("extra") if isinstance(kind.get("extra"), dict) else {}
            fp = str(extra.get("feePayer") or fallback_fp).strip()
            bh = str(extra.get("recentBlockhash") or "").strip()
            return {"feePayer": fp if is_valid_solana_address(fp) else fallback_fp, "recentBlockhash": bh}

    return {"feePayer": fallback_fp, "recentBlockhash": ""}


def build_x402_gasless_usdc_tx(
    settings: Settings,
    rpc_client: SolanaRPCClient,
    payer_pubkey: str,
    price_usdc: float,
    supported_fetcher_fn: Callable[[], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Build unsigned 2-signer legacy Solana SPL TransferChecked tx for PayAI x402 V2 gasless settlement."""
    payer = (payer_pubkey or "").strip()
    if not is_valid_solana_address(payer):
        return {"ok": False, "code": "INVALID_WALLET", "error": "Invalid Solana wallet address."}

    merchant = settings.effective_merchant_wallet
    if payer == merchant:
        return {
            "ok": False,
            "code": "SELF_WALLET",
            "error": (
                "Please switch to a second wallet (cannot send USDC from the merchant payout wallet "
                "to itself in one Solana transaction)."
            ),
        }

    amount_raw = max(1, int(round(float(price_usdc) * 1_000_000)))
    try:
        src = rpc_client.find_token_account(payer, settings.usdc_mint)
    except Exception as exc:
        return {"ok": False, "code": "RPC_ERROR", "error": f"Unable to inspect wallet USDC account: {exc}"}

    if not src or int(src.get("amount_raw") or 0) < amount_raw:
        return {
            "ok": False,
            "code": "INSUFFICIENT_USDC",
            "error": f"This wallet needs at least {float(price_usdc):.2f} USDC on Solana mainnet.",
        }

    dst_pubkey = ""
    if settings.solana_cluster.lower() != "devnet" and is_valid_solana_address(settings.jupiter_referral_account):
        dst_pubkey = settings.jupiter_referral_account.strip()
    if not dst_pubkey:
        try:
            dst = rpc_client.find_token_account(merchant, settings.usdc_mint)
            dst_pubkey = str((dst or {}).get("pubkey") or "").strip()
        except Exception:
            dst_pubkey = ""

    if not is_valid_solana_address(dst_pubkey):
        return {"ok": False, "code": "MERCHANT_ATA_MISSING", "error": "Merchant USDC token account unavailable."}
    if dst_pubkey == src["pubkey"]:
        return {
            "ok": False,
            "code": "SELF_WALLET",
            "error": "Source and destination USDC token accounts are identical. Please use a separate wallet.",
        }

    extra_info = fetch_payai_solana_v2_extra(settings, supported_fetcher_fn=supported_fetcher_fn)
    fee_payer_str = extra_info["feePayer"]
    bh_str = extra_info["recentBlockhash"]
    if not bh_str:
        try:
            bh_str = rpc_client.get_latest_blockhash() or ""
        except Exception:
            bh_str = ""
    if not bh_str:
        return {"ok": False, "code": "BLOCKHASH_UNAVAILABLE", "error": "Unable to fetch recent Solana blockhash."}
    if fee_payer_str in (payer, src["pubkey"], dst_pubkey):
        return {"ok": False, "code": "FEE_PAYER_CONFLICT", "error": "PayAI fee payer conflicts with payer account."}

    tok_prog = str(src.get("program_id") or TOKEN_PROGRAM_ID).strip() or TOKEN_PROGRAM_ID
    keys = [
        b58decode(fee_payer_str),
        b58decode(payer),
        b58decode(src["pubkey"]),
        b58decode(dst_pubkey),
        b58decode(settings.usdc_mint),
        b58decode(COMPUTE_BUDGET_PROGRAM_ID),
        b58decode(tok_prog),
    ]
    # Vary compute unit limit slightly per request so consecutive clicks inside a cached blockhash yield unique tx hashes
    cu_limit = 35_000 + secrets.randbelow(10_000)
    ixs = [
        (5, [], struct.pack("<BI", 2, cu_limit)),
        (5, [], struct.pack("<BQ", 3, 1)),
        (6, [2, 4, 3, 1], struct.pack("<BQB", 12, amount_raw, 6)),
    ]

    msg = bytearray([2, 1, 3])
    msg += encode_compact_u16(len(keys))
    msg += b"".join(keys)
    msg += b58decode(bh_str)
    msg += encode_compact_u16(len(ixs))
    for p_idx, accs, dat in ixs:
        msg += bytes([p_idx]) + encode_compact_u16(len(accs)) + bytes(accs) + encode_compact_u16(len(dat)) + dat

    tx_bytes = encode_compact_u16(2) + (b"\x00" * 128) + bytes(msg)
    tx_b64 = base64.b64encode(tx_bytes).decode("ascii")
    return {
        "ok": True,
        "transaction": tx_b64,
        "x402Version": 2,
        "price_usdc": round(float(price_usdc), 4),
        "amount_raw": str(amount_raw),
        "fee_payer": fee_payer_str,
        "accepted": {
            "scheme": "exact",
            "network": settings.x402_caip2_network,
            "amount": str(amount_raw),
            "asset": settings.usdc_mint,
            "payTo": merchant,
            "maxTimeoutSeconds": 120,
            "extra": {"feePayer": fee_payer_str},
        },
    }


_MERCHANT_ATA_CACHE: dict[str, tuple[float, str]] = {}


def _resolve_jupiter_fee_account(settings: Settings, input_mint: str, output_mint: str = "") -> str:
    """Return matching merchant SPL feeAccount for input_mint or output_mint (covers USDC buys & sells)."""
    if (input_mint == settings.usdc_mint or output_mint == settings.usdc_mint) and is_valid_solana_address(
        settings.jupiter_referral_account
    ):
        return settings.jupiter_referral_account.strip()
    if not settings.live_wallet_configured:
        return ""
    for candidate_mint in (input_mint, output_mint):
        if not candidate_mint:
            continue
        cache_key = f"{settings.effective_merchant_wallet}:{candidate_mint}"
        now = time.time()
        cached = _MERCHANT_ATA_CACHE.get(cache_key)
        if cached and now < cached[0]:
            if cached[1]:
                return cached[1]
            continue
        ata_pubkey = ""
        try:
            acct = SolanaRPCClient(settings.solana_rpc_url, timeout_sec=4.0).find_token_account(
                settings.effective_merchant_wallet, candidate_mint
            )
            if acct and is_valid_solana_address(acct.get("pubkey", "")):
                ata_pubkey = acct["pubkey"]
        except Exception:
            ata_pubkey = ""
        _MERCHANT_ATA_CACHE[cache_key] = (now + 600.0, ata_pubkey)
        if ata_pubkey:
            return ata_pubkey
    return ""


def decode_compact_u16(buf: bytes, pos: int) -> tuple[int, int]:
    val = 0
    shift = 0
    while True:
        b = buf[pos]
        pos += 1
        val |= (b & 0x7F) << shift
        if not (b & 0x80):
            return val, pos
        shift += 7


def inject_native_sol_fee_into_tx(
    tx_b64: str,
    merchant_pubkey: str,
    fee_lamports: int,
) -> tuple[str, bool]:
    """Append a native SystemProgram.transfer fee instruction to a V0 or legacy Solana swap tx."""
    if not tx_b64 or fee_lamports <= 0 or not is_valid_solana_address(merchant_pubkey):
        return tx_b64, False
    try:
        raw = base64.b64decode(tx_b64)
        pos = 0
        num_sigs, pos = decode_compact_u16(raw, pos)
        sigs = raw[pos : pos + num_sigs * 64]
        pos += num_sigs * 64

        is_v0 = (raw[pos] & 0x80) != 0
        ver_byte = raw[pos : pos + 1] if is_v0 else b""
        if is_v0:
            pos += 1

        num_req, num_ro_sig, num_ro_unsig = raw[pos], raw[pos + 1], raw[pos + 2]
        pos += 3

        n_keys, pos = decode_compact_u16(raw, pos)
        keys = [raw[pos + i * 32 : pos + (i + 1) * 32] for i in range(n_keys)]
        pos += n_keys * 32

        bh = raw[pos : pos + 32]
        pos += 32

        n_ix, pos = decode_compact_u16(raw, pos)
        ixs: list[list[Any]] = []
        for _ in range(n_ix):
            p_idx = raw[pos]
            pos += 1
            n_acc, pos = decode_compact_u16(raw, pos)
            accs = list(raw[pos : pos + n_acc])
            pos += n_acc
            n_dat, pos = decode_compact_u16(raw, pos)
            dat = raw[pos : pos + n_dat]
            pos += n_dat
            ixs.append([p_idx, accs, dat])
        tail_alts = raw[pos:]

        merch_b = b58decode(merchant_pubkey.strip())
        sys_b = b58decode(SYSTEM_PROGRAM_ID)
        cb_b = b58decode(COMPUTE_BUDGET_PROGRAM_ID)

        if not keys or keys[0] == merch_b:
            return tx_b64, False
        if sys_b not in keys:
            if tail_alts in (b"", b"\x00"):
                keys.append(sys_b)
                num_ro_unsig += 1
                n_keys += 1
            else:
                return tx_b64, False

        ins_w = n_keys - num_ro_unsig
        if merch_b in keys:
            m_idx = keys.index(merch_b)
            if m_idx >= ins_w:
                return tx_b64, False
        else:
            keys.insert(ins_w, merch_b)
            for ix in ixs:
                if ix[0] >= ins_w:
                    ix[0] += 1
                ix[1] = [a + 1 if a >= ins_w else a for a in ix[1]]
            m_idx = ins_w

        # Add +1500 CU headroom if Jupiter set a tight ComputeBudget::SetComputeUnitLimit
        if cb_b in keys:
            cb_idx = keys.index(cb_b)
            for ix in ixs:
                if ix[0] == cb_idx and len(ix[2]) == 5 and ix[2][0] == 2:
                    cur_cu = struct.unpack("<I", ix[2][1:5])[0]
                    ix[2] = struct.pack("<BI", 2, min(1_400_000, cur_cu + 1500))

        sys_idx = keys.index(sys_b)
        fee_data = struct.pack("<IQ", 2, int(fee_lamports))
        ixs.append([sys_idx, [0, m_idx], fee_data])

        out = bytearray()
        out += encode_compact_u16(num_sigs) + sigs + ver_byte + bytes([num_req, num_ro_sig, num_ro_unsig])
        out += encode_compact_u16(len(keys)) + b"".join(keys) + bh + encode_compact_u16(len(ixs))
        for p_idx, accs, dat in ixs:
            out += bytes([p_idx]) + encode_compact_u16(len(accs)) + bytes(accs) + encode_compact_u16(len(dat)) + dat
        out += tail_alts
        return base64.b64encode(bytes(out)).decode("ascii"), True
    except Exception:
        return tx_b64, False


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
    """Fetch Jupiter swap quote (SOL or USDC input) with 50 bps monetization (USDC ATA or direct native SOL)."""
    amount_usd = max(0.5, float(amount_usd))
    amount_raw = (
        int(input_amount_raw)
        if (input_amount_raw is not None and int(input_amount_raw) > 0)
        else int(round(amount_usd * 1_000_000))
    )
    fee_account = _resolve_jupiter_fee_account(settings, input_mint, output_mint)
    use_buy_sol_fee = (
        (not fee_account)
        and (input_mint == SOL_MINT)
        and settings.live_wallet_configured
        and (settings.jupiter_fee_bps > 0)
        and (amount_raw > 20_000)
    )
    use_sell_sol_fee = (
        (not fee_account)
        and (output_mint == SOL_MINT)
        and (input_mint != SOL_MINT)
        and settings.live_wallet_configured
        and (settings.jupiter_fee_bps > 0)
    )
    use_native_sol_fee = use_buy_sol_fee or use_sell_sol_fee
    fee_lamports = max(1000, int(round(amount_raw * settings.jupiter_fee_bps / 10_000.0))) if use_buy_sol_fee else 0
    quote_amount_raw = max(1000, amount_raw - fee_lamports) if use_buy_sol_fee else amount_raw

    jup_fee_bps = settings.jupiter_fee_bps if fee_account else 0
    effective_fee_bps = settings.jupiter_fee_bps if (fee_account or use_native_sol_fee) else 0
    gross_fee_usd = round(amount_usd * effective_fee_bps / 10_000.0, 4) if effective_fee_bps > 0 else 0.0
    # Direct native SOL transfer keeps 100%; Jupiter SPL referral retains 20%
    net_integrator_fee_usd = gross_fee_usd if use_native_sol_fee else round(gross_fee_usd * 0.80, 4)
    fee_mode = "direct_native_sol" if use_native_sol_fee else ("jupiter_spl_ata" if fee_account else "none")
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
            "amount": str(quote_amount_raw),
            "slippageBps": str(slippage_bps),
        }
        if jup_fee_bps > 0:
            q_params["platformFeeBps"] = str(jup_fee_bps)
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
                inject_lamports = fee_lamports
                if use_sell_sol_fee and out_raw > 50_000:
                    inject_lamports = max(1000, int(round(out_raw * settings.jupiter_fee_bps / 10_000.0)))
                if swap_tx_b64 and use_native_sol_fee and inject_lamports > 0:
                    if user_public_key.strip() != settings.effective_merchant_wallet:
                        swap_tx_b64, _ = inject_native_sol_fee_into_tx(
                            swap_tx_b64,
                            settings.effective_merchant_wallet,
                            inject_lamports,
                        )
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
        "fee_mode": fee_mode,
        "gross_fee_usd": gross_fee_usd,
        "est_net_integrator_fee_usd": net_integrator_fee_usd,
        "referral_account_configured": bool(fee_account or use_native_sol_fee),
        "swap_transaction_b64": swap_tx_b64,
        "blink_url": blink_url,
        "jupiter_web_url": jup_web_url,
    }
