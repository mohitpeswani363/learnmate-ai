"""Roadmap validation interface.

Every roadmap passes through one or more :class:`RoadmapValidator` objects
before it can be published. ``BasicRoadmapValidator`` enforces the Module 5
constraints. The Academic Rule Validation Engine (Module 6) will implement the
same protocol and be added to the validator list; no planner change needed.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable

from learnmate.knowledge_base import KnowledgeBase

from .catalogue import Catalogue
from .models import RoadmapDraft, ValidationIssue, ValidationResult
from .planner import MAX_DAY_MINUTES, MAX_DAY_SHARE

_GRADE_PREDICTION = re.compile(
    r"\b(you will (get|score|achieve|secure)|predicted grade|expected grade|guarantee[sd]?|"
    r"will (definitely|surely) (pass|clear|get)|grade (AA|AB|BB|BC|CC|CD|DD)\b)",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class ValidationContext:
    knowledge_base: KnowledgeBase
    catalogue: Catalogue
    weekly_minutes_available: int
    unavailable_days: tuple[str, ...]
    mastered_topics: frozenset[str]
    first_year_backlog: tuple[str, ...]
    extra: dict = field(default_factory=dict)


@runtime_checkable
class RoadmapValidator(Protocol):
    name: str

    def validate(self, draft: RoadmapDraft, context: ValidationContext) -> ValidationResult: ...


class BasicRoadmapValidator:
    """Interim validator for Module 5 constraints (time, overload, existence, mastery, predictions, 8.4(a))."""

    name = "basic-roadmap-validator"

    def validate(self, draft: RoadmapDraft, context: ValidationContext) -> ValidationResult:
        issues: list[ValidationIssue] = []

        def err(code: str, msg: str) -> None:
            issues.append(ValidationIssue("error", code, msg))

        sched = draft.schedule
        total = sched.total_minutes
        if total > context.weekly_minutes_available:
            err("TIME_BUDGET_EXCEEDED", f"Scheduled {total} min exceeds the available {context.weekly_minutes_available} min.")
        free_days = [d for d in sched.days if d.available]
        for d in sched.days:
            if d.sessions and not d.available:
                err("UNAVAILABLE_DAY_USED", f"{d.weekday} is marked unavailable but has sessions.")
            if d.minutes > MAX_DAY_MINUTES:
                err("DAY_OVERLOAD", f"{d.weekday} has {d.minutes} min of study (limit {MAX_DAY_MINUTES}).")
            elif len(free_days) > 1 and total and d.minutes > max(sched.session_length, total * MAX_DAY_SHARE):
                err("DAY_OVERLOAD", f"{d.weekday} holds {d.minutes} of {total} min, more than "
                                    f"{MAX_DAY_SHARE:.0%} of the week.")

        task_ids = {t.id for t in draft.tasks}
        scheduled: dict[str, int] = {}
        for d in sched.days:
            for s in d.sessions:
                if s.task_id not in task_ids:
                    err("ORPHAN_SESSION", f"Session '{s.title}' refers to unknown task {s.task_id}.")
                scheduled[s.task_id] = scheduled.get(s.task_id, 0) + s.minutes
        for t in draft.tasks:
            if scheduled.get(t.id, 0) != t.estimated_minutes:
                err("TASK_NOT_SCHEDULED", f"Task {t.id} needs {t.estimated_minutes} min but "
                                          f"{scheduled.get(t.id, 0)} min are scheduled.")
            missing = [name for name in ("subject_or_skill", "topic", "what_to_study", "practice_activity",
                                         "completion_criteria") if not getattr(t, name)]
            if missing or t.estimated_minutes <= 0 or not t.resource:
                err("INCOMPLETE_TASK", f"Task {t.id} is missing: {', '.join(missing) or 'duration/resource'}.")
            for r in (t.resource, *t.alternative_resources):
                if r.resource_id.startswith("IITP-SYLLABUS-"):
                    if context.knowledge_base.get_course_by_code(r.resource_id.removeprefix("IITP-SYLLABUS-")) is None:
                        err("UNKNOWN_RESOURCE", f"Task {t.id} cites a syllabus for an unknown course.")
                elif r.resource_id not in context.catalogue.resources and r.resource_id != "LEARNMATE-NOTEBOOK":
                    err("UNKNOWN_RESOURCE", f"Task {t.id} cites unknown resource {r.resource_id}.")
            if t.course_code and context.knowledge_base.get_course_by_code(t.course_code) is None:
                err("UNKNOWN_COURSE", f"Task {t.id} refers to {t.course_code}, which is not in the knowledge base.")
            if t.topic_id and t.topic_id in context.mastered_topics:
                err("MASTERED_CONTENT_REPEATED", f"Task {t.id} repeats '{t.topic_id}', which is already demonstrated.")
            text = " ".join([t.what_to_study, t.completion_criteria, *vars(t.explanation).values()])
            if _GRADE_PREDICTION.search(text):
                err("GRADE_PREDICTION", f"Task {t.id} contains an unsupported grade or outcome prediction.")

        for rec in draft.course_recommendations:
            course = context.knowledge_base.get_course_by_code(rec.course_code)
            if course is None:
                err("UNKNOWN_COURSE", f"Recommended course {rec.course_code} is not in the knowledge base.")
                continue
            if rec.kind == "prepare_for" and (course.semester or 0) >= 5 and context.first_year_backlog \
                    and not any("8.4(a)" in n for n in rec.rule_notes):
                err("RULE_8_4A", f"{rec.course_code} is a third-year course but the plan does not warn that "
                                 "first-year backlogs must be cleared first (Ordinance 8.4(a)).")
        for f in draft.focus:
            if context.knowledge_base.get_course_by_code(f.course_code) is None:
                err("UNKNOWN_COURSE", f"Focus subject {f.course_code} is not in the knowledge base.")

        if not draft.tasks:
            issues.append(ValidationIssue("warning", "NO_TASKS", "The roadmap has no tasks."))
        elif total < 0.5 * context.weekly_minutes_available:
            issues.append(ValidationIssue("warning", "LOW_UTILISATION",
                                          f"Only {total} of {context.weekly_minutes_available} min are used."))
        return ValidationResult(not any(i.severity == "error" for i in issues), self.name, tuple(issues))


def run_validators(validators: Sequence[RoadmapValidator], draft: RoadmapDraft,
                   context: ValidationContext) -> ValidationResult:
    """Run every validator; the plan passes only if all pass."""
    if not validators:
        return ValidationResult(False, "none", (ValidationIssue("error", "NO_VALIDATOR",
                                                                "No validator configured; plans cannot be published."),))
    issues: list[ValidationIssue] = []
    verdicts: list[str] = []
    details: dict = {}
    for v in validators:
        result = v.validate(draft, context)
        issues.extend(ValidationIssue(i.severity, i.code, f"[{v.name}] {i.message}") for i in result.issues)
        verdicts.append(result.verdict or ("VALID" if result.passed else "INVALID"))
        if result.details:
            details[v.name] = result.details
    names = "+".join(v.name for v in validators)
    passed = not any(i.severity == "error" for i in issues)
    rank = {"VALID": 0, "NEEDS_VERIFICATION": 1, "INVALID": 2}
    verdict = max(verdicts, key=lambda x: rank.get(x, 2))
    if not passed:
        verdict = "INVALID"
    return ValidationResult(passed, names, tuple(issues), verdict, details)
