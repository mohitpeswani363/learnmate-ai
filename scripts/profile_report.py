"""Print a student's profile and subject-wise academic record.

Usage:
    python scripts/profile_report.py <student_id>
    python scripts/profile_report.py <student_id> --set-hours <hours>   # asks for confirmation
    python scripts/profile_report.py <student_id> --export              # full JSON of stored data
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from learnmate.db import connect  # noqa: E402
from learnmate.profile import ConfirmationRequiredError, NotFoundError, StudentProfileService  # noqa: E402


def report(service: StudentProfileService, student_id: str) -> None:
    record = service.get_academic_record(student_id)
    st = record.student
    completeness = service.get_profile_completeness(student_id)
    print(f"{st.display_name}  [{st.student_id}]  — {st.data_source.label}")
    print(f"  {st.programme}, {st.institute}")
    print(f"  Year {st.academic_year}, semester {st.current_semester}")
    print(f"  Career objective : {st.career_objective or '(not set)'}")
    hours = f"{st.weekly_study_hours:g} h/week" if st.weekly_study_hours else "NOT PROVIDED (ask the student)"
    print(f"  Weekly study time: {hours}")
    interests = ", ".join(g.title for g in service.get_career_interests(student_id)) or "(none)"
    print(f"  Career interests : {interests}")
    print(f"  Profile complete : {'yes' if completeness.complete else 'no — missing ' + ', '.join(completeness.missing)}")

    print("\nSUBJECT-WISE RECORD")
    for sr in record.subjects:
        s = sr.subject
        credits = f"{s.official_credits:g} cr (official{', verified' if s.official_credits_verified else ''})" \
            if s.official_credits is not None else "no official credits"
        flag = "" if s.credits_flag.value == "ok" else f"  ⚠ credits {s.credits_flag.value}"
        grade = f"  grade {s.previous_grade} ({s.previous_grade_source.label})" if s.previous_grade else ""
        print(f"  S{s.semester} {s.course_code} {s.subject_name} — {credits}, {s.completion_status.value}"
              f"{grade}{flag}  [{s.data_source.label}]")
        for r in sr.results:
            label = f" {r.assessment_label}" if r.assessment_label else ""
            print(f"      {r.assessment_date or '----------'}  {r.assessment_type.value}{label}: "
                  f"{r.obtained_marks:g}/{r.max_marks:g} = {r.percentage:.2f}%  [{r.data_source.label}]")
        if sr.results:
            got, out_of = sr.unweighted_marks  # type: ignore[misc]
            print(f"      Entered so far: {got:g}/{out_of:g} ({sr.unweighted_percentage:.2f}%, unweighted, not a grade)")
            print(f"      Weighted score: {sr.weighted_score.reason}")
    print(f"\n  Verified official credits registered: {record.verified_official_credits_registered:g}")
    print(f"  Verified official credits completed : {record.verified_official_credits_completed:g}")
    pending = record.subjects_needing_credit_verification
    print(f"  Credits needing verification        : {', '.join(pending) or 'none'}")

    challenges = service.list_challenges(student_id, include_resolved=False)
    if challenges:
        print("\nCHALLENGES")
        for c in challenges:
            course = f" ({c.related_course_code})" if c.related_course_code else ""
            print(f"  [{c.severity.value}] {c.category.value}{course}: {c.description}")


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 1
    service = StudentProfileService(connect())
    student_id = argv[0]
    try:
        if "--set-hours" in argv:
            hours = float(argv[argv.index("--set-hours") + 1])
            try:
                service.set_weekly_study_hours(student_id, hours)
            except ConfirmationRequiredError as exc:
                p = exc.preview
                print(f"Change weekly_study_hours: {p.before['weekly_study_hours']} -> {p.after['weekly_study_hours']}")
                if input("Save this change? [y/N] ").strip().lower() != "y":
                    print("Not saved.")
                    return 1
                service.set_weekly_study_hours(student_id, hours, confirmed=True)
                print("Saved.")
        if "--export" in argv:
            print(json.dumps(service.export_student_data(student_id), indent=2))
        else:
            report(service, student_id)
    except NotFoundError as exc:
        print(exc)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
