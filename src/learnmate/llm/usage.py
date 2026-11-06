"""Token usage log for LLM calls (one row per call; no prompts, replies or keys are stored)."""

from __future__ import annotations

import datetime as dt
import sqlite3


class UsageLog:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self.conn = conn

    def record(self, r: dict) -> None:
        with self.conn:
            self.conn.execute(
                "INSERT INTO llm_usage (model, purpose, ok, error_kind, attempts, latency_ms, prompt_tokens, "
                "completion_tokens, total_tokens, called_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (r.get("model"), r.get("purpose", "general"), int(bool(r.get("ok"))), r.get("error_kind"),
                 r.get("attempts", 0), r.get("latency_ms", 0), r.get("prompt_tokens"), r.get("completion_tokens"),
                 r.get("total_tokens"), dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")))

    def summary(self) -> dict:
        row = self.conn.execute(
            "SELECT COUNT(*) calls, SUM(ok) ok, COALESCE(SUM(prompt_tokens),0) p, COALESCE(SUM(completion_tokens),0) c, "
            "COALESCE(SUM(total_tokens),0) t, COALESCE(AVG(latency_ms),0) lat FROM llm_usage").fetchone()
        by_purpose = [dict(r) for r in self.conn.execute(
            "SELECT purpose, COUNT(*) calls, COALESCE(SUM(total_tokens),0) tokens FROM llm_usage GROUP BY purpose "
            "ORDER BY calls DESC").fetchall()]
        errors = [dict(r) for r in self.conn.execute(
            "SELECT error_kind, COUNT(*) n FROM llm_usage WHERE ok = 0 GROUP BY error_kind").fetchall()]
        return {"calls": row["calls"], "succeeded": row["ok"] or 0, "prompt_tokens": row["p"],
                "completion_tokens": row["c"], "total_tokens": row["t"], "avg_latency_ms": round(row["lat"]),
                "by_purpose": by_purpose, "errors": errors}
