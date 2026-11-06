"""Competitive Programming Contest and Opportunity Engine (Module 11).

All contests come from data/opportunities.json, which is DEMO DATA. No network calls.

Usage:
    python scripts/contest_report.py --upcoming                          # sample contests that have not ended
    python scripts/contest_report.py --validate                          # check the seed file
    python scripts/contest_report.py <student_id> --setup                # create a coding profile (asks questions)
    python scripts/contest_report.py <student_id>                        # level estimate and ranked contests
    python scripts/contest_report.py <student_id> --roadmap              # contest roadmap for your level
    python scripts/contest_report.py <student_id> --save <contest_id>    # save a contest (reminders follow)
    python scripts/contest_report.py <student_id> --reminders            # reminders due now
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from learnmate.contests import LANGUAGES, ContestError, ContestService  # noqa: E402
from learnmate.db import connect  # noqa: E402
from learnmate.profile import NotFoundError, ProfileValidationError  # noqa: E402

CATS = (("recommended", "RECOMMENDED FOR YOU"), ("slightly_challenging", "SLIGHTLY CHALLENGING"),
        ("future_target", "FUTURE TARGET"), ("not_suitable", "NOT CURRENTLY SUITABLE"))


def setup(cs: ContestService, sid: str) -> None:
    print("Coding profile. Your answers are saved as self-declared.")
    lang = input(f"Preferred language {LANGUAGES}: ").strip() or None
    exp = input("Experience (none / tried / occasional / regular): ").strip() or "none"
    level = input("Level (complete_beginner / beginner / intermediate / advanced): ").strip() or "complete_beginner"
    print("Topic ids:", ", ".join(sorted(cs.topics)))
    topics = [t.strip() for t in input("Topics you know (comma-separated ids): ").split(",") if t.strip()]
    hours = input("Weekly practice hours (blank if unsure): ").strip()
    cs.save_profile(sid, language=lang, experience=exp, self_level=level, known_topics=topics,
                    weekly_practice_hours=float(hours) if hours else None, confirmed=True)
    print("Saved.")


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 1
    cs = ContestService(connect())
    try:
        if argv[0] == "--validate":
            print(f"{len(cs.repo.all())} contests loaded, {len(cs.repo.problems)} problems.")
            for p in cs.repo.problems:
                print("  -", p)
            return 0 if not cs.repo.problems else 2
        if argv[0] == "--upcoming":
            print(cs.repo.banner + "\n")
            for c in cs.upcoming():
                print(f"{c['start_ist']:<36} {c['name']:<58} {c['difficulty_label']:<18} [{c['availability']}]")
            print(f"\n{len(cs.past())} ended sample contests are not listed.")
            return 0
        sid, rest = argv[0], argv[1:]
        if "--setup" in rest:
            setup(cs, sid)
        elif "--roadmap" in rest:
            print(json.dumps(cs.roadmap(sid), indent=2, default=str))
        elif "--save" in rest:
            s = cs.save_contest(sid, rest[rest.index("--save") + 1])
            print(f"Saved {s['name']} [{s['availability']}]")
        elif "--reminders" in rest:
            due = cs.due_reminders(sid)
            print("\n".join(f"- {d['text']}" for d in due) or "No reminders due.")
        else:
            rec = cs.recommendations(sid)
            print(rec["banner"] + "\n")
            print(f"Estimated level: {rec['level_label']}")
            for line in rec["level_explanation"]:
                print("  " + line)
            if rec["discrepancy"]:
                print("  Note: " + rec["discrepancy"])
            for key, title in CATS:
                items = rec["categories"][key]
                print(f"\n{title} ({len(items)})")
                for m in items:
                    print(f"  {m['start_ist']}  {m['name']}  [score {m['score']}]")
                    for r in m["reasons"]:
                        print(f"      + {r}")
                    for c in m["concerns"]:
                        print(f"      ! {c}")
            print(f"\n{rec['method']} ({rec['excluded_ended']} ended contests excluded.)")
    except (ContestError, NotFoundError, ProfileValidationError) as exc:
        print(f"Error: {exc}")
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
