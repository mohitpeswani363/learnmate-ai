# Testing

```bash
pip install -r requirements.txt
pytest                         # everything (about 20 s)
pytest tests/test_e2e_journey.py -v        # the end-to-end student journey
pytest tests/test_buddy_app.py -v          # headless UI tests (Streamlit AppTest)
```

No test calls a real LLM or the network: model calls use a fake LiteLLM completion function, and one
test blocks sockets to prove the contest engine makes no network calls.

## Coverage of the required areas

| Requirement | Where it is tested |
|---|---|
| Student registration | `test_profile.py` (consent, IDs, validation), `test_buddy_app.py::test_new_profile_requires_consent`, `test_e2e_journey.py` |
| Profile persistence | `test_profile.py` (reopen database), `test_e2e_journey.py` (new session sees saved data), `test_buddy_app.py::test_settings_profile_edit_needs_confirmation` |
| Subject credit accuracy | `test_knowledge_base.py` (official credits, provenance), `test_profile.py` (credits from the KB, reported credits flagged), `test_e2e_journey.py` (CS2101 = 4.5, verified) |
| Examination percentage calculations | `test_profile.py`, `test_assessment.py::TestScoreCalculation`, `test_buddy_app.py::test_academic_hub_add_result_and_diagnostic` (18/30 = 60%) |
| Skill gap analysis | `test_skill_gap.py` (40 tests: requirements, classification, priorities, determinism) |
| Roadmap generation | `test_roadmap.py` (36), `test_buddy_app.py::test_roadmap_generate_publish_and_mark_done` |
| Credit and prerequisite validation | `test_rules.py` (44: credit limits, prerequisites, cycles, non-existent courses, unverified rules) |
| AI response failures | `test_llm.py` (timeouts, rate limits, auth, invalid JSON, repair), `test_buddy.py::TestLLMPath::test_llm_failures_fall_back`, `test_e2e_journey.py` (timeout mid-conversation) |
| Token usage logging | `test_llm.py::test_token_usage_logged_without_content` |
| Persistent memory | `test_memory.py` (47), `test_e2e_journey.py` |
| Career recommendation logic | `test_career.py` (34), `test_e2e_journey.py` (new goal changes gaps, plan and career roadmap) |
| Contest difficulty matching | `test_contests.py` (37: levels, categories, topics, time, language, preferences, demo-data rules) |
| Invalid or incomplete data | `test_assessment.py::TestMissingAndInvalidMarks`, `test_profile.py`, `test_career.py` (validation), `test_contests.py` (invalid seed records), `test_e2e_journey.py::test_incomplete_student_is_never_forced` |
| Every app section renders | `test_buddy_app.py::test_every_section_renders` |

## End-to-end journey

`tests/test_e2e_journey.py::test_full_student_journey` runs the acceptance journey on simulated data
through the real services:

Register → add academic records → assess skills (adaptive diagnostic) → identify gaps → generate and
publish a validated roadmap → chat with the AI buddy (including a model timeout) → save progress →
start a new session (memory persists) → update career goals → receive new recommendations (skill gaps,
an adaptation proposal, a career roadmap and contest matches).
