"""Career Domain Explorer and Career Skill Mapping (deterministic, guidance only)."""

from __future__ import annotations

from collections.abc import Sequence

from .data import CATEGORY_ORDER, CareerData

LEVEL_ORDER = {"foundation": 1, "intermediate": 2, "advanced": 3}
RELEVANCE_ORDER = {"core": 3, "important": 2, "useful": 1}


class CareerExplorer:
    def __init__(self, data: CareerData) -> None:
        self.data = data

    # ------------------------------------------------------------------ browse
    def categories(self) -> list[dict]:
        labels = self.data.domain_meta.get("categories", {})
        return [{"id": c, "label": labels.get(c, c),
                 "domains": [self.summary(d) for d in self.data.domains.values() if d["category"] == c]}
                for c in CATEGORY_ORDER]

    def summary(self, d: dict) -> dict:
        goal = self.data.career_map.get(d["id"])
        return {"id": d["id"], "label": d["label"], "category": d["category"], "summary": d["summary"],
                "entry_roles": list(d.get("entry_roles", [])), "defined": bool(goal and goal.status == "defined")}

    def _domain(self, domain_id: str) -> dict:
        did = self.data.resolve_domain(domain_id)
        if did is None:
            raise ValueError(f"Unknown career domain '{domain_id}'. Known: {', '.join(self.data.domains)}.")
        return self.data.domains[did]

    # ------------------------------------------------------------------ skill mapping
    def profile(self, domain_id: str) -> dict:
        """Everything LearnMate recommends for one domain, grouped as the brief asks."""
        d = self._domain(domain_id)
        goal = self.data.career_map.get(d["id"])
        levels = self.data.career_map.levels
        groups: dict[str, list[dict]] = {"technical": [], "business": [], "exam": []}
        for s in (goal.skills if goal else ()):
            groups[self.data.skill_group(s.skill_id)].append({
                "skill_id": s.skill_id, "name": self.data.skill_name(s.skill_id), "level": s.level,
                "target_score": levels.get(s.level), "relevance": s.relevance, "why": s.why, "kind": "recommended"})
        for g in groups.values():
            g.sort(key=lambda x: (-RELEVANCE_ORDER.get(x["relevance"], 0), -LEVEL_ORDER.get(x["level"], 0), x["skill_id"]))
        listed = {s.skill_id for s in (goal.skills if goal else ())}
        soft = [{"id": s["id"], "name": self.data.soft_skills[s["id"]]["name"], "why": s["why"], "kind": "recommended"}
                for s in d.get("soft_skills", []) if s["id"] not in listed]   # no double listing (e.g. problem solving)
        courses = []
        for code in d.get("iitp_courses", []):
            c = self.data.kb.get_course_by_code(code)
            if c:
                courses.append({"code": c.code, "name": c.title, "semester": c.semester, "credits": c.credits,
                                "verification": c.provenance.verification_status.value,
                                "source_url": c.provenance.source_url,
                                "relevance_note": "Course details are from the verified Knowledge Base; its relevance "
                                                  "to this career is LearnMate's judgement."})
        resources = []
        for rid in d.get("open_resources", []):
            r = self.data.resource(rid)
            if r:
                resources.append({"id": rid, "title": r["title"], "provider": r.get("provider"), "url": r.get("url"),
                                  "verification": r.get("verification", "known_open_resource")})
        q = d.get("qualifications", {})
        return {
            **self.summary(d),
            "technical_skills": groups["technical"], "business_skills": groups["business"],
            "exam_skills": groups["exam"], "soft_skills": soft,
            "projects": list(d.get("projects", [])), "activities": list(d.get("activities", [])),
            "experience": list(d.get("experience", [])), "iitp_courses": courses,
            "electives_note": ("No IIT Patna electives are in LearnMate's verified Knowledge Base yet, so none are "
                               "recommended. Check the official curriculum for electives."),
            "open_resources": resources,
            "mandatory_qualifications": list(q.get("mandatory", [])),
            "qualifications_note": q.get("note", ""),
            "resume_format": d.get("resume_format"),
            "disclaimer": self.data.domain_meta.get("disclaimer", ""),
            "skill_map_status": goal.status if goal else "not_defined",
        }

    def compare(self, domain_ids: Sequence[str]) -> dict:
        """Side-by-side requirements for several domains: shared and distinct skills."""
        ids: list[str] = []
        for raw in domain_ids:
            did = self._domain(raw)["id"]
            if did not in ids:
                ids.append(did)
        if len(ids) < 2:
            raise ValueError("Pick at least two different domains to compare.")
        profiles = {i: self.profile(i) for i in ids}
        rows: dict[str, dict] = {}
        for i, p in profiles.items():
            for group in ("technical_skills", "business_skills", "exam_skills"):
                for s in p[group]:
                    row = rows.setdefault(s["skill_id"], {"skill_id": s["skill_id"], "name": s["name"],
                                                          "group": group.replace("_skills", ""), "domains": {}})
                    row["domains"][i] = {"level": s["level"], "relevance": s["relevance"]}
            for s in p["soft_skills"]:
                row = rows.setdefault("soft:" + s["id"], {"skill_id": s["id"], "name": s["name"], "group": "soft",
                                                          "domains": {}})
                row["domains"][i] = {"level": None, "relevance": "recommended"}
        group_order = {"technical": 0, "business": 1, "exam": 2, "soft": 3}
        ordered = sorted(rows.values(), key=lambda r: (group_order[r["group"]], -len(r["domains"]), r["name"]))
        shared = [r["name"] for r in ordered if len(r["domains"]) == len(ids)]
        return {
            "domains": [{"id": i, "label": profiles[i]["label"], "category": profiles[i]["category"],
                         "projects": len(profiles[i]["projects"]), "entry_roles": profiles[i]["entry_roles"]}
                    for i in ids],
            "rows": ordered, "shared_skills": shared,
            "distinct": {i: [r["name"] for r in ordered if list(r["domains"]) == [i]] for i in ids},
            "note": ("Shared skills move you towards every selected direction at once, so they are good to learn "
                     "first. All entries are recommendations, not mandatory qualifications."),
        }
