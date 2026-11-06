"""Builds the small, intent-specific context pack the buddy (and the LLM) may use.

Only the sections needed for the detected intents are retrieved, lists are
capped, and every fact carries its data source. Unknowns are listed
explicitly so the buddy can say "I don't have that saved" instead of guessing.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from learnmate.profile import CompletionStatus
from learnmate.roadmap import RoadmapService

from .models import Card, Intent

MAX_SUBJECTS = 8
MAX_RESULTS_PER_SUBJECT = 4
MAX_SKILLS = 6
MAX_TASKS = 6
MAX_CONTEXT_CHARS = 9000

SECTIONS_FOR: dict[Intent, tuple[str, ...]] = {
    Intent.ACADEMIC_DOUBT: ("subjects", "doubt_topic", "preferences"),
    Intent.SUBJECT_DIFFICULTY: ("subjects", "skills", "roadmap", "challenges", "preferences"),
    Intent.EXAM_PERFORMANCE: ("subjects", "skills", "assessment"),
    Intent.TIME_MANAGEMENT: ("roadmap", "challenges", "preferences", "subjects"),
    Intent.STUDY_PLANNING: ("roadmap", "subjects", "skills", "preferences"),
    Intent.CAREER_EXPLORATION: ("career", "skills"),
    Intent.SKILL_DEVELOPMENT: ("skills", "assessment", "roadmap"),
    Intent.RESUME_PROJECTS: ("career",),
    Intent.COMPETITIVE_PROGRAMMING: ("skills", "assessment", "career"),
    Intent.PROGRESS_REVIEW: ("subjects", "skills", "roadmap", "assessment"),
    Intent.MOTIVATION: ("challenges", "roadmap"),
    Intent.GREETING: (),
    Intent.WELLBEING: (),
    Intent.GENERAL: (),
}


@dataclass
class ContextPack:
    student: dict
    sections: dict = field(default_factory=dict)
    unknowns: list[str] = field(default_factory=list)
    cards: list[Card] = field(default_factory=list)

    def to_json(self) -> str:
        """Compact JSON for the LLM, capped in size (lists are trimmed first, never facts invented)."""
        data = {"student": self.student, **self.sections, "not_saved_or_unknown": self.unknowns}
        text = json.dumps(data, separators=(",", ":"), ensure_ascii=False, default=str)
        while len(text) > MAX_CONTEXT_CHARS:
            longest = max((k for k in self.sections if isinstance(self.sections[k], list) and self.sections[k]),
                          key=lambda k: len(json.dumps(self.sections[k], default=str)), default=None)
            if longest is None:
                break
            self.sections[longest] = self.sections[longest][:-1]
            data = {"student": self.student, **self.sections, "not_saved_or_unknown": self.unknowns}
            text = json.dumps(data, separators=(",", ":"), ensure_ascii=False, default=str)
        return text


class ContextBuilder:
    def __init__(self, roadmaps: RoadmapService) -> None:
        self.roadmaps = roadmaps
        self.profile = roadmaps.profile
        self.assessment = roadmaps.assessment
        self.gaps = roadmaps.gaps
        self.kb = roadmaps.kb
        self.catalogue = roadmaps.catalogue

    def sections_for(self, intents: tuple[Intent, ...]) -> list[str]:
        out: list[str] = []
        for intent in intents[:2]:
            for s in SECTIONS_FOR.get(intent, ()):
                if s not in out:
                    out.append(s)
        return out

    def build(self, student_id: str, intents: tuple[Intent, ...], courses: tuple[str, ...] = (),
              message: str = "") -> ContextPack:
        st = self.profile.get_student(student_id)
        pack = ContextPack(student={
            "name": st.display_name, "programme": st.programme, "year": st.academic_year,
            "semester": st.current_semester,
            "weekly_study_hours": st.weekly_study_hours, "career_objective": st.career_objective,
            "profile_data_source": st.data_source.value,
        })
        if st.weekly_study_hours is None:
            pack.unknowns.append("Weekly study hours are not saved.")
        if st.data_source.value == "simulated":
            pack.unknowns.append("This profile is SIMULATED sample data, not a real student's record.")
        for section in self.sections_for(intents):
            getattr(self, f"_add_{section}")(pack, student_id, courses, message)
        return pack

    # ------------------------------------------------------------------ sections
    def _add_subjects(self, pack: ContextPack, sid: str, courses: tuple[str, ...], message: str) -> None:
        perf = {p.course_code: p for p in self.assessment.analyse_exam_performance(sid)}
        subjects = self.profile.list_subjects(sid)
        current = [s for s in subjects if s.completion_status in (CompletionStatus.IN_PROGRESS,
                                                                  CompletionStatus.FAILED_BACKLOG)]
        chosen = [s for s in subjects if s.course_code in courses] + [s for s in current if s.course_code not in courses]
        out = []
        for s in chosen[:MAX_SUBJECTS]:
            p = perf.get(s.course_code)
            results = [{"type": h.assessment_type, "label": h.label, "date": h.date,
                        "marks": f"{h.obtained:g}/{h.maximum:g}" if h.valid else None,
                        "percentage": h.percentage, "source": h.data_source}
                       for h in (p.history if p else ())][-MAX_RESULTS_PER_SUBJECT:]
            entry = {
                "course_code": s.course_code, "title": s.subject_name, "status": s.completion_status.value,
                "official_credits": s.official_credits,
                "credits_source": "official IIT Patna curriculum (verified)" if s.official_credits_verified
                else "not verified",
                "results": results, "trend": p.trend.value if p else "insufficient_data",
                "weak_topics_from_topic_marks": list(p.repeatedly_weak_topics) if p else [],
                "topic_scores": {t.topic: t.percentage for t in p.topics} if p else {},
                "missing_data": list(p.missing_data[:2]) if p else [],
                "grade": s.previous_grade, "data_source": s.data_source.value,
            }
            out.append(entry)
            lines = [f"{s.official_credits:g} credits (official)" if s.official_credits is not None
                     else "Credits not in catalogue"]
            if results:
                lines.append("Recent: " + ", ".join(f"{r['type'].replace('_', '-')} {r['marks']}" for r in results
                                                    if r["marks"])[:90])
                lines.append(f"Trend: {entry['trend'].replace('_', ' ')}")
            else:
                lines.append("No marks saved yet")
            if entry["weak_topics_from_topic_marks"]:
                lines.append("Weak topic: " + ", ".join(t.replace("_", " ") for t in entry["weak_topics_from_topic_marks"]))
            pack.cards.append(Card("subject", f"{s.course_code} {s.subject_name}", tuple(lines), s.data_source.value))
            if not results:
                pack.unknowns.append(f"No exam results are saved for {s.course_code}.")
        for code in courses:
            if code not in {s.course_code for s in subjects}:
                c = self.kb.get_course_by_code(code)
                out.append({"course_code": code, "title": c.title, "status": "not registered by the student",
                            "official_credits": c.credits, "semester_in_curriculum": c.semester})
        if not subjects:
            pack.unknowns.append("No subjects are saved yet.")
        pack.sections["subjects"] = out

    def _add_skills(self, pack: ContextPack, sid: str, courses, message) -> None:
        report = self.gaps.analyse(sid)
        items = [g for g in report.gaps if g.tier.value != "not_needed"][:MAX_SKILLS]
        pack.sections["skill_gaps"] = [{
            "skill": g.skill_name, "status": g.status.value, "current_estimate": g.current_display,
            "target": f"{g.required_level} ({g.required_score:.0f})", "priority_tier": g.tier.value,
            "evidence_reliability": g.reliability, "why": list(g.reasons[:2]),
        } for g in items]
        pack.sections["strong_skills"] = [report.gap(s).skill_name for s in report.strong_skills]
        pack.sections["career_goals_used"] = [g["label"] for g in report.goals]
        for g in items[:3]:
            pack.cards.append(Card("skill", g.skill_name, (
                f"{g.status.value.replace('_', ' ').capitalize()}, {g.tier.value} priority",
                f"Now {g.current_display}; target {g.required_score:.0f}",
                f"Evidence: {g.reliability}"), "derived"))

    def _add_assessment(self, pack: ContextPack, sid: str, courses, message) -> None:
        r = self.assessment.generate_report(sid)
        pack.sections["assessment_evidence"] = {
            "strong_areas": list(r.strong_areas), "weak_areas": list(r.weak_areas),
            "repeatedly_weak_topics": [t.topic for t in r.weak_topics],
            "needs_more_assessment": [n.reason + " " + n.suggested_action for n in r.needs_more_assessment[:3]],
        }

    def _add_roadmap(self, pack: ContextPack, sid: str, courses, message) -> None:
        active = self.roadmaps.get_active(sid)
        latest = active or (self.roadmaps.list_roadmaps(sid) or [None])[-1]
        if latest is None:
            pack.unknowns.append("No roadmap has been generated yet.")
            pack.sections["roadmap"] = None
            return
        tasks = latest.content["tasks"]
        if courses:
            tasks = [t for t in tasks if t.get("course_code") in courses] + \
                    [t for t in tasks if t.get("course_code") not in courses]
        pack.sections["roadmap"] = {
            "code": latest.roadmap_code, "status": latest.status.value, "week_start": latest.week_start,
            "validation": latest.validation.get("verdict"),
            "minutes_scheduled": latest.weekly_minutes_scheduled, "minutes_available": latest.weekly_minutes_available,
            "top_tasks": [{"id": t["id"], "subject_or_skill": t["subject_or_skill"], "topic": t["topic"],
                           "minutes": t["estimated_minutes"], "practice": t["practice_activity"],
                           "done_when": t["completion_criteria"], "priority": t["priority"]}
                          for t in tasks[:MAX_TASKS]],
        }
        state = "active" if active else f"{latest.status.value}, not published"
        pack.cards.append(Card("roadmap", f"Roadmap {latest.roadmap_code}", (
            f"Week of {latest.week_start} ({state})",
            f"{latest.weekly_minutes_scheduled} of {latest.weekly_minutes_available} min planned",
            f"Validation: {latest.validation.get('verdict') or 'n/a'}"), "derived"))

    def _add_challenges(self, pack: ContextPack, sid: str, courses, message) -> None:
        items = self.profile.list_challenges(sid, include_resolved=False)
        pack.sections["challenges"] = [{"category": c.category.value, "description": c.description,
                                        "severity": c.severity.value, "course": c.related_course_code,
                                        "source": c.data_source.value} for c in items[:5]]
        if not items:
            pack.unknowns.append("No challenges are saved.")

    def _add_preferences(self, pack: ContextPack, sid: str, courses, message) -> None:
        p = self.profile.get_learning_preferences(sid)
        if p is None:
            pack.unknowns.append("Learning preferences are not saved.")
            pack.sections["preferences"] = None
            return
        pack.sections["preferences"] = {"formats": [f.value for f in p.preferred_formats],
                                        "study_times": [t.value for t in p.preferred_study_times],
                                        "session_minutes": p.session_length_minutes, "pace": p.pace.value if p.pace else None,
                                        "unavailable_days": list(p.unavailable_days), "constraints": p.constraints_note}

    def _add_career(self, pack: ContextPack, sid: str, courses, message) -> None:
        interests = self.profile.get_career_interests(sid)
        cmap = self.gaps.career_map
        pack.sections["career"] = {
            "interests_in_priority_order": [g.title for g in interests],
            "goals": [g.title for g in self.profile.list_goals(sid, include_closed=False)],
            "projects": [{"title": p.title, "skills": list(p.skills), "verified": False}
                         for p in self.profile.list_projects(sid)],
            "domains_with_skill_maps": [m.label for m in cmap.goals.values() if m.status == "defined"],
            "domains_without_skill_maps_yet": [m.label for m in cmap.goals.values() if m.status != "defined"],
            "note": "Detailed career planning belongs to the Career Intelligence module (not built yet).",
        }
        if not interests:
            pack.unknowns.append("No career interests are saved.")
        pack.cards.append(Card("profile", "Career interests",
                               tuple(g.title for g in interests) or ("None saved yet",), "self_declared"))

    def _add_doubt_topic(self, pack: ContextPack, sid: str, courses, message) -> None:
        words = set(re.findall(r"[a-z]{4,}", message.lower()))
        best, best_score = None, 0
        for t in self.catalogue.topics.values():
            score = len(words & set(re.findall(r"[a-z]{4,}", (t.title + " " + t.study).lower())))
            if score > best_score:
                best, best_score = t, score
        if best and best_score >= 1:
            res = [self.catalogue.resources[r] for r in best.resources]
            pack.sections["matching_study_topic"] = {
                "topic": best.title, "syllabus_summary": best.study, "practice": best.practice,
                "resources": [{"title": r.title, "url": r.url} for r in res[:3]],
            }
