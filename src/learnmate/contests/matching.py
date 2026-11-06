"""Level estimate and contest matching (pure, deterministic).

Level is never inferred from degree or academic year. Inputs are the student's own level, a
self-reported platform rating, their contest history and LearnMate diagnostic evidence.
"""

from __future__ import annotations

import datetime as dt
import statistics
from collections.abc import Iterable, Sequence

from .models import Category, CodingSnapshot, Contest, Level, LevelEstimate, Match, Signal
from .providers import availability_label, timing

#: LearnMate heuristic bands: rating -> level, per platform. Not official platform divisions.
RATING_BANDS = {
    "codeforces": ((1200, Level.BEGINNER), (1600, Level.INTERMEDIATE), (10_000, Level.ADVANCED)),
    "codechef": ((1400, Level.BEGINNER), (1800, Level.INTERMEDIATE), (10_000, Level.ADVANCED)),
    "atcoder": ((800, Level.BEGINNER), (1600, Level.INTERMEDIATE), (10_000, Level.ADVANCED)),
    "leetcode": ((1600, Level.BEGINNER), (2000, Level.INTERMEDIATE), (10_000, Level.ADVANCED)),
}
MASTERY_TO_LEVEL = {"beginner": Level.BEGINNER, "developing": Level.BEGINNER, "proficient": Level.INTERMEDIATE,
                    "demonstrated_mastery": Level.ADVANCED}
CATEGORY_ORDER = {c: i for i, c in enumerate(Category)}


def rating_level(platform: str, rating: int) -> Level | None:
    bands = RATING_BANDS.get(platform.strip().lower())
    if not bands:
        return None
    for upper, level in bands:
        if rating < upper:
            return level
    return Level.ADVANCED


def history_level(participations: Sequence[dict]) -> tuple[Level | None, str]:
    """From the last five contests with a known problem count: what level the results point to."""
    usable = [p for p in participations if p.get("problems_total") and p.get("difficulty")][-5:]
    if len(usable) < 2:
        return None, "fewer than two contests with a known number of problems"
    ranks = []
    for p in usable:
        share = p["problems_solved"] / p["problems_total"]
        d = Level(p["difficulty"]).rank
        ranks.append(d + 1 if share >= 0.75 else d if share >= 0.34 else d - 1)
    rank = int(statistics.median_low(ranks))
    solved = sum(p["problems_solved"] for p in usable)
    total = sum(p["problems_total"] for p in usable)
    return Level.from_rank(rank), f"{solved} of {total} problems solved across your last {len(usable)} contests"


def estimate_level(self_level: Level, ratings: Sequence[dict], participations: Sequence[dict],
                   mastery: dict[str, str]) -> LevelEstimate:
    signals = [Signal("Your own assessment", self_level, "self_declared", self_level.label)]
    explanation: list[str] = []
    base = self_level
    if ratings:
        latest = ratings[-1]
        lvl = rating_level(latest["platform"], latest["rating"])
        if lvl:
            signals.append(Signal(f"{latest['platform']} rating", lvl, "self_reported_rating",
                                  f"{latest['rating']} (self-reported"
                                  + (", proof link not opened" if latest.get("verification") == "proof_link" else "")
                                  + ")"))
            base = lvl
            explanation.append(f"Your {latest['platform']} rating of {latest['rating']} (self-reported) falls in "
                               f"LearnMate's {lvl.label.lower()} band, so it is used instead of your own estimate.")
    level = base
    h, h_detail = history_level(participations)
    if h is not None:
        signals.append(Signal("Contest history", h, "contest_history", h_detail))
        combined = Level.from_rank((base.rank + h.rank) // 2)
        if combined is not base:
            explanation.append(f"Your recent contests ({h_detail}) point to {h.label.lower()}, so the estimate is "
                               f"set to {combined.label.lower()} (the lower of the two when they differ).")
        level = combined
    assessed = [MASTERY_TO_LEVEL[mastery[s]] for s in ("data_structures", "algorithms") if mastery.get(s) in MASTERY_TO_LEVEL]
    if assessed:
        d = min(assessed, key=lambda x: x.rank)
        signals.append(Signal("LearnMate DSA diagnostics and graded results", d, "diagnostic",
                              ", ".join(f"{s.replace('_', ' ')}: {mastery[s].replace('_', ' ')}"
                                        for s in ("data_structures", "algorithms") if s in mastery)))
        if d.rank < level.rank - 1:
            level = Level.from_rank(level.rank - 1)
            explanation.append(f"Your data structures and algorithms evidence is at {d.label.lower()} level, so the "
                               f"estimate is lowered one step to {level.label.lower()}.")
    discrepancy = None
    if self_level.rank - level.rank >= 2:
        discrepancy = (f"You rated yourself {self_level.label.lower()}, but your evidence points to "
                       f"{level.label.lower()}. Contests at your evidenced level come first; you can still pick harder ones.")
    elif level.rank - self_level.rank >= 2:
        discrepancy = (f"Your evidence points to {level.label.lower()}, above your own {self_level.label.lower()} "
                       "estimate. You may be ready for harder contests than you think.")
    if not explanation:
        explanation.append(f"Based on your own assessment ({self_level.label.lower()}); add a platform rating or "
                           "log contests to make this more accurate.")
    explanation.append("Your degree and academic year are not used.")
    return LevelEstimate(level, tuple(signals), tuple(explanation), discrepancy)


def match_contest(s: CodingSnapshot, c: Contest, now: dt.datetime, topic_names: dict[str, str],
                  topic_levels: dict[str, int]) -> Match | None:
    """Score and categorise one contest. Ended contests return None (they are never recommended)."""
    if timing(c, now) == "ended":
        return None
    name = lambda t: topic_names.get(t, t.replace("_", " "))  # noqa: E731
    level = s.level.level
    gap = c.difficulty.rank - level.rank
    shift = {"easier": 1, "harder": -1}.get(s.preferred_difficulty, 0)
    adjusted = gap + shift
    known = set(s.known_topics) | set(s.evidenced_topics)
    have = [t for t in c.topics if t in known]
    missing = sorted((t for t in c.topics if t not in known), key=lambda t: (topic_levels.get(t, 9), t))
    # Level-1 topics (implementation, basic maths...) are learnt in the first contests themselves, so coverage
    # is measured on the topics above that; a first-contest round with only level-1 topics counts as covered.
    scored = [t for t in c.topics if topic_levels.get(t, 2) >= 2]
    coverage = (sum(1 for t in scored if t in known) / len(scored)) if scored else 1.0
    weak = [t for t in c.topics if t in s.weak_topics]
    reasons: list[str] = []
    concerns: list[str] = []
    blockers: list[str] = []

    rr = c.rating_range
    band = (f" (illustrative {rr['scale']} range {rr['min']}–{rr['max']})" if rr and rr.get("scale") else "")
    if gap == 0:
        reasons.append(f"{c.difficulty.label} difficulty matches your estimated level{band}.")
    elif gap < 0:
        reasons.append(f"{c.difficulty.label} difficulty is below your {level.label.lower()} level{band}: good for "
                       "speed and confidence.")
    else:
        reasons.append(f"{c.difficulty.label} difficulty is {gap} step{'s' if gap > 1 else ''} above your "
                       f"{level.label.lower()} level{band}.")
    if shift:
        reasons.append("You asked for " + ("easier" if shift > 0 else "harder") + " contests, so this was adjusted.")
    if have:
        reasons.append(f"Covers topics you know: {', '.join(name(t) for t in have[:4])}"
                       + (f" and {len(have) - 4} more" if len(have) > 4 else "") + ".")
    if missing:
        concerns.append(f"Topics new to you: {', '.join(name(t) for t in missing[:4])}.")
    if weak:
        concerns.append(f"Includes {', '.join(name(t) for t in weak)}, which your results show as weak: a chance to "
                        "practise, but expect it to be hard.")
    hours = c.duration_minutes / 60
    if s.weekly_practice_hours is None:
        concerns.append("Add your weekly practice hours so LearnMate can check this fits.")
        time_ok = False
    elif c.duration_minutes > 24 * 60:
        reasons.append(f"Long format ({c.duration_minutes // 1440} days): work at your own pace within your "
                       f"{s.weekly_practice_hours:g} h a week.")
        time_ok = True
    elif s.weekly_practice_hours < hours:
        blockers.append(f"It runs {hours:g} h, more than your {s.weekly_practice_hours:g} h of weekly practice time.")
        time_ok = False
    else:
        time_ok = s.weekly_practice_hours >= hours + 1
        (reasons if time_ok else concerns).append(
            f"The {hours:g} h contest {'fits' if time_ok else 'just fits'} your {s.weekly_practice_hours:g} h a week"
            + ("" if time_ok else ", leaving little time to prepare or upsolve") + ".")
    if not c.allows_language(s.language):
        blockers.append(f"{s.language} is not in this contest's language list.")
    elif s.language:
        reasons.append(f"Allows {s.language}." if "any" not in c.languages else f"Any language, including {s.language}.")
    pref = c.platform.lower() in {p.lower() for p in s.platforms}
    if pref:
        reasons.append(f"On {c.platform}, a platform you prefer.")
    prev = c.series in s.previous_series if c.series else False
    if prev:
        reasons.append("You have taken part in this format before.")
    elif c.platform.lower() not in {p.lower() for p in s.previous_platforms + s.platforms}:
        concerns.append(f"First contest on {c.platform}: try one practice problem there first to learn the judge.")
    career = sorted(set(c.career_tags) & set(s.career_goals))
    if career:
        reasons.append("Relevant to your goal: " + ", ".join(g.replace("_", " ") for g in career) + ".")
    if c.format == "team":
        concerns.append(f"Team contest: you need a team of {c.team_size}. {c.eligibility}")
    if not c.rated:
        reasons.append("Unrated, so there is no rating pressure.")
    clash = [label for day, label in s.exam_dates
             if abs((dt.date.fromisoformat(day) - c.start.date()).days) <= 2]
    if clash:
        concerns.append(f"Close to your {', '.join(clash)}; coursework comes first that week.")

    if blockers:
        category = Category.NOT_SUITABLE
    elif adjusted <= -2:
        category = Category.NOT_SUITABLE
        blockers.append("Well below your level, so you would learn little from it.")
    elif adjusted >= 3:
        category = Category.NOT_SUITABLE
        blockers.append("Too far above your current level for now.")
    elif adjusted == 2:
        category = Category.FUTURE_TARGET
    elif adjusted == 1:
        category = Category.SLIGHTLY_CHALLENGING if coverage >= 0.5 else Category.FUTURE_TARGET
    else:
        category = Category.RECOMMENDED if coverage >= 0.5 else Category.SLIGHTLY_CHALLENGING
    components = {"difficulty": -25 * abs(adjusted), "topics": round(30 * coverage, 1), "platform": 8 if pref else 0,
                  "previous": 5 if prev else 0, "career": 5 if career else 0, "time": 5 if time_ok else 0,
                  "weak_topics": -round(10 * len(weak) / max(1, len(c.topics)), 1), "exam_clash": -10 if clash else 0}
    score = round(100 + sum(components.values()), 1)
    return Match(contest=c, category=category, score=score, reasons=tuple(reasons),
                 concerns=tuple(concerns + blockers), missing_topics=tuple(missing), known_topics=tuple(have),
                 difficulty_gap=gap, availability=availability_label(c, now), components=components)


def rank_contests(s: CodingSnapshot, contests: Iterable[Contest], now: dt.datetime, topic_names: dict[str, str],
                  topic_levels: dict[str, int]) -> list[Match]:
    out = [m for c in contests if (m := match_contest(s, c, now, topic_names, topic_levels)) is not None]
    out.sort(key=lambda m: (CATEGORY_ORDER[m.category], -m.score, m.contest.start, m.contest.contest_id))
    return out
