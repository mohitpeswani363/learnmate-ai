"""Academic Rule Validation Engine. Pure, deterministic Python.

``RuleEngine.validate(plan, facts) -> ValidationReport``

Verdicts per check:
    VALID               the check passed using verified data
    INVALID             the plan breaks a verified rule or the verified catalogue
    NEEDS_VERIFICATION  the data or rule needed to decide is missing or unverified

The report's overall verdict is the worst check verdict. No component - and
in particular no LLM - can set it directly; it is derived from the checks.
"""

from __future__ import annotations

import difflib
import re
from collections import defaultdict
from datetime import date, timedelta

from learnmate.knowledge_base import Course, KnowledgeBase, PrerequisiteStatus, VerificationStatus

from .conditions import MISSING, evaluate_condition
from .models import (
    AcademicPlan,
    Category,
    CheckResult,
    CourseAction,
    PlannedCourse,
    StudentFacts,
    ValidationReport,
    Verdict,
)

ENGINE_VERSION = "learnmate-rules/1.0"
MAX_DAY_MINUTES = 360            # 6 h of self-study in one day
UNUSUAL_WEEKLY_HOURS = 84        # 12 h/day of self-study: flag for confirmation
CODE_RE = re.compile(r"^[A-Z]{2}\d{4}$")
REGISTRATION_ACTIONS = (CourseAction.REGISTER, CourseAction.REPEAT)
WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")


def _time(hhmm: str) -> int:
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


class RuleEngine:
    def __init__(self, knowledge_base: KnowledgeBase, max_day_minutes: int = MAX_DAY_MINUTES) -> None:
        self.kb = knowledge_base
        self.max_day_minutes = max_day_minutes

    # ================================================================== entry point
    def validate(self, plan: AcademicPlan, facts: StudentFacts) -> ValidationReport:
        checks: list[CheckResult] = []
        checks += self.check_courses(plan, facts)
        credit_checks, credit_summary = self.check_credits(plan, facts)
        checks += credit_checks
        checks += self.check_prerequisites(plan, facts)
        elig_checks, evaluated = self.check_eligibility(plan, facts)
        checks += elig_checks
        sched_checks, sched_summary = self.check_schedule(plan, facts)
        checks += sched_checks
        order = {Verdict.INVALID: 0, Verdict.NEEDS_VERIFICATION: 1, Verdict.VALID: 2}
        cat_order = [c for c in Category]
        checks.sort(key=lambda c: (order[c.verdict], cat_order.index(c.category), c.target, c.check_id, c.reason))
        return ValidationReport(ENGINE_VERSION, plan.student_id, plan.plan_type, tuple(checks),
                                credit_summary, sched_summary, tuple(evaluated))

    # ================================================================== helpers
    def _course(self, code: str) -> Course | None:
        return self.kb.get_course_by_code(code)

    def _suggest_codes(self, code: str, title: str | None) -> str | None:
        codes = [c.code for c in self.kb.get_all_courses()]
        # Swapped characters (CS2110 for CS2101) are the commonest typo: same characters, different order.
        close = [c for c in codes if sorted(c) == sorted(code.upper()) and c != code.upper()]
        close += difflib.get_close_matches(code.upper(), codes, n=2, cutoff=0.6)
        if title:
            titles = {c.title.lower(): c.code for c in self.kb.get_all_courses()}
            close += [titles[t] for t in difflib.get_close_matches(title.lower(), list(titles), n=1, cutoff=0.6)]
        close = list(dict.fromkeys(close))
        if not close:
            return None
        return "Did you mean " + " or ".join(f"{c} ({self._course(c).title})" for c in close) + "?"

    def _next_course_for_skill(self, course: Course, facts: StudentFacts) -> str | None:
        if not course.skills_covered:
            return None
        skill = course.skills_covered[0]
        options = [c for c in self.kb.get_all_courses()
                   if skill in c.skills_covered and c.code != course.code
                   and (c.semester or 0) >= max(course.semester or 0, facts.current_semester)
                   and facts.course_status.get(c.code) not in ("completed", "in_progress")]
        if not options:
            return None
        nxt = options[0]
        return f"Consider {nxt.code} {nxt.title} (semester {nxt.semester}), which builds on the same skill."

    # ================================================================== 4. course validation
    def check_courses(self, plan: AcademicPlan, facts: StudentFacts) -> list[CheckResult]:
        out: list[CheckResult] = []
        seen: set[tuple[str, str]] = set()

        def add(check: str, target: str, verdict: Verdict, reason: str, alt: str | None = None,
                source: str | None = None) -> None:
            out.append(CheckResult(check, Category.COURSE, target, verdict, reason, alt, None, source))

        for pc in plan.courses:
            raw = pc.code.strip().upper()
            if (raw, pc.action.value) in seen:
                add("DUPLICATE_COURSE", raw, Verdict.INVALID, f"{raw} appears more than once for '{pc.action.value}'.",
                    "Keep a single entry.")
                continue
            seen.add((raw, pc.action.value))
            if not CODE_RE.match(raw):
                add("COURSE_CODE_FORMAT", raw, Verdict.INVALID,
                    f"'{pc.code}' is not a valid course code (expected two letters and four digits, e.g. CS2101).",
                    self._suggest_codes(raw, pc.title))
                continue
            course = self._course(raw)
            if course is None:
                add("COURSE_EXISTS", raw, Verdict.INVALID,
                    f"{raw} is not in LearnMate's verified IIT Patna catalogue, so it cannot be recommended.",
                    self._suggest_codes(raw, pc.title))
                continue
            prov = course.provenance
            add("COURSE_EXISTS", raw, Verdict.VALID, f"{raw} {course.title} exists in the verified catalogue.",
                source=prov.source_url)
            if pc.title and pc.title.strip().lower() != course.title.lower():
                add("COURSE_TITLE", raw, Verdict.INVALID,
                    f"The plan calls {raw} '{pc.title}', but the official title is '{course.title}'.",
                    f"Use the official title '{course.title}'.", prov.source_url)
            if not prov.source_url:
                add("COURSE_SOURCE", raw, Verdict.NEEDS_VERIFICATION, f"{raw} has no official source on record.")
            elif prov.verification_status is VerificationStatus.UNVERIFIED:
                add("COURSE_SOURCE", raw, Verdict.NEEDS_VERIFICATION,
                    f"{raw}'s catalogue record is unverified.", source=prov.source_url)
            else:
                add("COURSE_SOURCE", raw, Verdict.VALID,
                    f"Source available ({prov.source_id}, verified {prov.last_verified}).", source=prov.source_url)

            # Credits must match the official catalogue.
            if course.credits is None or not prov.credits_verified:
                add("COURSE_CREDITS", raw, Verdict.NEEDS_VERIFICATION,
                    f"Official credits for {raw} are not verified in the catalogue.", source=prov.source_url)
            elif pc.credits is not None and abs(pc.credits - course.credits) > 1e-9:
                add("COURSE_CREDITS", raw, Verdict.INVALID,
                    f"The plan states {pc.credits:g} credits for {raw}, but the official catalogue lists "
                    f"{course.credits:g}.", f"Use the official {course.credits:g} credits.", prov.source_url)
            else:
                add("COURSE_CREDITS", raw, Verdict.VALID, f"{raw} carries {course.credits:g} official credits.",
                    source=prov.source_url)

            # Semester offering.
            if pc.action in (*REGISTRATION_ACTIONS, CourseAction.PREPARE_FOR):
                planned = pc.semester if pc.semester is not None else plan.target_semester
                if pc.action in REGISTRATION_ACTIONS and planned is not None and planned < facts.current_semester:
                    add("SEMESTER_OFFERING", raw, Verdict.INVALID,
                        f"{raw} is planned for semester {planned}, which is before your current semester "
                        f"({facts.current_semester}).", f"Plan it for semester {facts.current_semester} or later.")
                elif course.semester is None:
                    add("SEMESTER_OFFERING", raw, Verdict.NEEDS_VERIFICATION,
                        f"The catalogue does not record which semester offers {raw}.")
                elif planned is not None and planned != course.semester and pc.action in REGISTRATION_ACTIONS:
                    add("SEMESTER_OFFERING", raw, Verdict.NEEDS_VERIFICATION,
                        f"The official curriculum lists {raw} in semester {course.semester}; an offering in "
                        f"semester {planned} is not verified.",
                        f"Plan {raw} for semester {course.semester}, or confirm the offering with the department.",
                        prov.source_url)
                else:
                    add("SEMESTER_OFFERING", raw, Verdict.VALID,
                        f"{raw} is listed in semester {course.semester} of the official curriculum.",
                        source=prov.source_url)

            # Completed / repeated material.
            status = facts.course_status.get(raw)
            if pc.action is CourseAction.REGISTER and status == "completed":
                add("ALREADY_COMPLETED", raw, Verdict.INVALID,
                    f"You have already completed {raw}; registering again would repeat it unnecessarily.",
                    self._next_course_for_skill(course, facts))
            elif pc.action is CourseAction.REGISTER and status == "in_progress":
                add("ALREADY_REGISTERED", raw, Verdict.INVALID, f"{raw} is already in progress this semester.",
                    "Remove the duplicate registration.")
            elif pc.action is CourseAction.REPEAT and status not in ("failed_backlog", "dropped"):
                add("REPEAT_NOT_ALLOWED", raw, Verdict.INVALID,
                    f"{raw} can only be repeated after a fail or drop; its current status is "
                    f"'{status or 'not taken'}'.", "Register normally, or remove it from the plan.")
            elif pc.action in (CourseAction.STUDY, CourseAction.PREPARE_FOR) and status == "completed":
                add("ALREADY_COMPLETED", raw, Verdict.INVALID,
                    f"{raw} is already completed; study time on it repeats finished material.",
                    self._next_course_for_skill(course, facts))
            elif pc.action is CourseAction.STUDY and status not in ("in_progress", "failed_backlog"):
                add("NOT_REGISTERED", raw, Verdict.NEEDS_VERIFICATION,
                    f"The plan focuses on {raw}, but you are not recorded as taking it.",
                    "Add it to your subjects if you are registered.")

        for t in plan.tasks:
            if t.topic_id and t.topic_id in facts.mastered_topics:
                out.append(CheckResult("MASTERED_REPEATED", Category.COURSE, t.id, Verdict.INVALID,
                                       f"Task {t.id} studies '{t.topic_id}', which you have already demonstrated.",
                                       "Replace it with a topic you have not yet demonstrated."))
            if t.course_code and facts.course_status.get(t.course_code) == "completed":
                out.append(CheckResult("COMPLETED_COURSE_TASK", Category.COURSE, t.id, Verdict.NEEDS_VERIFICATION,
                                       f"Task {t.id} is for {t.course_code}, which you have completed. Confirm the "
                                       "repetition is needed (e.g. placement revision)."))
        return out

    # ================================================================== 1. credits
    def _semester_of(self, pc: PlannedCourse, plan: AcademicPlan) -> int | None:
        if pc.semester is not None:
            return pc.semester
        return plan.target_semester

    def check_credits(self, plan: AcademicPlan, facts: StudentFacts) -> tuple[list[CheckResult], dict]:
        out: list[CheckResult] = []
        regs = [pc for pc in plan.courses if pc.action in REGISTRATION_ACTIONS]
        if not regs:
            return out, {"applies": False, "note": "No course registrations in this plan."}
        unknown, total = [], 0.0
        for pc in regs:
            course = self._course(pc.code.strip().upper())
            if course is None or course.credits is None or not course.provenance.credits_verified:
                unknown.append(pc.code.upper())
            else:
                total += course.credits
        by_sem: dict[int | None, float] = defaultdict(float)
        for pc in regs:
            course = self._course(pc.code.strip().upper())
            if course and course.credits is not None:
                by_sem[self._semester_of(pc, plan)] += course.credits
        summary: dict = {"applies": True, "proposed_credits": round(total, 2),
                         "unverified_or_unknown_credits": unknown,
                         "by_semester": {str(k): round(v, 2) for k, v in sorted(by_sem.items(), key=lambda x: str(x[0]))}}
        if unknown:
            out.append(CheckResult("TOTAL_CREDITS", Category.CREDITS, "plan", Verdict.NEEDS_VERIFICATION,
                                   f"Total proposed credits cannot be confirmed: no verified credits for "
                                   f"{', '.join(unknown)}."))
        else:
            out.append(CheckResult("TOTAL_CREDITS", Category.CREDITS, "plan", Verdict.VALID,
                                   f"Total proposed credits: {total:g} (all from verified catalogue records)."))

        limit_rules = [(r, c) for r in self.kb.get_academic_rules() for c in r.conditions
                       if c.metric == "semester_registered_credits"]
        if not limit_rules:
            out.append(CheckResult("SEMESTER_CREDIT_LIMIT", Category.CREDITS, "plan", Verdict.NEEDS_VERIFICATION,
                                   "The rules database has no semester credit limit, so the credit load cannot be "
                                   "checked against an institute limit.",
                                   "Confirm the permitted credit range with the Academic Section."))
            summary.update(limit=None, remaining_capacity=None, limit_verified=False)
            return out, summary
        for rule, cond in limit_rules:
            for sem, sem_total in sorted(by_sem.items(), key=lambda x: str(x[0])):
                actual = MISSING if unknown else round(sem_total, 2)
                outcome = evaluate_condition(rule, cond, actual)
                if unknown:
                    clause = f"clause {rule.clause}" if rule.clause else rule.rule_id
                    outcome = type(outcome)(Verdict.NEEDS_VERIFICATION,
                                            f"{rule.title} ({clause}) cannot be checked because verified credits are "
                                            f"missing for {', '.join(unknown)}.")
                high = cond.value[1] if cond.operator == "between" else cond.value if cond.operator == "<=" else None
                remaining = round(high - sem_total, 2) if high is not None and not unknown else None
                alt = None
                if outcome.verdict is not Verdict.VALID and high is not None and not unknown and sem_total > high:
                    alt = f"Remove at least {sem_total - high:g} credits from semester {sem}."
                elif outcome.verdict is Verdict.NEEDS_VERIFICATION:
                    alt = "Confirm the permitted credit range with the Academic Section."
                out.append(CheckResult("SEMESTER_CREDIT_LIMIT", Category.CREDITS, f"semester {sem}", outcome.verdict,
                                       outcome.reason, alt, rule.rule_id, rule.source_url))
                summary.update(limit=cond.value, limit_rule=rule.rule_id,
                               limit_verified=rule.verification_status is VerificationStatus.VERIFIED,
                               remaining_capacity=remaining)
        return out, summary

    # ================================================================== 2. prerequisites
    def check_prerequisites(self, plan: AcademicPlan, facts: StudentFacts) -> list[CheckResult]:
        out: list[CheckResult] = []
        planned_sem = {pc.code.strip().upper(): self._semester_of(pc, plan)
                       for pc in plan.courses if pc.action in REGISTRATION_ACTIONS}
        reported_cycles: set[frozenset[str]] = set()
        for code, sem in sorted(planned_sem.items()):
            course = self._course(code)
            if course is None:
                continue
            cycle = self._find_cycle(code)
            if cycle and frozenset(cycle) not in reported_cycles:
                reported_cycles.add(frozenset(cycle))
                out.append(CheckResult("PREREQUISITE_CYCLE", Category.PREREQUISITES, code, Verdict.INVALID,
                                       "Circular prerequisite references in the catalogue: " + " -> ".join(cycle)
                                       + ". The plan cannot be validated until the catalogue is corrected.",
                                       "Report the catalogue error; do not register until it is fixed."))
                continue
            if course.prerequisites_status is not PrerequisiteStatus.STATED_IN_SOURCE:
                out.append(CheckResult("PREREQUISITES", Category.PREREQUISITES, code, Verdict.NEEDS_VERIFICATION,
                                       f"The official curriculum does not publish prerequisites for {code}, so "
                                       "LearnMate cannot confirm you meet them.",
                                       "Confirm prerequisites with the department or the course instructor.",
                                       source=course.provenance.source_url))
                continue
            if not course.prerequisites:
                out.append(CheckResult("PREREQUISITES", Category.PREREQUISITES, code, Verdict.VALID,
                                       f"The official source states no prerequisites for {code}."))
                continue
            for pre in course.prerequisites:
                pre_course = self._course(pre)
                status = facts.course_status.get(pre)
                if pre_course is None:
                    out.append(CheckResult("PREREQUISITES", Category.PREREQUISITES, code, Verdict.INVALID,
                                           f"{code} lists prerequisite {pre}, which is not in the catalogue."))
                elif status == "completed":
                    out.append(CheckResult("PREREQUISITES", Category.PREREQUISITES, code, Verdict.VALID,
                                           f"Prerequisite {pre} is completed."))
                elif pre in planned_sem:
                    pre_sem, this_sem = planned_sem[pre], sem
                    if pre_sem is not None and this_sem is not None and pre_sem < this_sem:
                        out.append(CheckResult("COURSE_SEQUENCE", Category.PREREQUISITES, code, Verdict.VALID,
                                               f"{pre} is planned for semester {pre_sem}, before {code} "
                                               f"(semester {this_sem})."))
                    else:
                        out.append(CheckResult("COURSE_SEQUENCE", Category.PREREQUISITES, code, Verdict.INVALID,
                                               f"Invalid sequence: prerequisite {pre} (semester {pre_sem}) must be "
                                               f"completed before {code} (semester {this_sem}).",
                                               f"Move {code} to a semester after {pre}."))
                else:
                    state = {"in_progress": "is still in progress", "failed_backlog": "is a backlog (not passed)",
                             "dropped": "was dropped"}.get(status or "", "has not been taken")
                    out.append(CheckResult("PREREQUISITES", Category.PREREQUISITES, code, Verdict.INVALID,
                                           f"Missing prerequisite: {pre} {pre_course.title} {state}.",
                                           f"Complete {pre} (semester {pre_course.semester}) before registering for "
                                           f"{code}."))
        return out

    def _find_cycle(self, start: str) -> list[str] | None:
        path: list[str] = []
        on_path: set[str] = set()

        def dfs(node: str) -> list[str] | None:
            path.append(node)
            on_path.add(node)
            course = self._course(node)
            for pre in sorted(course.prerequisites if course else ()):
                if pre in on_path:
                    return path[path.index(pre):] + [pre]
                found = dfs(pre)
                if found:
                    return found
            path.pop()
            on_path.discard(node)
            return None

        return dfs(start)

    # ================================================================== 3. eligibility
    def check_eligibility(self, plan: AcademicPlan, facts: StudentFacts) -> tuple[list[CheckResult], list[str]]:
        out: list[CheckResult] = []
        evaluated: list[str] = []
        regs = [pc for pc in plan.courses if pc.action in REGISTRATION_ACTIONS]
        reg_semesters = {pc.code.upper(): (self._semester_of(pc, plan) or
                                           (self._course(pc.code.upper()).semester if self._course(pc.code.upper()) else None))
                         for pc in regs}
        third_year = sorted(c for c, s in reg_semesters.items() if s in (5, 6))
        for rule in self.kb.get_academic_rules():
            applied = False
            for cond in rule.conditions:
                if cond.metric == "semester_registered_credits":
                    applied = applied or bool(regs)  # evaluated in check_credits
                    continue
                if cond.metric == "all_first_year_courses_passed":
                    if not third_year:
                        continue
                    applied = True
                    if facts.first_year_failed:
                        actual = False
                    elif facts.first_year_completion_verified:
                        actual = True
                    else:
                        actual = MISSING
                    outcome = evaluate_condition(rule, cond, actual)
                    alt = None
                    if outcome.verdict is Verdict.INVALID:
                        alt = (f"Clear {', '.join(facts.first_year_failed)} first (summer term, supplementary exam "
                               f"or repeat, per Ordinance clause 8.5), then register for {', '.join(third_year)}.")
                    elif outcome.verdict is Verdict.NEEDS_VERIFICATION:
                        alt = ("Confirm with the Academic Section that all first-year courses are passed. LearnMate's "
                               "catalogue lists only some first-year courses, so it cannot confirm this itself.")
                    out.append(CheckResult("ELIGIBILITY_RULE", Category.ELIGIBILITY,
                                           f"{rule.rule_id} ({', '.join(third_year)})", outcome.verdict,
                                           outcome.reason, alt, rule.rule_id, rule.source_url))
                elif cond.metric == "cpi" and plan.plan_type == "standing_check":
                    applied = True
                    outcome = evaluate_condition(rule, cond, facts.cpi if facts.cpi is not None else MISSING)
                    out.append(CheckResult("ELIGIBILITY_RULE", Category.ELIGIBILITY, rule.rule_id, outcome.verdict,
                                           outcome.reason, None, rule.rule_id, rule.source_url))
                elif cond.scope == "registration" and regs and cond.metric not in ("all_first_year_courses_passed",):
                    applied = True
                    out.append(CheckResult("ELIGIBILITY_RULE", Category.ELIGIBILITY, rule.rule_id,
                                           Verdict.NEEDS_VERIFICATION,
                                           f"{rule.title} applies to registrations, but LearnMate cannot evaluate "
                                           f"'{cond.metric}' automatically.", "Check this rule manually.",
                                           rule.rule_id, rule.source_url))
            evaluated.append(f"{rule.rule_id}:{'applied' if applied else 'not_applicable'}"
                             f":{rule.verification_status.value}")
        if regs and not any(c.category is Category.ELIGIBILITY for c in out):
            out.append(CheckResult("ELIGIBILITY_RULE", Category.ELIGIBILITY, "plan", Verdict.VALID,
                                   "No eligibility rule in the rules database restricts these registrations."))
        return out, evaluated

    # ================================================================== 5. schedule
    def check_schedule(self, plan: AcademicPlan, facts: StudentFacts) -> tuple[list[CheckResult], dict]:
        out: list[CheckResult] = []
        if not plan.sessions and not plan.tasks:
            return out, {"applies": False}

        def add(check: str, target: str, verdict: Verdict, reason: str, alt: str | None = None) -> None:
            out.append(CheckResult(check, Category.SCHEDULE, target, verdict, reason, alt))

        tasks = {t.id: t for t in plan.tasks}
        total = sum(s.minutes for s in plan.sessions)
        per_day: dict[str, int] = defaultdict(int)
        for s in plan.sessions:
            per_day[s.date] += s.minutes
        available = int(round(facts.weekly_study_hours * 60)) if facts.weekly_study_hours is not None else None
        week_days: list[str] = []
        if plan.week_start:
            start = date.fromisoformat(plan.week_start)
            week_days = [(start + timedelta(days=i)).isoformat() for i in range(7)]

        # Weekly hours.
        if available is None:
            add("WEEKLY_HOURS", "week", Verdict.NEEDS_VERIFICATION,
                "Your available weekly study hours are not recorded, so the schedule cannot be checked against them.",
                "Add your real weekly study hours to your profile.")
        elif total > available:
            trim = self._trim_suggestion(plan, total - available)
            add("WEEKLY_HOURS", "week", Verdict.INVALID,
                f"The schedule allocates {total} min ({total / 60:.1f} h), {total - available} min more than your "
                f"available {available} min ({facts.weekly_study_hours:g} h).", trim)
        else:
            add("WEEKLY_HOURS", "week", Verdict.VALID,
                f"{total} of your {available} available minutes are scheduled.")
        if facts.weekly_study_hours is not None and facts.weekly_study_hours > UNUSUAL_WEEKLY_HOURS:
            add("EXCESSIVE_HOURS", "week", Verdict.NEEDS_VERIFICATION,
                f"{facts.weekly_study_hours:g} h/week of self-study (over 12 h/day) is unusually high on top of "
                "classes; please confirm it is realistic.", "Re-check your weekly study hours.")

        # Per-day limits, availability and range.
        free = [d for d in week_days if WEEKDAYS[date.fromisoformat(d).weekday()] not in facts.unavailable_days]
        for d, minutes in sorted(per_day.items()):
            weekday = WEEKDAYS[date.fromisoformat(d).weekday()]
            if week_days and d not in week_days:
                add("SESSION_DATE", d, Verdict.INVALID, f"Sessions on {d} fall outside the planned week "
                                                      f"starting {plan.week_start}.")
            if weekday in facts.unavailable_days:
                target = min((x for x in free if x != d), key=lambda x: (per_day.get(x, 0), x), default=None)
                add("UNAVAILABLE_DAY", d, Verdict.INVALID,
                    f"{weekday.capitalize()} {d} is marked unavailable in your preferences but has {minutes} min "
                    "scheduled.", f"Move these sessions to {target}." if target else "Remove these sessions.")
            if minutes > self.max_day_minutes:
                target = min((x for x in free if x != d), key=lambda x: (per_day.get(x, 0), x), default=None)
                add("DAILY_LIMIT", d, Verdict.INVALID,
                    f"{d} has {minutes} min of study, above the {self.max_day_minutes}-minute daily limit.",
                    f"Move {minutes - self.max_day_minutes} min to {target}." if target else
                    f"Remove {minutes - self.max_day_minutes} min.")

        # Session integrity and conflicts.
        scheduled: dict[str, int] = defaultdict(int)
        seen: set[tuple] = set()
        timed: dict[str, list] = defaultdict(list)
        for s in plan.sessions:
            if s.minutes <= 0:
                add("SESSION_LENGTH", s.task_id, Verdict.INVALID, f"Session for {s.task_id} on {s.date} has no duration.")
            if s.task_id not in tasks:
                add("UNKNOWN_TASK", s.task_id, Verdict.INVALID, f"Session on {s.date} refers to unknown task {s.task_id}.")
            key = (s.task_id, s.date, s.start, s.label)
            if key in seen and s.start:
                add("CONFLICT", s.task_id, Verdict.INVALID, f"Task {s.task_id} is scheduled twice at {s.start} on {s.date}.",
                    "Remove the duplicate entry.")
            seen.add(key)
            scheduled[s.task_id] += s.minutes
            if s.start and s.end:
                timed[s.date].append(s)
            if facts.preferred_session_minutes and s.minutes > 2 * facts.preferred_session_minutes:
                add("SESSION_PREFERENCE", s.task_id, Verdict.NEEDS_VERIFICATION,
                    f"A {s.minutes}-min session on {s.date} is more than twice your preferred "
                    f"{facts.preferred_session_minutes} min.", "Split it into shorter sessions.")
            task = tasks.get(s.task_id)
            exam = facts.exam_dates.get(task.course_code) if task and task.course_code else None
            if exam and s.date >= exam:
                add("AFTER_EXAM", s.task_id, Verdict.NEEDS_VERIFICATION,
                    f"Study for {task.course_code} on {s.date} is on or after its exam ({exam}).",
                    "Move it before the exam or replace it with another subject.")
        for d, sessions in timed.items():
            sessions = sorted(sessions, key=lambda s: _time(s.start))
            for a, b in zip(sessions, sessions[1:]):
                if _time(b.start) < _time(a.end):
                    add("CONFLICT", d, Verdict.INVALID,
                        f"Schedule clash on {d}: '{a.label or a.task_id}' ({a.start}-{a.end}) overlaps "
                        f"'{b.label or b.task_id}' ({b.start}-{b.end}).", f"Start '{b.label or b.task_id}' at {a.end}.")
        for tid, t in tasks.items():
            if t.minutes <= 0:
                add("TASK_DURATION", tid, Verdict.INVALID, f"Task {tid} has no duration.")
            elif plan.sessions and scheduled.get(tid, 0) != t.minutes:
                add("TASK_COVERAGE", tid, Verdict.INVALID,
                    f"Task {tid} needs {t.minutes} min but {scheduled.get(tid, 0)} min are scheduled.")
        summary = {"applies": True, "total_minutes": total, "available_minutes": available,
                   "busiest_day": max(per_day.items(), key=lambda x: (x[1], x[0]))[0] if per_day else None,
                   "max_day_minutes": max(per_day.values(), default=0), "daily_limit": self.max_day_minutes}
        return out, summary

    def _trim_suggestion(self, plan: AcademicPlan, excess: int) -> str:
        """Suggest dropping the last-listed (lowest-priority) tasks until the plan fits."""
        dropped, freed = [], 0
        for t in reversed(plan.tasks):
            if freed >= excess:
                break
            dropped.append(t.id)
            freed += t.minutes
        return f"Remove at least {excess} min, e.g. drop {', '.join(reversed(dropped))} ({freed} min)."
