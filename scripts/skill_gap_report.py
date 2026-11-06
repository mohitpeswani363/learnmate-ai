"""Skill Gap Analyzer report.

Usage:
    python scripts/skill_gap_report.py <student_id>                        # uses the student's career interests
    python scripts/skill_gap_report.py <student_id> --goals ai_ml data_science
    python scripts/skill_gap_report.py <student_id> --explain <skill_id>   # full priority breakdown
    python scripts/skill_gap_report.py <student_id> --json                 # contract for the Roadmap Generator
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from learnmate.db import connect  # noqa: E402
from learnmate.profile import NotFoundError  # noqa: E402
from learnmate.skill_gap import SkillGapService, gap_report_to_dict  # noqa: E402


def print_report(report) -> None:
    goals = ", ".join(f"#{g['priority']} {g['label']}" for g in report.goals) or "none"
    hours = f"{report.weekly_study_hours:g} h/week" if report.weekly_study_hours else "not provided"
    print(f"Goals: {goals}   |   Study time: {hours}   |   High-priority slots: {report.high_priority_capacity}")
    print(f"Input fingerprint: {report.input_fingerprint}")
    print(f"\n{report.disclaimer}\n")
    for note in report.notes:
        print(f"Note: {note}")
    current_tier = None
    for g in report.gaps:
        if g.tier != current_tier:
            current_tier = g.tier
            print(f"\n== {g.tier.value.replace('_', ' ').upper()} ==")
        rank = f"{g.rank:>2}." if g.rank else "  -"
        gap = f"gap ~{g.gap:.0f}" if g.gap is not None else "gap unknown"
        print(f"{rank} {g.skill_name:30} {g.status.value:21} target {g.required_score:.0f} ({g.required_level}), "
              f"current {g.current_display}, {gap}, reliability {g.reliability}, priority {g.priority_score:.3f}")
        for reason in g.reasons:
            print(f"      - {reason}")
        if g.prerequisites and g.tier.value != "not_needed":
            print(f"      prerequisites: {', '.join(f'{p.skill_name} ({p.status})' for p in g.prerequisites)}")
    print("\nSummary")
    for label, ids in (("Strong", report.strong_skills), ("Weak", report.weak_skills),
                       ("Missing evidence", report.missing_skills), ("Unconfirmed", report.unconfirmed_skills),
                       ("High priority", report.high_priority), ("Medium priority", report.medium_priority),
                       ("Later", report.later)):
        print(f"  {label:18} {', '.join(ids) or '-'}")


def explain(report, skill_id: str) -> None:
    g = report.gap(skill_id)
    if g is None:
        print(f"{skill_id} is not required by the selected goals or current courses.")
        return
    print(f"{g.skill_name}: priority {g.priority_score:.4f}, tier {g.tier.value}, rank {g.rank}")
    print(f"{'component':24}{'value':>8}{'weight':>8}{'points':>9}  explanation")
    for c in g.components:
        print(f"{c.name:24}{c.value:8.3f}{c.weight:8.2f}{c.contribution:9.4f}  {c.explanation}")
    print("Required by: " + "; ".join(f"{s.label} ({s.relevance}, {s.level})" for s in g.requirement_sources))


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 1
    svc = SkillGapService(connect())
    goals = None
    if "--goals" in argv:
        goals = [a for a in argv[argv.index("--goals") + 1:] if not a.startswith("--")]
    try:
        report = svc.analyse(argv[0], goals)
    except (NotFoundError, ValueError) as exc:
        print(exc)
        return 1
    if "--json" in argv:
        print(json.dumps(gap_report_to_dict(report), indent=2))
    elif "--explain" in argv:
        explain(report, argv[argv.index("--explain") + 1])
    else:
        print_report(report)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
