"""Evidence history: every objective result for a skill, in order, compared with the attempt before it.

Pure functions. Inputs are plain rows read from append-only tables; nothing here writes.
Superseded (corrected) and withdrawn results stay in the history, marked, and are skipped
when attempts are compared.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable

from .models import EvidenceEntry

STABLE_BAND = 5.0          # +/- points counted as "stable"
IMPROVEMENT_EVENT = 10.0   # points that make an "improved score" adaptation event


def classify_change(previous: float | None, score: float) -> str:
    if previous is None:
        return "first"
    delta = score - previous
    if delta > STABLE_BAND:
        return "improved"
    if delta < -STABLE_BAND:
        return "declined"
    return "stable"


def build_history(raw: Iterable[dict]) -> list[EvidenceEntry]:
    """``raw`` items: skill_id, date, assessment_type, family, score, source, ref, status (active/superseded/withdrawn).

    Attempts are numbered and compared within a family (e.g. "CS2101 quiz" or "diagnostic: algorithms")
    using active entries only. Output order is deterministic: skill, date, ref.
    """
    rows = sorted(raw, key=lambda r: (r["skill_id"], r["date"] or "", r["ref"]))
    last: dict[tuple[str, str], float] = {}
    attempts: dict[tuple[str, str], int] = defaultdict(int)
    out: list[EvidenceEntry] = []
    for r in rows:
        key = (r["skill_id"], r["family"])
        status = r.get("status", "active")
        if status == "active":
            prev = last.get(key)
            attempts[key] += 1
            change = classify_change(prev, r["score"])
            last[key] = r["score"]
            attempt = attempts[key]
        else:
            prev, attempt = None, 0
            change = "corrected" if status == "superseded" else "withdrawn"
        out.append(EvidenceEntry(
            skill_id=r["skill_id"], date=r["date"] or "", assessment_type=r["assessment_type"], family=r["family"],
            score=round(r["score"], 2), previous_score=None if prev is None else round(prev, 2), attempt=attempt,
            change=change, source=r["source"], ref=r["ref"], status=status,
        ))
    return out


def improvements(history: Iterable[EvidenceEntry], threshold: float = IMPROVEMENT_EVENT) -> list[EvidenceEntry]:
    return [e for e in history if e.status == "active" and e.previous_score is not None
            and e.score - e.previous_score >= threshold]
