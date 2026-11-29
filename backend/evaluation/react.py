"""One opt-in four-ReAct evaluation, using the existing API and local resources.

Default execution cannot call a provider. See --check-config / --infrastructure-only.
--live is an explicit paid-run opt-in; each invocation evaluates exactly one case.
"""

import argparse
import asyncio
import json
import logging
import multiprocessing
import os
import time
from contextlib import asynccontextmanager, redirect_stderr, redirect_stdout
from datetime import UTC, datetime
from uuid import uuid4

import httpx

from ..graph import workflow
from ..main import app
from ..providers.model_factory import ProviderSettings, get_model_adapter
from ..storage import models as m
from ..storage.database import Database, Settings
from ..storage.migrate import migrate
from ..storage.repository import Store
from ..storage.router import get_store
from .live import ARTIFACT_ROOT, local_checkout, local_postgres, now, snapshot
from .live import CASES as ORIGINAL_CASES
from .react_results import artifact, evaluate_snapshot

CASES = {
    **ORIGINAL_CASES,
    "insufficient": m.CreateInvestigation(
        complaint="A customer reports a different checkout amount. The cart subtotal, "
        "discount, order reference and release are unavailable. Investigate what "
        "can be established and identify the missing information."
    ),
}
MAX_STEPS = 12
MAX_YIELDS = 4
STEP_TIMEOUT = 120
WALL_SECONDS = 600


def configuration():
    """Validate selected-provider native settings; expose public labels only."""
    try:
        settings = ProviderSettings.from_env()
        if settings.action_mode != "native":
            return None
        return {
            "provider": settings.provider,
            "model": settings.model,
            "action_mode": settings.action_mode,
        }
    except Exception:
        return None


def failure(error, phase):
    # Deliberately do not serialize exception strings, causes or provider content.
    allowed = {
        "ValueError",
        "StorageUnavailable",
        "StorageConfigurationError",
        "TimeoutError",
    }
    return {
        "phase": phase,
        "exception_type": type(error).__name__
        if type(error).__name__ in allowed
        else "unclassified_error",
        "code": "evaluation_stopped_requires_review",
    }


@asynccontextmanager
async def api_client(store, credential=None):
    before = app.dependency_overrides.copy()
    app.dependency_overrides[get_store] = lambda: store
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url=store.settings.app_origin,
            headers={"Origin": store.settings.app_origin},
        ) as client:
            if credential:
                client.cookies.set("sb_session", credential, path="/svc/api")
            yield client
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(before)


def step_process(
    database, credential, investigation_id, key, directory, number, sender, factory=None
):
    """Fresh CLI process; delegates execution exclusively to the existing /step.

    factory is trusted test injection only, never a CLI option or runtime tool.
    No messages, counters, evidence, decisions or provider secrets travel in IPC.
    """
    observer_errors = []

    async def run():
        database.require_local_react()
        original = workflow.run_specialist

        async def observed(*args, **kwargs):
            stage = args[2].stage

            def audit(calls):
                try:
                    artifact(
                        directory,
                        f"step_{number:03}_model_calls",
                        [{**c, "stage": stage} for c in calls],
                        maximum=524288,
                    )
                except ValueError:
                    observer_errors.append("artifact_limit_or_safety_rejection")
                    raise

            return await original(*args, **kwargs, audit=audit)

        workflow.run_specialist = observed
        workflow.get_model_adapter = factory or get_model_adapter
        async with api_client(Store(database), credential) as client:
            response = await client.post(
                f"/svc/api/investigations/{investigation_id}/step",
                headers={"Idempotency-Key": key},
                json={},
            )
            return {
                "http_status": response.status_code,
                "observer_error": bool(observer_errors),
            }

    try:
        logging.disable(logging.CRITICAL)
        with (
            open(os.devnull, "w") as quiet,
            redirect_stdout(quiet),
            redirect_stderr(quiet),
        ):
            result = asyncio.run(run())
        sender.send(result)
    except BaseException as error:
        sender.send(
            {
                "http_status": None,
                "error": failure(error, "step_process"),
                "observer_error": bool(observer_errors),
            }
        )
    finally:
        sender.close()


async def invoke_step(
    database, credential, inv_id, key, directory, number, timeout, factory=None
):
    context = multiprocessing.get_context("spawn")
    receiver, sender = context.Pipe(duplex=False)
    process = context.Process(
        target=step_process,
        args=(
            database.local_reconnect(),
            credential,
            inv_id,
            key,
            directory,
            number,
            sender,
            factory,
        ),
    )
    process.start()
    sender.close()
    try:
        ready = await asyncio.to_thread(receiver.poll, timeout)
        if not ready:
            return {"http_status": None, "error": {"code": "step_process_deadline"}}
        try:
            return receiver.recv()
        except EOFError:
            return {
                "http_status": None,
                "error": {"code": "step_process_lost_response"},
            }
    finally:
        receiver.close()
        await asyncio.to_thread(process.join, 2)
        if process.is_alive():
            process.terminate()
            await asyncio.to_thread(process.join, 5)
        if process.is_alive():
            process.kill()
            await asyncio.to_thread(process.join, 5)


def collect(store, owner, inv_id, directory):
    data = snapshot(store, owner, inv_id)
    with store.database.transaction() as connection:
        data["stages"] = [
            dict(r)
            for r in connection.execute(
                "SELECT stage,fence,status FROM sb_stage_executions "
                "WHERE investigation_id=%s ORDER BY stage",
                (inv_id,),
            ).fetchall()
        ]
    artifact(directory, "evidence", data)
    calls = []
    for path in sorted(directory.glob("step_*_model_calls.json")):
        calls.extend(json.loads(path.read_text(encoding="utf-8")))
    artifact(directory, "model_calls", calls, maximum=1048576)
    return data, calls


async def run_case(
    store, directory, case, report, *, factory=None, step_runner=invoke_step
):
    """Bounded client driving existing API; no diagnosis or specialist sequencing."""
    started = time.monotonic()
    deadline = started + WALL_SECONDS
    async with api_client(store) as client:
        bootstrap = await client.post("/svc/api/sessions")
        if bootstrap.status_code != 200:
            raise ValueError("Session bootstrap unavailable")
        credential = client.cookies.get("sb_session")
        created = await client.post(
            "/svc/api/investigations",
            headers={"Idempotency-Key": "evaluation_create_" + uuid4().hex},
            json=CASES[case].model_dump(mode="json"),
        )
        if created.status_code != 201:
            raise ValueError("Investigation creation unavailable")
        inv_id = created.json()["id"]
    owner = store.resolve_session(credential).id
    report.update(
        case=case,
        steps=[],
        safe_yields=0,
        stopped=None,
        process_mode="fresh_process_per_step",
        model_reservations=None,
    )
    try:
        for number in range(1, MAX_STEPS + 1):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                report["stopped"] = "evaluation_wall_deadline"
                break
            before = store.get_investigation(owner, inv_id)
            key = f"evaluation_step_{number:03}"
            tick = time.monotonic()
            outcome = await step_runner(
                store.database,
                credential,
                inv_id,
                key,
                directory,
                number,
                min(STEP_TIMEOUT, remaining),
                factory,
            )
            report["steps"].append(
                {
                    "number": number,
                    "key": key,
                    "elapsed_seconds": round(time.monotonic() - tick, 3),
                    **outcome,
                }
            )
            data, calls = collect(store, owner, inv_id, directory)
            inv = data["investigation"]
            fresh_events = [
                e for e in data["events"] if e["sequence"] > before.event_sequence
            ]
            report["evaluation"] = evaluate_snapshot(data, case, calls)
            report["model_reservations"] = inv["model_call_count"]
            report["experiment_count"] = inv["experiment_count"]
            # No new request after failed/uncertain execution or invalid findings.
            if outcome.get("http_status") != 200 or outcome.get("observer_error"):
                report["stopped"] = "step_failed_or_uncertain_no_retry"
            elif any(e["event_type"] == "error" for e in fresh_events):
                report["stopped"] = "workflow_error_requires_review"
            elif inv["status"] not in ("pending", "running", "awaiting_stage"):
                report["stopped"] = "terminal"
            else:
                yielded = any(
                    e["payload"].get("execution_outcome") == "yielded"
                    for e in fresh_events
                )
                if yielded:
                    report["safe_yields"] += 1
                    if inv["model_call_count"] == before.model_call_count:
                        report["stopped"] = "yield_without_model_progress"
                    elif report["safe_yields"] > MAX_YIELDS:
                        report["stopped"] = "safe_yield_limit"
                elif not fresh_events:
                    report["stopped"] = "no_progress"
            artifact(directory, "summary", report)
            print(
                f"{case}: step={number} status={inv['status']} "
                f"models={inv['model_call_count']}/{inv['model_call_limit']} "
                f"quotes={inv['experiment_count']}/8",
                flush=True,
            )
            if report["stopped"]:
                break
        else:
            report["stopped"] = "step_request_limit"
    except Exception as error:
        report["failure"] = failure(error, "evaluation")
        report["stopped"] = "evaluation_error_requires_review"
    finally:
        report["elapsed_seconds"] = round(time.monotonic() - started, 3)
        try:
            data, calls = collect(store, owner, inv_id, directory)
            report["evaluation"] = evaluate_snapshot(data, case, calls)
            report["model_reservations"] = data["investigation"]["model_call_count"]
            report["experiment_count"] = data["investigation"]["experiment_count"]
        except Exception as error:
            report["snapshot_failure"] = failure(error, "snapshot")
            report["last_known_model_reservations"] = report.get("model_reservations")
            report["model_reservations"] = None
            report["experiment_count"] = None
            report["evaluation"] = {
                "execution_success": False,
                "diagnosis_success": None,
                "investigation_quality": "snapshot unavailable; requires review",
            }
        artifact(directory, "summary", report)
    return report


def parser():
    command = argparse.ArgumentParser(description=__doc__)
    mode = command.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check-config", action="store_true")
    mode.add_argument("--infrastructure-only", action="store_true")
    mode.add_argument(
        "--live",
        action="store_true",
        help="Explicitly authorize one bounded paid investigation",
    )
    command.add_argument("--case", choices=tuple(CASES), default="regression")
    command.add_argument(
        "--max-model-calls",
        type=int,
        choices=(10, 15, 20),
        default=Settings.model_limit,
    )
    return command


async def evaluate(args, report, directory):
    report["phase"] = "disposable_resources"
    with local_postgres(report) as url, local_checkout(report):
        report["phase"] = "isolated_mapping_setup"
        settings = Settings(
            url,
            app_origin="http://localhost:3000",
            ai_enabled=True,
            model_limit=args.max_model_calls,
            experiment_limit=8,
            support_engine="react_v1",
            repository_engine="react_v1",
            reproduction_engine="react_v1",
            verification_engine="react_v1",
        )
        with Database.local_evaluation(settings) as database:
            migrate(database)
            store = Store(database)
            if args.infrastructure_only:
                async with api_client(store) as client:
                    assert (await client.post("/svc/api/sessions")).status_code == 200
                    response = await client.post(
                        "/svc/api/investigations",
                        headers={"Idempotency-Key": "infrastructure_create"},
                        json=CASES[args.case].model_dump(mode="json"),
                    )
                    if response.status_code != 201:
                        raise ValueError("Local mapping capture failed")
                    value = response.json()
                report.update(
                    outcome="infrastructure_only_no_model_invocation",
                    captured_engines=value["state"]["role_engines"],
                    model_reservations=value["model_call_count"],
                    experiment_count=value["experiment_count"],
                )
            else:
                report["phase"] = "four_agent_investigation"
                await run_case(store, directory, args.case, report)


def main(argv=None):
    args = parser().parse_args(argv)
    selected = None
    if args.check_config or args.live:
        selected = configuration()
        if args.check_config:
            print(
                json.dumps(
                    {
                        "configured": selected is not None,
                        **(
                            selected
                            or {"provider": None, "model": None, "action_mode": None}
                        ),
                        "required_action_mode": "native",
                        "model_calls": 0,
                    }
                )
            )
            return 0 if selected is not None else 2
        if selected is None:
            print(
                "Selected provider native configuration unavailable. "
                "Use your configured terminal; no calls made."
            )
            return 2
    directory = ARTIFACT_ROOT / (
        "react_four_" + datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ_") + uuid4().hex[:8]
    )
    directory.mkdir(parents=True, exist_ok=False)
    report = {
        "started_at": now(),
        "model_mode": "live_model" if args.live else "no_models",
        "provider": selected["provider"] if selected else None,
        "model": selected["model"] if selected else None,
        "action_mode": selected["action_mode"] if selected else None,
        "case": args.case,
        "model_limit": args.max_model_calls,
        "experiment_limit": 8,
        "max_steps": MAX_STEPS,
        "max_safe_yield_continuations": MAX_YIELDS,
        "wall_seconds": WALL_SECONDS,
        "model_reservations": None,
    }
    tick = time.monotonic()
    code = 0
    try:
        asyncio.run(evaluate(args, report, directory))
        if (
            report.get("cleanup") != "removed"
            or report.get("checkout_cleanup") != "stopped"
        ):
            raise ValueError("Owned resource cleanup unverified")
        if args.live and (
            report.get("stopped") != "terminal"
            or not report.get("evaluation", {}).get("execution_success")
        ):
            code = 1
    except BaseException as error:
        report["failure"] = failure(error, "infrastructure_or_evaluation")
        code = 1
    finally:
        report.update(
            completed_at=now(),
            overall_elapsed_seconds=round(time.monotonic() - tick, 3),
        )
        artifact(directory, "summary", report)
    print(
        json.dumps(
            {
                "exit_code": code,
                "artifacts": str(directory),
                "model_reservations": report["model_reservations"],
            }
        )
    )
    return code


if __name__ == "__main__":
    raise SystemExit(main())
