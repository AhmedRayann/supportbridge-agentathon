"""Public investigative outputs, never private reasoning or trusted assertions."""

from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import Field, model_validator

if __package__ == "agents":
    from sandbox.models import QuoteRequest
    from tools.investigation_models import FrozenModel
else:
    from ..sandbox.models import QuoteRequest
    from ..tools.investigation_models import FrozenModel

Text = Annotated[str, Field(min_length=1, max_length=1500)]
Notes = Annotated[tuple[Text, ...], Field(max_length=6)]
Citations = Annotated[tuple[UUID, ...], Field(max_length=64)]


class Location(FrozenModel):
    evidence_id: UUID
    path: Annotated[str, Field(max_length=200)]
    commit_sha: Annotated[str, Field(pattern=r"^[0-9a-f]{40}$")]
    start_line: Annotated[int, Field(ge=1)]
    end_line: Annotated[int, Field(ge=1)]
    permalink: Annotated[str, Field(max_length=1000)]
    limitation: Text


class Assessment(FrozenModel):
    summary: Text
    evidence_ids: Citations = ()
    hypotheses: Notes = ()
    limitations: Notes = ()


class SupportAssessment(Assessment):
    symptom: Text
    policy_evidence_ids: Citations = ()
    missing_information: Notes = ()


class RepositoryAssessment(Assessment):
    suspected_location: Location | None = None


class ReproductionAssessment(Assessment):
    tested_scope: Notes = ()
    contradictions: Notes = ()
    hypothesis_updates: Notes = ()


class VerificationAssessment(Assessment):
    proposed_behavior: Literal[
        "verified_regression",
        "not_reproduced_in_tested_scope",
        "insufficient_evidence",
        "environment_blocked",
    ]
    tested_scope: Notes = ()
    challenge: Text | None = None
    suspected_location: Location | None = None
    engineering_title: Annotated[str, Field(max_length=200)] = "Checkout investigation"
    next_action: Text
    replay_request: QuoteRequest | None = None


class Action(FrozenModel):
    tool: Annotated[str, Field(min_length=1, max_length=80)]
    # Every approved tool accepts only flat strings/integers. Avoid recursive
    # arbitrary-JSON schemas at provider function-calling boundaries.
    arguments: dict[str, str | int]
    purpose: Annotated[str, Field(min_length=1, max_length=500)]


class Decision(FrozenModel):
    public_update: Annotated[str, Field(min_length=1, max_length=1000)]
    actions: Annotated[tuple[Action, ...], Field(max_length=3)] = ()
    findings: Assessment | None = None

    @model_validator(mode="after")
    def actions_or_findings(self) -> Self:
        if bool(self.actions) == (self.findings is not None):
            raise ValueError("Select tools OR submit findings after inspecting results")
        return self


class SupportDecision(Decision):
    findings: SupportAssessment | None = None


class RepositoryDecision(Decision):
    findings: RepositoryAssessment | None = None


class ReproductionDecision(Decision):
    findings: ReproductionAssessment | None = None


class VerificationDecision(Decision):
    findings: VerificationAssessment | None = None
