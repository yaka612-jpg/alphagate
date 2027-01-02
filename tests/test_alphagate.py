"""Comprehensive offline unit & HTTP integration tests for AlphaGate."""

from __future__ import annotations

import base64
import io
import json
import tempfile
import time
import unittest
from datetime import datetime, timezone
from email.parser import BytesParser
from pathlib import Path
from typing import Any

from alphagate.app import AlphaGateApp, make_handler
from alphagate.config import Settings
from alphagate.engines import KNOWN_TOKENS, AlphaGateEngines
from alphagate.i18n import SUPPORTED_LANGS, localize_audit_summary, resolve_lang
from alphagate.polyquant_bridge import PolyQuantBridge
from alphagate.solana_pay import b58encode
from alphagate.store import AlphaGateStore

TEST_MERCHANT = "2AQdpHJ2JpcEgPiATUXjQxA8QmafFegfQwSLWSprPicm"
TEST_PAYER = "H8sMJSCQxfKiFTCfDR3DUMLPwcRbM61LGFJ8N4dK3WjS"
TRAP_MINT = b58encode(b"\x77" * 32)


class MockRPCClient:
    """Deterministic offline Solana RPC mock for testing x402, SPL audits & replay guards."""

    def __init__(self, merchant: str, usdc_mint: str) -> None:
        self.merchant = merchant
        self.usdc_mint = usdc_mint
        self.txs: dict[str, dict[str, Any]] = {}
        self.fail_mint = False
        self.fail_whales = False

    def register_usdc_tx(self, sig: str, amount_usdc: float, age_sec: int = 30) -> None:
        raw = int(round(amount_usdc * 1_000_000))
        self.txs[sig] = {
            "slot": 310_000_000,
            "blockTime": int(time.time()) - age_sec,
            "meta": {
                "err": None,
                "preTokenBalances": [
                    {"accountIndex": 1, "mint": self.usdc_mint, "owner": self.merchant, "uiTokenAmount": {"amount": "1000000"}}
                ],
                "postTokenBalances": [
                    {"accountIndex": 1, "mint": self.usdc_mint, "owner": self.merchant, "uiTokenAmount": {"amount": str(1_000_000 + raw)}}
                ],
            },
            "transaction": {"message": {"accountKeys": [{"pubkey": TEST_PAYER}]}},
        }

    def register_sol_tx(self, sig: str, amount_sol: float, age_sec: int = 30, memo: str = "", lamports_exact: int | None = None) -> None:
        lamports = int(lamports_exact) if lamports_exact is not None else int(round(amount_sol * 1_000_000_000))
        self.txs[sig] = {
            "slot": 310_000_001,
            "blockTime": int(time.time()) - age_sec,
            "meta": {
                "err": None,
                "preBalances": [10_000_000_000, 1_000_000_000, 1],
                "postBalances": [10_000_000_000 - lamports - 5000, 1_000_000_000 + lamports, 1],
                "preTokenBalances": [],
                "postTokenBalances": [],
                "logMessages": ([f'Program log: Memo (len {len(memo)}): "{memo}"'] if memo else []),
            },
            "transaction": {
                "message": {
                    "accountKeys": [
                        {"pubkey": TEST_PAYER},
                        {"pubkey": self.merchant},
                        {"pubkey": "11111111111111111111111111111111"},
                    ]
                }
            },
        }

    def get_latest_blockhash(self) -> str:
        return "11111111111111111111111111111111"

    def find_token_account(self, owner_address: str, mint_address: str) -> dict[str, Any] | None:
        return {
            "pubkey": owner_address,
            "program_id": "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA",
            "amount_raw": 42_500_000_000,
            "decimals": 6,
            "ui_amount": 42500.0,
        }

    def call(self, method: str, params: list[Any] | None = None) -> Any:
        params = params or []
        if method == "getTransaction":
            return self.txs.get(params[0])
        if method == "getLatestBlockhash":
            return {"value": {"blockhash": "11111111111111111111111111111111"}}
        if method == "sendTransaction":
            return "5MockRelayedSolanaTxSig111111111111111111111111111111111111111111"
        return None

    def inspect_mint_onchain(self, mint: str) -> dict[str, Any]:
        if self.fail_mint:
            raise RuntimeError("Solana RPC error (getAccountInfo): HTTP Error 429: Too Many Requests")
        if mint == TRAP_MINT:
            return {
                "mint": mint,
                "onchain_rpc_verified": True,
                "token_program": "spl-token-2022",
                "is_token_2022": True,
                "mint_authority": "EvilMintAuth11111111111111111111111111111111",
                "freeze_authority": None,
                "decimals": 6,
                "extensions": ["permanentDelegate", "transferFeeConfig"],
            }
        return {
            "mint": mint,
            "onchain_rpc_verified": True,
            "token_program": "spl-token",
            "is_token_2022": False,
            "mint_authority": None,
            "freeze_authority": None,
            "decimals": 6,
            "extensions": [],
        }

    def get_top10_whale_pct(self, mint: str, supply_raw: Any = None) -> float:
        if self.fail_whales:
            raise RuntimeError("Solana RPC error (getTokenLargestAccounts): HTTP Error 429: Too Many Requests")
        return 72.5 if mint == TRAP_MINT else 18.2

    def get_top10_whale_accounts(self, mint: str, supply_raw: Any = None) -> list[dict[str, Any]]:
        return [
            {
                "rank": 1,
                "address": "8xKpWhale1111111111111111111111111111119mQv",
                "ui_amount": 248_000_000.0,
                "pct_of_supply": 24.8 if mint == TRAP_MINT else 7.4,
                "solscan_url": "https://solscan.io/account/8xKpWhale1111111111111111111111111111119mQv",
            },
            {
                "rank": 2,
                "address": "4vBnWhale2222222222222222222222222222223pLw",
                "ui_amount": 114_000_000.0,
                "pct_of_supply": 11.4 if mint == TRAP_MINT else 4.1,
                "solscan_url": "https://solscan.io/account/4vBnWhale2222222222222222222222222222223pLw",
            },
        ]


def _mock_market_fetcher(mint: str) -> dict[str, Any]:
    if mint == TRAP_MINT:
        return {
            "symbol": "RUGX",
            "name": "Rug Trap Token",
            "price_usd": 0.012,
            "tvl_usd": 12_000.0,
            "volume_24h_usd": 480_000.0,
            "buys_24h": 95,
            "sells_24h": 5,
            "pool_address": "PoolTrap111",
            "data_source": "live",
        }
    return {
        "symbol": "BONK" if mint == KNOWN_TOKENS["BONK"]["mint"] else "SOL",
        "name": "Bonk" if mint == KNOWN_TOKENS["BONK"]["mint"] else "Solana",
        "price_usd": 0.000032 if mint == KNOWN_TOKENS["BONK"]["mint"] else 195.0,
        "tvl_usd": 18_500_000.0,
        "volume_24h_usd": 9_500_000.0,
        "buys_24h": 1400,
        "sells_24h": 1350,
        "pool_address": "PoolSafe111",
        "data_source": "live",
    }


def _mock_quote_fetcher(in_mint: str, out_mint: str, amount_raw: int) -> dict[str, Any] | None:
    # Deterministic "live Jupiter" sell quote: 3% total cost on every size
    if in_mint == TRAP_MINT:
        usd_value = (amount_raw / 1_000_000) * 0.012
    else:
        usd_value = (amount_raw / 1_000_000) * 0.000032
    return {"outAmount": str(int(usd_value * 0.97 * 1_000_000)), "priceImpactPct": "0.02"}


def _mock_swap_builder(in_mint: str, out_mint: str, amount_usd: float, user_pk: str | None, lang: str) -> dict[str, Any]:
    gross = round(amount_usd * 50 / 10_000.0, 4)
    return {
        "source": "mock_jupiter",
        "input_mint": in_mint,
        "output_mint": out_mint,
        "amount_usd": amount_usd,
        "out_amount_raw": 123456789,
        "price_impact_pct": 0.08,
        "route_labels": ["Raydium CLMM"],
        "slippage_bps": 50,
        "platform_fee_bps": 50,
        "gross_fee_usd": gross,
        "est_net_integrator_fee_usd": round(gross * 0.8, 4),
        "referral_account_configured": True,
        "swap_transaction_b64": "mock_tx_b64" if user_pk else None,
        "blink_url": f"http://127.0.0.1/api/actions/swap?mint={out_mint}&lang={lang}",
        "jupiter_web_url": f"https://jup.ag/swap/{in_mint}-{out_mint}",
    }


class AlphaGateTestSuite(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        tmp = Path(self.tmpdir.name)
        self.now_ts = 1_800_000_000.0

        # Create realistic PolyQuant state with 3 time-bucketed trades + 1 verified PROFIT_LOCK sell
        pq_path = tmp / "poly_quant_state.json"
        pq_state = {
            "trades": [
                {
                    "ts": datetime.fromtimestamp(self.now_ts - 3600, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "strategy": "SMART_WALLET",
                    "label": "Old Public Signal [Yes]",
                    "avg_price": 0.52,
                    "order_id": "0xold111111111111111111111",
                    "reason": "Old consensus",
                },
                {
                    "ts": datetime.fromtimestamp(self.now_ts - 45, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "strategy": "WEATHER",
                    "label": "Paid Live Weather Edge [Yes]",
                    "avg_price": 0.41,
                    "order_id": "0xlive22222222222222222222",
                    "reason": "119-member METAR +18% Edge",
                },
                {
                    "ts": datetime.fromtimestamp(self.now_ts - 5, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "strategy": "SMART_WALLET",
                    "label": "Shielded 5s Executing Trade [Red Wings]",
                    "avg_price": 0.54,
                    "order_id": "0xshield33333333333333333",
                    "reason": "Must be withheld for 15s!",
                },
            ],
            "sells": [
                {
                    "ts": datetime.fromtimestamp(self.now_ts - 600, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "status": "MATCHED",
                    "strategy": "PROFIT_LOCK",
                    "label": "Coventry vs Aston Villa O/U 2.5 [Over]",
                    "avg_price": 0.86,
                    "order_id": "0x4a04235980462dd4a85622abbc14e2b9ccb106d62e4fe3f4925161e62bd5f579",
                    "reason": "大球達標止盈 (+48%): 買入 $0.590 -> 淨賣價 $0.875 (鎖利 $+0.51) Sharp chubbytoro(1239%ROI)",
                }
            ],
            "pos_hwm": {"p1": {"peak_bid": 0.72, "peak_gain_pct": 25.0, "armed": True}},
        }
        pq_path.write_text(json.dumps(pq_state), encoding="utf-8")

        self.settings = Settings(
            host="127.0.0.1",
            port=0,
            public_base_url="http://127.0.0.1:8795",
            database_path=tmp / "alphagate.db",
            merchant_solana_wallet=TEST_MERCHANT,
            jupiter_referral_account=TEST_MERCHANT,
            jupiter_fee_bps=50,
            polyquant_state_path=str(pq_path),
            polyquant_protect_delay_sec=15,
            polyquant_free_delay_sec=1800,
            free_daily_limit_per_ip=4,
        )
        self.store = AlphaGateStore(self.settings.database_path)
        self.rpc = MockRPCClient(TEST_MERCHANT, self.settings.usdc_mint)
        self.engines = AlphaGateEngines(
            self.settings,
            self.store,
            rpc_client=self.rpc,
            market_fetcher=_mock_market_fetcher,
            swap_builder=_mock_swap_builder,
            quote_fetcher=_mock_quote_fetcher,
        )
        self.polyquant = PolyQuantBridge(self.settings, now_fn=lambda: self.now_ts)
        self.app = AlphaGateApp(
            self.settings,
            store=self.store,
            rpc_client=self.rpc,
            engines=self.engines,
            polyquant=self.polyquant,
        )
        self.handler_cls = make_handler(self.app)

    def tearDown(self) -> None:
        self.tmpdir.cleanup()

    def _req(
        self,
        path: str,
        method: str = "GET",
        body: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> tuple[int, dict[str, str], bytes]:
        raw_body = json.dumps(body).encode("utf-8") if body is not None else b""
        hdr_lines = [f"{method} {path} HTTP/1.1", "Host: 127.0.0.1:8795"]
        req_headers = dict(headers or {})
        if body is not None:
            req_headers.setdefault("Content-Type", "application/json")
            req_headers["Content-Length"] = str(len(raw_body))
        for k, v in req_headers.items():
            hdr_lines.append(f"{k}: {v}")
        raw_req = ("\r\n".join(hdr_lines) + "\r\n\r\n").encode("utf-8") + raw_body

        rfile = io.BytesIO(raw_req)
        wfile = io.BytesIO()

        class _InMemoryHandler(self.handler_cls):
            def __init__(self_h) -> None:
                self_h.rfile = rfile
                self_h.wfile = wfile
                self_h.client_address = ("127.0.0.1", 55555)
                self_h.server = None
                self_h.request_version = "HTTP/1.1"
                self_h.raw_requestline = self_h.rfile.readline(65537)
                self_h.parse_request()
                fn = getattr(self_h, f"do_{self_h.command}")
                fn()

        _InMemoryHandler()
        raw_resp = wfile.getvalue()
        head, _, resp_body = raw_resp.partition(b"\r\n\r\n")
        status_line, _, header_block = head.partition(b"\r\n")
        status_code = int(status_line.split(b" ", 2)[1])
        parsed_hdrs = BytesParser().parsebytes(header_block)
        resp_headers = {k.lower(): v for k, v in parsed_hdrs.items()}
        return status_code, resp_headers, resp_body

    def test_01_eight_language_resolution_and_localization(self) -> None:
        self.assertEqual(len(SUPPORTED_LANGS), 8)
        self.assertEqual(resolve_lang(accept_language="ko-KR,ko;q=0.9,en;q=0.8"), "ko")
        self.assertEqual(resolve_lang(accept_language="zh-HK,zh-TW;q=0.9"), "zh-TW")
        self.assertEqual(resolve_lang(path_lang="pt"), "pt-BR")
        self.assertEqual(resolve_lang(query_lang="vi"), "vi")
        for lang in SUPPORTED_LANGS:
            summary = localize_audit_summary(
                {"symbol": "BONK", "safety_score": 92, "swap_guard": "ALLOW", "tvl_usd": 18_500_000, "tier": "free_preview", "hidden_flags_count": 2},
                lang,
            )
            self.assertIn("BONK", summary)
            self.assertIn("92", summary)

    def test_02_free_quick_audit_and_block_disables_swap(self) -> None:
        status, _, raw = self._req("/api/free/quick-audit?token=BONK&lang=ko")
        self.assertEqual(status, 200)
        data = json.loads(raw)
        self.assertEqual(data["swap_guard"], "ALLOW")
        self.assertTrue(data["monetized_swap"]["enabled"])
        self.assertEqual(data["lang"], "ko")

        status2, _, raw2 = self._req(f"/api/free/quick-audit?token={TRAP_MINT}&lang=zh-TW")
        self.assertEqual(status2, 200)
        trap = json.loads(raw2)
        self.assertEqual(trap["swap_guard"], "BLOCK")
        self.assertFalse(trap["monetized_swap"]["enabled"])

    def test_03_free_ip_daily_quota_enforced(self) -> None:
        # Limit is 4/day in test settings; use a distinct X-Forwarded-For IP
        hdr = {"X-Forwarded-For": "203.0.113.55"}
        for _ in range(4):
            st, _, _ = self._req("/api/free/quick-audit?token=BONK", headers=hdr)
            self.assertEqual(st, 200)
        st5, _, raw5 = self._req("/api/free/quick-audit?token=BONK", headers=hdr)
        self.assertEqual(st5, 429)
        self.assertIn("upgrade_endpoint", json.loads(raw5))

    def test_04_unpaid_dossier_returns_http_402_x402_challenge(self) -> None:
        status, headers, raw = self._req("/api/pro/dossier?token=BONK&lang=vi")
        self.assertEqual(status, 402)
        self.assertEqual(headers.get("x-payment-required"), "x402")
        self.assertIn("payment-required", headers)
        hdr_obj = json.loads(base64.b64decode(headers["payment-required"]).decode("utf-8"))
        self.assertEqual(hdr_obj["x402Version"], 2)
        payload = json.loads(raw)
        self.assertEqual(payload["x402Version"], 2)
        self.assertEqual(len(payload["accepts"]), 2)
        self.assertTrue(all(":" in a["network"] for a in payload["accepts"]))
        accept = payload["accepts"][0]
        self.assertEqual(accept["network"], "solana:5eykt4UsFv8P8NJdTREpY1vzqKqZKvdp")
        self.assertEqual(accept["payTo"], TEST_MERCHANT)
        self.assertEqual(accept["asset"], self.settings.usdc_mint)
        self.assertEqual(accept["amount"], "20000")  # 0.02 USDC market-clearing x402 rate
        self.assertEqual(accept["maxAmountRequired"], "20000")
        self.assertEqual(accept["extra"]["feePayer"], "CjNFTjvBhbJJd2B5ePPMHRLx1ELZpa8dwQgGL727eKww")
        sol_accept = payload["accepts"][1]
        self.assertEqual(sol_accept["payTo"], TEST_MERCHANT)
        self.assertEqual(sol_accept["extra"]["symbol"], "SOL")
        self.assertGreater(int(sol_accept["maxAmountRequired"]), 50_000)

    def test_05_x402_payment_unlocks_and_blocks_replay(self) -> None:
        # 0.005 USDC underpayment must be rejected when dossier price is 0.02 USDC
        under_sig = "5x402Underpaid005Signature00000000000000000000000000000000000000"
        self.rpc.register_usdc_tx(under_sig, 0.005)
        st_u, _, _ = self._req(f"/api/pro/dossier?token={TRAP_MINT}", headers={"X-Payment-Signature": under_sig})
        self.assertEqual(st_u, 402)

        sig = "5x402ValidSolanaSignature11111111111111111111111111111111111111111"
        self.rpc.register_usdc_tx(sig, 0.02)

        # First call succeeds via X-Payment-Signature and returns Top-10 whale accounts + 4-tier exit ladder
        st1, _, raw1 = self._req(f"/api/pro/dossier?token={TRAP_MINT}&lang=zh-TW", headers={"X-Payment-Signature": sig})
        self.assertEqual(st1, 200)
        dossier = json.loads(raw1)
        self.assertEqual(dossier["swap_guard"], "BLOCK")
        self.assertIn("permanent_delegate", dossier["risk_flag_keys"])
        self.assertEqual(dossier["billing"]["auth_mode"], "x402_usdc")
        self.assertGreaterEqual(len(dossier["top10_whales"]), 2)
        self.assertEqual(len(dossier["exit_slippage_ladder"]), 4)

        # Second call with exact same signature MUST be rejected (Replay Protection!)
        st2, _, raw2 = self._req(f"/api/pro/dossier?token={TRAP_MINT}", headers={"X-Payment-Signature": sig})
        self.assertEqual(st2, 402)
        self.assertIn("Replay rejected", json.loads(raw2)["error"])

        # Direct native SOL micro-payment (~0.00015 SOL at $195/SOL >= 0.02 USDC) also unlocks & blocks replay!
        sol_sig = "5x402NativeSolSignature99999999999999999999999999999999999999999"
        self.rpc.register_sol_tx(sol_sig, 0.0002)
        st_s1, _, raw_s1 = self._req(f"/api/pro/dossier?token={TRAP_MINT}&lang=zh-TW", headers={"X-Payment-Signature": sol_sig})
        self.assertEqual(st_s1, 200)
        d_sol = json.loads(raw_s1)
        self.assertEqual(d_sol["billing"]["auth_mode"], "x402_sol")
        self.assertEqual(d_sol["billing"]["currency"], "SOL")
        st_s2, _, _ = self._req(f"/api/pro/dossier?token={TRAP_MINT}", headers={"X-Payment-Signature": sol_sig})
        self.assertEqual(st_s2, 402)

    def test_06_x402_base64_header_and_free_rwa(self) -> None:
        # All 9 RWA stock spreads are now 100% FREE
        st_rwa, _, raw_rwa = self._req("/api/free/rwa-preview?lang=zh-TW")
        self.assertEqual(st_rwa, 200)
        self.assertEqual(json.loads(raw_rwa)["total_assets"], 9)

        # Base64 X-PAYMENT header unlocks CLMM optimizer (0.03 USDC)
        sig = "5x402Base64HeaderSig222222222222222222222222222222222222222222222"
        self.rpc.register_usdc_tx(sig, 0.03)
        b64_hdr = base64.b64encode(json.dumps({"payload": {"signature": sig}}).encode()).decode()
        st, _, raw = self._req("/api/pro/clmm-range?token=SOL", headers={"X-PAYMENT": b64_hdr})
        self.assertEqual(st, 200)
        self.assertEqual(len(json.loads(raw)["frontier"]), 7)

    def test_07_purchase_api_key_credits_and_atomic_decrement(self) -> None:
        sig = "5KeyPurchase10UsdcSig33333333333333333333333333333333333333333333"
        self.rpc.register_usdc_tx(sig, 10.00)

        st, _, raw = self._req("/api/keys/purchase", method="POST", body={"plan": "credit_pack", "tx_signature": sig})
        self.assertEqual(st, 201)
        issued = json.loads(raw)
        api_key = issued["api_key"]
        self.assertTrue(api_key.startswith("ag_live_"))
        self.assertEqual(issued["credits_remaining"], 800)

        # Replay of purchase tx must fail with 409
        st_rep, _, _ = self._req("/api/keys/purchase", method="POST", body={"plan": "credit_pack", "tx_signature": sig})
        self.assertEqual(st_rep, 409)

        # Use Bearer key on CLMM optimizer (1 credit) -> 799 left
        st_clmm, _, raw_clmm = self._req("/api/pro/clmm-range?token=SOL&capital_usd=2000", headers={"Authorization": f"Bearer {api_key}"})
        self.assertEqual(st_clmm, 200)
        clmm = json.loads(raw_clmm)
        self.assertEqual(clmm["billing"]["credits_remaining"], 799)
        self.assertEqual(len(clmm["frontier"]), 7)

        # Revenue stays private in SQLite (not exposed on public /api/health)
        _, _, h_raw = self._req("/api/health")
        self.assertNotIn("revenue", json.loads(h_raw))
        rev = self.store.get_revenue_summary()
        self.assertGreaterEqual(rev["realized_usdc_30d"], 10.0)

    def test_08_polyquant_showcase_only_and_live_locked(self) -> None:
        # Free showcase returns auto-updating closed PROFIT_LOCK wins only (no open trades)
        st_free, _, raw_free = self._req("/api/free/polyquant-proof?lang=zh-TW")
        self.assertEqual(st_free, 200)
        free_text = raw_free.decode("utf-8")
        free_data = json.loads(free_text)
        self.assertEqual(len(free_data["verified_profit_locks"]), 1)
        self.assertEqual(free_data["verified_profit_locks"][0]["roi_pct"], "+48%")
        self.assertEqual(free_data["verified_profit_locks"][0]["pick"], "Over")
        self.assertEqual(free_data["delayed_signals"], [])
        self.assertFalse(free_data["live_unlock_enabled"])

        # Live PolyQuant endpoint is strictly disabled (HTTP 403) even with a payment signature
        sig = "5PolyQuantLiveSig444444444444444444444444444444444444444444444444"
        self.rpc.register_usdc_tx(sig, 0.05)
        st_paid, _, raw_paid = self._req("/api/pro/polyquant-live?lang=ko", headers={"X-Payment-Signature": sig})
        self.assertEqual(st_paid, 403)
        self.assertTrue(json.loads(raw_paid)["disabled"])

        # Strict zero-leak privacy assertions
        for forbidden in ("0x4a04", "order_id", "order_proof", "chubbytoro", "$+0.51", "鎖利 $+", "live_vps_state", "whale_uids"):
            self.assertNotIn(forbidden, free_text)

    def test_09_mcp_jsonrpc_free_and_paid_tools(self) -> None:
        # List 6 active tools (polyquant live signals locked/private)
        st, _, raw = self._req("/mcp", method="POST", body={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        self.assertEqual(st, 200)
        tools = json.loads(raw)["result"]["tools"]
        self.assertEqual(len(tools), 6)

        # Free tool succeeds
        st_f, _, raw_f = self._req(
            "/mcp",
            method="POST",
            body={"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "alphagate_quick_risk_check", "arguments": {"token": "BONK", "lang": "vi"}}},
        )
        self.assertEqual(st_f, 200)
        self.assertFalse(json.loads(raw_f)["result"].get("isError", False))

        # Paid tool without payment returns x402 challenge inside MCP result
        st_p, _, raw_p = self._req(
            "/mcp",
            method="POST",
            body={"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "alphagate_full_trap_dossier", "arguments": {"token": "BONK"}}},
        )
        self.assertEqual(st_p, 200)
        res_p = json.loads(raw_p)["result"]
        self.assertTrue(res_p["isError"])
        self.assertIn("x402Version", res_p["content"][0]["text"])

        # Paid tool with valid 0.15 USDC payment_signature succeeds
        sig = "5McpPaidSig555555555555555555555555555555555555555555555555555555"
        self.rpc.register_usdc_tx(sig, 0.15)
        st_ok, _, raw_ok = self._req(
            "/mcp",
            method="POST",
            body={"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "alphagate_full_trap_dossier", "arguments": {"token": "BONK", "payment_signature": sig, "lang": "es"}}},
        )
        self.assertEqual(st_ok, 200)
        self.assertFalse(json.loads(raw_ok)["result"].get("isError", False))

        # Paid tool with direct native SOL micro-payment_signature also succeeds
        sol_sig = "5McpPaidSolSig77777777777777777777777777777777777777777777777777"
        self.rpc.register_sol_tx(sol_sig, 0.00085)
        st_ok2, _, raw_ok2 = self._req(
            "/mcp",
            method="POST",
            body={"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "alphagate_full_trap_dossier", "arguments": {"token": "BONK", "payment_signature": sol_sig, "lang": "zh-TW"}}},
        )
        self.assertEqual(st_ok2, 200)
        self.assertFalse(json.loads(raw_ok2)["result"].get("isError", False))

    def test_10_seo_pages_sitemap_x402_manifest_and_blinks(self) -> None:
        st_ko, _, raw_ko = self._req("/report/ko/BONK")
        self.assertEqual(st_ko, 200)
        html_ko = raw_ko.decode("utf-8")
        self.assertIn('<html lang="ko">', html_ko)
        self.assertIn('hreflang="vi"', html_ko)
        self.assertIn("솔라나 스캠 검사", html_ko)
        self.assertIn("https://phantom.app/ul/browse/", html_ko)
        self.assertNotIn("https://jup.ag/swap/", html_ko)

        st_vi, _, raw_vi = self._req("/report/vi/NVDAx")
        self.assertEqual(st_vi, 200)
        self.assertIn("Kiểm tra lừa đảo", raw_vi.decode("utf-8"))

        st_sm, _, raw_sm = self._req("/sitemap.xml")
        self.assertEqual(st_sm, 200)
        self.assertIn("/report/ko/BONK", raw_sm.decode("utf-8"))

        st_x, _, raw_x = self._req("/.well-known/x402.json")
        self.assertEqual(st_x, 200)
        x_man = json.loads(raw_x)
        self.assertEqual(x_man["x402Version"], 2)
        self.assertEqual(x_man["network"], "solana:5eykt4UsFv8P8NJdTREpY1vzqKqZKvdp")

        st_disc, _, raw_disc = self._req("/discovery/resources")
        self.assertEqual(st_disc, 200)
        self.assertEqual(len(json.loads(raw_disc)["resources"]), 3)

        st_act, _, raw_act = self._req("/actions.json")
        self.assertEqual(st_act, 200)
        self.assertGreaterEqual(len(json.loads(raw_act)["rules"]), 2)

        st_bc, _, raw_bc = self._req("/api/broadcast/preview?token=BONK")
        self.assertEqual(st_bc, 200)
        self.assertEqual(len(json.loads(raw_bc)["messages"]), 8)

    def test_11_micropay_build_tx_all_plans(self) -> None:
        expected = {
            "x402_dossier": 0.02,
            "x402_alpha": 0.01,
            "x402_polyquant": 0.05,
            "credit_pack": 10.0,
            "pro_monthly": 19.0,
        }
        for plan, price in expected.items():
            st, _, raw = self._req("/api/pay/build-tx", method="POST", body={"plan": plan})
            self.assertEqual(st, 200)
            data = json.loads(raw)
            self.assertAlmostEqual(data["amount_usdc"], price, places=4)
            self.assertEqual(data["recipient"], TEST_MERCHANT)

        # Native SOL unsigned SystemProgram.transfer tx builder
        st_sol, _, raw_sol = self._req(
            "/api/pay/build-tx",
            method="POST",
            body={"plan": "x402_dossier", "currency": "SOL", "payer": TEST_PAYER},
        )
        self.assertEqual(st_sol, 200)
        sol_data = json.loads(raw_sol)
        self.assertEqual(sol_data["currency"], "SOL")
        self.assertEqual(sol_data["mode"], "unsigned_sol_tx")
        self.assertGreater(sol_data["amount_sol"], 0.00005)
        self.assertGreater(sol_data["lamports"], 50_000)
        tx_bytes = base64.b64decode(sol_data["transaction"])
        # 1 signature (1 + 64 bytes) + legacy header [1, 0, 2] (payer, dst, sys, memo)
        self.assertEqual(tx_bytes[0], 1)
        self.assertEqual(tx_bytes[65:68], bytes([1, 0, 2]))
        self.assertIn("solana:", sol_data["solana_pay_uri"])
        self.assertNotIn("spl-token", sol_data["solana_pay_uri"])

    def test_12_trending_seo_harvester_expands_sitemap_and_reports(self) -> None:
        from alphagate.trending_seo import harvest_trending_solana_tokens

        trend_mint = b58encode(b"\x55" * 32)
        mock_payload = {
            "data": [
                {
                    "attributes": {
                        "name": "MOODENG / SOL",
                        "reserve_in_usd": "450000",
                        "base_token_price_usd": "0.18",
                        "volume_usd": {"h24": "1200000"},
                    },
                    "relationships": {"base_token": {"data": {"id": f"solana_{trend_mint}"}}},
                }
            ],
            "included": [
                {
                    "type": "token",
                    "id": f"solana_{trend_mint}",
                    "attributes": {"symbol": "MOODENG", "name": "Moo Deng", "price_usd": "0.18"},
                }
            ],
        }
        res = harvest_trending_solana_tokens(self.settings, self.store, fetcher=lambda _u: mock_payload)
        self.assertEqual(res["harvested"], 1)

        st_sm, _, raw_sm = self._req("/sitemap.xml")
        self.assertEqual(st_sm, 200)
        self.assertIn("/report/ko/MOODENG", raw_sm.decode("utf-8"))

        st_ko, _, raw_ko = self._req("/report/ko/MOODENG")
        self.assertEqual(st_ko, 200)
        self.assertIn(trend_mint, raw_ko.decode("utf-8"))

        st_tr, _, raw_tr = self._req("/api/seo/trending?lang=vi")
        self.assertEqual(st_tr, 200)
        tr = json.loads(raw_tr)
        self.assertGreaterEqual(tr["discovered_tokens_count"], 1)
        self.assertGreater(tr["total_indexed_seo_pages"], 150)
        # Spotlight #1 must prioritize harvested new coin (MOODENG), not old BONK
        self.assertEqual(tr["spotlight_tokens"][0]["symbol"], "MOODENG")
        self.assertTrue(tr["spotlight_tokens"][0]["is_new_pool"])

    def test_13_owner_telegram_notifier_filters_bots_and_alerts_real_usage(self) -> None:
        from alphagate.notifier import OwnerTelegramNotifier

        sent_msgs: list[str] = []
        notifier = OwnerTelegramNotifier(self.settings, sender_fn=lambda txt: (sent_msgs.append(txt) or True))
        self.app.notifier = notifier

        # 1. Googlebot & loopback & MCP tools/list MUST NOT trigger any Telegram alert
        self._req("/report/ko/BONK", headers={"X-Forwarded-For": "66.249.66.1", "User-Agent": "Mozilla/5.0 (compatible; Googlebot/2.1)"})
        self._req("/api/free/quick-audit?token=BONK", headers={"X-Forwarded-For": "127.0.0.1", "User-Agent": "Mozilla/5.0"})
        self._req("/mcp", method="POST", body={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, headers={"X-Forwarded-For": "198.51.100.42"})
        self.assertEqual(len(sent_msgs), 0)

        # 2. Passive homepage auto-load (auto=1) -> 訪客入站; active user scan -> 真人查幣 (cooldown deduped)
        user_hdr = {"X-Forwarded-For": "198.51.100.42", "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X)"}
        self._req("/api/free/quick-audit?token=BONK&lang=zh-TW&auto=1", headers=user_hdr)
        self._req("/api/free/quick-audit?token=NVDAx&lang=zh-TW", headers=user_hdr)
        self._req("/api/free/quick-audit?token=NVDAx&lang=zh-TW", headers=user_hdr)
        self.assertEqual(len(sent_msgs), 2)
        self.assertIn("訪客入站", sent_msgs[0])
        self.assertIn("真人查幣", sent_msgs[1])

        # 3. Real AI Agent MCP tools/call + Swap + x402 1.00 USDC + native SOL revenue -> all notify cleanly
        self._req(
            "/mcp",
            method="POST",
            body={"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "alphagate_quick_risk_check", "arguments": {"token": "SOL", "lang": "ko"}}},
            headers=user_hdr,
        )
        self._req("/api/swap/build", method="POST", body={"output_token": "SOL", "amount_usd": 200}, headers=user_hdr)
        sig = "5NotifyRevSig666666666666666666666666666666666666666666666666666"
        self.rpc.register_usdc_tx(sig, 1.00)
        self._req("/api/pro/dossier?token=BONK&lang=ko", headers={**user_hdr, "X-Payment-Signature": sig})
        sol_sig = "5NotifySolRevSig888888888888888888888888888888888888888888888888"
        self.rpc.register_sol_tx(sol_sig, 0.0055)
        self._req("/api/pro/dossier?token=BONK&lang=zh-TW", headers={**user_hdr, "X-Payment-Signature": sol_sig})

        joined = "\n".join(sent_msgs)
        self.assertIn("MCP 呼叫", joined)
        self.assertIn("Swap 報價", joined)
        self.assertIn("真錢入帳", joined)
        self.assertIn("+1.00 USDC", joined)
        self.assertIn("+0.0055 SOL", joined)

    def test_14_direct_sol_and_usdc_swap_quote_build_and_submitted(self) -> None:
        from alphagate.notifier import OwnerTelegramNotifier

        sent_msgs: list[str] = []
        self.app.notifier = OwnerTelegramNotifier(self.settings, sender_fn=lambda txt: (sent_msgs.append(txt) or True))
        user_hdr = {"X-Forwarded-For": "198.51.100.77", "User-Agent": "Mozilla/5.0"}

        # 1. Passive GET /api/swap/quote (SOL -> BONK) returns estimate & sends ZERO Telegram alerts
        st_q, _, raw_q = self._req("/api/swap/quote?input_token=SOL&output_token=BONK&amount=0.5&slippage_bps=250&lang=zh-TW", headers=user_hdr)
        self.assertEqual(st_q, 200)
        q_data = json.loads(raw_q)["swap"]
        self.assertEqual(q_data["input_symbol"], "SOL")
        self.assertAlmostEqual(q_data["input_amount"], 0.5, places=4)
        self.assertGreater(q_data["est_output_tokens"], 0)
        self.assertEqual(len(sent_msgs), 0)

        # 2. Honeypot BLOCK token is strictly blocked on /api/swap/quote (403)
        st_blk, _, _ = self._req(f"/api/swap/quote?input_token=SOL&output_token={TRAP_MINT}&amount=0.2", headers=user_hdr)
        self.assertEqual(st_blk, 403)

        # 3. Auto-flip when input_token == SOL and output_token == SOL -> flips input to USDC
        st_flip, _, raw_flip = self._req("/api/swap/quote?input_token=SOL&output_token=SOL&amount=100", headers=user_hdr)
        self.assertEqual(st_flip, 200)
        self.assertEqual(json.loads(raw_flip)["swap"]["input_symbol"], "USDC")

        # 4. Direct Phantom Swap build (SOL -> BONK with user_public_key) returns swap_transaction_b64 & notifies
        st_b, _, raw_b = self._req(
            "/api/swap/build",
            method="POST",
            body={"input_token": "SOL", "output_token": "BONK", "input_amount": 0.25, "slippage_bps": 250, "user_public_key": TEST_PAYER, "lang": "zh-TW"},
            headers=user_hdr,
        )
        self.assertEqual(st_b, 200)
        b_sw = json.loads(raw_b)["swap"]
        self.assertEqual(b_sw["swap_transaction_b64"], "mock_tx_b64")
        self.assertEqual(b_sw["input_symbol"], "SOL")

        # 5. Submitted on-chain swap receipt validates Base58 sig & sends Solscan alert
        fake_sig = "5" * 88
        st_sub, _, raw_sub = self._req(
            "/api/swap/submitted",
            method="POST",
            body={"tx_signature": fake_sig, "input_symbol": "SOL", "input_amount": 0.25, "output_symbol": "BONK", "amount_usd": 48.75, "wallet": TEST_PAYER, "lang": "zh-TW"},
            headers=user_hdr,
        )
        self.assertEqual(st_sub, 200)
        self.assertIn("solscan.io/tx/", json.loads(raw_sub)["solscan_url"])
        joined = "\n".join(sent_msgs)
        self.assertIn("Phantom 直連", joined)
        self.assertIn("Swap 已簽名上鏈", joined)

        # 6. Native SOL V0 (0x80) fee injector shifts ALT/readonly indices & appends 50bps SystemProgram.transfer
        from alphagate.solana_pay import SYSTEM_PROGRAM_ID, b58decode, encode_compact_u16, inject_native_sol_fee_into_tx

        payer_b = b58decode(TEST_PAYER)
        sys_b = b58decode(SYSTEM_PROGRAM_ID)
        bh_b = b58decode("11111111111111111111111111111111")
        # Build minimal V0 tx: 1 sig, header [1,0,1], 2 static keys [payer, sys], 1 ix referencing ALT idx 2, trailing ALT byte
        v0_raw = (
            encode_compact_u16(1)
            + (b"\x00" * 64)
            + bytes([0x80, 1, 0, 1])
            + encode_compact_u16(2)
            + payer_b
            + sys_b
            + bh_b
            + encode_compact_u16(1)
            + bytes([1]) + encode_compact_u16(2) + bytes([0, 2]) + encode_compact_u16(1) + b"\xaa"
            + b"\x00"  # 0 ALTs trailer preserved verbatim
        )
        mod_b64, ok = inject_native_sol_fee_into_tx(base64.b64encode(v0_raw).decode("ascii"), TEST_MERCHANT, 50_000)
        self.assertTrue(ok)
        mod_raw = base64.b64decode(mod_b64)
        self.assertEqual(mod_raw[65:69], bytes([0x80, 1, 0, 1]))
        # Now 3 static keys: [payer(0), merchant(1), sys(2)] -> first ix shifted [1, [0, 2]] to [2, [0, 3]]
        self.assertEqual(mod_raw[69], 3)
        self.assertEqual(mod_raw[70 + 32 : 70 + 64], b58decode(TEST_MERCHANT))
        self.assertIn((2).to_bytes(4, "little") + (50_000).to_bytes(8, "little"), mod_raw)

    def test_15_free_full_report_sell_swap_and_wallet_balance(self) -> None:
        # 1. Free /api/free/quick-audit exposes full 6-point on-chain metrics without paywall
        st, _, raw = self._req(f"/api/free/quick-audit?token={TRAP_MINT}&lang=zh-TW")
        self.assertEqual(st, 200)
        rep = json.loads(raw)
        self.assertEqual(rep["hidden_flags_count"], 0)
        self.assertEqual(rep["top10_whales_pct"], 72.5)
        self.assertIsNotNone(rep["mint_authority"])
        self.assertIn("permanent_delegate", rep["risk_flag_keys"])
        self.assertGreaterEqual(len(rep["localized_flags"]), 3)

        # 2. SELL escape swap (TRAP_MINT -> SOL and TRAP_MINT -> USDC) is ALLOWED while BUY TRAP_MINT stays 403
        st_sell_sol, _, raw_ss = self._req(f"/api/swap/quote?input_token={TRAP_MINT}&output_token=SOL&amount=1000")
        self.assertEqual(st_sell_sol, 200)
        ss = json.loads(raw_ss)["swap"]
        self.assertEqual(ss["output_symbol"], "SOL")
        self.assertGreater(ss["est_output_tokens"], 0)

        st_sell_usdc, _, raw_su = self._req(
            "/api/swap/build",
            method="POST",
            body={"input_token": TRAP_MINT, "output_token": "USDC", "input_amount_raw": 42_500_000_000, "user_public_key": TEST_PAYER},
        )
        self.assertEqual(st_sell_usdc, 200)
        su = json.loads(raw_su)["swap"]
        self.assertEqual(su["output_symbol"], "USDC")
        self.assertEqual(su["swap_transaction_b64"], "mock_tx_b64")

        # 3. Wallet token balance endpoint returns mocked balance for Sell % presets
        st_bal, _, raw_bal = self._req(f"/api/wallet/token-balance?wallet={TEST_PAYER}&mint={TRAP_MINT}")
        self.assertEqual(st_bal, 200)
        bal = json.loads(raw_bal)
        self.assertEqual(bal["amount_raw"], "42500000000")
        self.assertEqual(bal["ui_amount"], 42500.0)

    def test_16_public_tg_bot_webhook_and_x_social_autoposter(self) -> None:
        from alphagate.notifier import OwnerTelegramNotifier
        from alphagate.public_tg_bot import PublicTelegramCheckBot
        from alphagate.social_autopost import SocialAutoPoster, build_oauth1_auth_header

        tg_sent: list[tuple[Any, str, Any]] = []
        owner_alerts: list[str] = []
        self.settings.public_tg_webhook_secret = "test_secret_abc"
        self.settings.public_tg_channel_id = "@AlphaGateTestChan"
        self.app.notifier = OwnerTelegramNotifier(self.settings, sender_fn=lambda txt: (owner_alerts.append(txt) or True))
        self.app.public_tg_bot = PublicTelegramCheckBot(
            self.settings,
            self.engines,
            notifier=self.app.notifier,
            sender_fn=lambda cid, txt, kb: (tg_sent.append((cid, txt, kb)) or True),
        )

        # 1. Wrong webhook secret -> 403
        st_bad, _, _ = self._req(
            "/api/tg/public-webhook",
            method="POST",
            body={"message": {"chat": {"id": 999, "type": "private"}, "text": "/start"}},
            headers={"X-Telegram-Bot-Api-Secret-Token": "wrong"},
        )
        self.assertEqual(st_bad, 403)

        # 2. Normal group chatter -> ignored (0 replies)
        st_ign, _, raw_ign = self._req(
            "/api/tg/public-webhook",
            method="POST",
            body={"message": {"chat": {"id": -1001, "type": "supergroup"}, "text": "gm everyone what are we buying?"}},
            headers={"X-Telegram-Bot-Api-Secret-Token": "test_secret_abc"},
        )
        self.assertEqual(st_ign, 200)
        self.assertFalse(json.loads(raw_ign)["handled"])
        self.assertEqual(len(tg_sent), 0)

        # 3. Group message containing a pump.fun URL with TRAP_MINT -> extracts Mint, replies with report + buttons, alerts owner
        st_chk, _, raw_chk = self._req(
            "/api/tg/public-webhook",
            method="POST",
            body={
                "message": {
                    "message_id": 42,
                    "chat": {"id": -1001, "type": "supergroup"},
                    "from": {"language_code": "zh-TW"},
                    "text": f"Check this coin: https://pump.fun/coin/{TRAP_MINT}",
                }
            },
            headers={"X-Telegram-Bot-Api-Secret-Token": "test_secret_abc"},
        )
        self.assertEqual(st_chk, 200)
        self.assertTrue(json.loads(raw_chk)["handled"])
        self.assertEqual(len(tg_sent), 1)
        self.assertIn("RUGX", tg_sent[0][1])
        self.assertIn("DexScreener", json.dumps(tg_sent[0][2]))
        self.assertTrue(any("公開 TG 查幣 Bot" in m for m in owner_alerts))

        # 4. /trending command works
        st_tr, _, raw_tr = self._req(
            "/api/tg/public-webhook",
            method="POST",
            body={"message": {"chat": {"id": 555, "type": "private"}, "text": "/trending"}},
            headers={"X-Telegram-Bot-Api-Secret-Token": "test_secret_abc"},
        )
        self.assertEqual(st_tr, 200)
        self.assertEqual(json.loads(raw_tr)["action"], "trending")

        # 5. OAuth 1.0a header + X & Public TG Channel auto-poster + 24h deduplication
        auth = build_oauth1_auth_header("POST", "https://api.x.com/2/tweets", "ck", "cs", "tk", "ts")
        self.assertTrue(auth.startswith("OAuth "))
        self.assertIn('oauth_signature="', auth)

        x_posts: list[str] = []
        poster = SocialAutoPoster(
            self.settings,
            self.store,
            self.engines,
            public_tg_bot=self.app.public_tg_bot,
            x_poster_fn=lambda txt: (x_posts.append(txt) or True),
        )
        self.store.upsert_discovered_tokens(
            [{"mint": TRAP_MINT, "symbol": "RUGX", "name": "Rug Trap", "price_usd": 0.012, "tvl_usd": 12000.0, "volume_24h_usd": 480000.0}]
        )
        r1 = poster.post_next_spotlight()
        self.assertTrue(r1["posted"])
        self.assertTrue(r1["x_ok"])
        self.assertTrue(r1["tg_ok"])
        self.assertEqual(len(x_posts), 1)
        self.assertLessEqual(len(x_posts[0]), 280)
        self.assertIn("$RUGX", x_posts[0])
        self.assertIn("Solana Audit Score", x_posts[0])
        self.assertIn(f"CA: {TRAP_MINT}", x_posts[0])
        self.assertIn("EN:", x_posts[0])
        self.assertIn("繁:", x_posts[0])
        self.assertIn("KR:", x_posts[0])
        self.assertIn("TG Bot: AlphaGateSol_bot", x_posts[0])
        self.assertNotIn("@AlphaGateSol_bot", x_posts[0])
        self.assertNotIn("http", x_posts[0])
        self.assertNotIn("alphagate402.xyz", x_posts[0])

        from alphagate.social_autopost import format_x_spotlight_post, x_weighted_len

        self.assertLessEqual(x_weighted_len(x_posts[0]), 276)
        long_post = format_x_spotlight_post(
            {
                "symbol": "SUPERLONGTICKER123",
                "mint": TRAP_MINT,
                "safety_score": 45,
                "swap_guard": "WARN",
                "tvl_usd": 12000.0,
                "volume_24h_usd": 980000.0,
                "top10_whales_pct": 64.0,
                "est_exit_slippage_bps": 420.0,
                "risk_flag_keys": ["wash_volume_anomaly"],
            },
            "https://alphagate402.xyz",
        )
        self.assertLessEqual(x_weighted_len(long_post), 276)
        self.assertIn(f"CA: {TRAP_MINT}", long_post)

        # Second immediate run skips already-posted TRAP_MINT (deduplicated for 24h)
        r2 = poster.post_next_spotlight()
        self.assertNotEqual(r2.get("mint"), TRAP_MINT)

        # 6. Persistent SQLite KV state & OAuth 2.0 client_id extraction
        from alphagate.social_autopost import extract_oauth2_client_id

        self.store.kv_set("x_oauth2_test", {"access_token": "tok1", "refresh_token": "rt1"})
        self.assertEqual(self.store.kv_get("x_oauth2_test")["refresh_token"], "rt1")
        sample_tok = base64.b64encode(b"myClientId123:1797306332381:1:0:at:1").decode("ascii").rstrip("=")
        self.assertEqual(extract_oauth2_client_id(sample_tok), "myClientId123")

        # 7. OAuth 2.0 PKCE URL generation & strict 403 state validation on /callback
        self.settings.x_oauth2_client_id = "test_client_id_xyz"
        auth_url = self.app.social_autopost.create_pkce_authorize_url()
        self.assertIn("tweet.write", auth_url)
        self.assertIn("offline.access", auth_url)
        self.assertIn("code_challenge_method=S256", auth_url)
        st_cb, _, _ = self._req("/callback?state=invalid_state&code=fake_code")
        self.assertEqual(st_cb, 403)

    def test_17_conversion_upgrade_pkce_refresh_persistence_and_safe_alternatives(self) -> None:
        from unittest.mock import patch

        # 1. Trap scan recommends clean safe_alternatives (never recommending TRAP_MINT itself)
        st, _, raw = self._req(f"/api/free/quick-audit?token={TRAP_MINT}&lang=zh-TW")
        self.assertEqual(st, 200)
        rep = json.loads(raw)
        alts = rep.get("safe_alternatives") or []
        self.assertGreaterEqual(len(alts), 1)
        self.assertTrue(all(a["mint"] != TRAP_MINT for a in alts))

        # 2. Micro-pay unsigned SOL tx builder works for 0.15 USDC (~0.000769 SOL) dossier unlock
        st_tx, _, raw_tx = self._req(
            "/api/pay/build-tx",
            method="POST",
            body={"plan": "x402_dossier", "currency": "SOL", "payer": TEST_PAYER, "lang": "zh-TW"},
        )
        self.assertEqual(st_tx, 200)
        tx_pack = json.loads(raw_tx)
        self.assertEqual(tx_pack["currency"], "SOL")
        self.assertEqual(tx_pack["amount_usdc"], 0.02)
        self.assertIsNotNone(tx_pack["transaction"])

        # 3. PKCE OAuth 2.0 state MUST survive consecutive 2-hour refreshes even if stale .env tokens exist
        self.settings.x_oauth2_client_id = "pkce_cid_123"
        self.settings.x_oauth2_client_secret = "pkce_csec_456"
        self.settings.x_oauth2_access_token = "stale_env_access_token"
        self.settings.x_oauth2_refresh_token = "stale_env_refresh_token"
        self.store.kv_set(
            "x_oauth2",
            {
                "source": "pkce",
                "seed_hash": "pkce",
                "client_id": "pkce_cid_123",
                "access_token": "pkce_at_0",
                "refresh_token": "pkce_rt_0",
                "scope": "tweet.read tweet.write users.read offline.access",
                "expires_at": time.time() - 10,
            },
        )

        class _FakeResp:
            def __init__(self, payload: dict[str, Any]) -> None:
                self._raw = json.dumps(payload).encode("utf-8")

            def read(self) -> bytes:
                return self._raw

            def __enter__(self) -> "_FakeResp":
                return self

            def __exit__(self, *args: Any) -> None:
                return None

        seq = [
            {"access_token": "pkce_at_1", "refresh_token": "pkce_rt_1", "expires_in": 7200},
            {"access_token": "pkce_at_2", "refresh_token": "pkce_rt_2", "expires_in": 7200},
        ]
        with patch("urllib.request.urlopen", side_effect=[_FakeResp(seq[0]), _FakeResp(seq[1])]):
            ok1, _ = self.app.social_autopost.refresh_oauth2_token()
            self.assertTrue(ok1)
            st1 = self.app.social_autopost._get_oauth2_state()
            self.assertEqual(st1["source"], "pkce")
            self.assertEqual(st1["access_token"], "pkce_at_1")

            ok2, _ = self.app.social_autopost.refresh_oauth2_token()
            self.assertTrue(ok2)
            st2 = self.app.social_autopost._get_oauth2_state()
            self.assertEqual(st2["source"], "pkce")
            self.assertEqual(st2["access_token"], "pkce_at_2")
            self.assertEqual(st2["refresh_token"], "pkce_rt_2")


    def test_18_rpc_failures_never_report_fake_safe_and_block_autopost(self) -> None:
        from alphagate.social_autopost import SocialAutoPoster

        # 1. Mint RPC down: no fake "Revoked", score capped, WARN (not ALLOW), flags explain why
        self.rpc.fail_mint = True
        st, _, raw = self._req("/api/free/quick-audit?token=BONK&lang=zh-TW")
        self.assertEqual(st, 200)
        rep = json.loads(raw)
        self.assertFalse(rep["data_quality"]["mint_verified"])
        self.assertFalse(rep["data_quality"]["fully_verified"])
        self.assertIn("onchain_unverified", rep["risk_flag_keys"])
        self.assertNotEqual(rep["swap_guard"], "ALLOW")
        self.assertLessEqual(rep["safety_score"], 40)
        self.assertIsNone(rep["top10_whales_pct"])

        # 2. Only holder RPC down (classic public-RPC 429): mint data kept, whales flagged unverified
        self.rpc.fail_mint = False
        self.rpc.fail_whales = True
        self.store.cache_set(f"rpc_audit:{KNOWN_TOKENS['WIF']['mint']}", {}, ttl_sec=5)
        st2, _, raw2 = self._req("/api/free/quick-audit?token=WIF&lang=en")
        rep2 = json.loads(raw2)
        self.assertTrue(rep2["data_quality"]["mint_verified"])
        self.assertFalse(rep2["data_quality"]["whales_verified"])
        self.assertIn("whales_unverified", rep2["risk_flag_keys"])
        self.assertLessEqual(rep2["safety_score"], 70)

        # 3. Auto-poster refuses to publish unverified coins
        x_posts: list[str] = []
        self.store.upsert_discovered_tokens(
            [{"mint": KNOWN_TOKENS["WIF"]["mint"], "symbol": "WIFZ", "name": "x", "price_usd": 1.0, "tvl_usd": 90000.0, "volume_24h_usd": 50000.0}]
        )
        poster = SocialAutoPoster(self.settings, self.store, self.engines, x_poster_fn=lambda t: (x_posts.append(t) or True))
        res = poster.post_next_spotlight()
        self.assertFalse(res["posted"])
        self.assertEqual(len(x_posts), 0)

    def test_19_unknown_token_market_data_is_never_fabricated(self) -> None:
        unknown = b58encode(b"\x42" * 32)
        engines = AlphaGateEngines(
            self.settings, self.store, rpc_client=self.rpc,
            market_fetcher=None, swap_builder=_mock_swap_builder, quote_fetcher=_mock_quote_fetcher,
        )
        engines._fetch_dexscreener_snapshot = lambda mint, meta: None  # type: ignore[assignment]
        import urllib.request as _ur
        from unittest.mock import patch

        with patch.object(_ur, "urlopen", side_effect=OSError("offline")):
            rep = engines.quick_risk_preview(unknown, lang="en")
        self.assertEqual(rep["data_source"], "unavailable")
        self.assertEqual(rep["tvl_usd"], 0.0)
        self.assertIsNone(rep["est_exit_slippage_bps"])
        self.assertIn("market_data_unverified", rep["risk_flag_keys"])
        self.assertNotEqual(rep["swap_guard"], "ALLOW")

    def test_20_quote_bound_micropay_claim_token_and_live_ladder(self) -> None:
        st, _, raw = self._req(
            "/api/pay/build-tx",
            method="POST",
            body={"plan": "x402_dossier", "currency": "SOL", "payer": TEST_PAYER},
        )
        self.assertEqual(st, 200)
        pack = json.loads(raw)
        qid, claim, lamports = pack["quote_id"], pack["claim_token"], int(pack["lamports"])
        self.assertIn(qid, pack["memo"])

        sig = "5QuoteBoundSolPay888888888888888888888888888888888888888888888888"
        self.rpc.register_sol_tx(sig, 0.0, memo=pack["memo"], lamports_exact=lamports)

        # Third party who only knows the on-chain signature cannot redeem it
        st_bad, _, raw_bad = self._req(f"/api/pro/dossier?token={TRAP_MINT}", headers={"X-Payment-Signature": sig})
        self.assertEqual(st_bad, 402)
        self.assertIn("different checkout session", json.loads(raw_bad)["error"])

        # SOL price moves after the quote: buyer who paid the exact quoted lamports still unlocks
        self.store.cache_set("sol_px_live", 40.0, ttl_sec=60)
        st_ok, _, raw_ok = self._req(
            f"/api/pro/dossier?token={TRAP_MINT}",
            headers={"X-Payment-Signature": sig, "X-Payment-Claim": claim},
        )
        self.assertEqual(st_ok, 200)
        dos = json.loads(raw_ok)
        self.assertEqual(dos["billing"]["auth_mode"], "x402_sol")
        ladder = dos["exit_slippage_ladder"]
        self.assertEqual(len(ladder), 4)
        self.assertTrue(all(l["method"] == "jupiter_live" for l in ladder))
        self.assertAlmostEqual(ladder[0]["est_slippage_pct"], 3.0, delta=0.2)
        self.assertIsNotNone(dos["top1_whale_pct"])

    def test_21_x402_v2_payai_facilitator_settlement_and_replay_guard(self) -> None:
        fac_calls: list[str] = []
        settled_sig = "5PayAiFacilitatorSettledTxSignature7777777777777777777777777777777"

        def _fake_facilitator(endpoint: str, body: dict[str, Any]) -> dict[str, Any]:
            fac_calls.append(endpoint)
            self.assertEqual(body["paymentRequirements"]["payTo"], TEST_MERCHANT)
            self.assertEqual(body["paymentRequirements"]["amount"], "20000")
            self.assertNotIn("maxAmountRequired", body["paymentRequirements"])
            if endpoint == "/verify":
                return {"isValid": True, "payer": TEST_PAYER}
            if endpoint == "/settle":
                return {
                    "success": True,
                    "transaction": settled_sig,
                    "network": "solana:5eykt4UsFv8P8NJdTREpY1vzqKqZKvdp",
                    "payer": TEST_PAYER,
                }
            raise AssertionError(f"Unexpected endpoint {endpoint}")

        self.app.facilitator_post_fn = _fake_facilitator
        signed_payload = base64.b64encode(
            json.dumps(
                {
                    "x402Version": 2,
                    "scheme": "exact",
                    "network": "solana:5eykt4UsFv8P8NJdTREpY1vzqKqZKvdp",
                    "payload": {"transaction": "AQAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAABAA=="},
                }
            ).encode("utf-8")
        ).decode("ascii")

        st, hdrs, raw = self._req(
            "/api/pro/dossier?token=BONK&lang=en",
            headers={"PAYMENT-SIGNATURE": signed_payload},
        )
        self.assertEqual(st, 200)
        self.assertEqual(fac_calls, ["/verify", "/settle"])
        self.assertIn("payment-response", hdrs)
        settle_hdr = json.loads(base64.b64decode(hdrs["payment-response"]).decode("utf-8"))
        self.assertEqual(settle_hdr["transaction"], settled_sig)
        dos = json.loads(raw)
        self.assertEqual(dos["billing"]["auth_mode"], "x402_facilitator")

        # Replaying same settled signature via facilitator must be rejected
        st_rep, _, raw_rep = self._req(
            "/api/pro/dossier?token=BONK&lang=en",
            headers={"PAYMENT-SIGNATURE": signed_payload},
        )
        self.assertEqual(st_rep, 402)
        self.assertIn("Replay rejected", json.loads(raw_rep)["error"])

    def test_22_helius_lp_separation_burner_cluster_and_shared_funder_forensics(self) -> None:
        from alphagate.solana_pay import SolanaRPCClient

        mint_x = b58encode(b"\x55" * 32)
        lp_owner = b58encode(b"\x11" * 32)
        b1 = b58encode(b"\x21" * 32)
        b2 = b58encode(b"\x22" * 32)
        b3 = b58encode(b"\x23" * 32)
        mother_funder = b58encode(b"\x99" * 32)

        class _ForensicRPC(SolanaRPCClient):
            def __init__(self) -> None:
                super().__init__("http://127.0.0.1:1")

            def call(self, method: str, params: list[Any] | None = None) -> Any:
                params = params or []
                if method == "getAccountInfo":
                    return {
                        "value": {
                            "owner": "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA",
                            "data": {"parsed": {"info": {"decimals": 6, "supply": "1000000000", "mintAuthority": None, "freezeAuthority": None}}},
                        }
                    }
                if method == "getTokenLargestAccounts":
                    return {
                        "value": [
                            {"address": "ATA_LP", "amount": "520000000", "decimals": 6, "uiAmount": 520.0},
                            {"address": "ATA_B1", "amount": "40000000", "decimals": 6, "uiAmount": 40.0},
                            {"address": "ATA_B2", "amount": "35000000", "decimals": 6, "uiAmount": 35.0},
                            {"address": "ATA_B3", "amount": "30000000", "decimals": 6, "uiAmount": 30.0},
                        ]
                    }
                if method == "getMultipleAccounts":
                    keys = params[0]
                    if keys == ["ATA_LP", "ATA_B1", "ATA_B2", "ATA_B3"]:
                        return {
                            "value": [
                                {"data": {"parsed": {"info": {"owner": lp_owner}}}},
                                {"data": {"parsed": {"info": {"owner": b1}}}},
                                {"data": {"parsed": {"info": {"owner": b2}}}},
                                {"data": {"parsed": {"info": {"owner": b3}}}},
                            ]
                        }
                    return {
                        "value": [
                            {"owner": "pAMMBay6oceH9fJKBRHGP5D4bD4sWpmSwMn52FMfXEA", "lamports": 2_000_000},
                            {"owner": "11111111111111111111111111111111", "lamports": 15_000_000},
                            {"owner": "11111111111111111111111111111111", "lamports": 22_000_000},
                            {"owner": "11111111111111111111111111111111", "lamports": 18_000_000},
                        ]
                    }
                return None

        def _fake_helius_txs(wallet: str) -> list[dict[str, Any]]:
            return [
                {
                    "timestamp": time.time() - 3600,
                    "feePayer": wallet,
                    "nativeTransfers": [{"fromUserAccount": mother_funder, "toUserAccount": wallet, "amount": 20_000_000}],
                }
            ]

        eng = AlphaGateEngines(
            self.settings,
            self.store,
            rpc_client=_ForensicRPC(),
            market_fetcher=_mock_market_fetcher,
            swap_builder=_mock_swap_builder,
            quote_fetcher=_mock_quote_fetcher,
            helius_tx_fetcher=_fake_helius_txs,
        )
        prev = eng.quick_risk_preview(mint_x, lang="zh-TW")
        # 52% LP pool is excluded from non-LP whale concentration (4 + 3.5 + 3 = 10.5%)
        self.assertAlmostEqual(prev["top10_whales_pct"], 10.5, places=2)
        self.assertAlmostEqual(prev["lp_locked_pct"], 52.0, places=2)
        self.assertNotIn("whale_concentration_high", prev["risk_flag_keys"])
        # 3 low-SOL (<0.08 SOL) EOA burners holding >= 1% trigger burner_cluster_suspected!
        self.assertIn("burner_cluster_suspected", prev["risk_flag_keys"])

        dos = eng.full_trap_dossier(mint_x, lang="zh-TW")
        self.assertTrue(dos["insider_forensics"]["shared_funder_detected"])
        self.assertIn("shared_funder_cluster", dos["risk_flag_keys"])
        self.assertEqual(dos["top10_whales"][0]["entity_label"], "PumpSwap AMM LP")
        self.assertEqual(dos["top10_whales"][1]["funded_by"], mother_funder)

    def test_23_partner_affiliate_links_and_tg_group_setref_revshare(self) -> None:
        from alphagate.public_tg_bot import PublicTelegramCheckBot

        self.settings.gmgn_ref_code = "agmain"
        self.settings.trojan_ref_code = "r-agtrojan"
        bonk_mint = KNOWN_TOKENS["BONK"]["mint"]

        rep = self.engines.quick_risk_preview("BONK", lang="zh-TW")
        pl = rep["partner_links"]
        self.assertEqual(pl["gmgn_web_url"], f"https://gmgn.ai/sol/token/agmain_{bonk_mint}")
        self.assertTrue(pl["trojan_tg_url"].startswith("https://t.me/solana_trojanbot?start=r-agtrojan-"))
        self.assertLessEqual(len(pl["trojan_tg_url"].split("start=", 1)[1]), 64)

        sent: list[tuple[Any, str, Any]] = []
        is_admin = False
        bot = PublicTelegramCheckBot(
            self.settings,
            self.engines,
            sender_fn=lambda cid, txt, mk: (sent.append((cid, txt, mk)) or True),
            store=self.store,
            admin_checker_fn=lambda cid, uid: is_admin,
        )

        # Non-admin cannot setref in group
        r_deny = bot.handle_update(
            {"message": {"message_id": 10, "chat": {"id": -100999, "type": "supergroup"}, "from": {"id": 42}, "text": "/setref gmgn=grp123"}}
        )
        self.assertEqual(r_deny["action"], "setref_denied")

        # Group admin sets both gmgn and trojan -> 50/50 split alternates by message_id parity
        is_admin = True
        r_ok = bot.handle_update(
            {"message": {"message_id": 11, "chat": {"id": -100999, "type": "supergroup"}, "from": {"id": 77}, "text": "/setref gmgn=grpGMGN trojan=grpTROJ"}}
        )
        self.assertEqual(r_ok["action"], "setref_saved")

        sent.clear()
        bot.handle_update(
            {"message": {"message_id": 12, "chat": {"id": -100999, "type": "supergroup"}, "from": {"id": 88, "language_code": "zh-HK"}, "text": f"Check {bonk_mint}"}}
        )
        kb_even = json.dumps(sent[-1][2])
        self.assertIn("grpGMGN_", kb_even)
        self.assertIn("r-agtrojan-", kb_even)

        sent.clear()
        bot.handle_update(
            {"message": {"message_id": 13, "chat": {"id": -100999, "type": "supergroup"}, "from": {"id": 88, "language_code": "zh-HK"}, "text": f"Check {bonk_mint}"}}
        )
        kb_odd = json.dumps(sent[-1][2])
        self.assertIn("agmain_", kb_odd)
        self.assertIn("r-grpTROJ-", kb_odd)

    def test_24_ata_derivation_wsol_init_endpoint_and_api_storefront(self) -> None:
        from alphagate.solana_pay import derive_associated_token_address

        # Verified against live Solana Mainnet merchant USDC ATA
        derived = derive_associated_token_address(
            "8driCdnn9QPkdvXUuUoW4sQpFv8uhs2wMWv5xWjCwpTq",
            "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v",
        )
        self.assertEqual(derived, "Ep4jXoygLPeFLtdQyNoVK5Ug4de9Jq1ijgfJhsuukYyN")

        # When WSOL ATA does not exist yet, /api/pay/build-wsol-ata-tx returns unsigned CreateIdempotent tx
        orig_find = self.rpc.find_token_account
        self.rpc.find_token_account = lambda owner, mint: None  # type: ignore[assignment]
        try:
            st, _, raw = self._req("/api/pay/build-wsol-ata-tx", method="POST", body={"payer": TEST_PAYER})
            self.assertEqual(st, 200)
            res = json.loads(raw)
            self.assertFalse(res["already_initialized"])
            self.assertTrue(res["transaction"])
            self.assertEqual(res["wsol_ata"], derive_associated_token_address(TEST_MERCHANT, KNOWN_TOKENS["SOL"]["mint"]))
        finally:
            self.rpc.find_token_account = orig_find  # type: ignore[assignment]

        # Storefront index.html exposes the Developer API Key & x402 modal
        st_idx, _, raw_idx = self._req("/")
        self.assertEqual(st_idx, 200)
        html_s = raw_idx.decode("utf-8")
        self.assertIn("api-storefront-modal", html_s)
        self.assertIn("btn-open-api-modal", html_s)

    def test_25_multiwallet_metamask_storefront_and_raw_tx_relay(self) -> None:
        # 1. /api/solana/send-raw-tx rejects empty or malformed base64 payloads
        st_empty, _, _ = self._req("/api/solana/send-raw-tx", method="POST", body={})
        self.assertEqual(st_empty, 400)
        st_bad, _, _ = self._req("/api/solana/send-raw-tx", method="POST", body={"signed_tx_b64": "not-valid-b64!!!"})
        self.assertEqual(st_bad, 400)
        st_short, _, _ = self._req(
            "/api/solana/send-raw-tx",
            method="POST",
            body={"signed_tx_b64": base64.b64encode(b"\x01\x02").decode("ascii")},
        )
        self.assertEqual(st_short, 400)

        # 2. Valid signed transaction bytes relay cleanly through Helius/RPC sendTransaction
        dummy_signed = base64.b64encode(b"\x01" + (b"\x22" * 120)).decode("ascii")
        st_ok, _, raw_ok = self._req(
            "/api/solana/send-raw-tx",
            method="POST",
            body={"signed_tx_b64": dummy_signed},
        )
        self.assertEqual(st_ok, 200)
        ok_data = json.loads(raw_ok)
        self.assertTrue(ok_data["ok"])
        self.assertEqual(ok_data["signature"], "5MockRelayedSolanaTxSig111111111111111111111111111111111111111111")
        self.assertIn("solscan.io/tx/", ok_data["solscan_url"])

        # 3. Storefront exposes multi-wallet picker modal & Wallet Standard + MetaMask bridge
        _, _, raw_idx = self._req("/")
        self.assertIn("wallet-picker-modal", raw_idx.decode("utf-8"))
        st_js, _, raw_js = self._req("/static/app.js")
        self.assertEqual(st_js, 200)
        js_txt = raw_js.decode("utf-8")
        self.assertIn("wallet-standard:app-ready", js_txt)
        self.assertIn("MetaMask", js_txt)
        self.assertIn("encodeBase58", js_txt)

    def test_26_openapi_and_bazaar_discovery_schema(self) -> None:
        st_fav, _, raw_fav = self._req("/favicon.ico")
        self.assertEqual(st_fav, 200)
        self.assertGreater(len(raw_fav), 100)

        st_oa, _, raw_oa = self._req("/openapi.json")
        self.assertEqual(st_oa, 200)
        oa = json.loads(raw_oa)
        self.assertEqual(oa["openapi"], "3.1.0")
        self.assertIn("/api/pro/dossier", oa["paths"])
        self.assertIn("/api/pro/batch-audit", oa["paths"])
        self.assertIn("x-payment-info", oa["paths"]["/api/pro/batch-audit"]["post"])
        self.assertIn("x-payment-info", oa["paths"]["/api/pro/dossier"]["get"])
        self.assertEqual(
            oa["paths"]["/api/pro/dossier"]["get"]["responses"]["200"]["content"]["application/json"]["schema"]["type"],
            "object",
        )

        st_402, _, raw_402 = self._req("/api/pro/dossier?token=BONK")
        self.assertEqual(st_402, 402)
        chal = json.loads(raw_402)
        self.assertIn("extensions", chal)
        self.assertIn("bazaar", chal["extensions"])
        self.assertIn("schema", chal["extensions"]["bazaar"])

    def test_27_bundler_metadata_uri_fingerprint_detection(self) -> None:
        from alphagate.solana_pay import SolanaRPCClient

        bundler_mint = b58encode(b"\x66" * 32)

        class _BundlerRPC(SolanaRPCClient):
            def __init__(self) -> None:
                super().__init__("http://127.0.0.1:1")

            def call(self, method: str, params: list[Any] | None = None) -> Any:
                if method == "getAccountInfo":
                    return {
                        "value": {
                            "owner": "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb",
                            "data": {
                                "parsed": {
                                    "info": {
                                        "decimals": 6,
                                        "supply": "1000000000",
                                        "mintAuthority": None,
                                        "freezeAuthority": None,
                                        "extensions": [
                                            {
                                                "extension": "tokenMetadata",
                                                "state": {"uri": "https://meta.uxento.io/data/abc-123"},
                                            }
                                        ],
                                    }
                                }
                            },
                        }
                    }
                if method == "getTokenLargestAccounts":
                    return {"value": [{"address": "ATA1", "amount": "50000000", "decimals": 6, "uiAmount": 50.0}]}
                return None

        eng = AlphaGateEngines(
            self.settings,
            self.store,
            rpc_client=_BundlerRPC(),
            market_fetcher=_mock_market_fetcher,
            swap_builder=_mock_swap_builder,
            quote_fetcher=_mock_quote_fetcher,
        )
        rep = eng.quick_risk_preview(bundler_mint, lang="zh-TW")
        self.assertEqual(rep["bundler_host"], "uxento.io")
        self.assertIn("bundler_launcher_detected", rep["risk_flag_keys"])
        self.assertLessEqual(rep["safety_score"], 90)

    def test_28_self_serve_spotlight_boost_eligibility_guard_and_purchase(self) -> None:
        # 1. Trap token is ineligible (403 on purchase, eligible=False on check)
        st_bad, _, raw_bad = self._req(f"/api/boost/check?token={TRAP_MINT}")
        self.assertEqual(st_bad, 200)
        self.assertFalse(json.loads(raw_bad)["eligible"])

        st_rej, _, _ = self._req(
            "/api/boost/purchase",
            method="POST",
            body={"token": TRAP_MINT, "tx_signature": "5BoostTrapRejectSig111111111111111111111111111111111111111111"},
        )
        self.assertEqual(st_rej, 403)

        # 2. Safe verified BONK is eligible -> build quote + pay + appears #1 in /api/seo/trending
        bonk_mint = KNOWN_TOKENS["BONK"]["mint"]
        st_ok, _, raw_ok = self._req(f"/api/boost/check?token={bonk_mint}")
        self.assertEqual(st_ok, 200)
        elig = json.loads(raw_ok)
        self.assertTrue(elig["eligible"])
        self.assertEqual(elig["boost_price_usdc"], 5.0)

        st_tx, _, raw_tx = self._req(
            "/api/pay/build-tx",
            method="POST",
            body={"plan": "spotlight_boost", "currency": "SOL", "payer": TEST_PAYER},
        )
        self.assertEqual(st_tx, 200)
        tx_pack = json.loads(raw_tx)
        self.assertEqual(tx_pack["amount_usdc"], 5.0)

        boost_sig = "5BoostValidSolPaymentSig22222222222222222222222222222222222222"
        self.rpc.register_sol_tx(boost_sig, 0.0, memo=tx_pack["memo"], lamports_exact=int(tx_pack["lamports"]))

        st_buy, _, raw_buy = self._req(
            "/api/boost/purchase",
            method="POST",
            headers={"X-Payment-Claim": tx_pack["claim_token"]},
            body={"token": bonk_mint, "tx_signature": boost_sig},
        )
        self.assertEqual(st_buy, 200)
        buy_res = json.loads(raw_buy)
        self.assertTrue(buy_res["ok"])
        self.assertTrue(buy_res["boost"]["is_boosted"])

        # Appears first in spotlight_tokens
        st_tr, _, raw_tr = self._req("/api/seo/trending")
        self.assertEqual(st_tr, 200)
        spots = json.loads(raw_tr)["spotlight_tokens"]
        self.assertEqual(spots[0]["mint"], bonk_mint)
        self.assertTrue(spots[0]["is_boosted"])

    def test_29_telegram_watchlist_commands_callbacks_and_rug_drop_alerts(self) -> None:
        from alphagate.public_tg_bot import PublicTelegramCheckBot, format_tg_report_card

        bonk_mint = KNOWN_TOKENS["BONK"]["mint"]
        self.settings.gmgn_ref_code = "kuRAWlRb"

        # 1. Report card includes Watch Rug / LP Drop Alert callback button
        rep = self.engines.quick_risk_preview("BONK", lang="zh-TW")
        _, mk = format_tg_report_card(rep, "zh-TW", self.settings.public_base_url)
        self.assertIn(f"watch:{bonk_mint}", json.dumps(mk))

        sent: list[tuple[Any, str, Any]] = []
        bot = PublicTelegramCheckBot(
            self.settings,
            self.engines,
            sender_fn=lambda cid, txt, m: (sent.append((cid, txt, m)) or True),
            store=self.store,
        )

        # 2. Callback query watch:<mint> subscribes user
        r_cb = bot.handle_update(
            {
                "callback_query": {
                    "id": "cb_1",
                    "from": {"id": 9001, "language_code": "zh-HK"},
                    "message": {"chat": {"id": 9001, "type": "private"}},
                    "data": f"watch:{bonk_mint}",
                }
            }
        )
        self.assertEqual(r_cb["action"], "cb_watch")
        self.assertTrue(r_cb["ok"])
        self.assertEqual(len(self.store.list_chat_watches(9001)), 1)

        # 3. /watchlist command lists the watched token
        sent.clear()
        r_wl = bot.handle_update(
            {"message": {"message_id": 21, "chat": {"id": 9001, "type": "private"}, "from": {"id": 9001}, "text": "/watchlist"}}
        )
        self.assertEqual(r_wl["count"], 1)
        self.assertIn("BONK", sent[-1][1])

        # 4. Simulate 60% LP drop -> sweep sends emergency alert with GMGN kuRAWlRb & Emergency Sell link
        self.store.cache_set(
            f"pool:{bonk_mint}",
            {
                "symbol": "BONK",
                "name": "Bonk",
                "price_usd": 0.000010,
                "tvl_usd": 5_000_000.0,
                "volume_24h_usd": 9_500_000.0,
                "buys_24h": 100,
                "sells_24h": 900,
                "pool_address": "PoolSafe111",
                "data_source": "live",
            },
            ttl_sec=60.0,
        )
        sent.clear()
        sweep = bot.run_watchlist_alert_sweep()
        self.assertEqual(sweep["alerts_sent"], 1)
        alert_txt, alert_mk = sent[-1][1], json.dumps(sent[-1][2])
        self.assertIn("Pool TVL dropped", alert_txt)
        self.assertIn("side=SELL", alert_mk)
        self.assertIn(f"kuRAWlRb_{bonk_mint}", alert_mk)

        # 5. /unwatch removes it
        r_un = bot.handle_update(
            {"message": {"message_id": 22, "chat": {"id": 9001, "type": "private"}, "from": {"id": 9001}, "text": "/unwatch BONK"}}
        )
        self.assertEqual(r_un["removed"], 1)
        self.assertEqual(len(self.store.list_chat_watches(9001)), 0)

    def test_30_http_head_support_and_boost_unverified_retry_and_reason(self) -> None:
        # 1. HEAD /favicon.ico returns 200 with image/x-icon, positive Content-Length, and empty body
        st_fav, hdr_fav, body_fav = self._req("/favicon.ico", method="HEAD")
        self.assertEqual(st_fav, 200)
        self.assertEqual(hdr_fav.get("content-type"), "image/x-icon")
        self.assertGreater(int(hdr_fav.get("content-length") or 0), 0)
        self.assertEqual(body_fav, b"")

        # 2. HEAD /openapi.json returns 200 with positive Content-Length and empty body
        st_oa, hdr_oa, body_oa = self._req("/openapi.json", method="HEAD")
        self.assertEqual(st_oa, 200)
        self.assertGreater(int(hdr_oa.get("content-length") or 0), 100)
        self.assertEqual(body_oa, b"")

        # 3. Unverified RPC state gives an accurate RPC-busy reason rather than "scored 70/100"
        self.rpc.fail_whales = True
        st_b1, _, raw_b1 = self._req("/api/boost/check?token=BONK")
        self.assertEqual(st_b1, 200)
        res_b1 = json.loads(raw_b1)
        self.assertFalse(res_b1["eligible"])
        self.assertIn("Temporarily unable to verify", res_b1["reason"])
        self.assertIn("whales_verified", res_b1["reason"])

        # 4. Once RPC recovers, check_boost_eligibility evicts the stale unverified cache and passes
        self.rpc.fail_whales = False
        st_b2, _, raw_b2 = self._req("/api/boost/check?token=BONK")
        self.assertEqual(st_b2, 200)
        res_b2 = json.loads(raw_b2)
        self.assertTrue(res_b2["eligible"])
        self.assertGreaterEqual(res_b2["safety_score"], 70)

    def test_31_dual_x_and_tg_safety_card_formatter_ui(self) -> None:
        st_js, _, raw_js = self._req("/static/app.js")
        self.assertEqual(st_js, 200)
        js_txt = raw_js.decode("utf-8")
        for needle in (
            "buildXSafetyCard",
            "buildTgSafetyCard",
            "btn-share-x",
            "btn-share-card",
            "share-card-preview",
            "xWeightedLen",
        ):
            self.assertIn(needle, js_txt)

        st_css, _, raw_css = self._req("/static/styles.css")
        self.assertEqual(st_css, 200)
        css_txt = raw_css.decode("utf-8")
        self.assertIn(".share-preview-box", css_txt)
        self.assertIn(".x-card-btn", css_txt)

    def test_32_copycat_impersonator_dead_pool_and_dollar_ticker_resolution(self) -> None:
        # 1. Leading $ ticker query resolves cleanly
        st_sym, _, raw_sym = self._req("/api/free/quick-audit?token=%24BONK&lang=zh-TW")
        self.assertEqual(st_sym, 200)
        self.assertEqual(json.loads(raw_sym)["symbol"], "BONK")

        # 2. Seed canonical AgenC + fake micro-pool AGENC (3Crcy9aon...)
        canon_mint = "5yC9BM8KUsJTPbWPLfA2N8qH1s9V8DQ3Vcw1G6Jdpump"
        fake_mint = "3Crcy9aonL9pnu7TULJfzAzLwANcQkw3wiqyLAXMr9zV"
        self.store.upsert_discovered_tokens(
            [
                {
                    "mint": canon_mint,
                    "symbol": "AgenC",
                    "name": "AgenC",
                    "price_usd": 0.0032,
                    "tvl_usd": 223600.0,
                    "volume_24h_usd": 4970000.0,
                }
            ]
        )
        self.store.cache_set(
            f"pool:{fake_mint}",
            {
                "symbol": "AGENC",
                "name": "AgenC Capital",
                "price_usd": 0.000011,
                "tvl_usd": 22380.0,
                "volume_24h_usd": 805.0,
                "buys_24h": 8,
                "sells_24h": 6,
                "pool_address": "PoolFake111",
                "data_source": "live",
            },
            ttl_sec=60.0,
        )

        st_fk, _, raw_fk = self._req(f"/api/free/quick-audit?token={fake_mint}&lang=zh-TW")
        self.assertEqual(st_fk, 200)
        rep = json.loads(raw_fk)
        self.assertEqual(rep["risk_flag_keys"][0], "copycat_impersonator")
        self.assertIn("dead_illiquid_pool", rep["risk_flag_keys"])
        self.assertIn("high_exit_slippage", rep["risk_flag_keys"])
        self.assertLessEqual(rep["safety_score"], 35)
        self.assertEqual(rep["swap_guard"], "BLOCK")
        self.assertEqual(rep["canonical_token"]["mint"], canon_mint)

    def test_33_payai_strict_v2_and_v1_requirements_and_probe_vs_fail_alerts(self) -> None:
        from alphagate.notifier import OwnerTelegramNotifier

        sent_msgs: list[str] = []
        self.app.notifier = OwnerTelegramNotifier(self.settings, sender_fn=lambda txt: (sent_msgs.append(txt) or True))
        user_hdr = {"X-Forwarded-For": "198.51.100.88", "User-Agent": "x402-agent/2.0"}

        # 1. Unpaid GET /api/pro/clmm-range sends x402 API 詢價 (not 付款結算失敗)
        st_probe, _, _ = self._req("/api/pro/clmm-range?token=SOL", headers=user_hdr)
        self.assertEqual(st_probe, 402)
        self.assertIn("x402 API 詢價", sent_msgs[-1])

        # 2. Standard @x402/core V2 payload (network inside accepted.network) passes strict V2 requirements
        seen_reqs: list[dict[str, Any]] = []

        def _strict_fac(endpoint: str, body: dict[str, Any]) -> dict[str, Any]:
            seen_reqs.append(dict(body["paymentRequirements"]))
            if endpoint == "/verify":
                return {"isValid": True, "payer": TEST_PAYER}
            return {
                "success": True,
                "transaction": "5StrictV2Sig" + ("1" * 76),
                "network": body["paymentRequirements"]["network"],
                "payer": TEST_PAYER,
            }

        self.app.facilitator_post_fn = _strict_fac
        v2_core_hdr = base64.b64encode(
            json.dumps(
                {
                    "x402Version": 2,
                    "accepted": {
                        "scheme": "exact",
                        "network": "solana:5eykt4UsFv8P8NJdTREpY1vzqKqZKvdp",
                        "amount": "10000",
                    },
                    "payload": {"transaction": "AAAA"},
                }
            ).encode("utf-8")
        ).decode("ascii")
        st_v2, _, _ = self._req("/api/pro/clmm-range?token=SOL", headers={**user_hdr, "PAYMENT-SIGNATURE": v2_core_hdr})
        self.assertEqual(st_v2, 200)
        self.assertEqual(seen_reqs[0]["amount"], "10000")
        self.assertNotIn("maxAmountRequired", seen_reqs[0])
        self.assertIn("真錢入帳", sent_msgs[-1])

        # 3. V1 payload sends maxAmountRequired (without V2 amount)
        seen_reqs.clear()
        self.app.facilitator_post_fn = lambda ep, body: (
            (seen_reqs.append(dict(body["paymentRequirements"])) or {"isValid": True, "payer": TEST_PAYER})
            if ep == "/verify"
            else {"success": True, "transaction": "5StrictV1Sig" + ("2" * 76), "network": "solana", "payer": TEST_PAYER}
        )
        v1_hdr = base64.b64encode(
            json.dumps({"x402Version": 1, "scheme": "exact", "network": "solana", "payload": {"transaction": "AAAA"}}).encode("utf-8")
        ).decode("ascii")
        st_v1, _, _ = self._req("/api/pro/clmm-range?token=SOL", headers={**user_hdr, "X-PAYMENT": v1_hdr})
        self.assertEqual(st_v1, 200)
        self.assertEqual(seen_reqs[0]["maxAmountRequired"], "10000")
        self.assertNotIn("amount", seen_reqs[0])

        # 4. Failed payment credential sends 付款結算失敗 with exact facilitator reason
        self.app.facilitator_post_fn = lambda ep, body: {"isValid": False, "invalidMessage": "insufficient_funds"}
        st_fail, _, raw_fail = self._req("/api/pro/clmm-range?token=SOL", headers={**user_hdr, "PAYMENT-SIGNATURE": v2_core_hdr})
        self.assertEqual(st_fail, 402)
        self.assertIn("insufficient_funds", json.loads(raw_fail)["error"])
        self.assertIn("付款結算失敗", sent_msgs[-1])
        self.assertIn("insufficient_funds", sent_msgs[-1])

    def test_34_legacy_cleanup_pure_v2_header_clmm_schema_bigint_swap_and_db_prune(self) -> None:
        from alphagate.solana_pay import extract_payment_signature

        # 1. PAYMENT-REQUIRED header uses pure x402 V2 accepts (no legacy V1 maxAmountRequired), body retains V1 field
        st402, hdrs402, raw402 = self._req("/api/pro/clmm-range?token=SOL")
        self.assertEqual(st402, 402)
        hdr_obj = json.loads(base64.b64decode(hdrs402["payment-required"]).decode("utf-8"))
        self.assertEqual(hdr_obj["accepts"][0]["amount"], "10000")
        self.assertNotIn("maxAmountRequired", hdr_obj["accepts"][0])
        body_obj = json.loads(raw402)
        self.assertEqual(body_obj["accepts"][0]["maxAmountRequired"], "10000")

        # 2. extract_payment_signature never leaks raw base64 JSON blobs to Solana RPC
        b64_blob = base64.b64encode(b'{"x402Version":2,"payload":{"transaction":"AAAA"}}').decode("ascii")
        self.assertIsNone(extract_payment_signature({"X-PAYMENT": b64_blob}))

        # 3. OpenAPI /api/pro/clmm-range schema & /.well-known/mcp.json CAIP-2 network match real implementation
        st_oa, _, raw_oa = self._req("/openapi.json")
        self.assertEqual(st_oa, 200)
        clmm_props = json.loads(raw_oa)["paths"]["/api/pro/clmm-range"]["get"]["responses"]["200"]["content"]["application/json"]["schema"]["properties"]
        self.assertIn("optimal_range", clmm_props)
        self.assertIn("frontier", clmm_props)
        self.assertNotIn("ranges", clmm_props)

        st_mcp, _, raw_mcp = self._req("/.well-known/mcp.json")
        self.assertEqual(st_mcp, 200)
        self.assertEqual(json.loads(raw_mcp)["payment"]["network"], "solana:5eykt4UsFv8P8NJdTREpY1vzqKqZKvdp")

        # 4. POST /api/actions/subscribe returns valid signable Blink transaction + Action headers
        st_sub, hdrs_sub, raw_sub = self._req(
            "/api/actions/subscribe?plan=credit_pack",
            method="POST",
            body={"account": TEST_PAYER},
        )
        self.assertEqual(st_sub, 200)
        self.assertEqual(hdrs_sub.get("x-action-version"), "2.1.3")
        self.assertTrue(bool(json.loads(raw_sub).get("transaction")))

        # 5. POST /api/swap/build accepts BigInt-scale string input_amount_raw without JS Number overflow
        st_sw, _, _ = self._req(
            "/api/swap/build",
            method="POST",
            body={
                "input_token": KNOWN_TOKENS["BONK"]["mint"],
                "output_token": "SOL",
                "input_amount_raw": "99999999999999999",
                "user_public_key": TEST_PAYER,
            },
        )
        self.assertEqual(st_sw, 200)

        # 6. store.prune_expired deletes expired cache & old rate-limit days while preserving today
        self.store.cache_set("temp_expired_key", {"x": 1}, ttl_sec=5.0)
        conn = self.store._connect()
        try:
            conn.execute("UPDATE api_cache SET expires_at = ? WHERE cache_key = ?", (time.time() - 10.0, "temp_expired_key"))
            conn.execute("INSERT OR REPLACE INTO free_rate_limits (ip_day, count) VALUES ('1.2.3.4:2020-01-01', 3)")
        finally:
            conn.close()
        pruned = self.store.prune_expired()
        self.assertGreaterEqual(pruned["pruned_cache"], 1)
        self.assertGreaterEqual(pruned["pruned_rate_limits"], 1)

    def test_35_gasless_x402_tx_builder_autopost_ranking_and_hidden_merchant_ui(self) -> None:
        from alphagate.social_autopost import SocialAutoPoster
        from alphagate.solana_pay import b58decode

        fake_bh = b58encode(b"\x19" * 32)
        fee_payer = self.settings.effective_x402_fee_payer
        self.app.facilitator_supported_fn = lambda: {
            "kinds": [
                {
                    "x402Version": 2,
                    "scheme": "exact",
                    "network": self.settings.x402_caip2_network,
                    "extra": {"feePayer": fee_payer, "recentBlockhash": fake_bh},
                }
            ]
        }

        # 1. Rejects self-payment (merchant wallet sending to itself)
        st_self, _, raw_self = self._req(
            "/api/x402/build-gasless-tx",
            method="POST",
            body={"payer": self.settings.effective_merchant_wallet, "endpoint": "/api/pro/clmm-range"},
        )
        self.assertEqual(st_self, 400)
        self.assertEqual(json.loads(raw_self).get("code"), "SELF_WALLET")

        # 2. Builds valid 2-signer PayAI gasless USDC transaction with distinct tx bytes per call
        st_g1, _, raw_g1 = self._req(
            "/api/x402/build-gasless-tx",
            method="POST",
            body={"payer": TEST_PAYER, "endpoint": "/api/pro/clmm-range"},
        )
        self.assertEqual(st_g1, 200)
        g1 = json.loads(raw_g1)
        self.assertTrue(g1["ok"])
        self.assertEqual(g1["amount_raw"], "10000")
        self.assertEqual(g1["fee_payer"], fee_payer)
        self.assertEqual(g1["accepted"]["amount"], "10000")
        self.assertEqual(g1["accepted"]["extra"]["feePayer"], fee_payer)

        tx_bytes = base64.b64decode(g1["transaction"])
        self.assertEqual(tx_bytes[0], 2)  # 2 signature slots
        self.assertEqual(tx_bytes[1:129], b"\x00" * 128)
        msg = tx_bytes[129:]
        self.assertEqual(list(msg[:3]), [2, 1, 3])  # header: 2 signers (1 ro), 3 ro unsigned
        self.assertEqual(msg[3], 7)  # 7 account keys
        self.assertEqual(msg[4:36], b58decode(fee_payer))
        self.assertEqual(msg[36:68], b58decode(TEST_PAYER))

        # Dossier endpoint quotes 0.02 USDC (20000 raw)
        st_dos, _, raw_dos = self._req(
            "/api/x402/build-gasless-tx",
            method="POST",
            body={"payer": TEST_PAYER, "endpoint": "/api/pro/dossier"},
        )
        self.assertEqual(st_dos, 200)
        self.assertEqual(json.loads(raw_dos)["amount_raw"], "20000")

        # Repeated calls for same endpoint yield distinct tx bytes (varied CU limit nonce)
        tx_set = {g1["transaction"]}
        for _ in range(4):
            _, _, r_next = self._req(
                "/api/x402/build-gasless-tx",
                method="POST",
                body={"payer": TEST_PAYER, "endpoint": "/api/pro/clmm-range"},
            )
            tx_set.add(json.loads(r_next)["transaction"])
        self.assertGreaterEqual(len(tx_set), 3)

        # 3. Autopost candidate ranker prefers high-volume / flagged token over quiet token
        x_posts: list[str] = []
        poster = SocialAutoPoster(
            self.settings,
            self.store,
            self.engines,
            x_poster_fn=lambda txt: (x_posts.append(txt) or True),
        )
        quiet_mint = KNOWN_TOKENS["BONK"]["mint"]
        self.store.cache_delete(f"autoposted:{quiet_mint}")
        self.store.cache_delete(f"autoposted:{TRAP_MINT}")
        self.store.cache_delete("autoposted_sym:BONK")
        self.store.cache_delete("autoposted_sym:RUGX")
        orig_pick = self.engines.pick_spotlight_tokens
        try:
            self.engines.pick_spotlight_tokens = lambda limit=12: [  # type: ignore[assignment]
                {"mint": quiet_mint, "symbol": "BONK", "name": "Bonk", "is_new_pool": False, "volume_24h_usd": 9_500_000.0},
                {"mint": TRAP_MINT, "symbol": "RUGX", "name": "Rug Trap", "is_new_pool": True, "volume_24h_usd": 480_000.0},
            ]
            res_post = poster.post_next_spotlight()
        finally:
            self.engines.pick_spotlight_tokens = orig_pick  # type: ignore[assignment]
        self.assertTrue(res_post["posted"])
        self.assertEqual(res_post["mint"], TRAP_MINT)
        self.assertIn("TG Bot: AlphaGateSol_bot", x_posts[0])

        # 4. Public index.html hides merchant-only WSOL setup by default and exposes 1-click PayAI tester
        st_idx, _, raw_idx = self._req("/")
        self.assertEqual(st_idx, 200)
        html_txt = raw_idx.decode("utf-8")
        self.assertIn('id="btn-test-x402-gasless"', html_txt)
        self.assertIn('id="wsol-setup-details" class="hidden"', html_txt)

    def test_36_pipeline_d_blink_multi_action_dossier_links_dexscreener_harvest_and_radar_cron(self) -> None:
        from alphagate.public_tg_bot import format_tg_report_card
        from alphagate.social_autopost import (
            SocialAutoPoster,
            format_tg_channel_post,
            format_x_radar_links_reply,
        )
        from alphagate.trending_seo import harvest_trending_solana_tokens
        import scripts.radar_cron as radar_cron

        bonk_mint = KNOWN_TOKENS["BONK"]["mint"]

        # 1. GET /api/actions/swap exposes Solana Actions v2.1.3 SOL & USDC multi-action Blink + $0.02 Dossier note
        st_bget, hdrs_bget, raw_bget = self._req(f"/api/actions/swap?mint={bonk_mint}&lang=en")
        self.assertEqual(st_bget, 200)
        self.assertEqual(hdrs_bget.get("x-action-version"), "2.1.3")
        blink_meta = json.loads(raw_bget)
        actions = (blink_meta.get("links") or {}).get("actions") or []
        self.assertGreaterEqual(len(actions), 4)
        self.assertTrue(any("input_token=SOL&input_amount=0.1" in a.get("href", "") for a in actions))
        self.assertIn("unlock=1", blink_meta.get("description", ""))

        # POST /api/actions/swap supports SOL input_amount with 50 bps fee
        st_bpost, _, raw_bpost = self._req(
            f"/api/actions/swap?mint={bonk_mint}&input_token=SOL&input_amount=0.25&lang=en",
            method="POST",
            body={"account": TEST_PAYER},
        )
        self.assertEqual(st_bpost, 200)
        bpost_data = json.loads(raw_bpost)
        self.assertEqual(bpost_data["transaction"], "mock_tx_b64")
        self.assertIn("0.25 SOL -> BONK", bpost_data["message"])
        self.assertIn("50 bps", bpost_data["message"])

        # 2. TG channel card, TG bot report card, and X 1st-floor reply all include 50 bps Blink + $0.02 Dossier links
        rep_bonk = self.engines.quick_risk_preview("BONK", lang="en")
        _, ch_mk = format_tg_channel_post(rep_bonk, self.settings.public_base_url)
        ch_json = json.dumps(ch_mk)
        self.assertIn("dial.to/?action=solana-action:", ch_json)
        self.assertIn("unlock=1", ch_json)

        _, bot_mk = format_tg_report_card(rep_bonk, "zh-TW", self.settings.public_base_url)
        bot_json = json.dumps(bot_mk)
        self.assertIn("dial.to/?action=solana-action:", bot_json)
        self.assertIn("unlock=1", bot_json)

        x_rep = format_x_radar_links_reply(rep_bonk, self.settings.public_base_url)
        self.assertIn("dial.to/?action=solana-action:", x_rep)
        self.assertIn("unlock=1", x_rep)

        # 3. SocialAutoPoster reply link mode posts 1st-floor Blink+Dossier reply & blocks repeat symbol
        x_posts: list[str] = []
        self.settings.x_radar_link_mode = "reply"
        poster = SocialAutoPoster(
            self.settings,
            self.store,
            self.engines,
            x_poster_fn=lambda txt: (x_posts.append(txt) or True),
        )
        self.store.cache_delete(f"autoposted:{TRAP_MINT}")
        self.store.cache_delete("autoposted_sym:RUGX")
        orig_pick = self.engines.pick_spotlight_tokens
        try:
            self.engines.pick_spotlight_tokens = lambda limit=12: [  # type: ignore[assignment]
                {"mint": TRAP_MINT, "symbol": "RUGX", "name": "Rug Trap", "is_new_pool": True, "volume_24h_usd": 480_000.0}
            ]
            r_first = poster.post_next_spotlight()
            self.assertTrue(r_first["posted"])
            self.assertTrue(r_first["x_reply_ok"])
            self.assertEqual(len(x_posts), 2)
            self.assertIn("unlock=1", x_posts[1])

            # Another mint with same symbol RUGX is blocked by 3-day symbol dedup
            alt_mint = b58encode(b"\x77" * 32)
            self.engines.pick_spotlight_tokens = lambda limit=12: [  # type: ignore[assignment]
                {"mint": alt_mint, "symbol": "RUGX", "name": "Rug Trap Clone", "is_new_pool": True, "volume_24h_usd": 480_000.0}
            ]
            r_dup_sym = poster.post_next_spotlight()
            self.assertFalse(r_dup_sym["posted"])
        finally:
            self.engines.pick_spotlight_tokens = orig_pick  # type: ignore[assignment]
            self.settings.x_radar_link_mode = "bio"

        # 4. DexScreener boosted Solana harvester ingests new boosted pool alongside GeckoTerminal
        boost_mint = b58encode(b"\x66" * 32)
        def _mock_harvester_fetch(url: str) -> Any:
            if "token-boosts" in url:
                return [{"chainId": "solana", "tokenAddress": boost_mint}]
            if "tokens/v1/solana/" in url:
                return [
                    {
                        "chainId": "solana",
                        "baseToken": {"address": boost_mint, "symbol": "HYPER", "name": "Hyper Pump"},
                        "priceUsd": "0.0042",
                        "liquidity": {"usd": 64000.0},
                        "volume": {"h24": 310000.0},
                    }
                ]
            return {"data": [], "included": []}

        h_res = harvest_trending_solana_tokens(self.settings, self.store, fetcher=_mock_harvester_fetch)
        self.assertGreaterEqual(h_res["harvested"], 1)
        self.assertTrue(any(it["mint"] == boost_mint for it in self.store.list_discovered_tokens(limit=50)))

        # 5. Standalone scripts/radar_cron.py dry-run calls /api/free/quick-audit and emits Blink + Dossier URLs
        from unittest.mock import patch
        import urllib.parse as _up

        def _inmem_get_json(url: str, timeout: float = 12.0) -> Any:
            p = _up.urlparse(url)
            rel = p.path + (f"?{p.query}" if p.query else "")
            st_c, _, raw_c = self._req(rel)
            if st_c != 200:
                raise RuntimeError(f"HTTP {st_c}")
            return json.loads(raw_c)

        with patch.object(radar_cron, "_http_get_json", side_effect=_inmem_get_json):
            cron_res = radar_cron.run_radar_once(
                api_base=self.settings.public_base_url,
                settings=self.settings,
                store=self.store,
                token="BONK",
                lang="en",
                x_link_mode="reply",
                dry_run=True,
            )
        self.assertTrue(cron_res["ok"])
        self.assertEqual(cron_res["symbol"], "BONK")
        self.assertIn("dial.to/?action=solana-action:", cron_res["blink_dial_url"])
        self.assertIn("unlock=1", cron_res["dossier_unlock_url"])
        self.assertIn("unlock=1", cron_res["x_reply"])

    def test_37_automated_growth_jobs_indexnow_x_sniper_and_daily_digest(self) -> None:
        import urllib.parse as _up
        from alphagate.growth_jobs import (
            get_indexnow_key,
            run_daily_digest_job,
            run_x_sniper_job,
            submit_indexnow_batch,
        )
        from alphagate.notifier import OwnerTelegramNotifier

        # 1. IndexNow verification key file route & batch submission + dedup
        idx_key = get_indexnow_key(self.settings)
        self.assertEqual(len(idx_key), 32)
        st_k, _, raw_k = self._req(f"/{idx_key}.txt")
        self.assertEqual(st_k, 200)
        self.assertEqual(raw_k.decode("ascii"), idx_key)

        posted_batches: list[dict[str, Any]] = []
        idx_res1 = submit_indexnow_batch(
            self.settings,
            self.store,
            symbols=["BONK", "WIF"],
            poster_fn=lambda url, payload: (posted_batches.append(payload) or 202),
        )
        self.assertTrue(idx_res1["ok"])
        self.assertEqual(idx_res1["submitted_symbols"], 2)
        self.assertGreaterEqual(len(posted_batches[0]["urlList"]), 8)

        # Second call deduplicates already-submitted symbols
        idx_res2 = submit_indexnow_batch(
            self.settings,
            self.store,
            symbols=["BONK", "WIF"],
            poster_fn=lambda url, payload: 202,
        )
        self.assertEqual(idx_res2["submitted_symbols"], 0)

        # 2. Job 2: DexScreener Boosted X 1-Tap Pre-Filled Reply Sniper
        tg_msgs: list[str] = []
        notifier = OwnerTelegramNotifier(self.settings, sender_fn=lambda m: (tg_msgs.append(m) or True))

        def _mock_sniper_get(url: str) -> Any:
            if "token-boosts/latest" in url:
                return [
                    {
                        "chainId": "solana",
                        "tokenAddress": TRAP_MINT,
                        "links": [{"type": "twitter", "url": "https://x.com/hotdev/status/2134450304100041093"}],
                    }
                ]
            if "token-boosts/top" in url:
                return []
            p = _up.urlparse(url)
            rel = p.path + (f"?{p.query}" if p.query else "")
            st_q, _, raw_q = self._req(rel)
            if st_q != 200:
                raise RuntimeError(f"HTTP {st_q}")
            return json.loads(raw_q)

        sn1 = run_x_sniper_job(
            self.settings,
            self.store,
            notifier,
            api_base=self.settings.public_base_url,
            http_get_fn=_mock_sniper_get,
        )
        self.assertTrue(sn1["ok"])
        self.assertTrue(sn1["sent"])
        self.assertEqual(sn1["symbol"], "RUGX")
        self.assertIn("https://x.com/intent/tweet?in_reply_to=2134450304100041093&text=", sn1["intent_url"])
        self.assertIn("2 秒狙擊雷達", tg_msgs[-1])
        self.assertIsNotNone(notifier.last_reply_markup)
        btn_url = notifier.last_reply_markup["inline_keyboard"][0][0]["url"]
        decoded_reply = _up.unquote(btn_url.split("&text=", 1)[1])
        self.assertIn(TRAP_MINT, decoded_reply)
        self.assertNotIn("http", decoded_reply)  # Zero URLs inside pre-filled X reply to prevent X spam folding

        # Repeat run deduplicates already-alerted mint/tweet
        sn2 = run_x_sniper_job(
            self.settings,
            self.store,
            notifier,
            api_base=self.settings.public_base_url,
            http_get_fn=_mock_sniper_get,
        )
        self.assertFalse(sn2["sent"])

        # 3. Job 3: Nightly On-Chain Treasury & Traffic Digest with delta calculation
        self.store.kv_set("daily_digest_last", {"usdc": 42499.90, "wsol": 0.0, "sol": 0.0, "tg_members": 2, "ts": time.time() - 86400})
        self.store.claim_payment_signature(
            signature="5SigTest11111111111111111111111111111111111111111111111111111111",
            kind="x402_facilitator",
            payer=TEST_PAYER,
            amount_usdc=0.10,
            endpoint="/api/pro/clmm-range",
            lang="en",
        )
        dig = run_daily_digest_job(
            self.settings,
            self.store,
            self.rpc,
            notifier,
            tg_member_fetcher=lambda: 5,
        )
        self.assertTrue(dig["ok"])
        self.assertTrue(dig["sent"])
        self.assertAlmostEqual(dig["delta_usdc"], 0.10, places=2)
        self.assertIn("每日鏈上帳房", tg_msgs[-1])
        self.assertIn("+3", tg_msgs[-1])

    def test_38_owner_quiet_mode_expanded_bot_filter_and_autopost_timestamp(self) -> None:
        from alphagate.notifier import OwnerTelegramNotifier
        from alphagate.social_autopost import SocialAutoPoster

        sent: list[str] = []
        self.settings.owner_quiet_mode = True
        try:
            notifier = OwnerTelegramNotifier(self.settings, sender_fn=lambda m: (sent.append(m) or True))

            # 1. Expanded bot & Apple IP filters block crawlers/preview bots
            self.assertTrue(notifier._is_ignored_actor("17.166.22.237", "Mozilla/5.0"))
            self.assertTrue(notifier._is_ignored_actor("203.0.113.5", "Twitterbot/1.0"))
            self.assertTrue(notifier._is_ignored_actor("203.0.113.5", "SeznamBot/3.2"))
            self.assertTrue(notifier._is_ignored_actor("203.0.113.5", "TelegramBot (like TwitterBot)"))

            # 2. Quiet mode suppresses noisy page views, x402 probes & anonymous swap quotes
            notifier.notify_visitor_scan("BONK", "ALLOW", 95, "zh-TW", "203.0.113.9", "Mozilla/5.0 Chrome/120")
            notifier.notify_x402_quote_probe("/api/pro/clmm-range", 0.01, "en", "203.0.113.9", "python-httpx")
            notifier.notify_swap_intent("BONK", 50.0, 0.25, "en", "203.0.113.9", has_wallet=False)
            self.assertEqual(len(sent), 0)

            # 3. High-signal revenue, checkout, and wallet-connected swap alerts still fire
            notifier.notify_revenue("x402_facilitator", 0.02, TEST_PAYER, "/api/pro/dossier", "en")
            notifier.notify_checkout_intent("credit_pack", 10.0, "zh-TW", "203.0.113.9", "Mozilla/5.0 Chrome/120")
            notifier.notify_swap_intent("BONK", 50.0, 0.25, "en", "203.0.113.9", has_wallet=True)
            self.assertEqual(len(sent), 3)
            self.assertIn("真錢入帳", sent[0])
            self.assertIn("付費意圖", sent[1])
            self.assertIn("Swap 報價", sent[2])

            # 4. Autopost persists last_autopost_ts for restart cooldown protection
            poster = SocialAutoPoster(self.settings, self.store, self.engines, x_poster_fn=lambda t: True)
            self.store.cache_delete(f"autoposted:{TRAP_MINT}")
            self.store.cache_delete("autoposted_sym:RUGX")
            orig_pick = self.engines.pick_spotlight_tokens
            try:
                self.engines.pick_spotlight_tokens = lambda limit=12: [  # type: ignore[assignment]
                    {"mint": TRAP_MINT, "symbol": "RUGX", "name": "Rug Trap", "is_new_pool": True, "volume_24h_usd": 480_000.0}
                ]
                res = poster.post_next_spotlight()
            finally:
                self.engines.pick_spotlight_tokens = orig_pick  # type: ignore[assignment]
            self.assertTrue(res["posted"])
            st_ts = self.store.kv_get("last_autopost_ts")
            self.assertIsInstance(st_ts, dict)
            self.assertGreater(float(st_ts.get("ts") or 0.0), 0.0)
        finally:
            self.settings.owner_quiet_mode = False

    def test_39_seo_canonical_hreflang_trailing_slash_redirect_and_clean_sitemap(self) -> None:
        base = self.settings.public_base_url.rstrip("/")

        # 1. Root / has canonical=/ and hreflang links
        st_root, _, raw_root = self._req("/")
        self.assertEqual(st_root, 200)
        html_root = raw_root.decode("utf-8")
        self.assertIn('<html lang="en">', html_root)
        self.assertIn(f'<link rel="canonical" href="{base}/" />', html_root)
        self.assertIn(f'hreflang="zh-TW" href="{base}/zh-TW"', html_root)

        # 2. /zh-TW has localized lang, title, h1 & self-canonical
        st_tw, _, raw_tw = self._req("/zh-TW")
        self.assertEqual(st_tw, 200)
        html_tw = raw_tw.decode("utf-8")
        self.assertIn('<html lang="zh-TW">', html_tw)
        self.assertIn(f'<link rel="canonical" href="{base}/zh-TW" />', html_tw)
        self.assertIn("3 秒檢查 Solana 代幣安唔安全", html_tw)

        # 3. /en returns 200 with canonical=/ (no redirect loop) and /sitemap.xml omits duplicate /en
        st_en, _, raw_en = self._req("/en")
        self.assertEqual(st_en, 200)
        self.assertIn(f'<link rel="canonical" href="{base}/" />', raw_en.decode("utf-8"))

        st_sm, _, raw_sm = self._req("/sitemap.xml")
        self.assertEqual(st_sm, 200)
        sm_txt = raw_sm.decode("utf-8")
        self.assertIn(f"<loc>{base}/</loc>", sm_txt)
        self.assertIn(f"<loc>{base}/zh-TW</loc>", sm_txt)
        self.assertNotIn(f"<loc>{base}/en</loc>", sm_txt)

        # 4. Trailing slashes 301-redirect cleanly to canonical non-trailing-slash paths
        st_t1, hdrs_t1, _ = self._req("/zh-TW/")
        self.assertEqual(st_t1, 301)
        self.assertEqual(hdrs_t1.get("location"), "/zh-TW")

        st_t2, hdrs_t2, _ = self._req("/report/ko/BONK/")
        self.assertEqual(st_t2, 301)
        self.assertEqual(hdrs_t2.get("location"), "/report/ko/BONK")

        # 5. Leading-$ market symbol (e.g. $WIF) never breaks /report/<lang>/<TOKEN> canonical, hreflang, or brand link
        from alphagate.seo import render_seo_token_report_html, render_sitemap_xml

        html_wif = render_seo_token_report_html(
            {
                "symbol": "$WIF",
                "name": "dogwifhat",
                "mint": KNOWN_TOKENS["WIF"]["mint"],
                "safety_score": 90,
                "swap_guard": "ALLOW",
                "tvl_usd": 20_000_000.0,
                "price_usd": 2.1,
                "localized_summary": "WIF audit",
            },
            lang="en",
            base_url=base,
            url_token="WIF",
        )
        self.assertIn(f'<link rel="canonical" href="{base}/report/en/WIF" />', html_wif)
        self.assertIn(f'hreflang="ko" href="{base}/report/ko/WIF"', html_wif)
        self.assertIn('<a class="brand" href="/">', html_wif)
        self.assertNotIn("/report/en/$WIF", html_wif)
        sm_dedup = render_sitemap_xml(base, ["$WIF", "WIF", "BONK"])
        self.assertEqual(sm_dedup.count("/report/en/WIF<"), 1)

    def test_40_split_dead_pool_vs_thin_liquidity_headline_priority_and_sniper_tvl_floor(self) -> None:
        import urllib.parse as _up
        from alphagate.growth_jobs import run_x_sniper_job
        from alphagate.notifier import OwnerTelegramNotifier
        from alphagate.social_autopost import pick_headline_flag

        # 1. Active high-volume ($90K vol) micro-pool ($3.6K TVL) gets thin_pool_liquidity, NOT dead_illiquid_pool
        micro_mint = b58encode(b"\x81" * 32)
        self.store.cache_set(
            f"pool:{micro_mint}",
            {
                "symbol": "CURVEX",
                "name": "Curve Active",
                "price_usd": 0.0002,
                "tvl_usd": 3600.0,
                "volume_24h_usd": 90000.0,
                "buys_24h": 420,
                "sells_24h": 310,
                "pool_address": "PoolCurve111",
                "data_source": "live",
            },
            ttl_sec=60.0,
        )
        st_m, _, raw_m = self._req(f"/api/free/quick-audit?token={micro_mint}&lang=zh-TW")
        self.assertEqual(st_m, 200)
        rep_m = json.loads(raw_m)
        self.assertIn("thin_pool_liquidity", rep_m["risk_flag_keys"])
        self.assertNotIn("dead_illiquid_pool", rep_m["risk_flag_keys"])
        self.assertTrue(any("池深偏淺" in fl for fl in rep_m["localized_flags"]))

        # 2. Truly dead low-volume ($800 vol) pool still gets dead_illiquid_pool
        dead_mint = b58encode(b"\x82" * 32)
        self.store.cache_set(
            f"pool:{dead_mint}",
            {
                "symbol": "DEADX",
                "name": "Dead Token",
                "price_usd": 0.0001,
                "tvl_usd": 15000.0,
                "volume_24h_usd": 800.0,
                "buys_24h": 3,
                "sells_24h": 2,
                "pool_address": "PoolDead111",
                "data_source": "live",
            },
            ttl_sec=60.0,
        )
        st_d, _, raw_d = self._req(f"/api/free/quick-audit?token={dead_mint}&lang=zh-TW")
        self.assertEqual(st_d, 200)
        rep_d = json.loads(raw_d)
        self.assertIn("dead_illiquid_pool", rep_d["risk_flag_keys"])

        # 3. pick_headline_flag prioritizes forensic/insider/contract traps over generic liquidity notes
        self.assertEqual(
            pick_headline_flag(["thin_pool_liquidity", "burner_cluster_suspected", "high_exit_slippage"], "WARN"),
            "burner_cluster_suspected",
        )
        self.assertEqual(
            pick_headline_flag(["dead_illiquid_pool", "copycat_impersonator"], "BLOCK"),
            "copycat_impersonator",
        )

        # 4. run_x_sniper_job skips $3.6K TVL micro-curve and selects $12K TVL graduated pool (TRAP_MINT)
        tg_msgs: list[str] = []
        notifier = OwnerTelegramNotifier(self.settings, sender_fn=lambda m: (tg_msgs.append(m) or True))

        def _mock_get(url: str) -> Any:
            if "token-boosts/top" in url:
                return [
                    {
                        "chainId": "solana",
                        "tokenAddress": micro_mint,
                        "links": [{"type": "twitter", "url": "https://x.com/micro/status/2134900000000000001"}],
                    },
                    {
                        "chainId": "solana",
                        "tokenAddress": TRAP_MINT,
                        "links": [{"type": "twitter", "url": "https://x.com/grad/status/2134900000000000002"}],
                    },
                ]
            if "token-boosts/latest" in url:
                return []
            p = _up.urlparse(url)
            rel = p.path + (f"?{p.query}" if p.query else "")
            st_q, _, raw_q = self._req(rel)
            if st_q != 200:
                raise RuntimeError(f"HTTP {st_q}")
            return json.loads(raw_q)

        sn = run_x_sniper_job(
            self.settings,
            self.store,
            notifier,
            api_base=self.settings.public_base_url,
            http_get_fn=_mock_get,
        )
        self.assertTrue(sn["ok"])
        self.assertTrue(sn["sent"])
        self.assertEqual(sn["mint"], TRAP_MINT)

    def test_41_message_edit_x_delete_and_internal_cron_quota(self) -> None:
        from alphagate.growth_jobs import build_x_sniper_tg_alert
        from alphagate.notifier import OwnerTelegramNotifier
        from alphagate.public_tg_bot import PublicTelegramCheckBot
        from alphagate.social_autopost import SocialAutoPoster

        # 1. build_x_sniper_tg_alert uses accurate forensic label over generic liquidity note
        rep = {
            "mint": TRAP_MINT,
            "symbol": "DOGEMAS",
            "safety_score": 26,
            "swap_guard": "BLOCK",
            "tvl_usd": 4800.0,
            "volume_24h_usd": 262000.0,
            "est_exit_slippage_bps": 4500,
            "top10_whales_pct": 22.0,
            "mint_authority": None,
            "freeze_authority": None,
            "risk_flag_keys": ["thin_pool_liquidity", "wash_volume_anomaly", "burner_cluster_suspected"],
        }
        tg_msg, markup, intent_url = build_x_sniper_tg_alert(
            rep,
            handle="PumpFun711",
            tweet_id="2134481064898789874",
            tweet_url="https://x.com/PumpFun711/status/2134481064898789874",
            public_base=self.settings.public_base_url,
            header_prefix="🔄 [已修正重發 · X 爆款新幣 2 秒狙擊雷達]",
        )
        self.assertIn("疑似分倉老鼠倉", tg_msg)
        self.assertNotIn("極低成交死池", tg_msg)
        self.assertIn("in_reply_to=2134481064898789874", intent_url)
        self.assertEqual(markup["inline_keyboard"][0][0]["url"], intent_url)

        # 2. edit_message, edit_direct, and delete_from_x hooks work cleanly
        edited_tg: list[tuple[Any, str]] = []
        bot = PublicTelegramCheckBot(
            self.settings,
            self.engines,
            sender_fn=lambda cid, txt, mk: (edited_tg.append((cid, txt)) or True),
        )
        self.assertTrue(bot.edit_message("@AlphaGateAlerts", 80, "updated card"))
        self.assertEqual(edited_tg, [("@AlphaGateAlerts", "updated card")])

        owner_edits: list[str] = []
        notifier = OwnerTelegramNotifier(self.settings, sender_fn=lambda t: (owner_edits.append(t) or True))
        self.assertTrue(notifier.edit_direct(123, "edited owner msg"))
        self.assertEqual(owner_edits, ["edited owner msg"])

        poster = SocialAutoPoster(self.settings, self.store, self.engines, x_poster_fn=lambda _: True)
        self.assertTrue(poster.delete_from_x("2134802853114118546"))
        self.assertEqual(poster.last_x_info.get("deleted_id"), "2134802853114118546")

        # 3. Internal loopback cron (auto=1 + AlphaGate UA, no X-Forwarded-For) bypasses 429 quota
        for _ in range(4):
            st_ok, _, _ = self._req("/api/free/quick-audit?token=BONK")
            self.assertEqual(st_ok, 200)
        st_429, _, _ = self._req("/api/free/quick-audit?token=BONK")
        self.assertEqual(st_429, 429)

        st_cron, _, _ = self._req(
            "/api/free/quick-audit?token=BONK&auto=1",
            headers={"User-Agent": "Mozilla/5.0 (compatible; AlphaGate/1.0)"},
        )
        self.assertEqual(st_cron, 200)

        # Spoofing AlphaGate UA behind X-Forwarded-For must still respect free_daily_limit_per_ip
        for _ in range(4):
            st_ext, _, _ = self._req(
                "/api/free/quick-audit?token=BONK&auto=1",
                headers={
                    "X-Forwarded-For": "203.0.113.9",
                    "User-Agent": "Mozilla/5.0 (compatible; AlphaGate/1.0)",
                },
            )
            self.assertEqual(st_ext, 200)
        st_ext_429, _, _ = self._req(
            "/api/free/quick-audit?token=BONK&auto=1",
            headers={
                "X-Forwarded-For": "203.0.113.9",
                "User-Agent": "Mozilla/5.0 (compatible; AlphaGate/1.0)",
            },
        )
        self.assertEqual(st_ext_429, 429)

    def test_42_manual_x_lead_pack_cashtag_and_owner_only_snipe_command(self) -> None:
        from unittest.mock import patch
        from alphagate.growth_jobs import push_manual_x_lead_pack
        from alphagate.public_tg_bot import PublicTelegramCheckBot

        # 1. push_manual_x_lead_pack discovers both token-profiles /status/ tweets (with Quote btn) & X-handle cashtag leads
        safe_mint = "DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263"

        def _mock_dex_get(url: str) -> Any:
            if "token-boosts/top" in url:
                return [
                    {
                        "chainId": "solana",
                        "tokenAddress": safe_mint,
                        "links": [{"type": "twitter", "url": "https://x.com/bonk_inu"}],
                    }
                ]
            if "token-profiles/latest" in url:
                return [
                    {
                        "chainId": "solana",
                        "tokenAddress": TRAP_MINT,
                        "links": [{"type": "twitter", "url": "https://x.com/orangie/status/2134567461735522331"}],
                    }
                ]
            return []

        sent_cards: list[tuple[str, dict[str, Any]]] = []
        pack1 = push_manual_x_lead_pack(
            self.settings,
            self.store,
            audit_fn=lambda m: self.engines.quick_risk_preview(m, lang="en"),
            send_fn=lambda txt, mk: (sent_cards.append((txt, mk)) or True),
            count=3,
            http_get_fn=_mock_dex_get,
            extra_button_row=[{"text": "🎯 再抽 3 個新引流目標", "callback_data": "snipe:3"}],
        )
        self.assertTrue(pack1["ok"])
        self.assertEqual(pack1["sent_count"], 2)
        kinds = [it["kind"] for it in pack1["items"]]
        self.assertIn("status", kinds)
        self.assertIn("cashtag", kinds)
        # Status card has Reply + Quote buttons; cashtag card has 1-tap $TICKER post + CA search buttons; last card has callback
        self.assertTrue(any("引用轉發" in json.dumps(mk, ensure_ascii=False) for _, mk in sent_cards))
        self.assertTrue(any("熱搜防伏貼" in json.dumps(mk, ensure_ascii=False) for _, mk in sent_cards))
        self.assertEqual(sent_cards[-1][1]["inline_keyboard"][-1][0]["callback_data"], "snipe:3")

        # Second call deduplicates already-sent targets for 6h
        pack2 = push_manual_x_lead_pack(
            self.settings,
            self.store,
            audit_fn=lambda m: self.engines.quick_risk_preview(m, lang="en"),
            send_fn=lambda txt, mk: True,
            count=3,
            http_get_fn=_mock_dex_get,
        )
        self.assertEqual(pack2["sent_count"], 0)

        # 2. Owner-only /snipe command & snipe:3 callback in PublicTelegramCheckBot
        self.settings.telegram_chat_id = "245879006"
        self.store.cache_set(f"manual_lead:{TRAP_MINT}", False, ttl_sec=1.0)
        bot_msgs: list[tuple[Any, str, Any]] = []
        bot = PublicTelegramCheckBot(
            self.settings,
            self.engines,
            store=self.store,
            sender_fn=lambda cid, txt, mk: (bot_msgs.append((cid, txt, mk)) or True),
        )
        # Non-owner is ignored
        res_stranger = bot.handle_update(
            {
                "message": {
                    "message_id": 10,
                    "chat": {"id": 999999, "type": "private"},
                    "from": {"id": 999999, "language_code": "zh-TW"},
                    "text": "/snipe",
                }
            }
        )
        self.assertFalse(res_stranger["handled"])
        self.assertEqual(res_stranger["reason"], "not_owner")

        # Owner succeeds via /snipe
        with patch("alphagate.growth_jobs._http_get_json", side_effect=_mock_dex_get):
            res_owner = bot.handle_update(
                {
                    "message": {
                        "message_id": 11,
                        "chat": {"id": 245879006, "type": "private"},
                        "from": {"id": 245879006, "language_code": "zh-TW"},
                        "text": "/snipe 2",
                    }
                }
            )
        self.assertTrue(res_owner["handled"])
        self.assertEqual(res_owner["action"], "owner_snipe")
        self.assertGreaterEqual(res_owner["sent_count"], 1)

    def test_43_llms_txt_pure_v2_svm_header_cashtag_sanitize_partner_filter_and_wave(self) -> None:
        from alphagate.config import build_partner_trade_links
        from alphagate.growth_jobs import format_x_sniper_reply_card, run_automated_radar_wave
        from alphagate.social_autopost import SocialAutoPoster, format_x_spotlight_post

        # 1. /llms.txt and /.well-known/llms.txt return 200 with x402 & MCP discovery info
        for p in ("/llms.txt", "/.well-known/llms.txt"):
            st, hdrs, raw = self._req(p)
            self.assertEqual(st, 200)
            txt = raw.decode("utf-8")
            self.assertIn("/api/pro/dossier", txt)
            self.assertIn("/api/pro/clmm-range", txt)
            self.assertIn("/mcp", txt)

        # 2. PAYMENT-REQUIRED header filters to pure feePayer-backed SVM accepts (len 1), body preserves 2 accepts
        st402, hdrs402, raw402 = self._req("/api/pro/dossier?token=BONK")
        self.assertEqual(st402, 402)
        hdr_obj = json.loads(base64.b64decode(hdrs402["payment-required"]).decode("utf-8"))
        self.assertEqual(len(hdr_obj["accepts"]), 1)
        self.assertTrue(bool((hdr_obj["accepts"][0].get("extra") or {}).get("feePayer")))
        self.assertEqual(hdr_obj["accepts"][0]["asset"], self.settings.usdc_mint)
        body_obj = json.loads(raw402)
        self.assertEqual(len(body_obj["accepts"]), 2)

        # /.well-known/x402.json exposes llmsTxtUrl & pure facilitator accepts in endpoints
        st_x, _, raw_x = self._req("/.well-known/x402.json")
        self.assertEqual(st_x, 200)
        x_man = json.loads(raw_x)
        self.assertTrue(x_man["llmsTxtUrl"].endswith("/llms.txt"))
        self.assertEqual(len(x_man["endpoints"][0]["accepts"]), 1)

        # 3. Leading-$ token symbols never produce $$ double cashtags
        rep_dollar = {
            "symbol": "$1PILLY",
            "mint": TRAP_MINT,
            "safety_score": 45,
            "swap_guard": "WARN",
            "tvl_usd": 25000.0,
            "volume_24h_usd": 450000.0,
            "top10_whales_pct": 18.0,
            "est_exit_slippage_bps": 1800,
            "risk_flag_keys": ["burner_cluster_suspected"],
        }
        x_post_txt = format_x_spotlight_post(rep_dollar, self.settings.public_base_url)
        sniper_txt = format_x_sniper_reply_card(rep_dollar)
        self.assertIn("$1PILLY", x_post_txt)
        self.assertNotIn("$$1PILLY", x_post_txt)
        self.assertIn("$1PILLY", sniper_txt)
        self.assertNotIn("$$1PILLY", sniper_txt)

        # X API v2 enforces max 1 $SYMBOL cashtag per post in 1st-floor reply (both WARN and BLOCK)
        import re
        from alphagate.social_autopost import format_x_radar_links_reply
        for g_val in ("WARN", "BLOCK"):
            rep_short = {**rep_dollar, "symbol": "SI", "swap_guard": g_val}
            r_txt = format_x_radar_links_reply(rep_short, self.settings.public_base_url)
            self.assertLessEqual(len(re.findall(r"\$[A-Za-z][A-Za-z0-9]{0,9}", r_txt)), 1)

        # 4. build_partner_trade_links reports configured map accurately
        self.settings.gmgn_ref_code = "kuRAWlRb"
        self.settings.trojan_ref_code = ""
        self.settings.bullx_ref_code = ""
        self.settings.axiom_ref_code = ""
        pl = build_partner_trade_links(self.settings, TRAP_MINT)
        self.assertEqual(
            pl["configured"],
            {"gmgn": True, "trojan": False, "bullx": False, "axiom": False},
        )

        # 5. run_automated_radar_wave publishes multi-coin wave without duplicates
        wave_posts: list[str] = []
        poster = SocialAutoPoster(
            self.settings,
            self.store,
            self.engines,
            x_poster_fn=lambda txt: (wave_posts.append(txt) or True),
        )
        self.store.cache_delete(f"autoposted:{TRAP_MINT}")
        self.store.cache_delete(f"autoposted:{KNOWN_TOKENS['BONK']['mint']}")
        self.store.cache_delete("autoposted_sym:RUGX")
        self.store.cache_delete("autoposted_sym:BONK")
        orig_pick = self.engines.pick_spotlight_tokens
        try:
            self.engines.pick_spotlight_tokens = lambda limit=18: [  # type: ignore[assignment]
                {"mint": TRAP_MINT, "symbol": "RUGX", "name": "Rug Trap", "is_new_pool": True, "volume_24h_usd": 480_000.0},
                {"mint": KNOWN_TOKENS["BONK"]["mint"], "symbol": "BONK", "name": "Bonk", "is_new_pool": True, "volume_24h_usd": 9_500_000.0},
            ]
            w_res = run_automated_radar_wave(
                self.settings,
                self.store,
                self.engines,
                poster,
                count=2,
                pause_sec=0.0,
                harvest_fn=lambda: {"harvested": 2},
                indexnow_fn=lambda: {"ok": True, "submitted_urls": 9},
            )
        finally:
            self.engines.pick_spotlight_tokens = orig_pick  # type: ignore[assignment]
        self.assertTrue(w_res["ok"])
        self.assertEqual(w_res["posted_count"], 2)
        self.assertEqual(len({it["mint"] for it in w_res["items"]}), 2)

    def test_44_agent_card_batch_audit_x402_and_seo_tg_partner_filtering(self) -> None:
        from alphagate.public_tg_bot import format_tg_report_card
        from alphagate.seo import render_seo_token_report_html

        # 1. A2A v1.0 Agent Card & RFC 9116 security.txt endpoints return 200 with supportedInterfaces & 3 skills
        for p in ("/.well-known/agent-card.json", "/.well-known/agent.json"):
            st, _, raw = self._req(p)
            self.assertEqual(st, 200)
            card = json.loads(raw)
            self.assertEqual(card["payment"]["protocol"], "x402")
            self.assertEqual(len(card["skills"]), 3)
            self.assertGreaterEqual(len(card.get("supportedInterfaces") or []), 2)
            self.assertTrue(all("tags" in sk for sk in card["skills"]))
        st_sec, _, raw_sec = self._req("/.well-known/security.txt")
        self.assertEqual(st_sec, 200)
        self.assertIn("Contact:", raw_sec.decode("utf-8"))

        # 2. POST /api/pro/batch-audit returns 402 unpaid (0.03 USDC = 30000 raw) and 200 when paid
        st402, hdrs402, _ = self._req("/api/pro/batch-audit", method="POST", body={"tokens": ["BONK", "SOL"]})
        self.assertEqual(st402, 402)
        hdr_obj = json.loads(base64.b64decode(hdrs402["payment-required"]).decode("utf-8"))
        self.assertEqual(hdr_obj["accepts"][0]["amount"], "30000")

        sig = "5BatchAuditPaidSig11111111111111111111111111111111111111111111111"
        self.rpc.register_usdc_tx(sig, 0.03)
        st200, _, raw200 = self._req(
            "/api/pro/batch-audit",
            method="POST",
            body={"tokens": ["BONK", TRAP_MINT]},
            headers={"X-Payment-Signature": sig},
        )
        self.assertEqual(st200, 200)
        b_res = json.loads(raw200)
        self.assertEqual(b_res["count"], 2)
        self.assertEqual(b_res["results"][0]["audit"]["swap_guard"], "ALLOW")
        self.assertEqual(b_res["results"][1]["audit"]["swap_guard"], "BLOCK")

        # 3. SEO page & TG bot omit unconfigured zero-commission Trojan link when only GMGN is configured
        self.settings.gmgn_ref_code = "kuRAWlRb"
        self.settings.trojan_ref_code = ""
        self.settings.axiom_ref_code = ""
        self.settings.bullx_ref_code = ""
        rep = self.engines.quick_risk_preview("BONK", lang="en")
        seo_html = render_seo_token_report_html(rep, "en", self.settings.public_base_url, url_token="BONK")
        self.assertIn("kuRAWlRb_", seo_html)
        self.assertNotIn("Snipe on Trojan", seo_html)
        _, tg_mk = format_tg_report_card(rep, "en", self.settings.public_base_url)
        tg_mk_s = json.dumps(tg_mk)
        self.assertIn("kuRAWlRb_", tg_mk_s)
        self.assertNotIn("Trojan", tg_mk_s)

    def test_45_high_commission_partner_order_x_volume_gate_and_static_cache_headers(self) -> None:
        from alphagate.seo import render_seo_token_report_html
        from alphagate.social_autopost import SocialAutoPoster

        # 1. Static assets & /report/* return public cache headers, while /api/* stays no-store
        st_js, hdr_js, _ = self._req("/static/app.js")
        self.assertEqual(st_js, 200)
        self.assertIn("public, max-age=300", hdr_js.get("cache-control", ""))
        st_rep, hdr_rep, _ = self._req("/report/en/BONK")
        self.assertEqual(st_rep, 200)
        self.assertIn("public, max-age=300", hdr_rep.get("cache-control", ""))
        st_api, hdr_api, _ = self._req("/api/health")
        self.assertEqual(st_api, 200)
        self.assertEqual(hdr_api.get("cache-control"), "no-store")

        # 2. Axiom (-10% Fee) and Trojan (-10% Fee) render before GMGN on SEO report pages
        self.settings.axiom_ref_code = "gate852"
        self.settings.trojan_ref_code = "yaka852"
        self.settings.gmgn_ref_code = "kuRAWlRb"
        rep = self.engines.quick_risk_preview("BONK", lang="en")
        seo_html = render_seo_token_report_html(rep, "en", self.settings.public_base_url, url_token="BONK")
        self.assertLess(seo_html.index("Trade on Axiom"), seo_html.index("Snipe on Trojan"))
        self.assertLess(seo_html.index("Snipe on Trojan"), seo_html.index("Trade on GMGN"))

        # 3. SocialAutoPoster skips X API spend for low-volume (<$25K) tokens while still posting to free TG channel
        x_posts: list[str] = []
        tg_posts: list[str] = []
        self.settings.public_tg_channel_id = "@AlphaGateTest"
        from alphagate.public_tg_bot import PublicTelegramCheckBot

        tg_bot = PublicTelegramCheckBot(
            self.settings,
            self.engines,
            sender_fn=lambda cid, txt, mk: (tg_posts.append(txt) or True),
        )
        low_mint = b58encode(b"\x91" * 32)
        self.store.cache_set(
            f"pool:{low_mint}",
            {
                "symbol": "TINYVOL",
                "name": "Tiny Volume",
                "price_usd": 0.001,
                "tvl_usd": 10_000.0,
                "volume_24h_usd": 4_500.0,
                "buys_24h": 15,
                "sells_24h": 10,
                "pool_address": "PoolTiny111",
                "data_source": "live",
            },
            ttl_sec=60.0,
        )
        poster = SocialAutoPoster(
            self.settings,
            self.store,
            self.engines,
            public_tg_bot=tg_bot,
            x_poster_fn=lambda txt: (x_posts.append(txt) or True),
        )
        orig_pick = self.engines.pick_spotlight_tokens
        try:
            self.engines.pick_spotlight_tokens = lambda limit=18: [  # type: ignore[assignment]
                {"mint": low_mint, "symbol": "TINYVOL", "name": "Tiny Volume", "is_new_pool": True, "volume_24h_usd": 4_500.0}
            ]
            r_low = poster.post_next_spotlight(min_x_volume_usd=25_000.0)
        finally:
            self.engines.pick_spotlight_tokens = orig_pick  # type: ignore[assignment]
        self.assertTrue(r_low["posted"])
        self.assertFalse(r_low["x_ok"])
        self.assertTrue(r_low["x_skipped_low_vol"])
        self.assertTrue(r_low["tg_ok"])
        self.assertEqual(len(x_posts), 0)
        self.assertEqual(len(tg_posts), 1)

    def test_46_og_thumbnails_brand_assets_safe_alternatives_consistency_and_clean_readme(self) -> None:
        from alphagate.config import BASE_DIR

        # 1. Brand visual assets serve 200 with public Cache-Control
        for asset_path, expected_mime in (
            ("/static/logo.png", "image/png"),
            ("/static/og-banner.jpg", "image/jpeg"),
            ("/favicon.ico", "image/x-icon"),
        ):
            st_a, hdr_a, body_a = self._req(asset_path)
            self.assertEqual(st_a, 200, asset_path)
            self.assertIn(expected_mime, hdr_a.get("content-type", ""))
            self.assertIn("public", hdr_a.get("cache-control", ""))
            self.assertGreater(len(body_a), 1000)

        # 2. Homepage & localized SSR report embed OG/Twitter banner + brand logo img
        for page_path in ("/", "/zh-TW", "/report/zh-TW/BONK"):
            st_p, _, raw_p = self._req(page_path)
            self.assertEqual(st_p, 200, page_path)
            doc = raw_p.decode("utf-8")
            self.assertIn('property="og:image"', doc)
            self.assertIn('name="twitter:card"', doc)
            self.assertIn("/static/og-banner.jpg", doc)
            self.assertIn("/static/logo.png", doc)

        # 3. OpenAPI x-logo & Solana Blinks icons use high-res /static/logo.png
        _, _, raw_oa = self._req("/openapi.json")
        self.assertTrue(json.loads(raw_oa)["info"]["x-logo"]["url"].endswith("/static/logo.png"))
        _, _, raw_bl = self._req("/api/actions/swap?mint=BONK")
        self.assertTrue(json.loads(raw_bl)["icon"].endswith("/static/logo.png"))

        # 4. pick_safe_alternatives never recommends a cached BLOCK/low-score token even with high TVL
        bad_mint = b58encode(b"\x77" * 32)
        self.store.cache_set(
            f"pool:{bad_mint}",
            {
                "symbol": "FAKEOK",
                "name": "Fake High TVL",
                "price_usd": 0.01,
                "tvl_usd": 120_000.0,
                "volume_24h_usd": 90_000.0,
                "buys_24h": 50,
                "sells_24h": 50,
                "pool_address": "PoolBad111",
                "data_source": "live",
            },
            ttl_sec=60.0,
        )
        self.store.cache_set(
            f"audit_verdict:{bad_mint}",
            {"safety_score": 30, "swap_guard": "BLOCK"},
            ttl_sec=60.0,
        )
        orig_pick = self.engines.pick_spotlight_tokens
        try:
            self.engines.pick_spotlight_tokens = lambda limit=12: [  # type: ignore[assignment]
                {"mint": bad_mint, "symbol": "FAKEOK", "name": "Fake High TVL", "is_new_pool": True, "volume_24h_usd": 90_000.0}
            ]
            alts = self.engines.pick_safe_alternatives(exclude_mint=TRAP_MINT, limit=3)
        finally:
            self.engines.pick_spotlight_tokens = orig_pick  # type: ignore[assignment]
        self.assertEqual(len(alts), 3)
        self.assertNotIn(bad_mint, [a["mint"] for a in alts])

        # 5. Public README.md has no internal VPS IP, local paths, or placeholder domains, and MIT LICENSE exists
        readme_txt = (BASE_DIR / "README.md").read_text(encoding="utf-8")
        for forbidden in ("70.34.214.8", "/Users/", "poly-quant.service", "<your-domain>"):
            self.assertNotIn(forbidden, readme_txt)
        self.assertTrue((BASE_DIR / "LICENSE").is_file())


if __name__ == "__main__":
    unittest.main()
