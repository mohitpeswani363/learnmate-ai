"""Deterministic academic calculations. No LLM, no guessing."""

from __future__ import annotations

from collections.abc import Iterable

from .models import AssessmentResult, ResultStatus, WeightageStatus, WeightedScore

_EPS = 1e-9


def percentage(obtained: float, maximum: float) -> float:
    """Obtained marks divided by maximum marks, as a percentage rounded to 2 d.p."""
    if maximum <= 0:
        raise ValueError("Maximum marks must be greater than zero.")
    return round(obtained / maximum * 100, 2)


def compute_weighted_score(results: Iterable[AssessmentResult]) -> WeightedScore:
    """Weighted score over active results, only when every weightage is verified.

    Returns an unavailable :class:`WeightedScore` (with the reason) whenever
    any active result lacks a verified official weightage, so LearnMate never
    presents an estimate as if it were an official course score.
    """
    active = [r for r in results if r.status is ResultStatus.ACTIVE]
    if not active:
        return WeightedScore(False, "No assessment results recorded yet.")

    no_weight = [r for r in active if r.weightage_percent is None]
    if no_weight:
        return WeightedScore(
            False,
            f"{len(no_weight)} assessment(s) have no weightage, so a weighted score cannot be calculated.",
        )

    unverified = [r for r in active if r.weightage_status is not WeightageStatus.VERIFIED]
    if unverified:
        return WeightedScore(
            False,
            f"A weighted score needs verified official weightages; {len(unverified)} assessment(s) "
            "have reported or estimated weightages.",
        )

    covered = sum(r.weightage_percent for r in active)  # type: ignore[misc]
    if covered > 100 + _EPS:
        return WeightedScore(False, f"Verified weightages add up to {covered:g}%, more than 100%. Check the records.")

    points = sum(r.obtained_marks / r.max_marks * r.weightage_percent for r in active)  # type: ignore[operator]
    return WeightedScore(
        True,
        f"Based on verified weightages covering {covered:g}% of the course. This is a score, not a grade.",
        weighted_points=round(points, 2),
        weightage_covered=round(covered, 2),
        score_on_assessed_portion=round(points / covered * 100, 2),
    )


def estimate_cpi(subjects) -> dict:
    """Credit-weighted grade-point average over completed courses that have a grade the student entered.

    Grade points come from the IIT Patna ordinance table (ORDINANCE_GRADES); credits come from the verified
    knowledge base. The result is an estimate from self-declared grades, not the official CPI on a grade
    card. Returns value None when no completed course has both a numeric grade and official credits.
    """
    from .models import ORDINANCE_GRADES, CompletionStatus

    done = [s for s in subjects if s.completion_status is CompletionStatus.COMPLETED]
    used, missing, points, credits = [], [], 0.0, 0.0
    for s in done:
        gp = ORDINANCE_GRADES.get(s.previous_grade) if s.previous_grade else None
        if gp is None or not s.official_credits:
            missing.append(s.course_code)
            continue
        used.append(s.course_code)
        points += gp * s.official_credits
        credits += s.official_credits
    return {"value": round(points / credits, 2) if credits else None, "courses": used, "credits": credits,
            "missing_grades": missing, "source": "self_declared",
            "note": "Estimated from the grades you entered and verified course credits. Your official CPI is on "
                    "your grade card."}
