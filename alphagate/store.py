"""SQLite WAL billing, cryptographic replay protection, API key credits, and shared TTL cache."""

from __future__ import annotations

import hashlib
import json
import secrets
import sqlite3
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def hash_api_key(raw_key: str) -> str:
    return hashlib.sha256(raw_key.strip().encode("utf-8")).hexdigest()


class AlphaGateStore:
    """Thread-safe SQLite WAL store designed for <20 MB RAM on a $5 VPS."""

    def __init__(self, db_path: Path | str) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._l1_cache: dict[str, tuple[float, Any]] = {}
        self._cache_hits = 0
        self._cache_misses = 0
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=10.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        conn.execute("PRAGMA busy_timeout=5000;")
        return conn

    def _init_db(self) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS api_cache (
                        cache_key TEXT PRIMARY KEY,
                        payload_json TEXT NOT NULL,
                        expires_at REAL NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS used_signatures (
                        signature TEXT PRIMARY KEY,
                        kind TEXT NOT NULL,
                        payer TEXT NOT NULL,
                        amount_usdc REAL NOT NULL,
                        endpoint TEXT NOT NULL,
                        created_at REAL NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS api_keys (
                        key_hash TEXT PRIMARY KEY,
                        key_prefix TEXT NOT NULL,
                        plan TEXT NOT NULL,
                        wallet TEXT NOT NULL,
                        credits_remaining INTEGER NOT NULL,
                        expires_at REAL,
                        tx_signature TEXT NOT NULL,
                        telegram_chat_id TEXT DEFAULT '',
                        webhook_url TEXT DEFAULT '',
                        created_at REAL NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS revenue_events (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        kind TEXT NOT NULL,
                        amount_usdc REAL NOT NULL,
                        currency TEXT NOT NULL DEFAULT 'USDC',
                        ref_id TEXT NOT NULL DEFAULT '',
                        lang TEXT NOT NULL DEFAULT 'en',
                        endpoint TEXT NOT NULL DEFAULT '',
                        created_at REAL NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS free_rate_limits (
                        ip_day TEXT PRIMARY KEY,
                        count INTEGER NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS discovered_tokens (
                        mint TEXT PRIMARY KEY,
                        symbol TEXT NOT NULL,
                        name TEXT NOT NULL,
                        price_usd REAL NOT NULL DEFAULT 0.0,
                        tvl_usd REAL NOT NULL DEFAULT 0.0,
                        volume_24h_usd REAL NOT NULL DEFAULT 0.0,
                        updated_at REAL NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS kv_state (
                        key TEXT PRIMARY KEY,
                        value_json TEXT NOT NULL,
                        updated_at REAL NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS token_watches (
                        chat_id TEXT NOT NULL,
                        mint TEXT NOT NULL,
                        symbol TEXT NOT NULL,
                        baseline_tvl REAL NOT NULL DEFAULT 0.0,
                        baseline_price REAL NOT NULL DEFAULT 0.0,
                        baseline_guard TEXT NOT NULL DEFAULT 'WARN',
                        lang TEXT NOT NULL DEFAULT 'en',
                        last_alert_at REAL NOT NULL DEFAULT 0.0,
                        created_at REAL NOT NULL,
                        PRIMARY KEY (chat_id, mint)
                    );
                    CREATE INDEX IF NOT EXISTS idx_revenue_created ON revenue_events(created_at);
                    CREATE INDEX IF NOT EXISTS idx_disc_symbol ON discovered_tokens(symbol);
                    CREATE INDEX IF NOT EXISTS idx_watch_mint ON token_watches(mint);
                    """
                )
            finally:
                conn.close()

    # ---------------- Shared L1 + SQLite TTL Cache ----------------

    def cache_get(self, key: str) -> Any | None:
        now = time.time()
        with self._lock:
            mem_hit = self._l1_cache.get(key)
            if mem_hit is not None:
                if now < mem_hit[0]:
                    self._cache_hits += 1
                    return mem_hit[1]
                self._l1_cache.pop(key, None)

            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT payload_json, expires_at FROM api_cache WHERE cache_key = ?",
                    (key,),
                ).fetchone()
                if not row:
                    self._cache_misses += 1
                    return None
                if now >= float(row["expires_at"]):
                    conn.execute("DELETE FROM api_cache WHERE cache_key = ?", (key,))
                    self._cache_misses += 1
                    return None
                val = json.loads(row["payload_json"])
                self._put_l1(key, val, float(row["expires_at"]))
                self._cache_hits += 1
                return val
            finally:
                conn.close()

    def _put_l1(self, key: str, val: Any, expires_at: float) -> None:
        if len(self._l1_cache) >= 512:
            # Evict oldest 64 entries to keep memory strictly bounded
            oldest = sorted(self._l1_cache.items(), key=lambda kv: kv[1][0])[:64]
            for k, _ in oldest:
                self._l1_cache.pop(k, None)
        self._l1_cache[key] = (expires_at, val)

    def cache_set(self, key: str, payload: Any, ttl_sec: float = 60.0) -> None:
        expires_at = time.time() + max(5.0, float(ttl_sec))
        raw = json.dumps(payload, separators=(",", ":"))
        with self._lock:
            self._put_l1(key, payload, expires_at)
            conn = self._connect()
            try:
                conn.execute(
                    "INSERT OR REPLACE INTO api_cache (cache_key, payload_json, expires_at) VALUES (?, ?, ?)",
                    (key, raw, expires_at),
                )
            finally:
                conn.close()

    def cache_delete(self, key: str) -> None:
        with self._lock:
            self._l1_cache.pop(key, None)
            conn = self._connect()
            try:
                conn.execute("DELETE FROM api_cache WHERE cache_key = ?", (key,))
            finally:
                conn.close()

    def kv_get(self, key: str) -> Any | None:
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute("SELECT value_json FROM kv_state WHERE key = ?", (key,)).fetchone()
                return json.loads(row["value_json"]) if row else None
            finally:
                conn.close()

    def kv_set(self, key: str, value: Any) -> None:
        raw = json.dumps(value, separators=(",", ":"))
        now = time.time()
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    "INSERT OR REPLACE INTO kv_state (key, value_json, updated_at) VALUES (?, ?, ?)",
                    (key, raw, now),
                )
            finally:
                conn.close()

    # ---------------- Replay Protection & Revenue ----------------

    def is_signature_used(self, signature: str) -> bool:
        sig = signature.strip()
        if not sig:
            return False
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT 1 FROM used_signatures WHERE signature = ?",
                    (sig,),
                ).fetchone()
                return row is not None
            finally:
                conn.close()

    def claim_payment_signature(
        self,
        signature: str,
        kind: str,
        payer: str,
        amount_usdc: float,
        endpoint: str = "",
        lang: str = "en",
    ) -> bool:
        """Atomically claim a verified Solana tx signature. Returns False on replay."""
        sig = signature.strip()
        if not sig:
            return False
        now = time.time()
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE;")
                try:
                    conn.execute(
                        """
                        INSERT INTO used_signatures (signature, kind, payer, amount_usdc, endpoint, created_at)
                        VALUES (?, ?, ?, ?, ?, ?)
                        """,
                        (sig, kind, payer, float(amount_usdc), endpoint, now),
                    )
                    conn.execute(
                        """
                        INSERT INTO revenue_events (kind, amount_usdc, currency, ref_id, lang, endpoint, created_at)
                        VALUES (?, ?, 'USDC', ?, ?, ?, ?)
                        """,
                        (kind, float(amount_usdc), sig[:24], lang, endpoint, now),
                    )
                    conn.execute("COMMIT;")
                    return True
                except sqlite3.IntegrityError:
                    conn.execute("ROLLBACK;")
                    return False
            finally:
                conn.close()

    def record_swap_referral_intent(
        self,
        mint_in: str,
        mint_out: str,
        amount_usd: float,
        est_net_fee_usd: float,
        lang: str = "en",
    ) -> None:
        now = time.time()
        ref = f"{mint_in[:6]}->{mint_out[:6]}:${amount_usd:.0f}"
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO revenue_events (kind, amount_usdc, currency, ref_id, lang, endpoint, created_at)
                    VALUES ('jupiter_referral_est', ?, 'USD_EST', ?, ?, '/api/swap/build', ?)
                    """,
                    (float(est_net_fee_usd), ref, lang, now),
                )
            finally:
                conn.close()

    # ---------------- API Key Issuance & Atomic Credits ----------------

    def issue_api_key(
        self,
        plan: str,
        wallet: str,
        credits: int,
        duration_days: int | None = None,
        tx_signature: str = "",
        telegram_chat_id: str = "",
        webhook_url: str = "",
    ) -> dict[str, Any]:
        raw_key = "ag_live_" + secrets.token_urlsafe(24)
        k_hash = hash_api_key(raw_key)
        prefix = raw_key[:14] + "..."
        now = time.time()
        expires_at = (now + duration_days * 86400.0) if duration_days else None

        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO api_keys (
                        key_hash, key_prefix, plan, wallet, credits_remaining,
                        expires_at, tx_signature, telegram_chat_id, webhook_url, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        k_hash,
                        prefix,
                        plan,
                        wallet,
                        int(credits),
                        expires_at,
                        tx_signature,
                        telegram_chat_id,
                        webhook_url,
                        now,
                    ),
                )
            finally:
                conn.close()

        return {
            "api_key": raw_key,
            "key_prefix": prefix,
            "plan": plan,
            "wallet": wallet,
            "credits_remaining": int(credits),
            "expires_at": expires_at,
            "tx_signature": tx_signature,
        }

    def inspect_api_key(self, raw_key: str) -> dict[str, Any] | None:
        if not raw_key or not raw_key.strip():
            return None
        k_hash = hash_api_key(raw_key)
        now = time.time()
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT key_prefix, plan, wallet, credits_remaining, expires_at, created_at FROM api_keys WHERE key_hash = ?",
                    (k_hash,),
                ).fetchone()
                if not row:
                    return None
                exp = row["expires_at"]
                expired = bool(exp is not None and now > float(exp))
                return {
                    "key_prefix": row["key_prefix"],
                    "plan": row["plan"],
                    "wallet": row["wallet"],
                    "credits_remaining": int(row["credits_remaining"]),
                    "expires_at": exp,
                    "expired": expired,
                    "active": (not expired) and int(row["credits_remaining"]) > 0,
                }
            finally:
                conn.close()

    def consume_api_key(self, raw_key: str, cost_credits: int = 1) -> dict[str, Any]:
        if not raw_key or not raw_key.strip():
            return {"valid": False, "reason": "Missing API key."}
        k_hash = hash_api_key(raw_key)
        now = time.time()
        cost = max(1, int(cost_credits))
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE;")
                cur = conn.execute(
                    """
                    UPDATE api_keys
                    SET credits_remaining = credits_remaining - ?
                    WHERE key_hash = ?
                      AND credits_remaining >= ?
                      AND (expires_at IS NULL OR expires_at > ?)
                    """,
                    (cost, k_hash, cost, now),
                )
                if cur.rowcount == 1:
                    row = conn.execute(
                        "SELECT plan, credits_remaining, expires_at FROM api_keys WHERE key_hash = ?",
                        (k_hash,),
                    ).fetchone()
                    conn.execute("COMMIT;")
                    return {
                        "valid": True,
                        "plan": row["plan"],
                        "credits_remaining": int(row["credits_remaining"]),
                        "expires_at": row["expires_at"],
                    }
                row = conn.execute(
                    "SELECT credits_remaining, expires_at FROM api_keys WHERE key_hash = ?",
                    (k_hash,),
                ).fetchone()
                conn.execute("ROLLBACK;")
                if not row:
                    return {"valid": False, "reason": "Invalid API key."}
                if row["expires_at"] is not None and now > float(row["expires_at"]):
                    return {"valid": False, "reason": "API key expired. Renew via /api/keys/purchase."}
                return {
                    "valid": False,
                    "reason": f"Insufficient credits ({row['credits_remaining']} remaining, need {cost}).",
                }
            finally:
                conn.close()

    # ---------------- Free IP Quota & Telemetry ----------------

    def check_free_quota(self, client_ip: str, daily_limit: int = 30) -> tuple[bool, int]:
        day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        ip_day = f"{client_ip or 'unknown'}:{day}"
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE;")
                row = conn.execute(
                    "SELECT count FROM free_rate_limits WHERE ip_day = ?",
                    (ip_day,),
                ).fetchone()
                current = int(row["count"]) if row else 0
                if current >= daily_limit:
                    conn.execute("ROLLBACK;")
                    return False, 0
                new_count = current + 1
                conn.execute(
                    "INSERT OR REPLACE INTO free_rate_limits (ip_day, count) VALUES (?, ?)",
                    (ip_day, new_count),
                )
                conn.execute("COMMIT;")
                return True, max(0, daily_limit - new_count)
            finally:
                conn.close()

    def get_revenue_summary(self, monthly_target_usdc: float = 220.0) -> dict[str, Any]:
        since = time.time() - 30.0 * 86400.0
        now = time.time()
        with self._lock:
            conn = self._connect()
            try:
                realized_row = conn.execute(
                    """
                    SELECT COALESCE(SUM(amount_usdc), 0.0) AS total, COUNT(*) AS cnt
                    FROM revenue_events
                    WHERE created_at >= ? AND kind IN ('x402_call', 'credit_pack', 'pro_monthly')
                    """,
                    (since,),
                ).fetchone()
                swap_row = conn.execute(
                    """
                    SELECT COALESCE(SUM(amount_usdc), 0.0) AS total, COUNT(*) AS cnt
                    FROM revenue_events
                    WHERE created_at >= ? AND kind = 'jupiter_referral_est'
                    """,
                    (since,),
                ).fetchone()
                keys_row = conn.execute(
                    """
                    SELECT COUNT(*) AS cnt
                    FROM api_keys
                    WHERE credits_remaining > 0 AND (expires_at IS NULL OR expires_at > ?)
                    """,
                    (now,),
                ).fetchone()
            finally:
                conn.close()

            realized_usdc = round(float(realized_row["total"]), 4)
            est_swap_usd = round(float(swap_row["total"]), 4)
            combined = round(realized_usdc + est_swap_usd, 4)
            total_cache = self._cache_hits + self._cache_misses
            hit_rate = round((self._cache_hits / total_cache) * 100.0, 1) if total_cache > 0 else 0.0
            pct_goal = round(min(100.0, (combined / max(1.0, monthly_target_usdc)) * 100.0), 1)

            return {
                "monthly_target_usdc": monthly_target_usdc,
                "realized_usdc_30d": realized_usdc,
                "paid_tx_count_30d": int(realized_row["cnt"]),
                "est_jupiter_referral_usd_30d": est_swap_usd,
                "swap_intent_count_30d": int(swap_row["cnt"]),
                "combined_projected_usd_30d": combined,
                "goal_progress_pct": pct_goal,
                "active_api_keys": int(keys_row["cnt"]),
                "cache_hits": self._cache_hits,
                "cache_misses": self._cache_misses,
                "cache_hit_rate_pct": hit_rate,
            }

    # ---------------- Auto-SEO Discovered Trending Tokens ----------------

    def upsert_discovered_tokens(self, tokens: list[dict[str, Any]], max_rows: int = 350) -> int:
        if not tokens:
            return 0
        now = time.time()
        inserted = 0
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE;")
                for item in tokens:
                    mint = str(item.get("mint") or "").strip()
                    symbol = str(item.get("symbol") or "").strip()
                    name = str(item.get("name") or symbol).strip()
                    if not mint or not symbol:
                        continue
                    conn.execute(
                        """
                        INSERT INTO discovered_tokens (mint, symbol, name, price_usd, tvl_usd, volume_24h_usd, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(mint) DO UPDATE SET
                            symbol = excluded.symbol,
                            name = excluded.name,
                            price_usd = excluded.price_usd,
                            tvl_usd = excluded.tvl_usd,
                            volume_24h_usd = excluded.volume_24h_usd,
                            updated_at = excluded.updated_at
                        """,
                        (
                            mint,
                            symbol,
                            name,
                            float(item.get("price_usd") or 0.0),
                            float(item.get("tvl_usd") or 0.0),
                            float(item.get("volume_24h_usd") or 0.0),
                            now,
                        ),
                    )
                    inserted += 1
                conn.execute(
                    """
                    DELETE FROM discovered_tokens
                    WHERE mint NOT IN (
                        SELECT mint FROM discovered_tokens ORDER BY updated_at DESC LIMIT ?
                    )
                    """,
                    (int(max_rows),),
                )
                conn.execute("COMMIT;")
            finally:
                conn.close()
        return inserted

    def list_discovered_tokens(self, limit: int = 250) -> list[dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    """
                    SELECT mint, symbol, name, price_usd, tvl_usd, volume_24h_usd, updated_at
                    FROM discovered_tokens
                    ORDER BY updated_at DESC, tvl_usd DESC
                    LIMIT ?
                    """,
                    (int(limit),),
                ).fetchall()
                return [dict(r) for r in rows]
            finally:
                conn.close()

    def find_discovered_token(self, query: str) -> dict[str, Any] | None:
        q = (query or "").strip()
        if not q:
            return None
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    """
                    SELECT mint, symbol, name, price_usd, tvl_usd, volume_24h_usd, updated_at
                    FROM discovered_tokens
                    WHERE mint = ? OR UPPER(symbol) = UPPER(?)
                    ORDER BY tvl_usd DESC
                    LIMIT 1
                    """,
                    (q, q),
                ).fetchone()
                return dict(row) if row else None
            finally:
                conn.close()

    # ---------------- Self-Serve Spotlight Boosts ----------------

    def list_active_spotlight_boosts(self) -> list[dict[str, Any]]:
        raw = self.kv_get("spotlight_boosts")
        if not isinstance(raw, list):
            return []
        now = time.time()
        active = [b for b in raw if isinstance(b, dict) and float(b.get("expires_at") or 0.0) > now]
        active.sort(key=lambda b: float(b.get("created_at") or 0.0), reverse=True)
        return active

    def add_spotlight_boost(
        self,
        mint: str,
        symbol: str,
        name: str,
        safety_score: int,
        swap_guard: str,
        price_usd: float,
        tvl_usd: float,
        volume_24h_usd: float,
        duration_hours: int,
        payer: str,
        tx_signature: str,
    ) -> dict[str, Any]:
        now = time.time()
        dur_sec = max(3600, int(duration_hours or 24) * 3600)
        existing = self.list_active_spotlight_boosts()
        prev_exp = 0.0
        kept: list[dict[str, Any]] = []
        for item in existing:
            if item.get("mint") == mint:
                prev_exp = max(prev_exp, float(item.get("expires_at") or 0.0))
            else:
                kept.append(item)
        expires_at = max(now, prev_exp) + dur_sec
        rec = {
            "mint": mint,
            "symbol": symbol,
            "name": name,
            "safety_score": int(safety_score),
            "swap_guard": swap_guard,
            "price_usd": float(price_usd),
            "tvl_usd": float(tvl_usd),
            "volume_24h_usd": float(volume_24h_usd),
            "payer": payer,
            "tx_signature": tx_signature,
            "created_at": now,
            "expires_at": expires_at,
            "is_boosted": True,
        }
        updated = [rec, *kept][:20]
        self.kv_set("spotlight_boosts", updated)
        return rec

    # ---------------- Telegram Rug / LP Dump Watchlist ----------------

    def upsert_token_watch(
        self,
        chat_id: str | int,
        mint: str,
        symbol: str,
        tvl_usd: float,
        price_usd: float,
        swap_guard: str,
        lang: str = "en",
        max_per_chat: int = 5,
    ) -> dict[str, Any]:
        cid = str(chat_id)
        now = time.time()
        with self._lock:
            conn = self._connect()
            try:
                exists = conn.execute(
                    "SELECT 1 FROM token_watches WHERE chat_id = ? AND mint = ?",
                    (cid, mint),
                ).fetchone()
                cnt_row = conn.execute(
                    "SELECT COUNT(*) AS c FROM token_watches WHERE chat_id = ?",
                    (cid,),
                ).fetchone()
                cur_cnt = int(cnt_row["c"]) if cnt_row else 0
                if not exists and cur_cnt >= max_per_chat:
                    return {"ok": False, "reason": "limit_reached", "limit": max_per_chat, "count": cur_cnt}
                conn.execute(
                    """
                    INSERT INTO token_watches (chat_id, mint, symbol, baseline_tvl, baseline_price, baseline_guard, lang, last_alert_at, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, 0.0, ?)
                    ON CONFLICT(chat_id, mint) DO UPDATE SET
                        symbol = excluded.symbol,
                        baseline_tvl = excluded.baseline_tvl,
                        baseline_price = excluded.baseline_price,
                        baseline_guard = excluded.baseline_guard,
                        lang = excluded.lang
                    """,
                    (cid, mint, symbol, float(tvl_usd), float(price_usd), str(swap_guard), lang, now),
                )
                new_cnt = cur_cnt if exists else cur_cnt + 1
                return {"ok": True, "count": new_cnt, "already_existed": bool(exists)}
            finally:
                conn.close()

    def remove_token_watch(self, chat_id: str | int, target: str) -> int:
        cid = str(chat_id)
        t = (target or "").strip()
        if not t:
            return 0
        with self._lock:
            conn = self._connect()
            try:
                if t.lower() == "all":
                    cur = conn.execute("DELETE FROM token_watches WHERE chat_id = ?", (cid,))
                else:
                    cur = conn.execute(
                        "DELETE FROM token_watches WHERE chat_id = ? AND (mint = ? OR UPPER(symbol) = UPPER(?))",
                        (cid, t, t.lstrip("$")),
                    )
                return int(cur.rowcount or 0)
            finally:
                conn.close()

    def list_chat_watches(self, chat_id: str | int) -> list[dict[str, Any]]:
        cid = str(chat_id)
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    """
                    SELECT chat_id, mint, symbol, baseline_tvl, baseline_price, baseline_guard, lang, last_alert_at, created_at
                    FROM token_watches
                    WHERE chat_id = ?
                    ORDER BY created_at DESC
                    """,
                    (cid,),
                ).fetchall()
                return [dict(r) for r in rows]
            finally:
                conn.close()

    def list_all_watched_mints(self, limit: int = 30) -> list[str]:
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT DISTINCT mint FROM token_watches ORDER BY created_at DESC LIMIT ?",
                    (max(1, int(limit)),),
                ).fetchall()
                return [str(r["mint"]) for r in rows]
            finally:
                conn.close()

    def list_watchers_for_mint(self, mint: str) -> list[dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    """
                    SELECT chat_id, mint, symbol, baseline_tvl, baseline_price, baseline_guard, lang, last_alert_at, created_at
                    FROM token_watches
                    WHERE mint = ?
                    """,
                    (mint,),
                ).fetchall()
                return [dict(r) for r in rows]
            finally:
                conn.close()

    def update_watch_after_alert(
        self,
        chat_id: str | int,
        mint: str,
        new_tvl: float,
        new_price: float,
        new_guard: str,
    ) -> None:
        now = time.time()
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    UPDATE token_watches
                    SET baseline_tvl = ?, baseline_price = ?, baseline_guard = ?, last_alert_at = ?
                    WHERE chat_id = ? AND mint = ?
                    """,
                    (float(new_tvl), float(new_price), str(new_guard), now, str(chat_id), mint),
                )
            finally:
                conn.close()

    def prune_expired(self) -> dict[str, int]:
        """Remove expired api_cache entries and old free_rate_limits days to keep SQLite compact."""
        now = time.time()
        today_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        yest_utc = datetime.fromtimestamp(now - 86400.0, tz=timezone.utc).strftime("%Y-%m-%d")
        with self._lock:
            self._l1_cache = {k: v for k, v in self._l1_cache.items() if v[0] > now}
            conn = self._connect()
            try:
                c1 = conn.execute("DELETE FROM api_cache WHERE expires_at < ?", (now,)).rowcount
                c2 = conn.execute(
                    "DELETE FROM free_rate_limits WHERE ip_day NOT LIKE ? AND ip_day NOT LIKE ?",
                    (f"%:{today_utc}", f"%:{yest_utc}"),
                ).rowcount
                return {"pruned_cache": int(c1 or 0), "pruned_rate_limits": int(c2 or 0)}
            finally:
                conn.close()
