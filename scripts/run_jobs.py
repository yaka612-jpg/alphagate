#!/usr/bin/env python3
"""CLI Entrypoint for AlphaGate 24/7 Automated Growth & Treasury Cron Jobs.

Usage:
  python3 scripts/run_jobs.py indexnow
  python3 scripts/run_jobs.py sniper --api-base http://127.0.0.1:8795
  python3 scripts/run_jobs.py digest
  python3 scripts/run_jobs.py all --api-base http://127.0.0.1:8795 --json
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from alphagate.config import load_settings
from alphagate.engines import AlphaGateEngines
from alphagate.growth_jobs import (
    push_manual_x_lead_pack,
    run_automated_radar_wave,
    run_daily_digest_job,
    run_x_sniper_job,
    submit_indexnow_batch,
)
from alphagate.notifier import OwnerTelegramNotifier
from alphagate.public_tg_bot import PublicTelegramCheckBot
from alphagate.social_autopost import SocialAutoPoster
from alphagate.solana_pay import SolanaRPCClient
from alphagate.store import AlphaGateStore


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run AlphaGate automated growth & treasury jobs")
    parser.add_argument("job", choices=["indexnow", "sniper", "digest", "leads", "wave", "all"], help="Which job to execute")
    parser.add_argument("--api-base", default="", help="Local/public AlphaGate HTTP base URL for quick-audit")
    parser.add_argument("--count", type=int, default=3, help="Number of cards/posts for leads or wave job (1-5)")
    parser.add_argument("--pause", type=float, default=35.0, help="Seconds to pause between posts in wave job")
    parser.add_argument("--force", action="store_true", help="Ignore daily cap / dedup on sniper job")
    parser.add_argument("--json", action="store_true", help="Print JSON output")
    args = parser.parse_args(argv)

    cfg = load_settings()
    store = AlphaGateStore(cfg.database_path)
    rpc = SolanaRPCClient(cfg.solana_rpc_url)
    notifier = OwnerTelegramNotifier(cfg)

    out: dict[str, Any] = {}
    if args.job in ("indexnow", "all"):
        out["indexnow"] = submit_indexnow_batch(cfg, store)
    if args.job in ("sniper", "all"):
        out["sniper"] = run_x_sniper_job(
            cfg,
            store,
            notifier,
            api_base=args.api_base or None,
            force=args.force,
        )
    if args.job in ("digest", "all"):
        out["digest"] = run_daily_digest_job(cfg, store, rpc, notifier)
    if args.job == "leads":
        engines = AlphaGateEngines(cfg, store, rpc_client=rpc)
        out["leads"] = push_manual_x_lead_pack(
            cfg,
            store,
            audit_fn=lambda m: engines.quick_risk_preview(m, lang="en"),
            send_fn=lambda txt, mk: notifier.send_direct(txt, reply_markup=mk),
            count=args.count,
        )
    if args.job == "wave":
        engines = AlphaGateEngines(cfg, store, rpc_client=rpc)
        pub_bot = PublicTelegramCheckBot(cfg, engines, notifier=notifier, store=store)
        poster = SocialAutoPoster(cfg, store, engines, public_tg_bot=pub_bot)
        out["wave"] = run_automated_radar_wave(
            cfg,
            store,
            engines,
            poster,
            notifier=notifier,
            count=args.count,
            pause_sec=args.pause,
        )

    if args.json:
        print(json.dumps(out, ensure_ascii=False, indent=2), flush=True)
    else:
        for name, res in out.items():
            print(f"[job:{name}] {json.dumps(res, ensure_ascii=False)}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
