"""Career, Soft Skills and Resume Intelligence (Module 10).

A modular extension of the Personalisation track. Skills and projects are LearnMate guidance,
not mandatory qualifications; nothing here guarantees placement or selection.
"""

from .data import CareerData, CareerDataError
from .explorer import CareerExplorer
from .resume import SECTIONS, ResumeError, ResumeService, render_markdown
from .roadmap import CareerInputs, build_career_roadmap
from .service import GUARANTEE_NOTE, CareerError, CareerService
from .softskills import EVIDENCE_LABEL, SoftSkillService

__all__ = ["EVIDENCE_LABEL", "GUARANTEE_NOTE", "SECTIONS", "CareerData", "CareerDataError", "CareerError",
           "CareerExplorer", "CareerInputs", "CareerService", "ResumeError", "ResumeService", "SoftSkillService",
           "build_career_roadmap", "render_markdown"]
