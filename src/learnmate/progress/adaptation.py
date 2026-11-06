"""Deterministic roadmap-adaptation logic: what in the active plan is out of date, and what would change.

Pure functions over plain dicts so the same inputs always give the same proposal.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping

from .models import EventType, OutdatedItem


def task_key(t: Mapping) -> tuple:
    """Identity of a task across roadmap versions (task ids are per-version)."""
    return (t.get("kind"), t.get("topic_id") or t.get("topic"), t.get("course_code") or t.get("skill_id"))


def _label(t: Mapping) -> str:
    return f"{t.get('subject_or_skill', '')}: {t.get('topic', '')}".strip(": ")


def find_outdated(
    *,
    active_tasks: Iterable[Mapping],
    active_available_minutes: int,
    active_focus_order: list[str],
    active_career_goals: list[str],
    task_status: Mapping[str, str],
    mastered_topics: set[str],
    strong_skills: set[str],
    finished_courses: set[str],
    new_available_minutes: int,
    new_focus_order: list[str],
    new_career_goals: list[str],
    rule_verdict: str | None,
    rule_reasons: list[str],
) -> list[OutdatedItem]:
    out: list[OutdatedItem] = []
    for t in active_tasks:
        tid, kind = t.get("id"), t.get("kind")
        status = task_status.get(tid)
        if status == "done":
            continue
        topic_id = t.get("topic_id")
        if status == "missed":
            out.append(OutdatedItem(tid, _label(t), "You marked this task as missed, so it needs a new slot.",
                                    "missed"))
        elif topic_id and topic_id in mastered_topics and kind in ("academic", "placement"):
            out.append(OutdatedItem(tid, _label(t), "Your newer results show you already handle this topic.",
                                    "mastered"))
        elif kind == "placement" and t.get("skill_id") in strong_skills:
            out.append(OutdatedItem(tid, _label(t), "This skill now meets your goal's target with reliable evidence.",
                                    "skill_now_strong"))
        elif t.get("course_code") and t["course_code"] in finished_courses:
            out.append(OutdatedItem(tid, _label(t), f"{t['course_code']} is no longer in progress in your record.",
                                    "course_completed"))
    if active_available_minutes != new_available_minutes:
        out.append(OutdatedItem(None, None,
                                f"Your weekly study time changed from {active_available_minutes / 60:g} h to "
                                f"{new_available_minutes / 60:g} h, so the schedule no longer fits.", "hours_changed"))
    if sorted(active_career_goals) != sorted(new_career_goals):
        before = ", ".join(active_career_goals) or "none"
        after = ", ".join(new_career_goals) or "none"
        out.append(OutdatedItem(None, None, f"Your career goals changed ({before} -> {after}).", "goal_changed"))
    shared = [c for c in active_focus_order if c in new_focus_order]
    new_shared = [c for c in new_focus_order if c in active_focus_order]
    if shared != new_shared or set(active_focus_order) != set(new_focus_order):
        out.append(OutdatedItem(None, None,
                                "Subject priorities changed: " + " > ".join(new_focus_order or ["none"])
                                + " (was " + " > ".join(active_focus_order or ["none"]) + ").", "priority_changed"))
    if rule_verdict == "INVALID":
        out.append(OutdatedItem(None, None, "The active plan no longer passes academic rule checks: "
                                + "; ".join(rule_reasons), "invalid"))
    return out


def diff_tasks(old: Iterable[Mapping], new: Iterable[Mapping]) -> dict:
    old_map = {task_key(t): t for t in old}
    new_map = {task_key(t): t for t in new}
    added = [_label(new_map[k]) for k in new_map if k not in old_map]
    removed = [_label(old_map[k]) for k in old_map if k not in new_map]
    kept = [_label(new_map[k]) for k in new_map if k in old_map]
    old_min = sum(int(t.get("estimated_minutes") or 0) for t in old_map.values())
    new_min = sum(int(t.get("estimated_minutes") or 0) for t in new_map.values())
    return {"added": added, "removed": removed, "kept": kept, "minutes_before": old_min, "minutes_after": new_min,
            "changed": bool(added or removed or old_min != new_min)}


def explain(events: list[dict], outdated: list[OutdatedItem], diff: dict, recalculation: dict) -> str:
    """Plain-language, deterministic explanation of a proposal."""
    lines: list[str] = []
    if events:
        labels = sorted({EventType(e["event_type"]).label.lower() for e in events})
        lines.append("What changed since your current plan: " + ", ".join(labels) + ".")
    if outdated:
        lines.append("Out of date in your current plan:")
        lines += [f"- {o.topic + ': ' if o.topic else ''}{o.reason}" for o in outdated[:8]]
        if len(outdated) > 8:
            lines.append(f"- and {len(outdated) - 8} more.")
    hp_b, hp_a = recalculation.get("high_priority_before", []), recalculation.get("high_priority_after", [])
    if hp_b != hp_a:
        lines.append("High-priority skills: " + (", ".join(hp_a) or "none") + " (was " + (", ".join(hp_b) or "none") + ").")
    if diff.get("changed"):
        parts = []
        if diff["added"]:
            parts.append(f"adds {len(diff['added'])} task(s)")
        if diff["removed"]:
            parts.append(f"drops {len(diff['removed'])} task(s)")
        parts.append(f"planned study time {diff['minutes_before']} -> {diff['minutes_after']} min")
        lines.append("The proposed version " + ", ".join(parts) + ".")
    lines.append("Your current plan stays active, and every earlier version is kept, until you accept.")
    return "\n".join(lines)
