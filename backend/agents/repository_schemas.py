"""Repository wire contract; strict JSON conversion preserves internal meaning."""

from typing import Annotated

from pydantic import Field, model_validator

from .contracts import RepositoryAssessment, Text
from .react_schemas import EvidenceId, EvidenceIds, Notes

if __package__ == "agents":
    from tools._config import approved_path, github_settings
    from tools.github_read import HistoryLimit, SourcePath
    from tools.investigation_models import FrozenModel, ReleaseId
else:
    from ..tools._config import approved_path, github_settings
    from ..tools.github_read import HistoryLimit, SourcePath
    from ..tools.investigation_models import FrozenModel, ReleaseId


class ReleaseArguments(FrozenModel):
    pass


class SourceArguments(FrozenModel):
    release: ReleaseId
    path: SourcePath

    @model_validator(mode="after")
    def approved_source(self):
        # Reuse the authoritative allowlist during full-batch admission as well
        # as inside the real tool. No model-selected path can bypass either layer.
        approved_path(github_settings(), self.release, self.path)
        return self


class HistoryArguments(SourceArguments):
    limit: HistoryLimit = 5


class ComparisonArguments(FrozenModel):
    from_release: ReleaseId
    to_release: ReleaseId


ARGUMENTS = {
    "list_checkout_releases": ReleaseArguments,
    "get_checkout_source": SourceArguments,
    "get_checkout_history": HistoryArguments,
    "compare_checkout_sources": ComparisonArguments,
}


class RepositoryLocation(FrozenModel):
    evidence_id: EvidenceId = Field(
        description="Owned, inspected github_source evidence UUID; "
        "never a source label or comparison envelope."
    )
    path: Annotated[str, Field(min_length=1, max_length=200)]
    commit_sha: Annotated[str, Field(pattern=r"^[0-9a-f]{40}$")]
    start_line: Annotated[int, Field(ge=1)]
    end_line: Annotated[int, Field(ge=1)]
    permalink: Annotated[str, Field(max_length=1000)]
    limitation: Text = Field(
        description="Explain the uncertainty; a source change is suspected, "
        "not proven causation."
    )

    @model_validator(mode="after")
    def ordered_span(self):
        if self.end_line < self.start_line:
            raise ValueError("Source span is reversed")
        return self


class RepositoryFindings(FrozenModel):
    summary: Text
    evidence_ids: EvidenceIds = Field(
        description="Cite seen immutable evidence UUIDs, never release names "
        "or commit SHAs as evidence IDs."
    )
    hypotheses: Notes
    limitations: Notes
    suspected_location: RepositoryLocation | None = Field(
        description="An exact source path, full SHA, inclusive line span and "
        "pinned URL from inspected source evidence. Its release is established "
        "by that source record. Use null if no defensible location exists and "
        "explain the uncertainty in limitations."
    )

    @model_validator(mode="after")
    def unknown_has_reason(self):
        if self.suspected_location is None and not self.limitations:
            raise ValueError("Unknown source location requires an explicit limitation")
        return self

    def internal(self) -> RepositoryAssessment:
        return RepositoryAssessment.model_validate_json(self.model_dump_json())
