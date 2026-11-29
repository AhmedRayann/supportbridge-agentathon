"""Support native declarations and instructions; no lifecycle or routing."""

from .react_runtime import NativeSpec
from .react_schemas import ARGUMENTS, SupportFindings
from .roles import COMMON, role_for
from .support_instructions import SUPPORT_REFINEMENT, TOOL_DESCRIPTIONS


def support_spec():
    return NativeSpec("support", SupportFindings, ARGUMENTS, TOOL_DESCRIPTIONS)


def support_instructions():
    return (
        COMMON
        + role_for("support")[2]
        + SUPPORT_REFINEMENT
        + "\nUse the five native support tools to inspect evidence. "
        "After observing results, finish with SupportFindings. Copy citation UUIDs "
        "from evidence[].evidence_id in tool results or the initial evidence context; "
        "source_id, execution_id and business record IDs are not citation IDs. "
        "Submit findings "
        "alone, never alongside a lookup. Do not claim a verified regression; "
        "your support assessment is a handoff for other specialists."
    )
