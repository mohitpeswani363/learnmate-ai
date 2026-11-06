"""Contest data providers.

For the Adobe mini-PS the only provider is the local seed file (DEMO DATA). The application makes
no network calls for contests. A future live provider must:

1. implement :class:`ContestProvider` with ``authorised = True`` (an authorised data provider that
   gave permission; scraping is not acceptable), and
2. be enabled explicitly with ``LEARNMATE_ALLOW_LIVE_CONTEST_DATA=1``.

Otherwise :class:`ContestRepository` refuses it.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Protocol, runtime_checkable

from learnmate.knowledge_base.repository import DEFAULT_DATA_DIR

from .models import Contest, DataStatus, Level

SEED_FILE = "opportunities.json"
FRESH_DAYS = 7   # a "verified" record older than this is shown as needing a re-check
URL_RE = re.compile(r"^https://\S+$")
REQUIRED = ("contest_id", "name", "platform", "contest_url", "start", "end", "timezone", "difficulty", "topics",
            "eligibility", "source", "data_status")


class ContestDataError(ValueError):
    pass


class ProviderNotAllowed(PermissionError):
    pass


@runtime_checkable
class ContestProvider(Protocol):
    name: str
    kind: str            # "local_seed" or "live"
    authorised: bool

    def fetch(self) -> list[dict]:
        """Raw contest records (validated by the repository)."""


class LocalSeedProvider:
    """Reads data/opportunities.json. Everything it returns is DEMO DATA, whatever the file says."""

    kind = "local_seed"
    authorised = True

    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path) if path else DEFAULT_DATA_DIR / SEED_FILE
        self.name = f"local_seed:{self.path.name}"
        self.meta: dict = {}

    def fetch(self) -> list[dict]:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            raise ContestDataError(f"Contest seed file not found: {self.path}") from None
        except json.JSONDecodeError as exc:
            raise ContestDataError(f"{self.path.name} is not valid JSON: {exc}") from None
        self.meta = raw.get("_meta", {})
        return list(raw.get("contests", []))


def _tz_ok(name: str) -> bool:
    try:
        from zoneinfo import ZoneInfo
        ZoneInfo(name)
        return True
    except Exception:  # noqa: BLE001 - missing tz database: accept names that look like IANA zones
        return bool(re.match(r"^[A-Za-z]+/[A-Za-z_]+$", name or ""))


def parse_contest(raw: dict, known_topics: set[str], provider: ContestProvider) -> tuple[Contest | None, list[str]]:
    problems: list[str] = []
    cid = str(raw.get("contest_id") or "?")
    for f in REQUIRED:
        if raw.get(f) in (None, "", []):
            problems.append(f"{cid}: missing {f}")
    if problems:
        return None, problems
    try:
        start = dt.datetime.fromisoformat(raw["start"])
        end = dt.datetime.fromisoformat(raw["end"])
    except ValueError:
        return None, [f"{cid}: start/end must be ISO 8601 date-times"]
    if start.tzinfo is None or end.tzinfo is None:
        problems.append(f"{cid}: start/end need a UTC offset")
    elif end <= start:
        problems.append(f"{cid}: end is not after start")
    if not _tz_ok(raw["timezone"]):
        problems.append(f"{cid}: unknown timezone {raw['timezone']!r}")
    try:
        level = Level(raw["difficulty"])
    except ValueError:
        problems.append(f"{cid}: unknown difficulty {raw['difficulty']!r}")
        level = Level.BEGINNER
    for key in ("contest_url", "registration_url"):
        if raw.get(key) and not URL_RE.match(raw[key]):
            problems.append(f"{cid}: {key} must be an https URL")
    src = raw.get("source") or {}
    if not src.get("url") or not URL_RE.match(src["url"]):
        problems.append(f"{cid}: source needs an https url")
    unknown = [t for t in raw["topics"] if t not in known_topics]
    if unknown:
        problems.append(f"{cid}: unknown topics {', '.join(unknown)}")
    try:
        status = DataStatus(raw["data_status"])
    except ValueError:
        problems.append(f"{cid}: unknown data_status {raw['data_status']!r}")
        status = DataStatus.DEMO
    if provider.kind == "local_seed":
        status = DataStatus.DEMO   # seed data is demo data, always
    elif status is DataStatus.VERIFIED and not raw.get("last_verified"):
        status = DataStatus.UNVERIFIED
    rr = raw.get("rating_range")
    if rr and (rr.get("min") is not None and rr.get("max") is not None and rr["min"] > rr["max"]):
        problems.append(f"{cid}: rating_range min is above max")
    if problems:
        return None, problems
    return Contest(
        contest_id=cid, name=str(raw["name"]), platform=str(raw["platform"]), series=raw.get("series"),
        contest_url=raw["contest_url"], start=start, end=end, timezone=raw["timezone"], difficulty=level,
        rating_range=rr, topics=tuple(raw["topics"]), eligibility=str(raw["eligibility"]),
        registration_url=raw.get("registration_url"), source=dict(src), last_verified=raw.get("last_verified"),
        data_status=status, format=raw.get("format", "individual"), team_size=int(raw.get("team_size", 1)),
        languages=tuple(raw.get("languages") or ("any",)), career_tags=tuple(raw.get("career_tags") or ()),
        rated=bool(raw.get("rated", True)), notes=str(raw.get("notes", "")), provider=provider.name,
    ), []


class ContestRepository:
    """Validated contests from approved providers only."""

    def __init__(self, known_topics: Iterable[str], providers: Sequence[ContestProvider] | None = None) -> None:
        self.known_topics = set(known_topics)
        self.providers = list(providers) if providers is not None else [LocalSeedProvider()]
        for p in self.providers:
            self._check_allowed(p)
        self.problems: list[str] = []
        self._contests: dict[str, Contest] = {}
        self.reload()

    @staticmethod
    def _check_allowed(p: ContestProvider) -> None:
        if not isinstance(p, ContestProvider):
            raise ProviderNotAllowed("Contest providers must implement ContestProvider.")
        if p.kind == "local_seed":
            return
        if not p.authorised:
            raise ProviderNotAllowed(f"{p.name} is not an authorised contest data provider. Scraped or "
                                     "unapproved sources are not allowed.")
        if os.getenv("LEARNMATE_ALLOW_LIVE_CONTEST_DATA") != "1":
            raise ProviderNotAllowed("Live contest data is disabled. The Adobe mini-PS allows outbound calls only "
                                     "to the configured model provider. Set LEARNMATE_ALLOW_LIVE_CONTEST_DATA=1 only "
                                     "for an approved, authorised provider.")

    def reload(self) -> None:
        self.problems, self._contests = [], {}
        for p in self.providers:
            for raw in p.fetch():
                contest, problems = parse_contest(raw, self.known_topics, p)
                if problems:
                    self.problems += problems
                    continue
                if contest.contest_id in self._contests:
                    self.problems.append(f"{contest.contest_id}: duplicate contest id")
                    continue
                self._contests[contest.contest_id] = contest

    def all(self) -> list[Contest]:
        return sorted(self._contests.values(), key=lambda c: (c.start, c.contest_id))

    def get(self, contest_id: str) -> Contest | None:
        return self._contests.get(contest_id)

    @property
    def banner(self) -> str:
        for p in self.providers:
            meta = getattr(p, "meta", {}) or {}
            if meta.get("banner"):
                return meta["banner"]
        return ""


def timing(c: Contest, now: dt.datetime) -> str:
    """upcoming / running / ended, against an aware 'now'."""
    if now >= c.end:
        return "ended"
    if now >= c.start:
        return "running"
    return "upcoming"


def availability_label(c: Contest, now: dt.datetime) -> str:
    """How a contest may be described to the student. Demo data is never 'open' or 'live'."""
    t = timing(c, now)
    if t == "ended":
        return "Ended"
    if c.data_status is DataStatus.DEMO:
        return "DEMO DATA: sample event, not a real announcement"
    if c.data_status is DataStatus.VERIFIED and c.last_verified:
        checked = dt.datetime.fromisoformat(c.last_verified)
        if checked.tzinfo is None:
            checked = checked.replace(tzinfo=dt.timezone.utc)
        if (now - checked).days <= FRESH_DAYS:
            return "Running now" if t == "running" else "Upcoming (verified " + checked.date().isoformat() + ")"
    return "Not recently verified: check the official page"


def presentable_as_live(c: Contest, now: dt.datetime) -> bool:
    return availability_label(c, now).startswith(("Upcoming (verified", "Running now"))
