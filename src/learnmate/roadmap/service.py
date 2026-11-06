"""Roadmap service: gathers inputs from Modules 1-4, builds, validates, versions and publishes roadmaps."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections.abc import Sequence
from dataclasses import asdict, is_dataclass
from datetime import date, timedelta
from enum import Enum
from typing import Any

from learnmate.profile import (
    ChangePreview,
    CompletionStatus,
    ConfirmationRequiredError,
    DataSource,
    NotFoundError,
)
from learnmate.skill_gap import SkillGapService

from .catalogue import Catalogue
from .models import Roadmap, RoadmapDraft, RoadmapStatus, ValidationResult
from .planner import DEFAULT_SESSION, PlannerInputs, SkillInput, SubjectInput, build_roadmap, mastered_topics
from .validation import BasicRoadmapValidator, RoadmapValidator, ValidationContext, run_validators


class RoadmapError(ValueError):
    """A roadmap operation is not allowed."""


class RoadmapBlockedError(RoadmapError):
    """A roadmap cannot be generated until missing information is provided."""


def _jsonable(value: Any) -> Any:
    if is_dataclass(value) and not isinstance(value, type):
        return {k: _jsonable(v) for k, v in asdict(value).items()}
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        items = [_jsonable(v) for v in value]
        return sorted(items) if isinstance(value, (set, frozenset)) else items
    return value


def _hash(value: Any) -> str:
    return hashlib.sha256(json.dumps(_jsonable(value), sort_keys=True, default=str).encode()).hexdigest()[:16]


def next_monday(today: str) -> str:
    d = date.fromisoformat(today)
    return (d + timedelta(days=(7 - d.weekday()) % 7)).isoformat()


class RoadmapService:
    def __init__(
        self,
        conn: sqlite3.Connection,
        gap_service: SkillGapService | None = None,
        catalogue: Catalogue | None = None,
        validators: Sequence[RoadmapValidator] | None = None,
    ) -> None:
        self.conn = conn
        self.gaps = gap_service or SkillGapService(conn)
        self.assessment = self.gaps.assessment
        self.profile = self.assessment.profile
        self.kb = self.gaps.kb
        self.catalogue = catalogue or Catalogue.from_files(known_skill_ids=[s.id for s in self.kb.get_skills()])
        # Module 6: the Academic Rule Validation Engine always checks plans, both when they are
        # generated (as a validator) and again at publish time against current data.
        from learnmate.rules import RuleEngine, build_student_facts
        from learnmate.rules.adapter import AcademicRuleValidator

        self.rule_validator = AcademicRuleValidator(
            RuleEngine(self.kb), lambda sid: build_student_facts(self.profile, sid, self.assessment))
        self.validators: list[RoadmapValidator] = list(validators) if validators is not None \
            else [BasicRoadmapValidator(), self.rule_validator]

    def add_validator(self, validator: RoadmapValidator) -> None:
        """Register another validator (e.g. the Module 6 Academic Rule Validation Engine)."""
        self.validators.append(validator)

    # ------------------------------------------------------------------ inputs
    def profile_version(self, student_id: str) -> str:
        data = self.profile.export_student_data(student_id)
        data.pop("generated_at", None)
        data.pop("change_log", None)
        return "pv-" + _hash(data)[:12]

    def build_inputs(self, student_id: str, week_start: str | None = None) -> PlannerInputs:
        student = self.profile.get_student(student_id)
        if student.weekly_study_hours is None:
            raise RoadmapBlockedError(
                "Your weekly study hours are needed to build a schedule that fits your real time. "
                "Add them to your profile first (LearnMate never assumes a number)."
            )
        today = self.profile._today()  # noqa: SLF001
        prefs = self.profile.get_learning_preferences(student_id)
        gap_report = self.gaps.analyse(student_id)
        performance = {p.course_code: p for p in self.assessment.analyse_exam_performance(student_id)}
        upcoming: dict[str, tuple[str, str]] = {}
        for u in self.profile.list_upcoming_assessments(student_id):
            upcoming.setdefault(u.course_code, (u.assessment_type.value, u.scheduled_date))
        gap_status = {g.skill_id: g.status.value for g in gap_report.gaps}

        subjects = []
        for s in self.profile.list_subjects(student_id):
            if s.completion_status not in (CompletionStatus.IN_PROGRESS, CompletionStatus.FAILED_BACKLOG):
                continue
            course = self.kb.get_course_by_code(s.course_code)
            perf = performance.get(s.course_code)
            ws = self.profile.get_subject_record(s.id).weighted_score
            weightage_note = ws.reason if not ws.available else \
                f"Verified weightages cover {ws.weightage_covered:g}% of the course so far."
            primary = course.skills_covered[0] if course and course.skills_covered else None
            subjects.append(SubjectInput(
                course_code=s.course_code, subject_name=s.subject_name, credits=s.official_credits,
                completion_status=s.completion_status.value, category=course.category if course else None,
                primary_skill=primary,
                valid_percentages=perf.valid_percentages if perf else (),
                trend=perf.trend.value if perf else "insufficient_data",
                trend_delta=perf.trend_delta if perf else None,
                weightage_note=weightage_note,
                topic_scores={t.topic: t.percentage for t in perf.topics} if perf else {},
                repeatedly_weak_topics=perf.repeatedly_weak_topics if perf else (),
                next_exam=upcoming.get(s.course_code),
                primary_skill_status=gap_status.get(primary) if primary else None,
                course=course,
            ))

        skills = []
        for g in gap_report.gaps:
            career = next((src for src in g.requirement_sources if src.kind == "career_goal"), None)
            skills.append(SkillInput(
                skill_id=g.skill_id, skill_name=g.skill_name, status=g.status.value, tier=g.tier.value,
                priority_score=g.priority_score, current_display=g.current_display, required_score=g.required_score,
                required_level=g.required_level, reliability=g.reliability, top_reasons=g.reasons[:4],
                career_label=career.label if career else None, relevance=career.relevance if career else None,
            ))

        diag_levels: dict[str, tuple[str, int]] = {}
        for e in self.assessment.list_evidence(student_id, evidence_type="diagnostic"):
            key = (e.evidence_date or "", e.assessment_id)
            if e.skill_id not in diag_levels or key > diag_levels[e.skill_id][0]:
                diag_levels[e.skill_id] = (key, int(e.details.get("highest_level_passed", 0)))  # type: ignore[assignment]
        diag_topics = {t.topic: (int(t.obtained), int(t.maximum))
                       for t in self.assessment._diagnostic_topics(student_id)}  # noqa: SLF001

        all_subjects = self.profile.list_subjects(student_id)
        backlog = tuple(sorted(s.course_code for s in all_subjects
                               if s.completion_status is CompletionStatus.FAILED_BACKLOG and (s.semester or 99) <= 2))
        registered = {s.course_code for s in all_subjects}
        future = tuple(c for c in self.kb.get_all_courses()
                       if (c.semester or 0) > student.current_semester and c.code not in registered)
        report = self.assessment.generate_report(student_id)
        studied = self._studied_topics(student_id)
        return PlannerInputs(
            student_id=student_id, today=today, week_start=week_start or next_monday(today),
            current_semester=student.current_semester, weekly_hours=student.weekly_study_hours,
            session_length=(prefs.session_length_minutes if prefs and prefs.session_length_minutes else DEFAULT_SESSION),
            study_times=tuple(t.value for t in prefs.preferred_study_times) if prefs else (),
            unavailable_days=tuple(prefs.unavailable_days) if prefs else (),
            preferences=tuple(f.value for f in prefs.preferred_formats) if prefs else (),
            subjects=tuple(subjects), skills=tuple(skills),
            diagnostic_levels={k: v[1] for k, v in sorted(diag_levels.items())},
            diagnostic_topics=dict(sorted(diag_topics.items())),
            diagnosable_skills=self.assessment.bank.skills,
            has_career_goals=any(g["mapping_status"] == "defined" for g in gap_report.goals),
            future_courses=future, first_year_backlog=backlog,
            data_is_simulated=student.data_source is DataSource.SIMULATED,
            evidence_summary={
                "assessment_reliability": report.reliability_summary,
                "strong_areas": list(report.strong_areas), "weak_areas": list(report.weak_areas),
                "weak_topics": [t.topic for t in report.weak_topics],
                "skill_gap_fingerprint": gap_report.input_fingerprint,
                "high_priority_skills": list(gap_report.high_priority),
                "career_goals": [g["label"] for g in gap_report.goals],
                "weekly_study_hours": student.weekly_study_hours,
                "session_length_note": None if prefs and prefs.session_length_minutes
                else f"No session length set; {DEFAULT_SESSION}-minute sessions are used.",
            },
            studied_topics=studied,
        )

    def _studied_topics(self, student_id: str) -> tuple[str, ...]:
        """Topic ids of academic/placement tasks marked done in the active roadmap (Module 9)."""
        active = self.get_active(student_id)
        if active is None:
            return ()
        latest: dict[str, str] = {}
        for r in self.conn.execute("SELECT task_id, status FROM roadmap_task_status WHERE roadmap_id = ? ORDER BY id",
                                   (active.id,)).fetchall():
            latest[r["task_id"]] = r["status"]
        by_topic: dict[str, list[bool]] = {}
        for t in active.content["tasks"]:
            if t.get("topic_id") and t.get("kind") in ("academic", "placement"):
                by_topic.setdefault(t["topic_id"], []).append(latest.get(t["id"]) == "done")
        # a topic split into parts counts only when every part is done
        return tuple(sorted(topic for topic, done in by_topic.items() if all(done)))

    # ------------------------------------------------------------------ generate & validate
    def preview(self, student_id: str, week_start: str | None = None) -> tuple[RoadmapDraft, ValidationResult]:
        """Build and validate a roadmap without saving it."""
        inputs = self.build_inputs(student_id, week_start)
        draft = build_roadmap(inputs, self.catalogue)
        return draft, run_validators(self.validators, draft, self._context(inputs))

    def _context(self, inputs: PlannerInputs) -> ValidationContext:
        return ValidationContext(
            knowledge_base=self.kb, catalogue=self.catalogue,
            weekly_minutes_available=int(round(inputs.weekly_hours * 60)),
            unavailable_days=inputs.unavailable_days, mastered_topics=frozenset(mastered_topics(inputs)),
            first_year_backlog=inputs.first_year_backlog,
        )

    def generate(self, student_id: str, week_start: str | None = None) -> Roadmap:
        """Build, validate and save a NEW roadmap version (never overwrites earlier ones).

        Plans that fail validation are saved as 'rejected' for transparency and can never be published.
        """
        inputs = self.build_inputs(student_id, week_start)
        draft = build_roadmap(inputs, self.catalogue)
        result = run_validators(self.validators, draft, self._context(inputs))
        fingerprint = _hash({"inputs": inputs, "catalogue": self.catalogue.version})
        version = (self.conn.execute("SELECT MAX(version) FROM roadmaps WHERE student_id = ?",
                                     (student_id,)).fetchone()[0] or 0) + 1
        code = f"RM-{student_id}-v{version:03d}"
        status = RoadmapStatus.VALIDATED if result.passed else RoadmapStatus.REJECTED
        now = self.profile._now()  # noqa: SLF001
        content = _jsonable(draft)
        with self.conn:
            cur = self.conn.execute(
                "INSERT INTO roadmaps (roadmap_code, student_id, version, week_start, status, profile_version, "
                "input_fingerprint, weekly_minutes_available, weekly_minutes_scheduled, evidence_json, focus_json, "
                "recommendations_json, tasks_json, schedule_json, validation_json, notes_json, data_is_simulated, "
                "created_at, status_changed_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (code, student_id, version, draft.week_start, status.value, self.profile_version(student_id),
                 fingerprint, draft.schedule.budget.available_minutes, draft.schedule.total_minutes,
                 json.dumps(content["evidence_summary"]), json.dumps(content["focus"]),
                 json.dumps(content["course_recommendations"]), json.dumps(content["tasks"]),
                 json.dumps(content["schedule"]), json.dumps(_jsonable(result)), json.dumps(content["notes"]),
                 int(draft.data_is_simulated), now, now),
            )
            self.profile._log(student_id, "roadmap", code, "generate", None,  # noqa: SLF001
                              {"status": status.value, "fingerprint": fingerprint})
        return self.get(cur.lastrowid)  # type: ignore[arg-type]

    # ------------------------------------------------------------------ read
    def _row(self, row: sqlite3.Row) -> Roadmap:
        return Roadmap(
            id=row["id"], roadmap_code=row["roadmap_code"], student_id=row["student_id"], version=row["version"],
            week_start=row["week_start"], status=RoadmapStatus(row["status"]), profile_version=row["profile_version"],
            input_fingerprint=row["input_fingerprint"], weekly_minutes_available=row["weekly_minutes_available"],
            weekly_minutes_scheduled=row["weekly_minutes_scheduled"], created_at=row["created_at"],
            status_changed_at=row["status_changed_at"], data_is_simulated=bool(row["data_is_simulated"]),
            content={
                "evidence_summary": json.loads(row["evidence_json"]), "focus": json.loads(row["focus_json"]),
                "course_recommendations": json.loads(row["recommendations_json"]),
                "tasks": json.loads(row["tasks_json"]), "schedule": json.loads(row["schedule_json"]),
                "notes": json.loads(row["notes_json"]),
            },
            validation=json.loads(row["validation_json"]),
        )

    def get(self, roadmap_id: int) -> Roadmap:
        row = self.conn.execute("SELECT * FROM roadmaps WHERE id = ?", (roadmap_id,)).fetchone()
        if row is None:
            raise NotFoundError(f"No roadmap with id {roadmap_id}.")
        return self._row(row)

    def list_roadmaps(self, student_id: str) -> list[Roadmap]:
        rows = self.conn.execute("SELECT * FROM roadmaps WHERE student_id = ? ORDER BY version", (student_id,))
        return [self._row(r) for r in rows.fetchall()]

    def get_active(self, student_id: str) -> Roadmap | None:
        row = self.conn.execute("SELECT * FROM roadmaps WHERE student_id = ? AND status = 'published'",
                                (student_id,)).fetchone()
        return self._row(row) if row else None

    # ------------------------------------------------------------------ status changes
    def _set_status(self, roadmap: Roadmap, status: RoadmapStatus) -> None:
        self.conn.execute("UPDATE roadmaps SET status = ?, status_changed_at = ? WHERE id = ?",
                          (status.value, self.profile._now(), roadmap.id))  # noqa: SLF001
        self.profile._log(roadmap.student_id, "roadmap", roadmap.roadmap_code, f"status:{status.value}",  # noqa: SLF001
                          {"status": roadmap.status.value}, {"status": status.value})

    def publish(self, roadmap_id: int, *, confirmed: bool = False) -> Roadmap:
        """Make a validated roadmap the student's active plan. Replacing an active plan needs confirmation."""
        roadmap = self.get(roadmap_id)
        if roadmap.status is not RoadmapStatus.VALIDATED or not roadmap.passed_validation:
            raise RoadmapError(f"{roadmap.roadmap_code} is '{roadmap.status.value}'. Only validated roadmaps can "
                               "be published.")
        # Re-check against current catalogue, rules and student data: things may have changed since generation.
        content = {**roadmap.content, "student_id": roadmap.student_id, "week_start": roadmap.week_start}
        recheck = self.rule_validator.report_for(content, roadmap.student_id)
        if recheck.verdict.value == "INVALID":
            reasons = "; ".join(f"{c.target}: {c.reason}" for c in recheck.problems if c.verdict.value == "INVALID")
            raise RoadmapError(f"{roadmap.roadmap_code} no longer passes academic validation: {reasons}")
        active = self.get_active(roadmap.student_id)
        if active and not confirmed:
            raise ConfirmationRequiredError(ChangePreview(
                "replace", "active_roadmap", roadmap.student_id,
                {"roadmap": active.roadmap_code, "week_start": active.week_start},
                {"roadmap": roadmap.roadmap_code, "week_start": roadmap.week_start}, ["roadmap"]))
        with self.conn:
            if active:
                self._set_status(active, RoadmapStatus.SUPERSEDED)
            self._set_status(roadmap, RoadmapStatus.PUBLISHED)
        return self.get(roadmap_id)

    def archive(self, roadmap_id: int, *, confirmed: bool = False) -> Roadmap:
        roadmap = self.get(roadmap_id)
        if roadmap.status is RoadmapStatus.PUBLISHED and not confirmed:
            raise ConfirmationRequiredError(ChangePreview("archive", "active_roadmap", roadmap.student_id,
                                                          {"status": "published"}, {"status": "archived"}, ["status"]))
        with self.conn:
            self._set_status(roadmap, RoadmapStatus.ARCHIVED)
        return self.get(roadmap_id)
