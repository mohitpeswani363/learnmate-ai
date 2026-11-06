"""Pure, deterministic roadmap planning.

``build_roadmap(PlannerInputs, Catalogue) -> RoadmapDraft`` never touches the
database or an LLM. The same inputs always give the same focus list, tasks
and schedule.

Subject focus score (each component 0-1):
    credits 0.15, performance need 0.25, trend 0.10, learning gaps 0.20,
    upcoming exam 0.20, course importance 0.10

Weekly time budget (from the student's real weekly hours):
    10% is left unscheduled as a buffer. The rest is split between academic
    work, placement preparation and revision/assessment, shifting toward
    academics when an exam is within 14 days.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta

from learnmate.knowledge_base import Course

from .catalogue import Catalogue, choose_resources
from .models import (
    CourseRecommendation,
    DayPlan,
    Explanation,
    FocusComponent,
    Priority,
    ResourcePick,
    RoadmapDraft,
    ScheduledSession,
    StudyTask,
    StudyTopic,
    SubjectFocus,
    TaskKind,
    TimeBudget,
    WeeklySchedule,
)

FOCUS_WEIGHTS = {"credits": 0.15, "performance_need": 0.25, "trend": 0.10, "learning_gaps": 0.20,
                 "upcoming_exam": 0.20, "course_importance": 0.10}
BUFFER_SHARE = 0.10
SLOT = 15                      # minutes; all allocations are multiples of this
MIN_TASK_MINUTES = 30
MIN_SUBJECT_MINUTES = 60
DEFAULT_SESSION = 60
MAX_DAY_MINUTES = 360          # never schedule more than 6 h of study on one day
MAX_DAY_SHARE = 0.40           # nor more than 40% of the week on one day
WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
MASTERED_TOPIC_PCT = 75.0
WEAK_TOPIC_PCT = 50.0


# --------------------------------------------------------------------------- inputs
@dataclass(frozen=True)
class SubjectInput:
    course_code: str
    subject_name: str
    credits: float | None
    completion_status: str          # in_progress / failed_backlog
    category: str | None
    primary_skill: str | None
    valid_percentages: tuple[float, ...]   # chronological
    trend: str
    trend_delta: float | None
    weightage_note: str
    topic_scores: dict[str, float]          # exam topic breakdown: topic -> percentage
    repeatedly_weak_topics: tuple[str, ...]
    next_exam: tuple[str, str] | None       # (assessment_type, date)
    primary_skill_status: str | None        # gap status of the primary skill, if analysed
    course: Course | None


@dataclass(frozen=True)
class SkillInput:
    skill_id: str
    skill_name: str
    status: str                 # gap status
    tier: str                   # high / medium / later / not_needed
    priority_score: float
    current_display: str
    required_score: float
    required_level: str
    reliability: str
    top_reasons: tuple[str, ...]
    career_label: str | None
    relevance: str | None


@dataclass(frozen=True)
class PlannerInputs:
    student_id: str
    today: str
    week_start: str
    current_semester: int
    weekly_hours: float
    session_length: int
    study_times: tuple[str, ...]
    unavailable_days: tuple[str, ...]
    preferences: tuple[str, ...]
    subjects: tuple[SubjectInput, ...]
    skills: tuple[SkillInput, ...]          # gap-analysis output, in priority order
    diagnostic_levels: dict[str, int]       # skill -> highest level passed in latest diagnostic
    diagnostic_topics: dict[str, tuple[int, int]]  # topic -> (correct, attempted) over completed diagnostics
    diagnosable_skills: tuple[str, ...]
    has_career_goals: bool
    future_courses: tuple[Course, ...]      # curriculum courses after the current semester
    first_year_backlog: tuple[str, ...]
    data_is_simulated: bool = False
    evidence_summary: dict = field(default_factory=dict)
    # Module 9: topics whose study task the student marked done in the active plan. They are not re-assigned,
    # but they are NOT treated as mastered (mastery needs graded or diagnostic evidence).
    studied_topics: tuple[str, ...] = ()


# --------------------------------------------------------------------------- helpers
def _round_slot(minutes: float) -> int:
    return int(minutes // SLOT) * SLOT


def _days_until(today: str, when: str) -> int:
    return (date.fromisoformat(when) - date.fromisoformat(today)).days


def _component(name: str, value: float, explanation: str) -> FocusComponent:
    value = round(min(1.0, max(0.0, value)), 4)
    return FocusComponent(name, value, FOCUS_WEIGHTS[name], round(value * FOCUS_WEIGHTS[name], 4), explanation)


def mastered_topics(inputs: PlannerInputs) -> set[str]:
    """Topics with demonstrated mastery: all diagnostic attempts correct, or exam topic marks >= 75%."""
    done = {t for t, (c, a) in inputs.diagnostic_topics.items() if a > 0 and c == a}
    for s in inputs.subjects:
        done |= {t for t, pct in s.topic_scores.items() if pct >= MASTERED_TOPIC_PCT}
    weak = weak_topics(inputs)
    return done - weak


def weak_topics(inputs: PlannerInputs) -> set[str]:
    weak = {t for t, (c, a) in inputs.diagnostic_topics.items() if a > 0 and c / a < 0.5}
    for s in inputs.subjects:
        weak |= {t for t, pct in s.topic_scores.items() if pct < WEAK_TOPIC_PCT}
        weak |= set(s.repeatedly_weak_topics)
    return weak


# --------------------------------------------------------------------------- 1. subject focus
def score_subjects(inputs: PlannerInputs) -> tuple[SubjectFocus, ...]:
    """Prioritised subject-wise focus list for current and backlog subjects."""
    if not inputs.subjects:
        return ()
    max_credits = max((s.credits or 0) for s in inputs.subjects) or 1.0
    scored = []
    for s in inputs.subjects:
        comps = []
        credits_text = f"{s.credits:g} credits" if s.credits is not None else "credits unknown"
        comps.append(_component("credits", (s.credits or 0) / max_credits, f"{s.course_code} carries {credits_text}."))

        pcts = s.valid_percentages
        recent = round(sum(pcts[-2:]) / len(pcts[-2:]), 2) if pcts else None
        average = round(sum(pcts) / len(pcts), 2) if pcts else None
        if recent is None:
            comps.append(_component("performance_need", 0.5, "No marks recorded yet, so performance is unknown."))
        else:
            comps.append(_component("performance_need", (75 - recent) / 50,
                                    f"Recent results average {recent:.0f}% (last {min(2, len(pcts))} assessment(s))."))

        trend_value = {"declining": 1.0, "stable": 0.3, "insufficient_data": 0.3, "improving": 0.0}.get(s.trend, 0.3)
        trend_text = {"declining": f"Results are declining ({s.trend_delta:+.0f} points)." if s.trend_delta is not None
                      else "Results are declining.",
                      "improving": f"Results are improving ({s.trend_delta:+.0f} points)." if s.trend_delta is not None
                      else "Results are improving.",
                      "stable": "Results are stable."}.get(s.trend, "Not enough dated results to see a trend.")
        comps.append(_component("trend", trend_value, trend_text))

        if s.repeatedly_weak_topics:
            gap_value = 1.0
            gap_text = "Repeatedly weak topic(s): " + ", ".join(t.replace("_", " ") for t in s.repeatedly_weak_topics) + "."
        elif any(p < WEAK_TOPIC_PCT for p in s.topic_scores.values()):
            gap_value, gap_text = 0.7, "Some topics scored below 50% in topic-level marks."
        elif s.primary_skill_status in ("weak", "missing"):
            gap_value = 0.6 if s.primary_skill_status == "weak" else 0.4
            gap_text = f"Its main skill is {s.primary_skill_status} in your skill-gap analysis."
        else:
            gap_value, gap_text = 0.0, "No specific learning gap identified."
        comps.append(_component("learning_gaps", gap_value, gap_text))

        exam_text = None
        if s.next_exam:
            days = _days_until(inputs.today, s.next_exam[1])
            v = 1.0 if days <= 14 else 0.7 if days <= 30 else 0.4 if days <= 60 else 0.2
            if s.next_exam[0] not in ("mid_semester", "end_semester"):
                v *= 0.6
            exam_text = f"{s.next_exam[0].replace('_', '-')} on {s.next_exam[1]} ({days} days)"
            comps.append(_component("upcoming_exam", v, f"Next exam: {exam_text}."))
        else:
            comps.append(_component("upcoming_exam", 0.0, "No upcoming exam date recorded."))

        if s.completion_status == "failed_backlog":
            imp, imp_text = 1.0, "Backlog: you must clear this course."
        elif s.category == "core":
            imp, imp_text = 0.6, "Core course in the B.Tech CSE curriculum."
        else:
            imp, imp_text = 0.3, "Course category not confirmed in the knowledge base."
        comps.append(_component("course_importance", imp, imp_text))

        total = round(sum(c.contribution for c in comps), 4)
        scored.append((s, total, tuple(comps), recent, average, exam_text))

    scored.sort(key=lambda x: (-x[1], x[0].course_code))
    out = []
    for rank, (s, total, comps, recent, average, exam_text) in enumerate(scored, start=1):
        priority = Priority.HIGH if total >= 0.45 else Priority.MEDIUM if total >= 0.30 else Priority.LOW
        top = [c.explanation for c in sorted(comps, key=lambda c: (-c.contribution, c.name)) if c.contribution > 0][:3]
        weak = tuple(sorted({*s.repeatedly_weak_topics, *(t for t, p in s.topic_scores.items() if p < WEAK_TOPIC_PCT)}))
        out.append(SubjectFocus(
            course_code=s.course_code, subject_name=s.subject_name, credits=s.credits,
            completion_status=s.completion_status, recent_percentage=recent, average_percentage=average,
            trend=s.trend, weightage_note=s.weightage_note, weak_topics=weak, next_exam=exam_text,
            focus_score=total, components=comps, priority=priority, rank=rank, explanation=" ".join(top),
        ))
    return tuple(out)


# --------------------------------------------------------------------------- 2. time budget
def time_budget(inputs: PlannerInputs, focus: Sequence[SubjectFocus], placement_skills: Sequence[SkillInput]) -> TimeBudget:
    available = int(round(inputs.weekly_hours * 60))
    buffer = available - _round_slot(available * (1 - BUFFER_SHARE))
    schedulable = available - buffer
    exam_soon = any(s.next_exam and _days_until(inputs.today, s.next_exam[1]) <= 14 for s in inputs.subjects)
    has_academic = bool(focus)
    has_placement = inputs.has_career_goals and bool(placement_skills)
    if has_academic and has_placement:
        shares, reason = ((0.60, 0.25, 0.15), "An exam is within 14 days, so academics get more time.") if exam_soon \
            else ((0.45, 0.40, 0.15), "No exam within 14 days: time is shared between coursework and placement preparation.")
    elif has_academic:
        shares, reason = (0.80, 0.0, 0.20), "No placement skills to schedule, so the week focuses on coursework."
    elif has_placement:
        shares, reason = (0.0, 0.80, 0.20), "No current courses to schedule, so the week focuses on placement skills."
    else:
        shares, reason = (0.0, 0.0, 1.0), "Nothing to prioritise yet; the week is revision and assessment only."
    academic = _round_slot(schedulable * shares[0])
    placement = _round_slot(schedulable * shares[1])
    revision = _round_slot(schedulable - academic - placement)
    return TimeBudget(available, available - academic - placement - revision, academic, placement, revision, reason)


# --------------------------------------------------------------------------- 3. tasks
def _ordered_topics(skill_id: str, catalogue: Catalogue, inputs: PlannerInputs, first: Sequence[str],
                    mastered: set[str], used: set[str]) -> list[StudyTopic]:
    """Weak topics first, then catalogue order, skipping mastered and already-demonstrated levels."""
    passed = inputs.diagnostic_levels.get(skill_id, 0)
    weak = weak_topics(inputs)
    picked: list[StudyTopic] = []
    for t in first:
        topic = catalogue.topics.get(t)
        if topic and topic.id not in used and topic.id not in mastered and topic not in picked:
            picked.append(topic)
    for topic in catalogue.topics_for(skill_id):
        if topic in picked or topic.id in used or topic.id in mastered:
            continue
        if topic.level <= passed and topic.id not in weak:
            continue  # level already demonstrated in a diagnostic; do not repeat
        picked.append(topic)
    return picked


def _fill(topics: list[StudyTopic], minutes: int) -> list[tuple[StudyTopic, int, bool]]:
    """(topic, minutes, is_partial) choices that fit within ``minutes``."""
    out, remaining = [], minutes
    for t in topics:
        if remaining < MIN_TASK_MINUTES:
            break
        take = min(t.minutes, _round_slot(remaining))
        if take < MIN_TASK_MINUTES:
            break
        out.append((t, take, take < t.minutes))
        remaining -= take
    return out


def _priority(p: str) -> Priority:
    return {"high": Priority.HIGH, "medium": Priority.MEDIUM}.get(p, Priority.LOW)


def academic_tasks(inputs: PlannerInputs, catalogue: Catalogue, focus: Sequence[SubjectFocus], budget_minutes: int,
                   mastered: set[str], used: set[str]) -> tuple[list[StudyTask], dict[str, int]]:
    subjects = {s.course_code: s for s in inputs.subjects}
    chosen = [f for f in focus if f.priority is not Priority.LOW] or list(focus[:1])
    while chosen and len(chosen) * MIN_SUBJECT_MINUTES > budget_minutes:
        chosen = chosen[:-1]
    total_score = sum(f.focus_score for f in chosen) or 1.0
    alloc: dict[str, int] = {}
    for f in chosen:
        alloc[f.course_code] = max(MIN_SUBJECT_MINUTES, _round_slot(budget_minutes * f.focus_score / total_score))
    while sum(alloc.values()) > budget_minutes:  # trim the lowest-ranked subject first
        code = max(alloc, key=lambda c: next(f.rank for f in chosen if f.course_code == c))
        alloc[code] -= SLOT
        if alloc[code] < MIN_SUBJECT_MINUTES:
            del alloc[code]
    tasks: list[StudyTask] = []
    for f in chosen:
        if f.course_code not in alloc:
            continue
        s = subjects[f.course_code]
        if not s.primary_skill:
            continue
        first = sorted(f.weak_topics, key=lambda t: (s.topic_scores.get(t, 100.0), t))
        topics = _ordered_topics(s.primary_skill, catalogue, inputs, first, mastered, used)
        for topic, minutes, partial in _fill(topics, alloc[f.course_code]):
            used.add(topic.id)
            tasks.append(_academic_task(len(tasks) + 1, s, f, topic, minutes, partial, inputs, catalogue))
    return tasks, alloc


def _academic_task(n: int, s: SubjectInput, f: SubjectFocus, topic: StudyTopic, minutes: int, partial: bool,
                   inputs: PlannerInputs, catalogue: Catalogue) -> StudyTask:
    primary, alts = choose_resources(catalogue, topic, inputs.preferences, s.course)
    credits = f"{s.credits:g}-credit " if s.credits is not None else ""
    kind = "backlog course you need to clear" if s.completion_status == "failed_backlog" else \
        "course you are taking this semester"
    why_now = f"Next {f.next_exam}." if f.next_exam else f"Ranked #{f.rank} in your subject focus list."
    if s.trend == "declining":
        why_now += " Your recent results have dropped."
    if s.valid_percentages:
        marks = (f"Your recorded {s.course_code} results average {f.average_percentage:.0f}% "
                 f"(recent {f.recent_percentage:.0f}%, trend: {s.trend.replace('_', ' ')}).")
    else:
        marks = f"No {s.course_code} marks are recorded yet."
    if topic.id in s.topic_scores:
        marks += f" '{topic.title}' scored {s.topic_scores[topic.id]:.0f}% in your topic-level marks"
        marks += ", so it comes first." if topic.id in f.weak_topics else "."
    elif not s.topic_scores:
        marks += " Topic-level marks are not recorded, so topics follow the syllabus order."
    correct, attempted = inputs.diagnostic_topics.get(topic.id, (0, 0))
    if attempted and correct < attempted:
        marks += (f" You answered {correct} of {attempted} diagnostic question(s) on it correctly, "
                  "so it is included despite other evidence.")
    return StudyTask(
        id=f"A{n:02d}", kind=TaskKind.ACADEMIC, subject_or_skill=f"{s.course_code} {s.subject_name}",
        skill_id=topic.skill_id, course_code=s.course_code, topic_id=topic.id,
        topic=topic.title + (" (part 1)" if partial else ""), what_to_study=topic.study, resource=primary,
        alternative_resources=alts, practice_activity=topic.practice, estimated_minutes=minutes,
        completion_criteria=("Finish the first part: " if partial else "") + topic.completion,
        priority=f.priority,
        explanation=Explanation(
            why_important=f"{s.course_code} is a {credits}{kind}.",
            why_now=why_now,
            marks_influence=marks,
            activity_rationale=f"Active practice with checkable answers. {primary.why}",
            expected_improvement=f"You should be able to meet this: {topic.completion} Check it against your next "
                                 f"{s.course_code} assessment.",
        ),
    )


def placement_tasks(inputs: PlannerInputs, catalogue: Catalogue, skills: Sequence[SkillInput], budget_minutes: int,
                    mastered: set[str], used: set[str]) -> tuple[list[StudyTask], dict[str, int], list[str]]:
    notes: list[str] = []
    eligible = [s for s in skills if catalogue.topics_for(s.skill_id)]
    for s in skills:
        if s not in eligible:
            notes.append(f"{s.skill_name} has no study topics in the catalogue yet; it is not scheduled.")
    while eligible and len(eligible) * MIN_SUBJECT_MINUTES > budget_minutes:
        eligible = eligible[:-1]
    total = sum(s.priority_score for s in eligible) or 1.0
    alloc = {s.skill_id: max(MIN_SUBJECT_MINUTES, _round_slot(budget_minutes * s.priority_score / total)) for s in eligible}
    while sum(alloc.values()) > budget_minutes:
        last = [s.skill_id for s in eligible if s.skill_id in alloc][-1]
        alloc[last] -= SLOT
        if alloc[last] < MIN_SUBJECT_MINUTES:
            del alloc[last]
    weak = weak_topics(inputs)

    # First pass: choose topics within each skill's allocation.
    plan: list[tuple[SkillInput, StudyTopic, int, bool]] = []
    leftover = budget_minutes - sum(alloc.values())
    for s in eligible:
        if s.skill_id not in alloc:
            continue
        first = [t.id for t in catalogue.topics_for(s.skill_id) if t.id in weak]
        topics = _ordered_topics(s.skill_id, catalogue, inputs, first, mastered, used)
        if not topics:
            notes.append(f"All catalogue topics for {s.skill_name} are already demonstrated or covered this week.")
        chosen = _fill(topics, alloc[s.skill_id])
        for topic, minutes, partial in chosen:
            used.add(topic.id)
            plan.append((s, topic, minutes, partial))
        leftover += alloc[s.skill_id] - sum(m for _, m, _ in chosen)
    # Second pass: give unused minutes to the same skills (next topics), then to medium-tier career skills.
    extra_skills = list(eligible) + [s for s in inputs.skills if s.tier == "medium" and s.relevance is not None
                                     and s not in eligible and catalogue.topics_for(s.skill_id)]
    for s in extra_skills:
        if leftover < MIN_TASK_MINUTES:
            break
        first = [t.id for t in catalogue.topics_for(s.skill_id) if t.id in weak]
        for topic, minutes, partial in _fill(_ordered_topics(s.skill_id, catalogue, inputs, first, mastered, used),
                                             leftover):
            used.add(topic.id)
            plan.append((s, topic, minutes, partial))
            leftover -= minutes
    order = {s.skill_id: i for i, s in enumerate(extra_skills)}
    plan.sort(key=lambda x: order[x[0].skill_id])  # keep each skill's topics together, in priority order

    tasks: list[StudyTask] = []
    for s, topic, minutes, partial in plan:
        primary, alts = choose_resources(catalogue, topic, inputs.preferences)
        passed = inputs.diagnostic_levels.get(s.skill_id, 0)
        marks = f"Current estimate {s.current_display} against the {s.required_level} target ({s.required_score:.0f}); " \
                f"evidence reliability: {s.reliability}."
        if passed:
            marks += f" Your diagnostic shows level {passed} already, so earlier topics are skipped."
        if topic.id in weak:
            marks += f" '{topic.title}' was weak in your diagnostic or exam topic marks."
        tasks.append(StudyTask(
            id=f"P{len(tasks) + 1:02d}", kind=TaskKind.PLACEMENT, subject_or_skill=s.skill_name,
            skill_id=s.skill_id, course_code=None, topic_id=topic.id,
            topic=topic.title + (" (part 1)" if partial else ""), what_to_study=topic.study, resource=primary,
            alternative_resources=alts, practice_activity=topic.practice, estimated_minutes=minutes,
            completion_criteria=("Finish the first part: " if partial else "") + topic.completion,
            priority=_priority(s.tier),
            explanation=Explanation(
                why_important=(f"{s.skill_name} is a {s.relevance} skill for {s.career_label} "
                               "(LearnMate guidance, not a hiring rule).") if s.career_label
                else f"{s.skill_name} is needed for your current courses.",
                why_now=next((r for r in s.top_reasons if "your #" not in r),
                     f"{s.tier.capitalize()} priority in your skill-gap analysis."),
                marks_influence=marks,
                activity_rationale=f"Builds the skill through practice you can check. {primary.why}",
                expected_improvement=f"You should be able to meet this: {topic.completion} "
                                     "Re-take the diagnostic to confirm progress." if s.skill_id in inputs.diagnosable_skills
                else f"You should be able to meet this: {topic.completion}",
            ),
        ))
    return tasks, alloc, notes


def revision_tasks(inputs: PlannerInputs, catalogue: Catalogue, skills: Sequence[SkillInput], budget_minutes: int,
                   placement: Sequence[StudyTask]) -> list[StudyTask]:
    tasks: list[StudyTask] = []
    remaining = budget_minutes
    diag = catalogue.resources["LEARNMATE-DIAGNOSTIC"]
    notebook = ResourcePick("LEARNMATE-NOTEBOOK", "Your revision notebook", None, "institute_material",
                            "Collects the mistakes you logged during the week's practice.")

    def add(task: StudyTask) -> None:
        nonlocal remaining
        tasks.append(task)
        remaining -= task.estimated_minutes

    if remaining >= 30:
        add(StudyTask(
            id="R01", kind=TaskKind.REVISION, subject_or_skill="Revision notebook", skill_id=None, course_code=None,
            topic_id=None, topic="Weekly mistake review",
            what_to_study="Re-read every mistake you logged this week and redo each one without looking at the answer.",
            resource=notebook, alternative_resources=(), practice_activity="Redo each logged mistake from scratch.",
            estimated_minutes=30, completion_criteria="Every logged mistake re-solved correctly.",
            priority=Priority.MEDIUM,
            explanation=Explanation(
                why_important="Revisiting mistakes is how practice turns into lasting skill.",
                why_now="End-of-week review while the mistakes are fresh.",
                marks_influence="Based on the mistakes you log this week, not on earlier marks.",
                activity_rationale="Re-solving without the answer tests recall rather than recognition.",
                expected_improvement="Fewer repeats of the same mistakes in next week's practice.",
            )))
    # Diagnostics for prioritised skills that have little or no objective evidence.
    for s in skills:
        if remaining < 20 or s.skill_id not in inputs.diagnosable_skills:
            continue
        if s.reliability not in ("none", "low"):
            continue
        add(StudyTask(
            id=f"R{len(tasks) + 1:02d}", kind=TaskKind.ASSESSMENT, subject_or_skill=s.skill_name, skill_id=s.skill_id,
            course_code=None, topic_id=None, topic=f"{s.skill_name} diagnostic",
            what_to_study="No preparation needed: this measures where you are now.",
            resource=ResourcePick(diag.id, diag.title, None, diag.verification, "Short adaptive test graded by LearnMate."),
            alternative_resources=(), practice_activity="Answer the adaptive questions honestly, without notes.",
            estimated_minutes=20, completion_criteria="Diagnostic completed.", priority=_priority(s.tier),
            explanation=Explanation(
                why_important=f"{s.skill_name} is in your {s.tier}-priority list.",
                why_now=f"Evidence for this skill is {'missing' if s.reliability == 'none' else 'thin'}, "
                        "so the plan cannot tell which topics you need.",
                marks_influence=f"Current estimate: {s.current_display}.",
                activity_rationale="A short objective test gives evidence that self-ratings cannot.",
                expected_improvement="A clearer skill estimate, so next week's plan can skip what you already know.",
            )))
    # Retake for the top placement skill studied this week.
    studied = []
    for t in placement:
        if t.skill_id in inputs.diagnosable_skills and t.skill_id not in studied:
            studied.append(t.skill_id)
    if studied and remaining >= 20:
        sk = next(s for s in skills if s.skill_id == studied[0])
        add(StudyTask(
            id=f"R{len(tasks) + 1:02d}", kind=TaskKind.ASSESSMENT, subject_or_skill=sk.skill_name, skill_id=sk.skill_id,
            course_code=None, topic_id=None, topic=f"Retake the {sk.skill_name} diagnostic",
            what_to_study="Retake at the end of the week, after this week's practice.",
            resource=ResourcePick(diag.id, diag.title, None, diag.verification, "Measures progress objectively."),
            alternative_resources=(), practice_activity="Take the diagnostic without notes.",
            estimated_minutes=20, completion_criteria="Diagnostic completed; compare the level with your last attempt.",
            priority=Priority.MEDIUM,
            explanation=Explanation(
                why_important=f"{sk.skill_name} is your top placement focus this week.",
                why_now="Measuring after a week of practice shows whether the plan is working.",
                marks_influence=f"Current estimate before this week: {sk.current_display}.",
                activity_rationale="The same adaptive test makes before/after comparable.",
                expected_improvement="Evidence for next week's plan; a higher level means topics can be skipped.",
            )))
    # Short spaced review of exam topics marked weak.
    for s in inputs.subjects:
        for t in s.repeatedly_weak_topics:
            topic = catalogue.topics.get(t)
            if topic is None or remaining < 30:
                continue
            add(StudyTask(
                id=f"R{len(tasks) + 1:02d}", kind=TaskKind.REVISION, subject_or_skill=f"{s.course_code} {s.subject_name}",
                skill_id=topic.skill_id, course_code=s.course_code, topic_id=topic.id, topic=f"Quick review: {topic.title}",
                what_to_study=f"Without notes, write a one-page summary of {topic.title.lower()}, then check it.",
                resource=choose_resources(catalogue, topic, inputs.preferences, s.course)[0],
                alternative_resources=(), practice_activity="Redo 2 problems you got wrong earlier on this topic.",
                estimated_minutes=30, completion_criteria="Summary checked; both problems now correct.",
                priority=Priority.HIGH,
                explanation=Explanation(
                    why_important=f"{topic.title} is repeatedly weak in your {s.course_code} topic marks.",
                    why_now="Spaced review a few days after study helps it stick.",
                    marks_influence=f"It scored {s.topic_scores.get(t, 0):.0f}% across your topic-level marks.",
                    activity_rationale="Retrieval practice (writing from memory) is more effective than re-reading.",
                    expected_improvement="You can explain the topic without notes.",
                )))
    return tasks


# --------------------------------------------------------------------------- 4. schedule
def build_schedule(inputs: PlannerInputs, tasks: Sequence[StudyTask], budget: TimeBudget,
                   academic_exam_dates: dict[str, str]) -> WeeklySchedule:
    start = date.fromisoformat(inputs.week_start)
    days = [(start + timedelta(days=i)) for i in range(7)]
    names = [WEEKDAYS[d.weekday()] for d in days]
    available = [n not in inputs.unavailable_days for n in names]
    n_avail = sum(available) or 1
    session_len = inputs.session_length
    total = sum(t.estimated_minutes for t in tasks)
    # Daily cap: about 1.3x an even spread, never more than 6 h, and (with 2+ free days) never
    # more than 40% of the week on one day.
    cap = min(MAX_DAY_MINUTES, max(session_len, math.ceil(total / n_avail * 1.3 / SLOT) * SLOT))
    if n_avail > 1:
        cap = min(cap, max(session_len, _round_slot(total * MAX_DAY_SHARE)))
    loads = [0] * 7
    subjects_on_day: list[set[str]] = [set() for _ in range(7)]
    placed: list[list[ScheduledSession]] = [[] for _ in range(7)]
    last_day_for: dict[str, int] = {}   # topic / skill / course key -> last day it was studied
    order = {Priority.HIGH: 0, Priority.MEDIUM: 1, Priority.LOW: 2}
    kind_order = {TaskKind.ASSESSMENT: 0, TaskKind.ACADEMIC: 1, TaskKind.PLACEMENT: 2, TaskKind.REVISION: 3}
    times = inputs.study_times or (None,)

    def is_late(t: StudyTask) -> bool:
        """Reviews and retakes must come after the study they check."""
        return t.kind is TaskKind.REVISION or t.topic.startswith("Retake")

    def depends_on(t: StudyTask) -> list[str]:
        if t.topic.startswith("Retake"):
            return [f"skill:{t.skill_id}"]
        if t.kind is TaskKind.REVISION:
            return [f"topic:{t.topic_id}"] if t.topic_id else ["*"]
        return []

    def chunks_of(minutes: int) -> list[int]:
        out, left = [], minutes
        while left > 0:
            take = session_len if left - session_len >= MIN_TASK_MINUTES or left <= session_len else left
            out.append(min(take, left))
            left -= out[-1]
        return out

    ordered = sorted(tasks, key=lambda t: (is_late(t), t.kind is TaskKind.REVISION and t.topic_id is None,
                                           order[t.priority], kind_order[t.kind], t.id))
    for idx_task, t in enumerate(ordered):
        chunks = chunks_of(t.estimated_minutes)
        key = t.course_code or t.skill_id or t.id
        deadline = academic_exam_dates.get(t.course_code or "")
        deps = depends_on(t)
        earliest = 0
        for dep in deps:
            prior = max(last_day_for.values(), default=0) if dep == "*" else last_day_for.get(dep, -1)
            earliest = max(earliest, prior + 1 if prior >= 0 else 0)
        for i, minutes in enumerate(chunks):
            def fits(d: int, honour_order: bool = True) -> bool:
                if not available[d] or loads[d] + minutes > cap:
                    return False
                if deadline and days[d].isoformat() >= deadline:
                    return False
                return not honour_order or d >= earliest
            candidates = [d for d in range(7) if fits(d)] \
                or [d for d in range(7) if available[d] and loads[d] + minutes <= cap and d >= min(earliest, 6)] \
                or [d for d in range(7) if available[d] and loads[d] + minutes <= cap] \
                or [d for d in range(7) if available[d]]
            if is_late(t):
                d = min(candidates, key=lambda d: (-d, loads[d]))           # as late as possible
            elif t.kind is TaskKind.ASSESSMENT:
                d = min(candidates)                                          # measure first, early in the week
            else:
                d = min(candidates, key=lambda d: (key in subjects_on_day[d], loads[d], d))
            loads[d] += minutes
            subjects_on_day[d].add(key)
            for k in (f"topic:{t.topic_id}", f"skill:{t.skill_id}", f"course:{t.course_code}"):
                last_day_for[k] = max(last_day_for.get(k, -1), d)
            title = t.topic if len(chunks) == 1 else f"{t.topic} [{i + 1}/{len(chunks)}]"
            placed[d].append(ScheduledSession(t.id, t.kind, f"{t.subject_or_skill}: {title}", minutes,
                                              times[(idx_task + i) % len(times)]))
    exams_by_day: dict[str, list[str]] = {}
    for s in inputs.subjects:
        if s.next_exam:
            exams_by_day.setdefault(s.next_exam[1], []).append(f"{s.course_code} {s.next_exam[0].replace('_', '-')}")
    day_plans = tuple(DayPlan(days[i].isoformat(), names[i], available[i], tuple(placed[i]),
                              tuple(exams_by_day.get(days[i].isoformat(), ()))) for i in range(7))
    by_subject: dict[str, int] = {}
    by_kind: dict[str, int] = {}
    for t in tasks:
        by_subject[t.subject_or_skill] = by_subject.get(t.subject_or_skill, 0) + t.estimated_minutes
        by_kind[t.kind.value] = by_kind.get(t.kind.value, 0) + t.estimated_minutes
    return WeeklySchedule(inputs.week_start, day_plans, budget, dict(sorted(by_subject.items())),
                          dict(sorted(by_kind.items())), session_len)


# --------------------------------------------------------------------------- 5. course recommendations
def course_recommendations(inputs: PlannerInputs, focus: Sequence[SubjectFocus],
                           skills: Sequence[SkillInput]) -> tuple[CourseRecommendation, ...]:
    recs: list[CourseRecommendation] = []
    subjects = {s.course_code: s for s in inputs.subjects}
    for f in focus:
        c = subjects[f.course_code].course
        recs.append(CourseRecommendation(
            f.course_code, f.subject_name, c.semester if c else None, f.credits, "focus_now",
            f"#{f.rank} in your subject focus list ({f.priority.value} priority). {f.explanation}", (),
            c.provenance.source_url if c else None))
    priority_skills = {s.skill_id: s for s in skills if s.tier in ("high", "medium")}
    for c in inputs.future_courses:
        overlap = [priority_skills[s].skill_name for s in c.skills_covered if s in priority_skills]
        if not overlap:
            continue
        notes = ["Course prerequisites are not published in the official curriculum; confirm with the department."]
        if c.semester and c.semester >= 5 and inputs.first_year_backlog:
            notes.insert(0, "IIT Patna B.Tech Ordinance clause 8.4(a): all first-year courses must be passed before "
                            "registering for third-year courses. Pending: " + ", ".join(inputs.first_year_backlog) + ".")
        recs.append(CourseRecommendation(
            c.code, c.title, c.semester, c.credits, "prepare_for",
            f"Semester {c.semester} course in your curriculum that covers {', '.join(overlap)}, which your "
            "skill-gap analysis prioritises. Early preparation will carry over.", tuple(notes), c.provenance.source_url))
    return tuple(recs)


# --------------------------------------------------------------------------- entry point
def build_roadmap(inputs: PlannerInputs, catalogue: Catalogue) -> RoadmapDraft:
    """Build the full roadmap draft. Pure and deterministic."""
    notes: list[str] = []
    focus = score_subjects(inputs)
    placement_skills = [s for s in inputs.skills if s.tier == "high" and s.relevance is not None]
    if inputs.has_career_goals and not placement_skills:
        placement_skills = [s for s in inputs.skills if s.tier == "medium" and s.relevance is not None][:2]
    budget = time_budget(inputs, focus, placement_skills)
    mastered = mastered_topics(inputs)
    used: set[str] = set(inputs.studied_topics)
    a_tasks, a_alloc = academic_tasks(inputs, catalogue, focus, budget.academic_minutes, mastered, used)
    p_tasks, p_alloc, p_notes = placement_tasks(inputs, catalogue, placement_skills, budget.placement_minutes,
                                                mastered, used)
    notes.extend(p_notes)
    prioritised = [s for s in inputs.skills if s.tier in ("high", "medium")]
    r_tasks = revision_tasks(inputs, catalogue, prioritised, budget.revision_minutes, p_tasks)
    tasks = a_tasks + p_tasks + r_tasks
    exam_dates = {s.course_code: s.next_exam[1] for s in inputs.subjects if s.next_exam}
    schedule = build_schedule(inputs, tasks, budget, exam_dates)
    if mastered:
        titles = sorted(catalogue.topics[t].title if t in catalogue.topics else t.replace("_", " ") for t in mastered)
        notes.append("Skipped topics you have already demonstrated: " + ", ".join(titles) + ".")
    if inputs.studied_topics:
        titles = sorted(catalogue.topics[t].title if t in catalogue.topics else t.replace("_", " ")
                        for t in inputs.studied_topics)
        notes.append("Not repeated because you finished studying them in your previous plan: " + ", ".join(titles)
                     + ". A diagnostic or graded result is still needed before they count as mastered.")
    unscheduled = budget.available_minutes - schedule.total_minutes
    notes.append(f"{schedule.total_minutes} of your {budget.available_minutes} available minutes are scheduled; "
                 f"{unscheduled} are left free as a buffer.")
    notes.append(budget.reason)
    return RoadmapDraft(
        student_id=inputs.student_id, week_start=inputs.week_start, focus=focus,
        course_recommendations=course_recommendations(inputs, focus, inputs.skills), tasks=tuple(tasks),
        schedule=schedule, notes=tuple(notes), evidence_summary=dict(inputs.evidence_summary),
        data_is_simulated=inputs.data_is_simulated,
    )
