"""Loading and validating Module 10's guidance data.

Files (all LearnMate guidance, not IIT Patna requirements):
- career_domains.json    domains, soft skills per domain, projects, activities, courses, resources
- career_skill_map.json  technical and business skill requirements (shared with the Skill Gap Analyzer)
- soft_skills.json       soft-skill rubric, objectives, practice tasks, challenges, resources
- resume_formats.json    career-specific resume layouts
- skill_keywords.json    keyword -> skill map for job-description matching
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from learnmate.knowledge_base import KnowledgeBase
from learnmate.knowledge_base.repository import DEFAULT_DATA_DIR
from learnmate.skill_gap.career_map import CareerSkillMap

CATEGORY_ORDER = ("technology", "management", "academic_other")
BUSINESS_CATEGORIES = {"professional", "cross_cutting"}   # problem solving is cross-cutting
EXAM_CATEGORIES = {"exam"}


class CareerDataError(ValueError):
    """Module 10 data files are missing or inconsistent."""


def _load(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise CareerDataError(f"Missing data file: {path}") from None
    except json.JSONDecodeError as exc:
        raise CareerDataError(f"{path.name} is not valid JSON: {exc}") from None


@dataclass
class CareerData:
    domains: dict[str, dict]
    domain_meta: dict
    resources: dict[str, dict]
    soft_skills: dict[str, dict]
    soft_meta: dict
    formats: dict[str, dict]
    format_meta: dict
    keywords: dict[str, list[str]]
    soft_keywords: dict[str, list[str]]
    career_map: CareerSkillMap
    kb: KnowledgeBase

    @classmethod
    def load(cls, kb: KnowledgeBase | None = None, career_map: CareerSkillMap | None = None,
             data_dir: str | Path | None = None) -> CareerData:
        base = Path(data_dir) if data_dir else DEFAULT_DATA_DIR
        kb = kb or KnowledgeBase.from_dir(base)
        cmap = career_map or CareerSkillMap.from_file(base / "career_skill_map.json", [s.id for s in kb.get_skills()])
        dom = _load(base / "career_domains.json")
        soft = _load(base / "soft_skills.json")
        fmt = _load(base / "resume_formats.json")
        kw = _load(base / "skill_keywords.json")
        lr = _load(base / "learning_resources.json")
        resources = {r["id"]: r for r in lr.get("resources", [])}
        for r in dom.get("extra_resources", []):
            resources[r["id"]] = r
        data = cls(
            domains={d["id"]: d for d in dom.get("domains", [])}, domain_meta=dom.get("_meta", {}),
            resources=resources, soft_skills={s["id"]: s for s in soft.get("skills", [])}, soft_meta=soft.get("_meta", {}),
            formats={f["id"]: f for f in fmt.get("formats", [])}, format_meta=fmt.get("_meta", {}),
            keywords=kw.get("keywords", {}), soft_keywords=kw.get("soft_keywords", {}), career_map=cmap, kb=kb,
        )
        problems = data.validate()
        if problems:
            raise CareerDataError("Invalid career data: " + "; ".join(problems))
        return data

    def validate(self) -> list[str]:
        p: list[str] = []
        skills = {s.id for s in self.kb.get_skills()}
        courses = {c.code for c in self.kb.get_all_courses()}
        if not self.domain_meta.get("disclaimer"):
            p.append("career_domains.json needs a disclaimer")
        for did, d in self.domains.items():
            if d.get("category") not in CATEGORY_ORDER:
                p.append(f"{did}: unknown category {d.get('category')!r}")
            if self.career_map.get(did) is None:
                p.append(f"{did}: no entry in career_skill_map.json")
            for s in d.get("soft_skills", []):
                if s["id"] not in self.soft_skills:
                    p.append(f"{did}: unknown soft skill {s['id']}")
            for pr in d.get("projects", []):
                for sk in pr.get("skills", []):
                    if sk not in skills:
                        p.append(f"{did}/{pr['id']}: unknown skill {sk}")
            for c in d.get("iitp_courses", []):
                if c not in courses:
                    p.append(f"{did}: course {c} is not in the verified Knowledge Base")
            for r in d.get("open_resources", []):
                if r not in self.resources:
                    p.append(f"{did}: unknown resource {r}")
            if d.get("resume_format") not in self.formats:
                p.append(f"{did}: unknown resume format {d.get('resume_format')}")
            if d.get("qualifications", {}).get("mandatory"):
                for q in d["qualifications"]["mandatory"]:
                    if not q.get("source_url"):
                        p.append(f"{did}: mandatory qualification without an official source")
        for sk in self.keywords:
            if sk not in skills:
                p.append(f"skill_keywords: unknown skill {sk}")
        for sk in self.soft_keywords:
            if sk not in self.soft_skills:
                p.append(f"skill_keywords: unknown soft skill {sk}")
        for sid, s in self.soft_skills.items():
            if len(s.get("rubric", [])) != 4:
                p.append(f"soft skill {sid}: rubric needs 4 levels")
            if not s.get("tasks"):
                p.append(f"soft skill {sid}: no practice tasks")
        return p

    # ------------------------------------------------------------------ helpers
    def skill_name(self, skill_id: str) -> str:
        s = self.kb.get_skill(skill_id)
        return s.name if s else skill_id.replace("_", " ")

    def skill_group(self, skill_id: str) -> str:
        """technical / business / exam, from the taxonomy category."""
        s = self.kb.get_skill(skill_id)
        cat = s.category if s else ""
        if cat in BUSINESS_CATEGORIES:
            return "business"
        if cat in EXAM_CATEGORIES:
            return "exam"
        return "technical"

    def resolve_domain(self, raw: str) -> str | None:
        needle = str(raw).strip().lower().replace("-", "_").replace(" ", "_")
        if needle in self.domains:
            return needle
        for did, d in self.domains.items():
            if d["label"].lower().replace(" ", "_") == needle or d["label"].lower() == str(raw).strip().lower():
                return did
        aliases = {"ml": "ai_ml", "ai": "ai_ml", "swe": "software_engineering", "sde": "software_engineering",
                   "pm": "product_management", "ds": "data_science", "security": "cybersecurity",
                   "upsc": "government_examinations", "gate": "government_examinations", "mba": "consulting",
                   "entrepreneurship": "business_entrepreneurship", "startup": "business_entrepreneurship",
                   "management_consulting": "consulting", "research": "research_higher_studies",
                   "higher_studies": "research_higher_studies", "ux": "design", "policy": "public_policy",
                   "cloud": "cloud_computing", "web": "web_development", "android": "app_development",
                   "embedded": "embedded_systems", "analytics": "business_analytics"}
        return aliases.get(needle)

    def resource(self, rid: str) -> dict | None:
        return self.resources.get(rid)
