"""Competitive Programming Contest and Opportunity Engine (Module 11): service.

Contest data comes only from approved providers (the local DEMO seed file in the mini-PS).
No network calls. Ratings and contest results are self-reported and labelled so.
"""

from __future__ import annotations

import datetime as dt
import json
import re
import sqlite3
from collections import Counter
from collections.abc import Sequence
from pathlib import Path

from learnmate.knowledge_base.repository import DEFAULT_DATA_DIR
from learnmate.memory import scrub_sensitive
from learnmate.profile import ChangePreview, ConfirmationRequiredError
from learnmate.profile.errors import NotFoundError, ProfileValidationError
from learnmate.progress import ProgressService
from learnmate.roadmap import RoadmapService

from .matching import estimate_level, rank_contests
from .models import Category, CodingSnapshot, Contest, Level, Match
from .providers import ContestRepository, availability_label, timing
from .roadmap import build_contest_roadmap

EXPERIENCE = ("none", "tried", "occasional", "regular")
DIFFICULTY_PREFS = ("easier", "matched", "harder")
PLATFORMS = ("Codeforces", "CodeChef", "AtCoder", "LeetCode", "HackerRank", "HackerEarth", "ICPC", "Other")
LANGUAGES = ("C++", "C", "Java", "Python", "Kotlin", "Go", "Rust", "JavaScript", "C#")
REMINDER_KINDS = ("registration", "starting", "review")
SCOPE_NOTE = ("Contest data in this build is DEMO DATA from a local file: sample events for showing how matching "
              "works. They are not announcements, and none of them is open or verified.")


class ContestError(ValueError):
    pass


def _clean(text: str | None, limit: int) -> str | None:
    if text is None or not str(text).strip():
        return None
    return scrub_sensitive(str(text).strip()).text[:limit]


class ContestService:
    def __init__(self, conn: sqlite3.Connection, roadmaps: RoadmapService | None = None,
                 progress: ProgressService | None = None, repository: ContestRepository | None = None,
                 data_dir: str | Path | None = None) -> None:
        self.conn = conn
        self.roadmaps = roadmaps or RoadmapService(conn)
        self.profile = self.roadmaps.profile
        self.assessment = self.roadmaps.assessment
        self.progress = progress or ProgressService(conn, self.roadmaps)
        base = Path(data_dir) if data_dir else DEFAULT_DATA_DIR
        self.topics = {t["id"]: t for t in json.loads((base / "cp_topics.json").read_text(encoding="utf-8"))["topics"]}
        self.study = {t["id"]: t for t in json.loads((base / "study_topics.json").read_text(encoding="utf-8"))["topics"]}
        self.repo = repository or ContestRepository(self.topics)
        self._study_to_cp = {t["study_topic"]: t["id"] for t in self.topics.values() if t.get("study_topic")}

    # ------------------------------------------------------------------ time
    def now(self) -> dt.datetime:
        n = dt.datetime.fromisoformat(self.profile._now())  # noqa: SLF001
        return n if n.tzinfo else n.replace(tzinfo=dt.timezone.utc)

    # ================================================================== coding profile
    def _validate_profile(self, f: dict) -> dict:
        out = {}
        lang = (f.get("language") or "").strip() or None
        if lang and lang not in LANGUAGES:
            raise ProfileValidationError(f"Language must be one of: {', '.join(LANGUAGES)}.")
        out["language"] = lang
        if f.get("experience") not in EXPERIENCE:
            raise ProfileValidationError(f"Experience must be one of: {', '.join(EXPERIENCE)}.")
        out["experience"] = f["experience"]
        plats = list(dict.fromkeys(f.get("platforms") or []))
        bad = [p for p in plats if p not in PLATFORMS]
        if bad:
            raise ProfileValidationError(f"Unknown platform(s): {', '.join(bad)}.")
        out["platforms"] = plats
        try:
            out["self_level"] = Level(f.get("self_level")).value
        except ValueError:
            raise ProfileValidationError("Level must be complete_beginner, beginner, intermediate or advanced.") from None
        topics = list(dict.fromkeys(f.get("known_topics") or []))
        unknown = [t for t in topics if t not in self.topics]
        if unknown:
            raise ProfileValidationError(f"Unknown topic(s): {', '.join(unknown)}.")
        out["known_topics"] = topics
        hours = f.get("weekly_practice_hours")
        if hours is not None:
            try:
                hours = float(hours)
            except (TypeError, ValueError):
                raise ProfileValidationError("Weekly practice hours must be a number.") from None
            if not 0 < hours <= 40:
                raise ProfileValidationError("Weekly practice hours must be between 0 and 40.")
        out["weekly_practice_hours"] = hours
        pref = f.get("preferred_difficulty") or "matched"
        if pref not in DIFFICULTY_PREFS:
            raise ProfileValidationError("Preferred difficulty must be easier, matched or harder.")
        out["preferred_difficulty"] = pref
        goal = f.get("goal_rating")
        if goal:
            if not isinstance(goal, dict) or not goal.get("platform") or not isinstance(goal.get("rating"), int):
                raise ProfileValidationError("A rating goal needs a platform and a whole-number rating.")
            if not 0 < goal["rating"] <= 5000:
                raise ProfileValidationError("Goal rating must be between 1 and 5000.")
        out["goal_rating"] = goal or None
        if f.get("experience") == "none" and topics and out["self_level"] in ("intermediate", "advanced"):
            pass  # allowed: the level estimate explains any discrepancy
        return out

    def get_profile(self, student_id: str) -> dict | None:
        r = self.conn.execute("SELECT * FROM cp_profiles WHERE student_id = ?", (student_id,)).fetchone()
        if r is None:
            return None
        return {"student_id": r["student_id"], "language": r["language"], "experience": r["experience"],
                "platforms": json.loads(r["platforms_json"]), "self_level": r["self_level"],
                "known_topics": json.loads(r["known_topics_json"]), "weekly_practice_hours": r["weekly_practice_hours"],
                "preferred_difficulty": r["preferred_difficulty"],
                "goal_rating": json.loads(r["goal_rating_json"]) if r["goal_rating_json"] else None,
                "data_source": r["data_source"], "created_at": r["created_at"], "updated_at": r["updated_at"]}

    def save_profile(self, student_id: str, *, confirmed: bool = False, data_source: str = "self_declared",
                     **fields) -> dict:
        """Create the coding profile, or update it (updates need confirmation)."""
        self.profile.get_student(student_id)
        if data_source not in ("self_declared", "simulated"):
            raise ProfileValidationError("data_source must be self_declared or simulated.")
        current = self.get_profile(student_id)
        merged = ({k: current[k] for k in ("language", "experience", "platforms", "self_level", "known_topics",
                                           "weekly_practice_hours", "preferred_difficulty", "goal_rating")}
                  if current else {}) | fields
        v = self._validate_profile(merged)
        now = self.profile._now()  # noqa: SLF001
        if current:
            diff = {k: v[k] for k in v if v[k] != current[k]}
            if not diff:
                return current
            if not confirmed:
                raise ConfirmationRequiredError(ChangePreview("update", "cp_profile", student_id,
                                                              {k: current[k] for k in diff}, diff, list(diff)))
        with self.conn:
            self.conn.execute(
                "INSERT INTO cp_profiles (student_id, language, experience, platforms_json, self_level, known_topics_json,"
                " weekly_practice_hours, preferred_difficulty, goal_rating_json, data_source, created_at, updated_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(student_id) DO UPDATE SET language=excluded.language, "
                "experience=excluded.experience, platforms_json=excluded.platforms_json, self_level=excluded.self_level, "
                "known_topics_json=excluded.known_topics_json, weekly_practice_hours=excluded.weekly_practice_hours, "
                "preferred_difficulty=excluded.preferred_difficulty, goal_rating_json=excluded.goal_rating_json, "
                "updated_at=excluded.updated_at",
                (student_id, v["language"], v["experience"], json.dumps(v["platforms"]), v["self_level"],
                 json.dumps(v["known_topics"]), v["weekly_practice_hours"], v["preferred_difficulty"],
                 json.dumps(v["goal_rating"]) if v["goal_rating"] else None, data_source, now, now))
            self.profile._log(student_id, "cp_profile", student_id, "update" if current else "create",  # noqa: SLF001
                              {k: current[k] for k in v if current[k] != v[k]} if current else None, v)
        return self.get_profile(student_id)

    # ------------------------------------------------------------------ ratings
    def add_rating(self, student_id: str, platform: str, rating: int, proof_url: str | None = None,
                   data_source: str = "self_declared") -> dict:
        """Record a platform rating. LearnMate cannot check it, so it is always self-reported."""
        self.profile.get_student(student_id)
        if platform not in PLATFORMS:
            raise ProfileValidationError(f"Platform must be one of: {', '.join(PLATFORMS)}.")
        if not isinstance(rating, int) or not 0 <= rating <= 5000:
            raise ProfileValidationError("Rating must be a whole number from 0 to 5000.")
        if proof_url and not re.match(r"^https://\S+$", proof_url):
            raise ProfileValidationError("Proof link must be an https URL (for example your public profile page).")
        if data_source not in ("self_declared", "simulated"):
            raise ProfileValidationError("data_source must be self_declared or simulated.")
        with self.conn:
            self.conn.execute("INSERT INTO cp_ratings (student_id, platform, rating, verification, proof_url, data_source,"
                              " recorded_at) VALUES (?,?,?,?,?,?,?)",
                              (student_id, platform, rating, "proof_link" if proof_url else "self_reported", proof_url,
                               data_source, self.profile._now()))  # noqa: SLF001
        return self.ratings(student_id)[-1]

    def ratings(self, student_id: str) -> list[dict]:
        return [dict(r) for r in self.conn.execute("SELECT * FROM cp_ratings WHERE student_id = ? ORDER BY id",
                                                   (student_id,)).fetchall()]

    # ------------------------------------------------------------------ participation
    def log_participation(self, student_id: str, *, contest_id: str | None = None, contest_name: str | None = None,
                          platform: str | None = None, contest_date: str | None = None,
                          difficulty: str | None = None, problems_total: int | None = None,
                          problems_solved: int = 0, upsolved: int = 0, topics_struggled: Sequence[str] = (),
                          notes: str | None = None, data_source: str = "self_declared") -> dict:
        """Record a contest you took part in (self-reported)."""
        self.profile.get_student(student_id)
        series = None
        if contest_id:
            c = self.repo.get(contest_id)
            if c is None:
                raise NotFoundError(f"No contest {contest_id}.")
            if timing(c, self.now()) != "ended":
                raise ContestError("You can log a contest only after it has ended.")
            contest_name, platform, series = c.name, c.platform, c.series
            difficulty = difficulty or c.difficulty.value
            contest_date = contest_date or c.start.date().isoformat()
            if c.is_demo:
                data_source = "simulated"   # a DEMO contest did not really happen
        name = _clean(contest_name, 160)
        if not name or not platform:
            raise ProfileValidationError("Give the contest name and platform.")
        if not contest_date or not re.match(r"^\d{4}-\d{2}-\d{2}$", contest_date):
            raise ProfileValidationError("contest_date must look like 2026-11-01.")
        if contest_date > self.profile._today():  # noqa: SLF001
            raise ContestError("That date is in the future; log contests after they happen.")
        if difficulty is not None and difficulty not in {lv.value for lv in Level}:
            raise ProfileValidationError("Unknown difficulty.")
        if problems_total is not None and (problems_total <= 0 or problems_solved + upsolved > problems_total):
            raise ProfileValidationError("Solved plus upsolved cannot exceed the number of problems.")
        if problems_solved < 0 or upsolved < 0:
            raise ProfileValidationError("Counts cannot be negative.")
        bad = [t for t in topics_struggled if t not in self.topics]
        if bad:
            raise ProfileValidationError(f"Unknown topic(s): {', '.join(bad)}.")
        with self.conn:
            cur = self.conn.execute(
                "INSERT INTO cp_participation (student_id, contest_id, contest_name, platform, series, difficulty, "
                "contest_date, problems_total, problems_solved, upsolved, topics_struggled_json, review_notes, reviewed, "
                "data_source, recorded_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (student_id, contest_id, name, platform, series, difficulty, contest_date, problems_total,
                 problems_solved, upsolved, json.dumps(list(topics_struggled)), _clean(notes, 1000),
                 1 if notes else 0, data_source, self.profile._now()))  # noqa: SLF001
            if contest_id:
                self.conn.execute("UPDATE cp_saved SET status = 'participated', updated_at = ? WHERE student_id = ? "
                                  "AND contest_id = ?", (self.profile._now(), student_id, contest_id))  # noqa: SLF001
                if notes:
                    self._complete_reminder(student_id, contest_id, "review")
        return self.participations(student_id)[-1] | {"id": cur.lastrowid}

    def review_participation(self, student_id: str, participation_id: int, *, notes: str,
                             topics_struggled: Sequence[str] = (), upsolved: int | None = None) -> dict:
        """Add the post-contest review."""
        row = self.conn.execute("SELECT * FROM cp_participation WHERE id = ? AND student_id = ?",
                                (participation_id, student_id)).fetchone()
        if row is None:
            raise NotFoundError(f"No contest log {participation_id}.")
        if not notes or not notes.strip():
            raise ProfileValidationError("Write a few lines about what you learnt.")
        bad = [t for t in topics_struggled if t not in self.topics]
        if bad:
            raise ProfileValidationError(f"Unknown topic(s): {', '.join(bad)}.")
        up = row["upsolved"] if upsolved is None else int(upsolved)
        if row["problems_total"] and row["problems_solved"] + up > row["problems_total"]:
            raise ProfileValidationError("Solved plus upsolved cannot exceed the number of problems.")
        topics = list(dict.fromkeys(json.loads(row["topics_struggled_json"]) + list(topics_struggled)))
        with self.conn:
            self.conn.execute("UPDATE cp_participation SET review_notes = ?, topics_struggled_json = ?, upsolved = ?, "
                              "reviewed = 1 WHERE id = ?", (_clean(notes, 1000), json.dumps(topics), up, participation_id))
            if row["contest_id"]:
                self._complete_reminder(student_id, row["contest_id"], "review")
        return next(p for p in self.participations(student_id) if p["id"] == participation_id)

    def participations(self, student_id: str) -> list[dict]:
        out = []
        for r in self.conn.execute("SELECT * FROM cp_participation WHERE student_id = ? ORDER BY contest_date, id",
                                   (student_id,)).fetchall():
            d = dict(r)
            d["topics_struggled"] = json.loads(d.pop("topics_struggled_json"))
            out.append(d)
        return out

    # ================================================================== snapshot, level, matching
    def snapshot(self, student_id: str) -> CodingSnapshot:
        student = self.profile.get_student(student_id)
        prof = self.get_profile(student_id)
        if prof is None:
            raise ContestError("Set up your coding profile first: language, experience, level and practice time.")
        mastery = {d.skill_id: d.status.value for d in self.progress.compute_mastery(student_id)}
        parts = self.participations(student_id)
        level = estimate_level(Level(prof["self_level"]), self.ratings(student_id), parts, mastery)
        evidenced, weak = [], []
        for tp in self.assessment._diagnostic_topics(student_id):  # noqa: SLF001
            cp = self._study_to_cp.get(tp.topic)
            if cp and tp.maximum >= 2 and tp.percentage >= 60:
                evidenced.append(cp)
        report = self.assessment.generate_report(student_id)
        for t in report.weak_topics:
            cp = self._study_to_cp.get(t.topic) or (t.topic if t.topic in self.topics else None)
            if cp:
                weak.append(cp)
        struggled = Counter(t for p in parts for t in p["topics_struggled"])
        weak += [t for t, n in struggled.items() if n >= 2]
        exams = tuple((u.scheduled_date, f"{u.course_code} {u.assessment_type.value.replace('_', '-')}")
                      for u in self.profile.list_upcoming_assessments(student_id))
        return CodingSnapshot(
            student_id=student_id, level=level, language=prof["language"], platforms=tuple(prof["platforms"]),
            known_topics=tuple(prof["known_topics"]), evidenced_topics=tuple(sorted(set(evidenced))),
            weak_topics=tuple(sorted(set(weak))), weekly_practice_hours=prof["weekly_practice_hours"],
            preferred_difficulty=prof["preferred_difficulty"],
            previous_series=tuple(sorted({p["series"] for p in parts if p["series"]})),
            previous_platforms=tuple(sorted({p["platform"] for p in parts})),
            career_goals=tuple(g.career_interest.value for g in self.profile.get_career_interests(student_id)
                               if g.career_interest),
            exam_dates=exams, data_is_simulated=student.data_source.value == "simulated")

    def _names(self):
        return ({k: v["name"] for k, v in self.topics.items()}, {k: v["level"] for k, v in self.topics.items()})

    def matches(self, student_id: str) -> list[Match]:
        names, levels = self._names()
        return rank_contests(self.snapshot(student_id), self.repo.all(), self.now(), names, levels)

    def recommendations(self, student_id: str) -> dict:
        snap = self.snapshot(student_id)
        names, levels = self._names()
        now = self.now()
        ranked = rank_contests(snap, self.repo.all(), now, names, levels)
        ended = sum(1 for c in self.repo.all() if timing(c, now) == "ended")
        return {"level": snap.level.level.value, "level_label": snap.level.level.label,
                "level_explanation": list(snap.level.explanation), "signals": [s.__dict__ | {"level": s.level.value}
                                                                                for s in snap.level.signals],
                "discrepancy": snap.level.discrepancy,
                "categories": {c.value: [match_dict(m, names) for m in ranked if m.category is c] for c in Category},
                "excluded_ended": ended, "banner": self.repo.banner, "scope_note": SCOPE_NOTE,
                "data_is_simulated": snap.data_is_simulated,
                "method": ("Ranked by difficulty fit (adjusted for your preference), topic coverage, time, language, "
                           "platform, past participation, career goal and exam clashes. Ended contests are excluded.")}

    def roadmap(self, student_id: str) -> dict:
        snap = self.snapshot(student_id)
        names, levels = self._names()
        ranked = rank_contests(snap, self.repo.all(), self.now(), names, levels)
        return build_contest_roadmap(snap, ranked, self.topics, self.study, self.participations(student_id),
                                     self.ratings(student_id), self.get_profile(student_id)["goal_rating"])

    # ================================================================== contest lists
    def upcoming(self) -> list[dict]:
        """Contests that have not ended, labelled honestly. Ended ones are never listed here."""
        now = self.now()
        return [contest_dict(c, now) for c in self.repo.all() if timing(c, now) != "ended"]

    def past(self) -> list[dict]:
        now = self.now()
        return [contest_dict(c, now) for c in self.repo.all() if timing(c, now) == "ended"]

    # ------------------------------------------------------------------ saved contests
    def save_contest(self, student_id: str, contest_id: str) -> dict:
        self.profile.get_student(student_id)
        c = self.repo.get(contest_id)
        if c is None:
            raise NotFoundError(f"No contest {contest_id}.")
        if timing(c, self.now()) == "ended":
            raise ContestError("This contest has ended, so it cannot be saved.")
        now = self.profile._now()  # noqa: SLF001
        with self.conn:
            self.conn.execute("INSERT INTO cp_saved (student_id, contest_id, status, saved_at, updated_at) VALUES "
                              "(?,?,'saved',?,?) ON CONFLICT(student_id, contest_id) DO UPDATE SET status='saved', "
                              "updated_at=excluded.updated_at", (student_id, contest_id, now, now))
        self.refresh_reminders(student_id)
        return self._saved_one(student_id, contest_id)

    def set_saved_status(self, student_id: str, contest_id: str, status: str) -> dict:
        if status not in ("saved", "registered", "participated", "dismissed"):
            raise ProfileValidationError("Status must be saved, registered, participated or dismissed.")
        if self._saved_row(student_id, contest_id) is None:
            raise NotFoundError("Save the contest first.")
        with self.conn:
            self.conn.execute("UPDATE cp_saved SET status = ?, updated_at = ? WHERE student_id = ? AND contest_id = ?",
                              (status, self.profile._now(), student_id, contest_id))  # noqa: SLF001
            if status == "registered":
                self._complete_reminder(student_id, contest_id, "registration")
            if status == "dismissed":
                self.conn.execute("UPDATE cp_reminders SET status = 'cancelled' WHERE student_id = ? AND contest_id = ? "
                                  "AND status = 'pending'", (student_id, contest_id))
        self.refresh_reminders(student_id)
        return self._saved_one(student_id, contest_id)

    def unsave(self, student_id: str, contest_id: str) -> None:
        with self.conn:
            self.conn.execute("DELETE FROM cp_saved WHERE student_id = ? AND contest_id = ?", (student_id, contest_id))
            self.conn.execute("UPDATE cp_reminders SET status = 'cancelled' WHERE student_id = ? AND contest_id = ? "
                              "AND status = 'pending'", (student_id, contest_id))

    def _saved_row(self, student_id: str, contest_id: str):
        return self.conn.execute("SELECT * FROM cp_saved WHERE student_id = ? AND contest_id = ?",
                                 (student_id, contest_id)).fetchone()

    def _saved_one(self, student_id: str, contest_id: str) -> dict:
        r = self._saved_row(student_id, contest_id)
        c = self.repo.get(contest_id)
        return {"contest_id": contest_id, "status": r["status"], "saved_at": r["saved_at"],
                **(contest_dict(c, self.now()) if c else {"name": contest_id, "availability": "No longer in the data"})}

    def saved(self, student_id: str) -> list[dict]:
        rows = self.conn.execute("SELECT contest_id FROM cp_saved WHERE student_id = ? ORDER BY saved_at",
                                 (student_id,)).fetchall()
        return [self._saved_one(student_id, r["contest_id"]) for r in rows]

    # ------------------------------------------------------------------ alert preferences and reminders
    def alert_prefs(self, student_id: str) -> dict:
        r = self.conn.execute("SELECT * FROM cp_alert_prefs WHERE student_id = ?", (student_id,)).fetchone()
        if r is None:
            return {"enabled": True, "registration": True, "registration_days_before": 2, "starting": True,
                    "starting_hours_before": 2, "review": True, "review_hours_after": 12}
        return {k: (bool(r[k]) if k in ("enabled", "registration", "starting", "review") else r[k])
                for k in r.keys() if k not in ("student_id", "updated_at")}

    def set_alert_prefs(self, student_id: str, **changes) -> dict:
        self.profile.get_student(student_id)
        prefs = self.alert_prefs(student_id) | changes
        unknown = set(changes) - set(prefs)
        if unknown:
            raise ProfileValidationError(f"Unknown setting(s): {', '.join(sorted(unknown))}.")
        limits = {"registration_days_before": 14, "starting_hours_before": 48, "review_hours_after": 168}
        for k, hi in limits.items():
            if not isinstance(prefs[k], int) or not 0 <= prefs[k] <= hi:
                raise ProfileValidationError(f"{k} must be a whole number from 0 to {hi}.")
        with self.conn:
            self.conn.execute(
                "INSERT INTO cp_alert_prefs (student_id, enabled, registration, registration_days_before, starting, "
                "starting_hours_before, review, review_hours_after, updated_at) VALUES (?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(student_id) DO UPDATE SET enabled=excluded.enabled, registration=excluded.registration, "
                "registration_days_before=excluded.registration_days_before, starting=excluded.starting, "
                "starting_hours_before=excluded.starting_hours_before, review=excluded.review, "
                "review_hours_after=excluded.review_hours_after, updated_at=excluded.updated_at",
                (student_id, int(bool(prefs["enabled"])), int(bool(prefs["registration"])),
                 prefs["registration_days_before"], int(bool(prefs["starting"])), prefs["starting_hours_before"],
                 int(bool(prefs["review"])), prefs["review_hours_after"], self.profile._now()))  # noqa: SLF001
            # changed timings replace pending reminders
            self.conn.execute("DELETE FROM cp_reminders WHERE student_id = ? AND status = 'pending'", (student_id,))
        self.refresh_reminders(student_id)
        return self.alert_prefs(student_id)

    def refresh_reminders(self, student_id: str) -> None:
        """Create in-app reminders for saved contests according to the student's alert settings."""
        prefs = self.alert_prefs(student_id)
        now = self.profile._now()  # noqa: SLF001
        with self.conn:
            for s in self.conn.execute("SELECT * FROM cp_saved WHERE student_id = ? AND status IN "
                                       "('saved','registered','participated')", (student_id,)).fetchall():
                c = self.repo.get(s["contest_id"])
                if c is None:
                    continue
                due = {}
                if prefs["enabled"] and prefs["registration"] and c.registration_url and s["status"] == "saved":
                    due["registration"] = c.start - dt.timedelta(days=prefs["registration_days_before"])
                if prefs["enabled"] and prefs["starting"] and s["status"] in ("saved", "registered"):
                    due["starting"] = c.start - dt.timedelta(hours=prefs["starting_hours_before"])
                if prefs["enabled"] and prefs["review"]:
                    due["review"] = c.end + dt.timedelta(hours=prefs["review_hours_after"])
                for kind, when in due.items():
                    self.conn.execute("INSERT OR IGNORE INTO cp_reminders (student_id, contest_id, kind, due_at, "
                                      "created_at) VALUES (?,?,?,?,?)",
                                      (student_id, c.contest_id, kind, when.astimezone(dt.timezone.utc).isoformat(), now))
                for kind in set(REMINDER_KINDS) - set(due):
                    self.conn.execute("UPDATE cp_reminders SET status = 'cancelled' WHERE student_id = ? AND "
                                      "contest_id = ? AND kind = ? AND status = 'pending'",
                                      (student_id, c.contest_id, kind))

    def _complete_reminder(self, student_id: str, contest_id: str, kind: str) -> None:
        self.conn.execute("UPDATE cp_reminders SET status = 'done' WHERE student_id = ? AND contest_id = ? AND kind = ? "
                          "AND status = 'pending'", (student_id, contest_id, kind))

    def due_reminders(self, student_id: str) -> list[dict]:
        """Pending reminders that are due now, still relevant, with honest wording for demo data."""
        self.refresh_reminders(student_id)
        now = self.now()
        out = []
        for r in self.conn.execute("SELECT * FROM cp_reminders WHERE student_id = ? AND status = 'pending' "
                                   "ORDER BY due_at, id", (student_id,)).fetchall():
            c = self.repo.get(r["contest_id"])
            if c is None or dt.datetime.fromisoformat(r["due_at"]) > now:
                continue
            t = timing(c, now)
            if (r["kind"] == "registration" and t != "upcoming") or (r["kind"] == "starting" and t == "ended"):
                continue   # too late to be useful
            local = _local(c.start, c.timezone)
            demo = " This is a DEMO DATA sample, not a real contest." if c.is_demo else ""
            text = {"registration": f"Register for {c.name} before it starts on {local}.",
                    "starting": f"{c.name} starts on {local}.",
                    "review": f"Review {c.name}: log your result and upsolve one problem."}[r["kind"]] + demo
            out.append({"id": r["id"], "kind": r["kind"], "contest_id": c.contest_id, "text": text, "due_at": r["due_at"]})
        return out

    def dismiss_reminder(self, student_id: str, reminder_id: int) -> None:
        with self.conn:
            self.conn.execute("UPDATE cp_reminders SET status = 'dismissed' WHERE id = ? AND student_id = ?",
                              (reminder_id, student_id))

    def export(self, student_id: str) -> dict:
        return {"profile": self.get_profile(student_id), "ratings": self.ratings(student_id),
                "participation": self.participations(student_id), "saved": self.saved(student_id),
                "alert_prefs": self.alert_prefs(student_id),
                "reminders": [dict(r) for r in self.conn.execute("SELECT * FROM cp_reminders WHERE student_id = ?",
                                                                 (student_id,)).fetchall()]}


def _local(when: dt.datetime, tz: str) -> str:
    try:
        from zoneinfo import ZoneInfo
        return when.astimezone(ZoneInfo(tz)).strftime("%a %d %b %Y, %H:%M ") + tz
    except Exception:  # noqa: BLE001
        return when.isoformat()


def contest_dict(c: Contest, now: dt.datetime) -> dict:
    return {"contest_id": c.contest_id, "name": c.name, "platform": c.platform, "difficulty": c.difficulty.value,
            "difficulty_label": c.difficulty.label, "start": c.start.isoformat(), "end": c.end.isoformat(),
            "start_local": _local(c.start, c.timezone), "start_ist": _local(c.start, "Asia/Kolkata"),
            "timezone": c.timezone, "duration_minutes": c.duration_minutes, "rating_range": c.rating_range,
            "topics": list(c.topics), "eligibility": c.eligibility, "contest_url": c.contest_url,
            "registration_url": c.registration_url, "source": c.source, "last_verified": c.last_verified,
            "data_status": c.data_status.value, "timing": timing(c, now), "availability": availability_label(c, now),
            "format": c.format, "team_size": c.team_size, "languages": list(c.languages), "rated": c.rated,
            "notes": c.notes}


def match_dict(m: Match, names: dict[str, str]) -> dict:
    return {**contest_dict(m.contest, m.contest.start), "availability": m.availability, "category": m.category.value,
            "category_label": m.category.label, "score": m.score, "reasons": list(m.reasons),
            "concerns": list(m.concerns), "missing_topics": [names.get(t, t) for t in m.missing_topics],
            "known_topics": [names.get(t, t) for t in m.known_topics], "difficulty_gap": m.difficulty_gap,
            "components": m.components}
