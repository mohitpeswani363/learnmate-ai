"""SQLite connection and schema for LearnMate AI persistent student data.

The database path comes from ``LEARNMATE_DB_PATH`` (default:
``<project>/var/learnmate.sqlite3``). Use ``":memory:"`` in tests.

Design notes
------------
* Every student-entered row carries a ``data_source`` column so verified
  official data, self-declared data and simulated demo data never mix
  silently.
* Examination results are never overwritten. A correction inserts a new row
  that ``supersedes`` the old one; withdrawn rows keep their data.
* ``change_log`` records a before/after snapshot of every change, so history
  survives even when a subject or challenge is removed.
* Foreign keys are enforced and cascade on student deletion (right to erasure).
"""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path

SCHEMA_VERSION = 10  # v1 profile (M2); v2 assessment (M3); v3 projects + upcoming (M4); v4 roadmaps (M5);
#                     v5 buddy (M7); v6 memory (M8); v7 progress and adaptation (M9); v8 career (M10);
#                     v9 competitive programming contests (M11); v10 LLM token usage log (M12)

_PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DB_PATH = _PROJECT_ROOT / "var" / "learnmate.sqlite3"

_DATA_SOURCES = "('verified_official','self_declared','simulated','diagnostic')"

SCHEMA = f"""
CREATE TABLE IF NOT EXISTS schema_version (
    version INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS student (
    student_id                TEXT PRIMARY KEY,
    display_name              TEXT NOT NULL,
    institute                 TEXT NOT NULL,
    department                TEXT NOT NULL,
    programme                 TEXT NOT NULL,
    academic_year             INTEGER NOT NULL CHECK (academic_year BETWEEN 1 AND 6),
    current_semester          INTEGER NOT NULL CHECK (current_semester BETWEEN 1 AND 12),
    career_objective          TEXT,
    weekly_study_hours        REAL CHECK (weekly_study_hours IS NULL
                                          OR (weekly_study_hours > 0 AND weekly_study_hours <= 112)),
    data_source               TEXT NOT NULL CHECK (data_source IN {_DATA_SOURCES}),
    consent_given             INTEGER NOT NULL CHECK (consent_given = 1),
    consent_at                TEXT NOT NULL,
    created_at                TEXT NOT NULL,
    updated_at                TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS enrolled_subjects (
    id                        INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id                TEXT NOT NULL REFERENCES student(student_id) ON DELETE CASCADE,
    course_code               TEXT NOT NULL,
    subject_name              TEXT NOT NULL,
    semester                  INTEGER CHECK (semester IS NULL OR semester BETWEEN 1 AND 12),
    attempt_number            INTEGER NOT NULL DEFAULT 1 CHECK (attempt_number >= 1),
    completion_status         TEXT NOT NULL CHECK (completion_status IN
                                  ('planned','in_progress','completed','failed_backlog','dropped')),
    official_credits          REAL,
    official_credits_verified INTEGER NOT NULL DEFAULT 0,
    in_knowledge_base         INTEGER NOT NULL DEFAULT 0,
    student_reported_credits  REAL CHECK (student_reported_credits IS NULL OR student_reported_credits >= 0),
    credits_flag              TEXT NOT NULL CHECK (credits_flag IN
                                  ('ok','needs_verification','no_official_credits')),
    previous_grade            TEXT,
    previous_grade_source     TEXT CHECK (previous_grade_source IS NULL OR previous_grade_source IN {_DATA_SOURCES}),
    data_source               TEXT NOT NULL CHECK (data_source IN {_DATA_SOURCES}),
    created_at                TEXT NOT NULL,
    updated_at                TEXT NOT NULL,
    UNIQUE (student_id, course_code, attempt_number)
);

CREATE TABLE IF NOT EXISTS academic_results (
    id                        INTEGER PRIMARY KEY AUTOINCREMENT,
    enrolled_subject_id       INTEGER NOT NULL REFERENCES enrolled_subjects(id) ON DELETE CASCADE,
    assessment_type           TEXT NOT NULL CHECK (assessment_type IN
                                  ('quiz','assignment','mid_semester','end_semester','practical','other')),
    assessment_label          TEXT,
    obtained_marks            REAL NOT NULL CHECK (obtained_marks >= 0),
    max_marks                 REAL NOT NULL CHECK (max_marks > 0),
    assessment_date           TEXT,
    weightage_percent         REAL CHECK (weightage_percent IS NULL
                                          OR (weightage_percent > 0 AND weightage_percent <= 100)),
    weightage_status          TEXT CHECK (weightage_status IS NULL OR weightage_status IN
                                  ('verified','reported','estimated')),
    weightage_reference       TEXT,
    data_source               TEXT NOT NULL CHECK (data_source IN {_DATA_SOURCES}),
    source_note               TEXT,
    status                    TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','superseded','withdrawn')),
    supersedes_id             INTEGER REFERENCES academic_results(id),
    recorded_at               TEXT NOT NULL,
    CHECK (obtained_marks <= max_marks)
);

CREATE TABLE IF NOT EXISTS student_goals (
    id                        INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id                TEXT NOT NULL REFERENCES student(student_id) ON DELETE CASCADE,
    goal_type                 TEXT NOT NULL CHECK (goal_type IN ('career_interest','goal')),
    career_interest           TEXT,
    title                     TEXT NOT NULL,
    description               TEXT,
    priority                  INTEGER NOT NULL DEFAULT 1 CHECK (priority >= 1),
    target_date               TEXT,
    status                    TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','achieved','dropped')),
    data_source               TEXT NOT NULL CHECK (data_source IN {_DATA_SOURCES}),
    created_at                TEXT NOT NULL,
    updated_at                TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS student_challenges (
    id                        INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id                TEXT NOT NULL REFERENCES student(student_id) ON DELETE CASCADE,
    category                  TEXT NOT NULL,
    description               TEXT NOT NULL,
    severity                  TEXT NOT NULL CHECK (severity IN ('low','medium','high')),
    related_course_code       TEXT,
    status                    TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','resolved')),
    data_source               TEXT NOT NULL CHECK (data_source IN {_DATA_SOURCES}),
    created_at                TEXT NOT NULL,
    updated_at                TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS learning_preferences (
    student_id                TEXT PRIMARY KEY REFERENCES student(student_id) ON DELETE CASCADE,
    preferred_formats         TEXT NOT NULL DEFAULT '[]',
    preferred_study_times     TEXT NOT NULL DEFAULT '[]',
    session_length_minutes    INTEGER CHECK (session_length_minutes IS NULL
                                             OR session_length_minutes BETWEEN 10 AND 300),
    pace                      TEXT CHECK (pace IS NULL OR pace IN ('relaxed','steady','intensive')),
    unavailable_days          TEXT NOT NULL DEFAULT '[]',
    constraints_note          TEXT,
    data_source               TEXT NOT NULL CHECK (data_source IN {_DATA_SOURCES}),
    updated_at                TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS change_log (
    id                        INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id                TEXT NOT NULL,
    entity                    TEXT NOT NULL,
    entity_id                 TEXT NOT NULL,
    action                    TEXT NOT NULL,
    before_json               TEXT,
    after_json                TEXT,
    changed_at                TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_subjects_student ON enrolled_subjects(student_id);
CREATE INDEX IF NOT EXISTS idx_results_subject ON academic_results(enrolled_subject_id);
CREATE INDEX IF NOT EXISTS idx_goals_student ON student_goals(student_id);
CREATE INDEX IF NOT EXISTS idx_challenges_student ON student_challenges(student_id);
CREATE INDEX IF NOT EXISTS idx_changelog_student ON change_log(student_id);
"""

# --------------------------------------------------------------------------- v2: Smart Assessment Engine
ASSESSMENT_SCHEMA = f"""
CREATE TABLE IF NOT EXISTS diagnostic_sessions (
    id                        INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id                TEXT NOT NULL REFERENCES student(student_id) ON DELETE CASCADE,
    target_skill_id           TEXT NOT NULL,
    status                    TEXT NOT NULL CHECK (status IN ('in_progress','completed','abandoned')),
    data_source               TEXT NOT NULL CHECK (data_source IN ('diagnostic','simulated')),
    question_bank_version     TEXT NOT NULL,
    finish_reason             TEXT,
    started_at                TEXT NOT NULL,
    completed_at              TEXT
);

CREATE TABLE IF NOT EXISTS diagnostic_responses (
    id                        INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id                INTEGER NOT NULL REFERENCES diagnostic_sessions(id) ON DELETE CASCADE,
    sequence                  INTEGER NOT NULL,
    question_id               TEXT NOT NULL,
    skill_id                  TEXT NOT NULL,
    topic                     TEXT NOT NULL,
    difficulty                INTEGER NOT NULL CHECK (difficulty BETWEEN 1 AND 3),
    stage_role                TEXT NOT NULL CHECK (stage_role IN ('target','prerequisite')),
    selected_option           INTEGER NOT NULL,
    is_correct                INTEGER NOT NULL CHECK (is_correct IN (0, 1)),
    answered_at               TEXT NOT NULL,
    UNIQUE (session_id, question_id),
    UNIQUE (session_id, sequence)
);

CREATE TABLE IF NOT EXISTS result_topic_scores (
    id                        INTEGER PRIMARY KEY AUTOINCREMENT,
    result_id                 INTEGER NOT NULL REFERENCES academic_results(id) ON DELETE CASCADE,
    topic                     TEXT NOT NULL,
    obtained_marks            REAL NOT NULL CHECK (obtained_marks >= 0),
    max_marks                 REAL NOT NULL CHECK (max_marks > 0),
    recorded_at               TEXT NOT NULL,
    CHECK (obtained_marks <= max_marks),
    UNIQUE (result_id, topic)
);

CREATE TABLE IF NOT EXISTS skill_evidence (
    id                        INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id                TEXT NOT NULL REFERENCES student(student_id) ON DELETE CASCADE,
    skill_id                  TEXT NOT NULL,
    skill_name                TEXT NOT NULL,
    score                     REAL CHECK (score IS NULL OR (score >= 0 AND score <= 100)),
    evidence_type             TEXT NOT NULL CHECK (evidence_type IN ('graded','diagnostic','self_declared')),
    granularity               TEXT NOT NULL CHECK (granularity IN ('course','topic','skill')),
    topic                     TEXT,
    assessment_id             TEXT NOT NULL,
    evidence_date             TEXT,
    source                    TEXT NOT NULL,
    confidence                REAL NOT NULL CHECK (confidence >= 0 AND confidence <= 1),
    verification_status       TEXT NOT NULL CHECK (verification_status IN
                                  ('verified_official','system_graded','student_reported','self_assessed','simulated')),
    details_json              TEXT NOT NULL DEFAULT '{{}}',
    created_at                TEXT NOT NULL,
    UNIQUE (student_id, evidence_type, assessment_id, skill_id, topic)
);

CREATE INDEX IF NOT EXISTS idx_sessions_student ON diagnostic_sessions(student_id);
CREATE INDEX IF NOT EXISTS idx_responses_session ON diagnostic_responses(session_id);
CREATE INDEX IF NOT EXISTS idx_evidence_student ON skill_evidence(student_id, skill_id);
"""

# --------------------------------------------------------------------------- v3: projects and upcoming assessments
PLANNING_SCHEMA = f"""
CREATE TABLE IF NOT EXISTS student_projects (
    id                        INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id                TEXT NOT NULL REFERENCES student(student_id) ON DELETE CASCADE,
    title                     TEXT NOT NULL,
    description               TEXT,
    skills_json               TEXT NOT NULL DEFAULT '[]',
    role                      TEXT,
    url                       TEXT,
    completed_on              TEXT,
    data_source               TEXT NOT NULL CHECK (data_source IN {_DATA_SOURCES}),
    created_at                TEXT NOT NULL,
    updated_at                TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS upcoming_assessments (
    id                        INTEGER PRIMARY KEY AUTOINCREMENT,
    enrolled_subject_id       INTEGER NOT NULL REFERENCES enrolled_subjects(id) ON DELETE CASCADE,
    assessment_type           TEXT NOT NULL CHECK (assessment_type IN
                                  ('quiz','assignment','mid_semester','end_semester','practical','other')),
    scheduled_date            TEXT NOT NULL,
    note                      TEXT,
    data_source               TEXT NOT NULL CHECK (data_source IN {_DATA_SOURCES}),
    created_at                TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_projects_student ON student_projects(student_id);
CREATE INDEX IF NOT EXISTS idx_upcoming_subject ON upcoming_assessments(enrolled_subject_id);
"""

# --------------------------------------------------------------------------- v4: roadmap versions
ROADMAP_SCHEMA = """
CREATE TABLE IF NOT EXISTS roadmaps (
    id                        INTEGER PRIMARY KEY AUTOINCREMENT,
    roadmap_code              TEXT NOT NULL UNIQUE,
    student_id                TEXT NOT NULL REFERENCES student(student_id) ON DELETE CASCADE,
    version                   INTEGER NOT NULL,
    week_start                TEXT NOT NULL,
    status                    TEXT NOT NULL CHECK (status IN
                                  ('validated','rejected','published','superseded','archived')),
    profile_version           TEXT NOT NULL,
    input_fingerprint         TEXT NOT NULL,
    weekly_minutes_available  INTEGER NOT NULL,
    weekly_minutes_scheduled  INTEGER NOT NULL,
    evidence_json             TEXT NOT NULL,
    focus_json                TEXT NOT NULL,
    recommendations_json      TEXT NOT NULL,
    tasks_json                TEXT NOT NULL,
    schedule_json             TEXT NOT NULL,
    validation_json           TEXT NOT NULL,
    notes_json                TEXT NOT NULL,
    data_is_simulated         INTEGER NOT NULL,
    created_at                TEXT NOT NULL,
    status_changed_at         TEXT NOT NULL,
    UNIQUE (student_id, version)
);

-- Saved roadmaps are never overwritten: only status fields may change.
CREATE TRIGGER IF NOT EXISTS roadmaps_content_immutable
BEFORE UPDATE OF roadmap_code, student_id, version, week_start, profile_version, input_fingerprint,
    weekly_minutes_available, weekly_minutes_scheduled, evidence_json, focus_json, recommendations_json,
    tasks_json, schedule_json, validation_json, notes_json, data_is_simulated, created_at ON roadmaps
BEGIN
    SELECT RAISE(ABORT, 'Roadmap content is immutable; generate a new version instead.');
END;

CREATE INDEX IF NOT EXISTS idx_roadmaps_student ON roadmaps(student_id, version);
"""

# --------------------------------------------------------------------------- v5: AI buddy
BUDDY_SCHEMA = """
CREATE TABLE IF NOT EXISTS buddy_messages (
    id                        INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id                TEXT NOT NULL REFERENCES student(student_id) ON DELETE CASCADE,
    role                      TEXT NOT NULL CHECK (role IN ('user','assistant')),
    content                   TEXT NOT NULL,
    intents_json              TEXT NOT NULL DEFAULT '[]',
    payload_json              TEXT NOT NULL DEFAULT '{}',
    mode                      TEXT,
    created_at                TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS buddy_actions (
    id                        INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id                TEXT NOT NULL REFERENCES student(student_id) ON DELETE CASCADE,
    action_type               TEXT NOT NULL,
    params_json               TEXT NOT NULL,
    summary                   TEXT NOT NULL,
    origin                    TEXT NOT NULL CHECK (origin IN ('rules','llm','onboarding')),
    status                    TEXT NOT NULL CHECK (status IN ('pending','confirmed','cancelled','failed')),
    result                    TEXT,
    created_at                TEXT NOT NULL,
    resolved_at               TEXT
);

CREATE TABLE IF NOT EXISTS buddy_onboarding (
    student_id                TEXT PRIMARY KEY REFERENCES student(student_id) ON DELETE CASCADE,
    step                      TEXT NOT NULL,
    draft_json                TEXT NOT NULL DEFAULT '{}',
    status                    TEXT NOT NULL CHECK (status IN ('in_progress','awaiting_confirmation','completed','skipped')),
    updated_at                TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_buddy_messages_student ON buddy_messages(student_id, id);
CREATE INDEX IF NOT EXISTS idx_buddy_actions_student ON buddy_actions(student_id, status);
"""

# --------------------------------------------------------------------------- v6: long-term memory
MEMORY_SCHEMA = """
CREATE TABLE IF NOT EXISTS memory_items (
    id                        INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id                TEXT NOT NULL REFERENCES student(student_id) ON DELETE CASCADE,
    category                  TEXT NOT NULL CHECK (category IN ('academic','personal','career','conversation','roadmap')),
    kind                      TEXT NOT NULL,
    content                   TEXT NOT NULL,
    status                    TEXT NOT NULL CHECK (status IN ('active','superseded')),
    supersedes_id             INTEGER REFERENCES memory_items(id) ON DELETE SET NULL,
    source                    TEXT NOT NULL CHECK (source IN ('conversation','onboarding','student_edit','system')),
    source_message_id         INTEGER,
    data_source               TEXT NOT NULL CHECK (data_source IN ('self_declared','simulated','verified_official')),
    created_at                TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS buddy_sessions (
    id                        INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id                TEXT NOT NULL REFERENCES student(student_id) ON DELETE CASCADE,
    started_at                TEXT NOT NULL,
    last_activity_at          TEXT NOT NULL,
    ended_at                  TEXT
);

CREATE TABLE IF NOT EXISTS conversation_summaries (
    id                        INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id                TEXT NOT NULL REFERENCES student(student_id) ON DELETE CASCADE,
    session_id                INTEGER NOT NULL REFERENCES buddy_sessions(id) ON DELETE CASCADE,
    summary                   TEXT NOT NULL,
    topics_json               TEXT NOT NULL DEFAULT '[]',
    saved_changes_json        TEXT NOT NULL DEFAULT '[]',
    open_items_json           TEXT NOT NULL DEFAULT '[]',
    message_count             INTEGER NOT NULL,
    method                    TEXT NOT NULL DEFAULT 'deterministic',
    created_at                TEXT NOT NULL,
    UNIQUE (session_id)
);

CREATE TABLE IF NOT EXISTS roadmap_task_status (
    id                        INTEGER PRIMARY KEY AUTOINCREMENT,
    roadmap_id                INTEGER NOT NULL REFERENCES roadmaps(id) ON DELETE CASCADE,
    task_id                   TEXT NOT NULL,
    status                    TEXT NOT NULL CHECK (status IN ('done','missed','in_progress','skipped')),
    note                      TEXT,
    source                    TEXT NOT NULL,
    recorded_at               TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS roadmap_change_reasons (
    id                        INTEGER PRIMARY KEY AUTOINCREMENT,
    roadmap_id                INTEGER NOT NULL REFERENCES roadmaps(id) ON DELETE CASCADE,
    previous_roadmap_id       INTEGER REFERENCES roadmaps(id) ON DELETE SET NULL,
    reason                    TEXT NOT NULL,
    created_at                TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_memory_student ON memory_items(student_id, category, status);
CREATE INDEX IF NOT EXISTS idx_sessions_student_mem ON buddy_sessions(student_id, id);
CREATE INDEX IF NOT EXISTS idx_task_status ON roadmap_task_status(roadmap_id, task_id);
"""


# --------------------------------------------------------------------------- v7: progress, mastery, adaptation
PROGRESS_SCHEMA = """
CREATE TABLE IF NOT EXISTS skill_mastery_history (
    id                        INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id                TEXT NOT NULL REFERENCES student(student_id) ON DELETE CASCADE,
    skill_id                  TEXT NOT NULL,
    status                    TEXT NOT NULL CHECK (status IN
                                  ('not_assessed','beginner','developing','proficient','demonstrated_mastery')),
    score                     REAL,
    reliability               TEXT NOT NULL,
    evidence_json             TEXT NOT NULL,
    reason                    TEXT NOT NULL,
    trigger                   TEXT NOT NULL,
    recorded_at               TEXT NOT NULL
);

-- Mastery history is append-only.
CREATE TRIGGER IF NOT EXISTS mastery_history_append_only
BEFORE UPDATE ON skill_mastery_history
BEGIN
    SELECT RAISE(ABORT, 'Mastery history is append-only.');
END;

CREATE TABLE IF NOT EXISTS adaptation_events (
    id                        INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id                TEXT NOT NULL REFERENCES student(student_id) ON DELETE CASCADE,
    event_type                TEXT NOT NULL CHECK (event_type IN
                                  ('weak_exam_result','improved_score','repeatedly_incorrect','missed_tasks',
                                   'career_goal_changed','recommendation_rejected','project_completed',
                                   'availability_changed','new_diagnostic','task_completed')),
    source_ref                TEXT NOT NULL,
    details_json              TEXT NOT NULL,
    status                    TEXT NOT NULL DEFAULT 'new' CHECK (status IN ('new','addressed','dismissed')),
    detected_at               TEXT NOT NULL,
    proposal_id               INTEGER,
    UNIQUE (student_id, event_type, source_ref)
);

CREATE TABLE IF NOT EXISTS adaptation_proposals (
    id                        INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id                TEXT NOT NULL REFERENCES student(student_id) ON DELETE CASCADE,
    based_on_roadmap_id       INTEGER REFERENCES roadmaps(id) ON DELETE SET NULL,
    status                    TEXT NOT NULL CHECK (status IN ('proposed','accepted','declined','superseded')),
    events_json               TEXT NOT NULL,
    outdated_json             TEXT NOT NULL,
    diff_json                 TEXT NOT NULL,
    recalculation_json        TEXT NOT NULL,
    explanation               TEXT NOT NULL,
    resulting_roadmap_id      INTEGER REFERENCES roadmaps(id) ON DELETE SET NULL,
    created_at                TEXT NOT NULL,
    resolved_at               TEXT
);

CREATE INDEX IF NOT EXISTS idx_mastery_student ON skill_mastery_history(student_id, skill_id, id);
CREATE INDEX IF NOT EXISTS idx_events_student ON adaptation_events(student_id, status);
CREATE INDEX IF NOT EXISTS idx_proposals_student ON adaptation_proposals(student_id, status);
"""


# --------------------------------------------------------------------------- v8: career, soft skills, resume
CAREER_SCHEMA = f"""
CREATE TABLE IF NOT EXISTS soft_skill_plans (
    id                        INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id                TEXT NOT NULL REFERENCES student(student_id) ON DELETE CASCADE,
    skill_id                  TEXT NOT NULL,
    objective                 TEXT NOT NULL,
    target_rating             INTEGER NOT NULL CHECK (target_rating BETWEEN 1 AND 4),
    status                    TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','paused','completed')),
    started_at                TEXT NOT NULL,
    updated_at                TEXT NOT NULL,
    UNIQUE (student_id, skill_id)
);

-- Self-ratings are append-only: a new rating never overwrites an old one.
CREATE TABLE IF NOT EXISTS soft_skill_ratings (
    id                        INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id                TEXT NOT NULL REFERENCES student(student_id) ON DELETE CASCADE,
    skill_id                  TEXT NOT NULL,
    rating                    INTEGER NOT NULL CHECK (rating BETWEEN 1 AND 4),
    note                      TEXT,
    data_source               TEXT NOT NULL CHECK (data_source IN {_DATA_SOURCES}),
    rated_at                  TEXT NOT NULL
);
CREATE TRIGGER IF NOT EXISTS soft_skill_ratings_append_only
BEFORE UPDATE ON soft_skill_ratings
BEGIN
    SELECT RAISE(ABORT, 'Soft-skill ratings are append-only.');
END;

CREATE TABLE IF NOT EXISTS soft_skill_logs (
    id                        INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id                TEXT NOT NULL REFERENCES student(student_id) ON DELETE CASCADE,
    skill_id                  TEXT NOT NULL,
    entry_type                TEXT NOT NULL CHECK (entry_type IN ('practice','challenge','reflection','feedback')),
    item_id                   TEXT,
    title                     TEXT NOT NULL,
    minutes                   INTEGER,
    notes                     TEXT,
    feedback_from             TEXT CHECK (feedback_from IS NULL OR feedback_from IN
                                  ('peer','senior','mentor','faculty','interviewer','club','other')),
    data_source               TEXT NOT NULL CHECK (data_source IN {_DATA_SOURCES}),
    status                    TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','removed')),
    week_start                TEXT NOT NULL,
    logged_at                 TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS resume_entries (
    id                        INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id                TEXT NOT NULL REFERENCES student(student_id) ON DELETE CASCADE,
    section                   TEXT NOT NULL CHECK (section IN ('education','academic_achievement','technical_skill',
                                  'project','internship','position_of_responsibility','certification','competition',
                                  'extracurricular')),
    title                     TEXT NOT NULL,
    organisation              TEXT,
    role                      TEXT,
    start_date                TEXT,
    end_date                  TEXT,
    description               TEXT,
    bullets_json              TEXT NOT NULL DEFAULT '[]',
    skills_json               TEXT NOT NULL DEFAULT '[]',
    link                      TEXT,
    data_source               TEXT NOT NULL CHECK (data_source IN {_DATA_SOURCES}),
    verification              TEXT NOT NULL CHECK (verification IN
                                  ('unverified','proof_link','institute_record','learnmate_record')),
    source_ref                TEXT,
    status                    TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','superseded','removed')),
    supersedes_id             INTEGER REFERENCES resume_entries(id),
    created_at                TEXT NOT NULL,
    updated_at                TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS resume_versions (
    id                        INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id                TEXT NOT NULL REFERENCES student(student_id) ON DELETE CASCADE,
    version                   INTEGER NOT NULL,
    format_id                 TEXT NOT NULL,
    target_domain             TEXT,
    content_json              TEXT NOT NULL,
    completeness              REAL NOT NULL,
    created_at                TEXT NOT NULL,
    UNIQUE (student_id, version)
);
CREATE TRIGGER IF NOT EXISTS resume_versions_immutable
BEFORE UPDATE ON resume_versions
BEGIN
    SELECT RAISE(ABORT, 'Saved resume versions cannot be changed.');
END;

CREATE TABLE IF NOT EXISTS career_roadmaps (
    id                        INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id                TEXT NOT NULL REFERENCES student(student_id) ON DELETE CASCADE,
    version                   INTEGER NOT NULL,
    code                      TEXT NOT NULL UNIQUE,
    domains_json              TEXT NOT NULL,
    content_json              TEXT NOT NULL,
    fingerprint               TEXT NOT NULL,
    status                    TEXT NOT NULL CHECK (status IN ('draft','active','superseded')),
    created_at                TEXT NOT NULL,
    activated_at              TEXT,
    UNIQUE (student_id, version)
);
CREATE TRIGGER IF NOT EXISTS career_roadmaps_content_immutable
BEFORE UPDATE OF content_json, domains_json, fingerprint, version, code ON career_roadmaps
BEGIN
    SELECT RAISE(ABORT, 'Saved career roadmap content cannot be changed.');
END;

-- Job description matches. The job description text itself is not stored.
CREATE TABLE IF NOT EXISTS jd_matches (
    id                        INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id                TEXT NOT NULL REFERENCES student(student_id) ON DELETE CASCADE,
    title                     TEXT,
    jd_fingerprint            TEXT NOT NULL,
    result_json               TEXT NOT NULL,
    created_at                TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_soft_logs ON soft_skill_logs(student_id, skill_id, week_start);
CREATE INDEX IF NOT EXISTS idx_resume_entries ON resume_entries(student_id, status, section);
CREATE INDEX IF NOT EXISTS idx_career_roadmaps ON career_roadmaps(student_id, status);
"""


# --------------------------------------------------------------------------- v9: competitive programming
CONTEST_SCHEMA = f"""
CREATE TABLE IF NOT EXISTS cp_profiles (
    student_id                TEXT PRIMARY KEY REFERENCES student(student_id) ON DELETE CASCADE,
    language                  TEXT,
    experience                TEXT NOT NULL CHECK (experience IN ('none','tried','occasional','regular')),
    platforms_json            TEXT NOT NULL DEFAULT '[]',
    self_level                TEXT NOT NULL CHECK (self_level IN ('complete_beginner','beginner','intermediate','advanced')),
    known_topics_json         TEXT NOT NULL DEFAULT '[]',
    weekly_practice_hours     REAL CHECK (weekly_practice_hours IS NULL OR (weekly_practice_hours > 0 AND weekly_practice_hours <= 40)),
    preferred_difficulty      TEXT NOT NULL DEFAULT 'matched' CHECK (preferred_difficulty IN ('easier','matched','harder')),
    goal_rating_json          TEXT,
    data_source               TEXT NOT NULL CHECK (data_source IN {_DATA_SOURCES}),
    created_at                TEXT NOT NULL,
    updated_at                TEXT NOT NULL
);

-- Platform ratings are append-only. LearnMate cannot check them, so they are self-reported.
CREATE TABLE IF NOT EXISTS cp_ratings (
    id                        INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id                TEXT NOT NULL REFERENCES student(student_id) ON DELETE CASCADE,
    platform                  TEXT NOT NULL,
    rating                    INTEGER NOT NULL CHECK (rating >= 0 AND rating <= 5000),
    verification              TEXT NOT NULL CHECK (verification IN ('self_reported','proof_link')),
    proof_url                 TEXT,
    data_source               TEXT NOT NULL CHECK (data_source IN {_DATA_SOURCES}),
    recorded_at               TEXT NOT NULL
);
CREATE TRIGGER IF NOT EXISTS cp_ratings_append_only
BEFORE UPDATE ON cp_ratings
BEGIN
    SELECT RAISE(ABORT, 'Rating history is append-only.');
END;

CREATE TABLE IF NOT EXISTS cp_participation (
    id                        INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id                TEXT NOT NULL REFERENCES student(student_id) ON DELETE CASCADE,
    contest_id                TEXT,
    contest_name              TEXT NOT NULL,
    platform                  TEXT NOT NULL,
    series                    TEXT,
    difficulty                TEXT CHECK (difficulty IS NULL OR difficulty IN
                                  ('complete_beginner','beginner','intermediate','advanced')),
    contest_date              TEXT NOT NULL,
    problems_total            INTEGER CHECK (problems_total IS NULL OR problems_total > 0),
    problems_solved           INTEGER NOT NULL CHECK (problems_solved >= 0),
    upsolved                  INTEGER NOT NULL DEFAULT 0 CHECK (upsolved >= 0),
    topics_struggled_json     TEXT NOT NULL DEFAULT '[]',
    review_notes              TEXT,
    reviewed                  INTEGER NOT NULL DEFAULT 0,
    data_source               TEXT NOT NULL CHECK (data_source IN {_DATA_SOURCES}),
    recorded_at               TEXT NOT NULL,
    CHECK (problems_total IS NULL OR problems_solved + upsolved <= problems_total)
);

CREATE TABLE IF NOT EXISTS cp_saved (
    id                        INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id                TEXT NOT NULL REFERENCES student(student_id) ON DELETE CASCADE,
    contest_id                TEXT NOT NULL,
    status                    TEXT NOT NULL CHECK (status IN ('saved','registered','participated','dismissed')),
    saved_at                  TEXT NOT NULL,
    updated_at                TEXT NOT NULL,
    UNIQUE (student_id, contest_id)
);

CREATE TABLE IF NOT EXISTS cp_alert_prefs (
    student_id                TEXT PRIMARY KEY REFERENCES student(student_id) ON DELETE CASCADE,
    enabled                   INTEGER NOT NULL DEFAULT 1,
    registration              INTEGER NOT NULL DEFAULT 1,
    registration_days_before  INTEGER NOT NULL DEFAULT 2 CHECK (registration_days_before BETWEEN 0 AND 14),
    starting                  INTEGER NOT NULL DEFAULT 1,
    starting_hours_before     INTEGER NOT NULL DEFAULT 2 CHECK (starting_hours_before BETWEEN 0 AND 48),
    review                    INTEGER NOT NULL DEFAULT 1,
    review_hours_after        INTEGER NOT NULL DEFAULT 12 CHECK (review_hours_after BETWEEN 0 AND 168),
    updated_at                TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS cp_reminders (
    id                        INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id                TEXT NOT NULL REFERENCES student(student_id) ON DELETE CASCADE,
    contest_id                TEXT NOT NULL,
    kind                      TEXT NOT NULL CHECK (kind IN ('registration','starting','review')),
    due_at                    TEXT NOT NULL,
    status                    TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','dismissed','done','cancelled')),
    created_at                TEXT NOT NULL,
    UNIQUE (student_id, contest_id, kind)
);

CREATE INDEX IF NOT EXISTS idx_cp_part ON cp_participation(student_id, contest_date);
CREATE INDEX IF NOT EXISTS idx_cp_rem ON cp_reminders(student_id, status, due_at);
"""


# --------------------------------------------------------------------------- v10: LLM usage log
USAGE_SCHEMA = """
-- Small per-student app settings (e.g. setup guide hidden, steps skipped).
CREATE TABLE IF NOT EXISTS app_preferences (
    student_id                TEXT NOT NULL REFERENCES student(student_id) ON DELETE CASCADE,
    key                       TEXT NOT NULL,
    value_json                TEXT NOT NULL,
    updated_at                TEXT NOT NULL,
    PRIMARY KEY (student_id, key)
);

-- One row per LLM call. No prompts, replies, student identifiers or keys are stored.
CREATE TABLE IF NOT EXISTS llm_usage (
    id                        INTEGER PRIMARY KEY AUTOINCREMENT,
    model                     TEXT,
    purpose                   TEXT NOT NULL,
    ok                        INTEGER NOT NULL,
    error_kind                TEXT,
    attempts                  INTEGER NOT NULL,
    latency_ms                INTEGER NOT NULL,
    prompt_tokens             INTEGER,
    completion_tokens         INTEGER,
    total_tokens              INTEGER,
    called_at                 TEXT NOT NULL
);
"""


def _add_column_if_missing(conn: sqlite3.Connection, table: str, column: str, ddl: str) -> None:
    cols = {r[1] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}
    if column not in cols:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {ddl}")


def default_db_path() -> Path | str:
    override = os.getenv("LEARNMATE_DB_PATH")
    if override:
        return override if override == ":memory:" else Path(override)
    return DEFAULT_DB_PATH


def connect(path: str | Path | None = None) -> sqlite3.Connection:
    """Open a connection with foreign keys on and the schema initialised."""
    target = path if path is not None else default_db_path()
    if target != ":memory:":
        Path(target).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(target))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    init_schema(conn)
    return conn


def init_schema(conn: sqlite3.Connection) -> None:
    """Create tables if needed. Idempotent."""
    conn.executescript(SCHEMA)
    row = conn.execute("SELECT version FROM schema_version").fetchone()
    if row is not None and row["version"] > SCHEMA_VERSION:
        raise RuntimeError(
            f"Database schema version {row['version']} is newer than this code ({SCHEMA_VERSION})."
        )
    # Migrations are additive (CREATE ... IF NOT EXISTS), so an existing v1
    # database gains the v2 tables without touching its data.
    conn.executescript(ASSESSMENT_SCHEMA)
    conn.executescript(PLANNING_SCHEMA)
    conn.executescript(ROADMAP_SCHEMA)
    conn.executescript(BUDDY_SCHEMA)
    conn.executescript(MEMORY_SCHEMA)
    conn.executescript(PROGRESS_SCHEMA)
    conn.executescript(CAREER_SCHEMA)
    conn.executescript(CONTEST_SCHEMA)
    conn.executescript(USAGE_SCHEMA)
    _add_column_if_missing(conn, "buddy_messages", "session_id",
                           "session_id INTEGER REFERENCES buddy_sessions(id) ON DELETE SET NULL")
    _add_column_if_missing(conn, "buddy_messages", "flags_json", "flags_json TEXT NOT NULL DEFAULT '[]'")
    if row is None:
        conn.execute("INSERT INTO schema_version (version) VALUES (?)", (SCHEMA_VERSION,))
    elif row["version"] < SCHEMA_VERSION:
        conn.execute("UPDATE schema_version SET version = ?", (SCHEMA_VERSION,))
    conn.commit()
