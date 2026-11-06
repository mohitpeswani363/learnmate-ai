"""Personalised contest roadmap by level (pure, deterministic)."""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence

from .matching import RATING_BANDS
from .models import Category, CodingSnapshot, Level, Match

SLOT = 15
REVIEW_STEPS = (
    "Within 24 hours, write down how many problems you solved and where you got stuck.",
    "For each unsolved problem, note the topic and why: did not know the idea, knew it but ran out of time, or a bug.",
    "Read the editorial for the first unsolved problem and upsolve it without looking at the solution code.",
    "Add the topic of each unsolved problem to your practice list for next week.",
    "Log the contest in LearnMate so your level estimate and weak topics stay accurate.",
)
PLANS = {  # share of weekly practice time
    "beginner": (("Learn one new topic from your prerequisite list", 0.40),
                 ("Warm-up problems on topics you know", 0.35),
                 ("One beginner contest or a virtual contest", 0.25)),
    "intermediate": (("Timed topic set: 3 problems in 45 minutes on a weak topic", 0.35),
                     ("One virtual or live contest under contest conditions", 0.35),
                     ("Upsolve and review the contest", 0.30)),
    "advanced": (("Specialised topic study with hard problems", 0.40),
                 ("One advanced contest or a hard virtual contest", 0.35),
                 ("Upsolve to one problem beyond your best", 0.25)),
}


def _group(level: Level) -> str:
    return "beginner" if level.rank <= 1 else "intermediate" if level is Level.INTERMEDIATE else "advanced"


def weekly_plan(hours: float, group: str) -> list[dict]:
    total = int(hours * 60)
    out, used = [], 0
    for i, (activity, share) in enumerate(PLANS[group]):
        minutes = total - used if i == len(PLANS[group]) - 1 else max(SLOT, int(total * share) // SLOT * SLOT)
        used += minutes
        out.append({"activity": activity, "minutes": minutes})
    return out


def _ordered_prereqs(missing: Sequence[str], topics: dict[str, dict], known: set[str]) -> list[str]:
    """Missing topics plus any unknown prerequisites, prerequisites first."""
    order: list[str] = []

    def visit(t: str, stack: tuple = ()) -> None:
        if t in order or t in known or t in stack or t not in topics:
            return
        for p in topics[t]["prerequisites"]:
            visit(p, stack + (t,))
        order.append(t)

    for t in missing:   # caller's order: weak topics first, then by contest
        visit(t)
    return order


def _topic_card(t: str, topics: dict[str, dict], study: dict[str, dict]) -> dict:
    info = topics[t]
    st = study.get(info.get("study_topic") or "")
    return {"id": t, "name": info["name"], "level": info["level"],
            "study": st["study"] if st else None, "practice": st["practice"] if st else None,
            "warmups": info["warmups"][:2]}


def build_contest_roadmap(s: CodingSnapshot, matches: Sequence[Match], topics: dict[str, dict],
                          study: dict[str, dict], participations: Sequence[dict], ratings: Sequence[dict],
                          goal: dict | None) -> dict:
    level = s.level.level
    group = _group(level)
    known = set(s.known_topics) | set(s.evidenced_topics)
    rec = [m for m in matches if m.category is Category.RECOMMENDED]
    stretch = [m for m in matches if m.category is Category.SLIGHTLY_CHALLENGING]
    future = [m for m in matches if m.category is Category.FUTURE_TARGET]
    base = {"level": level.value, "level_label": level.label, "group": group,
            "level_explanation": list(s.level.explanation), "discrepancy": s.level.discrepancy,
            "data_is_simulated": s.data_is_simulated,
            "post_contest_review": list(REVIEW_STEPS),
            "note": ("Contest names and dates come from DEMO DATA; check each platform for real contests. Ratings "
                     "and contest results are self-reported.")}
    if s.weekly_practice_hours is None:
        return {**base, "blocked": "Add your weekly practice hours first. LearnMate will not guess how much time "
                                   "you have for competitive programming."}
    base["weekly_plan"] = weekly_plan(s.weekly_practice_hours, group)
    struggled = Counter(t for p in participations for t in p.get("topics_struggled", []))
    weak = list(dict.fromkeys(list(s.weak_topics) + [t for t, n in struggled.most_common() if n >= 1]))

    if group == "beginner":
        picks = (rec or stretch)[:3]
        missing = [t for t in weak if t not in known] + [t for m in picks for t in m.missing_topics]
        missing = sorted(dict.fromkeys(missing), key=lambda x: (x not in weak, topics.get(x, {}).get("level", 9), x))
        pre = _ordered_prereqs(missing or [t for t in topics if topics[t]["level"] == 1], topics, known)
        warm_topics = [t for t in sorted(known, key=lambda x: (topics.get(x, {}).get("level", 9), x)) if t in topics][:3] \
            + pre[:2]
        return {**base,
                "recommended_contests": [_m(m) for m in picks],
                "prerequisite_topics": [_topic_card(t, topics, study) for t in pre[:6]],
                "warmup_problems": [{"topic": topics[t]["name"], **w} for t in warm_topics for w in topics[t]["warmups"][:1]],
                "focus": "Solve the first two or three problems of beginner rounds reliably before moving up."}
    if group == "intermediate":
        common = Counter(t for m in rec + stretch for t in m.missing_topics)
        weak_cards = [_topic_card(t, topics, study) for t in (weak + [t for t, _ in common.most_common()])
                      if t in topics][:5]
        latest = ratings[-1] if ratings else None
        target = None
        if latest:
            bands = RATING_BANDS.get(latest["platform"].lower())
            nxt = next((u for u, _ in bands if latest["rating"] < u), None) if bands else None
            if nxt and nxt < 10_000:
                target = {"platform": latest["platform"], "current": latest["rating"], "next_band": nxt,
                          "note": "A goal to work towards, not a prediction."}
        return {**base,
                "recommended_contests": [_m(m) for m in (rec + stretch)[:4]],
                "difficulty_target": ("Intermediate rounds, plus a beginner round every two weeks to keep your speed "
                                      "on easier problems."),
                "rating_target": target,
                "weak_topics": weak_cards,
                "timed_practice": ("Twice a week: 3 problems on one weak topic in 45 minutes, then read editorials for "
                                   "what you missed. Once a week: a full virtual contest under real time limits.")}
    advanced_topics = [t for t in sorted(topics, key=lambda x: (-topics[x]["level"], x))
                       if topics[t]["level"] == 4 and t not in known]
    history = [{"date": p["contest_date"], "contest": p["contest_name"],
                "solved": f"{p['problems_solved']}/{p['problems_total'] or '?'}"} for p in participations[-8:]]
    rating_history = [{"platform": r["platform"], "rating": r["rating"], "date": r["recorded_at"][:10]}
                      for r in ratings]
    progress = None
    if goal:
        cur = next((r["rating"] for r in reversed(ratings) if r["platform"].lower() == goal["platform"].lower()), None)
        progress = {"goal": goal, "current": cur, "remaining": (goal["rating"] - cur) if cur is not None else None,
                    "note": "Self-reported ratings; a goal, not a prediction."}
    return {**base,
            "recommended_contests": [_m(m) for m in (rec + stretch + future)[:4]],
            "higher_targets": [_m(m) for m in future[:3]] or [_m(m) for m in stretch[:3]],
            "specialised_topics": [_topic_card(t, topics, study) for t in (weak + advanced_topics) if t in topics][:6],
            "goal_progress": progress,
            "rating_history": rating_history, "contest_history": history,
            "goal_prompt": None if goal else "Set a goal (for example a target rating on one platform) to track progress."}


def _m(m: Match) -> dict:
    return {"contest_id": m.contest.contest_id, "name": m.contest.name, "platform": m.contest.platform,
            "start": m.contest.start.isoformat(), "category": m.category.label, "availability": m.availability}
