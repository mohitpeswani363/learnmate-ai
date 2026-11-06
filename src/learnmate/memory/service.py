"""Long-Term Memory and Context Engine (Module 8).

A memory layer over the structured records the other modules already keep
(profile, exam history, evidence, roadmaps, conversations), plus memory_items
for facts that have no structured home. It provides:

* ``snapshot``  - everything remembered, by category, with source and time
* ``retrieve``  - only what a given question needs, split into tiers
* ``export``    - a complete copy of the student's records
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import asdict, is_dataclass
from enum import Enum
from typing import Any

from learnmate.roadmap import RoadmapService

from .models import MemoryCategory, MemoryContext, MemoryKind, MemoryRecord
from .store import MemoryStore

ACADEMIC_CHALLENGES = {"subject_weakness", "concept_understanding", "exam_performance"}
ACADEMIC_INTENTS = {"exam_performance", "subject_difficulty", "academic_doubt", "progress_review", "study_planning"}
CAREER_INTENTS = {"career_exploration", "skill_development", "competitive_programming"}
PERSONAL_INTENTS = {"time_management", "motivation", "study_planning"}


def _plain(value: Any) -> Any:
    if is_dataclass(value) and not isinstance(value, type):
        return {k: _plain(v) for k, v in asdict(value).items()}
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, dict):
        return {str(k): _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    return value


class MemoryService:
    def __init__(self, roadmaps: RoadmapService) -> None:
        self.roadmaps = roadmaps
        self.profile = roadmaps.profile
        self.assessment = roadmaps.assessment
        self.conn = roadmaps.conn
        self.store = MemoryStore(self.conn, self.profile._clock)  # noqa: SLF001

    # ================================================================== snapshot
    def snapshot(self, student_id: str) -> dict[MemoryCategory, list[MemoryRecord]]:
        return {
            MemoryCategory.ACADEMIC: self._academic(student_id),
            MemoryCategory.PERSONAL: self._personal(student_id),
            MemoryCategory.CAREER: self._career(student_id),
            MemoryCategory.CONVERSATION: self._conversation(student_id),
            MemoryCategory.ROADMAP: self._roadmap(student_id),
        }

    def _academic(self, sid: str) -> list[MemoryRecord]:
        st = self.profile.get_student(sid)
        out = [MemoryRecord(MemoryCategory.ACADEMIC, "programme", "Programme",
                            f"{st.programme}, {st.institute}; year {st.academic_year}, semester {st.current_semester}",
                            st.data_source.value, st.updated_at, f"student:{sid}")]
        for s in self.profile.list_subjects(sid):
            credits = (f"{s.official_credits:g} official credits" + (" (verified)" if s.official_credits_verified else ""))\
                if s.official_credits is not None else "no official credits in the catalogue"
            if s.student_reported_credits is not None:
                credits += f"; you reported {s.student_reported_credits:g} (flagged for verification)"
            grade = f"; grade {s.previous_grade} ({s.previous_grade_source.value if s.previous_grade_source else 'n/a'})" \
                if s.previous_grade else ""
            out.append(MemoryRecord(MemoryCategory.ACADEMIC, "course", f"{s.course_code} {s.subject_name}",
                                    f"{s.completion_status.value.replace('_', ' ')}, semester {s.semester}; {credits}{grade}",
                                    s.data_source.value, s.updated_at, f"enrolled_subjects:{s.id}", removable=True))
            for r in self.profile.get_assessment_history(s.id, include_inactive=False):
                earlier = [f"{h.obtained_marks:g}/{h.max_marks:g} recorded {h.recorded_at[:10]} ({h.status.value})"
                           for h in self.profile.get_assessment_history(s.id) if h.status.value != "active"
                           and h.assessment_type is r.assessment_type and h.id < r.id]
                label = f" {r.assessment_label}" if r.assessment_label else ""
                out.append(MemoryRecord(
                    MemoryCategory.ACADEMIC, "exam_result",
                    f"{s.course_code} {r.assessment_type.value.replace('_', '-')}{label}",
                    f"{r.obtained_marks:g}/{r.max_marks:g} ({r.percentage:g}%)" + (f" on {r.assessment_date}" if r.assessment_date else ""),
                    r.data_source.value, r.recorded_at, f"academic_results:{r.id}", removable=True,
                    history=tuple(earlier)))
        for sess in self.assessment.list_sessions(sid):
            if sess.status != "completed":
                continue
            for skill, res in self.assessment.get_session_result(sess.id).items():
                out.append(MemoryRecord(MemoryCategory.ACADEMIC, "skill_assessment", f"{skill.replace('_', ' ').title()} diagnostic",
                                        f"{res.correct}/{res.answered} correct, level {res.level_label}",
                                        "simulated" if sess.data_source == "simulated" else "diagnostic",
                                        sess.completed_at, f"diagnostic_sessions:{sess.id}"))
        for c in self.profile.list_challenges(sid):
            if c.category.value in ACADEMIC_CHALLENGES:
                out.append(MemoryRecord(MemoryCategory.ACADEMIC, "difficulty",
                                        f"Difficulty: {c.related_course_code or c.category.value.replace('_', ' ')}",
                                        f"{c.description} ({c.status.value})", c.data_source.value, c.updated_at,
                                        f"student_challenges:{c.id}", removable=True))
        return out

    def _hours_history(self, sid: str) -> list[str]:
        out = []
        for e in self.profile.get_change_log(sid):
            if e["entity"] == "student" and e["action"] == "update" and e["before"] and e["after"]:
                b, a = e["before"].get("weekly_study_hours"), e["after"].get("weekly_study_hours")
                if b != a:
                    old = f"{b:g} h" if b is not None else "not set"
                    new = f"{a:g} h" if a is not None else "not set"
                    out.append(f"{old}, changed to {new} on {e['changed_at'][:10]}")
        return out

    def _personal(self, sid: str) -> list[MemoryRecord]:
        st = self.profile.get_student(sid)
        out = [MemoryRecord(MemoryCategory.PERSONAL, "weekly_hours", "Available study time",
                            f"{st.weekly_study_hours:g} hours per week" if st.weekly_study_hours else "Not saved yet",
                            st.data_source.value, st.updated_at, f"student:{sid}:weekly_study_hours",
                            correctable=True, history=tuple(reversed(self._hours_history(sid))))]
        p = self.profile.get_learning_preferences(sid)
        if p:
            bits = []
            if p.preferred_formats:
                bits.append("learns with " + ", ".join(f.value.replace("_", " ") for f in p.preferred_formats))
            if p.session_length_minutes:
                bits.append(f"{p.session_length_minutes}-minute sessions")
            if p.preferred_study_times:
                bits.append("studies " + ", ".join(t.value.replace("_", " ") for t in p.preferred_study_times))
            if p.unavailable_days:
                bits.append("not available " + ", ".join(p.unavailable_days))
            out.append(MemoryRecord(MemoryCategory.PERSONAL, "preferences", "Learning preferences",
                                    "; ".join(bits) or "Saved without details", p.data_source.value, p.updated_at,
                                    f"learning_preferences:{sid}"))
        for item in self.store.items(sid, category=MemoryCategory.PERSONAL):
            history = tuple(f"“{h.content}” until {item.created_at[:10]}" for h in self.store.history_of(item.id))
            out.append(MemoryRecord(MemoryCategory.PERSONAL, item.kind.value, item.kind.label, item.content,
                                    item.data_source, item.created_at, f"memory_items:{item.id}", removable=True,
                                    correctable=True, history=history))
        for c in self.profile.list_challenges(sid):
            if c.category.value not in ACADEMIC_CHALLENGES:
                out.append(MemoryRecord(MemoryCategory.PERSONAL, "obstacle", f"Obstacle: {c.category.value.replace('_', ' ')}",
                                        f"{c.description} ({c.status.value})", c.data_source.value, c.updated_at,
                                        f"student_challenges:{c.id}", removable=True))
        return out

    def _career(self, sid: str) -> list[MemoryRecord]:
        out = []
        interests = self.profile.get_career_interests(sid)
        if interests:
            out.append(MemoryRecord(MemoryCategory.CAREER, "career_interests", "Career interests (priority order)",
                                    ", ".join(g.title for g in interests), interests[0].data_source.value,
                                    interests[0].updated_at, f"student_goals:interests"))
        for g in self.profile.list_goals(sid):
            out.append(MemoryRecord(MemoryCategory.CAREER, "goal", "Goal", f"{g.title} ({g.status.value})",
                                    g.data_source.value, g.updated_at, f"student_goals:{g.id}", removable=True))
        try:
            report = self.roadmaps.gaps.analyse(sid)
            develop = [g.skill_name for g in report.gaps if g.tier.value in ("high", "medium")]
            if develop:
                out.append(MemoryRecord(MemoryCategory.CAREER, "skills_to_develop", "Skills to develop",
                                        ", ".join(develop), "derived", None, "skill_gap:latest"))
        except Exception:  # noqa: BLE001 - a missing input should not hide the rest of memory
            pass
        for p in self.profile.list_projects(sid):
            out.append(MemoryRecord(MemoryCategory.CAREER, "project", f"Project: {p.title}",
                                    ("Skills: " + ", ".join(p.skills)) + " (self-declared, not verified)",
                                    p.data_source.value, p.created_at, f"student_projects:{p.id}", removable=True))
        for item in self.store.items(sid, category=MemoryCategory.CAREER):
            out.append(MemoryRecord(MemoryCategory.CAREER, item.kind.value, item.kind.label,
                                    item.content + " (self-declared, not verified)", item.data_source, item.created_at,
                                    f"memory_items:{item.id}", removable=True, correctable=True))
        return out

    def _conversation(self, sid: str) -> list[MemoryRecord]:
        out = []
        for s in self.store.summaries(sid):
            out.append(MemoryRecord(MemoryCategory.CONVERSATION, "summary", f"Conversation on {s.created_at[:10]}",
                                    s.summary, "conversation", s.created_at, f"conversation_summaries:{s.id}",
                                    removable=True))
        for r in self.conn.execute("SELECT * FROM buddy_actions WHERE student_id = ? ORDER BY id DESC LIMIT 15",
                                   (sid,)).fetchall():
            kind = "pending_task" if r["status"] == "pending" else "suggested_action"
            out.append(MemoryRecord(MemoryCategory.CONVERSATION, kind,
                                    "Waiting for your OK" if r["status"] == "pending" else f"Suggested ({r['status']})",
                                    r["summary"], "conversation", r["created_at"], f"buddy_actions:{r['id']}",
                                    removable=r["status"] == "pending"))
        count = self.conn.execute("SELECT COUNT(*) FROM buddy_messages WHERE student_id = ?", (sid,)).fetchone()[0]
        out.append(MemoryRecord(MemoryCategory.CONVERSATION, "messages", "Saved messages",
                                f"{count} message(s) across all sessions", "conversation", None, "buddy_messages:all",
                                removable=count > 0))
        return out

    def _roadmap(self, sid: str) -> list[MemoryRecord]:
        out = []
        roadmaps = self.roadmaps.list_roadmaps(sid)
        active = self.roadmaps.get_active(sid)
        current = active or (roadmaps[-1] if roadmaps else None)
        if current is None:
            return [MemoryRecord(MemoryCategory.ROADMAP, "none", "Roadmap", "No roadmap generated yet.", "derived",
                                 None, "roadmaps:none")]
        out.append(MemoryRecord(MemoryCategory.ROADMAP, "current_roadmap",
                                f"Current roadmap {current.roadmap_code}" + ("" if active else " (not published)"),
                                f"Week of {current.week_start}; {current.weekly_minutes_scheduled} of "
                                f"{current.weekly_minutes_available} min; validation {current.validation.get('verdict')}",
                                "derived", current.created_at, f"roadmaps:{current.id}"))
        statuses = self.store.task_statuses(current.id)
        for t in current.content["tasks"]:
            st = statuses.get(t["id"])
            out.append(MemoryRecord(MemoryCategory.ROADMAP, "roadmap_task", f"{t['id']} {t['subject_or_skill']}: {t['topic']}",
                                    (f"{st['status']} ({st['recorded_at'][:10]})" if st else "not recorded yet")
                                    + f"; {t['estimated_minutes']} min", "self_declared" if st else "derived",
                                    st["recorded_at"] if st else None, f"roadmap_task:{current.id}:{t['id']}",
                                    correctable=True))
        for reason in self.store.change_reasons(current.id):
            out.append(MemoryRecord(MemoryCategory.ROADMAP, "change_reason", "Why this roadmap changed", reason,
                                    "conversation", None, f"roadmaps:{current.id}:reason"))
        previous = [r for r in roadmaps if r.id != current.id]
        if previous:
            diff = self.version_diff(previous[-1].content, current.content)
            if diff:
                out.append(MemoryRecord(MemoryCategory.ROADMAP, "version_diff",
                                        f"Changes since {previous[-1].roadmap_code}", diff, "derived", None,
                                        f"roadmaps:{current.id}:diff"))
        for r in reversed(previous):
            out.append(MemoryRecord(MemoryCategory.ROADMAP, "previous_roadmap", f"Previous roadmap {r.roadmap_code}",
                                    f"{r.status.value}; week of {r.week_start}; created {r.created_at[:10]}",
                                    "derived", r.created_at, f"roadmaps:{r.id}"))
        return out

    @staticmethod
    def version_diff(old: dict, new: dict) -> str:
        before = {t["topic"] for t in old.get("tasks", [])}
        after = {t["topic"] for t in new.get("tasks", [])}
        added, removed = sorted(after - before), sorted(before - after)
        parts = []
        if added:
            parts.append("added " + ", ".join(added[:5]))
        if removed:
            parts.append("removed " + ", ".join(removed[:5]))
        return "; ".join(parts)

    # ================================================================== retrieval
    def retrieve(self, student_id: str, intents: Iterable[str], session_id: int | None = None) -> MemoryContext:
        """Only the memory relevant to these intents, split into stored / previous-session / current-session."""
        intents = set(intents)
        facts: dict[str, Any] = {}
        items = self.store.items(student_id)
        style = next((i.content for i in items if i.kind is MemoryKind.EXPLANATION_STYLE), None)
        if style:
            facts["explanation_style"] = style
        if intents & (PERSONAL_INTENTS | ACADEMIC_INTENTS):
            habits = [i.content for i in items if i.kind is MemoryKind.STUDY_HABIT]
            if habits:
                facts["study_habits"] = habits[:3]
            obstacles = [c.description for c in self.profile.list_challenges(student_id, include_resolved=False)
                         if c.category.value not in ACADEMIC_CHALLENGES][:3]
            if obstacles:
                facts["reported_obstacles"] = obstacles
        if intents & (ACADEMIC_INTENTS | PERSONAL_INTENTS):
            progress = self.roadmap_progress(student_id)
            if progress:
                facts["roadmap_progress"] = progress
        if intents & (CAREER_INTENTS | {"resume_projects"}):
            facts["achievements_and_resume (self-declared, not verified)"] = [
                f"{i.kind.label}: {i.content}" for i in items if i.kind in (MemoryKind.ACHIEVEMENT, MemoryKind.RESUME_ITEM,
                                                                           MemoryKind.CAREER_MILESTONE)][:6]
            facts["projects (self-declared, not verified)"] = [
                {"title": p.title, "skills": list(p.skills)} for p in self.profile.list_projects(student_id)][:5]
        notes = [i.content for i in items if i.kind is MemoryKind.NOTE]
        if notes:
            facts["notes_you_asked_me_to_remember"] = notes[:3]
        summaries = tuple(s for s in self.store.summaries(student_id, 3) if s.session_id != session_id)[:2]
        current: tuple[dict, ...] = ()
        if session_id is not None:
            rows = self.conn.execute("SELECT role, content FROM buddy_messages WHERE session_id = ? ORDER BY id DESC "
                                     "LIMIT 6", (session_id,)).fetchall()
            current = tuple({"role": r["role"], "content": r["content"]} for r in reversed(rows))
        pending = tuple(r["summary"] for r in self.conn.execute(
            "SELECT summary FROM buddy_actions WHERE student_id = ? AND status = 'pending' ORDER BY id",
            (student_id,)).fetchall())
        return MemoryContext(facts, summaries, current, pending)

    def roadmap_progress(self, student_id: str) -> dict | None:
        rm = self.roadmaps.get_active(student_id)
        if rm is None:
            return None
        statuses = self.store.task_statuses(rm.id)
        tasks = rm.content["tasks"]
        done = [t["id"] for t in tasks if statuses.get(t["id"], {}).get("status") == "done"]
        missed = [t["id"] for t in tasks if statuses.get(t["id"], {}).get("status") == "missed"]
        upcoming = next((t for t in tasks if t["id"] not in done + missed), None)
        return {"roadmap": rm.roadmap_code, "week_start": rm.week_start, "tasks_total": len(tasks),
                "done": done, "missed": missed,
                "next_task": f"{upcoming['id']} {upcoming['subject_or_skill']}: {upcoming['topic']}" if upcoming else None}

    # ================================================================== controls
    def remove(self, student_id: str, ref: str) -> str:
        """Remove one memory by its reference. Exam results are withdrawn (kept as history), never destroyed."""
        table, _, rest = ref.partition(":")
        key = rest.split(":")[0]
        if table == "memory_items":
            item = self.store.get(int(key))
            if item.student_id != student_id:
                raise PermissionError("That memory belongs to another student.")
            contents = [item.content, *(h.content for h in self.store.history_of(item.id))]
            self.store.forget(item.id)
            # Also redact the suggestion that created it, so the text does not linger in the action log.
            with self.conn:
                for r in self.conn.execute("SELECT id, params_json FROM buddy_actions WHERE student_id = ? "
                                           "AND action_type = 'remember'", (student_id,)).fetchall():
                    if json.loads(r["params_json"]).get("content") in contents:
                        self.conn.execute("UPDATE buddy_actions SET summary = 'Saved a memory (later removed by you)', "
                                          "params_json = '{}', result = NULL WHERE id = ?", (r["id"],))
            return ("Forgotten. The chat message where you mentioned it stays until you clear your conversation "
                    "history.")
        if table == "academic_results":
            self.profile.withdraw_assessment_result(int(key), confirmed=True)
            return "Result withdrawn from your record (kept in history as evidence, no longer used)."
        if table == "student_challenges":
            self.profile.remove_challenge(int(key))
            return "Removed."
        if table == "student_projects":
            self.profile.remove_project(int(key))
            return "Removed."
        if table == "student_goals":
            self.profile.update_goal(int(key), {"status": "dropped"})
            return "Goal marked as dropped."
        if table == "enrolled_subjects":
            self.profile.remove_subject(int(key), confirmed=True)
            return "Subject removed (a snapshot is kept in your change log)."
        if table == "conversation_summaries":
            self.store.delete_summary(int(key))
            return "Summary deleted."
        if table == "buddy_actions":
            with self.conn:
                self.conn.execute("UPDATE buddy_actions SET status = 'cancelled', result = 'Removed by student' "
                                  "WHERE id = ? AND student_id = ? AND status = 'pending'", (int(key), student_id))
            return "Cancelled."
        if table == "buddy_messages":
            self.store.clear_conversations(student_id)
            return "Conversation history cleared."
        raise ValueError(f"'{ref}' cannot be removed here.")

    def export(self, student_id: str) -> dict:
        """Complete export of the student's records (for review, correction or portability)."""
        data = self.profile.export_student_data(student_id)
        data["memory_items"] = [_plain(i) for i in self.store.items(student_id, include_history=True)]
        data["conversation_summaries"] = [_plain(s) for s in self.store.summaries(student_id, 1000)]
        data["conversation_messages"] = [
            {"role": r["role"], "content": r["content"], "session_id": r["session_id"], "created_at": r["created_at"]}
            for r in self.conn.execute("SELECT * FROM buddy_messages WHERE student_id = ? ORDER BY id", (student_id,))]
        data["suggested_actions"] = [dict(r) for r in self.conn.execute(
            "SELECT action_type, summary, origin, status, result, created_at, resolved_at FROM buddy_actions "
            "WHERE student_id = ? ORDER BY id", (student_id,))]
        data["roadmaps"] = [{"code": r.roadmap_code, "status": r.status.value, "week_start": r.week_start,
                             "created_at": r.created_at, "validation": r.validation.get("verdict"),
                             "task_status": self.store.task_statuses(r.id), "change_reasons": self.store.change_reasons(r.id),
                             "tasks": r.content["tasks"]} for r in self.roadmaps.list_roadmaps(student_id)]
        data["skill_evidence"] = [_plain(e) for e in self.assessment.list_evidence(student_id)]
        data["diagnostic_sessions"] = [_plain(s) for s in self.assessment.list_sessions(student_id)]
        data["export_note"] = ("Complete LearnMate record. Passwords, API keys and similar secrets are never stored, "
                               "so they cannot appear here.")
        json.dumps(data, default=str)  # guarantees the export is serialisable
        return data
