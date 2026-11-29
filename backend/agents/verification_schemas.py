"""Verifier native wire fields; original internal assessment remains authoritative."""

from typing import Annotated, Literal

from pydantic import Field

from .contracts import Text, VerificationAssessment
from .react_schemas import EvidenceIds, Notes, PolicyArguments
from .repository_schemas import RepositoryLocation
from .reproduction_schemas import EvidenceArguments

if __package__ == "agents":
    from sandbox.models import QuoteRequest
    from tools.investigation_models import FrozenModel
else:
    from ..sandbox.models import QuoteRequest
    from ..tools.investigation_models import FrozenModel

ARGUMENTS = {
    "run_checkout_quote": QuoteRequest,
    "read_evidence": EvidenceArguments,
    "get_policy_document": PolicyArguments,
}


class VerificationFindings(FrozenModel):
    summary: Text
    evidence_ids: EvidenceIds = Field(
        description="Seen original evidence UUIDs, including the applicable policy "
        "section UUIDs that support a proposed conclusion. Never source labels."
    )
    hypotheses: Notes
    limitations: Notes
    proposed_behavior: Literal[
        "verified_regression",
        "not_reproduced_in_tested_scope",
        "insufficient_evidence",
        "environment_blocked",
    ]
    tested_scope: Notes
    challenge: Text | None = Field(
        description="One targeted Reproduction follow-up request, or null. "
        "Available only during initial verification, never on recheck."
    )
    suspected_location: RepositoryLocation | None = Field(
        description="A defensible inspected source UUID, path, SHA, span and pinned "
        "URL, with explicit uncertainty; otherwise null. Not proof of causation."
    )
    engineering_title: Annotated[str, Field(max_length=200)] = "Checkout investigation"
    next_action: Text
    replay_request: QuoteRequest | None = Field(
        description="Independently select the final fresh HTTP replay inputs. "
        "Preliminary quote tools cannot replace this host replay. Use null when "
        "challenging or abstaining without a supported conclusion."
    )

    def internal(self) -> VerificationAssessment:
        return VerificationAssessment.model_validate_json(self.model_dump_json())
