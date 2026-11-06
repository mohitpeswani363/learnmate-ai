"""Serialising and summarising assessment reports (no LLM).

``report_to_dict`` is the stable JSON contract for the Skill Gap Analyzer and
Roadmap Generator. ``summarise_report`` is a deterministic plain-language
summary. A later module may ask an LLM to *explain* this summary, but the
numbers always come from here.
"""

from __future__ import annotations

from dataclasses import asdict, is_dataclass
from enum import Enum
from typing import Any

from .models import AssessmentReport, Proficiency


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


def report_to_dict(report: AssessmentReport) -> dict:
    return _jsonable(report)


def summarise_report(report: AssessmentReport) -> str:
    names = {s.skill_id: s.skill_name for s in report.skills}
    lines: list[str] = []
    if report.data_is_simulated:
        lines.append("Note: this report is based on SIMULATED sample data.")
    lines.append("Strong areas: " + (", ".join(names[s] for s in report.strong_areas) or "none confirmed yet") + ".")
    lines.append("Weak areas: " + (", ".join(names[s] for s in report.weak_areas) or "none identified") + ".")
    if report.weak_topics:
        lines.append("Repeatedly weak topics: " + ", ".join(t.topic.replace("_", " ") for t in report.weak_topics) + ".")
    unknown = [s.skill_name for s in report.skills if s.proficiency is Proficiency.UNKNOWN]
    if unknown:
        lines.append("No objective evidence yet for: " + ", ".join(unknown) + ".")
    for subject in report.subjects:
        if subject.trend.value in ("improving", "declining"):
            lines.append(f"{subject.course_code} is {subject.trend.value} ({subject.trend_delta:+.1f} points).")
    if report.needs_more_assessment:
        lines.append(f"{len(report.needs_more_assessment)} item(s) need more assessment.")
    return "\n".join(lines)
