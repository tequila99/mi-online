from pydantic import Field

from mockint.domain.common import StrictModel
from mockint.domain.session import TechLevel


class CVProject(StrictModel):
    name: str
    description: str = ""
    technologies: list[str] = Field(default_factory=list)


class CVProfile(StrictModel):
    """Structured candidate profile; extracted by the LLM, editable by hand (plan S3)."""

    grade: TechLevel | None = Field(default=None, description="Seniority inferred from the CV")
    stack: list[str] = Field(default_factory=list, description="Main technologies")
    years_experience: float | None = Field(default=None, ge=0, le=60)
    projects: list[CVProject] = Field(default_factory=list)
    summary: str = Field(default="", description="Two or three sentences about the candidate")
