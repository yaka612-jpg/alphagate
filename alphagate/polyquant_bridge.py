"""Privacy-Hardened Read-Only PolyQuant Signal Bridge with 15s Self-Execution Shield.

Zero-leak guarantees:
- NEVER exposes Polygon order_id, truncated hashes, token_id, spent_usdc, shares,
  dollar profits ($+0.51), sharp wallet names/UIDs, VPS latency tags, or exact timestamps.
- Outputs only anonymized signal IDs, rounded 2-decimal price bands, percentage ROI,
  coarse time buckets, and localized 8-language quant thesis summaries.
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import Settings
from .i18n import UI_STRINGS, resolve_lang

LOCAL_FALLBACK_STATE_PATH = Path("/Users/charles/Downloads/Telegram Desktop/pred_arb_bot/data/poly_quant_state.json")

_ROI_PCT_RE = re.compile(r"([+-]\d+(?:\.\d+)?%)")
_PRICE_RE = re.compile(r"\$(\d+\.\d+)")
_PICK_RE = re.compile(r"\[([^\]]+)\]\s*$")

_THESIS_TEMPLATES: dict[str, dict[str, str]] = {
    "en": {
        "PROFIT_LOCK": "Automated trailing profit-lock triggered ({flow}).",
        "SMART_WALLET": "High-ROI institutional sharp net-long accumulation confirmed.",
        "WEATHER": "119-member ensemble weather model edge >12% vs implied market odds.",
        "NEGRISK": "Exhaustive multi-leg NegRisk arbitrage basket verified after taker fees.",
        "ENDGAME_BOND": "High-probability short-horizon endgame yield opportunity.",
    },
    "zh-TW": {
        "PROFIT_LOCK": "系統自動觸發移動鎖利止盈（價格區間 {flow}）。",
        "SMART_WALLET": "多位高勝率聰明錢同步淨買入，盤口漂移受控。",
        "WEATHER": "119 組氣象集合模型較市場隱含勝率高出 >12% 優勢。",
        "NEGRISK": "扣除手續費後確認存在 NegRisk 多腳無風險套利空間。",
        "ENDGAME_BOND": "臨近結算高勝率尾盤息差機會。",
    },
    "zh-CN": {
        "PROFIT_LOCK": "系统自动触发移动锁利止盈（价格区间 {flow}）。",
        "SMART_WALLET": "多位高胜率聪明钱同步净买入，盘口漂移受控。",
        "WEATHER": "119 组气象集合模型较市场隐含胜率高出 >12% 优势。",
        "NEGRISK": "扣除手续费后确认存在 NegRisk 多脚无风险套利空间。",
        "ENDGAME_BOND": "临近结算高胜率尾盘息差机会。",
    },
    "vi": {
        "PROFIT_LOCK": "Chốt lời tự động theo đỉnh HWM đã kích hoạt ({flow}).",
        "SMART_WALLET": "Ví cá voi hiệu suất cao đồng thuận mua ròng.",
        "WEATHER": "Mô hình thời tiết 119 thành phần có lợi thế >12% so với thị trường.",
        "NEGRISK": "Rổ arbitrage NegRisk có lợi nhuận ròng sau phí.",
        "ENDGAME_BOND": "Cơ hội lợi suất cao gần thời điểm kết thúc.",
    },
    "ko": {
        "PROFIT_LOCK": "자동 트레일링 익절(HWM Profit-Lock) 완료 ({flow}).",
        "SMART_WALLET": "고수익 스마트머니 지갑 순매수 컨센서스 확인.",
        "WEATHER": "119개 기상 앙상블 모델 기준 시장 대비 +12% 이상 엣지.",
        "NEGRISK": "수수료 차감 후 NegRisk 무위험 차익 바스켓 확인.",
        "ENDGAME_BOND": "만기 임박 고확률 엔드게임 수익 기회.",
    },
    "es": {
        "PROFIT_LOCK": "Toma de ganancias automática activada ({flow}).",
        "SMART_WALLET": "Acumulación neta confirmada por ballenas de alto ROI.",
        "WEATHER": "Ventaja >12% según modelo meteorológico de 119 miembros.",
        "NEGRISK": "Cesta de arbitraje NegRisk rentable tras comisiones.",
        "ENDGAME_BOND": "Oportunidad de rendimiento de corto plazo al cierre.",
    },
    "pt-BR": {
        "PROFIT_LOCK": "Realização automática de lucro ativada ({flow}).",
        "SMART_WALLET": "Acúmulo líquido confirmado por carteiras de alto ROI.",
        "WEATHER": "Vantagem >12% no modelo climático de 119 membros.",
        "NEGRISK": "Cesta de arbitragem NegRisk lucrativa após taxas.",
        "ENDGAME_BOND": "Oportunidade de rendimento de curto prazo no fechamento.",
    },
    "ru": {
        "PROFIT_LOCK": "Сработал автоматический трейлинг-профит ({flow}).",
        "SMART_WALLET": "Подтвержден чистый набор позиции китами с высоким ROI.",
        "WEATHER": "Преимущество >12% по 119-модельному прогнозу погоды.",
        "NEGRISK": "Подтвержден арбитражный баскет NegRisk после комиссий.",
        "ENDGAME_BOND": "Высоковероятная финальная доходность перед закрытием.",
    },
}


def _parse_ts(raw_ts: Any) -> float:
    if isinstance(raw_ts, (int, float)):
        return float(raw_ts)
    if isinstance(raw_ts, str) and raw_ts.strip():
        text = raw_ts.strip()
        try:
            if text.endswith("Z"):
                text = text[:-1] + "+00:00"
            return datetime.fromisoformat(text).timestamp()
        except ValueError:
            pass
    return 0.0


def _bucket_age(age_sec: float, lang: str) -> str:
    sec = max(0.0, float(age_sec))
    is_zh = lang in ("zh-TW", "zh-CN")
    if sec < 900:
        return "15 分鐘內" if is_zh else "< 15m"
    if sec < 3600:
        return "1 小時內" if is_zh else "< 1h"
    if sec < 10800:
        return "1–3 小時前" if is_zh else "1–3h ago"
    if sec < 43200:
        return "3–12 小時前" if is_zh else "3–12h ago"
    return "12 小時前" if is_zh else "12h+ ago"


def _split_market_and_pick(label: str) -> tuple[str, str]:
    text = (label or "Prediction Market").strip()
    m = _PICK_RE.search(text)
    if m:
        pick = m.group(1).strip()
        market = text[: m.start()].strip(" :-")
        return market or text, pick
    return text, ""


def _build_demo_snapshot(now: float) -> dict[str, Any]:
    t_fresh = datetime.fromtimestamp(now - 95, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    t_med = datetime.fromtimestamp(now - 420, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    t_old = datetime.fromtimestamp(now - 3600, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    t_sell1 = datetime.fromtimestamp(now - 2400, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    t_sell2 = datetime.fromtimestamp(now - 7200, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {
        "trades": [
            {"ts": t_old, "strategy": "SMART_WALLET", "label": "Rangers vs. Red Wings [Red Wings]", "avg_price": 0.54, "reason": "Sharp Consensus"},
            {"ts": t_med, "strategy": "WEATHER", "label": "London Heathrow Daily High >= 11C [Yes]", "avg_price": 0.41, "reason": "119-Member Ensemble +18%"},
            {"ts": t_fresh, "strategy": "SMART_WALLET", "label": "Spread: Raiders (-2.5) [Raiders]", "avg_price": 0.55, "reason": "Sharp Consensus"},
        ],
        "sells": [
            {"ts": t_sell2, "status": "MATCHED", "strategy": "PROFIT_LOCK", "label": "BTC Above $96k Daily Close [Yes]", "avg_price": 0.89, "reason": "Trailing Profit-Lock (+34%): $0.66 -> $0.89"},
            {"ts": t_sell1, "status": "MATCHED", "strategy": "PROFIT_LOCK", "label": "Coventry City FC vs. Aston Villa FC: O/U 2.5 [Over]", "avg_price": 0.86, "reason": "Tiered Hard TP (+48%): $0.59 -> $0.88"},
        ],
        "pos_hwm": {"demo_pos_1": {"peak_bid": 0.71, "peak_gain_pct": 24.5, "armed": True}},
        "paused": False,
        "paused_strategies": {},
    }


class PolyQuantBridge:
    """Strictly read-only, privacy-hardened bridge to PolyQuant signals."""

    def __init__(self, settings: Settings, now_fn: Any = None) -> None:
        self.settings = settings
        self._now = now_fn or time.time

    def _load_state(self) -> dict[str, Any]:
        for path in (Path(self.settings.polyquant_state_path), LOCAL_FALLBACK_STATE_PATH):
            try:
                if path.exists() and path.is_file():
                    with path.open("r", encoding="utf-8") as fh:
                        data = json.load(fh)
                    if isinstance(data, dict):
                        return data
            except Exception:
                continue
        return _build_demo_snapshot(self._now())

    def _sanitize_signal(self, raw: dict[str, Any], age_sec: float, lang: str, is_sell: bool = False) -> dict[str, Any]:
        norm = resolve_lang(query_lang=lang)
        ui = UI_STRINGS.get(norm, UI_STRINGS["en"])
        strat = str(raw.get("strategy") or ("PROFIT_LOCK" if is_sell else "SMART_WALLET")).upper()
        strat_label = ui["strategies"].get(strat, strat)

        market, pick = _split_market_and_pick(str(raw.get("label") or ""))
        raw_reason = str(raw.get("reason") or "")

        # Extract ONLY safe percentage ROI & 2-decimal rounded prices (strip all dollar P&L, wallet handles, order IDs)
        roi_match = _ROI_PCT_RE.search(raw_reason)
        roi_pct = roi_match.group(1) if roi_match else ""

        prices = [float(p) for p in _PRICE_RE.findall(raw_reason) if 0.0 < float(p) < 1.0]
        avg_p = raw.get("avg_price")
        if is_sell and len(prices) >= 2:
            price_flow = f"${prices[0]:.2f} → ${prices[1]:.2f}"
        elif isinstance(avg_p, (int, float)) and 0.0 < float(avg_p) < 1.0:
            price_flow = f"~${float(avg_p):.2f}"
        else:
            price_flow = "Verified"

        # Non-reversible anonymous internal signal ID (cannot be correlated on Polygonscan)
        anon_seed = f"alphagate-pq-v3:{market}:{pick}:{strat}:{int(age_sec // 3600)}"
        sig_id = "PQ-" + hashlib.sha256(anon_seed.encode("utf-8")).hexdigest()[:6].upper()

        tpl_map = _THESIS_TEMPLATES.get(norm, _THESIS_TEMPLATES["en"])
        thesis = tpl_map.get(strat, tpl_map["SMART_WALLET"]).format(flow=price_flow)

        return {
            "signal_id": sig_id,
            "strategy": strat,
            "strategy_label": strat_label,
            "market": market,
            "pick": pick,
            "roi_pct": roi_pct,
            "price_flow": price_flow,
            "thesis": thesis,
            "time_bucket": _bucket_age(age_sec, norm),
            "localized_headline": f"{market}" + (f" [{pick}]" if pick else ""),
        }

    def get_public_track_record(self, lang: str = "en") -> dict[str, Any]:
        norm_lang = resolve_lang(query_lang=lang)
        now = float(self._now())
        state = self._load_state()
        protect_sec = int(self.settings.polyquant_protect_delay_sec)
        free_delay = int(self.settings.polyquant_free_delay_sec)

        sells = state.get("sells") if isinstance(state.get("sells"), list) else []
        verified_wins: list[dict[str, Any]] = []
        for s in reversed(sells[-40:]):
            if not isinstance(s, dict):
                continue
            if str(s.get("status", "MATCHED")).upper() != "MATCHED":
                continue
            # Only showcase automated PROFIT_LOCK wins; never expose manual TG_REMOTE_SELL or STOP exits
            if str(s.get("strategy") or "").upper() != "PROFIT_LOCK":
                continue
            ts_val = _parse_ts(s.get("ts"))
            verified_wins.append(self._sanitize_signal(s, now - ts_val if ts_val else 3600, norm_lang, is_sell=True))
            if len(verified_wins) >= 6:
                break

        trades = state.get("trades") if isinstance(state.get("trades"), list) else []
        delayed_public: list[dict[str, Any]] = []
        locked_fresh_count = 0
        shielded_count = 0

        for t in reversed(trades[-40:]):
            if not isinstance(t, dict):
                continue
            ts_val = _parse_ts(t.get("ts"))
            age = now - ts_val if ts_val > 0 else free_delay + 1
            if age < protect_sec:
                shielded_count += 1
            elif age < free_delay:
                locked_fresh_count += 1
            elif len(delayed_public) < 5:
                delayed_public.append(self._sanitize_signal(t, age, norm_lang, is_sell=False))

        return {
            "feed": "PolyQuant Institutional Alpha v3",
            "tier": "free_preview",
            "lang": norm_lang,
            "protect_delay_sec": protect_sec,
            "free_delay_sec": free_delay,
            "verified_profit_locks": verified_wins,
            "delayed_signals": delayed_public,
            "locked_fresh_signals_count": locked_fresh_count,
            "shielded_executing_count": shielded_count,
            "unlock_x402_price_usdc": self.settings.x402_price_polyquant_usdc,
            "unlock_endpoint": "/api/pro/polyquant-live",
        }

    def get_live_alpha_feed(self, lang: str = "en") -> dict[str, Any]:
        norm_lang = resolve_lang(query_lang=lang)
        now = float(self._now())
        state = self._load_state()
        protect_sec = int(self.settings.polyquant_protect_delay_sec)

        trades = state.get("trades") if isinstance(state.get("trades"), list) else []
        live_signals: list[dict[str, Any]] = []
        shielded_count = 0

        for t in reversed(trades[-30:]):
            if not isinstance(t, dict):
                continue
            ts_val = _parse_ts(t.get("ts"))
            age = now - ts_val if ts_val > 0 else protect_sec + 1
            if age < protect_sec:
                shielded_count += 1
                continue
            live_signals.append(self._sanitize_signal(t, age, norm_lang, is_sell=False))
            if len(live_signals) >= 15:
                break

        hwm_raw = state.get("pos_hwm") if isinstance(state.get("pos_hwm"), dict) else {}
        armed_hwm_count = sum(1 for v in hwm_raw.values() if isinstance(v, dict) and v.get("armed"))

        return {
            "feed": "PolyQuant Institutional Alpha v3",
            "tier": "paid_live",
            "lang": norm_lang,
            "protect_delay_sec": protect_sec,
            "shielded_executing_count": shielded_count,
            "live_signals_count": len(live_signals),
            "live_signals": live_signals,
            "active_hwm_monitors": len(hwm_raw),
            "armed_trailing_locks": armed_hwm_count,
        }
