"""Skill Gap Analyzer service: gathers inputs from other modules and runs the pure engine."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections.abc import Sequence
from dataclasses import asdict, is_dataclass
from enum import Enum
from typing import Any

from learnmate.assessment import AssessmentService
from learnmate.knowledge_base import KnowledgeBase
from learnmate.profile import CompletionStatus, DataSource, StudentProfileService

from .career_map import CareerSkillMap
from .engine import (
    WEIGHTS,
    analyse_gaps,
    build_requirements,
    course_links_for,
    current_from_report,
)
from .models import GapInputs, GapStatus, PriorityTier, SkillGapReport, UpcomingExam

REPORT_SCHEMA_VERSION = 1


def _jsonable(value: Any) -> Any:
    if is_dataclass(value) and not isinstance(value, type):
        return {k: _jsonable(v) for k, v in asdict(value).items()}
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    return value


def gap_report_to_dict(report: SkillGapReport) -> dict:
    """Stable JSON contract for the Roadmap Generator."""
    return _jsonable(report)


class SkillGapService:
    def __init__(
        self,
        conn: sqlite3.Connection,
        assessment: AssessmentService | None = None,
        career_map: CareerSkillMap | None = None,
        knowledge_base: KnowledgeBase | None = None,
    ) -> None:
        self.conn = conn
        self.assessment = assessment or AssessmentService(conn, knowledge_base=knowledge_base)
        self.profile: StudentProfileService = self.assessment.profile
        self.kb = self.assessment.kb
        skill_ids = [s.id for s in self.kb.get_skills()]
        self.career_map = career_map or CareerSkillMap.from_file(known_skill_ids=skill_ids)
        self._check_taxonomy()

    def _check_taxonomy(self) -> None:
        ids = {s.id for s in self.kb.get_skills()}
        for s in self.kb.get_skills():
            for ref in (*s.prerequisites, *([s.parent] if s.parent else [])):
                if ref not in ids:
                    raise ValueError(f"Skill '{s.id}' references unknown skill '{ref}' in skills.json.")

    # ------------------------------------------------------------------ inputs
    def build_inputs(self, student_id: str, goals: Sequence[str] | None = None) -> tuple[GapInputs, list, list[str]]:
        """Collect every input for the engine. Returns (inputs, goal summaries, notes)."""
        student = self.profile.get_student(student_id)
        notes: list[str] = []
        if goals is None:
            interests = self.profile.get_career_interests(student_id)
            goal_list = [(g.career_interest.value, g.priority) for g in interests if g.career_interest]
            if not goal_list:
                notes.append("No career interests set; only current courses define requirements.")
        else:
            goal_list = []
            for priority, raw in enumerate(goals, start=1):
                goal_id = str(raw).strip().lower()
                if self.career_map.get(goal_id) is None:
                    raise ValueError(f"Unknown goal '{raw}'. Known goals: {', '.join(self.career_map.goals)}.")
                goal_list.append((goal_id, priority))

        report = self.assessment.generate_report(student_id)
        subjects = self.profile.list_subjects(student_id)
        course_skills = {s.course_code: (self.kb.get_course_by_code(s.course_code).skills_covered
                                         if self.kb.get_course_by_code(s.course_code) else ())
                         for s in subjects}
        academic = [(s.course_code, course_skills[s.course_code], s.completion_status.value) for s in subjects
                    if s.completion_status in (CompletionStatus.IN_PROGRESS, CompletionStatus.FAILED_BACKLOG)]
        names = {s.id: s.name for s in self.kb.get_skills()}
        requirements, req_notes = build_requirements(goal_list, self.career_map, academic, names)
        notes.extend(req_notes)

        upcoming: dict[str, list[UpcomingExam]] = {}
        for u in self.profile.list_upcoming_assessments(student_id):
            upcoming.setdefault(u.course_code, []).append(UpcomingExam(u.course_code, u.assessment_type.value,
                                                                       u.scheduled_date))
        projects: dict[str, list[str]] = {}
        for p in self.profile.list_projects(student_id):
            for sid in p.skills:
                projects.setdefault(sid, []).append(p.title)

        if student.weekly_study_hours is None:
            notes.append("Weekly study hours not provided, so a default of 3 high-priority skills is used. "
                         "Add your real hours to size the plan.")
        inputs = GapInputs(
            today=self.profile._today(),  # noqa: SLF001
            current_semester=student.current_semester,
            weekly_study_hours=student.weekly_study_hours,
            requirements=requirements,
            current=current_from_report(report.skills),
            skill_names=names,
            skill_parents={s.id: s.parent for s in self.kb.get_skills()},
            skill_prerequisites={s.id: s.prerequisites for s in self.kb.get_skills()},
            course_links=course_links_for(((s.course_code, s.completion_status.value, s.semester) for s in subjects),
                                          course_skills),
            upcoming_exams={k: tuple(v) for k, v in sorted(upcoming.items())},
            projects={k: tuple(sorted(v)) for k, v in sorted(projects.items())},
        )
        goal_summaries = []
        for goal_id, priority in goal_list:
            m = self.career_map.get(goal_id)
            goal_summaries.append({"goal_id": goal_id, "label": m.label if m else goal_id, "priority": priority,
                                   "mapping_status": m.status if m else "unknown",
                                   "map_version": self.career_map.version})
        if report.data_is_simulated:
            notes.append("Based on SIMULATED sample data.")
        return inputs, goal_summaries, notes

    # ------------------------------------------------------------------ analysis
    def analyse(self, student_id: str, goals: Sequence[str] | None = None) -> SkillGapReport:
        """Skill gaps and priorities for the student's goals (career interests by default)."""
        inputs, goal_summaries, notes = self.build_inputs(student_id, goals)
        gaps, capacity = analyse_gaps(inputs)
        fingerprint = hashlib.sha256(json.dumps(
            {"inputs": _jsonable(inputs), "goals": goal_summaries, "weights": WEIGHTS}, sort_keys=True
        ).encode()).hexdigest()[:16]

        def ids(pred) -> tuple[str, ...]:
            return tuple(g.skill_id for g in gaps if pred(g))

        return SkillGapReport(
            schema_version=REPORT_SCHEMA_VERSION,
            student_id=student_id,
            generated_at=self.profile._now(),  # noqa: SLF001
            input_fingerprint=fingerprint,
            goals=tuple(goal_summaries),
            disclaimer=self.career_map.disclaimer,
            weekly_study_hours=inputs.weekly_study_hours,
            high_priority_capacity=capacity,
            gaps=tuple(gaps),
            strong_skills=ids(lambda g: g.status is GapStatus.STRONG),
            weak_skills=ids(lambda g: g.status is GapStatus.WEAK),
            missing_skills=ids(lambda g: g.status is GapStatus.MISSING),
            unconfirmed_skills=ids(lambda g: g.status is GapStatus.ON_TRACK_UNCONFIRMED),
            high_priority=ids(lambda g: g.tier is PriorityTier.HIGH),
            medium_priority=ids(lambda g: g.tier is PriorityTier.MEDIUM),
            later=ids(lambda g: g.tier is PriorityTier.LATER),
            notes=tuple(notes),
            method={"weights": WEIGHTS,
                    "estimates": "Current proficiency comes only from graded and diagnostic evidence; ranges widen "
                                 "as reliability drops. Self-ratings and projects are listed but never scored.",
                    "targets": dict(self.career_map.levels)},
            data_is_simulated=self.profile.get_student(student_id).data_source is DataSource.SIMULATED,
        )
