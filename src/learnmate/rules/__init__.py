"""Academic Rule Validation Engine (Module 6).

The verdict of a ``ValidationReport`` is computed from deterministic checks
only. Nothing - including any LLM explanation layer - can override it; use
``require_valid`` before presenting a plan as valid.
"""

from .conditions import compare, evaluate_condition
from .engine import ENGINE_VERSION, MAX_DAY_MINUTES, RuleEngine
from .facts import build_student_facts
from .models import (
    AcademicPlan,
    Category,
    CheckResult,
    CourseAction,
    PlannedCourse,
    PlannedSession,
    PlannedTask,
    StudentFacts,
    ValidationReport,
    Verdict,
    worst,
)


class PlanNotValidError(ValueError):
    """Raised when something tries to present a plan as valid that did not pass validation."""


def require_valid(report: ValidationReport) -> ValidationReport:
    """Gate for anything that would present a plan as valid (UI, chatbot, exports)."""
    if not report.is_valid:
        reasons = "; ".join(f"{c.verdict.value} {c.target}: {c.reason}" for c in report.problems[:5])
        raise PlanNotValidError(f"Plan is {report.verdict.value}, not VALID. {reasons}")
    return report


def explain_report(report: ValidationReport) -> str:
    """Deterministic plain-language summary. The status words come from the verdict only."""
    lines = [f"Validation result: {report.verdict.value}"]
    if report.verdict is Verdict.VALID:
        lines.append("All relevant institute rules and catalogue checks passed.")
    for c in report.problems:
        lines.append(f"- {c.verdict.value} [{c.category.value}] {c.target}: {c.reason}")
        if c.alternative:
            lines.append(f"    Suggested alternative: {c.alternative}")
    return "\n".join(lines)


def __getattr__(name: str):
    # Lazy import: the roadmap adapter depends on learnmate.roadmap, which itself uses this package.
    if name in ("AcademicRuleValidator", "plan_from_roadmap", "report_to_validation_result"):
        from . import adapter
        return getattr(adapter, name)
    raise AttributeError(name)


__all__ = [
    "ENGINE_VERSION", "MAX_DAY_MINUTES", "AcademicPlan", "AcademicRuleValidator", "Category", "CheckResult",
    "CourseAction", "PlanNotValidError", "PlannedCourse", "PlannedSession", "PlannedTask", "RuleEngine",
    "StudentFacts", "ValidationReport", "Verdict", "build_student_facts", "compare", "evaluate_condition",
    "explain_report", "plan_from_roadmap", "report_to_validation_result", "require_valid", "worst",
]
