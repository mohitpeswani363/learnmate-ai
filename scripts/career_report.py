"""Career, Soft Skills and Resume Intelligence (Module 10).

Usage:
    python scripts/career_report.py --domains                          # list career domains
    python scripts/career_report.py --domain finance                   # one domain's skill mapping
    python scripts/career_report.py --compare software_engineering consulting
    python scripts/career_report.py <student_id> --roadmap             # preview the career roadmap
    python scripts/career_report.py <student_id> --progress            # career readiness indicators
    python scripts/career_report.py <student_id> --resume [domain]     # resume draft (Markdown)
    python scripts/career_report.py <student_id> --match jd.txt        # match a job description file
    python scripts/career_report.py <student_id> --export              # all career data as JSON
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from learnmate.career import CareerError, CareerService, ResumeError  # noqa: E402
from learnmate.db import connect  # noqa: E402
from learnmate.profile import NotFoundError  # noqa: E402
from learnmate.roadmap import RoadmapBlockedError  # noqa: E402


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 1
    cs = CareerService(connect())
    try:
        if argv[0] == "--domains":
            for c in cs.explorer.categories():
                print(f"\n{c['label']}")
                for d in c["domains"]:
                    print(f"  {d['id']:<28} {d['label']}")
            return 0
        if argv[0] == "--domain":
            p = cs.explorer.profile(argv[1])
            print(f"{p['label']}: {p['summary']}\n{p['disclaimer']}\n")
            for title, key in (("Technical", "technical_skills"), ("Business/professional", "business_skills"),
                               ("Exam", "exam_skills")):
                for s in p[key]:
                    print(f"  [{title}] {s['name']} ({s['level']}, {s['relevance']}): {s['why']}")
            for s in p["soft_skills"]:
                print(f"  [Soft] {s['name']}: {s['why']}")
            print("\nProjects:", "; ".join(x["title"] for x in p["projects"]))
            print("IIT Patna courses (verified KB):", ", ".join(c["code"] for c in p["iitp_courses"]) or "none")
            print("Mandatory qualifications:", p["mandatory_qualifications"] or "none stored.", p["qualifications_note"])
            return 0
        if argv[0] == "--compare":
            c = cs.explorer.compare(argv[1:])
            print("Shared:", ", ".join(c["shared_skills"]) or "none")
            for d, names in c["distinct"].items():
                print(f"Only {d}:", ", ".join(names))
            return 0
        sid, rest = argv[0], argv[1:]
        if "--roadmap" in rest:
            r = cs.preview_roadmap(sid)
            print(r["disclaimer"])
            print("Learn first:", "; ".join(f"{s['name']} ({s['why']})" for s in r["skills_first"]))
            for ph in r["learning_sequence"]:
                print(f"\n{ph['title']}")
                for s in ph["skills"]:
                    print(f"  {s['name']:<30} to {s['target_level']:<12} ~{s['estimated_hours']} h  weeks {s['weeks']}")
                for p in ph["projects"]:
                    print(f"  BUILD {p['title']:<24} ~{p['estimated_hours']} h  weeks {p['weeks']}")
            print("\n" + r["timeline"]["basis"])
        elif "--progress" in rest:
            cp = cs.career_progress(sid)
            for d in cp["domains"]:
                print(f"\n{d['label']}")
                for i in d["indicators"]:
                    print(f"  {i['label']}: {i['value']}{'%' if i['percent'] else ' of ' + str(i['of'])}")
            print("\nNext:", cp["next_action"]["text"])
            print(cp["note"])
        elif "--resume" in rest:
            i = rest.index("--resume")
            domain = rest[i + 1] if len(rest) > i + 1 else None
            d = cs.resume.build(sid, domain=domain)
            print(d["markdown"])
            print("Needs your input:\n  " + "\n  ".join(d["requests"]))
            print(f"Completeness {d['completeness']['score']}% ({d['completeness']['note']})")
        elif "--match" in rest:
            text = Path(rest[rest.index("--match") + 1]).read_text(encoding="utf-8")
            m = cs.resume.match_job(sid, text, evidence=cs._mastery(sid))  # noqa: SLF001
            print(f"Coverage {m['coverage_percent']}% of {m['recognised_skills']} recognised skills. {m['note']}")
            print("On resume:", ", ".join(x["name"] for x in m["matched"]) or "none")
            print("Evidenced, not on resume:", ", ".join(x["name"] for x in m["evidenced_not_on_resume"]) or "none")
            print("Missing:", ", ".join(x["name"] for x in m["missing"]) or "none")
        elif "--export" in rest:
            print(json.dumps(cs.export(sid), indent=2, default=str))
        else:
            print(__doc__)
            return 1
    except (CareerError, ResumeError, NotFoundError, RoadmapBlockedError, ValueError) as exc:
        print(f"Error: {exc}")
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
