"""Builds the StudentFacts the rule engine needs from stored profile and assessment data."""

from __future__ import annotations

from learnmate.profile import DataSource, StudentProfileService

from .models import StudentFacts

MASTERED_TOPIC_PCT = 75.0
WEAK_TOPIC_PCT = 50.0


def build_student_facts(profile: StudentProfileService, student_id: str, assessment=None,
                        extra_mastered: frozenset[str] = frozenset()) -> StudentFacts:
    """Collect facts. Anything LearnMate does not hold stays None/False - it is never guessed.

    ``first_year_completion_verified`` is always False for now: LearnMate has no verified transcript
    import, and its catalogue lists only some first-year courses.
    """
    student = profile.get_student(student_id)
    latest: dict[str, tuple[int, str, int | None]] = {}
    for s in profile.list_subjects(student_id):
        if s.course_code not in latest or s.attempt_number > latest[s.course_code][0]:
            latest[s.course_code] = (s.attempt_number, s.completion_status.value, s.semester)
    status = {code: v[1] for code, v in sorted(latest.items())}
    semester = {code: v[2] for code, v in sorted(latest.items())}
    first_year_failed = tuple(sorted(code for code, (_, st, sem) in latest.items()
                                     if st == "failed_backlog" and sem is not None and sem <= 2))
    prefs = profile.get_learning_preferences(student_id)
    exams: dict[str, str] = {}
    for u in profile.list_upcoming_assessments(student_id):
        exams.setdefault(u.course_code, u.scheduled_date)

    mastered: set[str] = set(extra_mastered)
    if assessment is not None:
        weak: set[str] = set()
        for t in assessment._diagnostic_topics(student_id):  # noqa: SLF001
            if t.maximum and t.obtained == t.maximum:
                mastered.add(t.topic)
            elif t.maximum and t.obtained / t.maximum < 0.5:
                weak.add(t.topic)
        for perf in assessment.analyse_exam_performance(student_id):
            for t in perf.topics:
                if t.percentage >= MASTERED_TOPIC_PCT:
                    mastered.add(t.topic)
                elif t.percentage < WEAK_TOPIC_PCT:
                    weak.add(t.topic)
        mastered -= weak
    return StudentFacts(
        student_id=student_id,
        current_semester=student.current_semester,
        weekly_study_hours=student.weekly_study_hours,
        course_status=status,
        course_semester=semester,
        first_year_failed=first_year_failed,
        first_year_completion_verified=False,
        mastered_topics=frozenset(mastered),
        unavailable_days=tuple(prefs.unavailable_days) if prefs else (),
        preferred_session_minutes=prefs.session_length_minutes if prefs else None,
        preferred_study_times=tuple(t.value for t in prefs.preferred_study_times) if prefs else (),
        exam_dates=exams,
        cpi=None,
        data_is_simulated=student.data_source is DataSource.SIMULATED,
    )
