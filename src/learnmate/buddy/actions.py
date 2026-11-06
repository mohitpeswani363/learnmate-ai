"""Pending actions: proposed by the buddy, saved only after the student confirms."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable

from learnmate.profile import ProfileError
from learnmate.roadmap import RoadmapError, RoadmapService

from .models import ProposedAction

ALLOWED_ACTIONS = {
    "add_result": ("subject_id", "assessment_type", "obtained", "maximum"),
    "add_subject": ("course_code",),
    "report_credits": ("subject_id", "credits"),
    "set_weekly_hours": ("hours",),
    "add_challenge": ("category", "description"),
    "add_goal": ("title",),
    "set_career_interests": ("interests",),
    "regenerate_roadmap": (),
    "publish_roadmap": ("roadmap_id",),
    # Module 8: long-term memory
    "remember": ("kind", "content"),
    "task_status": ("roadmap_id", "task_id", "status"),
    # Module 9: progress and adaptation (supporting extension)
    "accept_adaptation": ("proposal_id",),
}


def validate_action_shape(action_type: str, params: dict) -> list[str]:
    if action_type not in ALLOWED_ACTIONS:
        return [f"Unknown action '{action_type}'."]
    if not isinstance(params, dict):
        return ["params must be an object."]
    return [f"Missing '{k}'." for k in ALLOWED_ACTIONS[action_type] if k not in params]


class ActionStore:
    def __init__(self, conn: sqlite3.Connection, roadmaps: RoadmapService, clock: Callable[[], str],
                 memory_store=None) -> None:
        self.conn = conn
        self.roadmaps = roadmaps
        self.profile = roadmaps.profile
        self._clock = clock
        self.memory = memory_store  # learnmate.memory.MemoryStore (Module 8)
        self.progress = None        # learnmate.progress.ProgressService (Module 9), set by BuddyService

    def _row(self, r: sqlite3.Row) -> ProposedAction:
        return ProposedAction(r["action_type"], json.loads(r["params_json"]), r["summary"], r["origin"], r["id"],
                              r["status"])

    def propose(self, student_id: str, action: ProposedAction) -> ProposedAction:
        problems = validate_action_shape(action.action_type, action.params)
        if problems:
            raise ValueError("; ".join(problems))
        dup = self.conn.execute(
            "SELECT * FROM buddy_actions WHERE student_id = ? AND status = 'pending' AND action_type = ? "
            "AND params_json = ?", (student_id, action.action_type, json.dumps(action.params, sort_keys=True))).fetchone()
        if dup:
            return self._row(dup)
        with self.conn:
            cur = self.conn.execute(
                "INSERT INTO buddy_actions (student_id, action_type, params_json, summary, origin, status, created_at) "
                "VALUES (?,?,?,?,?,'pending',?)",
                (student_id, action.action_type, json.dumps(action.params, sort_keys=True), action.summary,
                 action.origin, self._clock()))
        return self.get(cur.lastrowid)  # type: ignore[arg-type]

    def get(self, action_id: int) -> ProposedAction:
        row = self.conn.execute("SELECT * FROM buddy_actions WHERE id = ?", (action_id,)).fetchone()
        if row is None:
            raise KeyError(f"No action {action_id}.")
        return self._row(row)

    def pending(self, student_id: str) -> list[ProposedAction]:
        rows = self.conn.execute("SELECT * FROM buddy_actions WHERE student_id = ? AND status = 'pending' ORDER BY id",
                                 (student_id,)).fetchall()
        return [self._row(r) for r in rows]

    def _resolve(self, action_id: int, status: str, result: str) -> None:
        with self.conn:
            self.conn.execute("UPDATE buddy_actions SET status = ?, result = ?, resolved_at = ? WHERE id = ?",
                              (status, result, self._clock(), action_id))

    def cancel(self, student_id: str, action_id: int) -> str:
        action = self.get(action_id)
        if action.status != "pending":
            return "That change was already handled."
        self._resolve(action_id, "cancelled", "Cancelled by student.")
        if action.action_type == "accept_adaptation" and self.progress is not None:
            try:
                self.progress.decline_proposal(int(action.params["proposal_id"]))
            except ValueError:
                pass
            return "Okay, your current plan stays as it is. I won't suggest the same change again unless something new happens."
        return "Okay, I won't save that."

    def confirm(self, student_id: str, action_id: int) -> tuple[bool, str, list[ProposedAction]]:
        """Execute a pending action the student confirmed. Returns (ok, message, follow-up proposals)."""
        action = self.get(action_id)
        if action.status != "pending":
            return False, "That change was already handled.", []
        p = action.params
        follow: list[ProposedAction] = []
        try:
            t = action.action_type
            if t == "set_weekly_hours":
                self.profile.set_weekly_study_hours(student_id, float(p["hours"]), confirmed=True)
                msg = f"Saved: {float(p['hours']):g} study hours per week."
            elif t == "add_result":
                r = self.profile.add_assessment_result(int(p["subject_id"]), p["assessment_type"], float(p["obtained"]),
                                                       float(p["maximum"]), assessment_date=p.get("date"))
                msg = f"Saved {p.get('course_code', '')} {p['assessment_type'].replace('_', '-')}: {r.percentage:g}%."
            elif t == "add_subject":
                s = self.profile.register_subject(student_id, p["course_code"])
                msg = f"Added {s.course_code} {s.subject_name} ({s.official_credits:g} official credits)."
            elif t == "report_credits":
                self.profile.update_subject(int(p["subject_id"]), {"student_reported_credits": float(p["credits"])},
                                            confirmed=True)
                msg = "Saved your credit value; it is flagged for verification and the official value is unchanged."
            elif t == "add_challenge":
                self.profile.add_challenge(student_id, p["category"], p["description"],
                                           related_course_code=p.get("related_course_code"))
                msg = "Saved this challenge. Future plans will take it into account."
            elif t == "add_goal":
                self.profile.add_goal(student_id, p["title"])
                msg = f"Saved your goal: {p['title']}."
            elif t == "set_career_interests":
                self.profile.set_career_interests(student_id, list(p["interests"]), confirmed=True)
                msg = "Updated your career interests."
            elif t == "remember":
                if self.memory is None:
                    raise ValueError("Memory is not available.")
                st = self.profile.get_student(student_id)
                item = self.memory.remember(student_id, p["kind"], p["content"],
                                            source_message_id=p.get("source_message_id"),
                                            data_source="simulated" if st.data_source.value == "simulated" else "self_declared")
                msg = f"I'll remember that ({item.kind.label.lower()})."
                if item.supersedes_id:
                    msg += " Your earlier preference is kept in your history."
            elif t == "task_status":
                if self.memory is None:
                    raise ValueError("Memory is not available.")
                rm = self.roadmaps.get(int(p["roadmap_id"]))
                if rm.student_id != student_id or p["task_id"] not in {x["id"] for x in rm.content["tasks"]}:
                    raise ValueError("That task is not in your roadmap.")
                self.memory.set_task_status(rm.id, p["task_id"], p["status"], p.get("note"))
                msg = f"Marked {p['task_id']} as {p['status']}."
            elif t == "regenerate_roadmap":
                previous = self.roadmaps.get_active(student_id)
                rm = self.roadmaps.generate(student_id)
                if self.memory is not None:
                    self.memory.add_change_reason(rm.id, p.get("reason") or "Requested by the student in chat.",
                                                  previous.id if previous else None)
                verdict = rm.validation.get("verdict")
                msg = f"Built roadmap {rm.roadmap_code} (validation: {verdict}). Your previous roadmaps are kept."
                if rm.status.value == "validated":
                    follow.append(ProposedAction("publish_roadmap", {"roadmap_id": rm.id},
                                                 f"Make {rm.roadmap_code} your active plan for the week of "
                                                 f"{rm.week_start}?"))
            elif t == "accept_adaptation":
                if self.progress is None:
                    raise ValueError("Progress tracking is not available.")
                rm = self.progress.accept_proposal(int(p["proposal_id"]), confirmed=True)
                msg = f"{rm.roadmap_code} is now your active roadmap. Your previous version is kept in your history."
            elif t == "publish_roadmap":
                rm = self.roadmaps.publish(int(p["roadmap_id"]), confirmed=True)
                msg = f"{rm.roadmap_code} is now your active roadmap."
            else:
                raise ValueError(f"Unsupported action {t}.")
        except (ProfileError, RoadmapError, ValueError, KeyError, LookupError) as exc:
            self._resolve(action_id, "failed", str(exc)[:300])
            return False, f"I couldn't save that: {exc}", []
        self._resolve(action_id, "confirmed", msg)
        return True, msg, follow
