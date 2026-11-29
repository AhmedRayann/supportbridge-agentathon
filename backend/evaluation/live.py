"""Opt-in real-provider evaluation on disposable local infrastructure.

Run from your configured terminal: python -m backend.evaluation.live
No provider, graph, tool, oracle or evidence is mocked by this runner.
"""

import argparse
import asyncio
import json
import os
import re
import secrets
import socket
import subprocess
import sys
import time
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import httpx
import psycopg
from pydantic import ValidationError

from ..agents.roles import COMMON, role_for
from ..graph.workflow import advance, argument_model, keep_lease, model_context
from ..providers.model_factory import (
    ModelResponseFailure,
    ProviderSettings,
    get_model_adapter,
)
from ..storage import models as m
from ..storage.database import Database, Settings
from ..storage.execution import ExecutionContext
from ..storage.migrate import migrate
from ..storage.repository import Store, decoded
from ..storage.safety import canonical_json

ROOT = Path(__file__).resolve().parents[2]
ARTIFACT_ROOT = ROOT / "artifacts" / "live-3a"
SPECIALISTS = ("support", "repository", "reproduction", "verification")
CASES = {
    "regression": m.CreateInvestigation(
        complaint="Checkout order ORD-4101 showed an unexpected amount. "
        "Please investigate the customer's report and supporting evidence.",
        ticket_id="TKT-1001",
    ),
    "healthy": m.CreateInvestigation(
        complaint="For order ORD-4102, checkout v1.1 shows $75.50 for an $80.00 "
        "merchandise subtotal and a 15% discount. Please investigate whether "
        "the promotion and delivery charge follow the applicable policies.",
        ticket_id="TKT-1003",
    ),
    "changed": m.CreateInvestigation(
        complaint="Checkout v1.1 shows $101.25 for a $125.00 merchandise subtotal "
        "with a 25% merchandise discount. Please investigate this cart's amount "
        "against the applicable policies and compare documented releases.",
    ),
}
TARGET_INPUTS = {
    "regression": (11000, 15),
    "healthy": (8000, 15),
    "changed": (12500, 25),
}


def now():
    return datetime.now(UTC).isoformat()


@contextmanager
def environment(values):
    old = {name: os.environ.get(name) for name in values}
    try:
        os.environ.update(values)
        yield
    finally:
        for name, value in old.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value


def write_json(directory, name, value):
    content = canonical_json(value, maximum=16 * 1024 * 1024)
    target = directory / (name + ".json")
    temporary = target.with_suffix(".json.tmp")
    temporary.write_text(content + "\n", encoding="utf-8")
    temporary.replace(target)


def safe_error(error):
    """Preserve the failure class/status/detail without exposing SDK credentials."""
    cause = error.__cause__ or error.__context__ or error
    detail = str(cause)[:4000]
    for name, value in os.environ.items():
        if value and (name.endswith(("_KEY", "_TOKEN")) or name == "DATABASE_URL"):
            detail = detail.replace(value, "[REDACTED]")
    detail = re.sub(r"(?i)Bearer\s+\S+", "[REDACTED]", detail)
    detail = re.sub(r"postgres(?:ql)?://\S+", "[REDACTED]", detail)
    try:
        canonical_json({"detail": detail})
    except ValueError:
        detail = "Detail withheld by the public-data serializer"
    status = getattr(cause, "status_code", None) or getattr(cause, "code", None)
    result = {
        "exception_type": type(error).__name__,
        "underlying_type": type(cause).__name__,
        "http_status": status if type(status) is int and 100 <= status <= 599 else None,
        "detail": detail,
        "classification": "requires_review",
        "candidate_categories": [
            "model_reasoning_limitations",
            "prompt_tool_description",
            "provider_compatibility",
            "orchestration",
            "evidence_verification",
        ],
    }
    if isinstance(error, ValidationError):
        result["validation_errors"] = error.errors(
            include_input=False, include_context=False, include_url=False
        )
    return result


def docker(*arguments, check=True):
    result = subprocess.run(
        ["docker", *arguments],
        capture_output=True,
        text=True,
        timeout=180,
        creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
    )
    if check and result.returncode:
        # Docker errors can include host account/configuration details.
        raise RuntimeError("Docker command failed; check Docker Desktop locally")
    return result


@contextmanager
def local_postgres(report):
    """Construct the only DB URL internally, from this container's loopback port."""
    label = uuid4().hex
    name = "supportbridge-3a-live-" + label[:12]
    container_id = None
    report.update(container_name=name, cleanup="pending")
    try:
        container_id = docker(
            "run",
            "--detach",
            "--rm",
            "--name",
            name,
            "--label",
            "supportbridge.live_evaluation=" + label,
            "--env",
            "POSTGRES_PASSWORD=" + secrets.token_hex(24),
            "--env",
            "POSTGRES_DB=supportbridge_live",
            "--publish",
            "127.0.0.1::5432",
            "postgres:16",
        ).stdout.strip()
        inspected = json.loads(docker("inspect", name).stdout)[0]
        port = inspected["NetworkSettings"]["Ports"]["5432/tcp"][0]
        if port["HostIp"] != "127.0.0.1":
            raise RuntimeError("Test database must bind exclusively to loopback")
        # This temporary password is obtained only from our verified new container.
        password = next(
            v.split("=", 1)[1]
            for v in inspected["Config"]["Env"]
            if v.startswith("POSTGRES_PASSWORD=")
        )
        url = (
            f"postgresql://postgres:{password}@127.0.0.1:"
            f"{int(port['HostPort'])}/supportbridge_live"
        )
        deadline = time.monotonic() + 30
        while True:
            try:
                with psycopg.connect(url, connect_timeout=1) as connection:
                    version = connection.execute("SHOW server_version").fetchone()[0]
                break
            except psycopg.OperationalError:
                if time.monotonic() >= deadline:
                    raise RuntimeError("Local PostgreSQL readiness timed out") from None
                time.sleep(0.25)
        report.update(database_host="127.0.0.1", postgres_version=version)
        yield url
    finally:
        inspected = docker("inspect", name, check=False)
        if inspected.returncode == 0:
            resource = json.loads(inspected.stdout)[0]
            if resource["Config"]["Labels"].get(
                "supportbridge.live_evaluation"
            ) != label or (container_id and resource["Id"] != container_id):
                report["cleanup"] = "refused: container ownership did not match"
                raise RuntimeError("Refused cleanup of an unowned Docker resource")
            volumes = [v["Name"] for v in resource["Mounts"] if v["Type"] == "volume"]
            docker("stop", name)
            absent = not docker(
                "container",
                "ls",
                "--all",
                "--quiet",
                "--filter",
                "id=" + resource["Id"],
            ).stdout.strip()
            volumes_absent = all(
                not docker(
                    "volume", "ls", "--quiet", "--filter", "name=" + v
                ).stdout.strip()
                for v in volumes
            )
            report["cleanup"] = (
                "removed" if absent and volumes_absent else "check_required"
            )
        else:
            report["cleanup"] = "absence_not_verified: Docker inspect unavailable"


@contextmanager
def local_checkout(report):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    origin = f"http://127.0.0.1:{port}"
    child_env = dict(os.environ)
    for name in list(child_env):
        if name.endswith(("_KEY", "_TOKEN")) or name in (
            "DATABASE_URL",
            "TEST_DATABASE_URL",
        ):
            child_env.pop(name, None)
    child_env["AI_RUNS_ENABLED"] = "false"
    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "backend.main:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--log-level",
            "error",
        ],
        cwd=ROOT,
        env=child_env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
    )
    try:
        deadline = time.monotonic() + 20
        with httpx.Client(timeout=1, trust_env=False) as client:
            while True:
                if process.poll() is not None:
                    raise RuntimeError(
                        "Temporary checkout server exited during startup"
                    )
                try:
                    response = client.get(origin + "/health")
                    if response.status_code == 200 and response.json() == {
                        "status": "ok",
                        "service": "supportbridge-api",
                    }:
                        break
                except (httpx.HTTPError, ValueError):
                    pass
                if time.monotonic() >= deadline:
                    raise RuntimeError("Temporary checkout readiness timed out")
                time.sleep(0.1)
        report["checkout_origin"] = origin
        with environment({"SANDBOX_API_BASE_URL": origin}):
            yield origin
    finally:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)
        report["checkout_cleanup"] = "stopped"


class ObservedAdapter:
    """Observe the real adapter; return its original reply without steering actions."""

    def __init__(self, adapter, directory, scope):
        self.adapter, self.directory, self.scope = adapter, directory, scope
        self.settings, self.calls = adapter.settings, []

    async def propose(self, schema, instructions, context):
        record = {
            "ordinal": len(self.calls) + 1,
            "stage": context["stage"],
            "provider": self.settings.provider,
            "requested_model": self.settings.model,
            "action_mode": self.settings.action_mode,
            "schema": schema.__name__,
            "started_at": now(),
            "outcome": "started",
            "input_tokens": None,
            "output_tokens": None,
            "evidence_ids_supplied": [e["evidence_id"] for e in context["evidence"]],
            "handoffs_received": context["handoffs"],
            "previous_public_updates_received": context["previous_public_updates"],
            "allowed_tool_names": sorted(context["tools"]),
            "remaining_model_calls": context["remaining_model_calls"],
            "remaining_experiments": context["remaining_experiments"],
        }
        self.calls.append(record)
        self.save()
        try:
            reply = await self.adapter.propose(schema, instructions, context)
            record.update(
                outcome="returned",
                provider_response_received=True,
                completed_at=now(),
                input_tokens=reply.input_tokens,
                output_tokens=reply.output_tokens,
                observed_model=reply.observed_model,
                response_diagnostics=reply.diagnostics,
                pydantic_validation_attempted=True,
            )
            try:
                canonical_json(reply.proposal, maximum=16000)
                record["proposal"] = reply.proposal
                schema.model_validate_json(json.dumps(reply.proposal))
                record["pydantic_valid"] = True
            except ValueError as error:
                record["pydantic_valid"] = False
                record["validation_failure"] = safe_error(error)
            self.save()
            return reply
        except ModelResponseFailure as error:
            record.update(
                outcome="returned_unusable",
                completed_at=now(),
                provider_response_received=True,
                input_tokens=error.input_tokens,
                output_tokens=error.output_tokens,
                observed_model=error.observed_model,
                response_diagnostics=error.diagnostics,
                proposal_extraction_error=error.code,
                pydantic_validation_attempted=False,
                failure=safe_error(error),
            )
            self.save()
            raise
        except BaseException as error:
            record.update(
                outcome="failed_or_unknown",
                completed_at=now(),
                failure=safe_error(error),
            )
            self.save()
            raise

    def save(self):
        write_json(self.directory, self.scope + "_model_calls", self.calls)


def snapshot(store, owner, inv_id):
    investigation = store.get_investigation(owner, inv_id)
    evidence, tools = store.execution_snapshot(owner, inv_id)
    events, after = [], 0
    while True:
        page = store.list_events(owner, inv_id, after=after, limit=100)
        events.extend(page.events)
        if page.next_after is None:
            break
        after = page.next_after
    with store.database.transaction() as connection:
        rows = connection.execute(
            "SELECT * FROM sb_usage_reservations WHERE investigation_id=%s "
            "ORDER BY created_at",
            (inv_id,),
        ).fetchall()
    return {
        "investigation": investigation.model_dump(
            mode="json", exclude={"owner_session_id"}
        ),
        "events": [e.model_dump(mode="json") for e in events],
        "tools": [t.model_dump(mode="json") for t in tools],
        "evidence": [e.model_dump(mode="json") for e in evidence],
        "usage": [decoded(m.Reservation, row).model_dump(mode="json") for row in rows],
    }


def assessment(data, case):
    inv = data["investigation"]
    outputs = inv["state"]["stage_outputs"]
    usage = [r for r in data["usage"] if r["kind"] == "model"]
    stages = {
        stage: {
            "completed": stage in outputs,
            "model_attempts": sum(r["stage"] == stage for r in usage),
            "returned_calls": sum(
                r["stage"] == stage and r["outcome"] == "succeeded" for r in usage
            ),
            "tools": [t["tool_name"] for t in data["tools"] if t["stage"] == stage],
        }
        for stage in SPECIALISTS
    }
    completed = inv["status"] in ("completed", "awaiting_review")
    execution_success = (
        completed
        and bool(data["evidence"])
        and all(s["completed"] and s["returned_calls"] for s in stages.values())
    )
    behavior = inv["findings"]["behavior"] if inv["findings"] else None
    # Evaluator expectations stay out of every agent's prompt/context.
    desired = (
        "not_reproduced_in_tested_scope" if case == "healthy" else "verified_regression"
    )
    target_subtotal, target_discount = TARGET_INPUTS[case]
    target_ids = {
        e["id"]
        for e in data["evidence"]
        if e["category"] == "checkout_observation"
        and e["payload"].get("status") == "success"
        and e["payload"]["request"]
        == {
            "release": "v1.1",
            "subtotal_cents": target_subtotal,
            "discount_percent": target_discount,
        }
    }
    host_scope = (inv["state"].get("result") or {}).get("evidence_ids", [])
    target_in_scope = bool(target_ids.intersection(host_scope))
    unknown_input = any(r["input_tokens"] is None for r in usage)
    unknown_output = any(r["output_tokens"] is None for r in usage)
    return {
        "execution_success": bool(execution_success),
        "specialists": stages,
        "investigation_quality": "requires evidence/trace review; "
        "no automatic reasoning-quality claim",
        "diagnosis_success": bool(
            execution_success and target_in_scope and behavior == desired
        ),
        "reported_cart_tested": bool(target_ids),
        "reported_cart_in_host_evaluated_scope": target_in_scope,
        "source_localization": (inv["state"].get("result") or {}).get(
            "suspected_location"
        ),
        "expected_evaluation_outcome": desired,
        "actual_behavior": behavior,
        "real_github_source_evidence": any(
            e["category"] == "github_source" for e in data["evidence"]
        ),
        "actual_checkout_observations": sum(
            e["category"] == "checkout_observation" for e in data["evidence"]
        ),
        "model_reservations": len(usage),
        "known_input_token_sum": sum(r["input_tokens"] or 0 for r in usage),
        "known_output_token_sum": sum(r["output_tokens"] or 0 for r in usage),
        "total_input_tokens": None
        if unknown_input
        else sum(r["input_tokens"] for r in usage),
        "total_output_tokens": None
        if unknown_output
        else sum(r["output_tokens"] for r in usage),
        "calls_with_unknown_token_usage": sum(
            r["input_tokens"] is None or r["output_tokens"] is None for r in usage
        ),
        "experiment_count": inv["experiment_count"],
    }


async def proposal_probe(store, adapter, directory):
    owner, _ = store.create_session()
    inv = store.create_investigation(
        owner.id, CASES["regression"], "probe_" + uuid4().hex
    )
    lease = store.acquire_stage(owner.id, inv.id, "support", "native_proposal_probe")
    observed = ObservedAdapter(adapter, directory, "probe")
    reservation = store.reserve(
        owner.id,
        lease,
        "model",
        "native_proposal_call",
        provider=adapter.settings.provider,
        model=adapter.settings.model,
    )
    schema, allowed, instructions = role_for("support")
    registry = ExecutionContext(store, owner.id, lease).tools_for("probe_schema_only")
    arguments = {name: argument_model(name, registry[name]) for name in allowed}
    context = model_context(
        inv,
        (),
        (),
        "support",
        {name: model.model_json_schema() for name, model in arguments.items()},
    )
    usage_recorded = False
    try:
        async with keep_lease(store, owner.id, lease):
            reply = await observed.propose(
                schema,
                COMMON
                + instructions
                + " For this compatibility probe, propose evidence lookup actions, "
                "not final findings without observations.",
                context,
            )
            store.record_usage(
                owner.id,
                lease,
                reservation.id,
                outcome="succeeded",
                input_tokens=reply.input_tokens,
                output_tokens=reply.output_tokens,
            )
            usage_recorded = True
            decision = schema.model_validate_json(json.dumps(reply.proposal))
            if not decision.actions:
                raise ValueError("Compatibility probe did not propose a tool action")
            for action in decision.actions:
                if action.tool not in allowed:
                    raise ValueError("Proposed tool is outside the support allowlist")
                arguments[action.tool].model_validate_json(json.dumps(action.arguments))
            return {
                "passed": True,
                "native_function_calling": adapter.settings.action_mode == "native",
                "pydantic_and_tool_arguments_valid": True,
                "probe_only_not_a_four_agent_investigation": True,
            }
    except BaseException as error:
        if not usage_recorded:
            if isinstance(error, ModelResponseFailure):
                store.record_usage(
                    owner.id,
                    lease,
                    reservation.id,
                    outcome="failed",
                    input_tokens=error.input_tokens,
                    output_tokens=error.output_tokens,
                )
            else:
                store.record_usage(owner.id, lease, reservation.id, outcome="unknown")
        raise
    finally:
        write_json(directory, "probe_evidence", snapshot(store, owner.id, inv.id))


async def run_case(store, adapter, directory, case, report):
    owner, _ = store.create_session()
    inv = store.create_investigation(owner.id, CASES[case], "create_" + uuid4().hex)
    observed = ObservedAdapter(adapter, directory, case)
    try:
        for _ in range(
            21
        ):  # Twenty billable turns plus one host budget-exhaustion turn.
            before = inv.event_sequence
            inv = await advance(
                store, owner.id, inv.id, "step_" + uuid4().hex, adapter=observed
            )
            data = snapshot(store, owner.id, inv.id)
            write_json(directory, case + "_evidence", data)
            if any(
                e["event_type"] == "error" and e["sequence"] > before
                for e in data["events"]
            ):
                raise RuntimeError(
                    "Workflow recorded an error; stopped before another model call"
                )
            print(
                f"{case}: stage={inv.current_stage} status={inv.status} "
                f"model_calls={inv.model_call_count}/20 "
                f"experiments={inv.experiment_count}/8",
                flush=True,
            )
            if inv.status not in ("pending", "running", "awaiting_stage"):
                return assessment(data, case)
        raise RuntimeError("Workflow did not finish within the configured call budget")
    finally:
        data = snapshot(store, owner.id, inv.id)
        write_json(directory, case + "_evidence", data)
        report["cases"][case] = assessment(data, case)


async def evaluate(args, report, directory):
    adapter = None if args.infrastructure_only else get_model_adapter()
    with local_postgres(report) as url, local_checkout(report):
        settings = Settings(
            url,
            app_origin="http://localhost:3000",
            ai_enabled=True,
            model_limit=20,
            experiment_limit=8,
        )
        store = Store(Database(settings))
        migrate(store.database)
        report["infrastructure"] = (
            "passed: fresh local migrations and actual health HTTP"
        )
        if args.infrastructure_only:
            report["live_model_evaluation"] = "not_run_infrastructure_only"
            return
        report["probe"] = await proposal_probe(store, adapter, directory)
        write_json(directory, "summary", report)
        if args.probe_only:
            report["live_model_evaluation"] = (
                "native_proposal_only; investigations_not_run"
            )
            return
        for case in CASES if args.case == "all" else (args.case,):
            result = await run_case(store, adapter, directory, case, report)
            report["cases"][case] = result
            write_json(directory, "summary", report)
            if not result["execution_success"]:
                report["stopped"] = (
                    "Execution incomplete; inspect trace before another attempt"
                )
                break


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--provider", choices=("gemini", "litellm"), default="gemini")
    parser.add_argument("--model", default=None)
    parser.add_argument("--case", choices=("all", *CASES), default="all")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--infrastructure-only",
        action="store_true",
        help="No model calls; test isolated DB/HTTP/cleanup only",
    )
    mode.add_argument(
        "--probe-only",
        action="store_true",
        help="One real native-proposal call; do not start investigations",
    )
    args = parser.parse_args(argv)
    prefix = args.provider.upper()
    config = {"MODEL_PROVIDER": args.provider, "MODEL_ACTION_MODE": "native"}
    config[prefix + "_MODEL"] = (
        args.model
        or os.getenv(prefix + "_MODEL", "")
        or ("gemini-2.5-flash" if args.provider == "gemini" else "")
    )
    with environment(config):
        if not args.infrastructure_only:
            try:
                ProviderSettings.from_env()
            except Exception:
                print(
                    "Selected provider configuration is missing/invalid. Run from your "
                    "configured terminal; keep the key in its environment. "
                    "No calls made.",
                    file=sys.stderr,
                )
                return 2
        directory = ARTIFACT_ROOT / (
            datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ_") + uuid4().hex[:8]
        )
        directory.mkdir(parents=True, exist_ok=False)
        report = {
            "started_at": now(),
            "provider": args.provider,
            "model": config[prefix + "_MODEL"],
            "action_mode": "native",
            "model_limit_per_investigation": 20,
            "experiment_limit_per_investigation": 8,
            "maximum_call_attempts_all_cases_including_probe": 61,
            "maximum_call_attempts_this_invocation": (
                0
                if args.infrastructure_only
                else 1
                if args.probe_only
                else 61
                if args.case == "all"
                else 21
            ),
            "cases": {},
            "live_model_evaluation": "not_started",
        }
        print(f"Evaluation artifacts: {directory}", flush=True)
        code = 0
        try:
            asyncio.run(evaluate(args, report, directory))
            if report.get("cleanup") != "removed":
                raise RuntimeError("Temporary database cleanup was not verified")
            if not args.infrastructure_only and not args.probe_only:
                report["live_model_evaluation"] = (
                    "finished; review execution, quality and diagnosis separately"
                )
                if report.get("stopped"):
                    code = 1
        except BaseException as error:
            report["failure"] = safe_error(error)
            report["live_model_evaluation"] = "stopped; no automatic retry"
            print(
                "Evaluation stopped. Inspect summary and recorded calls "
                "before rerunning.",
                file=sys.stderr,
            )
            code = 1
        finally:
            report["completed_at"] = now()
            calls = [
                call
                for path in directory.glob("*_model_calls.json")
                for call in json.loads(path.read_text(encoding="utf-8"))
            ]
            report["actual_model_call_attempts"] = len(calls)
            report["returned_model_responses"] = sum(
                c.get("provider_response_received", c["outcome"] == "returned")
                for c in calls
            )
            report["unusable_model_responses"] = sum(
                c["outcome"] == "returned_unusable" for c in calls
            )
            report["unknown_or_failed_model_attempts"] = sum(
                c["outcome"] not in ("returned", "returned_unusable") for c in calls
            )
            write_json(directory, "summary", report)
        print(f"Result: {report['live_model_evaluation']}. Artifacts: {directory}")
        return code


if __name__ == "__main__":
    raise SystemExit(main())
