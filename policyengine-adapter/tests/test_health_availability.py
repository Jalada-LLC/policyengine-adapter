"""Readiness must remain available while the single simulation slot is busy."""
from concurrent.futures import ThreadPoolExecutor
import importlib.util
import os
from pathlib import Path
import sys
from threading import Event
from types import ModuleType

import pytest
from fastapi.testclient import TestClient


def test_health_does_not_wait_for_the_simulation_thread(monkeypatch):
    # Import the real routes and lifespan with a blocking simulation stand-in.
    # This exercises the actual one-thread limiter without importing PolicyEngine.
    for key in list(os.environ):
        monkeypatch.delenv(key)
    monkeypatch.setenv("POLICYENGINE_ADAPTER_API_KEY", "synthetic-adapter-key")
    running = Event()
    release = Event()

    class BlockingAdapter:
        def metadata(self):
            return {
                "engine": "policyengine-us", "engine_version": "test",
                "uprating_parameter_path": "gov.irs.uprating",
                "uprating_series": [{"year": 2035, "value": 1.0}],
            }

        def evaluate(self, households, federal_adjustments):
            running.set()
            assert release.wait(timeout=10)
            return [{}]

    calculation = ModuleType("app.calculation")
    calculation.PolicyEngineAdapter = BlockingAdapter
    monkeypatch.setitem(sys.modules, "app.calculation", calculation)
    source = Path(__file__).resolve().parents[1] / "app" / "main.py"
    spec = importlib.util.spec_from_file_location("adapter_health_probe", source)
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, module)
    spec.loader.exec_module(module)

    with TestClient(module.app) as client, ThreadPoolExecutor(max_workers=2) as pool:
        computation = pool.submit(client.post, "/evaluate", json={
            "households": [{"year": 2025, "state": "CA", "people": [{"id": "p0", "age": 40}]}],
        }, headers={"X-Api-Key": "synthetic-adapter-key"})
        try:
            assert running.wait(timeout=5), "The evaluation must occupy the single worker slot"
            health = pool.submit(client.get, "/health").result(timeout=2)
            assert health.status_code == 200
            assert health.json()["status"] == "ok"
            metadata = pool.submit(client.get, "/metadata", headers={
                "X-Api-Key": "synthetic-adapter-key",
            }).result(timeout=2)
            assert metadata.status_code == 200
            assert metadata.json()["engine_code_version"] == health.json()["engine_code_version"]
            assert metadata.headers["X-Adapter-Code-Version"] == health.json()["engine_code_version"]
            assert not computation.done(), "Readiness and metadata must finish before the simulation is released"
        finally:
            release.set()
        assert computation.result(timeout=5).status_code == 200

    # A bad immutable metadata snapshot must stop readiness at startup.
    monkeypatch.setattr(module.engine, "metadata", lambda: {"engine": "invalid snapshot"})
    with pytest.raises(RuntimeError, match="adapter metadata is invalid at startup"):
        with TestClient(module.app):
            pass
