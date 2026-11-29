"""Native Reproduction wire types; the original internal assessment is unchanged."""

from .contracts import ReproductionAssessment, Text
from .react_schemas import EvidenceId, EvidenceIds, Notes

if __package__ == "agents":
    from sandbox.models import QuoteRequest
    from tools.investigation_models import FrozenModel
else:
    from ..sandbox.models import QuoteRequest
    from ..tools.investigation_models import FrozenModel


class EvidenceArguments(FrozenModel):
    evidence_id: EvidenceId


ARGUMENTS = {
    "run_checkout_quote": QuoteRequest,
    "read_evidence": EvidenceArguments,
}


class ReproductionFindings(FrozenModel):
    summary: Text
    evidence_ids: EvidenceIds
    hypotheses: Notes
    limitations: Notes
    tested_scope: Notes
    contradictions: Notes
    hypothesis_updates: Notes

    def internal(self) -> ReproductionAssessment:
        return ReproductionAssessment.model_validate_json(self.model_dump_json())
