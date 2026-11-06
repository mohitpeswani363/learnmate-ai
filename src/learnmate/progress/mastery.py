"""Deterministic mastery rules.

=====================  ===================================================================
Status                 Requires
=====================  ===================================================================
Not assessed           no graded or diagnostic evidence (course completion alone does
                       NOT count; nor do self-ratings, projects or watched videos)
Beginner               objective score < 50
Developing             50 <= score < 70, or any score >= 50 with LOW reliability
                       (thin evidence is capped here)
Proficient             score >= 70 with medium or high reliability
Demonstrated mastery   score >= 85 with medium or high reliability AND a hard check:
                       the advanced diagnostic level passed, or at least two graded
                       results of 85% or more
=====================  ===================================================================
"""

from __future__ import annotations

from .models import MasteryDecision, MasteryInput, MasteryStatus

BEGINNER_BELOW = 50.0
PROFICIENT_AT = 70.0
MASTERY_AT = 85.0
MASTERY_DIAGNOSTIC_LEVEL = 3
MASTERY_GRADED_RESULTS = 2


def decide_mastery(m: MasteryInput) -> MasteryDecision:
    evidence = {"score": m.score, "reliability": m.reliability, "graded": m.graded_count,
                "diagnostic": m.diagnostic_count, "diagnostic_level_passed": m.diagnostic_level_passed,
                "graded_results_85_plus": m.high_graded_results, "simulated": m.simulated}
    completion = (" Completed course(s) " + ", ".join(m.completed_courses) + " are recorded, but completion alone is "
                  "not counted as proficiency.") if m.completed_courses else ""
    sim = " Based on simulated sample data." if m.simulated else ""

    if m.score is None or (m.graded_count + m.diagnostic_count) == 0:
        return MasteryDecision(m.skill_id, m.skill_name, MasteryStatus.NOT_ASSESSED, None, "none",
                               "No graded or diagnostic evidence yet." + completion, m.completed_courses, evidence,
                               "No graded or diagnostic evidence yet.")
    s = m.score
    confident = m.reliability in ("medium", "high")
    if s < BEGINNER_BELOW:
        status, why = MasteryStatus.BEGINNER, f"Objective score {s:.0f}% is below {BEGINNER_BELOW:.0f}%."
    elif not confident:
        status = MasteryStatus.DEVELOPING
        why = f"Score {s:.0f}%, but evidence is thin ({m.reliability} reliability), so it is capped at Developing."
    elif s < PROFICIENT_AT:
        status, why = MasteryStatus.DEVELOPING, f"Objective score {s:.0f}% is between {BEGINNER_BELOW:.0f}% and {PROFICIENT_AT:.0f}%."
    elif s >= MASTERY_AT and (m.diagnostic_level_passed >= MASTERY_DIAGNOSTIC_LEVEL
                              or m.high_graded_results >= MASTERY_GRADED_RESULTS):
        status = MasteryStatus.DEMONSTRATED_MASTERY
        proof = ("passed the advanced diagnostic level" if m.diagnostic_level_passed >= MASTERY_DIAGNOSTIC_LEVEL
                 else f"{m.high_graded_results} graded results of {MASTERY_AT:.0f}% or more")
        why = f"Score {s:.0f}% with {m.reliability} reliability, and {proof}."
    else:
        status = MasteryStatus.PROFICIENT
        why = f"Score {s:.0f}% with {m.reliability} reliability."
        if s >= MASTERY_AT:
            why += (" Demonstrated mastery also needs the advanced diagnostic level or two graded results of "
                    f"{MASTERY_AT:.0f}%+.")
    return MasteryDecision(m.skill_id, m.skill_name, status, round(s, 2), m.reliability, why + completion + sim,
                           m.completed_courses, evidence, why)
