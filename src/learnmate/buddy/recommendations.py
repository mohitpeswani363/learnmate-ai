"""Structured, evidence-backed recommendations built from Modules 4-5 data (no LLM).

Order of preference:
1. Tasks from the student's active (or latest validated) roadmap.
2. Tasks from a roadmap preview (not saved) when weekly hours are known.
3. The highest-priority skill gaps, paired with the first study topic not yet demonstrated.
"""

from __future__ import annotations

from learnmate.roadmap import RoadmapBlockedError, RoadmapService, RoadmapStatus

from .models import Intent, Recommendation

ACADEMIC_INTENTS = {Intent.SUBJECT_DIFFICULTY, Intent.EXAM_PERFORMANCE, Intent.ACADEMIC_DOUBT, Intent.PROGRESS_REVIEW}
SKILL_INTENTS = {Intent.SKILL_DEVELOPMENT, Intent.CAREER_EXPLORATION, Intent.COMPETITIVE_PROGRAMMING,
                 Intent.RESUME_PROJECTS}


def _from_task(t: dict, origin: str) -> Recommendation:
    e = t["explanation"]
    return Recommendation(
        problem=e["why_now"], evidence=(e["marks_influence"],), subject_or_skill=t["subject_or_skill"],
        priority=t["priority"], action=f"{t['what_to_study']} Then: {t['practice_activity']}",
        resource=t["resource"]["title"], resource_url=t["resource"]["url"], minutes=t["estimated_minutes"],
        expected_outcome=e["expected_improvement"], progress_measure=t["completion_criteria"], origin=origin,
    )


def _rank_tasks(tasks: list[dict], intents: tuple[Intent, ...], courses: tuple[str, ...]) -> list[dict]:
    def key(t: dict) -> tuple:
        course_match = 0 if t.get("course_code") in courses else 1
        kind = t.get("kind")
        intent_match = 0 if ((set(intents) & ACADEMIC_INTENTS and kind == "academic")
                             or (set(intents) & SKILL_INTENTS and kind == "placement")) else 1
        return (course_match, intent_match, {"high": 0, "medium": 1, "low": 2}.get(t["priority"], 3), t["id"])
    ranked = sorted((t for t in tasks if t.get("kind") in ("academic", "placement")), key=key)
    # Prefer variety: one task per subject/skill first, then the rest in rank order.
    seen: set[str] = set()
    first = [t for t in ranked if not (t["subject_or_skill"] in seen or seen.add(t["subject_or_skill"]))]
    return first + [t for t in ranked if t not in first]


def build_recommendations(roadmaps: RoadmapService, student_id: str, intents: tuple[Intent, ...],
                          courses: tuple[str, ...] = (), limit: int = 2) -> tuple[list[Recommendation], list[str]]:
    """Returns (recommendations, notes)."""
    notes: list[str] = []
    active = roadmaps.get_active(student_id)
    saved = active or next((r for r in reversed(roadmaps.list_roadmaps(student_id))
                            if r.status is RoadmapStatus.VALIDATED), None)
    if saved:
        tasks = _rank_tasks(saved.content["tasks"], intents, courses)
        origin = "active_roadmap" if active else "roadmap_preview"
        if not active:
            notes.append(f"From your latest validated roadmap {saved.roadmap_code}, which is not published yet.")
        return [_from_task(t, origin) for t in tasks[:limit]], notes
    try:
        draft, result = roadmaps.preview(student_id)
        if result.passed:
            tasks = _rank_tasks([_plain_task(t) for t in draft.tasks], intents, courses)
            notes.append("From a roadmap preview (not saved). Ask me to build your roadmap to keep it.")
            return [_from_task(t, "roadmap_preview") for t in tasks[:limit]], notes
    except RoadmapBlockedError:
        notes.append("Add your weekly study hours so I can size a full plan; meanwhile this is based on your skill gaps.")
    return _from_gaps(roadmaps, student_id, limit), notes


def _plain_task(t) -> dict:
    return {
        "id": t.id, "kind": t.kind.value, "subject_or_skill": t.subject_or_skill, "course_code": t.course_code,
        "priority": t.priority.value, "what_to_study": t.what_to_study, "practice_activity": t.practice_activity,
        "estimated_minutes": t.estimated_minutes, "completion_criteria": t.completion_criteria,
        "resource": {"title": t.resource.title, "url": t.resource.url},
        "explanation": {"why_now": t.explanation.why_now, "marks_influence": t.explanation.marks_influence,
                        "expected_improvement": t.explanation.expected_improvement},
    }


def _from_gaps(roadmaps: RoadmapService, student_id: str, limit: int) -> list[Recommendation]:
    report = roadmaps.gaps.analyse(student_id)
    recs: list[Recommendation] = []
    for g in report.gaps:
        if g.tier.value not in ("high", "medium"):
            continue
        topics = roadmaps.catalogue.topics_for(g.skill_id)
        if not topics:
            continue
        t = topics[0] if g.current_score is None else next((x for x in topics if x.level >= 2), topics[0])
        res = roadmaps.catalogue.resources[t.resources[0]]
        recs.append(Recommendation(
            problem=g.reasons[0] if g.reasons else f"{g.skill_name} is {g.status.value}.",
            evidence=(f"Current estimate {g.current_display} vs {g.required_level} target {g.required_score:.0f}; "
                      f"evidence reliability {g.reliability}.",),
            subject_or_skill=g.skill_name, priority=g.tier.value, action=f"{t.study} Then: {t.practice}",
            resource=res.title, resource_url=res.url, minutes=t.minutes,
            expected_outcome=f"You should be able to meet this: {t.completion}",
            progress_measure=t.completion, origin="skill_gap"))
        if len(recs) >= limit:
            break
    return recs
