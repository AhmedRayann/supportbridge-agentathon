"""Real loopback HTTP and PostgreSQL recording; no model involved in this smoke."""

import asyncio
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest

from backend.storage import models as m
from backend.storage.execution import ExecutionContext
from backend.tests import test_storage_postgres as postgres_fixtures

pg_store = postgres_fixtures.store
pytestmark = [pytest.mark.postgresql, pytest.mark.anyio]


@pytest.fixture
def loopback_checkout(monkeypatch):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    origin = f"http://127.0.0.1:{port}"
    environment = {**os.environ, "AI_RUNS_ENABLED": "false"}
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
        cwd=Path(__file__).parents[2],
        env=environment,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
    )
    try:
        with httpx.Client(timeout=1, trust_env=False) as client:
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline:
                try:
                    if client.get(origin + "/health").status_code == 200:
                        break
                except httpx.HTTPError:
                    pass
                if process.poll() is not None:
                    pytest.fail("Temporary checkout HTTP server did not start")
                time.sleep(0.1)
            else:
                pytest.fail("Temporary checkout HTTP server readiness timed out")
        monkeypatch.setenv("SANDBOX_API_BASE_URL", origin)
        yield origin
    finally:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)


async def test_actual_http_quotes_are_reserved_recorded_and_resolvable(
    pg_store,
    loopback_checkout,
):
    owner, _ = pg_store.create_session()
    inv = pg_store.create_investigation(
        owner.id,
        m.CreateInvestigation(complaint="Synthetic checkout smoke"),
        "http_create_001",
    )
    for stage in ("support", "repository"):
        lease = pg_store.acquire_stage(owner.id, inv.id, stage, "http_stage_" + stage)
        pg_store.complete_stage(owner.id, lease, m.StageSummary())
    lease = pg_store.acquire_stage(
        owner.id, inv.id, "reproduction", "http_reproduce_001"
    )
    context = ExecutionContext(pg_store, owner.id, lease)
    for release in ("v1.0", "v1.1"):
        result = await context.tools_for("http_quote_" + release.replace(".", "_"))[
            "run_checkout_quote"
        ](release, 12300, 24)
        assert result.result["http_status"] == 200
        assert result.result["url"] == loopback_checkout + "/svc/api/sandbox/quote"
        assert result.result["response"]["total_cents"] == (
            9348 if release == "v1.0" else 10098
        )
        for evidence_id in result.evidence_ids:
            assert pg_store.get_evidence(owner.id, inv.id, evidence_id)
    actual = await asyncio.to_thread(pg_store.get_investigation, owner.id, inv.id)
    assert actual.experiment_count == 2 and actual.model_call_count == 0
