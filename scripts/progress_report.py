"""Progress, Mastery and Adaptation Engine (Module 9, supporting extension).

Usage:
    python scripts/progress_report.py <student_id>                     # dashboard summary
    python scripts/progress_report.py <student_id> --history <skill>   # evidence + mastery history for one skill
    python scripts/progress_report.py <student_id> --events            # adaptation events
    python scripts/progress_report.py <student_id> --check             # run the adaptation pipeline (proposes only)
    python scripts/progress_report.py <student_id> --accept <id>       # accept a proposal (asks to confirm)
    python scripts/progress_report.py <student_id> --decline <id>      # keep the current plan
    python scripts/progress_report.py <student_id> --json              # dashboard data as JSON
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from learnmate.db import connect  # noqa: E402
from learnmate.profile import ConfirmationRequiredError, NotFoundError  # noqa: E402
from learnmate.progress import ProgressError, ProgressService  # noqa: E402
from learnmate.roadmap import RoadmapError  # noqa: E402


def dashboard(svc: ProgressService, sid: str) -> None:
    d = svc.dashboard(sid)
    if d["data_is_simulated"]:
        print("NOTE: SIMULATED sample data.")
    print(d["scope_note"])
    print(d["completion_note"])
    print("\nNEXT STEP:", d["next_action"]["text"], f"({d['next_action']['why']})")
    print("\nMASTERY", ", ".join(f"{k.replace('_', ' ')} {v}" for k, v in d["mastery_counts"].items()))
    for s in d["skill_progress"]:
        was = f" (was {s['previous_status']})" if s["previous_status"] and s["previous_status"] != s["status"] else ""
        print(f"  {s['skill_name']:<28} {s['status_label']:<22}{was}  {s['reason']}")
    print("\nSUBJECTS")
    for s in d["subject_progress"]:
        ch = f"{s['change_since_first']:+g} pts since first" if s["change_since_first"] is not None else "-"
        latest = f"{s['latest']:g}%" if s["latest"] is not None else "n/a"
        print(f"  {s['course_code']} latest {latest}, {ch}, trend {s['trend']}")
    print("\nCOURSE COMPLETION (not mastery)")
    for c in d["course_completion"]:
        print(f"  {c['course_code']}: {c['status']}")
    print("\nWEEKLY ACTIVITY")
    for w in d["weekly_activity"]:
        print(f"  {w['week_start']}: {w['tasks_done']} done, {w['tasks_missed']} missed, {w['minutes_done']} min, "
              f"{w['results_added']} results, {w['diagnostics']} diagnostics")
    c = d["consistency"]
    print(f"  Active {c['active_weeks_last_4']}/{c['of']} recent weeks, streak {c['current_streak_weeks']}.")
    print(f"\nPENDING TASKS ({d['active_roadmap'] or 'no active roadmap'})")
    for t in d["pending_tasks"]:
        print(f"  {t['task_id']} {t['title']} ({t['minutes']} min) [{t['status']}]")
    if d["open_proposal"]:
        print(f"\nOpen adaptation proposal #{d['open_proposal']}: run --check to see it.")


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 1
    sid, rest = argv[0], argv[1:]
    svc = ProgressService(connect())
    try:
        if "--history" in rest:
            skill = rest[rest.index("--history") + 1]
            for e in svc.evidence_history(sid, skill):
                prev = f" prev {e.previous_score:g}%" if e.previous_score is not None else ""
                print(f"{e.date or '(no date)':<10} {e.family:<28} {e.score:6.1f}%{prev:<12} {e.change:<9} attempt {e.attempt} "
                      f"[{e.source}] {e.ref} ({e.status})")
            print("\nMastery history:")
            for m in svc.mastery_history(sid, skill):
                print(f"  {m.recorded_at[:16]} {m.status.label:<22} {m.score} ({m.reliability}) via {m.trigger}: {m.reason}")
        elif "--events" in rest:
            svc.detect_events(sid)
            for e in svc.list_events(sid):
                print(f"#{e.id} {e.event_type.value:<24} {e.status:<10} {e.source_ref:<32} {e.details.get('summary', '')}")
        elif "--check" in rest:
            r = svc.check_for_adaptation(sid)
            print("\n".join(r["steps"]))
            print("\n" + r["message"])
            if r["status"] == "proposed":
                print(f"\nAccept with: --accept {r['proposal'].id}   Keep current plan: --decline {r['proposal'].id}")
        elif "--accept" in rest:
            pid = int(rest[rest.index("--accept") + 1])
            try:
                svc.accept_proposal(pid)
            except ConfirmationRequiredError as e:
                print("This replaces your active plan (the old version is kept):", e.preview.before, "->", e.preview.after)
                if input("Type 'yes' to confirm: ").strip().lower() != "yes":
                    print("Nothing changed.")
                    return 0
            rm = svc.accept_proposal(pid, confirmed=True)
            print(f"{rm.roadmap_code} is now active.")
        elif "--decline" in rest:
            svc.decline_proposal(int(rest[rest.index("--decline") + 1]))
            print("Kept your current plan.")
        elif "--json" in rest:
            print(json.dumps(svc.dashboard(sid), indent=2, default=str))
        else:
            dashboard(svc, sid)
    except (NotFoundError, ProgressError, RoadmapError) as exc:
        print(f"Error: {exc}")
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
