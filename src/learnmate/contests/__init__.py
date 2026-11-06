"""Competitive Programming Contest and Opportunity Engine (Module 11).

Contest data in the mini-PS is DEMO DATA from data/opportunities.json. No scraping and no live
network calls; a future authorised provider plugs in through ContestProvider.
"""

from .matching import RATING_BANDS, estimate_level, match_contest, rank_contests, rating_level
from .models import Category, CodingSnapshot, Contest, DataStatus, Level, LevelEstimate, Match
from .providers import (
    ContestDataError,
    ContestProvider,
    ContestRepository,
    LocalSeedProvider,
    ProviderNotAllowed,
    availability_label,
    presentable_as_live,
    timing,
)
from .roadmap import build_contest_roadmap
from .service import LANGUAGES, PLATFORMS, SCOPE_NOTE, ContestError, ContestService

__all__ = ["LANGUAGES", "PLATFORMS", "RATING_BANDS", "SCOPE_NOTE", "Category", "CodingSnapshot", "Contest",
           "ContestDataError", "ContestError", "ContestProvider", "ContestRepository", "ContestService", "DataStatus",
           "Level", "LevelEstimate", "LocalSeedProvider", "Match", "ProviderNotAllowed", "availability_label",
           "build_contest_roadmap", "estimate_level", "match_contest", "presentable_as_live", "rank_contests",
           "rating_level", "timing"]
