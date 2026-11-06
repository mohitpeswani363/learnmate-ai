"""Data-driven evaluation of rule conditions from rules.json.

A condition is ``{metric, operator, value, scope, applies_when, on_violation}``.
The engine supplies facts for metrics; a missing fact or an unknown operator
never passes silently - it produces NEEDS_VERIFICATION.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from learnmate.knowledge_base import AcademicRule, RuleCondition, VerificationStatus

from .models import Verdict

MISSING = object()


def compare(actual: Any, operator: str, expected: Any) -> bool | None:
    """True/False for a supported operator, None if it cannot be evaluated."""
    try:
        if operator == ">=":
            return actual >= expected
        if operator == "<=":
            return actual <= expected
        if operator == ">":
            return actual > expected
        if operator == "<":
            return actual < expected
        if operator == "==":
            return actual == expected
        if operator == "!=":
            return actual != expected
        if operator == "between":
            low, high = expected
            return low <= actual <= high
        if operator == "in":
            return actual in expected
    except (TypeError, ValueError):
        return None
    return None


@dataclass(frozen=True)
class ConditionOutcome:
    verdict: Verdict
    reason: str
    actual: Any = None


def evaluate_condition(rule: AcademicRule, cond: RuleCondition, actual: Any) -> ConditionOutcome:
    """Evaluate one condition of a rule against a fact value.

    * Missing fact            -> NEEDS_VERIFICATION (never guessed)
    * Unsupported operator    -> NEEDS_VERIFICATION
    * Rule not fully verified -> at most NEEDS_VERIFICATION (cannot make a plan INVALID or certify it VALID)
    * Otherwise               -> VALID or INVALID
    """
    clause = f"clause {rule.clause}" if rule.clause else rule.rule_id
    expected = f"{cond.operator} {cond.value}"
    if actual is MISSING or actual is None:
        return ConditionOutcome(Verdict.NEEDS_VERIFICATION,
                                f"{rule.title} ({clause}) applies, but LearnMate does not have verified data for "
                                f"'{cond.metric}', so compliance cannot be confirmed.")
    ok = compare(actual, cond.operator, cond.value)
    if ok is None:
        return ConditionOutcome(Verdict.NEEDS_VERIFICATION,
                                f"{rule.title} ({clause}): cannot evaluate '{cond.metric}' {expected}.", actual)
    if rule.verification_status is not VerificationStatus.VERIFIED:
        outcome = "would be met" if ok else "would NOT be met"
        return ConditionOutcome(Verdict.NEEDS_VERIFICATION,
                                f"{rule.title} ({clause}) {outcome} ({cond.metric} = {actual}, required {expected}), "
                                f"but this rule is '{rule.verification_status.value}' so it cannot decide validity.",
                                actual)
    if ok:
        return ConditionOutcome(Verdict.VALID, f"{rule.title} ({clause}) satisfied ({cond.metric} = {actual}).", actual)
    return ConditionOutcome(Verdict.INVALID,
                            f"Violates {rule.title} ({clause}): {cond.metric} = {actual}, required {expected}"
                            + (f" ({cond.on_violation.replace('_', ' ')})." if cond.on_violation else "."), actual)
