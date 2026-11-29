"""Typed outputs of each agent. LLM outputs are validated against these;
a validation error counts as a failed attempt and triggers a retry with
the error message, then the fallback."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

ChangeType = Literal["design", "material", "supplier", "process", "location", "software", "documentation"]
RiskCategory = Literal["safety", "emc", "thermal", "mechanical", "material_compliance", "supply", "software",
                       "homologation", "cost"]
Decision = Literal["approve", "approve_with_conditions", "reject", "needs_more_info"]


class Requirement(BaseModel):
    text: str
    kind: Literal["goal", "constraint", "assumption"] = "goal"


class ChangeRequest(BaseModel):
    summary: str
    parts: list[str] = Field(default_factory=list, description="part numbers like KD-1234")
    change_types: list[ChangeType]
    cost_eur: float | None = Field(None, description="one-off cost impact in EUR; 0 if 'no cost'; null if not given")
    requirements: list[Requirement] = Field(default_factory=list)
    missing_info: list[str] = Field(default_factory=list)


class Evidence(BaseModel):
    id: str = Field(description="guideline section id, doc#Heading")
    heading: str = ""
    text: str = ""
    why: str = ""


class Research(BaseModel):
    evidence: list[Evidence]
    part_records: list[dict] = Field(default_factory=list)
    notes: str = ""


class Risk(BaseModel):
    category: RiskCategory
    severity: Literal["low", "medium", "high"]
    rationale: str
    sources: list[str] = Field(default_factory=list)


class RiskAssessment(BaseModel):
    change_class: Literal["A", "B", "C"]
    risks: list[Risk]
    needs_human_review: bool
    review_reasons: list[str] = Field(default_factory=list)


class Task(BaseModel):
    type: str
    description: str = ""
    owner: str = ""
    weeks: float = 1
    after: list[str] = Field(default_factory=list)
    source: str = ""


class Plan(BaseModel):
    tasks: list[Task]
    total_weeks: float = 0
    critical_path: list[str] = Field(default_factory=list)


class Report(BaseModel):
    decision: Decision
    approvals: list[str]
    conditions: list[str] = Field(default_factory=list)
    markdown: str
