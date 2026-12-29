"""Privacy and deployment guard regressions without a PolicyEngine dependency."""
import os

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import BaseModel

from service_security import auth_mode, configuration_errors, install_guards, validate_environment


@pytest.fixture(autouse=True)
def isolated_environment(monkeypatch):
    for key in list(os.environ):
        monkeypatch.delenv(key)


class Payload(BaseModel):
    amount: int


def client(prefix="TAX_ENGINE", peer="127.0.0.1"):
    application = FastAPI()
    install_guards(application, prefix)

    @application.post("/compute")
    def compute(payload: Payload):
        if payload.amount == 99:
            raise RuntimeError("secret taxpayer value")
        return {"amount": payload.amount}

    @application.get("/health")
    def health():
        return {"status": "ok"}

    return TestClient(application, client=(peer, 12345), base_url="http://127.0.0.1")


def test_auth_precedes_json_parsing(monkeypatch):
    monkeypatch.setenv("TAX_ENGINE_API_KEY", "test-key")
    response = client().post("/compute", content="malformed taxpayer secret")
    assert response.status_code == 401
    assert "taxpayer" not in response.text


def test_invalid_payload_and_unhandled_error_never_echo_values(monkeypatch, caplog):
    monkeypatch.setenv("TAX_ENGINE_API_KEY", "test-key")
    app = client()
    for payload, expected in [({"amount": "secret taxpayer value"}, 422), ({"amount": 99}, 500)]:
        response = app.post("/compute", json=payload, headers={"X-Api-Key": "test-key"})
        assert response.status_code == expected
        assert "secret taxpayer" not in response.text
        assert "secret taxpayer" not in caplog.text


@pytest.mark.parametrize("marker", ["ENVIRONMENT", "NODE_ENV", "APP_ENV", "RAILWAY_ENVIRONMENT_NAME"])
def test_any_deployed_marker_disables_open_auth(monkeypatch, marker):
    monkeypatch.setenv("TAX_ENGINE_ENV", "local")
    monkeypatch.setenv("TAX_ENGINE_ALLOW_OPEN_AUTH", "true")
    monkeypatch.setenv(marker, "production")
    assert auth_mode("TAX_ENGINE") == "misconfigured"
    assert client().post("/compute", json={"amount": 1}).status_code == 503


def test_railway_preview_disables_open_auth(monkeypatch):
    monkeypatch.setenv("TAX_ENGINE_ALLOW_OPEN_AUTH", "true")
    monkeypatch.setenv("RAILWAY_PROJECT_ID", "synthetic")
    assert auth_mode("TAX_ENGINE") == "misconfigured"


def test_explicit_local_open_auth_works(monkeypatch):
    monkeypatch.setenv("TAX_ENGINE_ALLOW_OPEN_AUTH", "true")
    assert client().post("/compute", json={"amount": 1}).status_code == 200


@pytest.mark.parametrize("name", ["SUPABASE_SERVICE_ROLE_KEY", "DATABASE_URL", "PGPASSWORD", "JWT_SECRET", "RAILWAY_PUBLIC_DOMAIN", "RAILWAY_TCP_PROXY_DOMAIN"])
def test_forbidden_environment_fails_without_secret_value(monkeypatch, name):
    monkeypatch.setenv(name, "secret-value")
    monkeypatch.setenv("TAX_ENGINE_API_KEY", "key")
    with pytest.raises(RuntimeError) as error:
        validate_environment("TAX_ENGINE")
    assert name in str(error.value)
    assert "secret-value" not in str(error.value)
    assert client().get("/health").status_code == 503


def test_adapter_cannot_receive_or_reuse_portal_key(monkeypatch):
    monkeypatch.setenv("TAX_ENGINE_API_KEY", "key")
    monkeypatch.setenv("POLICYENGINE_ADAPTER_API_KEY", "key")
    assert configuration_errors("POLICYENGINE_ADAPTER")
    assert configuration_errors("TAX_ENGINE")


@pytest.mark.parametrize("peer", ["8.8.8.8", "169.254.1.2", "0.0.0.0", "::"])
def test_deployed_requires_actual_private_peer(monkeypatch, peer):
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("TAX_ENGINE_API_KEY", "key")
    assert client(peer=peer).post("/compute", json={"amount": 1}, headers={"X-Api-Key": "key"}).status_code == 403


@pytest.mark.parametrize("header", ["Forwarded", "X-Forwarded-For", "X-Forwarded-Host", "X-Forwarded-Proto"])
def test_public_proxy_headers_cannot_reach_deployed_routes(monkeypatch, header):
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("TAX_ENGINE_API_KEY", "key")
    assert client().post("/compute", json={"amount": 1}, headers={"X-Api-Key": "key", header: "127.0.0.1"}).status_code == 403


def test_unicode_api_key_is_rejected_without_crash(monkeypatch):
    monkeypatch.setenv("TAX_ENGINE_API_KEY", "secret-🔒")
    assert client().post("/compute", json={"amount": 1}, headers={"X-Api-Key": "wrong"}).status_code == 401


def test_request_limit_covers_chunked_bodies_and_keeps_auth_first(monkeypatch):
    monkeypatch.setenv("TAX_ENGINE_API_KEY", "key")
    monkeypatch.setattr("service_security.MAX_REQUEST_BYTES", 16)
    app = client()
    payload = [b"12345678", b"12345678", b"12345678"]
    assert app.post("/compute", content=iter(payload)).status_code == 401
    assert app.post("/compute", content=iter(payload), headers={"X-Api-Key": "key"}).status_code == 413


def test_deployed_rejects_public_host_with_private_peer(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("TAX_ENGINE_API_KEY", "key")
    assert client().post("https://public.example/compute", json={"amount": 1}, headers={"X-Api-Key": "key"}).status_code == 403


def test_adapter_identity_guard_and_response_header(monkeypatch):
    monkeypatch.setenv("TAX_ENGINE_API_KEY", "key")
    app = client()
    app.app.state.engine_code_version = "a" * 16
    assert app.post("/compute", json={"amount": 1}, headers={"X-Api-Key": "key", "X-Expected-Engine-Code-Version": "b" * 16}).status_code == 409
    result = app.post("/compute", json={"amount": 1}, headers={"X-Api-Key": "key", "X-Expected-Engine-Code-Version": "a" * 16})
    assert result.status_code == 200
    assert result.headers["X-Adapter-Code-Version"] == "a" * 16


def test_invalid_response_is_sanitized_without_logging(monkeypatch, caplog):
    monkeypatch.setenv("TAX_ENGINE_API_KEY", "key")
    application = FastAPI()
    install_guards(application, "TAX_ENGINE")

    @application.get("/metadata", response_model=Payload)
    def metadata():
        return {"amount": "secret taxpayer value"}

    app = TestClient(application, base_url="http://127.0.0.1")
    response = app.get("/metadata", headers={"X-Api-Key": "key"})
    assert response.status_code == 500
    assert response.json() == {"detail": "service operation failed"}
    assert "secret taxpayer value" not in caplog.text


@pytest.mark.parametrize("peer", ["::ffff:127.0.0.1", "::ffff:10.0.1.2", "::ffff:172.16.0.1", "::ffff:192.168.1.1"])
def test_deployed_accepts_ipv4_mapped_private_peers(monkeypatch, peer):
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("TAX_ENGINE_API_KEY", "key")
    assert client(peer=peer).post("/compute", json={"amount": 1}, headers={"X-Api-Key": "key"}).status_code == 200


@pytest.mark.parametrize("peer", ["::ffff:8.8.8.8", "::ffff:169.254.1.2", "::ffff:172.15.1.2", "::ffff:0.0.0.0"])
def test_deployed_rejects_ipv4_mapped_nonprivate_peers(monkeypatch, peer):
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("TAX_ENGINE_API_KEY", "key")
    assert client(peer=peer).post("/compute", json={"amount": 1}, headers={"X-Api-Key": "key"}).status_code == 403
