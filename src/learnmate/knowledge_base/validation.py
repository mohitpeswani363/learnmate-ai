"""Deterministic validation of raw knowledge-base records.

Validation runs on the raw JSON dictionaries *before* they become model
objects, so bad records can be rejected rather than silently loaded.

Errors marked ``rejected=True`` remove the record from the knowledge base.
Other errors are surfaced (``is_valid`` becomes False) but the record is kept
so it can be inspected and fixed. Warnings flag incomplete or unverified data.

Issue codes
-----------
Course errors (record rejected):
    MISSING_CODE, DUPLICATE_CODE, MISSING_TITLE, INVALID_CREDITS,
    INVALID_STATUS, UNVERIFIED_CREDITS_MARKED_VERIFIED,
    VERIFIED_WITHOUT_SOURCE, INVALID_DATE
Course errors (record kept, flagged):
    INVALID_PREREQUISITE, SELF_PREREQUISITE, PREREQUISITE_CYCLE
Course warnings:
    UNVERIFIED_SOURCE, NOT_FULLY_VERIFIED, INCOMPLETE_RECORD, UNKNOWN_SKILL,
    UNUSUAL_CODE_FORMAT
Rule errors (record rejected):
    MISSING_RULE_ID, DUPLICATE_RULE_ID, MISSING_RULE_DESCRIPTION,
    RULE_WITHOUT_SOURCE, INVALID_STATUS
Rule warnings:
    UNVERIFIED_RULE
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from datetime import date

from .models import ValidationIssue, ValidationReport, VerificationStatus

_VALID_STATUSES = {s.value for s in VerificationStatus}
_COURSE_CODE_RE = re.compile(r"^[A-Z]{2}\d{4}$")


def normalise_code(code: object) -> str:
    """Canonical form of a course code: stripped and upper-case."""
    return str(code).strip().upper() if code is not None else ""


def _is_blank(value: object) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _valid_iso_date(value: object) -> bool:
    if not isinstance(value, str):
        return False
    try:
        date.fromisoformat(value)
    except ValueError:
        return False
    return True


def _record_label(raw: dict, index: int) -> str:
    code = normalise_code(raw.get("code"))
    return code or f"<record #{index}>"


def validate_course_records(
    raw_courses: Iterable[dict],
    known_skill_ids: Iterable[str] | None = None,
) -> ValidationReport:
    """Validate raw course dictionaries and decide which are accepted.

    Args:
        raw_courses: Course dictionaries as stored in ``courses.json``.
        known_skill_ids: Skill ids from the taxonomy. When given, unknown
            skill references are flagged.

    Returns:
        A :class:`ValidationReport`. ``accepted_ids`` lists accepted course
        codes in input order; issues are sorted deterministically.
    """
    records = list(raw_courses)
    skills = set(known_skill_ids) if known_skill_ids is not None else None
    report = ValidationReport()
    issues: list[ValidationIssue] = []

    def add(severity: str, code: str, rid: str, msg: str, rejected: bool = False) -> None:
        issues.append(ValidationIssue(severity, code, rid, msg, rejected))

    # Pass 1: duplicate detection. Every copy of a duplicated code is rejected,
    # because there is no safe way to choose which copy is correct.
    code_counts: dict[str, int] = {}
    for raw in records:
        c = normalise_code(raw.get("code")) if isinstance(raw, dict) else ""
        if c:
            code_counts[c] = code_counts.get(c, 0) + 1

    accepted: list[dict] = []
    for index, raw in enumerate(records):
        if not isinstance(raw, dict):
            add("error", "MISSING_CODE", f"<record #{index}>", "Record is not an object.", True)
            continue
        rid = _record_label(raw, index)
        reject_reasons: list[tuple[str, str]] = []

        code = normalise_code(raw.get("code"))
        if not code:
            reject_reasons.append(("MISSING_CODE", "Course code is missing."))
        elif code_counts.get(code, 0) > 1:
            reject_reasons.append(
                ("DUPLICATE_CODE", f"Course code {code} appears {code_counts[code]} times; all copies rejected.")
            )

        if _is_blank(raw.get("title")):
            reject_reasons.append(("MISSING_TITLE", "Course title is missing."))

        credits = raw.get("credits")
        if credits is not None and (
            isinstance(credits, bool) or not isinstance(credits, (int, float)) or credits < 0
        ):
            reject_reasons.append(("INVALID_CREDITS", f"Credits must be a non-negative number, got {credits!r}."))

        prov = raw.get("provenance") or {}
        status = prov.get("verification_status")
        source_url = prov.get("source_url")
        if status not in _VALID_STATUSES:
            reject_reasons.append(("INVALID_STATUS", f"Unknown verification_status {status!r}."))
        else:
            if status == VerificationStatus.VERIFIED.value and _is_blank(source_url):
                reject_reasons.append(
                    ("VERIFIED_WITHOUT_SOURCE", "Record is marked verified but has no source URL.")
                )
            if prov.get("credits_verified") and (
                status == VerificationStatus.UNVERIFIED.value or _is_blank(source_url) or credits is None
            ):
                reject_reasons.append(
                    (
                        "UNVERIFIED_CREDITS_MARKED_VERIFIED",
                        "credits_verified is true but the record has no verified source for its credits.",
                    )
                )

        last_verified = prov.get("last_verified")
        if last_verified is not None and not _valid_iso_date(last_verified):
            reject_reasons.append(("INVALID_DATE", f"last_verified must be YYYY-MM-DD, got {last_verified!r}."))

        if reject_reasons:
            for issue_code, msg in reject_reasons:
                add("error", issue_code, rid, msg, rejected=True)
            report.rejected_ids.append(rid)
            continue

        # Warnings for records that are kept.
        if _is_blank(source_url):
            add("warning", "UNVERIFIED_SOURCE", rid, "No official source URL; treat as unverified.")
        if status != VerificationStatus.VERIFIED.value:
            add("warning", "NOT_FULLY_VERIFIED", rid, f"Verification status is '{status}'.")

        missing = [
            name
            for name in ("department", "credits", "semester", "description", "learning_objectives", "skills_covered")
            if not raw.get(name)
        ]
        if _is_blank(last_verified):
            missing.append("last_verified")
        if missing:
            add("warning", "INCOMPLETE_RECORD", rid, "Missing fields: " + ", ".join(missing) + ".")

        if skills is not None:
            for skill_id in raw.get("skills_covered") or []:
                if skill_id not in skills:
                    add("warning", "UNKNOWN_SKILL", rid, f"Skill '{skill_id}' is not in the skills taxonomy.")

        if not _COURSE_CODE_RE.match(code):
            add("warning", "UNUSUAL_CODE_FORMAT", rid, f"Code {code} does not match the usual XX0000 pattern.")

        accepted.append(raw)
        report.accepted_ids.append(code)

    # Pass 2: prerequisite references, checked against accepted courses only.
    accepted_codes = set(report.accepted_ids)
    graph: dict[str, list[str]] = {}
    for raw in accepted:
        code = normalise_code(raw["code"])
        prereqs = [normalise_code(p) for p in raw.get("prerequisites") or []]
        graph[code] = []
        for prereq in prereqs:
            if prereq == code:
                add("error", "SELF_PREREQUISITE", code, f"{code} lists itself as a prerequisite.")
            elif prereq not in accepted_codes:
                add(
                    "error",
                    "INVALID_PREREQUISITE",
                    code,
                    f"Prerequisite {prereq or '<blank>'} is not a known, accepted course.",
                )
            else:
                graph[code].append(prereq)

    for cycle in _find_cycles(graph):
        add("error", "PREREQUISITE_CYCLE", cycle[0], "Prerequisite cycle: " + " -> ".join(cycle) + ".")

    severity_rank = {"error": 0, "warning": 1}
    report.issues = sorted(issues, key=lambda i: (severity_rank[i.severity], i.record_id, i.code, i.message))
    return report


def _find_cycles(graph: dict[str, list[str]]) -> list[list[str]]:
    """Return each prerequisite cycle once, in a deterministic order."""
    cycles: list[list[str]] = []
    seen_cycles: set[frozenset[str]] = set()
    visited: set[str] = set()

    def dfs(node: str, path: list[str], on_path: set[str]) -> None:
        for nxt in sorted(graph.get(node, [])):
            if nxt in on_path:
                cycle = path[path.index(nxt):] + [nxt]
                key = frozenset(cycle)
                if key not in seen_cycles:
                    seen_cycles.add(key)
                    cycles.append(cycle)
            elif nxt not in visited:
                on_path.add(nxt)
                dfs(nxt, path + [nxt], on_path)
                on_path.discard(nxt)
        visited.add(node)

    for start in sorted(graph):
        if start not in visited:
            dfs(start, [start], {start})
    return cycles


def validate_rule_records(raw_rules: Iterable[dict]) -> ValidationReport:
    """Validate raw academic-rule dictionaries. Rules must cite a source."""
    records = list(raw_rules)
    report = ValidationReport()
    issues: list[ValidationIssue] = []

    id_counts: dict[str, int] = {}
    for raw in records:
        rid = str(raw.get("rule_id") or "").strip() if isinstance(raw, dict) else ""
        if rid:
            id_counts[rid] = id_counts.get(rid, 0) + 1

    for index, raw in enumerate(records):
        if not isinstance(raw, dict):
            issues.append(ValidationIssue("error", "MISSING_RULE_ID", f"<rule #{index}>", "Rule is not an object.", True))
            continue
        rid = str(raw.get("rule_id") or "").strip()
        label = rid or f"<rule #{index}>"
        reasons: list[tuple[str, str]] = []
        if not rid:
            reasons.append(("MISSING_RULE_ID", "Rule identifier is missing."))
        elif id_counts[rid] > 1:
            reasons.append(("DUPLICATE_RULE_ID", f"Rule id {rid} appears {id_counts[rid]} times."))
        if _is_blank(raw.get("description")):
            reasons.append(("MISSING_RULE_DESCRIPTION", "Rule description is missing."))
        if _is_blank(raw.get("source_url")):
            reasons.append(("RULE_WITHOUT_SOURCE", "Academic rules must cite an official source."))
        status = raw.get("verification_status")
        if status not in _VALID_STATUSES:
            reasons.append(("INVALID_STATUS", f"Unknown verification_status {status!r}."))

        if reasons:
            for code, msg in reasons:
                issues.append(ValidationIssue("error", code, label, msg, True))
            report.rejected_ids.append(label)
            continue
        if status != VerificationStatus.VERIFIED.value:
            issues.append(
                ValidationIssue("warning", "UNVERIFIED_RULE", rid, "Rule is not verified; it must not drive decisions.")
            )
        report.accepted_ids.append(rid)

    report.issues = sorted(issues, key=lambda i: (i.severity != "error", i.record_id, i.code))
    return report
