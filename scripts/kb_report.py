"""Print a human-readable report of the Institute Knowledge Base.

Usage:
    python scripts/kb_report.py            # full report
    python scripts/kb_report.py CS2101     # one course with provenance
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from learnmate.knowledge_base import (  # noqa: E402
    get_academic_rules,
    get_all_courses,
    get_course_by_code,
    get_courses_by_skill,
    get_default_knowledge_base,
    get_prerequisites,
    validate_course_data,
)


def show_course(code: str) -> int:
    course = get_course_by_code(code)
    if course is None:
        print(f"Course {code!r} not found.")
        return 1
    p = course.provenance
    print(f"{course.code} — {course.title}")
    print(f"  Department     : {course.department}")
    print(f"  Credits        : {course.credits} (L-T-P {course.ltp}) "
          f"[{'verified' if p.credits_verified else 'NOT verified'}]")
    print(f"  Semester       : {course.semester}   Category: {course.category}")
    print(f"  Prerequisites  : {get_prerequisites(course.code).summary}")
    print(f"  Skills         : {', '.join(course.skills_covered) or '-'}")
    print(f"  Description    : {course.description or '(not available from source)'}")
    print(f"  Source         : {p.source_id} — {p.source_url}")
    print(f"  Last verified  : {p.last_verified}   Status: {p.verification_status.value}")
    for note in p.notes:
        print(f"  Note           : {note}")
    if course.missing_fields:
        print(f"  INCOMPLETE     : missing {', '.join(course.missing_fields)}")
    return 0


def full_report() -> int:
    kb = get_default_knowledge_base()
    courses = get_all_courses()
    print(f"Data folder: {kb.data_dir}\n")
    print(f"COURSES ({len(courses)})")
    for c in courses:
        flag = "" if c.is_complete else "  [incomplete]"
        print(f"  S{c.semester}  {c.code:7} {c.credits:>4}  {c.provenance.verification_status.value:18} {c.title}{flag}")

    rules = get_academic_rules()
    print(f"\nACADEMIC RULES ({len(rules)})")
    for r in rules:
        print(f"  {r.rule_id:26} clause {r.clause:14} {r.verification_status.value}")
        print(f"      {r.description}")

    print("\nSKILL COVERAGE")
    for s in kb.get_skills():
        codes = [c.code for c in get_courses_by_skill(s.id)]
        print(f"  {s.name:32} {', '.join(codes) or '(no institute course mapped)'}")

    report = validate_course_data()
    print(f"\nVALIDATION: {len(report.errors)} error(s), {len(report.warnings)} warning(s), "
          f"{len(report.rejected_ids)} rejected")
    for issue in report.issues:
        print(f"  [{issue.severity.upper():7}] {issue.record_id:8} {issue.code}: {issue.message}")
    return 0 if report.is_valid else 2


if __name__ == "__main__":
    sys.exit(show_course(sys.argv[1]) if len(sys.argv) > 1 else full_report())
