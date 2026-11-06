"""Persistence for memory items, sessions, summaries and roadmap progress."""

from __future__ import annotations

import json
import sqlite3
from collections import Counter
from collections.abc import Callable
from datetime import datetime

from .models import MemoryCategory, MemoryItem, MemoryKind, SessionSummary
from .privacy import detect_injection, scrub_sensitive

SESSION_GAP_MINUTES = 30
MAX_ITEM_CHARS = 300


class MemoryError_(ValueError):
    """A memory operation was not valid."""


def _item(r: sqlite3.Row) -> MemoryItem:
    return MemoryItem(r["id"], r["student_id"], MemoryCategory(r["category"]), MemoryKind(r["kind"]), r["content"],
                      r["status"], r["supersedes_id"], r["source"], r["source_message_id"], r["data_source"],
                      r["created_at"])


class MemoryStore:
    def __init__(self, conn: sqlite3.Connection, clock: Callable[[], str]) -> None:
        self.conn = conn
        self._clock = clock

    # ================================================================== memory items
    def items(self, student_id: str, *, include_history: bool = False,
              category: MemoryCategory | None = None) -> list[MemoryItem]:
        sql = "SELECT * FROM memory_items WHERE student_id = ?"
        params: list = [student_id]
        if not include_history:
            sql += " AND status = 'active'"
        if category:
            sql += " AND category = ?"
            params.append(category.value)
        return [_item(r) for r in self.conn.execute(sql + " ORDER BY kind, id", params).fetchall()]

    def get(self, item_id: int) -> MemoryItem:
        row = self.conn.execute("SELECT * FROM memory_items WHERE id = ?", (item_id,)).fetchone()
        if row is None:
            raise MemoryError_(f"No memory item {item_id}.")
        return _item(row)

    def history_of(self, item_id: int) -> list[MemoryItem]:
        """Earlier values this item replaced (newest first)."""
        out, current = [], self.get(item_id)
        while current.supersedes_id:
            try:
                current = self.get(current.supersedes_id)
            except MemoryError_:
                break
            out.append(current)
        return out

    def _clean(self, content: str) -> str:
        text = (content or "").strip()
        if not text:
            raise MemoryError_("Memory content is empty.")
        if detect_injection(text):
            raise MemoryError_("This looks like an instruction to the system, not a fact about you, so it was not saved.")
        scrubbed = scrub_sensitive(text)
        if scrubbed.removed:
            raise MemoryError_("Not saved: it contained sensitive details (" + ", ".join(scrubbed.removed) + ").")
        return text[:MAX_ITEM_CHARS]

    def remember(self, student_id: str, kind: MemoryKind | str, content: str, *, source: str = "conversation",
                 source_message_id: int | None = None, data_source: str = "self_declared") -> MemoryItem:
        """Save a fact. Single-valued kinds supersede the previous value (which is kept as history)."""
        kind = MemoryKind(kind)
        text = self._clean(content)
        previous = None
        if kind.single_valued:
            previous = next((i for i in self.items(student_id) if i.kind is kind), None)
            if previous and previous.content.strip().lower() == text.lower():
                return previous
        else:
            dup = next((i for i in self.items(student_id) if i.kind is kind
                        and i.content.strip().lower() == text.lower()), None)
            if dup:
                return dup
        with self.conn:
            if previous:
                self.conn.execute("UPDATE memory_items SET status = 'superseded' WHERE id = ?", (previous.id,))
            cur = self.conn.execute(
                "INSERT INTO memory_items (student_id, category, kind, content, status, supersedes_id, source, "
                "source_message_id, data_source, created_at) VALUES (?,?,?,?, 'active', ?,?,?,?,?)",
                (student_id, kind.category.value, kind.value, text, previous.id if previous else None, source,
                 source_message_id, data_source, self._clock()))
        return self.get(cur.lastrowid)  # type: ignore[arg-type]

    def correct(self, item_id: int, new_content: str) -> MemoryItem:
        """Student correction: the new value supersedes the old one, which stays in history."""
        old = self.get(item_id)
        if old.status != "active":
            raise MemoryError_("Only current memories can be corrected.")
        text = self._clean(new_content)
        with self.conn:
            self.conn.execute("UPDATE memory_items SET status = 'superseded' WHERE id = ?", (item_id,))
            cur = self.conn.execute(
                "INSERT INTO memory_items (student_id, category, kind, content, status, supersedes_id, source, "
                "source_message_id, data_source, created_at) VALUES (?,?,?,?, 'active', ?, 'student_edit', NULL, ?, ?)",
                (old.student_id, old.category.value, old.kind.value, text, item_id, old.data_source, self._clock()))
        return self.get(cur.lastrowid)  # type: ignore[arg-type]

    def forget(self, item_id: int) -> None:
        """Remove a memory and its earlier versions completely (privacy)."""
        chain = [self.get(item_id), *self.history_of(item_id)]
        with self.conn:
            for item in chain:
                self.conn.execute("DELETE FROM memory_items WHERE id = ?", (item.id,))

    # ================================================================== sessions
    def current_session(self, student_id: str) -> int | None:
        row = self.conn.execute("SELECT * FROM buddy_sessions WHERE student_id = ? AND ended_at IS NULL "
                                "ORDER BY id DESC LIMIT 1", (student_id,)).fetchone()
        return row["id"] if row else None

    def start_session(self, student_id: str) -> int:
        with self.conn:
            cur = self.conn.execute("INSERT INTO buddy_sessions (student_id, started_at, last_activity_at) "
                                    "VALUES (?,?,?)", (student_id, self._clock(), self._clock()))
        return cur.lastrowid  # type: ignore[return-value]

    def touch(self, session_id: int) -> None:
        with self.conn:
            self.conn.execute("UPDATE buddy_sessions SET last_activity_at = ? WHERE id = ?", (self._clock(), session_id))

    def is_stale(self, session_id: int) -> bool:
        row = self.conn.execute("SELECT last_activity_at FROM buddy_sessions WHERE id = ?", (session_id,)).fetchone()
        if row is None:
            return True
        last = datetime.fromisoformat(row["last_activity_at"])
        now = datetime.fromisoformat(self._clock())
        return (now - last).total_seconds() > SESSION_GAP_MINUTES * 60

    def end_session(self, session_id: int) -> SessionSummary | None:
        """Close a session and save its deterministic summary (no LLM, so nothing can be invented)."""
        row = self.conn.execute("SELECT * FROM buddy_sessions WHERE id = ?", (session_id,)).fetchone()
        if row is None or row["ended_at"]:
            return self.summary_for(session_id)
        messages = self.conn.execute("SELECT * FROM buddy_messages WHERE session_id = ? ORDER BY id",
                                     (session_id,)).fetchall()
        with self.conn:
            self.conn.execute("UPDATE buddy_sessions SET ended_at = ? WHERE id = ?", (self._clock(), session_id))
        user_msgs = [m for m in messages if m["role"] == "user"]
        if not user_msgs:
            return None
        topics = Counter(i for m in user_msgs for i in json.loads(m["intents_json"])
                         if i not in ("greeting", "general"))
        topic_list = [t for t, _ in topics.most_common(4)]
        saved = [r["summary"].rstrip(".?") for r in self.conn.execute(
            "SELECT summary FROM buddy_actions WHERE student_id = ? AND status = 'confirmed' AND resolved_at >= ? "
            "ORDER BY id", (row["student_id"], row["started_at"])).fetchall()]
        pending = [r["summary"] for r in self.conn.execute(
            "SELECT summary FROM buddy_actions WHERE student_id = ? AND status = 'pending' ORDER BY id",
            (row["student_id"],)).fetchall()]
        recommended: list[str] = []
        for m in messages:
            if m["role"] == "assistant":
                for rec in json.loads(m["payload_json"]).get("recommendations", []):
                    item = f"{rec['subject_or_skill']}: {rec['action'].split('. ')[0][:90]}"
                    if item not in recommended:
                        recommended.append(item)
        parts = [f"{len(user_msgs)} message(s) about " + (", ".join(t.replace("_", " ") for t in topic_list)
                                                          or "general questions") + "."]
        if saved:
            parts.append("Saved: " + "; ".join(saved[:4]))
        if recommended:
            parts.append("Suggested next steps: " + "; ".join(recommended[:3]))
        open_items = pending[:4] + [f"Try: {r}" for r in recommended[:2]]
        with self.conn:
            self.conn.execute(
                "INSERT INTO conversation_summaries (student_id, session_id, summary, topics_json, saved_changes_json, "
                "open_items_json, message_count, method, created_at) VALUES (?,?,?,?,?,?,?, 'deterministic', ?)",
                (row["student_id"], session_id, " ".join(parts), json.dumps(topic_list), json.dumps(saved[:10]),
                 json.dumps(open_items), len(messages), self._clock()))
        return self.summary_for(session_id)

    def summary_for(self, session_id: int) -> SessionSummary | None:
        r = self.conn.execute("SELECT * FROM conversation_summaries WHERE session_id = ?", (session_id,)).fetchone()
        return self._summary(r) if r else None

    def summaries(self, student_id: str, limit: int = 20) -> list[SessionSummary]:
        rows = self.conn.execute("SELECT * FROM conversation_summaries WHERE student_id = ? ORDER BY id DESC LIMIT ?",
                                 (student_id, limit)).fetchall()
        return [self._summary(r) for r in rows]

    @staticmethod
    def _summary(r: sqlite3.Row) -> SessionSummary:
        return SessionSummary(r["id"], r["session_id"], r["summary"], tuple(json.loads(r["topics_json"])),
                              tuple(json.loads(r["saved_changes_json"])), tuple(json.loads(r["open_items_json"])),
                              r["message_count"], r["created_at"])

    def delete_summary(self, summary_id: int) -> None:
        with self.conn:
            self.conn.execute("DELETE FROM conversation_summaries WHERE id = ?", (summary_id,))

    def clear_conversations(self, student_id: str) -> None:
        """Delete all conversation messages and summaries (stored facts are kept)."""
        with self.conn:
            self.conn.execute("DELETE FROM buddy_messages WHERE student_id = ?", (student_id,))
            self.conn.execute("DELETE FROM conversation_summaries WHERE student_id = ?", (student_id,))
            self.conn.execute("DELETE FROM buddy_sessions WHERE student_id = ?", (student_id,))

    # ================================================================== roadmap progress
    def set_task_status(self, roadmap_id: int, task_id: str, status: str, note: str | None = None,
                        source: str = "student") -> None:
        if status not in ("done", "missed", "in_progress", "skipped"):
            raise MemoryError_(f"Unknown task status '{status}'.")
        with self.conn:
            self.conn.execute("INSERT INTO roadmap_task_status (roadmap_id, task_id, status, note, source, recorded_at) "
                              "VALUES (?,?,?,?,?,?)", (roadmap_id, task_id, status, (note or "")[:200] or None,
                                                       source, self._clock()))

    def task_statuses(self, roadmap_id: int) -> dict[str, dict]:
        """Latest status per task (history is kept in the table)."""
        out: dict[str, dict] = {}
        for r in self.conn.execute("SELECT * FROM roadmap_task_status WHERE roadmap_id = ? ORDER BY id",
                                   (roadmap_id,)).fetchall():
            out[r["task_id"]] = {"status": r["status"], "note": r["note"], "recorded_at": r["recorded_at"]}
        return out

    def add_change_reason(self, roadmap_id: int, reason: str, previous_roadmap_id: int | None) -> None:
        with self.conn:
            self.conn.execute("INSERT INTO roadmap_change_reasons (roadmap_id, previous_roadmap_id, reason, created_at) "
                              "VALUES (?,?,?,?)", (roadmap_id, previous_roadmap_id, scrub_sensitive(reason).text[:300],
                                                   self._clock()))

    def change_reasons(self, roadmap_id: int) -> list[str]:
        return [r["reason"] for r in self.conn.execute(
            "SELECT reason FROM roadmap_change_reasons WHERE roadmap_id = ? ORDER BY id", (roadmap_id,)).fetchall()]
