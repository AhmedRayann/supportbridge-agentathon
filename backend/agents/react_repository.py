"""Independent Repository native definitions, without lifecycle or fixed actions."""

from .react_runtime import NativeSpec
from .repository_schemas import ARGUMENTS, RepositoryFindings
from .roles import COMMON, role_for

TOOL_DESCRIPTIONS = {
    "list_checkout_releases": (
        "Discover approved release identities and available source paths from "
        "packaged metadata. This alone is not a live GitHub source verification."
    ),
    "get_checkout_source": (
        "Read an approved source path for a selected release at its pinned commit. "
        "Returns exact source content, provenance and source evidence UUIDs. "
        "Line numbers start at one; form line links from the pinned base URL."
    ),
    "get_checkout_history": (
        "Read bounded history for an approved release/path. Only approved commit "
        "identities, dates and source links are exposed; "
        "no unscoped history or messages."
    ),
    "compare_checkout_sources": (
        "Compare releases using genuine pinned GitHub source snapshots. Returns "
        "the exact unified diff and source identities. Full source text can be "
        "inspected with get_checkout_source. A snapshot comparison, not a Git patch."
    ),
}


def repository_spec():
    return NativeSpec("repository", RepositoryFindings, ARGUMENTS, TOOL_DESCRIPTIONS)


def repository_instructions():
    return (
        COMMON
        + role_for("repository")[2]
        + "\nChoose native lookups independently. Inspect observations before "
        "submitting RepositoryFindings alone. Source views retain complete text and "
        "comparison views retain the complete diff; repeated line URLs and duplicate "
        "source bodies may be represented by their pinned identities. Cite source "
        "evidence UUIDs for locations, not a containing result or comparison UUID. "
        "Report a suspected location only when its source, SHA, lines and pinned URL "
        "are defensible. Otherwise use null and explain the missing evidence. "
        "A source hypothesis does not verify runtime behavior or causation."
    )
