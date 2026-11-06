"""Evidence construction, confidence scoring and skill aggregation.

Confidence is a deterministic product of documented factors (all in [0, 1]):

    confidence = base(evidence type) x verification x granularity/sample size x bank review

* Self-declared ratings get a low base and are NEVER included in proficiency
  scores; they are reported separately as claims.
* Graded evidence from a whole-course score is attributed to the course's
  skills at reduced confidence (the first-listed skill in the knowledge base
  is treated as the course's primary skill). It never produces topic-level
  conclusions.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Sequence

from .models import (
    AssessmentNeed,
    EvidenceType,
    EvidenceVerification,
    Granularity,
    Proficiency,
    Reliability,
    SkillEvidence,
    SkillProficiency,
)

BASE_CONFIDENCE = {
    EvidenceType.GRADED: 0.8,
    EvidenceType.DIAGNOSTIC: 0.7,
    EvidenceType.SELF_DECLARED: 0.2,
}
VERIFICATION_FACTOR = {
    EvidenceVerification.VERIFIED_OFFICIAL: 1.0,
    EvidenceVerification.SYSTEM_GRADED: 1.0,
    EvidenceVerification.STUDENT_REPORTED: 0.75,
    EvidenceVerification.SELF_ASSESSED: 1.0,
    EvidenceVerification.SIMULATED: 0.5,
}
GRANULARITY_FACTOR = {"topic": 1.0, "course_primary": 0.7, "course_secondary": 0.4}
BANK_REVIEW_FACTOR = {"faculty_reviewed": 1.0, "author_reviewed": 0.85}
DIAGNOSTIC_FULL_SAMPLE = 4  # questions answered for full sample-size credit

STRONG_AT = 75.0
DEVELOPING_AT = 50.0
HIGH_RELIABILITY_AT = 2.0
MEDIUM_RELIABILITY_AT = 1.0
CONFLICT_GAP = 25.0


def verification_for_source(data_source: str) -> EvidenceVerification:
    """Map a profile data_source to an evidence verification status."""
    return {
        "verified_official": EvidenceVerification.VERIFIED_OFFICIAL,
        "simulated": EvidenceVerification.SIMULATED,
    }.get(data_source, EvidenceVerification.STUDENT_REPORTED)


def graded_confidence(verification: EvidenceVerification, granularity_key: str) -> float:
    return round(BASE_CONFIDENCE[EvidenceType.GRADED] * VERIFICATION_FACTOR[verification]
                 * GRANULARITY_FACTOR[granularity_key], 3)


def diagnostic_confidence(answered: int, verification: EvidenceVerification, review_status: str) -> float:
    sample = min(1.0, answered / DIAGNOSTIC_FULL_SAMPLE)
    review = BANK_REVIEW_FACTOR.get(review_status, 0.7)
    return round(BASE_CONFIDENCE[EvidenceType.DIAGNOSTIC] * VERIFICATION_FACTOR[verification] * sample * review, 3)


def self_declared_confidence() -> float:
    return BASE_CONFIDENCE[EvidenceType.SELF_DECLARED]


def proficiency_for(score: float | None) -> Proficiency:
    if score is None:
        return Proficiency.UNKNOWN
    if score >= STRONG_AT:
        return Proficiency.STRONG
    if score >= DEVELOPING_AT:
        return Proficiency.DEVELOPING
    return Proficiency.WEAK


def reliability_for(total_confidence: float, types: set[EvidenceType]) -> Reliability:
    if total_confidence <= 0:
        return Reliability.NONE
    if total_confidence >= HIGH_RELIABILITY_AT and {EvidenceType.GRADED, EvidenceType.DIAGNOSTIC} <= types:
        return Reliability.HIGH
    if total_confidence >= MEDIUM_RELIABILITY_AT:
        return Reliability.MEDIUM
    return Reliability.LOW


def _weighted_mean(items: Sequence[SkillEvidence]) -> float | None:
    weight = sum(e.confidence for e in items)
    if weight <= 0:
        return None
    return sum(e.score * e.confidence for e in items) / weight  # type: ignore[operator]


def aggregate_skill(skill_id: str, skill_name: str, evidence: Iterable[SkillEvidence]) -> SkillProficiency:
    """Combine one skill's evidence into a proficiency estimate."""
    items = [e for e in evidence if e.skill_id == skill_id]
    # Topic rows decompose marks already counted in their course-level row, so
    # they are excluded here (no double counting) and used for topic analysis only.
    has_topic_rows = any(e.granularity is Granularity.TOPIC for e in items)
    objective = [
        e for e in items
        if e.evidence_type is not EvidenceType.SELF_DECLARED and e.score is not None
        and e.granularity is not Granularity.TOPIC
    ]
    graded = [e for e in objective if e.evidence_type is EvidenceType.GRADED]
    diagnostic = [e for e in objective if e.evidence_type is EvidenceType.DIAGNOSTIC]
    self_items = sorted((e for e in items if e.evidence_type is EvidenceType.SELF_DECLARED),
                        key=lambda e: (e.evidence_date or "", e.assessment_id))
    rating = self_items[-1].details.get("self_rating") if self_items else None

    mean = _weighted_mean(objective)
    score = round(mean, 2) if mean is not None else None
    total_conf = round(sum(e.confidence for e in objective), 3)
    reliability = reliability_for(total_conf, {e.evidence_type for e in objective})

    notes: list[str] = []
    if any(e.verification_status is EvidenceVerification.SIMULATED for e in objective):
        notes.append("Includes simulated sample data.")
    if graded and not has_topic_rows:
        notes.append("Graded evidence is course-level only; it does not show topic strengths or weaknesses.")
    if graded and diagnostic:
        g, d = _weighted_mean(graded), _weighted_mean(diagnostic)
        if g is not None and d is not None and abs(g - d) >= CONFLICT_GAP:
            notes.append(f"Graded ({g:.0f}%) and diagnostic ({d:.0f}%) evidence disagree by {abs(g - d):.0f} points.")
    if rating is not None:
        if score is None:
            notes.append(f"Self-rated {rating}/5, not yet supported by objective evidence.")
        elif rating >= 4 and score < DEVELOPING_AT:
            notes.append(f"Self-rated {rating}/5, but objective evidence shows {score:.0f}%.")
        elif rating <= 2 and score >= STRONG_AT:
            notes.append(f"Self-rated {rating}/5, but objective evidence shows {score:.0f}% (possible under-confidence).")

    latest_diag = sorted(diagnostic, key=lambda e: (e.evidence_date or "", e.assessment_id))
    level = latest_diag[-1].details.get("level_label") if latest_diag else None
    return SkillProficiency(
        skill_id=skill_id,
        skill_name=skill_name,
        score=score,
        proficiency=proficiency_for(score),
        reliability=reliability,
        objective_evidence_count=len(objective),
        graded_count=len(graded),
        diagnostic_count=len(diagnostic),
        total_confidence=total_conf,
        self_declared_rating=rating,
        diagnostic_level=level,
        notes=tuple(notes),
    )


def assessment_needs(
    skills: Sequence[SkillProficiency],
    diagnosable_skills: Iterable[str],
    weak_topics: Iterable[tuple[str, str]],
) -> list[AssessmentNeed]:
    """Where more assessment would most improve the evidence.

    ``weak_topics`` are (topic, source) pairs that were repeatedly weak.
    """
    diagnosable = set(diagnosable_skills)
    needs: list[AssessmentNeed] = []
    for s in skills:
        has_diag = s.diagnostic_count > 0
        if s.skill_id in diagnosable and not has_diag:
            needs.append(AssessmentNeed(s.skill_id, None, "No diagnostic evidence yet.",
                                        f"Take the {s.skill_name} diagnostic."))
        elif s.reliability is Reliability.LOW:
            action = f"Retake the {s.skill_name} diagnostic." if s.skill_id in diagnosable else \
                "Record more graded results for courses covering this skill."
            needs.append(AssessmentNeed(s.skill_id, None, "Evidence is thin (low reliability).", action))
        if s.self_declared_rating is not None and s.objective_evidence_count == 0 and s.skill_id not in diagnosable:
            needs.append(AssessmentNeed(s.skill_id, None, "Self-declared skill with no objective evidence.",
                                        "Add graded results or a project review to verify this claim."))
        if any("disagree" in n for n in s.notes):
            needs.append(AssessmentNeed(s.skill_id, None, "Graded and diagnostic evidence conflict.",
                                        "Take a fresh diagnostic to resolve the conflict."))
    for topic, source in weak_topics:
        needs.append(AssessmentNeed(None, topic, f"Repeatedly weak topic ({source.replace('_', ' ')}).",
                                    "Practise this topic, then re-assess it."))
    return needs


def group_by_skill(evidence: Iterable[SkillEvidence]) -> dict[str, list[SkillEvidence]]:
    grouped: dict[str, list[SkillEvidence]] = defaultdict(list)
    for e in evidence:
        grouped[e.skill_id].append(e)
    return grouped
