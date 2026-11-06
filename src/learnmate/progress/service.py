"""Progress, Mastery and Adaptation Engine (Module 9) - supporting extension.

LearnMate's Adobe mini-PS specialisation is Personalisation. This module keeps a student's
personalised plan current as new evidence arrives. It does not claim to implement the full
Adaptation track.

All logic is deterministic Python. Nothing here calls an LLM.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import sqlite3
from collections import defaultdict

from learnmate.memory import MemoryStore
from learnmate.profile import ChangePreview, ConfirmationRequiredError
from learnmate.profile.models import CompletionStatus, DataSource
from learnmate.roadmap import RoadmapBlockedError, RoadmapError, RoadmapService, build_roadmap, score_subjects
from learnmate.roadmap.planner import mastered_topics

from .adaptation import diff_tasks, explain, find_outdated
from .history import build_history, improvements
from .mastery import MASTERY_AT, decide_mastery
from .models import (
    ADAPTIVE_EVENTS,
    AdaptationEvent,
    AdaptationProposal,
    EventType,
    EvidenceEntry,
    MasteryDecision,
    MasteryInput,
    MasteryRecord,
    MasteryStatus,
)

WEAK_RESULT_PCT = 50.0
SCOPE_NOTE = ("Progress tracking and plan adaptation are a supporting extension of LearnMate's Personalisation "
              "track, not a full implementation of the Adaptation track.")
COMPLETION_NOTE = ("Course completion is shown separately. Mastery comes only from graded results and diagnostics, "
                   "never from finishing a course, watching a video or a self-rating.")


class ProgressError(ValueError):
    pass


def _fp(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()[:16]


class ProgressService:
    def __init__(self, conn: sqlite3.Connection, roadmaps: RoadmapService | None = None) -> None:
        self.conn = conn
        self.roadmaps = roadmaps or RoadmapService(conn)
        self.gaps = self.roadmaps.gaps
        self.assessment = self.roadmaps.assessment
        self.profile = self.roadmaps.profile
        self.kb = self.roadmaps.kb
        self.memory = MemoryStore(conn, self.profile._now)  # noqa: SLF001

    # ================================================================== evidence history
    def _raw_results(self, student_id: str) -> list[dict]:
        rows = self.conn.execute(
            "SELECT r.*, s.course_code FROM academic_results r JOIN enrolled_subjects s ON s.id = r.enrolled_subject_id "
            "WHERE s.student_id = ? ORDER BY r.id", (student_id,)).fetchall()
        raw = []
        for r in rows:
            course = self.kb.get_course_by_code(r["course_code"])
            pct = r["obtained_marks"] / r["max_marks"] * 100
            for idx, skill in enumerate(course.skills_covered if course else ()):
                raw.append({
                    "skill_id": skill, "date": r["assessment_date"] or r["recorded_at"][:10],
                    "assessment_type": f"exam:{r['assessment_type']}",
                    "family": f"{r['course_code']} {r['assessment_type']}", "score": pct,
                    "source": r["data_source"] + ("" if idx == 0 else " (secondary skill of the course)"),
                    "ref": f"academic_results:{r['id']}", "status": r["status"],
                })
        return raw

    def evidence_history(self, student_id: str, skill: str | None = None) -> list[EvidenceEntry]:
        """Every objective result per skill, oldest first, with previous score, attempt and change.

        Exam results come straight from the append-only results table (corrected and withdrawn
        results are kept and marked). Diagnostics and final grades come from assessment evidence.
        """
        self.profile.get_student(student_id)
        self.assessment.sync_graded_evidence(student_id)
        raw = self._raw_results(student_id)
        for e in self.assessment.list_evidence(student_id):
            if e.evidence_type.value == "diagnostic":
                raw.append({"skill_id": e.skill_id, "date": e.evidence_date, "assessment_type": "diagnostic",
                            "family": "diagnostic", "score": e.score or 0.0, "source": e.verification_status.value,
                            "ref": e.assessment_id.replace("diag:", "diagnostic_sessions:"), "status": "active"})
            elif e.assessment_id.startswith("grade:") and e.granularity.value == "course":
                raw.append({"skill_id": e.skill_id, "date": e.evidence_date, "assessment_type": "final_grade",
                            "family": e.source, "score": e.score or 0.0, "source": e.verification_status.value,
                            "ref": e.assessment_id.replace("grade:", "enrolled_subjects:"), "status": "active"})
        hist = build_history(raw)
        if skill:
            sid = self.kb.resolve_skill_id(skill) or skill
            hist = [h for h in hist if h.skill_id == sid]
        return hist

    # ================================================================== mastery
    def _completed_courses(self, student_id: str) -> dict[str, list[str]]:
        out: dict[str, list[str]] = defaultdict(list)
        for s in self.profile.list_subjects(student_id):
            if s.completion_status is CompletionStatus.COMPLETED:
                course = self.kb.get_course_by_code(s.course_code)
                for skill in course.skills_covered if course else ():
                    out[skill].append(s.course_code)
        return out

    def compute_mastery(self, student_id: str) -> list[MasteryDecision]:
        """Current mastery per skill (pure computation over saved evidence; writes nothing but evidence sync)."""
        student = self.profile.get_student(student_id)
        report = self.assessment.generate_report(student_id)
        evidence = self.assessment.list_evidence(student_id)
        level: dict[str, tuple] = {}
        high: dict[str, int] = defaultdict(int)
        for e in evidence:
            if e.evidence_type.value == "diagnostic":
                key = (e.evidence_date or "", int(e.assessment_id.split(":")[1]))
                if e.skill_id not in level or key > level[e.skill_id][0]:
                    level[e.skill_id] = (key, int(e.details.get("highest_level_passed", 0)))
            elif e.evidence_type.value == "graded" and e.granularity.value == "course" and (e.score or 0) >= MASTERY_AT:
                high[e.skill_id] += 1
        completed = self._completed_courses(student_id)
        simulated = student.data_source is DataSource.SIMULATED
        return [decide_mastery(MasteryInput(
            skill_id=s.skill_id, skill_name=s.skill_name, score=s.score, reliability=s.reliability.value,
            graded_count=s.graded_count, diagnostic_count=s.diagnostic_count,
            diagnostic_level_passed=level.get(s.skill_id, (None, 0))[1], high_graded_results=high[s.skill_id],
            completed_courses=tuple(sorted(completed.get(s.skill_id, []))), simulated=simulated,
        )) for s in report.skills]

    def _latest_mastery_row(self, student_id: str, skill_id: str):
        return self.conn.execute("SELECT * FROM skill_mastery_history WHERE student_id = ? AND skill_id = ? "
                                 "ORDER BY id DESC LIMIT 1", (student_id, skill_id)).fetchone()

    def refresh_mastery(self, student_id: str, trigger: str = "refresh") -> list[MasteryDecision]:
        """Recompute mastery and append a history row for every skill whose status, score or reliability changed."""
        decisions = self.compute_mastery(student_id)
        now = self.profile._now()  # noqa: SLF001
        with self.conn:
            for d in decisions:
                last = self._latest_mastery_row(student_id, d.skill_id)
                if last is None and d.status is MasteryStatus.NOT_ASSESSED:
                    continue
                if last is not None and last["status"] == d.status.value and last["score"] == d.score \
                        and last["reliability"] == d.reliability:
                    continue
                self.conn.execute(
                    "INSERT INTO skill_mastery_history (student_id, skill_id, status, score, reliability, evidence_json, "
                    "reason, trigger, recorded_at) VALUES (?,?,?,?,?,?,?,?,?)",
                    (student_id, d.skill_id, d.status.value, d.score, d.reliability, json.dumps(d.evidence),
                     d.reason, trigger, now))
        return decisions

    def mastery_history(self, student_id: str, skill: str | None = None) -> list[MasteryRecord]:
        sql, params = "SELECT * FROM skill_mastery_history WHERE student_id = ?", [student_id]
        if skill:
            sql += " AND skill_id = ?"
            params.append(self.kb.resolve_skill_id(skill) or skill)
        rows = self.conn.execute(sql + " ORDER BY id", params).fetchall()
        return [MasteryRecord(r["id"], r["skill_id"], MasteryStatus(r["status"]), r["score"], r["reliability"],
                              r["reason"], r["trigger"], r["recorded_at"], json.loads(r["evidence_json"])) for r in rows]

    # ================================================================== events
    def _candidate_events(self, student_id: str) -> list[tuple[EventType, str, dict]]:
        c: list[tuple[EventType, str, dict]] = []
        for r in self.conn.execute(
                "SELECT r.*, s.course_code FROM academic_results r JOIN enrolled_subjects s ON s.id = r.enrolled_subject_id "
                "WHERE s.student_id = ? AND r.status = 'active' ORDER BY r.id", (student_id,)).fetchall():
            pct = round(r["obtained_marks"] / r["max_marks"] * 100, 2)
            if pct < WEAK_RESULT_PCT:
                c.append((EventType.WEAK_EXAM_RESULT, f"academic_results:{r['id']}",
                          {"course_code": r["course_code"], "assessment_type": r["assessment_type"], "percentage": pct,
                           "occurred_at": r["recorded_at"],
                           "summary": f"{r['course_code']} {r['assessment_type'].replace('_', '-')}: {pct:g}%"}))
        for e in improvements(self.evidence_history(student_id)):
            if e.source.endswith("(secondary skill of the course)"):
                continue
            c.append((EventType.IMPROVED_SCORE, f"{e.ref}:{e.skill_id}",
                      {"skill_id": e.skill_id, "family": e.family, "previous": e.previous_score, "score": e.score,
                       "occurred_at": self._occurred(e.ref, e.date),
                       "summary": f"{e.family}: {e.previous_score:g}% -> {e.score:g}%"}))
        report = self.assessment.generate_report(student_id)
        for t in report.weak_topics:
            c.append((EventType.REPEATEDLY_INCORRECT, f"topic:{t.source}:{t.topic}:{t.weak_in_assessments}",
                      {"topic": t.topic, "source": t.source, "weak_in": t.weak_in_assessments,
                       "percentage": t.percentage, "occurred_at": None,
                       "summary": f"{t.topic}: below 50% in {t.weak_in_assessments} assessments"}))
        latest: dict[tuple[int, str], sqlite3.Row] = {}
        for r in self.conn.execute(
                "SELECT ts.* FROM roadmap_task_status ts JOIN roadmaps rm ON rm.id = ts.roadmap_id "
                "WHERE rm.student_id = ? ORDER BY ts.id", (student_id,)).fetchall():
            latest[(r["roadmap_id"], r["task_id"])] = r
        for (rid, tid), r in sorted(latest.items()):
            if r["status"] in ("missed", "done"):
                et = EventType.MISSED_TASKS if r["status"] == "missed" else EventType.TASK_COMPLETED
                c.append((et, f"task:{rid}:{tid}", {"roadmap_id": rid, "task_id": tid, "occurred_at": r["recorded_at"],
                                                    "summary": f"{tid} {r['status']}"}))
        for row in self.conn.execute("SELECT * FROM change_log WHERE student_id = ? ORDER BY id", (student_id,)).fetchall():
            before = json.loads(row["before_json"]) if row["before_json"] else None
            after = json.loads(row["after_json"]) if row["after_json"] else None
            if row["entity"] == "career_interests" and before:
                c.append((EventType.CAREER_GOAL_CHANGED, f"change_log:{row['id']}",
                          {"occurred_at": row["changed_at"], "summary": "Career interests updated"}))
            if row["entity"] == "student" and row["action"] == "update" and isinstance(before, dict) \
                    and isinstance(after, dict) and "weekly_study_hours" in after \
                    and before.get("weekly_study_hours") is not None \
                    and before.get("weekly_study_hours") != after.get("weekly_study_hours"):
                c.append((EventType.AVAILABILITY_CHANGED, f"change_log:{row['id']}",
                          {"before": before["weekly_study_hours"], "after": after["weekly_study_hours"],
                           "occurred_at": row["changed_at"],
                           "summary": f"Weekly hours {before['weekly_study_hours']:g} -> {after['weekly_study_hours']:g}"}))
        for r in self.conn.execute(
                "SELECT * FROM buddy_actions WHERE student_id = ? AND status = 'cancelled' AND action_type IN "
                "('regenerate_roadmap','publish_roadmap') ORDER BY id", (student_id,)).fetchall():
            c.append((EventType.RECOMMENDATION_REJECTED, f"buddy_actions:{r['id']}",
                      {"occurred_at": r["resolved_at"], "summary": f"Declined: {r['summary']}"}))
        for p in self.profile.list_projects(student_id):
            if p.completed_on:
                c.append((EventType.PROJECT_COMPLETED, f"student_projects:{p.id}",
                          {"title": p.title, "skills": list(p.skills), "occurred_at": p.created_at,
                           "summary": f"Project: {p.title} (self-declared; not counted as mastery)"}))
        for s in self.assessment.list_sessions(student_id):
            if s.status == "completed":
                c.append((EventType.NEW_DIAGNOSTIC, f"diagnostic_sessions:{s.id}",
                          {"skill_id": s.target_skill_id, "occurred_at": s.completed_at,
                           "summary": f"Diagnostic completed: {s.target_skill_id}"}))
        return c

    def _occurred(self, ref: str, date: str) -> str:
        table, _, key = ref.partition(":")
        if table == "academic_results":
            row = self.conn.execute("SELECT recorded_at FROM academic_results WHERE id = ?", (int(key),)).fetchone()
            if row:
                return row["recorded_at"]
        if table == "diagnostic_sessions":
            row = self.conn.execute("SELECT completed_at FROM diagnostic_sessions WHERE id = ?", (int(key),)).fetchone()
            if row and row["completed_at"]:
                return row["completed_at"]
        return date

    def detect_events(self, student_id: str) -> list[AdaptationEvent]:
        """Record new events (idempotent: each source record yields at most one event per type).

        Events that happened before the active roadmap was built are already reflected in it and are
        recorded as 'addressed'. Returns the events added by this call.
        """
        active = self.roadmaps.get_active(student_id)
        now = self.profile._now()  # noqa: SLF001
        added = []
        with self.conn:
            for et, ref, details in self._candidate_events(student_id):
                occurred = details.get("occurred_at")
                reflected = bool(active and occurred and occurred <= active.created_at)
                if et is EventType.REPEATEDLY_INCORRECT and active:
                    weak = set(active.content.get("evidence_summary", {}).get("weak_topics", []))
                    reflected = details["topic"] in weak
                status = "addressed" if reflected or et not in ADAPTIVE_EVENTS else "new"
                cur = self.conn.execute(
                    "INSERT OR IGNORE INTO adaptation_events (student_id, event_type, source_ref, details_json, status, "
                    "detected_at) VALUES (?,?,?,?,?,?)", (student_id, et.value, ref, json.dumps(details), status, now))
                if cur.rowcount:
                    added.append(cur.lastrowid)
        return [e for e in self.list_events(student_id) if e.id in added]

    def list_events(self, student_id: str, status: str | None = None) -> list[AdaptationEvent]:
        sql, params = "SELECT * FROM adaptation_events WHERE student_id = ?", [student_id]
        if status:
            sql += " AND status = ?"
            params.append(status)
        return [AdaptationEvent(r["id"], EventType(r["event_type"]), r["source_ref"], json.loads(r["details_json"]),
                                r["status"], r["detected_at"], r["proposal_id"])
                for r in self.conn.execute(sql + " ORDER BY id", params).fetchall()]

    # ================================================================== adaptation pipeline
    def check_for_adaptation(self, student_id: str) -> dict:
        """Run the 8-step pipeline. Never changes the active plan; at most stores a proposal to confirm."""
        steps: list[str] = []
        # 1. update profile-derived evidence
        decisions = self.refresh_mastery(student_id, trigger="adaptation_check")
        new_events = self.detect_events(student_id)
        open_events = [e for e in self.list_events(student_id, "new")]
        steps.append(f"1. Profile evidence refreshed: {len(new_events)} new event(s), {len(open_events)} not yet "
                     "reflected in your plan.")
        active = self.roadmaps.get_active(student_id)
        if active is None:
            return {"status": "no_active_roadmap", "steps": steps, "proposal": None,
                    "message": "You have no active roadmap yet, so there is nothing to adapt. Generate one first."}
        try:
            inputs = self.roadmaps.build_inputs(student_id, active.week_start)
        except RoadmapBlockedError as exc:
            return {"status": "blocked", "steps": steps, "proposal": None, "message": str(exc)}
        # 2. skill gaps
        gap = self.gaps.analyse(student_id)
        hp_before = list(active.content.get("evidence_summary", {}).get("high_priority_skills", []))
        hp_after = list(gap.high_priority)
        steps.append(f"2. Skill gaps recalculated (fingerprint {gap.input_fingerprint[:12]}): high priority "
                     f"{', '.join(hp_after) or 'none'}.")
        # 3. subject priorities
        focus = score_subjects(inputs)
        new_order = [f.course_code for f in focus]
        old_order = [f["course_code"] for f in sorted(active.content.get("focus", []), key=lambda f: f.get("rank", 0))]
        steps.append("3. Subject priorities recalculated: " + (" > ".join(new_order) or "no current subjects") + ".")
        # 4. outdated recommendations
        statuses = {k: v["status"] for k, v in self.memory.task_statuses(active.id).items()}
        gap_strong = {g.skill_id for g in gap.gaps if g.status.value == "strong"}
        finished = {s.course_code for s in self.profile.list_subjects(student_id)
                    if s.completion_status not in (CompletionStatus.IN_PROGRESS, CompletionStatus.FAILED_BACKLOG)}
        content = {**active.content, "student_id": student_id, "week_start": active.week_start}
        recheck = self.roadmaps.rule_validator.report_for(content, student_id)
        outdated = find_outdated(
            active_tasks=active.content["tasks"], active_available_minutes=active.weekly_minutes_available,
            active_focus_order=old_order,
            active_career_goals=list(active.content.get("evidence_summary", {}).get("career_goals", [])),
            task_status=statuses, mastered_topics=mastered_topics(inputs), strong_skills=gap_strong,
            finished_courses=finished, new_available_minutes=int(round(inputs.weekly_hours * 60)),
            new_focus_order=new_order, new_career_goals=[g["label"] for g in gap.goals],
            rule_verdict=recheck.verdict.value,
            rule_reasons=[f"{p.target}: {p.reason}" for p in recheck.problems if p.verdict.value == "INVALID"],
        )
        steps.append(f"4. Checked {len(active.content['tasks'])} tasks in {active.roadmap_code}: "
                     f"{len(outdated)} item(s) out of date.")
        # 5. proposed modifications
        draft = build_roadmap(inputs, self.roadmaps.catalogue)
        draft_tasks = json.loads(json.dumps([t for t in _tasks_json(draft)]))
        diff = diff_tasks([t for t in active.content["tasks"] if statuses.get(t["id"]) != "done"], draft_tasks)
        steps.append(f"5. Proposed version: +{len(diff['added'])} / -{len(diff['removed'])} tasks, "
                     f"{diff['minutes_before']} -> {diff['minutes_after']} min.")
        if not outdated:
            with self.conn:
                for e in open_events:
                    self.conn.execute("UPDATE adaptation_events SET status = 'addressed' WHERE id = ?", (e.id,))
            steps.append("6. Nothing in your active plan is out of date.")
            return {"status": "current", "steps": steps, "proposal": None,
                    "message": f"{active.roadmap_code} is still current; no changes needed."}
        recalculation = {"skill_gap_fingerprint": gap.input_fingerprint, "high_priority_before": hp_before,
                         "high_priority_after": hp_after, "subject_order_before": old_order,
                         "subject_order_after": new_order,
                         "mastery": {d.skill_id: d.status.value for d in decisions if d.status is not MasteryStatus.NOT_ASSESSED}}
        outdated_d = [o.__dict__ for o in outdated]
        change_fp = _fp({"outdated": [(o.kind, o.task_id) for o in outdated], "diff": diff})
        declined = self.conn.execute(
            "SELECT * FROM adaptation_proposals WHERE student_id = ? AND based_on_roadmap_id = ? AND status = 'declined' "
            "ORDER BY id DESC", (student_id, active.id)).fetchall()
        for d in declined:
            if json.loads(d["recalculation_json"]).get("change_fingerprint") == change_fp:
                steps.append("6. You declined this same change before; it is not proposed again unless something "
                             "else changes.")
                return {"status": "declined_before", "steps": steps, "proposal": self.get_proposal(d["id"]),
                        "message": "You already declined these changes, so your current plan stays as it is."}
        recalculation["change_fingerprint"] = change_fp
        events_d = [{"id": e.id, "event_type": e.event_type.value, "summary": e.details.get("summary", ""),
                     "source_ref": e.source_ref} for e in open_events]
        text = explain(events_d, outdated, diff, recalculation)
        steps.append("6. Explanation written from the recalculated data.")
        steps.append(f"7. {active.roadmap_code} stays active and every earlier version is kept.")
        steps.append("8. Waiting for your confirmation before replacing the active plan.")
        now = self.profile._now()  # noqa: SLF001
        existing = self.open_proposal(student_id)
        if existing and existing.recalculation.get("change_fingerprint") == change_fp:
            return {"status": "proposed", "steps": steps, "proposal": existing, "message": existing.explanation}
        with self.conn:
            self.conn.execute("UPDATE adaptation_proposals SET status = 'superseded', resolved_at = ? "
                              "WHERE student_id = ? AND status = 'proposed'", (now, student_id))
            cur = self.conn.execute(
                "INSERT INTO adaptation_proposals (student_id, based_on_roadmap_id, status, events_json, outdated_json, "
                "diff_json, recalculation_json, explanation, created_at) VALUES (?,?,'proposed',?,?,?,?,?,?)",
                (student_id, active.id, json.dumps(events_d), json.dumps(outdated_d), json.dumps(diff),
                 json.dumps(recalculation), text, now))
            pid = cur.lastrowid
            for e in open_events:
                self.conn.execute("UPDATE adaptation_events SET proposal_id = ? WHERE id = ?", (pid, e.id))
            self.profile._log(student_id, "adaptation_proposal", pid, "propose", None,  # noqa: SLF001
                              {"based_on": active.roadmap_code, "outdated": len(outdated)})
        return {"status": "proposed", "steps": steps, "proposal": self.get_proposal(pid), "message": text}

    def _proposal(self, r: sqlite3.Row) -> AdaptationProposal:
        return AdaptationProposal(r["id"], r["status"], r["based_on_roadmap_id"], tuple(json.loads(r["events_json"])),
                                  tuple(json.loads(r["outdated_json"])), json.loads(r["diff_json"]),
                                  json.loads(r["recalculation_json"]), r["explanation"], r["resulting_roadmap_id"],
                                  r["created_at"], r["resolved_at"])

    def get_proposal(self, proposal_id: int) -> AdaptationProposal:
        r = self.conn.execute("SELECT * FROM adaptation_proposals WHERE id = ?", (proposal_id,)).fetchone()
        if r is None:
            raise ProgressError(f"No adaptation proposal {proposal_id}.")
        return self._proposal(r)

    def open_proposal(self, student_id: str) -> AdaptationProposal | None:
        r = self.conn.execute("SELECT * FROM adaptation_proposals WHERE student_id = ? AND status = 'proposed' "
                              "ORDER BY id DESC LIMIT 1", (student_id,)).fetchone()
        return self._proposal(r) if r else None

    def list_proposals(self, student_id: str) -> list[AdaptationProposal]:
        return [self._proposal(r) for r in self.conn.execute(
            "SELECT * FROM adaptation_proposals WHERE student_id = ? ORDER BY id", (student_id,)).fetchall()]

    def _student_of(self, proposal: AdaptationProposal) -> str:
        return self.conn.execute("SELECT student_id FROM adaptation_proposals WHERE id = ?",
                                 (proposal.id,)).fetchone()["student_id"]

    def accept_proposal(self, proposal_id: int, *, confirmed: bool = False):
        """Build the new version and make it active. Requires confirmation; the old version is kept."""
        p = self.get_proposal(proposal_id)
        if p.status != "proposed":
            raise ProgressError(f"This proposal is already {p.status}.")
        student_id = self._student_of(p)
        active = self.roadmaps.get_active(student_id)
        if active is None or active.id != p.based_on_roadmap_id:
            raise ProgressError("Your active roadmap changed since this proposal was made. Run the check again.")
        if not confirmed:
            raise ConfirmationRequiredError(ChangePreview(
                "replace", "active_roadmap", student_id, {"roadmap": active.roadmap_code},
                {"proposal": proposal_id, "added": p.diff.get("added", []), "removed": p.diff.get("removed", [])},
                ["roadmap"]))
        rm = self.roadmaps.generate(student_id, active.week_start)
        if rm.status.value != "validated":
            raise RoadmapError(f"The new version {rm.roadmap_code} did not pass validation, so your current plan stays "
                               "active.")
        self.roadmaps.publish(rm.id, confirmed=True)
        reason = "Adapted after: " + "; ".join(e["summary"] for e in p.events[:4] if e.get("summary")) \
            if p.events else "Adapted after a progress check."
        self.memory.add_change_reason(rm.id, reason, active.id)
        now = self.profile._now()  # noqa: SLF001
        with self.conn:
            self.conn.execute("UPDATE adaptation_proposals SET status = 'accepted', resulting_roadmap_id = ?, "
                              "resolved_at = ? WHERE id = ?", (rm.id, now, proposal_id))
            self.conn.execute("UPDATE adaptation_events SET status = 'addressed' WHERE proposal_id = ?", (proposal_id,))
            self.profile._log(student_id, "adaptation_proposal", proposal_id, "accept",  # noqa: SLF001
                              {"roadmap": active.roadmap_code}, {"roadmap": rm.roadmap_code})
        return self.roadmaps.get(rm.id)

    def decline_proposal(self, proposal_id: int, reason: str | None = None) -> AdaptationProposal:
        p = self.get_proposal(proposal_id)
        if p.status != "proposed":
            raise ProgressError(f"This proposal is already {p.status}.")
        student_id = self._student_of(p)
        now = self.profile._now()  # noqa: SLF001
        with self.conn:
            self.conn.execute("UPDATE adaptation_proposals SET status = 'declined', resolved_at = ? WHERE id = ?",
                              (now, proposal_id))
            self.conn.execute("UPDATE adaptation_events SET status = 'dismissed' WHERE proposal_id = ?", (proposal_id,))
            self.conn.execute(
                "INSERT OR IGNORE INTO adaptation_events (student_id, event_type, source_ref, details_json, status, "
                "detected_at, proposal_id) VALUES (?,?,?,?,'addressed',?,?)",
                (student_id, EventType.RECOMMENDATION_REJECTED.value, f"adaptation_proposals:{proposal_id}",
                 json.dumps({"occurred_at": now, "summary": "Declined a suggested plan update"
                             + (f": {reason[:120]}" if reason else "")}), now, proposal_id))
            self.profile._log(student_id, "adaptation_proposal", proposal_id, "decline", None,  # noqa: SLF001
                              {"reason": (reason or "")[:120]})
        return self.get_proposal(proposal_id)

    # ================================================================== dashboard
    def dashboard(self, student_id: str, weeks: int = 6) -> dict:
        """Data for the progress dashboard. Course completion and mastery are kept apart."""
        student = self.profile.get_student(student_id)
        today = dt.date.fromisoformat(self.profile._today())  # noqa: SLF001
        decisions = self.refresh_mastery(student_id, trigger="dashboard")
        history = self.mastery_history(student_id)
        prev_status: dict[str, str] = {}
        by_skill: dict[str, list[MasteryRecord]] = defaultdict(list)
        for h in history:
            by_skill[h.skill_id].append(h)
        for k, rows in by_skill.items():
            if len(rows) >= 2:
                prev_status[k] = rows[-2].status.value

        subjects = []
        for sp in self.assessment.analyse_exam_performance(student_id):
            pts = [p for p in sp.history if getattr(p, "percentage", None) is not None]
            vals = list(sp.valid_percentages)
            subjects.append({
                "course_code": sp.course_code, "subject_name": sp.subject_name, "status": sp.completion_status,
                "results": len(vals), "first": vals[0] if vals else None, "latest": sp.latest_percentage,
                "change_since_first": round(vals[-1] - vals[0], 2) if len(vals) >= 2 else None,
                "trend": sp.trend.value, "trend_note": sp.trend_note,
                "timeline": [{"date": getattr(p, "date", None), "type": getattr(p, "assessment_type", None),
                              "percentage": p.percentage} for p in pts],
            })

        skills = [{"skill_id": d.skill_id, "skill_name": d.skill_name, "status": d.status.value,
                   "status_label": d.status.label, "score": d.score, "reliability": d.reliability,
                   "previous_status": prev_status.get(d.skill_id), "reason": d.reason, "basis": d.basis,
                   "completed_courses": list(d.completed_courses),
                   "history_points": len(by_skill.get(d.skill_id, []))}
                  for d in decisions if d.status is not MasteryStatus.NOT_ASSESSED or d.completed_courses]
        counts = {s.value: sum(1 for d in decisions if d.status is s) for s in MasteryStatus}
        completion = [{"course_code": s.course_code, "subject_name": s.subject_name, "status": s.completion_status.value}
                      for s in self.profile.list_subjects(student_id)]

        # weekly activity
        start = today - dt.timedelta(days=today.weekday()) - dt.timedelta(weeks=weeks - 1)
        buckets = {(start + dt.timedelta(weeks=i)).isoformat(): {"week_start": (start + dt.timedelta(weeks=i)).isoformat(),
                   "tasks_done": 0, "tasks_missed": 0, "minutes_done": 0, "results_added": 0, "diagnostics": 0,
                   "buddy_sessions": 0} for i in range(weeks)}

        def bucket(ts: str | None):
            if not ts:
                return None
            d = dt.date.fromisoformat(ts[:10])
            return buckets.get((d - dt.timedelta(days=d.weekday())).isoformat())

        minutes: dict[tuple[int, str], int] = {}
        for rm in self.roadmaps.list_roadmaps(student_id):
            for t in rm.content["tasks"]:
                minutes[(rm.id, t["id"])] = int(t.get("estimated_minutes") or 0)
        latest_status: dict[tuple[int, str], sqlite3.Row] = {}
        for r in self.conn.execute("SELECT ts.* FROM roadmap_task_status ts JOIN roadmaps rm ON rm.id = ts.roadmap_id "
                                   "WHERE rm.student_id = ? ORDER BY ts.id", (student_id,)).fetchall():
            latest_status[(r["roadmap_id"], r["task_id"])] = r
        for key, r in latest_status.items():
            b = bucket(r["recorded_at"])
            if b and r["status"] == "done":
                b["tasks_done"] += 1
                b["minutes_done"] += minutes.get(key, 0)
            elif b and r["status"] == "missed":
                b["tasks_missed"] += 1
        for r in self.conn.execute("SELECT r.recorded_at FROM academic_results r JOIN enrolled_subjects s ON "
                                   "s.id = r.enrolled_subject_id WHERE s.student_id = ? AND r.supersedes_id IS NULL",
                                   (student_id,)).fetchall():
            if (b := bucket(r["recorded_at"])):
                b["results_added"] += 1
        for s in self.assessment.list_sessions(student_id):
            if s.status == "completed" and (b := bucket(s.completed_at)):
                b["diagnostics"] += 1
        for r in self.conn.execute("SELECT started_at FROM buddy_sessions WHERE student_id = ?", (student_id,)).fetchall():
            if (b := bucket(r["started_at"])):
                b["buddy_sessions"] += 1
        weekly = list(buckets.values())

        def active_week(w):
            return w["tasks_done"] + w["results_added"] + w["diagnostics"] > 0
        recent = weekly[-4:]
        streak = 0
        for w in reversed(weekly):
            if not active_week(w):
                break
            streak += 1
        consistency = {"active_weeks_last_4": sum(1 for w in recent if active_week(w)), "of": len(recent),
                       "current_streak_weeks": streak,
                       "note": "A week counts as active when you completed a task, added a result or took a diagnostic."}

        # milestones
        milestones = []
        for p in self.profile.list_projects(student_id):
            if p.completed_on:
                milestones.append({"date": p.completed_on, "kind": "project", "title": p.title,
                                   "note": "self-declared; not counted as mastery"})
        for g in self.profile.list_goals(student_id):
            if g.status.value == "achieved":
                milestones.append({"date": g.updated_at[:10], "kind": "goal", "title": g.title, "note": ""})
        for h in history:
            if h.status in (MasteryStatus.PROFICIENT, MasteryStatus.DEMONSTRATED_MASTERY):
                milestones.append({"date": h.recorded_at[:10], "kind": "mastery",
                                   "title": f"{self._skill_name(h.skill_id)}: {h.status.label}", "note": h.reason})
        for key, r in latest_status.items():
            if r["status"] == "done":
                milestones.append({"date": r["recorded_at"][:10], "kind": "task", "title": f"Task {key[1]} done",
                                   "note": ""})
        milestones.sort(key=lambda m: (m["date"], m["kind"], m["title"]), reverse=True)

        # pending tasks
        active = self.roadmaps.get_active(student_id)
        pending = []
        if active:
            st = self.memory.task_statuses(active.id)
            for t in active.content["tasks"]:
                s = st.get(t["id"], {}).get("status")
                if s not in ("done", "skipped"):
                    pending.append({"task_id": t["id"], "title": f"{t['subject_or_skill']}: {t['topic']}",
                                    "minutes": t.get("estimated_minutes"), "status": s or "not_started",
                                    "priority": t.get("priority")})
        proposal = self.open_proposal(student_id)
        return {
            "student_id": student_id, "data_is_simulated": student.data_source is DataSource.SIMULATED,
            "scope_note": SCOPE_NOTE, "completion_note": COMPLETION_NOTE,
            "subject_progress": subjects, "skill_progress": skills, "mastery_counts": counts,
            "course_completion": completion, "weekly_activity": weekly, "consistency": consistency,
            "milestones": milestones[:20], "pending_tasks": pending,
            "active_roadmap": active.roadmap_code if active else None,
            "open_proposal": proposal.id if proposal else None,
            "next_action": self.next_action(student_id, student, active, pending, proposal, decisions),
        }

    def _skill_name(self, skill_id: str) -> str:
        s = self.kb.get_skill(skill_id)
        return s.name if s else skill_id

    def next_action(self, student_id, student, active, pending, proposal, decisions) -> dict:
        if student.weekly_study_hours is None:
            return {"action": "set_hours", "text": "Add your real weekly study hours so a plan can be built.",
                    "why": "LearnMate never assumes how much time you have."}
        if proposal:
            return {"action": "review_proposal", "text": "Review the suggested update to your plan.",
                    "why": proposal.explanation.splitlines()[0]}
        if active is None:
            return {"action": "generate_roadmap", "text": "Build your first weekly roadmap.",
                    "why": "There is no active plan yet."}
        missed = [p for p in pending if p["status"] == "missed"]
        if missed:
            return {"action": "check_progress", "text": "Run a progress check to reschedule missed tasks.",
                    "why": f"{len(missed)} task(s) are marked missed."}
        today = self.profile._today()  # noqa: SLF001
        soon = [u for u in self.profile.list_upcoming_assessments(student_id)
                if 0 <= (dt.date.fromisoformat(u.scheduled_date) - dt.date.fromisoformat(today)).days <= 7]
        if soon:
            u = min(soon, key=lambda x: x.scheduled_date)
            return {"action": "revise", "text": f"Revise for {u.course_code} {u.assessment_type.value.replace('_', '-')} "
                    f"on {u.scheduled_date}.", "why": "It is within the next 7 days."}
        gap = self.gaps.analyse(student_id)
        status = {d.skill_id: d.status for d in decisions}
        for sk in gap.high_priority:
            if status.get(sk) is MasteryStatus.NOT_ASSESSED and sk in self.assessment.bank.skills:
                return {"action": "take_diagnostic", "text": f"Take the {self._skill_name(sk)} diagnostic.",
                        "why": "It is a high-priority skill with no objective evidence yet."}
        if pending:
            p = pending[0]
            return {"action": "do_task", "text": f"Next task: {p['title']} ({p['minutes']} min).",
                    "why": "It is the next unfinished task in your active roadmap."}
        return {"action": "check_progress", "text": "All tasks done. Run a progress check for next week.",
                "why": "Your active roadmap is complete."}


def _tasks_json(draft) -> list[dict]:
    from learnmate.roadmap.service import _jsonable

    return _jsonable(draft)["tasks"]
