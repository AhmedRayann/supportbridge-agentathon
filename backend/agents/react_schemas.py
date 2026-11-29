"""Fixed-property native schemas; original internal findings remain authoritative."""

from typing import Annotated

from pydantic import Field

from .contracts import SupportAssessment, Text

if __package__ == "agents":
    from evidence.models import (
        DocumentId,
        FrozenModel,
        OrderId,
        ResultLimit,
        SearchQuery,
        TicketId,
    )
else:
    from ..evidence.models import (
        DocumentId,
        FrozenModel,
        OrderId,
        ResultLimit,
        SearchQuery,
        TicketId,
    )


class SearchArguments(FrozenModel):
    query: SearchQuery
    limit: ResultLimit = 5


class TicketArguments(FrozenModel):
    ticket_id: TicketId


class PolicyArguments(FrozenModel):
    document_id: DocumentId


class PaymentArguments(FrozenModel):
    order_id: OrderId


ARGUMENTS = {
    "search_support_tickets": SearchArguments,
    "get_support_ticket": TicketArguments,
    "search_policy_documents": SearchArguments,
    "get_policy_document": PolicyArguments,
    "get_order_payment_events": PaymentArguments,
}

EvidenceId = Annotated[
    str,
    Field(pattern=r"^[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}$"),
]
EvidenceIds = Annotated[list[EvidenceId], Field(max_length=64)]
Notes = Annotated[list[Text], Field(max_length=6)]


class SupportFindings(FrozenModel):
    """Submit public findings after inspecting observations, or state missing facts."""

    summary: Text
    symptom: Text
    evidence_ids: EvidenceIds = Field(
        description="Evidence UUIDs supporting the findings: seen support_ticket, "
        "payment_event, policy_section or tool_result records. Policy sections may "
        "also be cited here. Use immutable evidence UUIDs, not source identifiers."
    )
    policy_evidence_ids: EvidenceIds = Field(
        description="Only evidence UUIDs with returned category policy_section. "
        "Do not include ticket, payment or enclosing tool_result UUIDs, even when "
        "the tool result contains policies. Use section evidence UUIDs, not document "
        "or section source identifiers. Leave empty when citing no policy sections."
    )
    hypotheses: Notes
    limitations: Notes
    missing_information: Notes

    def internal(self) -> SupportAssessment:
        # Strict JSON validation permits UUID strings/arrays, without coercing money,
        # booleans or other types. No schema or citation validation is weakened.
        return SupportAssessment.model_validate_json(self.model_dump_json())
