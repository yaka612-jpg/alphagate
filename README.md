# AlphaGate — Solana Token Safety Guard & x402 API

Check any Solana token for honeypot traps, insider whale clusters, and real exit slippage in 3 seconds — built for both retail traders (Web + Telegram) and autonomous AI agents (`x402` V2 + MCP).

- **Web Terminal (8 Languages):** https://alphagate402.xyz
- **x402 V2 Discovery:** https://alphagate402.xyz/.well-known/x402.json
- **A2A v1.0 Agent Card:** https://alphagate402.xyz/.well-known/agent-card.json
- **MCP Endpoint (HTTP JSON-RPC):** https://alphagate402.xyz/mcp
- **OpenAPI 3.1 Spec:** https://alphagate402.xyz/openapi.json
- **LLM Docs:** https://alphagate402.xyz/llms.txt
- **x402scan Server Page:** https://www.x402scan.com/server/f7256f03-2e06-4643-b6c7-0259f7370eab
- **Telegram Check Bot:** https://t.me/AlphaGateSol_bot
- **Live Alerts Channel:** https://t.me/AlphaGateAlerts
- **X (Twitter):** https://x.com/AlphaGateSol

---

## What It Does

- **On-Chain Trap Guard:** Detects Token-2022 `permanentDelegate`, `nonTransferable`, `transferFeeConfig`, active Mint/Freeze authorities, copycat tickers, and wash-volume anomalies.
- **Helius Insider Forensics:** Separates AMM LP vaults from real EOA whale holders, flags fresh low-SOL burner clusters, and traces shared mother-funder wallets.
- **Live Jupiter Exit Ladder:** Quotes real sell-side net proceeds across `$500` / `$2K` / `$5K` / `$10K` exit sizes.
- **Safe Swap & Solana Actions (Blinks):** Blocks critical honeypot buys and routes verified swaps via Jupiter.

---

## x402 V2 Pay-per-Call API (Solana Mainnet · PayAI Gasless USDC)

Zero signup and `0 SOL` gas required for payers via the PayAI Facilitator (`solana:5eykt4UsFv8P8NJdTREpY1vzqKqZKvdp`):

- `GET /api/free/quick-audit?token=<MINT>` — **Free** 6-point on-chain safety preview.
- `GET /api/pro/clmm-range?token=SOL&capital_usd=2000` — **`$0.01 USDC`**: 7-width CLMM LP range & 7-day survival frontier.
- `GET /api/pro/dossier?token=<MINT>` — **`$0.02 USDC`**: Full Token-2022 audit, non-LP Top-10 whales, Helius shared-funder bundle forensics & 4-tier Jupiter exit ladder.
- `POST /api/pro/batch-audit` — **`$0.03 USDC`**: Batch risk scan for up to 10 Solana tokens in 1 call (`$0.003`/token).

### Quick Example (cURL)

```bash
# Free 6-point risk preview
curl "https://alphagate402.xyz/api/free/quick-audit?token=BONK&lang=en"

# Paid x402 V2 challenge (returns HTTP 402 + PAYMENT-REQUIRED header)
curl -i "https://alphagate402.xyz/api/pro/dossier?token=DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263"
```

---

## MCP Integration (Claude / Cursor / AI Agents)

Connect directly to the remote HTTP JSON-RPC MCP server:

```json
{
  "mcpServers": {
    "alphagate": {
      "url": "https://alphagate402.xyz/mcp"
    }
  }
}
```

Available MCP tools:
- `alphagate_quick_risk_check` (Free)
- `alphagate_build_safe_swap` (Free)
- `alphagate_polyquant_track_record` (Free)
- `alphagate_full_trap_dossier` (`$0.02 USDC` x402 or 1 API credit)
- `alphagate_rwa_and_clmm_alpha` (`$0.01 USDC` x402 or 1 API credit)
- `alphagate_batch_risk_scan` (`$0.03 USDC` x402 or 2 API credits, up to 10 tokens)

---

## Local Development & Tests

Zero external Python dependencies (Python 3.9+ stdlib only):

```bash
cp .env.example .env
python3 server.py
# Run all offline unit & integration tests
python3 -m unittest discover -s tests -v
```

## License

MIT — see [LICENSE](LICENSE).
