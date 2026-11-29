"""Agent views only; original observations and hashes remain in the ledger."""


def source_view(source, *, content=True):
    omitted = {"lines"} if content else {"lines", "content"}
    view = {key: value for key, value in source.items() if key not in omitted}
    view["line_count"] = len(source.get("lines", ()))
    view["representation"] = (
        "Complete original content; repeated per-line URLs omitted. Lines start at one."
        if content
        else "Pinned identity; inspect complete content with get_checkout_source."
    )
    return view


def repository_payload(category, payload):
    if category == "github_source":
        return source_view(payload)
    if category == "github_comparison" or "sources" in payload:
        return {
            **payload,
            "sources": [
                source_view(s, content=False) for s in payload.get("sources", ())
            ],
        }
    if payload.get("source") is not None:
        return {**payload, "source": source_view(payload["source"])}
    return payload
