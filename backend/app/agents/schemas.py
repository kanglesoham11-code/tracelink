"""Pydantic contracts for every AI output.

Each model is strict: extra fields are rejected and every property is required,
so the JSON Schema sent to Groq can use ``strict: true`` and no agent can smuggle
an unexpected field into the workflow. Nothing is persisted until it has been
validated here.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


# --------------------------------------------------------------------------- triage


class TriageOutput(StrictModel):
    exception_id: str
    triage_summary: str
    business_impact: str
    urgency: Literal["low", "medium", "high", "critical"]
    suspect_product_risk: Literal["none", "possible", "likely"]
    needs_immediate_review: bool
    recommended_next_agent: Literal["investigator"]
    reason_codes: list[str] = Field(max_length=5)


# --------------------------------------------------------------------------- investigator


class Fact(StrictModel):
    fact: str
    evidence_event_ids: list[str] = Field(max_length=6)
    confidence: float = Field(ge=0.0, le=1.0)


class RootCauseCandidate(StrictModel):
    root_cause: str
    supporting_evidence_ids: list[str] = Field(max_length=6)
    likelihood: float = Field(ge=0.0, le=1.0)


class InvestigatorOutput(StrictModel):
    exception_id: str
    investigation_summary: str
    facts_found: list[Fact] = Field(max_length=4)
    missing_information: list[str] = Field(max_length=5)
    likely_root_causes: list[RootCauseCandidate] = Field(max_length=2)
    tenant_visible_evidence_ids: list[str] = Field(max_length=8)


# --------------------------------------------------------------------------- planner

ProposedAction = Literal[
    "REQUEST_CORRECTED_DATA",
    "REQUEST_CORRECTED_AGGREGATION",
    "QUARANTINE_AND_INVESTIGATE",
    "WAIT_FOR_DELAYED_DATA",
    "ESCALATE_SUSPECT_PRODUCT",
    "RECONCILE_QUANTITY",
    "REQUEST_DESTINATION_CORRECTION",
    "NO_ACTION_NEEDS_HUMAN_REVIEW",
]


class ConfidenceBreakdown(StrictModel):
    evidence_strength: float = Field(ge=0.0, le=1.0)
    rule_match_strength: float = Field(ge=0.0, le=1.0)
    custody_chain_completeness: float = Field(ge=0.0, le=1.0)
    partner_history_support: float = Field(ge=0.0, le=1.0)
    ambiguity_penalty: float = Field(ge=0.0, le=1.0)


class PlannerOutput(StrictModel):
    exception_id: str
    root_cause: str
    confidence: float = Field(ge=0.0, le=1.0)
    confidence_breakdown: ConfidenceBreakdown
    proposed_action: ProposedAction
    why_this_action: str
    draft_partner_message: str
    evidence_event_ids: list[str] = Field(max_length=8)
    requires_human_approval: Literal[True]
    regulatory_risk: Literal["low", "medium", "high", "critical"]
    operational_impact: str


# --------------------------------------------------------------------------- critic


class UnsupportedClaim(StrictModel):
    claim: str
    reason: str


class CriticOutput(StrictModel):
    exception_id: str
    critic_verdict: Literal["pass", "revise", "block"]
    main_concerns: list[str]
    unsupported_claims: list[UnsupportedClaim]
    missing_evidence: list[str]
    safer_recommendation: str
    should_human_review_immediately: bool


# --------------------------------------------------------------------------- what-if


class WhatIfOutput(StrictModel):
    selected_action: str
    expected_benefit: str
    operational_risk: str
    compliance_risk: str
    recommended_or_not: bool
    reason: str


# --------------------------------------------------------------------------- query


class QueryFilters(StrictModel):
    exception_types: list[str]
    partner_name: str
    date_range_days: int = Field(ge=1, le=365)
    status: Literal["any", "open", "awaiting_approval", "needs_human", "resolved", "closed"]


class QueryOutput(StrictModel):
    query_type: Literal["exception_search"]
    filters: QueryFilters
    explanation: str


# --------------------------------------------------------------------------- helper


class SchemaRejected(ValueError):
    pass


def validate(model: type[StrictModel], data: dict) -> StrictModel:
    try:
        return model.model_validate(data)
    except ValidationError as exc:
        raise SchemaRejected(str(exc).splitlines()[0]) from exc


def json_schema(model: type[StrictModel], name: str) -> dict:
    """JSON Schema with every object closed, as required by strict mode."""
    schema = model.model_json_schema()

    def close(node: object) -> None:
        if isinstance(node, dict):
            if node.get("type") == "object" and "additionalProperties" not in node:
                node["additionalProperties"] = False
            for value in node.values():
                close(value)
        elif isinstance(node, list):
            for value in node:
                close(value)

    close(schema)
    return {"name": name, "schema": schema}
