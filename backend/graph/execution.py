"""Shared execution helpers; callers retain lifecycle and lease ownership."""

import asyncio
import inspect
import json
from contextlib import asynccontextmanager, suppress
from typing import get_type_hints

from pydantic import ConfigDict, create_model


def argument_model(name, function):
    hints = get_type_hints(function, include_extras=True)
    return create_model(
        name + "Arguments",
        __config__=ConfigDict(strict=True, extra="forbid"),
        **{
            p.name: (hints[p.name], ... if p.default is p.empty else p.default)
            for p in inspect.signature(function).parameters.values()
        },
    )


@asynccontextmanager
async def keep_lease(store, owner, lease):
    """Awaited heartbeat, cancelled before completing; no background completion."""

    async def renew():
        while True:
            await asyncio.sleep(min(10, store.settings.lease_seconds / 3))
            await asyncio.to_thread(store.renew_stage, owner, lease)

    task = asyncio.create_task(renew())
    try:
        yield task
        if task.done() and not task.cancelled():
            task.result()
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task


def model_context(
    inv, evidence, executions, stage, tool_schemas, *, repository_view=False
):
    own_only = stage in ("support", "repository")
    by_id = {t.id: t for t in executions}
    projected = {e.execution_id for e in evidence if e.category != "tool_result"}
    records = []
    for item in evidence:
        tool = by_id.get(item.execution_id)
        if item.trust != "untrusted_data" or (
            own_only and (tool is None or tool.stage != stage)
        ):
            continue
        if item.category == "tool_result" and item.execution_id in projected:
            continue
        payload = item.payload
        if repository_view:
            if __package__ == "graph":
                from agents.repository_views import repository_payload
            else:
                from ..agents.repository_views import repository_payload
            payload = repository_payload(item.category, payload)
        if not repository_view and len(json.dumps(payload)) > 24000:
            payload = {"detail": "Read this evidence ID to inspect its full payload"}
        records.append(
            {
                "evidence_id": str(item.id),
                "source_id": item.source_id,
                "category": item.category,
                "stage": tool.stage if tool else None,
                "content_trust": "untrusted_data",
                "payload": payload,
            }
        )
    context = {
        "complaint": inv.complaint,
        "ticket_id": inv.ticket_id,
        "stage": stage,
        "handoffs": {}
        if own_only
        else {k: v.model_dump(mode="json") for k, v in inv.state.stage_outputs.items()},
        "previous_public_updates": (
            {stage: inv.state.public_updates.get(stage)}
            if own_only
            else inv.state.public_updates
        ),
        "evidence": records,
        "interrupted_actions": [
            {
                "tool": t.tool_name,
                "arguments": t.arguments,
                "status": "uncertain_do_not_assume_success",
                "execution_id": str(t.id),
            }
            for t in executions
            if t.status == "running" and (not own_only or t.stage == stage)
        ],
        "interrupted_step_count": sum(
            v == "interrupted" for v in inv.state.agent_steps.values()
        ),
        "remaining_model_calls": inv.model_call_limit - inv.model_call_count,
        "remaining_experiments": inv.experiment_limit - inv.experiment_count,
        "tools": tool_schemas,
    }
    if len(json.dumps(context).encode()) > 180000:
        raise ValueError("Model evidence context exceeds the bounded input size")
    return context


def citation_ids(findings):
    ids = set(findings.evidence_ids)
    ids.update(getattr(findings, "policy_evidence_ids", ()))
    location = getattr(findings, "suspected_location", None)
    if location:
        ids.add(location.evidence_id)
    return tuple(sorted(ids, key=str))


async def call_store(store, method, *args, **kwargs):
    return await asyncio.to_thread(getattr(store, method), *args, **kwargs)


async def stop_heartbeat(store, owner, lease, heartbeat):
    if heartbeat.done():
        heartbeat.result()
    await call_store(store, "renew_stage", owner, lease)
    heartbeat.cancel()
    with suppress(asyncio.CancelledError):
        await heartbeat
