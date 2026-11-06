"""Soft Skills Development Space.

Soft skills are never marked as objectively verified. Everything shown is labelled as what it is:
the student's self-rating, practice the student logged, and feedback the student reported.
Ratings are append-only; logs are kept and can be hidden (not rewritten).
"""

from __future__ import annotations

import datetime as dt
import sqlite3
from collections import defaultdict

from learnmate.memory import scrub_sensitive
from learnmate.profile import ChangePreview, ConfirmationRequiredError
from learnmate.profile.errors import NotFoundError, ProfileValidationError

from .data import CareerData

ENTRY_TYPES = ("practice", "challenge", "reflection", "feedback")
FEEDBACK_FROM = ("peer", "senior", "mentor", "faculty", "interviewer", "club", "other")
SOFT_SHARE = 0.10            # share of weekly study time suggested for soft skills
MIN_MINUTES, MAX_MINUTES = 20, 90
EVIDENCE_LABEL = ("Self-reported: your own rating, practice you logged and feedback you reported. "
                  "This is not an objective assessment of the skill.")


def clean_text(text: str | None, limit: int) -> str | None:
    """Strip, remove sensitive data (passwords, IDs, phone numbers...) and cap length."""
    if text is None or not str(text).strip():
        return None
    return scrub_sensitive(str(text).strip()).text[:limit]


def week_start(day: str) -> str:
    d = dt.date.fromisoformat(day[:10])
    return (d - dt.timedelta(days=d.weekday())).isoformat()


class SoftSkillService:
    def __init__(self, conn: sqlite3.Connection, data: CareerData, profile) -> None:
        self.conn = conn
        self.data = data
        self.profile = profile

    # ------------------------------------------------------------------ catalogue
    def catalogue(self) -> list[dict]:
        scale = self.data.soft_meta.get("rating_scale", {})
        return [{"id": s["id"], "name": s["name"], "description": s["description"],
                 "rubric": [{"rating": i + 1, "label": scale.get(str(i + 1), str(i + 1)), "descriptor": r}
                            for i, r in enumerate(s["rubric"])]}
                for s in self.data.soft_skills.values()]

    def _skill(self, skill_id: str) -> dict:
        key = str(skill_id).strip().lower().replace(" ", "_")
        if key not in self.data.soft_skills:
            for s in self.data.soft_skills.values():
                if s["name"].lower() == str(skill_id).strip().lower():
                    return s
            raise ProfileValidationError(f"Unknown soft skill '{skill_id}'. Known: {', '.join(self.data.soft_skills)}.")
        return self.data.soft_skills[key]

    @staticmethod
    def _rating(value) -> int:
        try:
            r = int(value)
        except (TypeError, ValueError):
            raise ProfileValidationError("Self-rating must be a whole number from 1 to 4.") from None
        if not 1 <= r <= 4:
            raise ProfileValidationError("Self-rating must be from 1 (starting) to 4 (confident).")
        return r

    def _plan_row(self, student_id: str, skill_id: str):
        return self.conn.execute("SELECT * FROM soft_skill_plans WHERE student_id = ? AND skill_id = ?",
                                 (student_id, skill_id)).fetchone()

    # ------------------------------------------------------------------ plans and ratings
    def start(self, student_id: str, skill_id: str, self_rating: int, *, objective: str | None = None,
              target_rating: int | None = None, note: str | None = None) -> dict:
        """Start developing a soft skill with a current self-assessment."""
        self.profile.get_student(student_id)
        s = self._skill(skill_id)
        rating = self._rating(self_rating)
        if self._plan_row(student_id, s["id"]):
            raise ProfileValidationError(f"You are already working on {s['name']}. Add a new self-rating instead.")
        target = self._rating(target_rating) if target_rating is not None else min(4, rating + 1)
        if target < rating:
            raise ProfileValidationError("The target rating cannot be below your current rating.")
        goal = clean_text(objective, 300) or s["objectives"][str(min(4, rating))]
        now = self.profile._now()  # noqa: SLF001
        with self.conn:
            self.conn.execute("INSERT INTO soft_skill_plans (student_id, skill_id, objective, target_rating, started_at, "
                              "updated_at) VALUES (?,?,?,?,?,?)", (student_id, s["id"], goal, target, now, now))
            self._insert_rating(student_id, s["id"], rating, note, now)
            self.profile._log(student_id, "soft_skill_plan", s["id"], "create", None,  # noqa: SLF001
                              {"rating": rating, "target": target, "objective": goal})
        return self.plan(student_id, s["id"])

    def _insert_rating(self, student_id: str, skill_id: str, rating: int, note: str | None, now: str) -> None:
        clean = clean_text(note, 300)
        self.conn.execute("INSERT INTO soft_skill_ratings (student_id, skill_id, rating, note, data_source, rated_at) "
                          "VALUES (?,?,?,?,'self_declared',?)", (student_id, skill_id, rating, clean, now))

    def rate(self, student_id: str, skill_id: str, rating: int, note: str | None = None) -> dict:
        """Add a new self-rating. Earlier ratings are kept."""
        s = self._skill(skill_id)
        if not self._plan_row(student_id, s["id"]):
            raise NotFoundError(f"Start {s['name']} first.")
        with self.conn:
            self._insert_rating(student_id, s["id"], self._rating(rating), note, self.profile._now())  # noqa: SLF001
        return self.plan(student_id, s["id"])

    def update_plan(self, student_id: str, skill_id: str, *, objective: str | None = None,
                    target_rating: int | None = None, status: str | None = None, confirmed: bool = False) -> dict:
        s = self._skill(skill_id)
        row = self._plan_row(student_id, s["id"])
        if row is None:
            raise NotFoundError(f"No plan for {s['name']}.")
        after = {}
        if objective is not None:
            after["objective"] = clean_text(objective, 300) or row["objective"]
        if target_rating is not None:
            after["target_rating"] = self._rating(target_rating)
        if status is not None:
            if status not in ("active", "paused", "completed"):
                raise ProfileValidationError("Status must be active, paused or completed.")
            after["status"] = status
        before = {k: row[k] for k in after}
        if not after or before == after:
            return self.plan(student_id, s["id"])
        if not confirmed:
            raise ConfirmationRequiredError(ChangePreview("update", "soft_skill_plan", s["id"], before, after,
                                                          list(after)))
        sets = ", ".join(f"{k} = ?" for k in after)
        with self.conn:
            self.conn.execute(f"UPDATE soft_skill_plans SET {sets}, updated_at = ? WHERE id = ?",  # noqa: S608
                              (*after.values(), self.profile._now(), row["id"]))  # noqa: SLF001
            self.profile._log(student_id, "soft_skill_plan", s["id"], "update", before, after)  # noqa: SLF001
        return self.plan(student_id, s["id"])

    def ratings(self, student_id: str, skill_id: str) -> list[dict]:
        return [dict(r) for r in self.conn.execute(
            "SELECT rating, note, data_source, rated_at FROM soft_skill_ratings WHERE student_id = ? AND skill_id = ? "
            "ORDER BY id", (student_id, skill_id)).fetchall()]

    # ------------------------------------------------------------------ weekly practice
    def minutes_per_skill(self, student_id: str) -> tuple[int, str]:
        student = self.profile.get_student(student_id)
        active = self.conn.execute("SELECT COUNT(*) FROM soft_skill_plans WHERE student_id = ? AND status = 'active'",
                                   (student_id,)).fetchone()[0] or 1
        if student.weekly_study_hours is None:
            return 30, "Add your weekly study hours to size soft-skill practice; 30 minutes per skill is shown."
        total = student.weekly_study_hours * 60 * SOFT_SHARE
        per = int(max(MIN_MINUTES, min(MAX_MINUTES, total / active)) // 5 * 5)
        return per, (f"About {SOFT_SHARE:.0%} of your {student.weekly_study_hours:g} weekly hours, shared across "
                     f"{active} active soft skill(s).")

    def weekly_tasks(self, student_id: str, skill_id: str, on: str | None = None) -> dict:
        """This week's practice tasks: chosen by your latest self-rating and rotated by week (deterministic)."""
        s = self._skill(skill_id)
        ratings = self.ratings(student_id, s["id"])
        if not ratings:
            raise NotFoundError(f"Start {s['name']} with a self-rating first.")
        level = ratings[-1]["rating"]
        day = on or self.profile._today()  # noqa: SLF001
        ws = week_start(day)
        budget, why = self.minutes_per_skill(student_id)
        pool = [t for t in s["tasks"] if level in t["levels"]] or list(s["tasks"])
        week_no = dt.date.fromisoformat(ws).isocalendar()[1]
        rotated = pool[week_no % len(pool):] + pool[:week_no % len(pool)]
        chosen, used = [], 0
        for t in rotated:
            if used + t["minutes"] <= budget or not chosen:
                chosen.append(t)
                used += t["minutes"]
        done = {r["item_id"] for r in self.conn.execute(
            "SELECT item_id FROM soft_skill_logs WHERE student_id = ? AND skill_id = ? AND week_start = ? "
            "AND entry_type = 'practice' AND status = 'active'", (student_id, s["id"], ws)).fetchall()}
        challenge = s["challenges"][week_no % len(s["challenges"])] if s.get("challenges") else None
        return {"week_start": ws, "level": level, "budget_minutes": budget, "budget_reason": why,
                "tasks": [{**t, "done": t["id"] in done} for t in chosen], "planned_minutes": used,
                "challenge": challenge}

    # ------------------------------------------------------------------ logs
    def log(self, student_id: str, skill_id: str, entry_type: str, *, title: str | None = None,
            item_id: str | None = None, minutes: int | None = None, notes: str | None = None,
            feedback_from: str | None = None, on: str | None = None) -> dict:
        """Record practice, a challenge, a reflection or feedback someone gave you (all self-reported)."""
        s = self._skill(skill_id)
        if not self._plan_row(student_id, s["id"]):
            raise NotFoundError(f"Start {s['name']} first.")
        if entry_type not in ENTRY_TYPES:
            raise ProfileValidationError(f"Entry type must be one of {', '.join(ENTRY_TYPES)}.")
        known = {t["id"]: t for t in s["tasks"]} | {c["id"]: c for c in s.get("challenges", [])}
        if item_id is not None and item_id not in known:
            raise ProfileValidationError(f"Unknown task or challenge '{item_id}' for {s['name']}.")
        label = (title or (known[item_id]["title"] if item_id else "")).strip()
        if not label:
            label = {"reflection": "Reflection", "feedback": "Feedback"}.get(entry_type, "Practice")
        if entry_type == "feedback":
            if feedback_from not in FEEDBACK_FROM:
                raise ProfileValidationError(f"Say who gave the feedback: {', '.join(FEEDBACK_FROM)}.")
            if not notes or not notes.strip():
                raise ProfileValidationError("Write down what the feedback said.")
        elif feedback_from is not None:
            raise ProfileValidationError("feedback_from is only for feedback entries.")
        if entry_type == "reflection" and (not notes or not notes.strip()):
            raise ProfileValidationError("A reflection needs some text.")
        if minutes is not None and not 0 < int(minutes) <= 600:
            raise ProfileValidationError("Minutes must be between 1 and 600.")
        if minutes is None and item_id and "minutes" in known[item_id]:
            minutes = known[item_id]["minutes"]
        now = self.profile._now()  # noqa: SLF001
        day = on or now
        clean = clean_text(notes, 1000)
        with self.conn:
            cur = self.conn.execute(
                "INSERT INTO soft_skill_logs (student_id, skill_id, entry_type, item_id, title, minutes, notes, "
                "feedback_from, data_source, week_start, logged_at) VALUES (?,?,?,?,?,?,?,?,'self_declared',?,?)",
                (student_id, s["id"], entry_type, item_id, clean_text(label, 120),
                 int(minutes) if minutes else None, clean, feedback_from, week_start(day), now))
        return dict(self.conn.execute("SELECT * FROM soft_skill_logs WHERE id = ?", (cur.lastrowid,)).fetchone())

    def remove_log(self, student_id: str, log_id: int, *, confirmed: bool = False) -> None:
        row = self.conn.execute("SELECT * FROM soft_skill_logs WHERE id = ? AND student_id = ?",
                                (log_id, student_id)).fetchone()
        if row is None:
            raise NotFoundError(f"No log entry {log_id}.")
        if not confirmed:
            raise ConfirmationRequiredError(ChangePreview("remove", "soft_skill_log", log_id, {"title": row["title"]},
                                                          None, ["status"]))
        with self.conn:
            self.conn.execute("UPDATE soft_skill_logs SET status = 'removed' WHERE id = ?", (log_id,))
            self.profile._log(student_id, "soft_skill_log", log_id, "remove", {"title": row["title"]}, None)  # noqa: SLF001

    def logs(self, student_id: str, skill_id: str) -> list[dict]:
        return [dict(r) for r in self.conn.execute(
            "SELECT * FROM soft_skill_logs WHERE student_id = ? AND skill_id = ? AND status = 'active' ORDER BY id",
            (student_id, skill_id)).fetchall()]

    # ------------------------------------------------------------------ views
    def progress(self, student_id: str, skill_id: str, weeks: int = 6) -> dict:
        s = self._skill(skill_id)
        logs = self.logs(student_id, s["id"])
        ratings = self.ratings(student_id, s["id"])
        today = dt.date.fromisoformat(self.profile._today())  # noqa: SLF001
        start = dt.date.fromisoformat(week_start(today.isoformat())) - dt.timedelta(weeks=weeks - 1)
        per_week = {(start + dt.timedelta(weeks=i)).isoformat(): {"minutes": 0, "entries": 0} for i in range(weeks)}
        by_type: dict[str, int] = defaultdict(int)
        feedback_by: dict[str, int] = defaultdict(int)
        for lg in logs:
            by_type[lg["entry_type"]] += 1
            if lg["entry_type"] == "feedback":
                feedback_by[lg["feedback_from"]] += 1
            if lg["week_start"] in per_week:
                per_week[lg["week_start"]]["minutes"] += lg["minutes"] or 0
                per_week[lg["week_start"]]["entries"] += 1
        active = [w for w, v in per_week.items() if v["entries"]]
        streak = 0
        for w in reversed(list(per_week)):
            if not per_week[w]["entries"]:
                break
            streak += 1
        first, latest = (ratings[0]["rating"], ratings[-1]["rating"]) if ratings else (None, None)
        feedback = self._feedback(s, ratings, by_type, feedback_by, len(active), weeks)
        return {"skill_id": s["id"], "name": s["name"], "self_rating_first": first, "self_rating_latest": latest,
                "ratings": ratings, "weekly": [{"week_start": w, **v} for w, v in per_week.items()],
                "active_weeks": len(active), "streak_weeks": streak, "counts": dict(by_type),
                "feedback_sources": dict(feedback_by), "evidence_label": EVIDENCE_LABEL,
                "verified": False, "guidance": feedback}

    @staticmethod
    def _feedback(s: dict, ratings: list[dict], by_type: dict, feedback_by: dict, active: int, weeks: int) -> list[str]:
        """Deterministic coaching notes from the student's own logs."""
        out: list[str] = []
        if not by_type.get("practice"):
            out.append("No practice logged yet. Start with one of this week's tasks.")
        elif active < 3:
            out.append(f"You practised in {active} of the last {weeks} weeks. Short, regular practice helps more "
                       "than occasional long sessions.")
        else:
            out.append(f"You practised in {active} of the last {weeks} weeks. Keep the routine.")
        if not feedback_by:
            out.append("No feedback from another person yet. Ask a peer, senior or faculty member to watch one "
                       "attempt and tell you one thing to improve; it makes your progress more credible than a "
                       "self-rating alone.")
        if len(ratings) >= 2 and ratings[-1]["rating"] > ratings[0]["rating"] and not feedback_by:
            out.append("Your self-rating went up. Confirm it with outside feedback before you describe this skill "
                       "as a strength.")
        if not by_type.get("challenge"):
            out.append(f"Try a practical challenge, e.g. \"{s['challenges'][0]['title']}\".")
        if not by_type.get("reflection"):
            out.append("Write a short reflection after practice: " + s["reflection_prompts"][0])
        return out

    def plan(self, student_id: str, skill_id: str) -> dict:
        s = self._skill(skill_id)
        row = self._plan_row(student_id, s["id"])
        if row is None:
            raise NotFoundError(f"No plan for {s['name']}.")
        scale = self.data.soft_meta.get("rating_scale", {})
        ratings = self.ratings(student_id, s["id"])
        latest = ratings[-1]["rating"] if ratings else None
        return {
            "skill_id": s["id"], "name": s["name"], "description": s["description"], "status": row["status"],
            "self_assessment": {"rating": latest, "label": scale.get(str(latest), ""),
                                "descriptor": s["rubric"][latest - 1] if latest else "", "source": "self_declared"},
            "objective": row["objective"], "target_rating": row["target_rating"],
            "target_label": scale.get(str(row["target_rating"]), ""),
            "this_week": self.weekly_tasks(student_id, s["id"]),
            "challenges": list(s.get("challenges", [])), "resources": list(s.get("resources", [])),
            "reflection_prompts": list(s.get("reflection_prompts", [])),
            "progress": self.progress(student_id, s["id"]), "started_at": row["started_at"],
        }

    def overview(self, student_id: str) -> list[dict]:
        rows = self.conn.execute("SELECT skill_id FROM soft_skill_plans WHERE student_id = ? ORDER BY started_at, id",
                                 (student_id,)).fetchall()
        return [self.plan(student_id, r["skill_id"]) for r in rows if r["skill_id"] in self.data.soft_skills]

    def export(self, student_id: str) -> dict:
        return {"plans": [dict(r) for r in self.conn.execute("SELECT * FROM soft_skill_plans WHERE student_id = ?",
                                                             (student_id,)).fetchall()],
                "ratings": [dict(r) for r in self.conn.execute("SELECT * FROM soft_skill_ratings WHERE student_id = ?",
                                                               (student_id,)).fetchall()],
                "logs": [dict(r) for r in self.conn.execute("SELECT * FROM soft_skill_logs WHERE student_id = ?",
                                                            (student_id,)).fetchall()]}
