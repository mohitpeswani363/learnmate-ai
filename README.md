# LearnMate AI

**IIT Patna Personalised Academic and Career Growth Buddy.** Adobe mini-PS, **Personalisation** track,
B.Tech Computer Science and Engineering.

LearnMate helps a second-year CSE student balance placement preparation with regular coursework. It
builds a study plan from the student's real subjects, marks, skill evidence, goals and weekly study hours,
checks the plan against IIT Patna academic rules, and keeps it current as new evidence arrives. An AI
buddy explains and coaches, but every number, credit and rule decision comes from deterministic Python
over saved records.

> **Status:** all 12 modules are built, integrated in one Streamlit app, and covered by 524 tests. It runs
> locally. It is not deployed anywhere. It was checked live against one free OpenRouter model, on a short
> run only (see [Known limitations](#known-limitations)).

---

## Contents

- [Features](#features)
- [Architecture](#architecture)
- [Folder structure](#folder-structure)
- [Technology stack](#technology-stack)
- [Database](#database)
- [LLM integration](#llm-integration)
- [Setup](#setup)
- [Running](#running)
- [Testing](#testing)
- [Data and honesty rules](#data-and-honesty-rules)
- [Known limitations](#known-limitations)

---

## Features

The app has eleven sections in an icon sidebar, in a dark indigo design with a friendly robot buddy (an original inline SVG). They share one database and one set of services, so a change
made anywhere (a mark, a goal, weekly hours) is what every other section reads next.

| Section | What it does |
|---|---|
| **Dashboard** | Greeting with a "Chat with Buddy" shortcut; a buddy box that sends your problem straight to the AI Buddy; tiles for credits (verified), an estimated CGPA (only when you have entered grades, labelled self-declared), last exam performance with trend, and focus area; the recommended next step; your roadmap as a timeline; Skill Builder and Career Explorer shortcuts; matched DEMO contests; quick actions; and an 8-step setup guide (only the profile is required; skippable and hideable). |
| **Academic Hub** | Add subjects from the verified IIT Patna course list (credits are never typed by hand), record exam results (percentages calculated), upcoming exams and difficulties; marks-over-time and latest-result charts with a table view; adaptive skill diagnostics taken in the app; weak subjects and repeatedly weak topics. |
| **My Learning Roadmap** | Generates a weekly plan from your latest records, validates it with the academic rule engine, and publishes it only after you confirm (earlier versions are kept). Subject priorities with reasons, weekly targets with exact study steps and completion criteria, a day-by-day schedule, resources, and done/missed tracking. |
| **AI Buddy** | Conversational buddy with guided onboarding, academic and career guidance, recommendation slips, "what I looked at" context cards, a Save/Not now strip for every change, this semester's subjects and previous conversation summaries. |
| **Career Explorer** | 22 career directions (8 technology, 8 management, 6 other), each with technical, business and soft skills, projects, activities, related IIT Patna courses and open resources; compare 2–4 directions; a personalised, versioned career roadmap sized to your real time. |
| **Soft Skills** | 12 skills, each with a self-assessment rubric, objective, weekly practice tasks, challenges, reflections and feedback logging, and progress, all labelled as self-reported. |
| **Resume Studio** | Evidence-based resume entries with source labels, imports from your records (with confirmation), five career-specific formats, bullet checks that never add numbers, job-description keyword matching, and project suggestions. |
| **Contest Hub** | Coding profile, a level estimate (never from degree or year), contests ranked into Recommended / Slightly challenging / Future target / Not currently suitable with reasons, a level-specific roadmap, saved contests and in-app reminders. **Contest data is DEMO DATA.** |
| **Resources** | Every recommended resource in one searchable list (course material, open courses, books, soft-skill guides, practice problem sets), this week's roadmap resources first, each labelled by source. |
| **Progress Centre** | Mastery per skill (Not assessed → Demonstrated mastery, from graded results and diagnostics only), evidence history, weekly activity, the adaptation check that proposes plan updates when evidence changes, and career readiness indicators. |
| **Settings** | Profile editing with confirmation, memory review/correct/remove/export, privacy (export everything, delete conversation history, delete profile), contest reminder preferences, AI connection status and token usage. |

### How the modules connect

| From | To | How |
|---|---|---|
| Profile (M2) | everything | One `student` row and one set of records; every page reads them on each run. |
| Exam records (M2) | analytics (M3), priorities (M5), adaptation (M9) | `analyse_exam_performance` and `score_subjects` read `academic_results` directly. |
| Diagnostics (M3) | Skill Gap Analyzer (M4) | Diagnostic and graded evidence go into `skill_evidence`, the analyser's only proficiency source. |
| Career goals (M2) | skill gaps (M4), roadmaps (M5, M10), contests (M11) | The same `student_goals` rows; goal IDs are the career-map IDs. |
| Roadmap (M5) | rule engine (M6), dashboard, memory (M8) | Every plan is validated before it can be published; task status lives in `roadmap_task_status`. |
| New evidence (M2, M3, M8) | adaptation (M9) | Events (weak result, improved score, missed task, goal or hours change...) produce a proposal you accept or decline. |
| Buddy (M7) | all records via memory (M8) | Intent-scoped context packs, never the whole database. |
| Mastery (M9) | contests (M11), career progress (M10) | DSA mastery can lower an over-optimistic contest level; career indicators use mastery. |

---

## Architecture

```
                    ┌──────────────────────── Streamlit UI (app/) ────────────────────────┐
                    │ buddy_app.py (shell + navigation) · dashboard · academic · roadmap   │
                    │ career_view · contests_view · settings · ui.py (shared rendering)    │
                    └───────────────────────────────┬─────────────────────────────────────┘
                                                    │ calls services only (no SQL, no rules)
 ┌──────────────────────────────────── src/learnmate ────────────────────────────────────────────┐
 │ buddy (M7) ── llm (LiteLLM gateway) ──► OpenRouter (only outbound call, optional)              │
 │   │  intents · context packs · fact guard · safe actions                                        │
 │ memory (M8) · progress (M9) · career (M10) · contests (M11) · journey (M12)                    │
 │ roadmap (M5) ──► rules (M6: VALID / INVALID / NEEDS_VERIFICATION)                               │
 │ skill_gap (M4) ◄── assessment (M3) ◄── profile (M2) ◄── knowledge_base (M1, verified data)      │
 │ db.py: SQLite schema v10, additive migrations, foreign keys, append-only triggers               │
 └─────────────────────────────────────────────────────────────────────────────────────────────────┘
        data/*.json (verified IIT Patna courses and rules, LearnMate guidance, DEMO contests)
```

Design rules that hold everywhere:

- **Deterministic decisions.** Credits, percentages, prerequisites, eligibility, priorities, mastery,
  contest matching and plan validation are plain Python. The same inputs give the same outputs (inputs are
  fingerprinted).
- **The LLM explains; it never decides.** Replies pass a fact guard that withholds any course code, mark,
  credit, grade or memory claim not present in the saved records.
- **Confirmation before important changes.** Hours, goals, plan replacement, profile edits, resume
  imports and deletions all go through a preview and an explicit Save.
- **History is kept.** Results are superseded rather than overwritten; roadmaps, resume versions and career
  roadmaps are immutable; ratings and mastery history are append-only (enforced by database triggers).

---

## Folder structure

```
app/
  buddy_app.py          entry point: sidebar navigation, AI Buddy page, memory and progress views
  dashboard_view.py     Dashboard                 academic_view.py   Academic Hub
  roadmap_view.py       My Learning Roadmap       settings_view.py   Settings
  resources_view.py     Resources
  career_view.py        Career Explorer, Soft Skills, Resume Studio
  contests_view.py      Contest Hub               ui.py              shared helpers and charts
  theme.css             visual design
config/buddy_system_prompt.md   editable system prompt
data/                   courses.json, rules.json (verified IIT Patna), skills.json, question_bank.json,
                        study_topics.json, learning_resources.json, career_skill_map.json,
                        career_domains.json, soft_skills.json, resume_formats.json, skill_keywords.json,
                        cp_topics.json, opportunities.json (DEMO), sources.md (provenance)
docs/                   SCHEMA.md (generated), TESTING.md
examples/               sample plans for the rule engine
scripts/                command-line tools (one per module) and seed_demo_student.py
src/learnmate/
  knowledge_base/ profile/ assessment/ skill_gap/ roadmap/ rules/ llm/ buddy/ memory/ progress/
  career/ contests/ journey.py db.py
tests/                  524 tests, including tests/test_e2e_journey.py and headless UI tests
Dockerfile  docker-compose.yml  .env.example  requirements.txt  pyproject.toml
```

---

## Technology stack

- **Python 3.11+** (developed on 3.13), standard-library `sqlite3`
- **Streamlit** UI, **Altair** charts, **pandas** tables
- **LiteLLM** for every LLM call, **OpenRouter** as the provider
- **python-dotenv** configuration, **pytest** tests, **tzdata** time zones
- Docker and Docker Compose (optional)

---

## Database

One SQLite file (default `var/learnmate.sqlite3`, set with `LEARNMATE_DB_PATH`), schema version 10,
41 tables and 6 integrity triggers. Migrations are additive (`CREATE TABLE IF NOT EXISTS` plus column
checks), so an older database upgrades in place. Deleting a student cascades to every related table.

| Area | Main tables |
|---|---|
| Profile and records | `student`, `enrolled_subjects`, `academic_results`, `student_goals`, `student_challenges`, `learning_preferences`, `student_projects`, `upcoming_assessments`, `change_log` |
| Evidence | `diagnostic_sessions`, `diagnostic_responses`, `result_topic_scores`, `skill_evidence` |
| Plans | `roadmaps` (immutable content), `roadmap_task_status`, `roadmap_change_reasons` |
| Buddy and memory | `buddy_messages`, `buddy_actions`, `buddy_onboarding`, `memory_items`, `buddy_sessions`, `conversation_summaries` |
| Progress | `skill_mastery_history` (append-only), `adaptation_events`, `adaptation_proposals` |
| Career | `soft_skill_plans`, `soft_skill_ratings` (append-only), `soft_skill_logs`, `resume_entries`, `resume_versions` (immutable), `career_roadmaps`, `jd_matches` (no job text stored) |
| Contests | `cp_profiles`, `cp_ratings` (append-only), `cp_participation`, `cp_saved`, `cp_alert_prefs`, `cp_reminders` |
| App | `app_preferences`, `llm_usage` (counts only) |

Full column-level reference: [docs/SCHEMA.md](docs/SCHEMA.md) (regenerate with `python scripts/schema_report.py`).

---

## LLM integration

- **One gateway:** `learnmate.llm.LLMClient` → `litellm.completion` → OpenRouter. No other module talks to
  a model.
- **Tested model:** `openrouter/nvidia/nemotron-3.5-lightning:free` (also the default in `.env.example`).
  Live checks on 6 Nov 2026 used about 1,000–3,300 prompt tokens and 300–650 completion tokens
  per buddy call (more for plan questions, which carry the profile and plan context), taking 5–18 s each. The model reasons before answering, so `LEARNMATE_LLM_MAX_TOKENS` defaults to 4000 and an empty reply is retried.
- **Configuration only through environment variables:** `LLM_MODEL`, `LLM_API_KEY`, `LLM_API_BASE` (must
  look like `openrouter/<provider>/<model>`), plus optional timeout, retries, temperature, max tokens and
  API base. No model names, keys or endpoints are hard-coded.
- **Failure handling:** timeouts, rate limits and provider errors are classified and retried with backoff
  where sensible; JSON replies are validated and repaired once; any failure falls back to LearnMate's
  deterministic built-in answer. The API key is masked in every log message.
- **Token usage logging:** every call records model, purpose, success, attempts, latency and token counts
  in `llm_usage` (never prompts, replies or student IDs). See Settings → AI and usage.
- **Privacy:** passwords, keys, ID numbers, phone numbers and emails are scrubbed before storage or sending;
  messages that look like prompt injection are flagged and cannot create changes; the model gets only the
  context the detected intent needs.
- **Without a key** the whole app works on built-in answers.

---

## Setup

```bash
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env                                    # optional: add LLM_API_KEY and LLM_MODEL
```

`.env` is git-ignored. Environment variables are listed and explained in `.env.example`.

---

## Running

### Local

```bash
streamlit run app/buddy_app.py                          # http://localhost:8501
python scripts/seed_demo_student.py                     # optional: a SIMULATED demo student (DEMO-CSE-2Y)
python scripts/assessment_report.py DEMO-CSE-2Y --simulate-demo   # optional: simulated diagnostics
```

### Docker Compose

```bash
docker compose up --build                               # http://localhost:8501; data in the learnmate-data volume
```

The image runs as a non-root user with a health check. Behind a TLS-inspecting proxy, build with
`docker build --secret id=pip_ca,src=/path/to/ca.crt -t learnmate-ai:local .` so pip can verify downloads
without baking the certificate into the image. `PYTHON_IMAGE` overrides the base image (for example a
registry mirror).

### Command-line tools

| Script | Purpose |
|---|---|
| `kb_report.py` | Knowledge base and provenance |
| `profile_report.py` | Subject-wise record, set weekly hours, export |
| `assessment_report.py` | Take a diagnostic in the terminal, assessment report |
| `skill_gap_report.py` | Skill gaps and priority explanations |
| `roadmap_report.py` | Generate, publish, list roadmaps |
| `validate_plan.py` | Run the academic rule engine on a plan |
| `progress_report.py` | Mastery, evidence history, adaptation check |
| `career_report.py` | Domains, comparisons, career roadmap, resume, job matching |
| `contest_report.py` | DEMO contests, level estimate, ranked contests, reminders |
| `schema_report.py` | Regenerate docs/SCHEMA.md |

---

## Testing

```bash
pytest                                   # 524 tests, about 20 seconds, no network
pytest tests/test_e2e_journey.py -v      # Register → records → diagnostic → gaps → roadmap → buddy →
                                         # progress → new session → new career goal → new recommendations
```

[docs/TESTING.md](docs/TESTING.md) maps every required test area (registration, persistence, credits,
percentages, gaps, roadmaps, rule validation, AI failures, memory, career logic, contest matching,
invalid data) to the tests that cover it.

---

## Data and honesty rules

- **Verified IIT Patna data** (`data/courses.json`, `data/rules.json`) cites the official source and a
  verification date. 14 CSE courses and 4 ordinance rules; one rule (semester credit range) is partially
  verified and can only produce NEEDS_VERIFICATION, never INVALID.
- **Prerequisites** are not stated on the official curriculum page, so every course reads "not stated in
  source" (unknown, not none).
- **LearnMate guidance** (skills, career maps, study topics, soft skills, contest topics) is labelled as
  guidance, not institute requirements or hiring criteria.
- **Every student record** is labelled verified, self-declared, simulated or diagnostic. The demo student
  and all sample data are **simulated**.
- **Contest data is DEMO DATA.** All 16 events in `data/opportunities.json` are illustrative, never
  verified, and are never shown as open or live. Ended events are never listed as upcoming.
- **No guarantees.** Nothing promises an internship, placement, selection or admission.

---

## Known limitations

These are stated plainly; none of the following works today.

- **Limited live LLM testing.** Automated tests use fake completion functions. Live checks were short runs
  (4 buddy calls) on the free Nemotron model: 3 replies came back in the right format, and 1 came back
  malformed, so the buddy fell back to its built-in answer. Free models are rate-limited, so
  expect occasional fallbacks.
- **Not deployed.** It runs locally or in Docker; there is no hosted instance. The Docker image was built
  and run in the development environment (health check passing, data kept across a restart), but not on
  any server.
- **Contest data is not live.** No contest provider is connected; the provider interface refuses live data
  unless an authorised provider is added and `LEARNMATE_ALLOW_LIVE_CONTEST_DATA=1` is set.
- **Reminders are in-app only.** No email, SMS or push notifications; reminders appear when the app is open.
- **Limited verified academic data.** 14 CSE courses (semesters 1–5) and 4 rules. No electives, no
  prerequisites, no grading-scheme weightages and no batch-specific rules are stored.
- **Diagnostics cover 7 skills** (42 LearnMate-authored questions). Business and soft skills have no
  objective assessment, so they stay "not assessed".
- **Weekly roadmap topics** exist for CS and maths skills only; new management skills appear in the
  career roadmap but are not scheduled in the weekly plan.
- **Single-user, single-device storage.** SQLite with no authentication or multi-user access control.
  Suitable for a prototype, not a shared deployment.
- **Estimates are LearnMate's.** Hours per skill or project, rating bands and mastery thresholds are
  planning heuristics, labelled as such.
- **The student's real weekly study hours** have not been provided; demos use simulated values.
- **Resource links** were not re-checked offline.
