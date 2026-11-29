"""Small graph state; PostgreSQL remains the only durable authority."""

from typing import TypedDict


class GraphState(TypedDict):
    completed: tuple[str, ...]
    requested_stage: str | None
    stage: str
    public_update: str


def next_stage(completed, requested=None):
    if requested in ("support", "repository"):
        return requested if requested not in completed else "done"
    for stage in ("support", "repository", "reproduction", "verification"):
        if stage not in completed:
            return stage
    # The existence of a completed initial verification without a terminal result
    # means it explicitly requested the single follow-up.
    for stage in ("follow_up", "verification_recheck"):
        if stage not in completed:
            return stage
    return "done"
