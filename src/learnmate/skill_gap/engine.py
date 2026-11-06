"""Pure, deterministic gap calculation and priority ranking.

Nothing here reads the database or calls an LLM: every function takes plain
inputs and returns new values, so the same inputs always give the same gaps,
scores, tiers and ranks.

Priority score = sum of weighted components, each in [0, 1]:

=====================  ======  ====================================================
component              weight  value
=====================  ======  ====================================================
gap_severity           0.30    weak: min(1, gap / 30); missing: 0.6 (unknown);
                               unconfirmed: 0.15; strong: 0
career_relevance       0.25    max over goals of relevance weight x interest factor
academic_importance    0.15    current/backlog course (primary skill 1.0, other 0.6),
                               planned course 0.3
upcoming_exams         0.10    nearest scheduled exam: <=14 d 1.0, <=30 d 0.7,
                               <=60 d 0.4, later 0.2 (x0.6 for quizzes/assignments)
prerequisite_leverage  0.10    share of other unmet required skills that depend on it
evidence_uncertainty   0.10    reliability none 1.0, low 0.6, medium 0.25, high 0
=====================  ======  ====================================================

Available weekly hours set how many skills fit in the high tier (one per ~6 h,
between 1 and 5). Unmet prerequisites of a high-priority skill are promoted to
high, and within each tier prerequisites are ordered before dependents.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import replace
from datetime import date

from .models import (
    CourseLink,
    CurrentSkill,
    GapInputs,
    GapStatus,
    PrerequisiteInfo,
    PriorityComponent,
    PriorityTier,
    RequirementSource,
    SkillGap,
    SkillRequirement,
)

WEIGHTS = {
    "gap_severity": 0.30,
    "career_relevance": 0.25,
    "academic_importance": 0.15,
    "upcoming_exams": 0.10,
    "prerequisite_leverage": 0.10,
    "evidence_uncertainty": 0.10,
}
FULL_SEVERITY_GAP = 30.0
MISSING_SEVERITY = 0.6
UNCONFIRMED_SEVERITY = 0.15
UNCERTAINTY_BAND = {"high": 5.0, "medium": 10.0, "low": 20.0}
UNCERTAINTY_VALUE = {"none": 1.0, "low": 0.6, "medium": 0.25, "high": 0.0}
DOWNGRADE = {"high": "medium", "medium": "low", "low": "low", "none": "none"}
INTEREST_FACTOR = {1: 1.0, 2: 0.8, 3: 0.65}
HIGH_THRESHOLD = 0.40
MEDIUM_THRESHOLD = 0.25
HOURS_PER_HIGH_SLOT = 6.0
DEFAULT_HIGH_CAPACITY = 3
MAX_HIGH_CAPACITY = 5


# --------------------------------------------------------------------------- requirements
def build_requirements(
    goals: Sequence[tuple[str, int]],
    career_map,
    academic_courses: Sequence[tuple[str, tuple[str, ...], str]],
    skill_names: dict[str, str],
) -> tuple[tuple[SkillRequirement, ...], list[str]]:
    """Combine career-goal guidance and current academic courses into skill requirements.

    Args:
        goals: (goal_id, interest priority) in the student's priority order.
        career_map: a :class:`CareerSkillMap`.
        academic_courses: (course_code, skills_covered, completion_status) for
            in-progress and backlog subjects.
    Returns:
        (requirements sorted by skill id, notes)
    """
    notes: list[str] = []
    sources: dict[str, list[RequirementSource]] = {}
    for goal_id, priority in goals:
        mapping = career_map.get(goal_id)
        if mapping is None:
            notes.append(f"No skill mapping exists for goal '{goal_id}'.")
            continue
        if mapping.status != "defined":
            notes.append(f"'{mapping.label}' has no skill mapping defined yet, so it adds no requirements. "
                         "Add one in data/career_skill_map.json.")
            continue
        for s in mapping.skills:
            sources.setdefault(s.skill_id, []).append(RequirementSource(
                kind="career_goal", source_id=goal_id, label=mapping.label, level=s.level,
                target_score=career_map.levels[s.level], relevance=s.relevance,
                relevance_weight=career_map.relevance[s.relevance], interest_priority=priority, why=s.why,
            ))
    foundation = career_map.levels.get("foundation", 50.0)
    for code, skills, status in academic_courses:
        why = ("You need to clear this course (backlog)." if status == "failed_backlog"
               else "You are taking this course now.")
        for skill_id in skills:
            sources.setdefault(skill_id, []).append(RequirementSource(
                kind="academic", source_id=code, label=code, level="foundation", target_score=foundation,
                relevance="academic", relevance_weight=1.0, interest_priority=None, why=why,
            ))
    reqs = []
    for skill_id in sorted(sources):
        srcs = tuple(sorted(sources[skill_id], key=lambda s: (s.kind != "career_goal", s.interest_priority or 99,
                                                              -s.target_score, s.source_id)))
        top = max(srcs, key=lambda s: (s.target_score, s.kind == "career_goal"))
        reqs.append(SkillRequirement(skill_id, skill_names.get(skill_id, skill_id), top.target_score, top.level, srcs))
    return tuple(reqs), notes


# --------------------------------------------------------------------------- gap calculation
def estimate_current(skill_id: str, inputs: GapInputs) -> tuple[float | None, tuple[float, float] | None, str, str]:
    """(score, range, basis, reliability). Falls back to the parent skill with downgraded reliability."""
    cur = inputs.current.get(skill_id)
    if cur and cur.score is not None:
        basis, score, reliability = "direct", cur.score, cur.reliability
    else:
        parent = inputs.skill_parents.get(skill_id)
        pcur = inputs.current.get(parent) if parent else None
        if not (pcur and pcur.score is not None):
            return None, None, "none", "none"
        basis, score, reliability = f"parent:{parent}", pcur.score, DOWNGRADE[pcur.reliability]
    band = UNCERTAINTY_BAND.get(reliability, 20.0) * (1.5 if basis != "direct" else 1.0)
    return score, (max(0.0, round(score - band, 1)), min(100.0, round(score + band, 1))), basis, reliability


STRONG_MARGIN = 5.0  # the low end of the estimate range may sit at most this far below the target


def classify(target: float, score: float | None, reliability: str,
             score_range: tuple[float, float] | None = None) -> GapStatus:
    """Strong only when the estimate meets the target with medium/high reliability AND the low end of
    its uncertainty range is within STRONG_MARGIN of the target; otherwise 'on track, unconfirmed'."""
    if score is None:
        return GapStatus.MISSING
    if score < target:
        return GapStatus.WEAK
    low = score_range[0] if score_range else score
    if reliability in ("high", "medium") and low >= target - STRONG_MARGIN:
        return GapStatus.STRONG
    return GapStatus.ON_TRACK_UNCONFIRMED


def calculate_skill_gap(req: SkillRequirement, inputs: GapInputs) -> SkillGap:
    """Gap for one required skill (no priority yet)."""
    score, rng, basis, reliability = estimate_current(req.skill_id, inputs)
    status = classify(req.target_score, score, reliability, rng)
    gap = round(max(0.0, req.target_score - score), 2) if score is not None else None
    gap_range = (round(max(0.0, req.target_score - rng[1]), 1), round(max(0.0, req.target_score - rng[0]), 1)) \
        if rng else None
    cur = inputs.current.get(req.skill_id)
    links = inputs.course_links.get(req.skill_id, ())
    return SkillGap(
        skill_id=req.skill_id, skill_name=req.skill_name, required_score=req.target_score,
        required_level=req.level, requirement_sources=req.sources,
        current_score=round(score, 2) if score is not None else None, current_range=rng, estimate_basis=basis,
        reliability=reliability, gap=gap, gap_range=gap_range, status=status,
        self_declared_rating=cur.self_declared_rating if cur else None,
        projects=inputs.projects.get(req.skill_id, ()),
        course_exposure=tuple(f"{l.course_code} ({l.status})" for l in links),
        prerequisites=(),
    )


def _attach_prerequisites(gaps: dict[str, SkillGap], inputs: GapInputs) -> dict[str, SkillGap]:
    out = {}
    for sid, g in gaps.items():
        infos = []
        for pre in inputs.skill_prerequisites.get(sid, ()):
            if pre in gaps:
                infos.append(PrerequisiteInfo(pre, gaps[pre].skill_name, gaps[pre].status.value, gaps[pre].current_score))
            else:
                score, rng, _, rel = estimate_current(pre, inputs)
                status = "not_required" if score is None else f"not_required ({classify(50.0, score, rel, rng).value})"
                infos.append(PrerequisiteInfo(pre, inputs.skill_names.get(pre, pre), status, score))
        out[sid] = replace(g, prerequisites=tuple(infos))
    return out


# --------------------------------------------------------------------------- priority
def _dependents(skill_id: str, candidates: set[str], prereqs: dict[str, tuple[str, ...]]) -> set[str]:
    """Skills in ``candidates`` that need ``skill_id`` directly or transitively."""
    found: set[str] = set()
    for other in sorted(candidates):
        stack, seen = list(prereqs.get(other, ())), set()
        while stack:
            p = stack.pop()
            if p in seen:
                continue
            seen.add(p)
            if p == skill_id:
                found.add(other)
                break
            stack.extend(prereqs.get(p, ()))
    found.discard(skill_id)
    return found


def _days_until(today: str, when: str) -> int:
    return (date.fromisoformat(when) - date.fromisoformat(today)).days


def priority_components(g: SkillGap, inputs: GapInputs, unmet: set[str]) -> tuple[PriorityComponent, ...]:
    comps: list[PriorityComponent] = []

    def add(name: str, value: float, explanation: str) -> None:
        value = round(min(1.0, max(0.0, value)), 4)
        comps.append(PriorityComponent(name, value, WEIGHTS[name], round(value * WEIGHTS[name], 4), explanation))

    # gap severity
    if g.status is GapStatus.WEAK:
        add("gap_severity", (g.gap or 0) / FULL_SEVERITY_GAP,
            f"About {g.gap:.0f} points below the {g.required_level} target ({g.required_score:.0f}).")
    elif g.status is GapStatus.MISSING:
        add("gap_severity", MISSING_SEVERITY, f"No graded or diagnostic evidence yet; the gap to the "
            f"{g.required_level} target is unknown.")
    elif g.status is GapStatus.ON_TRACK_UNCONFIRMED:
        add("gap_severity", UNCONFIRMED_SEVERITY,
            "Estimate meets the target, but the evidence is thin or the margin is too small to be sure.")
    else:
        add("gap_severity", 0.0, "Already meets the target.")

    # career relevance
    best, best_src = 0.0, None
    for s in g.requirement_sources:
        if s.kind != "career_goal":
            continue
        v = s.relevance_weight * INTEREST_FACTOR.get(s.interest_priority or 4, 0.5)
        if v > best:
            best, best_src = v, s
    add("career_relevance", best,
        f"{best_src.relevance.capitalize()} skill for {best_src.label} (your #{best_src.interest_priority} interest)."
        if best_src else "Not required by your selected career goals.")

    # academic importance
    best, note = 0.0, "Not part of your current courses."
    for link in inputs.course_links.get(g.skill_id, ()):
        if link.status in ("in_progress", "failed_backlog"):
            v = 1.0 if link.primary else 0.6
            why = "backlog to clear" if link.status == "failed_backlog" else "this semester"
            text = f"Covered by {link.course_code} ({why})."
        elif link.status == "planned":
            v, text = 0.3, f"Covered by {link.course_code}, which you plan to take."
        else:
            continue
        if v > best:
            best, note = v, text
    add("academic_importance", best, note)

    # upcoming exams
    best, note = 0.0, "No scheduled exam for a course covering this skill."
    for link in inputs.course_links.get(g.skill_id, ()):
        for exam in inputs.upcoming_exams.get(link.course_code, ()):
            days = _days_until(inputs.today, exam.date)
            if days < 0:
                continue
            v = 1.0 if days <= 14 else 0.7 if days <= 30 else 0.4 if days <= 60 else 0.2
            if exam.assessment_type not in ("mid_semester", "end_semester"):
                v *= 0.6
            if v > best:
                best = v
                note = f"{link.course_code} {exam.assessment_type.replace('_', '-')} in {days} day(s) ({exam.date})."
    add("upcoming_exams", best, note)

    # prerequisite leverage
    deps = _dependents(g.skill_id, unmet, inputs.skill_prerequisites)
    others = max(1, len(unmet - {g.skill_id}))
    names = ", ".join(sorted(inputs.skill_names.get(d, d) for d in deps))
    add("prerequisite_leverage", len(deps) / others,
        f"Needed first for: {names}." if deps else "No other unmet required skill depends on it.")

    # evidence uncertainty
    unc = UNCERTAINTY_VALUE.get(g.reliability, 1.0)
    text = {"none": "No objective evidence; assess it early.", "low": "Evidence is thin; worth re-assessing.",
            "medium": "Evidence is moderate; a re-check would sharpen the estimate.",
            "high": "Evidence is strong."}[g.reliability]
    if g.estimate_basis.startswith("parent:"):
        text += f" Estimate borrowed from {inputs.skill_names.get(g.estimate_basis[7:], g.estimate_basis[7:])}."
    add("evidence_uncertainty", unc, text)
    return tuple(comps)


def high_priority_capacity(weekly_hours: float | None) -> int:
    if weekly_hours is None:
        return DEFAULT_HIGH_CAPACITY
    return max(1, min(MAX_HIGH_CAPACITY, int(weekly_hours // HOURS_PER_HIGH_SLOT)))


def _order_within_tier(items: list[SkillGap], prereqs: dict[str, tuple[str, ...]]) -> list[SkillGap]:
    """Highest score first, but never before an unmet prerequisite in the same tier."""
    remaining = {g.skill_id: g for g in items}
    ordered: list[SkillGap] = []
    while remaining:
        ready = [g for g in remaining.values()
                 if not any(p in remaining for p in prereqs.get(g.skill_id, ()))] or list(remaining.values())
        nxt = min(ready, key=lambda g: (-g.priority_score, g.skill_id))
        ordered.append(nxt)
        del remaining[nxt.skill_id]
    return ordered


def rank_priorities(gaps: Iterable[SkillGap], inputs: GapInputs) -> tuple[list[SkillGap], int]:
    """Score, tier and rank gaps. Returns (gaps in final order, high-tier capacity)."""
    gaps = sorted(gaps, key=lambda g: g.skill_id)
    unmet = {g.skill_id for g in gaps if g.status is not GapStatus.STRONG}
    scored: dict[str, SkillGap] = {}
    for g in gaps:
        comps = priority_components(g, inputs, unmet)
        total = round(sum(c.contribution for c in comps), 4)
        scored[g.skill_id] = replace(g, priority_score=total, components=comps)

    capacity = high_priority_capacity(inputs.weekly_study_hours)
    candidates = sorted((g for g in scored.values() if g.status is not GapStatus.STRONG),
                        key=lambda g: (-g.priority_score, g.skill_id))
    tiers: dict[str, PriorityTier] = {}
    extra_reasons: dict[str, list[str]] = {}

    def unmet_prereq_closure(skill_id: str) -> list[str]:
        """Unmet required prerequisites (transitive), foundations first, in a fixed order."""
        out: list[str] = []

        def visit(s: str) -> None:
            for pre in sorted(inputs.skill_prerequisites.get(s, ())):
                if pre in unmet and pre not in out:
                    visit(pre)
                    out.append(pre)

        visit(skill_id)
        return out

    # High tier: highest scores first; a skill enters only together with its unmet
    # prerequisites, and only if they all fit within the time-based capacity.
    high: list[str] = []
    for g in candidates:
        if g.priority_score < HIGH_THRESHOLD or g.skill_id in high:
            continue
        needed = [p for p in unmet_prereq_closure(g.skill_id) if p not in high]
        if len(high) + len(needed) + 1 <= capacity:
            for p in needed:
                high.append(p)
                extra_reasons.setdefault(p, []).append(f"Pulled forward: needed before {g.skill_name}.")
            high.append(g.skill_id)
        elif needed:
            names = ", ".join(scored[p].skill_name for p in needed)
            extra_reasons.setdefault(g.skill_id, []).append(f"Start after its prerequisites: {names}.")
        else:
            extra_reasons.setdefault(g.skill_id, []).append(
                "Would be high priority, but your available weekly time limits how many skills to focus on at once.")
    for sid in high:
        tiers[sid] = PriorityTier.HIGH
    medium_count = 0
    for g in candidates:
        if g.skill_id in tiers:
            continue
        if g.priority_score >= MEDIUM_THRESHOLD and medium_count < 2 * capacity:
            tiers[g.skill_id], medium_count = PriorityTier.MEDIUM, medium_count + 1
        else:
            tiers[g.skill_id] = PriorityTier.LATER

    # A skill never sits in a higher tier than one of its unmet prerequisites.
    tier_rank = {PriorityTier.HIGH: 0, PriorityTier.MEDIUM: 1, PriorityTier.LATER: 2}
    changed = True
    while changed:
        changed = False
        for sid in sorted(tiers):
            for pre in unmet_prereq_closure(sid):
                if pre in tiers and tier_rank[tiers[pre]] > tier_rank[tiers[sid]]:
                    tiers[sid] = tiers[pre]
                    changed = True
                    if not any("Start after" in r for r in extra_reasons.get(sid, [])):
                        extra_reasons.setdefault(sid, []).append(
                            f"Placed after its prerequisite {scored[pre].skill_name}.")

    ordered: list[SkillGap] = []
    for tier in (PriorityTier.HIGH, PriorityTier.MEDIUM, PriorityTier.LATER):
        members = [replace(scored[s], tier=tier) for s, t in tiers.items() if t is tier]
        ordered.extend(_order_within_tier(members, inputs.skill_prerequisites))
    strong = sorted((g for g in scored.values() if g.status is GapStatus.STRONG),
                    key=lambda g: (-(g.current_score or 0), g.skill_id))

    final: list[SkillGap] = []
    for rank, g in enumerate(ordered, start=1):
        reasons = [c.explanation for c in sorted(g.components, key=lambda c: (-c.contribution, c.name))
                   if c.contribution > 0] + extra_reasons.get(g.skill_id, [])
        if g.self_declared_rating is not None:
            reasons.append(f"You rated yourself {g.self_declared_rating}/5 (a claim, not counted as evidence).")
        if g.projects:
            reasons.append(f"Project experience claimed: {', '.join(g.projects)} (unverified).")
        final.append(replace(g, rank=rank, reasons=tuple(reasons)))
    for g in strong:
        final.append(replace(g, tier=PriorityTier.NOT_NEEDED, rank=None, reasons=(
            f"Meets the {g.required_level} target ({g.current_display} vs {g.required_score:.0f}) "
            f"with {g.reliability} reliability.",)))
    return final, capacity


def analyse_gaps(inputs: GapInputs) -> tuple[list[SkillGap], int]:
    """Calculate every required skill's gap, then rank. Pure and deterministic."""
    gaps = {r.skill_id: calculate_skill_gap(r, inputs) for r in inputs.requirements}
    gaps = _attach_prerequisites(gaps, inputs)
    return rank_priorities(gaps.values(), inputs)


def course_links_for(subjects: Iterable[tuple[str, str, int | None]], course_skills: dict[str, tuple[str, ...]]
                     ) -> dict[str, tuple[CourseLink, ...]]:
    """skill_id -> courses covering it. subjects are (course_code, status, semester)."""
    links: dict[str, list[CourseLink]] = {}
    for code, status, semester in subjects:
        for idx, skill_id in enumerate(course_skills.get(code, ())):
            links.setdefault(skill_id, []).append(CourseLink(code, status, idx == 0, semester))
    return {k: tuple(sorted(v, key=lambda l: (l.course_code, l.status))) for k, v in sorted(links.items())}


def current_from_report(report_skills: Iterable) -> dict[str, CurrentSkill]:
    """Adapt Assessment Engine SkillProficiency objects (or dicts) to CurrentSkill."""
    out: dict[str, CurrentSkill] = {}
    for s in report_skills:
        get = s.get if isinstance(s, dict) else (lambda k, _s=s: getattr(_s, k))
        rel = get("reliability")
        out[get("skill_id")] = CurrentSkill(get("skill_id"), get("score"), getattr(rel, "value", rel),
                                            get("self_declared_rating"))
    return out
