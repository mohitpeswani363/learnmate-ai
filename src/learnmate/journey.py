"""Onboarding journey (Module 12): which setup steps a student has completed, derived from saved records.

Nothing here stores duplicate data: every 'done' flag is computed from the tables the modules
already keep. Only the student's choice to skip a step or hide the guide is stored.
"""

from __future__ import annotations

import datetime as dt
import json
import sqlite3
from dataclasses import dataclass

STEPS = (
    # id, title, nav section, why, required
    ("profile", "Create your profile", "Settings", "Your name, year and semester.", True),
    ("subjects", "Add your subjects and credits", "Academic Hub",
     "Credits come from the verified IIT Patna course list.", False),
    ("exams", "Enter your exam performance", "Academic Hub", "Marks let LearnMate find weak subjects and trends.", False),
    ("career", "Choose career interests", "Career Explorer", "Your goals decide which skills matter most.", False),
    ("difficulties", "Record current difficulties", "AI Buddy",
     "Tell the buddy what is hard right now, e.g. balancing placement prep with coursework.", False),
    ("diagnostic", "Take a diagnostic assessment", "Academic Hub",
     "A 10-minute adaptive test gives objective skill evidence.", False),
    ("roadmap", "Get your personalised roadmap", "My Learning Roadmap",
     "Needs your real weekly study hours; the plan is checked against academic rules.", False),
    ("buddy", "Start a conversation with your buddy", "AI Buddy", "Ask about a subject, your week or your career.", False),
)


@dataclass(frozen=True)
class Step:
    id: str
    title: str
    section: str
    why: str
    required: bool
    done: bool
    skipped: bool
    detail: str = ""


class JourneyService:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self.conn = conn

    def _count(self, sql: str, sid: str) -> int:
        return self.conn.execute(sql, (sid,)).fetchone()[0]

    def _pref(self, sid: str, key: str, default):
        r = self.conn.execute("SELECT value_json FROM app_preferences WHERE student_id = ? AND key = ?",
                              (sid, key)).fetchone()
        return json.loads(r["value_json"]) if r else default

    def _set_pref(self, sid: str, key: str, value) -> None:
        with self.conn:
            self.conn.execute("INSERT INTO app_preferences (student_id, key, value_json, updated_at) VALUES (?,?,?,?) "
                              "ON CONFLICT(student_id, key) DO UPDATE SET value_json = excluded.value_json, "
                              "updated_at = excluded.updated_at",
                              (sid, key, json.dumps(value), dt.datetime.now(dt.timezone.utc).isoformat()))

    def steps(self, student_id: str) -> list[Step]:
        c = self._count
        hours = self.conn.execute("SELECT weekly_study_hours FROM student WHERE student_id = ?",
                                  (student_id,)).fetchone()
        done = {
            "profile": hours is not None,
            "subjects": c("SELECT COUNT(*) FROM enrolled_subjects WHERE student_id = ?", student_id) > 0,
            "exams": c("SELECT COUNT(*) FROM academic_results r JOIN enrolled_subjects s ON s.id = r.enrolled_subject_id "
                       "WHERE s.student_id = ? AND r.status = 'active'", student_id) > 0,
            "career": c("SELECT COUNT(*) FROM student_goals WHERE student_id = ? AND goal_type = 'career_interest' "
                        "AND status = 'active'", student_id) > 0,
            "difficulties": c("SELECT COUNT(*) FROM student_challenges WHERE student_id = ?", student_id) > 0,
            "diagnostic": c("SELECT COUNT(*) FROM diagnostic_sessions WHERE student_id = ? AND status = 'completed'",
                            student_id) > 0,
            "roadmap": c("SELECT COUNT(*) FROM roadmaps WHERE student_id = ? AND status = 'published'", student_id) > 0,
            "buddy": c("SELECT COUNT(*) FROM buddy_messages WHERE student_id = ? AND role = 'user'", student_id) > 0,
        }
        skipped = set(self._pref(student_id, "setup_skipped", []))
        detail = {"roadmap": "" if hours is None or hours["weekly_study_hours"] else "Add weekly study hours first."}
        return [Step(i, t, sec, why, req, done[i], i in skipped and not done[i], detail.get(i, ""))
                for i, t, sec, why, req in STEPS]

    def progress(self, student_id: str) -> dict:
        steps = self.steps(student_id)
        finished = sum(1 for s in steps if s.done or s.skipped)
        nxt = next((s for s in steps if not s.done and not s.skipped), None)
        return {"steps": steps, "done": sum(1 for s in steps if s.done), "finished": finished, "total": len(steps),
                "complete": nxt is None, "next": nxt, "hidden": bool(self._pref(student_id, "setup_hidden", False))}

    def skip(self, student_id: str, step_id: str) -> None:
        if step_id not in {s[0] for s in STEPS} or step_id == "profile":
            raise ValueError("That step cannot be skipped.")
        skipped = set(self._pref(student_id, "setup_skipped", []))
        skipped.add(step_id)
        self._set_pref(student_id, "setup_skipped", sorted(skipped))

    def unskip(self, student_id: str, step_id: str) -> None:
        skipped = set(self._pref(student_id, "setup_skipped", [])) - {step_id}
        self._set_pref(student_id, "setup_skipped", sorted(skipped))

    def set_hidden(self, student_id: str, hidden: bool) -> None:
        self._set_pref(student_id, "setup_hidden", bool(hidden))
