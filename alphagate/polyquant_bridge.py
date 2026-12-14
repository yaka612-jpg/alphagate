"""Read-Only PolyQuant Signal Bridge with 15-second Self-Execution Front-Run Shield.

Reads /home/root/pred_arb_bot/data/poly_quant_state.json strictly in read-only mode
without ever modifying PolyQuant state or interfering with poly-quant.service.
"""

from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import Settings
from .i18n import localize_polyquant_signal, resolve_lang

LOCAL_FALLBACK_STATE_PATH = Path("/Users/charles/Downloads/Telegram Desktop/pred_arb_bot/data/poly_quant_state.json")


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


def _truncate_hash(val: str) -> str:
    s = str(val or "").strip()
    if len(s) <= 14:
        return s
    return f"{s[:8]}...{s[-6:]}"


def _build_demo_snapshot(now: float) -> dict[str, Any]:
    """Realistic snapshot matching live PolyQuant Stockholm VPS schema when running away from VPS."""
    t_fresh = datetime.fromtimestamp(now - 95, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    t_med = datetime.fromtimestamp(now - 420, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    t_old = datetime.fromtimestamp(now - 3600, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    t_sell1 = datetime.fromtimestamp(now - 2400, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    t_sell2 = datetime.fromtimestamp(now - 7200, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {
        "trades": [
            {
                "ts": t_old,
                "strategy": "SMART_WALLET",
                "label": "Rangers vs. Red Wings [Red Wings]",
                "avg_price": 0.54,
                "order_id": "0x95ead21afb6547e6ec82bf453ce1fea1e278f2b16d187c48a9b7808a1df96fa1",
                "reason": "2-Whale Sharp Consensus (#2 chubbytoro 1,239% ROI bought $23,465 @ 0.530, Net-Long OK)",
            },
            {
                "ts": t_med,
                "strategy": "WEATHER",
                "label": "London Heathrow Daily High >= 11C [Yes]",
                "avg_price": 0.41,
                "order_id": "0x7c14f903a2811be5d8d0c7e1a50b41299123a8f10d4e21b8900ab77c5f11e09a",
                "reason": "119-Member Open-Meteo Ensemble (GFS+ECMWF+ICON) + METAR EGLL bias calibration: +18.4% Edge",
            },
            {
                "ts": t_fresh,
                "strategy": "SMART_WALLET",
                "label": "Spread: Raiders (-2.5) [Raiders]",
                "avg_price": 0.55,
                "order_id": "0x38d21a90cc4e72b1199fa0134d22e8c1b6a9f0021c5e7d21b910aa34fe21880c",
                "reason": "Sharp Consensus (2 distinct sharps, combined $7,032 @ 0.550, drift +1.2c, Net-Long OK)",
            },
        ],
        "sells": [
            {
                "ts": t_sell2,
                "status": "MATCHED",
                "strategy": "PROFIT_LOCK",
                "label": "BTC Above $96k Daily Close [Yes]",
                "avg_price": 0.89,
                "order_id": "0x11bc8492e1a44ff09c2b1e39d8702a5f61c9e8a20b4c17d3e9f01234abcd5678",
                "reason": "Trailing Profit-Lock (+34%): entry $0.664 -> exit $0.890",
            },
            {
                "ts": t_sell1,
                "status": "MATCHED",
                "strategy": "PROFIT_LOCK",
                "label": "Coventry City FC vs. Aston Villa FC: O/U 2.5 [Over]",
                "avg_price": 0.86,
                "order_id": "0x4a04235980462dd4a85622abbc14e2b9ccb106d62e4fe3f4925161e62bd5f579",
                "reason": "Tiered Hard TP (+48%): entry $0.590 -> net exit $0.875",
            },
        ],
        "pos_hwm": {
            "demo_pos_1": {"peak_bid": 0.71, "peak_gain_pct": 24.5, "armed": True},
        },
        "paused": False,
        "paused_strategies": {},
    }


class PolyQuantBridge:
    """Strictly read-only bridge to PolyQuant's live Stockholm VPS state file."""

    def __init__(self, settings: Settings, now_fn: Any = None) -> None:
        self.settings = settings
        self._now = now_fn or time.time

    def _load_state(self) -> tuple[dict[str, Any], str]:
        candidates = [
            (Path(self.settings.polyquant_state_path), "live_vps_state"),
            (LOCAL_FALLBACK_STATE_PATH, "local_staging_state"),
        ]
        for path, label in candidates:
            try:
                if path.exists() and path.is_file():
                    with path.open("r", encoding="utf-8") as fh:
                        data = json.load(fh)
                    if isinstance(data, dict):
                        return data, label
            except Exception:
                continue
        return _build_demo_snapshot(self._now()), "demo_snapshot"

    def _sanitize_signal(self, raw: dict[str, Any], age_sec: float, lang: str) -> dict[str, Any]:
        # Strip private bankroll/size details (spent_usdc, shares) so owner's personal sizing stays private!
        item = {
            "ts": raw.get("ts"),
            "age_sec": int(max(0, age_sec)),
            "strategy": str(raw.get("strategy") or "SMART_WALLET"),
            "label": str(raw.get("label") or ""),
            "avg_price": raw.get("avg_price"),
            "order_proof": _truncate_hash(str(raw.get("order_id") or "")),
            "reason": str(raw.get("reason") or ""),
            "whale_count": len(raw.get("whale_uids") or []) if isinstance(raw.get("whale_uids"), list) else 1,
        }
        return localize_polyquant_signal(item, lang)

    def get_public_track_record(self, lang: str = "en") -> dict[str, Any]:
        norm_lang = resolve_lang(query_lang=lang)
        now = float(self._now())
        state, source = self._load_state()
        protect_sec = int(self.settings.polyquant_protect_delay_sec)
        free_delay = int(self.settings.polyquant_free_delay_sec)

        sells = state.get("sells") if isinstance(state.get("sells"), list) else []
        verified_wins: list[dict[str, Any]] = []
        for s in reversed(sells[-15:]):
            if not isinstance(s, dict):
                continue
            if str(s.get("status", "MATCHED")).upper() != "MATCHED":
                continue
            ts_val = _parse_ts(s.get("ts"))
            verified_wins.append(self._sanitize_signal(s, now - ts_val if ts_val else 0, norm_lang))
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
                delayed_public.append(self._sanitize_signal(t, age, norm_lang))

        return {
            "source": source,
            "tier": "free_preview",
            "lang": norm_lang,
            "protect_delay_sec": protect_sec,
            "free_delay_sec": free_delay,
            "verified_profit_locks": verified_wins,
            "total_recorded_sells": len(sells),
            "delayed_signals": delayed_public,
            "locked_fresh_signals_count": locked_fresh_count,
            "shielded_executing_count": shielded_count,
            "unlock_x402_price_usdc": self.settings.x402_price_polyquant_usdc,
            "unlock_endpoint": "/api/pro/polyquant-live",
        }

    def get_live_alpha_feed(self, lang: str = "en") -> dict[str, Any]:
        norm_lang = resolve_lang(query_lang=lang)
        now = float(self._now())
        state, source = self._load_state()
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
                # Strict self-execution protection: NEVER expose before 15s!
                shielded_count += 1
                continue
            live_signals.append(self._sanitize_signal(t, age, norm_lang))
            if len(live_signals) >= 15:
                break

        hwm_raw = state.get("pos_hwm") if isinstance(state.get("pos_hwm"), dict) else {}
        armed_hwm_count = sum(1 for v in hwm_raw.values() if isinstance(v, dict) and v.get("armed"))

        return {
            "source": source,
            "tier": "paid_live",
            "lang": norm_lang,
            "protect_delay_sec": protect_sec,
            "shielded_executing_count": shielded_count,
            "live_signals_count": len(live_signals),
            "live_signals": live_signals,
            "active_hwm_monitors": len(hwm_raw),
            "armed_trailing_locks": armed_hwm_count,
        }
