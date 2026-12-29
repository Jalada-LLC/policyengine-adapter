"""Shared stateless-service guards. Never include request data in diagnostics."""
from __future__ import annotations

import hashlib
import hmac
import ipaddress
import os
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from starlette.responses import JSONResponse

MAX_REQUEST_BYTES = 16 * 1024 * 1024
ENV_MARKERS = ("TAX_ENGINE_ENV", "POLICYENGINE_ADAPTER_ENV", "ENVIRONMENT", "NODE_ENV", "APP_ENV", "RAILWAY_ENVIRONMENT_NAME")
FORBIDDEN_PREFIXES = ("SUPABASE_", "PG", "DATABASE_", "DB_", "CUSTOMER_AUTH_", "JWT_", "AUTH0_", "CLERK_", "POSTGRES_")
FORBIDDEN_KEYS = {"DATABASE_URL", "DIRECT_URL", "REDIS_URL", "SESSION_SECRET", "OAUTH_CLIENT_SECRET", "GOOGLE_APPLICATION_CREDENTIALS", "AWS_SECRET_ACCESS_KEY", "SERVICE_ROLE_KEY", "AUTH_SECRET"}


def deployed() -> bool:
    return any(key.startswith("RAILWAY_") and value for key, value in os.environ.items()) or any(
        os.environ.get(key, "").strip().lower() in {"prod", "production", "staging", "stage"}
        for key in ENV_MARKERS
    )


def configuration_errors(prefix: str) -> list[str]:
    errors = sorted(key for key, value in os.environ.items() if value and (
        key in FORBIDDEN_KEYS or key.startswith(FORBIDDEN_PREFIXES)
    ))
    if deployed():
        errors.extend(key for key in ("RAILWAY_PUBLIC_DOMAIN", "RAILWAY_TCP_PROXY_DOMAIN") if os.environ.get(key))
    if prefix == "POLICYENGINE_ADAPTER" and os.environ.get("TAX_ENGINE_API_KEY"):
        errors.append("TAX_ENGINE_API_KEY")
    if (os.environ.get("TAX_ENGINE_API_KEY") and os.environ.get("POLICYENGINE_ADAPTER_API_KEY")
            and os.environ["TAX_ENGINE_API_KEY"] == os.environ["POLICYENGINE_ADAPTER_API_KEY"]):
        errors.append("POLICYENGINE_ADAPTER_API_KEY must be distinct")
    return errors


def validate_environment(prefix: str) -> None:
    errors = configuration_errors(prefix)
    if errors:
        raise RuntimeError("Disallowed service configuration: " + ", ".join(errors))
    if deployed() and auth_mode(prefix) != "api_key":
        raise RuntimeError("Service API key is required in deployed environments")


def open_auth_allowed(prefix: str) -> bool:
    return not deployed() and os.environ.get(f"{prefix}_ALLOW_OPEN_AUTH", "").strip().lower() == "true"


def auth_mode(prefix: str) -> str:
    if os.environ.get(f"{prefix}_API_KEY", "").strip():
        return "api_key"
    return "open_for_local_testing" if open_auth_allowed(prefix) else "misconfigured"


def private_request(request: Request) -> bool:
    # Uvicorn must run with --no-proxy-headers, so the peer cannot be spoofed.
    if any(name == "forwarded" or name.startswith("x-forwarded-") for name in request.headers):
        return False
    host = request.url.hostname or ""
    if host not in {"localhost", "127.0.0.1", "::1"} and not host.endswith(".railway.internal"):
        return False
    try:
        peer = ipaddress.ip_address(request.client.host if request.client else "")
        if isinstance(peer, ipaddress.IPv6Address) and peer.ipv4_mapped is not None:
            peer = peer.ipv4_mapped
        return peer.is_loopback or peer in ipaddress.ip_network("10.0.0.0/8") or peer in ipaddress.ip_network("172.16.0.0/12") or peer in ipaddress.ip_network("192.168.0.0/16") or peer in ipaddress.ip_network("fc00::/7")
    except ValueError:
        return False


def install_guards(app: FastAPI, prefix: str) -> None:
    @app.middleware("http")
    async def guard(request: Request, call_next):
        if configuration_errors(prefix):
            return JSONResponse({"detail": "service configuration is invalid"}, status_code=503)
        if request.url.path != "/health":
            expected = os.environ.get(f"{prefix}_API_KEY", "")
            if not expected.strip():
                if not open_auth_allowed(prefix):
                    return JSONResponse({"detail": "service authentication is not configured"}, status_code=503)
            elif not hmac.compare_digest(request.headers.get("X-Api-Key", "").encode(), expected.encode()):
                return JSONResponse({"detail": "invalid or missing API key"}, status_code=401)
            if deployed() and not private_request(request):
                return JSONResponse({"detail": "private network required"}, status_code=403)
        identity = getattr(app.state, "engine_code_version", None)
        expected_identity = request.headers.get("X-Expected-Engine-Code-Version")
        if identity and expected_identity and expected_identity != identity:
            return JSONResponse({"detail": "adapter version changed"}, status_code=409)
        # Buffer only after auth, with a strict limit even for chunked bodies.
        body = bytearray()
        try:
            async for chunk in request.stream():
                if len(body) + len(chunk) > MAX_REQUEST_BYTES:
                    return JSONResponse({"detail": "request too large"}, status_code=413)
                body.extend(chunk)
            # Starlette's cached request replays _body to the downstream parser.
            request._body = bytes(body)
            response = await call_next(request)
            if identity:
                response.headers["X-Adapter-Code-Version"] = identity
            return response
        except Exception:
            # Do not expose or log upstream response bodies, validation inputs, or IDs.
            return JSONResponse({"detail": "service operation failed"}, status_code=500)

    @app.exception_handler(RequestValidationError)
    async def validation_error(_: Request, __: RequestValidationError):
        return JSONResponse({"detail": "invalid request"}, status_code=422)


def code_hash(root: Path) -> str:
    digest = hashlib.sha256()
    files = sorted([root / "requirements.txt", root / "requirements.lock.txt",
                    *root.joinpath("app").rglob("*.py")])
    for path in files:
        if path.is_file() and "__pycache__" not in path.parts:
            digest.update(path.relative_to(root).as_posix().encode())
            digest.update(b"\0")
            digest.update(path.read_bytes())
            digest.update(b"\0")
    digest.update(Path(__file__).read_bytes())
    return digest.hexdigest()
