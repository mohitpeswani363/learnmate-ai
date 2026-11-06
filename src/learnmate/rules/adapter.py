"""Connects the rule engine to the Roadmap Generator (Module 5) through its validator interface."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict, is_dataclass
from enum import Enum
from typing import Any

from learnmate.roadmap.models import RoadmapDraft, ValidationIssue, ValidationResult
from learnmate.roadmap.validation import ValidationContext

from .engine import RuleEngine
from .models import (
    AcademicPlan,
    CourseAction,
    PlannedCourse,
    PlannedSession,
    PlannedTask,
    StudentFacts,
    ValidationReport,
    Verdict,
)


def _plain(value: Any) -> Any:
    if is_dataclass(value) and not isinstance(value, type):
        return {k: _plain(v) for k, v in asdict(value).items()}
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    return value


def plan_from_roadmap(content: dict | RoadmapDraft, student_id: str | None = None,
                      week_start: str | None = None) -> AcademicPlan:
    """Turn a roadmap (draft object or stored JSON content) into an AcademicPlan."""
    data = _plain(content) if isinstance(content, RoadmapDraft) else content
    sid = student_id or data.get("student_id")
    week = week_start or data.get("week_start") or data.get("schedule", {}).get("week_start")
    courses: list[PlannedCourse] = []
    for f in data.get("focus", []):
        courses.append(PlannedCourse(f["course_code"], CourseAction.STUDY, credits=f.get("credits"),
                                     title=f.get("subject_name")))
    for r in data.get("course_recommendations", []):
        if r["kind"] == "prepare_for":
            courses.append(PlannedCourse(r["course_code"], CourseAction.PREPARE_FOR, semester=r.get("semester"),
                                         credits=r.get("credits"), title=r.get("title")))
    tasks = tuple(PlannedTask(t["id"], t["estimated_minutes"], t.get("topic_id"), t.get("skill_id"),
                              t.get("course_code"), t.get("topic", "")) for t in data.get("tasks", []))
    sessions = tuple(PlannedSession(s["task_id"], d["date"], s["minutes"], s.get("time_of_day"), label=s.get("title", ""))
                     for d in data.get("schedule", {}).get("days", []) for s in d["sessions"])
    return AcademicPlan(sid, "study_plan", None, tuple(courses), tasks, sessions, week)


def report_to_validation_result(report: ValidationReport, name: str) -> ValidationResult:
    """INVALID checks become errors (block publishing); NEEDS_VERIFICATION checks become warnings."""
    issues = []
    for c in report.problems:
        severity = "error" if c.verdict is Verdict.INVALID else "warning"
        alt = f" Alternative: {c.alternative}" if c.alternative else ""
        issues.append(ValidationIssue(severity, c.check_id, f"{c.verdict.value} {c.target}: {c.reason}{alt}"))
    return ValidationResult(report.verdict is not Verdict.INVALID, name, tuple(issues), report.verdict.value,
                            {"credit_summary": report.credit_summary, "schedule_summary": report.schedule_summary,
                             "evaluated_rules": list(report.evaluated_rules),
                             "checks_total": len(report.checks), "engine_version": report.engine_version})


class AcademicRuleValidator:
    """RoadmapValidator implementation backed by the Academic Rule Validation Engine."""

    name = "academic-rule-engine"

    def __init__(self, engine: RuleEngine, facts_provider: Callable[[str], StudentFacts]) -> None:
        self.engine = engine
        self.facts_provider = facts_provider

    def report_for(self, content: dict | RoadmapDraft, student_id: str,
                   extra_mastered: frozenset[str] = frozenset()) -> ValidationReport:
        facts = self.facts_provider(student_id)
        if extra_mastered:
            facts = StudentFacts(**{**facts.__dict__, "mastered_topics": facts.mastered_topics | extra_mastered})
        return self.engine.validate(plan_from_roadmap(content, student_id), facts)

    def validate(self, draft: RoadmapDraft, context: ValidationContext) -> ValidationResult:
        report = self.report_for(draft, draft.student_id, frozenset(context.mastered_topics))
        return report_to_validation_result(report, self.name)
