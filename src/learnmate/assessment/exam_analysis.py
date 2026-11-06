"""Examination performance analysis. Deterministic Python only.

Key rule: topic-level weaknesses come ONLY from topic-level evidence (a topic
breakdown of an exam, or topic-tagged diagnostic questions). An overall exam
score is never used to label a topic weak.
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Iterable, Sequence
from typing import Any

from .models import AssessmentPoint, SubjectPerformance, TopicPerformance, Trend

WEAK_THRESHOLD = 50.0      # percentage below which a topic counts as weak in one assessment
TREND_THRESHOLD = 10.0     # percentage-point change needed to call a trend
REPEATED_WEAK_MIN = 2      # weak in at least this many separate assessments => repeatedly weak


def _num(value: Any) -> float | None:
    if value is None or isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) else None


def validate_point(result: Any) -> AssessmentPoint:
    """Turn a stored result into an analysed point, flagging missing or invalid marks.

    Works on any object with the AssessmentResult attributes, so data from
    imports or older records can be checked without crashing.
    """
    obtained_raw = getattr(result, "obtained_marks", None)
    max_raw = getattr(result, "max_marks", None)
    obtained, maximum = _num(obtained_raw), _num(max_raw)
    issue: str | None = None
    if obtained_raw is None:
        issue = "missing obtained marks"
    elif max_raw is None:
        issue = "missing maximum marks"
    elif obtained is None or maximum is None:
        issue = "marks are not valid numbers"
    elif maximum <= 0:
        issue = "invalid maximum marks (must be greater than 0)"
    elif obtained < 0:
        issue = "obtained marks are negative"
    elif obtained > maximum:
        issue = "obtained marks exceed maximum marks"
    pct = round(obtained / maximum * 100, 2) if issue is None else None  # type: ignore[operator]
    a_type = getattr(result, "assessment_type", "other")
    source = getattr(result, "data_source", "unknown")
    return AssessmentPoint(
        result_id=getattr(result, "id", 0),
        assessment_type=getattr(a_type, "value", a_type),
        label=getattr(result, "assessment_label", None),
        date=getattr(result, "assessment_date", None),
        obtained=obtained,
        maximum=maximum,
        percentage=pct,
        valid=issue is None,
        issue=issue,
        data_source=getattr(source, "value", source),
    )


def chronological(points: Iterable[AssessmentPoint]) -> list[AssessmentPoint]:
    """Dated points first in date order (ties by id), then undated points by id."""
    return sorted(points, key=lambda p: (p.date is None, p.date or "", p.result_id))


def detect_trend(points: Sequence[AssessmentPoint]) -> tuple[Trend, float | None, str]:
    """Compare the latest dated result with the average of the earlier ones."""
    dated = [p for p in chronological(points) if p.valid and p.date]
    if len(dated) < 2:
        return Trend.INSUFFICIENT_DATA, None, "At least two dated, valid results are needed to detect a trend."
    latest, earlier = dated[-1], dated[:-1]
    baseline = sum(p.percentage for p in earlier) / len(earlier)  # type: ignore[misc]
    delta = round(latest.percentage - baseline, 2)  # type: ignore[operator]
    if delta >= TREND_THRESHOLD:
        trend = Trend.IMPROVING
    elif delta <= -TREND_THRESHOLD:
        trend = Trend.DECLINING
    else:
        trend = Trend.STABLE
    note = (
        f"Latest result ({latest.assessment_type}, {latest.percentage:g}%) vs the average of "
        f"{len(earlier)} earlier result(s) ({baseline:.2f}%). Assessment types can differ in difficulty, "
        "so treat this as indicative."
    )
    return trend, delta, note


def average_by_type(points: Iterable[AssessmentPoint]) -> dict[str, float]:
    grouped: dict[str, list[float]] = defaultdict(list)
    for p in points:
        if p.valid:
            grouped[p.assessment_type].append(p.percentage)  # type: ignore[arg-type]
    return {t: round(sum(v) / len(v), 2) for t, v in sorted(grouped.items())}


def topic_performance(rows: Iterable[tuple[int, str, float, float]], source: str = "exam_topic_breakdown") -> list[TopicPerformance]:
    """Aggregate topic-level marks: rows are (assessment_id, topic, obtained, maximum)."""
    per_topic: dict[str, dict[int, list[float]]] = defaultdict(lambda: defaultdict(lambda: [0.0, 0.0]))
    for assessment_id, topic, obtained, maximum in rows:
        if maximum and maximum > 0:
            cell = per_topic[topic][assessment_id]
            cell[0] += obtained
            cell[1] += maximum
    out: list[TopicPerformance] = []
    for topic in sorted(per_topic):
        cells = per_topic[topic]
        total_obt = sum(c[0] for c in cells.values())
        total_max = sum(c[1] for c in cells.values())
        weak = sum(1 for c in cells.values() if c[0] / c[1] * 100 < WEAK_THRESHOLD)
        out.append(TopicPerformance(
            topic=topic,
            obtained=round(total_obt, 2),
            maximum=round(total_max, 2),
            percentage=round(total_obt / total_max * 100, 2),
            assessments=len(cells),
            weak_in_assessments=weak,
            repeatedly_weak=weak >= REPEATED_WEAK_MIN,
            source=source,
        ))
    return out


def missing_data(
    completion_status: str,
    points: Sequence[AssessmentPoint],
    weightages_present: bool,
    has_topic_breakdown: bool,
    grade: str | None,
) -> list[str]:
    """Plain-language list of gaps in a subject's examination data."""
    notes: list[str] = []
    valid = [p for p in points if p.valid]
    types = {p.assessment_type for p in valid}
    if completion_status == "planned":
        return notes
    if not points:
        if completion_status == "completed" and grade:
            notes.append("No individual examination results recorded; only the final grade is available.")
        else:
            notes.append("No examination results recorded.")
    invalid = [p for p in points if not p.valid]
    if invalid:
        details = ", ".join(f"result {p.result_id}: {p.issue}" for p in invalid)
        notes.append(f"{len(invalid)} result(s) excluded for missing or invalid marks ({details}).")
    undated = [p for p in valid if not p.date]
    if undated:
        notes.append(f"{len(undated)} result(s) have no date, so they are excluded from trend analysis.")
    if completion_status == "completed":
        if points and "end_semester" not in types:
            notes.append("No end-semester result recorded.")
        if not grade:
            notes.append("No final grade recorded.")
    if completion_status == "in_progress" and points and "mid_semester" not in types:
        notes.append("No mid-semester result recorded yet.")
    if valid and not weightages_present:
        notes.append("No assessment weightages recorded, so a weighted score cannot be calculated.")
    if valid and not has_topic_breakdown:
        notes.append("No topic-level marks recorded, so exam results cannot show topic weaknesses.")
    return notes


def analyse_subject(subject_record: Any, topic_rows: Sequence[tuple[int, str, float, float]] = ()) -> SubjectPerformance:
    """Full analysis of one subject from a profile ``SubjectRecord``."""
    subject = subject_record.subject
    points = chronological(validate_point(r) for r in subject_record.results)
    valid_points = [p for p in points if p.valid]
    trend, delta, note = detect_trend(points)
    topics = topic_performance(topic_rows)
    status = getattr(subject.completion_status, "value", subject.completion_status)
    sources = {getattr(subject.data_source, "value", subject.data_source), *(p.data_source for p in points)}
    return SubjectPerformance(
        subject_id=subject.id,
        course_code=subject.course_code,
        subject_name=subject.subject_name,
        semester=subject.semester,
        completion_status=status,
        official_credits=subject.official_credits,
        history=tuple(points),
        valid_percentages=tuple(p.percentage for p in valid_points),  # type: ignore[misc]
        average_by_type=average_by_type(points),
        latest_percentage=valid_points[-1].percentage if valid_points else None,
        trend=trend,
        trend_delta=delta,
        trend_note=note,
        topics=tuple(topics),
        repeatedly_weak_topics=tuple(t.topic for t in topics if t.repeatedly_weak),
        missing_data=tuple(missing_data(
            status, points,
            weightages_present=any(getattr(r, "weightage_percent", None) for r in subject_record.results),
            has_topic_breakdown=bool(topic_rows),
            grade=subject.previous_grade,
        )),
        grade=subject.previous_grade,
        data_sources=tuple(sorted(sources)),
    )
