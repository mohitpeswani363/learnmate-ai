"""Models for the Competitive Programming Contest and Opportunity Engine (Module 11)."""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from enum import Enum


class Level(str, Enum):
    COMPLETE_BEGINNER = "complete_beginner"
    BEGINNER = "beginner"
    INTERMEDIATE = "intermediate"
    ADVANCED = "advanced"

    @property
    def rank(self) -> int:
        return list(Level).index(self)

    @property
    def label(self) -> str:
        return self.value.replace("_", " ").capitalize()

    @classmethod
    def from_rank(cls, rank: int) -> Level:
        return list(cls)[max(0, min(3, rank))]


class DataStatus(str, Enum):
    DEMO = "demo"              # illustrative sample: never shown as open or live
    UNVERIFIED = "unverified"  # from a provider but not checked recently
    VERIFIED = "verified"      # from an authorised provider, checked within the freshness window


class Category(str, Enum):
    RECOMMENDED = "recommended"
    SLIGHTLY_CHALLENGING = "slightly_challenging"
    FUTURE_TARGET = "future_target"
    NOT_SUITABLE = "not_suitable"

    @property
    def label(self) -> str:
        return {"recommended": "Recommended for you", "slightly_challenging": "Slightly challenging",
                "future_target": "Future target", "not_suitable": "Not currently suitable"}[self.value]


@dataclass(frozen=True)
class Contest:
    contest_id: str
    name: str
    platform: str
    series: str | None
    contest_url: str
    start: dt.datetime
    end: dt.datetime
    timezone: str
    difficulty: Level
    rating_range: dict | None
    topics: tuple[str, ...]
    eligibility: str
    registration_url: str | None
    source: dict
    last_verified: str | None
    data_status: DataStatus
    format: str = "individual"
    team_size: int = 1
    languages: tuple[str, ...] = ("any",)
    career_tags: tuple[str, ...] = ()
    rated: bool = True
    notes: str = ""
    provider: str = "local_seed"

    @property
    def duration_minutes(self) -> int:
        return int((self.end - self.start).total_seconds() // 60)

    @property
    def is_demo(self) -> bool:
        return self.data_status is DataStatus.DEMO

    def allows_language(self, language: str | None) -> bool:
        if not language or "any" in self.languages:
            return True
        return language.strip().lower() in {x.lower() for x in self.languages}


@dataclass(frozen=True)
class Signal:
    """One input to the level estimate, with where it came from."""

    name: str
    level: Level
    source: str     # self_declared / self_reported_rating / contest_history / diagnostic
    detail: str


@dataclass(frozen=True)
class LevelEstimate:
    level: Level
    signals: tuple[Signal, ...]
    explanation: tuple[str, ...]
    discrepancy: str | None = None


@dataclass(frozen=True)
class CodingSnapshot:
    """Everything the matcher needs, gathered once (deterministic input)."""

    student_id: str
    level: LevelEstimate
    language: str | None
    platforms: tuple[str, ...]
    known_topics: tuple[str, ...]
    evidenced_topics: tuple[str, ...]     # known from diagnostics (correct and attempted)
    weak_topics: tuple[str, ...]
    weekly_practice_hours: float | None
    preferred_difficulty: str
    previous_series: tuple[str, ...]
    previous_platforms: tuple[str, ...]
    career_goals: tuple[str, ...]
    exam_dates: tuple[tuple[str, str], ...] = ()   # (date, label)
    data_is_simulated: bool = False


@dataclass(frozen=True)
class Match:
    contest: Contest
    category: Category
    score: float
    reasons: tuple[str, ...]
    concerns: tuple[str, ...]
    missing_topics: tuple[str, ...]
    known_topics: tuple[str, ...]
    difficulty_gap: int
    availability: str
    components: dict = field(default_factory=dict)
