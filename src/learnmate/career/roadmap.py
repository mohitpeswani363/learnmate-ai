"""Personalised career roadmap (deterministic).

Built from: selected career domains, Skill Gap Analyzer output, mastery (Progress Engine), the
student's real weekly hours and the share of them the weekly planner leaves for career work,
current coursework and upcoming exams, resume entries and soft-skill plans.

Hour estimates are LearnMate planning estimates, not measurements, and are labelled as such.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import math
from collections.abc import Sequence
from dataclasses import dataclass, field

#: LearnMate planning estimates (hours) to reach a level from no evidence.
HOURS_FROM_ZERO = {"foundation": 15, "intermediate": 25, "advanced": 40}
HOURS_CONFIRM = 3              # on track but unconfirmed: one diagnostic or graded check
PROJECT_HOURS = {"foundation": 12, "intermediate": 25, "advanced": 40}
TIER_RANK = {"high": 0, "medium": 1, "later": 2, "not_needed": 3}
PHASE_WEEKS = 16               # roughly one semester of teaching weeks
PHASE_TITLES = ("Phase 1: this semester", "Phase 2: next semester", "Phase 3: the semester after")


@dataclass(frozen=True)
class CareerInputs:
    student_id: str
    today: str
    year: int
    semester: int
    programme: str
    weekly_hours: float
    career_minutes: int
    career_reason: str
    domains: tuple[dict, ...]                 # {id, label, entry_roles, experience, activities, soft_skills, format}
    gaps: tuple[dict, ...]                    # career-relevant gaps in priority order
    mastery: dict[str, str]
    projects: tuple[dict, ...]                # suggested projects (already filtered)
    resume_counts: dict[str, int]
    soft_plans: dict[str, int]                # soft skill id -> latest self-rating
    academic_load: dict
    upcoming_exams: tuple[dict, ...]
    resume_completeness: int
    data_is_simulated: bool = False
    prereqs: dict[str, tuple[str, ...]] = field(default_factory=dict)
    names: dict[str, str] = field(default_factory=dict)

    def fingerprint(self) -> str:
        raw = {k: v for k, v in self.__dict__.items() if k != "today"}
        return hashlib.sha256(json.dumps(raw, sort_keys=True, default=str).encode()).hexdigest()[:16]


def skill_hours(g: dict) -> int:
    level = g["required_level"]
    if g["status"] == "missing":
        return HOURS_FROM_ZERO.get(level, 25)
    if g["status"] == "on_track_unconfirmed":
        return HOURS_CONFIRM
    if g["status"] == "weak" and g.get("gap") is not None and g.get("required_score"):
        share = max(0.0, min(1.0, g["gap"] / g["required_score"]))
        return max(6, round(HOURS_FROM_ZERO.get(level, 25) * share * 1.5))
    return 0


def _ordered(skills: list[dict], prereqs: dict[str, tuple[str, ...]]) -> list[dict]:
    """Keep priority order but move a prerequisite in front of skills that need it."""
    ids = [s["skill_id"] for s in skills]
    placed: list[str] = []

    def place(sid: str, stack: tuple = ()) -> None:
        if sid in placed or sid in stack:
            return
        for p in prereqs.get(sid, ()):
            if p in ids:
                place(p, stack + (sid,))
        placed.append(sid)

    for sid in ids:
        place(sid)
    by_id = {s["skill_id"]: s for s in skills}
    return [by_id[i] for i in placed]


def build_career_roadmap(inp: CareerInputs) -> dict:
    names = inp.names
    todo = [g for g in inp.gaps if g["status"] != "strong"]
    shared_count = {g["skill_id"]: len(g["domains"]) for g in todo}
    todo.sort(key=lambda g: (TIER_RANK.get(g["tier"], 3), -shared_count[g["skill_id"]],
                             -g.get("relevance_weight", 0), g["skill_id"]))
    minutes = max(inp.career_minutes, 30)
    ordered = _ordered(todo, inp.prereqs)          # priority order, prerequisites pulled forward
    todo_ids = {g["skill_id"] for g in todo}
    week = 0.0
    learned: set[str] = {g["skill_id"] for g in inp.gaps if g["status"] == "strong"}
    remaining_projects = list(inp.projects)
    timeline: list[tuple[str, dict]] = []          # ("skill" | "project", item) in order

    def add_project(p: dict) -> None:
        nonlocal week
        hours = PROJECT_HOURS.get(p["level"], 25)
        start = week
        week += hours * 60 / minutes
        timeline.append(("project", {"id": p["id"], "title": p["title"], "domain": p["domain_label"],
                                     "description": p["description"], "evidence": p["evidence"],
                                     "estimated_hours": hours, "start": start,
                                     "weeks": [math.floor(start) + 1, math.ceil(week)]}))

    for g in ordered:
        hours = skill_hours(g)
        start = week
        week += hours * 60 / minutes
        action = ("Take a LearnMate diagnostic or get a graded result to confirm it."
                  if g["status"] == "on_track_unconfirmed"
                  else f"Study to {g['required_level']} level, then confirm with a diagnostic or graded result.")
        timeline.append(("skill", {"skill_id": g["skill_id"], "name": g["name"], "group": g["group"],
                                   "status": g["status"], "mastery": inp.mastery.get(g["skill_id"], "not_assessed"),
                                   "target_level": g["required_level"], "for_domains": g["domains"],
                                   "tier": g["tier"], "estimated_hours": hours, "start": start,
                                   "weeks": [math.floor(start) + 1, max(math.floor(start) + 1, math.ceil(week))],
                                   "action": action}))
        learned.add(g["skill_id"])
        # build a project as soon as the skills it needs are scheduled: practice right after learning
        for p in list(remaining_projects):
            if {s for s in p["skills"] if s in todo_ids} <= learned:
                add_project(p)
                remaining_projects.remove(p)
                break
    for p in remaining_projects[:1]:
        add_project(p)

    # group into semester-sized phases so the plan reads as "this semester / next semester"
    phases: list[dict] = []
    for kind, item in timeline:
        idx = int(item["start"] // PHASE_WEEKS)
        while len(phases) <= idx:
            n = len(phases)
            phases.append({"title": PHASE_TITLES[n] if n < len(PHASE_TITLES) else f"Phase {n + 1}: later",
                           "weeks": [n * PHASE_WEEKS + 1, (n + 1) * PHASE_WEEKS], "skills": [], "projects": []})
        item = {k: v for k, v in item.items() if k != "start"}
        phases[idx]["skills" if kind == "skill" else "projects"].append(item)
    phases = [p for p in phases if p["skills"] or p["projects"]]
    for p in phases:
        p["end_week"] = max(x["weeks"][1] for x in p["skills"] + p["projects"])

    # soft skills: those recommended by the selected domains, not yet started first
    soft_needed: dict[str, list[str]] = {}
    scheduled = {g["skill_id"] for g in inp.gaps}   # e.g. communication is already a skill in the sequence
    for d in inp.domains:
        for s in d["soft_skills"]:
            if s["id"] not in scheduled:
                soft_needed.setdefault(s["id"], []).append(d["label"])
    soft = [{"id": sid, "name": names.get("soft:" + sid, sid), "for_domains": doms,
             "status": "in progress (self-rated %d/4)" % inp.soft_plans[sid] if sid in inp.soft_plans else "not started"}
            for sid, doms in sorted(soft_needed.items(), key=lambda kv: (kv[0] in inp.soft_plans, -len(kv[1]), kv[0]))]
    first = [s for s in phases[0]["skills"][:3]] if phases and phases[0]["skills"] else []
    skills_first = [{"name": s["name"], "why": _why_first(s, inp)} for s in first]
    if soft and soft[0]["status"] == "not started":
        skills_first.append({"name": soft[0]["name"] + " (soft skill)",
                             "why": "Recommended by " + ", ".join(soft[0]["for_domains"]) + "; start alongside."})

    experience = []
    for d in inp.domains:
        for e in d["experience"]:
            experience.append({"domain": d["label"], "item": e, "when": _when(inp.year, e)})
        for a in d["activities"][:2]:
            experience.append({"domain": d["label"], "item": f"{a['title']}: {a['detail']}", "when": "Ongoing"})

    milestones = []
    for ph in phases:
        for s in ph["skills"]:
            milestones.append({"week": s["weeks"][1], "milestone": f"{s['name']}: objective evidence at "
                               f"{s['target_level']} level (diagnostic or graded result).", "evidence": "assessment"})
        for p in ph["projects"]:
            milestones.append({"week": p["weeks"][1], "milestone": f"Project '{p['title']}' on your resume with a link.",
                               "evidence": "resume"})
    if soft:
        milestones.append({"week": 4, "milestone": f"{soft[0]['name']}: practice logged in 3 of 4 weeks and one "
                           "feedback entry from another person.", "evidence": "self-reported"})
    milestones.append({"week": min(6, max(1, math.ceil(week))), "milestone":
                       f"Resume completeness 80% or more (now {inp.resume_completeness}%).", "evidence": "resume"})
    milestones.sort(key=lambda m: (m["week"], m["milestone"]))

    today = dt.date.fromisoformat(inp.today)
    total_weeks = max(1, math.ceil(week))
    end = today + dt.timedelta(weeks=total_weeks)
    exams = [e for e in inp.upcoming_exams if today.isoformat() <= e["date"] <= end.isoformat()]
    strong = [names.get(g["skill_id"], g["skill_id"]) for g in inp.gaps if g["status"] == "strong"]
    return {
        "student_id": inp.student_id, "generated_for": inp.today, "data_is_simulated": inp.data_is_simulated,
        "current_position": {
            "programme": inp.programme, "year": inp.year, "semester": inp.semester,
            "weekly_hours": inp.weekly_hours, "career_minutes_per_week": inp.career_minutes,
            "career_time_reason": inp.career_reason,
            "strong_skills": strong,
            "skills_to_build": len(todo),
            "not_assessed": sum(1 for g in todo if g["status"] == "missing"),
            "resume": inp.resume_counts, "resume_completeness": inp.resume_completeness,
            "soft_skills_in_progress": len(inp.soft_plans), "academic_load": inp.academic_load,
        },
        "target_position": [{"domain": d["label"], "entry_roles": d["entry_roles"],
                             "note": "A direction to work towards, not a promised role or offer."} for d in inp.domains],
        "skill_gaps": [{"name": g["name"], "group": g["group"], "status": g["status"], "target_level": g["required_level"],
                        "mastery": inp.mastery.get(g["skill_id"], "not_assessed"), "for_domains": g["domains"],
                        "tier": g["tier"]} for g in inp.gaps],
        "skills_first": skills_first,
        "learning_sequence": phases,
        "soft_skills": soft,
        "experience_to_gain": experience,
        "milestones": milestones,
        "timeline": {
            "total_weeks": total_weeks, "start": inp.today, "approx_end": end.isoformat(),
            "basis": (f"About {inp.career_minutes} minutes a week for career preparation "
                      f"({inp.career_reason}). Hours per skill and project are LearnMate planning estimates."),
            "exam_weeks": [f"{e['course_code']} {e['type']} on {e['date']}: keep career work light that week." for e in exams],
        },
        "considerations": _considerations(inp),
        "disclaimer": ("Guidance based on your saved evidence. Skills listed are recommendations, not mandatory "
                       "qualifications, and following this roadmap does not guarantee an internship, placement or "
                       "admission."),
    }


def _why_first(step: dict, inp: CareerInputs) -> str:
    parts = []
    if len(step["for_domains"]) > 1:
        parts.append("needed by " + " and ".join(step["for_domains"]))
    if step["status"] == "missing":
        parts.append("no graded or diagnostic evidence yet")
    elif step["status"] == "weak":
        parts.append("current evidence is below the target")
    elif step["status"] == "on_track_unconfirmed":
        parts.append("looks on track but needs confirming")
    deps = [k for k, v in inp.prereqs.items() if step["skill_id"] in v and any(g["skill_id"] == k for g in inp.gaps)]
    if deps:
        parts.append("learn before " + ", ".join(inp.names.get(d, d) for d in deps[:2]))
    return "; ".join(parts).capitalize() + "." if parts else "Highest priority in your skill gap analysis."


def _when(year: int, item: str) -> str:
    low = item.lower()
    if "intern" in low:
        return ("Watch Training and Placement and off-campus notices; LearnMate does not know application dates."
                if year >= 2 else "From your second year onwards.")
    return "This semester or next."


def _considerations(inp: CareerInputs) -> list[str]:
    out = [f"{inp.programme}, year {inp.year}, semester {inp.semester}.",
           f"{inp.academic_load['in_progress']} course(s) in progress"
           + (f" ({inp.academic_load['credits']:g} credits)." if inp.academic_load.get("credits") else ".")]
    if inp.upcoming_exams:
        out.append("Coursework keeps priority in exam weeks; the weekly planner already shifts time to academics "
                   "when an exam is within 14 days.")
    if len(inp.domains) > 1:
        out.append("Several directions selected: shared skills are scheduled first so time counts towards each.")
    return out


def career_inputs_from(*, student, today: str, career_minutes: int, career_reason: str, domains: Sequence[dict],
                       gaps: Sequence[dict], mastery: dict, projects: Sequence[dict], resume_counts: dict,
                       soft_plans: dict, academic_load: dict, upcoming: Sequence[dict], completeness: int,
                       prereqs: dict, names: dict) -> CareerInputs:
    return CareerInputs(
        student_id=student.student_id, today=today, year=student.academic_year, semester=student.current_semester,
        programme=student.programme, weekly_hours=student.weekly_study_hours, career_minutes=career_minutes,
        career_reason=career_reason, domains=tuple(domains), gaps=tuple(gaps), mastery=dict(mastery),
        projects=tuple(projects), resume_counts=dict(resume_counts), soft_plans=dict(soft_plans),
        academic_load=dict(academic_load), upcoming_exams=tuple(upcoming), resume_completeness=completeness,
        data_is_simulated=student.data_source.value == "simulated", prereqs=dict(prereqs), names=dict(names))
