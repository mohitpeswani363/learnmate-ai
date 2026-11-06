"""Create the SIMULATED demo student used during development.

Every record is labelled ``simulated``. Marks and grades here are invented
sample values for testing the pipeline and must never be presented as a real
student's performance.

Weekly study hours are deliberately left empty: the project requires the
student's actual figure. Set it with:
    python scripts/profile_report.py DEMO-CSE-2Y --set-hours <hours>

Usage:
    python scripts/seed_demo_student.py [--reset]
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from learnmate.db import connect, default_db_path  # noqa: E402
from learnmate.profile import StudentProfileService  # noqa: E402

DEMO_ID = "DEMO-CSE-2Y"
SIM = "simulated"


def seed(service: StudentProfileService) -> None:
    service.create_student(
        DEMO_ID, "Demo Student (simulated)", academic_year=2, current_semester=3, consent=True,
        career_objective="Secure a software engineering internship, then a placement offer.",
        weekly_study_hours=None, data_source=SIM,
    )
    service.set_career_interests(DEMO_ID, ["software_engineering", "ai_ml"], data_source=SIM)
    service.set_learning_preferences(
        DEMO_ID, preferred_formats=["practice_problems", "hands_on_projects"], preferred_study_times=["evening"],
        session_length_minutes=60, pace="steady", data_source=SIM,
        constraints_note="Simulated: lab sessions most weekday afternoons.",
    )

    # Completed first-year courses with simulated grades.
    for code, grade in (("CS1101", "BB"), ("MA1101", "BC"), ("HS1101", "AB"), ("CS1201", "BC"), ("MA1201", "CC")):
        service.register_subject(DEMO_ID, code, completion_status="completed", previous_grade=grade, data_source=SIM)

    # Current semester (3) courses with simulated in-semester marks.
    algo = service.register_subject(DEMO_ID, "CS2101", data_source=SIM)
    dlco = service.register_subject(DEMO_ID, "CS2102", data_source=SIM)
    disc = service.register_subject(DEMO_ID, "CS2104", data_source=SIM)
    marks = [
        (algo.id, "quiz", 6, 10, "2026-08-21", "Quiz 1"),
        (algo.id, "mid_semester", 17, 30, "2026-09-24", None),
        (algo.id, "assignment", 18, 20, "2026-10-10", "Assignment 2"),
        (dlco.id, "quiz", 8, 10, "2026-08-28", "Quiz 1"),
        (dlco.id, "mid_semester", 22, 30, "2026-09-26", None),
        (disc.id, "mid_semester", 13, 30, "2026-09-25", None),
    ]
    for sid, a_type, got, out_of, when, label in marks:
        service.add_assessment_result(sid, a_type, got, out_of, assessment_date=when, assessment_label=label,
                                      data_source=SIM, source_note="Simulated sample data")

    service.add_challenge(DEMO_ID, "academics_placement_balance",
                          "Struggles to fit coding practice around semester labs and assignments.",
                          severity="high", data_source=SIM)
    service.add_challenge(DEMO_ID, "subject_weakness", "Finds proofs in discrete mathematics difficult.",
                          severity="medium", related_course_code="CS2104", data_source=SIM)
    service.add_goal(DEMO_ID, "Be interview-ready for summer internship applications", priority=1, data_source=SIM)


def main() -> int:
    conn = connect()
    service = StudentProfileService(conn)
    exists = conn.execute("SELECT 1 FROM student WHERE student_id = ?", (DEMO_ID,)).fetchone()
    if exists:
        if "--reset" not in sys.argv:
            print(f"{DEMO_ID} already exists in {default_db_path()}. Use --reset to recreate it.")
            return 0
        service.delete_student(DEMO_ID, confirmed=True)
    seed(service)
    print(f"Seeded simulated demo student {DEMO_ID} into {default_db_path()}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
