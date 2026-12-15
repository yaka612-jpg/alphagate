"""8-Language Zero-AI-Quota Localization & Programmatic SEO Dictionary for AlphaGate.

Targets the 8 highest-ROI Solana DEX / Phantom / Telegram trading markets:
en, zh-TW, zh-CN, vi, ko, es, pt-BR, ru.
"""

from __future__ import annotations

from typing import Any

SUPPORTED_LANGS: tuple[str, ...] = (
    "en",
    "zh-TW",
    "zh-CN",
    "vi",
    "ko",
    "es",
    "pt-BR",
    "ru",
)

LANG_META: dict[str, dict[str, str]] = {
    "en": {"code": "en", "label": "EN", "native": "English", "flag": "🇺🇸"},
    "zh-TW": {"code": "zh-TW", "label": "繁中", "native": "繁體中文", "flag": "🇭🇰"},
    "zh-CN": {"code": "zh-CN", "label": "简中", "native": "简体中文", "flag": "🇨🇳"},
    "vi": {"code": "vi", "label": "VI", "native": "Tiếng Việt", "flag": "🇻🇳"},
    "ko": {"code": "ko", "label": "KO", "native": "한국어", "flag": "🇰🇷"},
    "es": {"code": "es", "label": "ES", "native": "Español", "flag": "🇪🇸"},
    "pt-BR": {"code": "pt-BR", "label": "PT", "native": "Português", "flag": "🇧🇷"},
    "ru": {"code": "ru", "label": "RU", "native": "Русский", "flag": "🇷🇺"},
}

_LANG_ALIASES: dict[str, str] = {
    "en": "en",
    "en-us": "en",
    "en-gb": "en",
    "zh-tw": "zh-TW",
    "zh-hk": "zh-TW",
    "zh-mo": "zh-TW",
    "zh-hant": "zh-TW",
    "zh-cn": "zh-CN",
    "zh-sg": "zh-CN",
    "zh-hans": "zh-CN",
    "zh": "zh-CN",
    "vi": "vi",
    "vi-vn": "vi",
    "ko": "ko",
    "ko-kr": "ko",
    "es": "es",
    "es-es": "es",
    "es-mx": "es",
    "es-ar": "es",
    "pt": "pt-BR",
    "pt-br": "pt-BR",
    "pt-pt": "pt-BR",
    "ru": "ru",
    "ru-ru": "ru",
    "uk": "ru",
}


def resolve_lang(
    query_lang: str | None = None,
    path_lang: str | None = None,
    accept_language: str | None = None,
) -> str:
    """Resolve best supported language from query param, URL path prefix, or Accept-Language."""
    for candidate in (query_lang, path_lang):
        if candidate:
            norm = _LANG_ALIASES.get(candidate.strip().lower())
            if norm:
                return norm
    if accept_language:
        parts = [p.strip().split(";")[0].lower() for p in accept_language.split(",") if p.strip()]
        for part in parts:
            if part in _LANG_ALIASES:
                return _LANG_ALIASES[part]
            base = part.split("-")[0]
            if base in _LANG_ALIASES:
                return _LANG_ALIASES[base]
    return "en"


UI_STRINGS: dict[str, dict[str, Any]] = {
    "en": {
        "brand_tagline": "Solana x402 Pre-Trade Guard, Jupiter Safe Swap & PolyQuant Alpha Gateway",
        "seo_title_tpl": "{symbol} Solana Scam Check, Token-2022 Audit & Safe Swap | AlphaGate",
        "seo_desc_tpl": "Live on-chain safety score ({score}/100, {guard}) for {symbol} on Solana. Check Token-2022 traps, whale concentration, exit slippage & swap safely via Jupiter.",
        "hero_title": "Verify Before You Swap. Pay Per Call with x402.",
        "hero_sub": "Zero-hallucination Solana Token-2022 honeypot defense, 24/7 RWA stock spreads, CLMM LP survival math, and 15s-shielded Polymarket whale consensus — in 8 languages.",
        "tab_guard": "1. Token Guard & Safe Swap",
        "tab_alpha": "2. PolyQuant & RWA / CLMM",
        "tab_keys": "3. Buy API Key / x402",
        "tab_growth": "4. 8-Lang SEO & MCP Hub",
        "cta_scan": "Run Free Risk Preview",
        "cta_swap_safe": "Safe Swap via Jupiter",
        "cta_unlock_x402": "Unlock Full Dossier (1 USDC / SOL)",
        "cta_buy_credits": "Buy 800 Credits (10 USDC)",
        "cta_buy_pro": "Buy Pro Monthly (19 USDC)",
        "goal_label": "Monthly Revenue Goal (Ultra + VPS)",
        "verdict": {
            "ALLOW": "SAFE TO SWAP",
            "WARN": "CAUTION — CHECK TRAPS",
            "BLOCK": "HIGH RISK — DO NOT SWAP",
        },
        "flags": {
            "permanent_delegate": "Token-2022 Permanent Delegate active (issuer can seize or burn holder tokens).",
            "transfer_fee": "Token-2022 Transfer Fee extension detected (hidden tax on every transfer/swap).",
            "non_transferable": "Token-2022 Non-Transferable soulbound extension active.",
            "mint_authority_active": "Mint authority is still active (supply can be inflated).",
            "freeze_authority_active": "Freeze authority is active (wallets can be blacklisted/frozen).",
            "wash_volume_anomaly": "Wash-trading volume anomaly detected (abnormal Vol/TVL or txn skew).",
            "whale_concentration_high": "Top-10 holders control a high share of circulating supply.",
            "high_exit_slippage": "Thin exit liquidity — high round-trip slippage on Jupiter.",
        },
        "strategies": {
            "SMART_WALLET": "Polymarket Sharp Whale Consensus",
            "WEATHER": "119-Member METAR Weather Edge",
            "NEGRISK": "NegRisk Exhaustive Arb Basket",
            "ENDGAME_BOND": "Endgame High-Yield Bond",
            "PROFIT_LOCK": "Verified HWM Profit-Lock Win",
        },
        "preview_hidden_tpl": "{count} deep on-chain risk metrics redacted in free preview. Unlock full Token-2022, whale & Kyle's Lambda dossier via 1 USDC or native SOL (x402), or Pro API Key.",
        "summary_tpl": "{symbol} scored {score}/100 ({verdict}) with ${tvl:,.0f} pool TVL. {extra}",
        "block_no_swap": "Swap CTA disabled by AlphaGate Guard because critical on-chain trap flags were detected.",
        "tg_cta_swap": "Safe Swap (Jupiter Protected)",
        "tg_cta_pro": "Unlock Real-Time Signals & API (19 USDC/mo)",
    },
    "zh-TW": {
        "brand_tagline": "Solana x402 交易前防貔貅閘道・Jupiter 安全兌換・PolyQuant 巨鯨信號台",
        "seo_title_tpl": "{symbol} Solana 防騙檢測、Token-2022 審計與安全兌換 | AlphaGate",
        "seo_desc_tpl": "{symbol} 即時鏈上安全評分 {score}/100（{guard}）。秒查 Token-2022 隱藏扣稅與沒收權限、巨鯨持倉及 Jupiter 出場滑點。",
        "hero_title": "落單前先過防伏閘門，支援 x402 按次收費與 8 國語言",
        "hero_sub": "整合 Solana Token-2022 貔貅審計、24/7 美股 RWA 折溢價、CLMM 最佳區間精算，以及 PolyQuant 29 巨鯨共識與氣象套利實時信號。",
        "tab_guard": "1. 代幣防伏 & 安全兌換",
        "tab_alpha": "2. PolyQuant & RWA / CLMM",
        "tab_keys": "3. 買 API Key / x402 結帳",
        "tab_growth": "4. 8 語 SEO & MCP 中心",
        "cta_scan": "免費快速掃描風險",
        "cta_swap_safe": "Jupiter 安全一鍵兌換",
        "cta_unlock_x402": "解鎖完整風控報告 (1 USDC / SOL)",
        "cta_buy_credits": "購買 800 次額度包 (10 USDC)",
        "cta_buy_pro": "開通 Pro 月費 + VIP (19 USDC)",
        "goal_label": "每月收入目標 (Google AI Ultra + VPS)",
        "verdict": {
            "ALLOW": "安全可交易",
            "WARN": "中度風險 — 請檢查陷阱",
            "BLOCK": "極高危貔貅 — 禁止買入",
        },
        "flags": {
            "permanent_delegate": "偵測到 Token-2022 永久代理權限（發行方可隨時轉走或銷毀你銀包代幣）。",
            "transfer_fee": "偵測到 Token-2022 隱藏轉帳稅擴展（買賣均會被自動抽稅）。",
            "non_transferable": "偵測到不可轉移擴展（買入後無法賣出）。",
            "mint_authority_active": "增發權限尚未放棄（項目方可無限印幣砸盤）。",
            "freeze_authority_active": "凍結權限尚未放棄（可隨時凍結買家地址）。",
            "wash_volume_anomaly": "偵測到異常刷量成交（Vol/TVL 過高或買賣筆數嚴重失衡）。",
            "whale_concentration_high": "前 10 大巨鯨持倉過度集中，存在集中砸盤風險。",
            "high_exit_slippage": "出場流動性偏薄，Jupiter 雙向實測滑點過高。",
        },
        "strategies": {
            "SMART_WALLET": "Polymarket 聰明錢巨鯨共識",
            "WEATHER": "119 模型 METAR 氣象偏差套利",
            "NEGRISK": "NegRisk 窮舉無風險套利籃",
            "ENDGAME_BOND": "尾盤高息債券機會",
            "PROFIT_LOCK": "鏈上已驗證移動鎖利止盈",
        },
        "preview_hidden_tpl": "免費預覽已隱藏 {count} 項深度鏈上風險證據。透過 1 USDC 或直接轉等值 SOL（或用 Pro API Key）即時解鎖 Token-2022、巨鯨與 Kyle's Lambda 報告。",
        "summary_tpl": "{symbol} 安全評分 {score}/100（{verdict}），主池 TVL 約 ${tvl:,.0f}。{extra}",
        "block_no_swap": "AlphaGate 防護已停用兌換按鈕：偵測到致命鏈上陷阱權限。",
        "tg_cta_swap": "Jupiter 安全兌換通道",
        "tg_cta_pro": "解鎖實時巨鯨信號與 API (19 USDC/月)",
    },
    "zh-CN": {
        "brand_tagline": "Solana x402 交易前防貔貅网关・Jupiter 安全兑换・PolyQuant 巨鲸信号台",
        "seo_title_tpl": "{symbol} Solana 防骗检测、Token-2022 审计与安全兑换 | AlphaGate",
        "seo_desc_tpl": "{symbol} 实时链上安全评分 {score}/100（{guard}）。一键排查 Token-2022 隐藏税、巨鲸控盘与 Jupiter 真实滑点。",
        "hero_title": "交易前先过防坑闸门，支持 x402 按次付费与 8 国语言",
        "hero_sub": "聚合 Solana Token-2022 貔貅审计、24/7 美股 RWA 折溢价、CLMM 区间精算，以及 PolyQuant 聪明钱巨鲸共识实时信号。",
        "tab_guard": "1. 代币防坑 & 安全兑换",
        "tab_alpha": "2. PolyQuant & RWA / CLMM",
        "tab_keys": "3. 购买 API Key / x402",
        "tab_growth": "4. 8 语 SEO & MCP 中心",
        "cta_scan": "免费快速扫描风险",
        "cta_swap_safe": "Jupiter 安全一键兑换",
        "cta_unlock_x402": "解锁完整风控报告 (1 USDC / SOL)",
        "cta_buy_credits": "购买 800 次额度包 (10 USDC)",
        "cta_buy_pro": "开通 Pro 月费 + VIP (19 USDC)",
        "goal_label": "每月营收目标 (Google AI Ultra + VPS)",
        "verdict": {
            "ALLOW": "安全可交易",
            "WARN": "中度风险 — 需核查",
            "BLOCK": "高危貔貅 — 禁止买入",
        },
        "flags": {
            "permanent_delegate": "检测到 Token-2022 永久代理权限（发行方可转走或销毁持仓）。",
            "transfer_fee": "检测到 Token-2022 隐藏转账税扩展。",
            "non_transferable": "检测到不可转移扩展（买入后无法卖出）。",
            "mint_authority_active": "增发权限未放弃（存在无限印币砸盘风险）。",
            "freeze_authority_active": "冻结权限未放弃（可能拉黑冻结钱包）。",
            "wash_volume_anomaly": "检测到异常刷量交易（Vol/TVL 异常或买卖失衡）。",
            "whale_concentration_high": "前 10 大巨鲸持仓高度集中。",
            "high_exit_slippage": "退出流动性不足，Jupiter 往返滑点偏高。",
        },
        "strategies": {
            "SMART_WALLET": "Polymarket 聪明钱巨鲸共识",
            "WEATHER": "119 模型 METAR 气象套利",
            "NEGRISK": "NegRisk 穷举无风险套利篮",
            "ENDGAME_BOND": "尾盘高息机会",
            "PROFIT_LOCK": "链上已验证移动锁利止盈",
        },
        "preview_hidden_tpl": "免费预览已隐藏 {count} 项深度风险指标。通过 1 USDC 或直接转等值 SOL（或 Pro Key）解锁完整报告。",
        "summary_tpl": "{symbol} 安全评分 {score}/100（{verdict}），主池 TVL 约 ${tvl:,.0f}。{extra}",
        "block_no_swap": "AlphaGate 已拦截兑换按钮：检测到致命链上陷阱。",
        "tg_cta_swap": "Jupiter 安全兑换通道",
        "tg_cta_pro": "解锁实时信号与 API (19 USDC/月)",
    },
    "vi": {
        "brand_tagline": "Cổng Bảo Vệ Giao Dịch Solana x402, Swap Jupiter An Toàn & Tín Hiệu Cá Voi PolyQuant",
        "seo_title_tpl": "Kiểm tra lừa đảo {symbol} Solana, Audit Token-2022 & Swap An Toàn | AlphaGate",
        "seo_desc_tpl": "Điểm an toàn on-chain của {symbol}: {score}/100 ({guard}). Kiểm tra bẫy Token-2022, ví cá voi, trượt giá Jupiter trước khi mua.",
        "hero_title": "Kiểm Tra Trước Khi Swap. Thanh Toán Theo Lượt Bằng x402.",
        "hero_sub": "Phát hiện honeypot Token-2022 trên Solana, chênh lệch cổ phiếu RWA 24/7, tối ưu vùng LP CLMM và tín hiệu cá voi Polymarket bằng 8 ngôn ngữ.",
        "tab_guard": "1. Quét Token & Swap An Toàn",
        "tab_alpha": "2. PolyQuant & RWA / CLMM",
        "tab_keys": "3. Mua API Key / x402",
        "tab_growth": "4. SEO 8 Ngôn Ngữ & MCP",
        "cta_scan": "Quét Rủi Ro Miễn Phí",
        "cta_swap_safe": "Swap An Toàn Qua Jupiter",
        "cta_unlock_x402": "Mở Hồ Sơ Đầy Đủ (1 USDC / SOL)",
        "cta_buy_credits": "Mua Gói 800 Lượt (10 USDC)",
        "cta_buy_pro": "Gói Pro Hàng Tháng (19 USDC)",
        "goal_label": "Mục Tiêu Doanh Thu Tháng (Ultra + VPS)",
        "verdict": {
            "ALLOW": "AN TOÀN ĐỂ SWAP",
            "WARN": "CẢNH BÁO — KIỂM TRA BẪY",
            "BLOCK": "NGUY HIỂM CAO — KHÔNG MUA",
        },
        "flags": {
            "permanent_delegate": "Phát hiện quyền Permanent Delegate Token-2022 (nhà phát hành có thể thu hồi token).",
            "transfer_fee": "Phát hiện thuế ẩn Transfer Fee trên Token-2022.",
            "non_transferable": "Token bị khóa không thể chuyển nhượng (honeypot).",
            "mint_authority_active": "Quyền Mint vẫn mở (có thể in thêm nguồn cung).",
            "freeze_authority_active": "Quyền Freeze vẫn mở (ví có thể bị đóng băng).",
            "wash_volume_anomaly": "Phát hiện khối lượng giao dịch ảo bất thường (Wash Volume).",
            "whale_concentration_high": "Top 10 ví cá voi nắm giữ tỷ lệ nguồn cung quá cao.",
            "high_exit_slippage": "Thanh khoản thoát mỏng — trượt giá cao trên Jupiter.",
        },
        "strategies": {
            "SMART_WALLET": "Đồng Thuận Cá Voi Polymarket",
            "WEATHER": "Lợi Thế Thời Tiết METAR 119 Mô Hình",
            "NEGRISK": "Rổ Arbitrage NegRisk",
            "ENDGAME_BOND": "Cơ Hội Trái Phiếu Cuối Trận",
            "PROFIT_LOCK": "Chốt Lời HWM Đã Xác Thực",
        },
        "preview_hidden_tpl": "Đã ẩn {count} chỉ số rủi ro chuyên sâu ở bản miễn phí. Mở khóa đầy đủ bằng 1 USDC hoặc SOL trực tiếp (x402) hay Pro Key.",
        "summary_tpl": "{symbol} đạt {score}/100 ({verdict}) với thanh khoản pool ${tvl:,.0f}. {extra}",
        "block_no_swap": "Nút Swap đã bị khóa vì phát hiện bẫy on-chain nghiêm trọng.",
        "tg_cta_swap": "Swap An Toàn (Jupiter)",
        "tg_cta_pro": "Mở Tín Hiệu Thời Gian Thực (19 USDC/tháng)",
    },
    "ko": {
        "brand_tagline": "Solana x402 사전 거래 보안 게이트, Jupiter 안전 스왑 & PolyQuant 고래 시그널",
        "seo_title_tpl": "{symbol} 솔라나 스캠 검사, Token-2022 감사 및 안전 스왑 | AlphaGate",
        "seo_desc_tpl": "{symbol} 실시간 온체인 안전 점수 {score}/100 ({guard}). Token-2022 허니팟, 고래 집중도 및 Jupiter 슬리피지를 즉시 확인하세요.",
        "hero_title": "스왑 전 필수 온체인 검증. x402 호출당 USDC 결제.",
        "hero_sub": "Solana Token-2022 스캠 탐지, 24/7 미국 주식 RWA 차익거래, CLMM LP 범위 최적화 및 Polymarket 고래 컨센서스 시그널을 8개 언어로 제공합니다.",
        "tab_guard": "1. 토큰 보안 & 안전 스왑",
        "tab_alpha": "2. PolyQuant & RWA / CLMM",
        "tab_keys": "3. API 키 구매 / x402",
        "tab_growth": "4. 8개국 SEO & MCP 허브",
        "cta_scan": "무료 위험 미리보기",
        "cta_swap_safe": "Jupiter 안전 스왑",
        "cta_unlock_x402": "전체 리포트 잠금 해제 (1 USDC / SOL)",
        "cta_buy_credits": "800 크레딧 팩 구매 (10 USDC)",
        "cta_buy_pro": "Pro 월간 구독 (19 USDC)",
        "goal_label": "월간 수익 목표 (Ultra + VPS)",
        "verdict": {
            "ALLOW": "스왑 안전",
            "WARN": "주의 — 리스크 확인 필요",
            "BLOCK": "고위험 스캠 — 매수 금지",
        },
        "flags": {
            "permanent_delegate": "Token-2022 영구 위임 권한 활성 (발행자가 토큰을 회수할 수 있음).",
            "transfer_fee": "Token-2022 숨겨진 전송 수수료 확장이 감지됨.",
            "non_transferable": "전송 불가(매도 불가) 확장이 활성화됨.",
            "mint_authority_active": "민트 권한이 살아있음 (무제한 추가 발행 위험).",
            "freeze_authority_active": "동결 권한이 살아있음 (지갑 동결 위험).",
            "wash_volume_anomaly": "자전거래(워시 트레이딩) 거래량 이상 징후 감지.",
            "whale_concentration_high": "상위 10개 고래 지갑의 물량 집중도가 높음.",
            "high_exit_slippage": "유동성 부족으로 Jupiter 왕복 슬리피지가 매우 높음.",
        },
        "strategies": {
            "SMART_WALLET": "Polymarket 스마트머니 고래 컨센서스",
            "WEATHER": "119-앙상블 METAR 기상 엣지",
            "NEGRISK": "NegRisk 무위험 차익 바스켓",
            "ENDGAME_BOND": "종료 임박 고수익 본드",
            "PROFIT_LOCK": "검증된 HWM 트레일링 익절",
        },
        "preview_hidden_tpl": "무료 미리보기에서 {count}개의 심층 리스크 지표가 가려졌습니다. 1 USDC 또는 네이티브 SOL 결제(x402)나 Pro 키로 전체 보고서를 해제하세요.",
        "summary_tpl": "{symbol} 안전 점수 {score}/100 ({verdict}), 풀 TVL ${tvl:,.0f}. {extra}",
        "block_no_swap": "치명적인 온체인 함정이 감지되어 안전 스왑 버튼이 차단되었습니다.",
        "tg_cta_swap": "Jupiter 안전 스왑 바로가기",
        "tg_cta_pro": "실시간 시그널 & API 구독 (19 USDC/월)",
    },
    "es": {
        "brand_tagline": "Escudo Pre-Swap Solana x402, Swap Seguro en Jupiter y Señales PolyQuant",
        "seo_title_tpl": "Verificar Token {symbol} en Solana, Auditoría Token-2022 y Swap Seguro | AlphaGate",
        "seo_desc_tpl": "Puntuación de seguridad on-chain de {symbol}: {score}/100 ({guard}). Detecta trampas Token-2022, ballenas y deslizamiento en Jupiter.",
        "hero_title": "Verifica Antes de Hacer Swap. Paga por Llamada con x402.",
        "hero_sub": "Defensa anti-honeypot Token-2022 en Solana, arbitraje RWA 24/7, optimizador CLMM y consenso de ballenas Polymarket en 8 idiomas.",
        "tab_guard": "1. Escudo Token & Swap",
        "tab_alpha": "2. PolyQuant & RWA / CLMM",
        "tab_keys": "3. Comprar API Key / x402",
        "tab_growth": "4. SEO 8 Idiomas & MCP",
        "cta_scan": "Escaneo Rápido Gratis",
        "cta_swap_safe": "Swap Seguro vía Jupiter",
        "cta_unlock_x402": "Desbloquear Informe (1 USDC / SOL)",
        "cta_buy_credits": "Comprar 800 Créditos (10 USDC)",
        "cta_buy_pro": "Plan Pro Mensual (19 USDC)",
        "goal_label": "Meta Mensual (Ultra + VPS)",
        "verdict": {
            "ALLOW": "SEGURO PARA SWAP",
            "WARN": "PRECAUCIÓN — REVISAR",
            "BLOCK": "ALTO RIESGO — NO COMPRAR",
        },
        "flags": {
            "permanent_delegate": "Permanent Delegate activo en Token-2022 (el emisor puede confiscar tokens).",
            "transfer_fee": "Impuesto oculto Transfer Fee detectado en Token-2022.",
            "non_transferable": "Extensión Non-Transferable activa (no se puede vender).",
            "mint_authority_active": "Autoridad de emisión (Mint) activa.",
            "freeze_authority_active": "Autoridad de congelación (Freeze) activa.",
            "wash_volume_anomaly": "Anomalía de volumen artificial (wash trading) detectada.",
            "whale_concentration_high": "Alta concentración en las 10 mayores ballenas.",
            "high_exit_slippage": "Liquidez de salida baja — alto deslizamiento en Jupiter.",
        },
        "strategies": {
            "SMART_WALLET": "Consenso de Ballenas Polymarket",
            "WEATHER": "Ventaja Climática METAR 119-Modelos",
            "NEGRISK": "Cesta Arbitraje NegRisk",
            "ENDGAME_BOND": "Bono de Cierre Alto Rendimiento",
            "PROFIT_LOCK": "Ganancia Verificada Profit-Lock",
        },
        "preview_hidden_tpl": "{count} alertas avanzadas ocultas en vista gratuita. Desbloquea con 1 USDC o SOL directo (x402) o API Key Pro.",
        "summary_tpl": "{symbol} obtuvo {score}/100 ({verdict}) con ${tvl:,.0f} de TVL. {extra}",
        "block_no_swap": "Botón de Swap deshabilitado por detección de trampa crítica on-chain.",
        "tg_cta_swap": "Swap Seguro (Jupiter)",
        "tg_cta_pro": "Desbloquear Señales y API (19 USDC/mes)",
    },
    "pt-BR": {
        "brand_tagline": "Proteção Pré-Swap Solana x402, Swap Seguro Jupiter e Sinais PolyQuant",
        "seo_title_tpl": "Verificar Token {symbol} na Solana, Auditoria Token-2022 e Swap Seguro | AlphaGate",
        "seo_desc_tpl": "Nota de segurança on-chain para {symbol}: {score}/100 ({guard}). Cheque armadilhas Token-2022, baleias e slippage na Jupiter.",
        "hero_title": "Verifique Antes do Swap. Pague por Chamada com x402.",
        "hero_sub": "Auditoria anti-honeypot Token-2022 na Solana, arbitragem de ações RWA 24/7, faixa ideal CLMM e consenso de baleias Polymarket em 8 idiomas.",
        "tab_guard": "1. Auditoria & Swap Seguro",
        "tab_alpha": "2. PolyQuant & RWA / CLMM",
        "tab_keys": "3. Comprar API Key / x402",
        "tab_growth": "4. SEO 8 Idiomas & MCP",
        "cta_scan": "Análise Rápida Grátis",
        "cta_swap_safe": "Swap Seguro via Jupiter",
        "cta_unlock_x402": "Desbloquear Dossiê (1 USDC / SOL)",
        "cta_buy_credits": "Comprar 800 Créditos (10 USDC)",
        "cta_buy_pro": "Plano Pro Mensal (19 USDC)",
        "goal_label": "Meta Mensal (Ultra + VPS)",
        "verdict": {
            "ALLOW": "SEGURO PARA SWAP",
            "WARN": "ATENÇÃO — VERIFICAR",
            "BLOCK": "ALTO RISCO — NÃO COMPRE",
        },
        "flags": {
            "permanent_delegate": "Permanent Delegate ativo no Token-2022 (emissor pode confiscar saldo).",
            "transfer_fee": "Taxa oculta Transfer Fee detectada no Token-2022.",
            "non_transferable": "Extensão Non-Transferable ativa (bloqueia venda).",
            "mint_authority_active": "Autoridade de Mint ainda ativa (risco de inflação).",
            "freeze_authority_active": "Autoridade de Freeze ativa (carteira pode ser congelada).",
            "wash_volume_anomaly": "Volume artificial (wash trading) detectado.",
            "whale_concentration_high": "Top 10 baleias concentram grande parte da oferta.",
            "high_exit_slippage": "Liquidez de saída baixa — alto slippage na Jupiter.",
        },
        "strategies": {
            "SMART_WALLET": "Consenso de Baleias Polymarket",
            "WEATHER": "Edge Meteorológico METAR 119-Modelos",
            "NEGRISK": "Cesta Arbitragem NegRisk",
            "ENDGAME_BOND": "Título de Fechamento",
            "PROFIT_LOCK": "Lucro Verificado Profit-Lock",
        },
        "preview_hidden_tpl": "{count} métricas avançadas ocultas no modo grátis. Desbloqueie com 1 USDC ou SOL direto (x402) ou Pro Key.",
        "summary_tpl": "{symbol} marcou {score}/100 ({verdict}) com TVL de ${tvl:,.0f}. {extra}",
        "block_no_swap": "Botão de Swap desativado por detecção de armadilha crítica.",
        "tg_cta_swap": "Swap Seguro (Jupiter)",
        "tg_cta_pro": "Desbloquear Sinais & API (19 USDC/mês)",
    },
    "ru": {
        "brand_tagline": "Solana x402 Защита До Свапа, Безопасный Jupiter Swap и Сигналы PolyQuant",
        "seo_title_tpl": "Проверка {symbol} в Solana, Аудит Token-2022 и Безопасный Swap | AlphaGate",
        "seo_desc_tpl": "Ончейн-оценка безопасности {symbol}: {score}/100 ({guard}). Проверка ловушек Token-2022, китов и проскальзывания Jupiter.",
        "hero_title": "Проверяй До Свапа. Оплата За Вызов Через x402.",
        "hero_sub": "Анти-ханипот аудит Token-2022 в Solana, арбитраж RWA 24/7, оптимизатор CLMM и консенсус китов Polymarket на 8 языках.",
        "tab_guard": "1. Проверка & Jupiter Swap",
        "tab_alpha": "2. PolyQuant & RWA / CLMM",
        "tab_keys": "3. Купить API Key / x402",
        "tab_growth": "4. 8-Яз. SEO & MCP Хаб",
        "cta_scan": "Бесплатная Проверка",
        "cta_swap_safe": "Безопасный Swap в Jupiter",
        "cta_unlock_x402": "Открыть Полный Отчет (1 USDC / SOL)",
        "cta_buy_credits": "Купить 800 Кредитов (10 USDC)",
        "cta_buy_pro": "Pro Подписка / Мес (19 USDC)",
        "goal_label": "Месячная Цель (Ultra + VPS)",
        "verdict": {
            "ALLOW": "БЕЗОПАСНО ДЛЯ СВАПА",
            "WARN": "ОСТОРОЖНО — ПРОВЕРЬТЕ РИСКИ",
            "BLOCK": "ВЫСОКИЙ РИСК — НЕ ПОКУПАТЬ",
        },
        "flags": {
            "permanent_delegate": "Активен Token-2022 Permanent Delegate (эмитент может списать токены).",
            "transfer_fee": "Обнаружена скрытая комиссия Transfer Fee в Token-2022.",
            "non_transferable": "Токен непередаваемый (honeypot — нельзя продать).",
            "mint_authority_active": "Права доэмиссии (Mint) не отозваны.",
            "freeze_authority_active": "Права заморозки (Freeze) активны.",
            "wash_volume_anomaly": "Обнаружена накрутка объема (wash trading).",
            "whale_concentration_high": "Высокая концентрация у Топ-10 китов.",
            "high_exit_slippage": "Низкая ликвидность выхода — высокое проскальзывание в Jupiter.",
        },
        "strategies": {
            "SMART_WALLET": "Консенсус Китов Polymarket",
            "WEATHER": "Метео-арбитраж METAR (119 моделей)",
            "NEGRISK": "Арбитражная Корзина NegRisk",
            "ENDGAME_BOND": "Финальный Бонд",
            "PROFIT_LOCK": "Подтвержденный Профит-Лок HWM",
        },
        "preview_hidden_tpl": "В бесплатном превью скрыто {count} глубоких рисков. Откройте за 1 USDC или SOL напрямую (x402) или через Pro Key.",
        "summary_tpl": "{symbol}: оценка {score}/100 ({verdict}), TVL пула ${tvl:,.0f}. {extra}",
        "block_no_swap": "Кнопка обмена отключена защитой AlphaGate из-за критической ловушки.",
        "tg_cta_swap": "Безопасный Swap (Jupiter)",
        "tg_cta_pro": "Открыть Сигналы и API (19 USDC/мес)",
    },
}


SIMPLE_UI_EXTRAS: dict[str, dict[str, Any]] = {
    "en": {
        "mode_simple": "🌱 Simple",
        "mode_pro": "⚙️ Pro / API",
        "connect_wallet": "👻 Connect Phantom",
        "simple_hero_title": "Check Any Solana Token in 3 Seconds",
        "simple_hero_sub": "Enter a token symbol or contract address for a plain-English safety score, pool depth check, and protected Jupiter swap.",
        "search_placeholder": "Paste any new Solana coin mint address, or pick a trending coin below...",
        "hot_new_coins_label": "🔥 Live New & Trending Coins (1-Click Check):",
        "lbl_price": "Current Price",
        "lbl_liquidity": "Pool Liquidity",
        "lbl_verdict": "Safety Verdict",
        "lbl_swap_amount": "Swap Amount (USDC)",
        "deep_box_title": "🔍 Deep Honeypot & Whale Check (1 USDC / SOL)",
        "deep_box_bullets": [
            "Checks Token-2022 permanent seizure & hidden tax extensions",
            "Verifies Mint / Freeze authority revocation on Solana RPC",
            "Measures Top-10 whale share & real Jupiter exit slippage",
        ],
        "whales_card_title": "🐋 Polymarket Smart-Money Verified Wins",
        "whales_private_note": "🟢 Auto-updating closed profit-locks · Live copy-feed is private",
        "rwa_card_title": "📈 24/7 Tokenized US Stocks on Solana (Free)",
    },
    "zh-TW": {
        "mode_simple": "🌱 簡易版",
        "mode_pro": "⚙️ 專業 / API",
        "connect_wallet": "👻 連接 Phantom",
        "simple_hero_title": "3 秒檢查 Solana 代幣安唔安全",
        "simple_hero_sub": "輸入代幣名稱或合約地址，即睇紅綠燈防騙評分、真實資金池深度，並經 Jupiter 安全兌換。",
        "search_placeholder": "貼上任何新幣 Mint 合約地址，或點選下方實時熱門新幣...",
        "hot_new_coins_label": "🔥 實時新幣／高熱度池（點擊即查）：",
        "lbl_price": "目前價格",
        "lbl_liquidity": "資金池深度",
        "lbl_verdict": "安全建議",
        "lbl_swap_amount": "兌換金額 (USDC)",
        "deep_box_title": "🔍 深度莊家與黑權限體檢 (1 USDC / 直接收 SOL)",
        "deep_box_bullets": [
            "排查 Token-2022「隨時沒收代幣」同隱藏買賣抽稅",
            "即時驗證增發 (Mint) 及凍結銀包 (Freeze) 權限",
            "計算前 10 大莊家持倉比例與大額賣出真實滑點",
        ],
        "whales_card_title": "🐋 Polymarket 聰明錢最新止盈實績",
        "whales_private_note": "🟢 自動同步已結算止盈實績 · 實盤跟單暫不對外開放",
        "rwa_card_title": "📈 24/7 鏈上美股折溢價速覽（免費）",
    },
    "zh-CN": {
        "mode_simple": "🌱 简易版",
        "mode_pro": "⚙️ 专业 / API",
        "connect_wallet": "👻 连接 Phantom",
        "simple_hero_title": "3 秒检查 Solana 代币安不安全",
        "simple_hero_sub": "输入代币名称或合约地址，立看红绿灯防骗评分、资金池深度，并通过 Jupiter 安全兑换。",
        "search_placeholder": "粘贴任意新币 Mint 合约地址，或点击下方实时热门新币...",
        "hot_new_coins_label": "🔥 实时新币／高热度池（点击即查）：",
        "lbl_price": "当前价格",
        "lbl_liquidity": "资金池深度",
        "lbl_verdict": "安全建议",
        "lbl_swap_amount": "兑换金额 (USDC)",
        "deep_box_title": "🔍 深度庄家与黑权限体检 (1 USDC / 直接收 SOL)",
        "deep_box_bullets": [
            "排查 Token-2022 永久没收与隐藏转账税扩展",
            "实时验证增发 (Mint) 及冻结钱包 (Freeze) 权限",
            "测算前 10 大巨鲸控盘比例与真实卖出滑点",
        ],
        "whales_card_title": "🐋 Polymarket 聪明钱最新止盈实绩",
        "whales_private_note": "🟢 自动同步已结算止盈实绩 · 实盘跟单暂不对外开放",
        "rwa_card_title": "📈 24/7 链上美股折溢价速览（免费）",
    },
    "vi": {
        "mode_simple": "🌱 Cơ bản",
        "mode_pro": "⚙️ Chuyên nghiệp",
        "connect_wallet": "👻 Kết nối Phantom",
        "simple_hero_title": "Kiểm Tra Token Solana Trong 3 Giây",
        "simple_hero_sub": "Nhập tên token hoặc địa chỉ mint để xem điểm an toàn, độ sâu thanh khoản và swap an toàn qua Jupiter.",
        "search_placeholder": "Dán địa chỉ mint token mới bất kỳ hoặc chọn coin hot bên dưới...",
        "hot_new_coins_label": "🔥 Token Mới & Xu Hướng (Chạm để quét):",
        "lbl_price": "Giá hiện tại",
        "lbl_liquidity": "Thanh khoản Pool",
        "lbl_verdict": "Khuyến nghị",
        "lbl_swap_amount": "Số tiền Swap (USDC)",
        "deep_box_title": "🔍 Kiểm Tra Honeypot & Cá Voi (1 USDC / SOL)",
        "deep_box_bullets": [
            "Phát hiện quyền thu hồi token & thuế ẩn Token-2022",
            "Kiểm tra quyền Mint / Freeze trực tiếp trên Solana RPC",
            "Đo tỷ lệ Top-10 ví cá voi & độ trượt giá khi bán",
        ],
        "whales_card_title": "🐋 Lịch Sử Chốt Lời Cá Voi Polymarket",
        "whales_private_note": "🟢 Tự động cập nhật lệnh chốt lời · Tín hiệu trực tiếp đang đóng",
        "rwa_card_title": "📈 Cổ Phiếu Mỹ RWA 24/7 Trên Solana (Miễn phí)",
    },
    "ko": {
        "mode_simple": "🌱 간편 모드",
        "mode_pro": "⚙️ 전문가 / API",
        "connect_wallet": "👻 Phantom 연결",
        "simple_hero_title": "솔라나 토큰 3초 스캠 검사",
        "simple_hero_sub": "토큰 이름이나 민트 주소를 입력해 안전 점수, 유동성 깊이를 확인하고 Jupiter로 안전하게 스왑하세요.",
        "search_placeholder": "신규 코인 민트 주소를 붙여넣거나 아래 실시간 인기 코인을 선택하세요...",
        "hot_new_coins_label": "🔥 실시간 신규 & 인기 코인 (원클릭 검사):",
        "lbl_price": "현재 가격",
        "lbl_liquidity": "풀 유동성(TVL)",
        "lbl_verdict": "안전 판정",
        "lbl_swap_amount": "스왑 금액 (USDC)",
        "deep_box_title": "🔍 심층 허니팟 & 고래 정밀 검사 (1 USDC / SOL)",
        "deep_box_bullets": [
            "Token-2022 토큰 회수 권한 및 숨겨진 수수료 탐지",
            "Solana RPC 민트(Mint) / 동결(Freeze) 권한 확인",
            "상위 10개 고래 집중도 및 실제 Jupiter 슬리피지 측정",
        ],
        "whales_card_title": "🐋 Polymarket 스마트머니 검증 익절 기록",
        "whales_private_note": "🟢 확정 익절 기록 자동 업데이트 · 실시간 시그널 비공개",
        "rwa_card_title": "📈 24/7 솔라나 미국 주식 RWA 가격 (무료)",
    },
    "es": {
        "mode_simple": "🌱 Modo Simple",
        "mode_pro": "⚙️ Pro / API",
        "connect_wallet": "👻 Conectar Phantom",
        "simple_hero_title": "Verifica Cualquier Token de Solana en 3 Segundos",
        "simple_hero_sub": "Ingresa el símbolo o contrato para ver la puntuación de seguridad, liquidez real y hacer swap seguro en Jupiter.",
        "search_placeholder": "Pega la dirección mint de cualquier token nuevo o elige uno abajo...",
        "hot_new_coins_label": "🔥 Nuevos Tokens en Tendencia (1 Clic):",
        "lbl_price": "Precio Actual",
        "lbl_liquidity": "Liquidez del Pool",
        "lbl_verdict": "Recomendación",
        "lbl_swap_amount": "Monto Swap (USDC)",
        "deep_box_title": "🔍 Auditoría Profunda y Ballenas (1 USDC / SOL)",
        "deep_box_bullets": [
            "Detecta trampas Token-2022 y comisiones ocultas",
            "Verifica permisos de Mint y Freeze en Solana RPC",
            "Mide concentración de Top-10 ballenas y slippage real",
        ],
        "whales_card_title": "🐋 Ganancias Verificadas en Polymarket",
        "whales_private_note": "🟢 Actualización automática · Señales en vivo privadas",
        "rwa_card_title": "📈 Acciones EE.UU. 24/7 en Solana (Gratis)",
    },
    "pt-BR": {
        "mode_simple": "🌱 Modo Simples",
        "mode_pro": "⚙️ Pro / API",
        "connect_wallet": "👻 Conectar Phantom",
        "simple_hero_title": "Verifique Qualquer Token Solana em 3 Segundos",
        "simple_hero_sub": "Digite o nome ou contrato para ver a nota de segurança, liquidez real e fazer swap seguro via Jupiter.",
        "search_placeholder": "Cole o endereço mint de qualquer token novo ou escolha abaixo...",
        "hot_new_coins_label": "🔥 Novos Tokens em Alta (1 Clique):",
        "lbl_price": "Preço Atual",
        "lbl_liquidity": "Liquidez (TVL)",
        "lbl_verdict": "Recomendação",
        "lbl_swap_amount": "Valor Swap (USDC)",
        "deep_box_title": "🔍 Auditoria Completa & Baleias (1 USDC / SOL)",
        "deep_box_bullets": [
            "Detecta armadilhas Token-2022 e taxas ocultas",
            "Verifica autoridade de Mint e Freeze na Solana RPC",
            "Mede concentração Top-10 baleias e slippage real",
        ],
        "whales_card_title": "🐋 Lucros Verificados no Polymarket",
        "whales_private_note": "🟢 Atualização automática · Sinais ao vivo privados",
        "rwa_card_title": "📈 Ações dos EUA 24/7 na Solana (Grátis)",
    },
    "ru": {
        "mode_simple": "🌱 Простой",
        "mode_pro": "⚙️ Профи / API",
        "connect_wallet": "👻 Подключить Phantom",
        "simple_hero_title": "Проверка Любого Токена Solana за 3 Секунды",
        "simple_hero_sub": "Введите тикер или адрес контракта для быстрой оценки безопасности, глубины пула и безопасного обмена в Jupiter.",
        "search_placeholder": "Вставьте адрес mint нового токена или выберите трендовый ниже...",
        "hot_new_coins_label": "🔥 Новые и Трендовые Токены (1 клик):",
        "lbl_price": "Текущая цена",
        "lbl_liquidity": "Ликвидность пула",
        "lbl_verdict": "Вердикт",
        "lbl_swap_amount": "Сумма обмена (USDC)",
        "deep_box_title": "🔍 Глубокий Аудит и Киты (1 USDC / SOL)",
        "deep_box_bullets": [
            "Проверка скрытых налогов и конфискации Token-2022",
            "Проверка прав Mint и Freeze напрямую в Solana RPC",
            "Доля Топ-10 китов и реальное проскальзывание Jupiter",
        ],
        "whales_card_title": "🐋 Подтвержденные Сделки Polymarket",
        "whales_private_note": "🟢 Автообновление закрытых сделок · Живые сигналы закрыты",
        "rwa_card_title": "📈 Акции США 24/7 в сети Solana (Бесплатно)",
    },
}


def get_ui_strings(lang: str) -> dict[str, Any]:
    norm = resolve_lang(query_lang=lang)
    data = dict(UI_STRINGS.get(norm, UI_STRINGS["en"]))
    data.update(SIMPLE_UI_EXTRAS.get(norm, SIMPLE_UI_EXTRAS["en"]))
    data["lang"] = norm
    data["languages"] = [LANG_META[code] for code in SUPPORTED_LANGS]
    return data


def localize_risk_flags(flag_keys: list[str], lang: str) -> list[str]:
    norm = resolve_lang(query_lang=lang)
    table = UI_STRINGS.get(norm, UI_STRINGS["en"])["flags"]
    en_table = UI_STRINGS["en"]["flags"]
    return [table.get(k) or en_table.get(k) or k for k in flag_keys]


def localize_audit_summary(report: dict[str, Any], lang: str) -> str:
    norm = resolve_lang(query_lang=lang)
    ui = UI_STRINGS.get(norm, UI_STRINGS["en"])
    guard = str(report.get("swap_guard", "WARN"))
    verdict_text = ui["verdict"].get(guard, guard)
    symbol = str(report.get("symbol") or "TOKEN")
    score = int(report.get("safety_score") or 0)
    tvl = float(report.get("tvl_usd") or 0.0)
    if report.get("tier") == "free_preview":
        hidden = int(report.get("hidden_flags_count") or 0)
        extra = ui["preview_hidden_tpl"].format(count=hidden) if hidden > 0 else ui["cta_swap_safe"]
    else:
        flags = localize_risk_flags(list(report.get("risk_flag_keys") or []), norm)
        extra = " | ".join(flags[:3]) if flags else verdict_text
    return ui["summary_tpl"].format(symbol=symbol, score=score, verdict=verdict_text, tvl=tvl, extra=extra)


def localize_polyquant_signal(item: dict[str, Any], lang: str) -> dict[str, Any]:
    norm = resolve_lang(query_lang=lang)
    ui = UI_STRINGS.get(norm, UI_STRINGS["en"])
    strat = str(item.get("strategy") or "SMART_WALLET")
    strat_label = ui["strategies"].get(strat, strat)
    label = str(item.get("label") or "Polymarket Signal")
    avg_p = item.get("avg_price")
    price_str = f"@ ${float(avg_p):.3f}" if isinstance(avg_p, (int, float)) else ""
    out = dict(item)
    out["strategy_label"] = strat_label
    out["localized_headline"] = f"[{strat_label}] {label} {price_str}".strip()
    return out
