# AlphaGate — 8-Language Solana x402 Gateway, Jupiter Referral & PolyQuant Signal Monetizer

- **Live Production Gateway:** https://alphagate402.xyz
- **Remote MCP Endpoint:** https://alphagate402.xyz/mcp
- **x402 Discovery Manifest:** https://alphagate402.xyz/.well-known/x402.json
- **Solana Actions (Blinks):** https://alphagate402.xyz/actions.json
- **Glama MCP Directory:** [Listed on Glama MCP Servers](https://glama.ai/mcp/servers)

Zero-external-dependency Python 3.9+ commercial API gateway, `x402` Solana USDC micropayment receiver, Jupiter `platformFeeBps` Safe Swap & Blink monetizer, 8-language programmatic SEO storefront, dual-mode MCP server, and read-only `PolyQuant` 15s-shielded signal bridge.

Designed to run in `<70 MB RAM` alongside `poly-quant.service` on a US$5/mo Vultr VPS (`MemoryMax=180M`, `CPUQuota=35%`, `Nice=10`).

---

## Revenue Architecture (Goal: $220/mo = Google AI Ultra + VPS)

1. **`x402` V2 (`HTTP 402 Payment Required` + PayAI Gasless Facilitator) Solana USDC/SOL Pay-per-Call**
   - `GET /api/pro/dossier` (`0.02 USDC`) — Full Solana Token-2022 (`permanentDelegate`, `transferFeeConfig`, `nonTransferable`), LP-vs-EOA whale separation, Helius shared-funder bundle forensics, copycat/dead-pool detection & 4-tier Jupiter exit ladder.
   - `GET /api/pro/clmm-range` (`0.01 USDC`) — 7-width CLMM LP range frontier & Brownian 7-day survival probability.
   - `GET /api/free/quick-audit` & `GET /api/free/rwa-preview` (`FREE`) — Instant 6-point risk preview & 9-asset 24/7 Solana tokenized US stock parity scanner.
2. **Prepaid Credits (`10 USDC = 800 Credits`), Pro Monthly (`19 USDC = 5,000 Credits`) & Self-Serve Safe Spotlight Boost (`5 USDC / 24h`)**
   - Verified directly on Solana JSON-RPC (`POST /api/keys/purchase`, `POST /api/boost/purchase`) with atomic SQLite `BEGIN IMMEDIATE` replay protection (`used_signatures`) and SHA-256 hashed API keys (`ag_live_...`).
3. **Multi-Wallet Jupiter Referral Safe Swap (`50 bps`) & Zero-Wallet-Connect Affiliate Terminals**
   - Supports MetaMask Solana, Phantom, Solflare & Wallet Standard with native Jupiter `feeAccount` swaps (WSOL & USDC ATAs), plus GMGN/Trojan/BullX/Axiom affiliate links and 50/50 Telegram group admin `/setref` rev-share.
4. **8-Language Zero-AI-Quota Growth Engine & Telegram Watchlist Bot**
   - Supports `en`, `zh-TW`, `zh-CN`, `vi`, `ko`, `es`, `pt-BR`, `ru` across SSR SEO pages (`/report/<lang>/<token>` + `/sitemap.xml`), OpenAPI 3.1 (`/openapi.json`), Solana Actions Blinks, MCP tools, X (`@AlphaGateSol`) & Telegram (`@AlphaGateAlerts` / `@AlphaGateSol_bot`).

---

## Quickstart (Local Mac)

```bash
cd /Users/charles/.gemini/antigravity/scratch/alphagate
cp .env.example .env
python3 server.py
# Open http://127.0.0.1:8795
```

### Run Offline Unit & Integration Tests

```bash
python3 -m unittest discover -s tests -v
```

### Deploy to Vultr Stockholm VPS (`70.34.214.8`) Without Touching `poly-quant.service`

1. Fill `MERCHANT_SOLANA_WALLET` and `JUPITER_REFERRAL_ACCOUNT` in `.env`.
2. Run:

```bash
./scripts/deploy_vultr_vps.sh --live
```

### Directory Submission URLs (Once Public Domain / Caddy HTTPS Is Set)
- **x402 Bazaar / PayAI:** `https://<your-domain>/.well-known/x402.json`
- **Glama / Smithery / MCP Registry:** `https://<your-domain>/.well-known/mcp.json` and `https://<your-domain>/mcp`
- **Solana Actions (Blinks):** `https://<your-domain>/actions.json`
- **Google Search Console (8-Language SEO):** `https://<your-domain>/sitemap.xml`
