"""Explicit local-only runner; never accepts or inherits a database destination."""

import argparse
import asyncio
import json
from datetime import UTC, datetime
from uuid import uuid4

from ...evaluation.live import ARTIFACT_ROOT, local_postgres, snapshot, write_json
from ...providers.model_factory import ProviderSettings, get_model_adapter
from ...storage import models as m
from ...storage.database import Database, Settings
from ...storage.migrate import migrate
from ...storage.repository import Store
from .agent import run_support


def parser():
    command = argparse.ArgumentParser(description=__doc__)
    mode = command.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--live", action="store_true", help="Authorize one bounded live run"
    )
    mode.add_argument("--infrastructure-only", action="store_true")
    command.add_argument(
        "--max-model-calls", type=int, choices=range(1, 21), default=10
    )
    command.add_argument("--max-tools", type=int, choices=range(1, 61), default=15)
    command.add_argument(
        "--complaint",
        default="Please investigate the customer's checkout amount report.",
    )
    command.add_argument("--ticket-id", default="TKT-1001")
    return command


async def evaluate(args, report, directory):
    # Validate selected-provider configuration before Docker; never print its value.
    adapter = None
    report["phase"] = "provider_configuration"
    if args.live:
        settings = ProviderSettings.from_env()
        if settings.provider != "gemini" or settings.model != "gemini-2.5-flash":
            raise ValueError("This live experiment requires Gemini 2.5 Flash")
        if settings.action_mode != "native":
            raise ValueError("Set MODEL_ACTION_MODE=native explicitly")
        adapter = get_model_adapter()
    request = m.CreateInvestigation(complaint=args.complaint, ticket_id=args.ticket_id)
    report["phase"] = "disposable_database"
    with local_postgres(report) as url:
        store = Store(
            Database(
                Settings(
                    url,
                    app_origin="http://localhost:3000",
                    ai_enabled=True,
                    model_limit=args.max_model_calls,
                )
            )
        )
        migrate(store.database)
        if args.infrastructure_only:
            report.update(outcome="infrastructure_only", paid_model_calls=0)
            return
        report["phase"] = "agent"
        owner, _ = store.create_session()
        inv = store.create_investigation(
            owner.id, request, "react_create_" + uuid4().hex
        )
        try:
            result = await run_support(
                store,
                owner.id,
                inv.id,
                "react_" + uuid4().hex,
                adapter=adapter,
                max_tools=args.max_tools,
                audit=lambda calls: write_json(directory, "model_calls", calls),
            )
            report.update(
                outcome=result.outcome,
                error=result.error,
                findings=result.findings.model_dump(mode="json")
                if result.findings
                else None,
                model_reservations=len(result.calls),
                provider_responses=sum(
                    c.get("provider_response_received", False) for c in result.calls
                ),
                investigation_quality="requires human evidence and findings review",
                production_readiness="not established by this isolated support run",
            )
        finally:
            write_json(directory, "evidence", snapshot(store, owner.id, inv.id))


def main(argv=None):
    args = parser().parse_args(argv)
    directory = ARTIFACT_ROOT / (
        "react_support_"
        + datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ_")
        + uuid4().hex[:8]
    )
    directory.mkdir(parents=True, exist_ok=False)
    report = {"experiment": "react_support", "outcome": "started"}
    try:
        asyncio.run(evaluate(args, report, directory))
    except Exception as error:
        # Do not print SDK exceptions, nested tracebacks, credentials or raw content.
        report.update(
            outcome="failed",
            error="evaluation_failed_check_local_setup",
            exception_type=type(error).__name__,
        )
    finally:
        write_json(directory, "summary", report)
    print(json.dumps({"outcome": report["outcome"], "artifacts": str(directory)}))
    return 0 if report["outcome"] in ("completed", "infrastructure_only") else 1
