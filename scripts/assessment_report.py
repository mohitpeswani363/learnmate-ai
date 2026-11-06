"""Smart Assessment Engine: interactive diagnostic, simulated demo and report.

Usage:
    python scripts/assessment_report.py <student_id>                   # print the assessment report
    python scripts/assessment_report.py <student_id> --take <skill>    # take a diagnostic in the terminal
    python scripts/assessment_report.py DEMO-CSE-2Y --simulate-demo    # add SIMULATED diagnostics + topic marks
    python scripts/assessment_report.py <student_id> --json            # report as JSON (downstream contract)
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from learnmate.assessment import AssessmentService, report_to_dict, summarise_report  # noqa: E402
from learnmate.db import connect  # noqa: E402
from learnmate.profile import NotFoundError  # noqa: E402


def take(svc: AssessmentService, student_id: str, skill: str) -> None:
    session, q = svc.start_diagnostic(student_id, skill)
    while q is not None:
        print(f"\n[{q.skill_id} · {q.difficulty_label}] {q.stem}")
        for i, opt in enumerate(q.options):
            print(f"  {i + 1}. {opt}")
        raw = input("Your answer (number, or q to stop): ").strip().lower()
        if raw == "q":
            svc.abandon_diagnostic(session.id)
            print("Stopped. Nothing was recorded.")
            return
        if not raw.isdigit() or not 1 <= int(raw) <= len(q.options):
            print("Please enter one of the option numbers.")
            continue
        fb = svc.submit_answer(session.id, q.id, int(raw) - 1)
        print(("Correct. " if fb.is_correct else f"Not quite — answer {fb.correct_option + 1}. ") + fb.explanation)
        print(fb.message)
        q = fb.next_question
    for skill_id, res in svc.get_session_result(session.id).items():
        print(f"{skill_id}: {res.correct}/{res.answered} correct, score {res.score:g}, level {res.level_label}")


def simulate_demo(svc: AssessmentService, student_id: str) -> None:
    """Scripted answers for the SIMULATED demo student. Never use for a real student."""
    student = svc.profile.get_student(student_id)
    if student.data_source.value != "simulated":
        raise SystemExit("--simulate-demo only runs for simulated students.")
    scripts = {  # True = answer correctly
        "programming": [True, True, True, True, True, False],
        "data_structures": [True, True, True, False],
        "algorithms": [True, False],
        "mathematics": [True, True, False, False],
    }
    for skill, pattern in scripts.items():
        session, q = svc.start_diagnostic(student_id, skill, simulated=True)
        for ok in pattern:
            if q is None:
                break
            full = svc.bank.get(q.id)
            option = full.answer_index if ok else (full.answer_index + 1) % len(full.options)
            q = svc.submit_answer(session.id, q.id, option).next_question
        if q is not None:
            svc.abandon_diagnostic(session.id)
    record = svc.profile.get_academic_record(student_id)
    algo = next(s for s in record.subjects if s.subject.course_code == "CS2101")
    quiz, mid = algo.results[0], algo.results[1]
    svc.record_topic_breakdown(quiz.id, [("recurrences", 1, 4), ("sorting", 5, 6)], confirmed=True)
    svc.record_topic_breakdown(mid.id, [("recurrences", 3, 10), ("graph_algorithms", 8, 10), ("greedy", 6, 10)],
                               confirmed=True)
    print("Added SIMULATED diagnostic sessions and topic marks.")


def print_report(svc: AssessmentService, student_id: str) -> None:
    report = svc.generate_report(student_id)
    print(summarise_report(report))
    print("\nSKILLS (objective evidence only; self-ratings shown as claims)")
    for s in report.skills:
        score = f"{s.score:5.1f}" if s.score is not None else "  -  "
        claim = f"  claim {s.self_declared_rating}/5" if s.self_declared_rating else ""
        diag = f"  diag level: {s.diagnostic_level}" if s.diagnostic_level else ""
        print(f"  {s.skill_name:30} {score}  {s.proficiency.value:10} reliability {s.reliability.value:6}"
              f" (graded {s.graded_count}, diagnostic {s.diagnostic_count}){diag}{claim}")
        for note in s.notes:
            print(f"      - {note}")
    print("\nSUBJECTS")
    for sp in report.subjects:
        pcts = ", ".join(f"{p:g}%" for p in sp.valid_percentages) or "no results"
        print(f"  {sp.course_code} {sp.subject_name}: {pcts}  trend {sp.trend.value}")
        for t in sp.topics:
            flag = "  REPEATEDLY WEAK" if t.repeatedly_weak else ""
            print(f"      topic {t.topic}: {t.percentage:g}% over {t.assessments} assessment(s){flag}")
        for gap in sp.missing_data:
            print(f"      gap: {gap}")
    print("\nNEEDS MORE ASSESSMENT")
    for n in report.needs_more_assessment:
        target = n.skill_id or f"topic {n.topic}"
        print(f"  {target}: {n.reason} -> {n.suggested_action}")


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 1
    svc = AssessmentService(connect())
    student_id = argv[0]
    try:
        if "--take" in argv:
            take(svc, student_id, argv[argv.index("--take") + 1])
        elif "--simulate-demo" in argv:
            simulate_demo(svc, student_id)
            print_report(svc, student_id)
        elif "--json" in argv:
            print(json.dumps(report_to_dict(svc.generate_report(student_id)), indent=2))
        else:
            print_report(svc, student_id)
    except NotFoundError as exc:
        print(exc)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
