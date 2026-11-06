"""Career, Soft Skills and Resume Intelligence (Module 10): service facade.

Modular extension: it reads from the core modules (profile, skill gaps, roadmap planner,
progress) and never changes their behaviour.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Sequence

from learnmate.profile import ChangePreview, ConfirmationRequiredError
from learnmate.profile.models import CareerInterest, CompletionStatus
from learnmate.progress import ProgressService
from learnmate.roadmap import RoadmapBlockedError, RoadmapService, score_subjects
from learnmate.roadmap.planner import time_budget

from .data import CareerData
from .explorer import CareerExplorer
from .resume import ResumeService
from .roadmap import build_career_roadmap, career_inputs_from
from .softskills import SoftSkillService

DEFAULT_CAREER_SHARE = 0.25
GUARANTEE_NOTE = ("These indicators show the evidence you have collected against LearnMate's guidance. They do not "
                  "predict or guarantee shortlisting, selection, an internship or a placement.")


class CareerError(ValueError):
    pass


class CareerService:
    def __init__(self, conn: sqlite3.Connection, roadmaps: RoadmapService | None = None, llm=None,
                 progress: ProgressService | None = None) -> None:
        self.conn = conn
        self.roadmaps = roadmaps or RoadmapService(conn)
        self.gaps = self.roadmaps.gaps
        self.profile = self.roadmaps.profile
        self.kb = self.roadmaps.kb
        self.progress = progress or ProgressService(conn, self.roadmaps)
        self.data = CareerData.load(self.kb, self.gaps.career_map)
        self.explorer = CareerExplorer(self.data)
        self.soft = SoftSkillService(conn, self.data, self.profile)
        self.resume = ResumeService(conn, self.data, self.profile, llm)

    # ================================================================== interests
    def selected_domains(self, student_id: str) -> list[str]:
        return [g.career_interest.value for g in self.profile.get_career_interests(student_id)
                if g.career_interest and g.career_interest.value in self.data.domains]

    def set_domains(self, student_id: str, domains: Sequence[str], *, other: str | None = None,
                    confirmed: bool = False):
        """Save the student's selected career directions (priority order). Replacing needs confirmation."""
        items: list = []
        for raw in domains:
            did = self.data.resolve_domain(raw)
            if did is None:
                raise CareerError(f"Unknown career domain '{raw}'.")
            if did == "other":
                if not other:
                    raise CareerError("Describe your own goal for 'Other'.")
                items.append((CareerInterest.OTHER, other))
            elif did not in [i if isinstance(i, str) else None for i in items]:
                items.append(did)
        return self.profile.set_career_interests(student_id, items, confirmed=confirmed)

    # ================================================================== career roadmap
    def _mastery(self, student_id: str) -> dict[str, str]:
        return {d.skill_id: d.status.value for d in self.progress.compute_mastery(student_id)}

    def _career_time(self, student_id: str, high_skills) -> tuple[int, str]:
        student = self.profile.get_student(student_id)
        if student.weekly_study_hours is None:
            raise RoadmapBlockedError("Add your real weekly study hours first. LearnMate will not guess how much "
                                      "time you have.")
        try:
            inputs = self.roadmaps.build_inputs(student_id)
            budget = time_budget(inputs, score_subjects(inputs), high_skills or inputs.skills[:1])
            if budget.placement_minutes > 0:
                return budget.placement_minutes, budget.reason
        except RoadmapBlockedError:
            raise
        minutes = int(student.weekly_study_hours * 60 * DEFAULT_CAREER_SHARE)
        return minutes, f"{DEFAULT_CAREER_SHARE:.0%} of your weekly hours"

    def build_inputs(self, student_id: str, domains: Sequence[str] | None = None):
        student = self.profile.get_student(student_id)
        dids = [d for d in (self.data.resolve_domain(x) for x in (domains or [])) if d] if domains \
            else self.selected_domains(student_id)
        dids = [d for d in dict.fromkeys(dids) if d != "other"]
        if not dids:
            raise CareerError("Choose at least one career direction in the explorer first.")
        report = self.gaps.analyse(student_id, goals=dids)
        mastery = self._mastery(student_id)
        gaps = []
        for g in report.gaps:
            doms = [s.label for s in g.requirement_sources if s.kind == "career_goal"]
            if not doms:
                continue
            weight = max((s.relevance_weight for s in g.requirement_sources if s.kind == "career_goal"), default=0)
            gaps.append({"skill_id": g.skill_id, "name": g.skill_name, "group": self.data.skill_group(g.skill_id),
                         "status": g.status.value, "tier": g.tier.value, "required_level": g.required_level,
                         "required_score": g.required_score, "gap": g.gap, "domains": doms,
                         "relevance_weight": weight})
        high = [s for s in self.roadmaps.build_inputs(student_id).skills if s.tier == "high"] \
            if student.weekly_study_hours is not None else []
        minutes, reason = self._career_time(student_id, high)
        targets = [g["skill_id"] for g in gaps if g["status"] != "strong"]
        projects = self.resume.project_suggestions(student_id, dids, targets, limit=4) or \
            self.resume.project_suggestions(student_id, dids, limit=3)
        entries = self.resume.list_entries(student_id)
        counts = {s: sum(1 for e in entries if e["section"] == s) for s in
                  ("project", "internship", "position_of_responsibility", "competition", "certification")}
        soft_plans = {p["skill_id"]: p["self_assessment"]["rating"] for p in self.soft.overview(student_id)}
        subjects = self.profile.list_subjects(student_id)
        current = [s for s in subjects if s.completion_status in (CompletionStatus.IN_PROGRESS,
                                                                  CompletionStatus.FAILED_BACKLOG)]
        load = {"in_progress": len(current), "credits": sum(s.official_credits or 0 for s in current)}
        upcoming = [{"course_code": u.course_code, "type": u.assessment_type.value.replace("_", "-"),
                     "date": u.scheduled_date} for u in self.profile.list_upcoming_assessments(student_id)]
        fmt = self.data.domains[dids[0]]["resume_format"]
        completeness = self.resume.completeness(student_id, fmt, entries)["score"]
        names = {s.id: s.name for s in self.kb.get_skills()} | {"soft:" + k: v["name"]
                                                                  for k, v in self.data.soft_skills.items()}
        prereqs = {s.id: tuple(s.prerequisites) for s in self.kb.get_skills()}
        domains_d = [{"id": d, "label": self.data.domains[d]["label"],
                      "entry_roles": self.data.domains[d]["entry_roles"],
                      "experience": self.data.domains[d]["experience"],
                      "activities": self.data.domains[d]["activities"],
                      "soft_skills": self.data.domains[d]["soft_skills"]} for d in dids]
        return career_inputs_from(
            student=student, today=self.profile._today(), career_minutes=minutes,  # noqa: SLF001
            career_reason=reason, domains=domains_d, gaps=gaps, mastery=mastery, projects=projects,
            resume_counts=counts, soft_plans=soft_plans, academic_load=load, upcoming=upcoming,
            completeness=completeness, prereqs=prereqs, names=names)

    def preview_roadmap(self, student_id: str, domains: Sequence[str] | None = None) -> dict:
        inputs = self.build_inputs(student_id, domains)
        return {"fingerprint": inputs.fingerprint(), **build_career_roadmap(inputs)}

    def generate_roadmap(self, student_id: str, domains: Sequence[str] | None = None) -> dict:
        """Save a new career roadmap version as a draft (same inputs -> the existing draft is returned)."""
        inputs = self.build_inputs(student_id, domains)
        fp = inputs.fingerprint()
        same = self.conn.execute("SELECT * FROM career_roadmaps WHERE student_id = ? AND fingerprint = ? "
                                 "ORDER BY version DESC LIMIT 1", (student_id, fp)).fetchone()
        if same:
            return self._roadmap(same)
        content = build_career_roadmap(inputs)
        version = (self.conn.execute("SELECT MAX(version) FROM career_roadmaps WHERE student_id = ?",
                                     (student_id,)).fetchone()[0] or 0) + 1
        code = f"CR-{student_id}-v{version:03d}"
        with self.conn:
            cur = self.conn.execute(
                "INSERT INTO career_roadmaps (student_id, version, code, domains_json, content_json, fingerprint, "
                "status, created_at) VALUES (?,?,?,?,?,?,'draft',?)",
                (student_id, version, code, json.dumps([d["id"] for d in inputs.domains]), json.dumps(content), fp,
                 self.profile._now()))  # noqa: SLF001
        return self.get_roadmap(cur.lastrowid)

    def _roadmap(self, r: sqlite3.Row) -> dict:
        return {"id": r["id"], "code": r["code"], "version": r["version"], "status": r["status"],
                "domains": json.loads(r["domains_json"]), "fingerprint": r["fingerprint"],
                "created_at": r["created_at"], "activated_at": r["activated_at"], **json.loads(r["content_json"])}

    def get_roadmap(self, roadmap_id: int) -> dict:
        r = self.conn.execute("SELECT * FROM career_roadmaps WHERE id = ?", (roadmap_id,)).fetchone()
        if r is None:
            raise CareerError(f"No career roadmap {roadmap_id}.")
        return self._roadmap(r)

    def list_roadmaps(self, student_id: str) -> list[dict]:
        return [{"id": r["id"], "code": r["code"], "status": r["status"], "created_at": r["created_at"],
                 "domains": json.loads(r["domains_json"])}
                for r in self.conn.execute("SELECT * FROM career_roadmaps WHERE student_id = ? ORDER BY version",
                                           (student_id,)).fetchall()]

    def active_roadmap(self, student_id: str) -> dict | None:
        r = self.conn.execute("SELECT * FROM career_roadmaps WHERE student_id = ? AND status = 'active'",
                              (student_id,)).fetchone()
        return self._roadmap(r) if r else None

    def activate_roadmap(self, roadmap_id: int, *, confirmed: bool = False) -> dict:
        """Make a draft the active career roadmap. Replacing an active one needs confirmation; it is kept."""
        rm = self.get_roadmap(roadmap_id)
        sid = self.conn.execute("SELECT student_id FROM career_roadmaps WHERE id = ?", (roadmap_id,)).fetchone()[0]
        if rm["status"] == "active":
            return rm
        current = self.active_roadmap(sid)
        if current and not confirmed:
            raise ConfirmationRequiredError(ChangePreview("replace", "career_roadmap", sid, {"active": current["code"]},
                                                          {"active": rm["code"]}, ["active"]))
        now = self.profile._now()  # noqa: SLF001
        with self.conn:
            self.conn.execute("UPDATE career_roadmaps SET status = 'superseded' WHERE student_id = ? AND status = 'active'",
                              (sid,))
            self.conn.execute("UPDATE career_roadmaps SET status = 'active', activated_at = ? WHERE id = ?",
                              (now, roadmap_id))
            self.profile._log(sid, "career_roadmap", roadmap_id, "activate",  # noqa: SLF001
                              {"active": current["code"]} if current else None, {"active": rm["code"]})
        return self.get_roadmap(roadmap_id)

    # ================================================================== career progress
    def career_progress(self, student_id: str, domains: Sequence[str] | None = None) -> dict:
        student = self.profile.get_student(student_id)
        dids = [d for d in (self.data.resolve_domain(x) for x in (domains or [])) if d] if domains \
            else self.selected_domains(student_id)
        dids = [d for d in dict.fromkeys(dids) if d != "other"]
        mastery = self._mastery(student_id)
        entries = self.resume.list_entries(student_id)
        soft = {p["skill_id"]: p for p in self.soft.overview(student_id)}
        report = self.gaps.analyse(student_id, goals=dids) if dids else None
        out = []
        for did in dids:
            goal = self.data.career_map.get(did)
            req = [s.skill_id for s in (goal.skills if goal else ())]
            status = {g.skill_id: g.status.value for g in report.gaps} if report else {}
            met = [s for s in req if status.get(s) == "strong"]
            demonstrated = [s for s in req if mastery.get(s) in ("proficient", "demonstrated_mastery")]
            not_assessed = [s for s in req if mastery.get(s, "not_assessed") == "not_assessed"]
            target = {s.skill_id: 1.0 for s in (goal.skills if goal else ())}
            projects_done = [e["title"] for e in entries if e["section"] == "project"
                             and self.resume._relevance(e, target) > 0]  # noqa: SLF001
            pending = self.resume.project_suggestions(student_id, [did], limit=3)
            exp = {s: sum(1 for e in entries if e["section"] == s)
                   for s in ("internship", "position_of_responsibility", "competition")}
            dom_soft = [s["id"] for s in self.data.domains[did]["soft_skills"]]
            soft_started = [s for s in dom_soft if s in soft]
            soft_active = [s for s in soft_started if soft[s]["progress"]["active_weeks"] >= 2]
            fmt = self.data.domains[did]["resume_format"]
            comp = self.resume.completeness(student_id, fmt, entries)["score"]
            out.append({
                "domain": did, "label": self.data.domains[did]["label"],
                "indicators": [
                    _ind("Skills meeting the target (reliable evidence)", len(met), len(req)),
                    _ind("Skills with proficient or better mastery", len(demonstrated), len(req)),
                    _ind("Projects on your resume for this direction", len(projects_done), max(2, len(projects_done))),
                    _ind("Experience entries (internships, responsibilities, competitions)", sum(exp.values()), 2),
                    _ind("Recommended soft skills you practise regularly (self-reported)", len(soft_active),
                         len(dom_soft)),
                    _ind(f"Resume completeness ({self.data.formats[fmt]['label']} format)", comp, 100, percent=True),
                ],
                "skills_completed": [self.data.skill_name(s) for s in met],
                "skills_not_assessed": [self.data.skill_name(s) for s in not_assessed],
                "projects_pending": [p["title"] for p in pending],
                "soft_skills": [{"name": self.data.soft_skills[s]["name"],
                                 "self_rating": soft[s]["self_assessment"]["rating"] if s in soft else None,
                                 "active_weeks": soft[s]["progress"]["active_weeks"] if s in soft else 0}
                                for s in dom_soft],
                "resume_completeness": comp,
            })
        return {"student_id": student_id, "data_is_simulated": student.data_source.value == "simulated",
                "domains": out, "next_action": self.next_action(student_id, dids, out, mastery),
                "note": GUARANTEE_NOTE}

    def next_action(self, student_id: str, dids, progress: list[dict], mastery: dict) -> dict:
        student = self.profile.get_student(student_id)
        if not dids:
            return {"action": "explore", "text": "Pick one or more career directions in the explorer.",
                    "why": "Everything else is tailored to the directions you choose."}
        if student.weekly_study_hours is None:
            return {"action": "set_hours", "text": "Add your real weekly study hours.",
                    "why": "The career roadmap is sized to your actual time."}
        if self.active_roadmap(student_id) is None:
            return {"action": "career_roadmap", "text": "Generate your career roadmap.",
                    "why": "It orders the skills, projects and experience for your directions."}
        first = progress[0]
        if first["resume_completeness"] < 50:
            asks = [r for r in self.resume.build(student_id, domain=first["domain"])["requests"]
                    if not r.startswith("Optional") and "contact details" not in r]
            return {"action": "resume", "text": asks[0] if asks else "Complete the details of your resume entries.",
                    "why": f"Resume completeness for {first['label']} is {first['resume_completeness']}%."}
        rm = self.active_roadmap(student_id)
        for ph in rm["learning_sequence"]:
            for s in ph["skills"]:
                if mastery.get(s["skill_id"], "not_assessed") == "not_assessed" \
                        and s["skill_id"] in self.progress.assessment.bank.skills:
                    return {"action": "diagnostic", "text": f"Take the {s['name']} diagnostic.",
                            "why": "It is first in your career roadmap and has no objective evidence yet."}
        for d in progress:
            not_started = [s["name"] for s in d["soft_skills"] if s["self_rating"] is None]
            if not_started:
                return {"action": "soft_skill", "text": f"Start {not_started[0]} in the soft skills space.",
                        "why": f"Recommended for {d['label']}."}
        if first["projects_pending"]:
            return {"action": "project", "text": f"Start the project: {first['projects_pending'][0]}.",
                    "why": "A project gives you evidence you can show on your resume."}
        return {"action": "review", "text": "Review your career roadmap milestones.",
                "why": "Your indicators are filling in; check what is next in the sequence."}

    def export(self, student_id: str) -> dict:
        return {"selected_domains": self.selected_domains(student_id), "soft_skills": self.soft.export(student_id),
                "resume": self.resume.export(student_id), "career_roadmaps": self.list_roadmaps(student_id)}


def _ind(label: str, value: int, of: int, percent: bool = False) -> dict:
    share = value / of if of else 0.0
    level = "none" if value == 0 else "started" if share < 0.4 else "building" if share < 0.8 else "strong evidence"
    return {"label": label, "value": value, "of": of, "level": level, "percent": percent}
