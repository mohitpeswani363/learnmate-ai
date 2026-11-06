"""Academic Rule Validation Engine from the command line.

Usage:
    python scripts/validate_plan.py <student_id> --plan <plan.json>      # validate a plan file
    python scripts/validate_plan.py <student_id> --roadmap [version]      # validate a saved roadmap

Plan file format (see examples/):
    {"plan_type": "registration", "target_semester": 4,
     "courses": [{"code": "CS2202", "action": "register", "semester": 4, "credits": 4.0}],
     "tasks": [], "sessions": [], "week_start": null}
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from learnmate.db import connect  # noqa: E402
from learnmate.profile import NotFoundError  # noqa: E402
from learnmate.roadmap import RoadmapService  # noqa: E402
from learnmate.rules import (  # noqa: E402
    AcademicPlan,
    CourseAction,
    PlannedCourse,
    PlannedSession,
    PlannedTask,
    Verdict,
    build_student_facts,
)


def load_plan(path: str, student_id: str) -> AcademicPlan:
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    return AcademicPlan(
        student_id, raw.get("plan_type", "registration"), raw.get("target_semester"),
        tuple(PlannedCourse(c["code"], CourseAction(c.get("action", "register")), c.get("semester"),
                            c.get("credits"), c.get("title")) for c in raw.get("courses", [])),
        tuple(PlannedTask(t["id"], t["minutes"], t.get("topic_id"), t.get("skill_id"), t.get("course_code"),
                          t.get("label", "")) for t in raw.get("tasks", [])),
        tuple(PlannedSession(s["task_id"], s["date"], s["minutes"], s.get("time_of_day"), s.get("start"),
                             s.get("end"), s.get("label", "")) for s in raw.get("sessions", [])),
        raw.get("week_start"),
    )


def print_report(report) -> None:
    icon = {Verdict.VALID: "OK ", Verdict.INVALID: "XX ", Verdict.NEEDS_VERIFICATION: "?? "}
    print(f"RESULT: {report.verdict.value}   ({report.engine_version}, {len(report.checks)} checks)")
    if report.credit_summary.get("applies"):
        cs = report.credit_summary
        print(f"Credits: proposed {cs['proposed_credits']:g}; limit {cs.get('limit')} "
              f"({'verified' if cs.get('limit_verified') else 'not verified'}); "
              f"remaining capacity {cs.get('remaining_capacity')}")
    if report.schedule_summary.get("applies"):
        ss = report.schedule_summary
        print(f"Schedule: {ss['total_minutes']} of {ss['available_minutes']} min; busiest day "
              f"{ss['busiest_day']} ({ss['max_day_minutes']} min, limit {ss['daily_limit']})")
    print()
    for c in report.checks:
        print(f"{icon[c.verdict]}[{c.category.value:13}] {c.target}: {c.reason}")
        if c.alternative and c.verdict is not Verdict.VALID:
            print(f"      -> {c.alternative}")
    print("\nRules considered: " + ", ".join(report.evaluated_rules))


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print(__doc__)
        return 1
    svc = RoadmapService(connect())
    sid = argv[0]
    try:
        if argv[1] == "--plan":
            facts = build_student_facts(svc.profile, sid, svc.assessment)
            report = svc.rule_validator.engine.validate(load_plan(argv[2], sid), facts)
        elif argv[1] == "--roadmap":
            versions = {r.version: r for r in svc.list_roadmaps(sid)}
            if not versions:
                print("No saved roadmaps.")
                return 1
            rm = versions[int(argv[2]) if len(argv) > 2 else max(versions)]
            print(f"Validating {rm.roadmap_code} against current data...\n")
            content = {**rm.content, "student_id": sid, "week_start": rm.week_start}
            report = svc.rule_validator.report_for(content, sid)
        else:
            print(__doc__)
            return 1
    except NotFoundError as exc:
        print(exc)
        return 1
    print_report(report)
    return {Verdict.VALID: 0, Verdict.NEEDS_VERIFICATION: 2, Verdict.INVALID: 3}[report.verdict]


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
