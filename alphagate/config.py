"""Zero-dependency configuration loader for AlphaGate."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"

USDC_MINT_MAINNET = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"
USDC_MINT_DEVNET = "4zMMC9srt5Ri5X14GAgXhaHii3GnPAEERYPJgZJDncDU"
SOL_MINT = "So11111111111111111111111111111111111111112"

# Used ONLY for unsigned demo previews when MERCHANT_SOLANA_WALLET is not yet set
DEMO_FALLBACK_WALLET = "2AQdpHJ2JpcEgPiATUXjQxA8QmafFegfQwSLWSprPicm"


def _load_dotenv(env_path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not env_path.exists() or not env_path.is_file():
        return values
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip()
        if (val.startswith('"') and val.endswith('"')) or (val.startswith("'") and val.endswith("'")):
            val = val[1:-1]
        values[key] = val
    return values


def _env_str(dotenv: dict[str, str], key: str, default: str = "") -> str:
    val = os.environ.get(key)
    if val is not None:
        return val.strip()
    return dotenv.get(key, default).strip()


def _env_int(dotenv: dict[str, str], key: str, default: int) -> int:
    raw = _env_str(dotenv, key, str(default))
    try:
        return int(raw)
    except ValueError:
        return default


def _env_float(dotenv: dict[str, str], key: str, default: float) -> float:
    raw = _env_str(dotenv, key, str(default))
    try:
        return float(raw)
    except ValueError:
        return default


@dataclass
class Settings:
    host: str = "127.0.0.1"
    port: int = 8795
    public_base_url: str = "http://127.0.0.1:8795"
    database_path: Path = field(default_factory=lambda: DATA_DIR / "alphagate.db")

    solana_cluster: str = "mainnet-beta"
    solana_rpc_url: str = "https://api.mainnet-beta.solana.com"
    merchant_solana_wallet: str = ""
    jupiter_referral_account: str = ""
    jupiter_fee_bps: int = 50

    x402_price_dossier_usdc: float = 0.02
    x402_price_alpha_usdc: float = 0.01
    x402_price_polyquant_usdc: float = 0.05
    x402_facilitator_url: str = "https://facilitator.payai.network"
    x402_solana_fee_payer: str = ""
    credit_pack_usdc: float = 10.00
    credit_pack_credits: int = 800
    pro_monthly_usdc: float = 19.00
    pro_monthly_credits: int = 5000
    monthly_target_usdc: float = 220.00
    spotlight_boost_usdc: float = 5.00
    spotlight_boost_hours: int = 24

    gmgn_ref_code: str = ""
    trojan_ref_code: str = ""
    axiom_ref_code: str = ""
    bullx_ref_code: str = ""

    polyquant_state_path: str = "/home/root/pred_arb_bot/data/poly_quant_state.json"
    polyquant_protect_delay_sec: int = 15
    polyquant_free_delay_sec: int = 1800

    cache_ttl_sec: int = 60
    free_daily_limit_per_ip: int = 50
    coingecko_api_key: str = ""
    coingecko_api_tier: str = "public"

    telegram_bot_token: str = ""
    telegram_chat_id: str = ""
    telegram_topic_map: dict[str, int] = field(default_factory=dict)
    owner_quiet_mode: bool = False

    public_tg_bot_token: str = ""
    public_tg_webhook_secret: str = ""
    public_tg_channel_id: str = ""

    x_api_key: str = ""
    x_api_secret: str = ""
    x_access_token: str = ""
    x_access_secret: str = ""
    x_oauth2_client_id: str = ""
    x_oauth2_client_secret: str = ""
    x_oauth2_access_token: str = ""
    x_oauth2_refresh_token: str = ""
    social_autopost_interval_sec: int = 7200
    social_autopost_enabled: bool = True
    x_radar_link_mode: str = "bio"
    helius_api_key: str = ""

    @property
    def live_wallet_configured(self) -> bool:
        return bool(self.merchant_solana_wallet and len(self.merchant_solana_wallet) >= 32)

    @property
    def effective_merchant_wallet(self) -> str:
        return self.merchant_solana_wallet if self.live_wallet_configured else DEMO_FALLBACK_WALLET

    @property
    def usdc_mint(self) -> str:
        if self.solana_cluster.lower() == "devnet":
            return USDC_MINT_DEVNET
        return USDC_MINT_MAINNET

    @property
    def x402_network(self) -> str:
        if self.solana_cluster.lower() == "devnet":
            return "solana-devnet"
        return "solana"

    @property
    def x402_caip2_network(self) -> str:
        if self.solana_cluster.lower() == "devnet":
            return "solana:EtWTRABZaYq6iMfeYKouRu166VU2xqa1"
        return "solana:5eykt4UsFv8P8NJdTREpY1vzqKqZKvdp"

    @property
    def effective_x402_fee_payer(self) -> str:
        if self.x402_solana_fee_payer.strip():
            return self.x402_solana_fee_payer.strip()
        if self.solana_cluster.lower() == "devnet":
            return "2wKupLR9q6wXYppw8Gr2NvWxKBUqm4PPJKkQfoxHDBg4"
        return "CjNFTjvBhbJJd2B5ePPMHRLx1ELZpa8dwQgGL727eKww"


def _clean_ref_token(raw: str, max_len: int = 32) -> str:
    cleaned = "".join(ch for ch in (raw or "").strip() if ch.isalnum() or ch in ("_", "-"))
    return cleaned[:max_len]


def build_partner_trade_links(
    settings: Settings,
    mint: str,
    group_override: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Build zero-wallet-connect affiliate trade links (GMGN, Trojan, BullX, Axiom) with optional TG group split."""
    clean_mint = (mint or "").strip()
    ov = group_override or {}
    gmgn_ref = _clean_ref_token(ov.get("gmgn") or settings.gmgn_ref_code)
    trojan_raw = (ov.get("trojan") or settings.trojan_ref_code or "").strip()
    if trojan_raw.startswith("r-"):
        trojan_raw = trojan_raw[2:]
    trojan_ref = _clean_ref_token(trojan_raw)
    axiom_ref = _clean_ref_token((ov.get("axiom") or settings.axiom_ref_code or "").strip().lstrip("@"))
    bullx_ref = _clean_ref_token(ov.get("bullx") or settings.bullx_ref_code)

    gmgn_web = (
        f"https://gmgn.ai/sol/token/{gmgn_ref}_{clean_mint}"
        if (gmgn_ref and clean_mint)
        else (f"https://gmgn.ai/sol/token/{clean_mint}" if clean_mint else "https://gmgn.ai/?chain=sol")
    )
    if gmgn_ref and clean_mint and len(f"i_{gmgn_ref}_sol_{clean_mint}") <= 64:
        gmgn_tg = f"https://t.me/gmgnaibot?start=i_{gmgn_ref}_sol_{clean_mint}"
    elif gmgn_ref:
        gmgn_tg = f"https://t.me/gmgnaibot?start=i_{gmgn_ref}"
    elif clean_mint and len(f"sol_{clean_mint}") <= 64:
        gmgn_tg = f"https://t.me/gmgnaibot?start=sol_{clean_mint}"
    else:
        gmgn_tg = "https://t.me/gmgnaibot"

    if trojan_ref:
        t_payload = f"r-{trojan_ref}-{clean_mint}" if clean_mint else f"r-{trojan_ref}"
        if len(t_payload) > 64:
            t_payload = f"r-{trojan_ref}"[:64]
        trojan_tg = f"https://t.me/solana_trojanbot?start={t_payload}"
    elif clean_mint and len(clean_mint) <= 64:
        trojan_tg = f"https://t.me/solana_trojanbot?start={clean_mint}"
    else:
        trojan_tg = "https://t.me/solana_trojanbot"

    axiom_web = (
        f"https://axiom.trade/t/{clean_mint}/@{axiom_ref}"
        if (axiom_ref and clean_mint)
        else (f"https://axiom.trade/t/{clean_mint}" if clean_mint else "https://axiom.trade")
    )
    bullx_web = (
        f"https://neo.bullx.io/terminal?chainId=1399811149&address={clean_mint}"
        + (f"&r={bullx_ref}" if bullx_ref else "")
    )
    cfg_map = {
        "gmgn": bool(gmgn_ref),
        "trojan": bool(trojan_ref),
        "axiom": bool(axiom_ref),
        "bullx": bool(bullx_ref),
    }
    return {
        "gmgn_web_url": gmgn_web,
        "gmgn_tg_url": gmgn_tg,
        "trojan_tg_url": trojan_tg,
        "axiom_web_url": axiom_web,
        "bullx_web_url": bullx_web,
        "configured": dict(cfg_map),
        "referral_codes_configured": cfg_map,
    }


def load_settings(env_file: Path | None = None) -> Settings:
    dotenv = _load_dotenv(env_file or (BASE_DIR / ".env"))
    topic_raw = _env_str(dotenv, "TELEGRAM_TOPIC_MAP_JSON", "{}")
    try:
        parsed_topics = json.loads(topic_raw)
        topic_map = {str(k): int(v) for k, v in parsed_topics.items()} if isinstance(parsed_topics, dict) else {}
    except Exception:
        topic_map = {}

    db_override = _env_str(dotenv, "DATABASE_PATH", "")
    db_path = Path(db_override) if db_override else (DATA_DIR / "alphagate.db")
    db_path.parent.mkdir(parents=True, exist_ok=True)

    cluster = _env_str(dotenv, "SOLANA_CLUSTER", "mainnet-beta").lower()
    default_rpc = (
        "https://api.devnet.solana.com" if cluster == "devnet" else "https://api.mainnet-beta.solana.com"
    )
    helius_key = _env_str(dotenv, "HELIUS_API_KEY", "")
    if helius_key:
        default_rpc = (
            f"https://devnet.helius-rpc.com/?api-key={helius_key}"
            if cluster == "devnet"
            else f"https://mainnet.helius-rpc.com/?api-key={helius_key}"
        )
    port = _env_int(dotenv, "PORT", 8795)
    base_url = _env_str(dotenv, "PUBLIC_BASE_URL", f"http://127.0.0.1:{port}").rstrip("/")

    return Settings(
        host=_env_str(dotenv, "HOST", "127.0.0.1"),
        port=port,
        public_base_url=base_url,
        database_path=db_path,
        solana_cluster=cluster,
        solana_rpc_url=_env_str(dotenv, "SOLANA_RPC_URL", default_rpc),
        merchant_solana_wallet=_env_str(dotenv, "MERCHANT_SOLANA_WALLET", ""),
        jupiter_referral_account=_env_str(dotenv, "JUPITER_REFERRAL_ACCOUNT", ""),
        jupiter_fee_bps=max(0, min(255, _env_int(dotenv, "JUPITER_FEE_BPS", 50))),
        x402_price_dossier_usdc=_env_float(dotenv, "X402_PRICE_DOSSIER_USDC", 0.02),
        x402_price_alpha_usdc=_env_float(dotenv, "X402_PRICE_ALPHA_USDC", 0.01),
        x402_price_polyquant_usdc=_env_float(dotenv, "X402_PRICE_POLYQUANT_USDC", 0.05),
        x402_facilitator_url=_env_str(dotenv, "X402_FACILITATOR_URL", "https://facilitator.payai.network").rstrip("/"),
        x402_solana_fee_payer=_env_str(dotenv, "X402_SOLANA_FEE_PAYER", ""),
        credit_pack_usdc=_env_float(dotenv, "CREDIT_PACK_USDC", 10.00),
        credit_pack_credits=_env_int(dotenv, "CREDIT_PACK_CREDITS", 800),
        pro_monthly_usdc=_env_float(dotenv, "PRO_MONTHLY_USDC", 19.00),
        pro_monthly_credits=_env_int(dotenv, "PRO_MONTHLY_CREDITS", 5000),
        monthly_target_usdc=_env_float(dotenv, "MONTHLY_TARGET_USDC", 220.00),
        spotlight_boost_usdc=_env_float(dotenv, "SPOTLIGHT_BOOST_USDC", 5.00),
        spotlight_boost_hours=max(1, _env_int(dotenv, "SPOTLIGHT_BOOST_HOURS", 24)),
        gmgn_ref_code=_env_str(dotenv, "GMGN_REF_CODE", ""),
        trojan_ref_code=_env_str(dotenv, "TROJAN_REF_CODE", ""),
        axiom_ref_code=_env_str(dotenv, "AXIOM_REF_CODE", ""),
        bullx_ref_code=_env_str(dotenv, "BULLX_REF_CODE", ""),
        polyquant_state_path=_env_str(
            dotenv, "POLYQUANT_STATE_PATH", "/home/root/pred_arb_bot/data/poly_quant_state.json"
        ),
        polyquant_protect_delay_sec=max(5, _env_int(dotenv, "POLYQUANT_PROTECT_DELAY_SEC", 15)),
        polyquant_free_delay_sec=max(60, _env_int(dotenv, "POLYQUANT_FREE_DELAY_SEC", 1800)),
        cache_ttl_sec=max(10, _env_int(dotenv, "CACHE_TTL_SEC", 60)),
        free_daily_limit_per_ip=max(1, _env_int(dotenv, "FREE_DAILY_LIMIT_PER_IP", 50)),
        coingecko_api_key=_env_str(dotenv, "COINGECKO_API_KEY", ""),
        coingecko_api_tier=_env_str(dotenv, "COINGECKO_API_TIER", "public").lower(),
        telegram_bot_token=_env_str(dotenv, "TELEGRAM_BOT_TOKEN", ""),
        telegram_chat_id=_env_str(dotenv, "TELEGRAM_CHAT_ID", ""),
        telegram_topic_map=topic_map,
        owner_quiet_mode=_env_str(dotenv, "OWNER_QUIET_MODE", "true").lower() not in ("0", "false", "no", "off"),
        public_tg_bot_token=_env_str(dotenv, "PUBLIC_TG_BOT_TOKEN", ""),
        public_tg_webhook_secret=_env_str(dotenv, "PUBLIC_TG_WEBHOOK_SECRET", ""),
        public_tg_channel_id=_env_str(dotenv, "PUBLIC_TG_CHANNEL_ID", ""),
        x_api_key=_env_str(dotenv, "X_API_KEY", ""),
        x_api_secret=_env_str(dotenv, "X_API_SECRET", ""),
        x_access_token=_env_str(dotenv, "X_ACCESS_TOKEN", ""),
        x_access_secret=_env_str(dotenv, "X_ACCESS_SECRET", ""),
        x_oauth2_client_id=_env_str(dotenv, "X_OAUTH2_CLIENT_ID", ""),
        x_oauth2_client_secret=_env_str(dotenv, "X_OAUTH2_CLIENT_SECRET", ""),
        x_oauth2_access_token=_env_str(dotenv, "X_OAUTH2_ACCESS_TOKEN", ""),
        x_oauth2_refresh_token=_env_str(dotenv, "X_OAUTH2_REFRESH_TOKEN", ""),
        social_autopost_interval_sec=max(1800, _env_int(dotenv, "SOCIAL_AUTOPOST_INTERVAL_SEC", 7200)),
        social_autopost_enabled=_env_str(dotenv, "ENABLE_SOCIAL_AUTOPOST", "true").lower() not in ("0", "false", "no", "off"),
        x_radar_link_mode=_env_str(dotenv, "X_RADAR_LINK_MODE", "bio").lower() or "bio",
        helius_api_key=_env_str(dotenv, "HELIUS_API_KEY", ""),
    )
