"""Personalised Roadmap Generator.

Usage:
    python scripts/roadmap_report.py <student_id> --generate          # build, validate and save a new version
    python scripts/roadmap_report.py <student_id> --show [version]    # print a saved roadmap (latest by default)
    python scripts/roadmap_report.py <student_id> --publish <version> # make it the active plan (asks to confirm)
    python scripts/roadmap_report.py <student_id> --list              # all saved versions
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from learnmate.db import connect  # noqa: E402
from learnmate.profile import ConfirmationRequiredError, NotFoundError  # noqa: E402
from learnmate.roadmap import RoadmapBlockedError, RoadmapError, RoadmapService  # noqa: E402


def show(rm) -> None:
    c = rm.content
    print(f"{rm.roadmap_code}  [{rm.status.value}]  week of {rm.week_start}  created {rm.created_at}")
    print(f"Profile version {rm.profile_version}  |  input fingerprint {rm.input_fingerprint}")
    if rm.data_is_simulated:
        print("NOTE: built from SIMULATED sample data.")
    b = c["schedule"]["budget"]
    print(f"\nTIME: {rm.weekly_minutes_scheduled} of {rm.weekly_minutes_available} min scheduled "
          f"(academic {b['academic_minutes']}, placement {b['placement_minutes']}, revision {b['revision_minutes']}, "
          f"buffer {b['buffer_minutes']}). {b['reason']}")

    print("\nSUBJECT FOCUS")
    for f in c["focus"]:
        marks = f"recent {f['recent_percentage']:.0f}%" if f["recent_percentage"] is not None else "no marks yet"
        print(f"  {f['rank']}. {f['course_code']} {f['subject_name']} — {f['priority']} (score {f['focus_score']:.2f}, {marks})")
        print(f"     {f['explanation']}")
        print(f"     Weightage: {f['weightage_note']}")

    print("\nTASKS")
    for t in c["tasks"]:
        e = t["explanation"]
        r = t["resource"]
        link = f" <{r['url']}>" if r["url"] else ""
        print(f"  [{t['id']}] {t['priority'].upper():6} {t['subject_or_skill']} → {t['topic']} ({t['estimated_minutes']} min)")
        print(f"        Study:    {t['what_to_study']}")
        print(f"        Practice: {t['practice_activity']}")
        print(f"        Resource: {r['title']}{link}  — {r['why']}")
        print(f"        Done when: {t['completion_criteria']}")
        print(f"        Why: {e['why_important']} {e['why_now']}")
        print(f"        Marks: {e['marks_influence']}")
        print(f"        Expect: {e['expected_improvement']}")

    print("\nWEEK")
    for d in c["schedule"]["days"]:
        mins = sum(s["minutes"] for s in d["sessions"])
        flag = "" if d["available"] else " (unavailable)"
        exams = f"  EXAM: {', '.join(d['exams'])}" if d["exams"] else ""
        print(f"  {d['weekday'].capitalize():9} {d['date']}  {mins:>3} min{flag}{exams}")
        for s in d["sessions"]:
            when = f"{s['time_of_day']}: " if s["time_of_day"] else ""
            print(f"      - {when}{s['title']} ({s['minutes']} min) [{s['task_id']}]")
    print("\nTIME BY SUBJECT/SKILL")
    for name, mins in c["schedule"]["allocation_by_subject"].items():
        print(f"  {name:45} {mins:>4} min")

    print("\nCOURSE RECOMMENDATIONS")
    for r in c["course_recommendations"]:
        print(f"  {r['kind']:12} {r['course_code']} {r['title']} (semester {r['semester']})")
        print(f"      {r['reason']}")
        for n in r["rule_notes"]:
            print(f"      ! {n}")
    print("\nNOTES")
    for n in c["notes"]:
        print(f"  - {n}")
    verdict = rm.validation.get("verdict") or ("VALID" if rm.passed_validation else "INVALID")
    print(f"\nVALIDATION ({rm.validation['validator']}): {verdict}")
    for i in rm.validation["issues"]:
        print(f"  {i['severity']}: {i['code']} {i['message']}")


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print(__doc__)
        return 1
    svc = RoadmapService(connect())
    sid, cmd = argv[0], argv[1]
    try:
        if cmd == "--generate":
            show(svc.generate(sid))
        elif cmd == "--list":
            for rm in svc.list_roadmaps(sid):
                print(f"v{rm.version:<3} {rm.roadmap_code:24} {rm.status.value:11} week {rm.week_start}  "
                      f"{rm.weekly_minutes_scheduled}/{rm.weekly_minutes_available} min  {rm.created_at}")
        elif cmd in ("--show", "--publish"):
            versions = {rm.version: rm for rm in svc.list_roadmaps(sid)}
            if not versions:
                print("No roadmaps yet. Use --generate.")
                return 1
            v = int(argv[2]) if len(argv) > 2 else max(versions)
            rm = versions[v]
            if cmd == "--show":
                show(rm)
            else:
                try:
                    svc.publish(rm.id)
                except ConfirmationRequiredError as exc:
                    p = exc.preview
                    print(f"This replaces your active roadmap {p.before['roadmap']} with {p.after['roadmap']}.")
                    if input("Replace it? [y/N] ").strip().lower() != "y":
                        print("Not changed.")
                        return 1
                    svc.publish(rm.id, confirmed=True)
                print(f"{rm.roadmap_code} is now your active roadmap.")
        else:
            print(__doc__)
            return 1
    except (RoadmapBlockedError, RoadmapError, NotFoundError) as exc:
        print(exc)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
