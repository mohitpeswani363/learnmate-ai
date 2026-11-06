"""Tests for the Institute Knowledge Base (Module 1)."""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from learnmate.knowledge_base import (
    CourseNotFoundError,
    KnowledgeBase,
    KnowledgeBaseError,
    PrerequisiteStatus,
    VerificationStatus,
    get_academic_rules,
    get_all_courses,
    get_course_by_code,
    get_courses_by_skill,
    get_prerequisites,
    reload_default_knowledge_base,
    validate_course_data,
)
from learnmate.knowledge_base.validation import validate_course_records, validate_rule_records

REAL_DATA = Path(__file__).resolve().parents[1] / "data"
OFFICIAL_HOST = "https://academics.iitp.ac.in/"


# --------------------------------------------------------------------------- helpers
def make_course(code: str = "CS9001", **overrides) -> dict:
    """A complete, valid synthetic course record (codes CS9xxx are fictional test data)."""
    course = {
        "code": code,
        "title": f"Test Course {code}",
        "department": "Computer Science and Engineering",
        "credits": 3.0,
        "ltp": "3-0-0",
        "semester": 3,
        "category": "core",
        "prerequisites": [],
        "prerequisites_status": "stated_in_source",
        "description": "Synthetic test course.",
        "learning_objectives": ["Objective"],
        "skills_covered": ["programming"],
        "provenance": {
            "source_id": "SRC-TEST",
            "source_url": "https://example.test/curriculum",
            "last_verified": "2026-11-06",
            "verification_status": "verified",
            "credits_verified": True,
            "notes": [],
        },
    }
    prov_overrides = overrides.pop("provenance", None)
    course.update(overrides)
    if prov_overrides:
        course["provenance"].update(prov_overrides)
    return course


def make_rule(rule_id: str = "TEST-RULE-1", **overrides) -> dict:
    rule = {
        "rule_id": rule_id,
        "title": "Test rule",
        "description": "Synthetic rule for tests.",
        "clause": "1.1",
        "conditions": [{"metric": "x", "operator": ">=", "value": 1}],
        "applicable_programme": "B.Tech (all programmes)",
        "source_id": "SRC-TEST",
        "source_url": "https://example.test/ordinance",
        "last_verified": "2026-11-06",
        "verification_status": "verified",
    }
    rule.update(overrides)
    return rule


SKILL_IDS = ["programming", "algorithms", "data_structures"]


def write_kb(tmp_path: Path, courses: list[dict], rules: list[dict] | None = None) -> Path:
    (tmp_path / "courses.json").write_text(json.dumps({"courses": courses}))
    (tmp_path / "rules.json").write_text(json.dumps({"rules": rules if rules is not None else [make_rule()]}))
    (tmp_path / "skills.json").write_text(
        json.dumps({"skills": [{"id": s, "name": s.replace("_", " ").title(), "category": "t"} for s in SKILL_IDS]})
    )
    return tmp_path


@pytest.fixture
def real_kb() -> KnowledgeBase:
    return KnowledgeBase.from_dir(REAL_DATA)


@pytest.fixture(autouse=True)
def _fresh_default_kb(monkeypatch):
    monkeypatch.delenv("LEARNMATE_DATA_DIR", raising=False)
    reload_default_knowledge_base()
    yield
    reload_default_knowledge_base()


# --------------------------------------------------------------------------- real data
class TestRealData:
    def test_loads_strictly_without_errors(self):
        kb = KnowledgeBase.from_dir(REAL_DATA, strict=True)
        assert kb.course_report.is_valid
        assert kb.rule_report.is_valid
        assert kb.course_report.rejected_ids == []

    def test_course_count_within_mini_ps_bounds(self):
        assert 8 <= len(get_all_courses()) <= 15

    def test_rule_count_within_mini_ps_bounds(self):
        # 2-3 fully verified rules (mini-PS requirement), plus clause 8.4(b), which is kept as
        # 'partially_verified' (Module 6) so the rule engine can flag credit loads for verification.
        verified = get_academic_rules(verified_only=True)
        assert 2 <= len(verified) <= 3
        others = [r for r in get_academic_rules() if r.verification_status is not VerificationStatus.VERIFIED]
        assert [r.rule_id for r in others] == ["IITP-BTECH-SEM-CREDITS"]
        assert all(r.notes for r in others)  # uncertainty must be explained

    def test_every_record_cites_official_source(self, real_kb):
        for course in real_kb.get_all_courses():
            assert course.provenance.source_url.startswith(OFFICIAL_HOST), course.code
            assert course.provenance.last_verified
        for rule in real_kb.get_academic_rules():
            assert rule.source_url.startswith(OFFICIAL_HOST), rule.rule_id
            assert rule.clause

    def test_no_prerequisites_are_invented(self, real_kb):
        # The official curriculum lists none; the KB must say "not stated", not "none".
        for course in real_kb.get_all_courses():
            assert course.prerequisites == ()
            assert course.prerequisites_status is PrerequisiteStatus.NOT_STATED_IN_SOURCE

    def test_only_source_read_credits_marked_verified(self, real_kb):
        for course in real_kb.get_all_courses():
            if course.provenance.credits_verified:
                assert course.credits is not None
                assert course.provenance.verification_status is not VerificationStatus.UNVERIFIED

    def test_all_skill_references_exist(self, real_kb):
        assert real_kb.course_report.by_code("UNKNOWN_SKILL") == []

    def test_partially_verified_courses_flagged_incomplete(self, real_kb):
        incomplete = {c.code for c in real_kb.get_incomplete_courses()}
        assert {"CS1101", "MA1101", "HS1101"} <= incomplete
        flagged = {i.record_id for i in real_kb.course_report.by_code("INCOMPLETE_RECORD")}
        assert {"CS1101", "MA1101", "HS1101"} <= flagged


# --------------------------------------------------------------------------- acceptance criteria
class TestAcceptanceCriteria:
    def test_retrieve_course_with_credits_prereqs_and_source(self):
        course = get_course_by_code("CS2101")
        assert course is not None
        assert course.title == "Algorithm"
        assert course.credits == 4.5
        assert course.provenance.credits_verified is True
        prereqs = get_prerequisites("CS2101")
        assert prereqs.status is PrerequisiteStatus.NOT_STATED_IN_SOURCE
        assert "not stated" in prereqs.summary
        assert course.provenance.source_url.startswith(OFFICIAL_HOST)
        assert course.provenance.last_verified == "2026-11-06"

    def test_lookup_is_case_and_whitespace_insensitive(self):
        assert get_course_by_code("  cs2202 ").code == "CS2202"

    def test_unknown_course_returns_none(self):
        assert get_course_by_code("XX0000") is None

    def test_prerequisites_of_unknown_course_raises(self):
        with pytest.raises(CourseNotFoundError):
            get_prerequisites("XX0000")

    def test_detects_incomplete_records(self):
        report = validate_course_data()
        assert report.is_valid
        assert report.by_code("INCOMPLETE_RECORD")


# --------------------------------------------------------------------------- queries
class TestQueries:
    def test_courses_by_skill_id_and_name(self):
        by_id = [c.code for c in get_courses_by_skill("data_structures")]
        by_name = [c.code for c in get_courses_by_skill("Data Structures")]
        assert by_id == by_name
        assert "CS1201" in by_id

    def test_courses_by_unknown_skill_is_empty(self):
        assert get_courses_by_skill("underwater basket weaving") == []

    def test_results_are_ordered_and_deterministic(self):
        first = [c.code for c in get_all_courses()]
        second = [c.code for c in KnowledgeBase.from_dir(REAL_DATA).get_all_courses()]
        assert first == second
        keys = [(c.semester, c.code) for c in get_all_courses()]
        assert keys == sorted(keys)

    def test_verified_only_filter(self):
        verified = get_all_courses(verified_only=True)
        assert verified
        assert all(c.provenance.is_verified for c in verified)
        assert len(verified) < len(get_all_courses())

    def test_rules_filter_by_programme(self):
        assert len(get_academic_rules("B.Tech")) == len(get_academic_rules())

    def test_recursive_prerequisites(self, tmp_path):
        courses = [
            make_course("CS9001"),
            make_course("CS9002", prerequisites=["CS9001"]),
            make_course("CS9003", prerequisites=["CS9002"]),
        ]
        kb = KnowledgeBase.from_dir(write_kb(tmp_path, courses))
        assert kb.get_prerequisites("CS9003").codes == ("CS9002",)
        assert kb.get_prerequisites("CS9003", recursive=True).codes == ("CS9002", "CS9001")

    def test_env_var_overrides_data_dir(self, tmp_path, monkeypatch):
        write_kb(tmp_path, [make_course("CS9001")])
        monkeypatch.setenv("LEARNMATE_DATA_DIR", str(tmp_path))
        reload_default_knowledge_base()
        assert [c.code for c in get_all_courses()] == ["CS9001"]


# --------------------------------------------------------------------------- validation
class TestCourseValidation:
    def test_valid_record_passes(self):
        report = validate_course_records([make_course()], SKILL_IDS)
        assert report.is_valid and report.warnings == []

    def test_duplicate_codes_rejected(self):
        report = validate_course_records([make_course("CS9001"), make_course("cs9001 ")], SKILL_IDS)
        assert report.accepted_ids == []
        assert len(report.by_code("DUPLICATE_CODE")) == 2

    @pytest.mark.parametrize("title", [None, "", "   "])
    def test_missing_title_rejected(self, title):
        report = validate_course_records([make_course(title=title)], SKILL_IDS)
        assert report.rejected_ids == ["CS9001"]
        assert report.by_code("MISSING_TITLE")

    def test_missing_code_rejected(self):
        report = validate_course_records([make_course(code="")], SKILL_IDS)
        assert report.by_code("MISSING_CODE") and report.accepted_ids == []

    def test_invalid_prerequisite_reference_flagged(self):
        report = validate_course_records([make_course(prerequisites=["CS0000"])], SKILL_IDS)
        assert not report.is_valid
        assert report.by_code("INVALID_PREREQUISITE")[0].record_id == "CS9001"
        assert report.accepted_ids == ["CS9001"]  # kept for inspection, but flagged

    def test_prerequisite_on_rejected_course_is_invalid(self):
        report = validate_course_records(
            [make_course("CS9001", title=""), make_course("CS9002", prerequisites=["CS9001"])], SKILL_IDS
        )
        assert report.by_code("INVALID_PREREQUISITE")

    def test_self_prerequisite_flagged(self):
        report = validate_course_records([make_course(prerequisites=["CS9001"])], SKILL_IDS)
        assert report.by_code("SELF_PREREQUISITE")

    def test_prerequisite_cycle_flagged(self):
        report = validate_course_records(
            [make_course("CS9001", prerequisites=["CS9002"]), make_course("CS9002", prerequisites=["CS9001"])],
            SKILL_IDS,
        )
        assert len(report.by_code("PREREQUISITE_CYCLE")) == 1

    def test_course_without_source_flagged_unverified(self):
        course = make_course(provenance={"source_url": None, "verification_status": "unverified",
                                          "credits_verified": False})
        report = validate_course_records([course], SKILL_IDS)
        assert report.is_valid
        assert report.by_code("UNVERIFIED_SOURCE") and report.by_code("NOT_FULLY_VERIFIED")

    def test_assumed_credits_cannot_be_marked_verified(self):
        course = make_course(provenance={"verification_status": "unverified", "credits_verified": True})
        report = validate_course_records([course], SKILL_IDS)
        assert report.by_code("UNVERIFIED_CREDITS_MARKED_VERIFIED")
        assert report.rejected_ids == ["CS9001"]

    def test_verified_credits_without_source_rejected(self):
        course = make_course(provenance={"source_url": "", "verification_status": "partially_verified"})
        report = validate_course_records([course], SKILL_IDS)
        assert report.by_code("UNVERIFIED_CREDITS_MARKED_VERIFIED")

    def test_verified_status_without_source_rejected(self):
        course = make_course(provenance={"source_url": None, "credits_verified": False})
        report = validate_course_records([course], SKILL_IDS)
        assert report.by_code("VERIFIED_WITHOUT_SOURCE")

    def test_empty_placeholder_is_kept_as_unverified_and_incomplete(self):
        placeholder = {
            "code": "CS9099",
            "title": "Placeholder awaiting official source",
            "credits": None,
            "provenance": {"source_url": None, "verification_status": "unverified", "credits_verified": False},
        }
        report = validate_course_records([placeholder], SKILL_IDS)
        assert report.accepted_ids == ["CS9099"]
        assert report.by_code("INCOMPLETE_RECORD") and report.by_code("UNVERIFIED_SOURCE")

    @pytest.mark.parametrize("credits", [-1, "four", True])
    def test_invalid_credits_rejected(self, credits):
        report = validate_course_records([make_course(credits=credits)], SKILL_IDS)
        assert report.by_code("INVALID_CREDITS")

    def test_invalid_status_rejected(self):
        report = validate_course_records([make_course(provenance={"verification_status": "probably"})], SKILL_IDS)
        assert report.by_code("INVALID_STATUS")

    def test_bad_date_rejected(self):
        report = validate_course_records([make_course(provenance={"last_verified": "06/11/2026"})], SKILL_IDS)
        assert report.by_code("INVALID_DATE")

    def test_unknown_skill_warned(self):
        report = validate_course_records([make_course(skills_covered=["telepathy"])], SKILL_IDS)
        assert report.is_valid and report.by_code("UNKNOWN_SKILL")

    def test_issue_order_is_deterministic(self):
        records = [make_course("CS9002", title=""), make_course("CS9001", prerequisites=["CS0000"])]
        a = validate_course_records(copy.deepcopy(records), SKILL_IDS).issues
        b = validate_course_records(copy.deepcopy(records), SKILL_IDS).issues
        assert a == b
        assert a[0].severity == "error"


class TestRuleValidation:
    def test_rule_without_source_rejected(self):
        report = validate_rule_records([make_rule(source_url="")])
        assert report.by_code("RULE_WITHOUT_SOURCE") and report.accepted_ids == []

    def test_duplicate_rule_ids_rejected(self):
        report = validate_rule_records([make_rule(), make_rule()])
        assert report.accepted_ids == []

    def test_unverified_rule_warned(self):
        report = validate_rule_records([make_rule(verification_status="unverified")])
        assert report.by_code("UNVERIFIED_RULE")


# --------------------------------------------------------------------------- loading
class TestLoading:
    def test_rejected_records_excluded_from_kb(self, tmp_path):
        courses = [make_course("CS9001"), make_course("CS9002", title=""), make_course("CS9001")]
        courses.append(make_course("CS9003"))
        kb = KnowledgeBase.from_dir(write_kb(tmp_path, courses))
        assert [c.code for c in kb.get_all_courses()] == ["CS9003"]

    def test_strict_mode_raises_on_errors(self, tmp_path):
        write_kb(tmp_path, [make_course(prerequisites=["CS0000"])])
        with pytest.raises(KnowledgeBaseError, match="INVALID_PREREQUISITE"):
            KnowledgeBase.from_dir(tmp_path, strict=True)

    def test_malformed_json_raises(self, tmp_path):
        write_kb(tmp_path, [make_course()])
        (tmp_path / "courses.json").write_text("{not json")
        with pytest.raises(KnowledgeBaseError, match="not valid JSON"):
            KnowledgeBase.from_dir(tmp_path)

    def test_missing_file_raises(self, tmp_path):
        write_kb(tmp_path, [make_course()])
        (tmp_path / "rules.json").unlink()
        with pytest.raises(KnowledgeBaseError, match="not found"):
            KnowledgeBase.from_dir(tmp_path)

    def test_wrong_shape_raises(self, tmp_path):
        write_kb(tmp_path, [make_course()])
        (tmp_path / "courses.json").write_text(json.dumps([make_course()]))
        with pytest.raises(KnowledgeBaseError, match="'courses' list"):
            KnowledgeBase.from_dir(tmp_path)

    def test_models_are_immutable(self, real_kb):
        course = real_kb.get_course_by_code("CS2101")
        with pytest.raises(Exception):
            course.credits = 99  # type: ignore[misc]
