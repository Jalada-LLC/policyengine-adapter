"""Private normalized PolicyEngine evaluation API. No Jalada business orchestration."""
from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import anyio.to_thread
from fastapi import FastAPI, HTTPException, Path as PathParameter, Response

from app.calculation import PolicyEngineAdapter
from app.schemas import EvaluationRequest, MetadataResponse, ParametersResponse, PayrollFacts, PayrollRequest
from service_security import auth_mode, code_hash, install_guards, validate_environment


@asynccontextmanager
async def lifespan(application: FastAPI) -> AsyncIterator[None]:
    validate_environment("POLICYENGINE_ADAPTER")
    # Immutable engine identity and parameter metadata must not queue behind simulations.
    try:
        application.state.metadata = MetadataResponse.model_validate({
            **engine.metadata(), "engine_code_version": ENGINE_CODE_VERSION,
        })
    except Exception:
        raise RuntimeError("adapter metadata is invalid at startup") from None
    # Bound PolicyEngine native-memory pressure within each worker.
    anyio.to_thread.current_default_thread_limiter().total_tokens = 1
    yield


app = FastAPI(title="PolicyEngine Adapter", version="1.0.0", lifespan=lifespan,
              docs_url=None, redoc_url=None, openapi_url=None)
install_guards(app, "POLICYENGINE_ADAPTER")
engine = PolicyEngineAdapter()
ENGINE_CODE_VERSION = code_hash(Path(__file__).resolve().parents[1])[:16]
app.state.engine_code_version = ENGINE_CODE_VERSION


@app.get("/health")
async def health(response: Response) -> dict:
    mode = auth_mode("POLICYENGINE_ADAPTER")
    if mode == "misconfigured":
        response.status_code = 503
    return {"status": "ok" if mode != "misconfigured" else "degraded", "auth": mode,
            "engine_code_version": ENGINE_CODE_VERSION}


@app.get("/metadata", response_model=MetadataResponse)
async def metadata() -> MetadataResponse:
    return app.state.metadata


@app.get("/parameters/{year}/{filing_status}", response_model=ParametersResponse)
def parameters(year: int = PathParameter(ge=2020, le=2035),
               filing_status: str = PathParameter(pattern="^(SINGLE|JOINT|SEPARATE|HEAD_OF_HOUSEHOLD|SURVIVING_SPOUSE)$")) -> dict:
    try:
        return engine.parameters(year, filing_status)
    except ValueError:
        raise HTTPException(status_code=422, detail="invalid parameter request") from None
    except Exception:
        raise HTTPException(status_code=503, detail="adapter parameters unavailable") from None


@app.post("/evaluate")
def evaluate(payload: EvaluationRequest) -> list[dict]:
    try:
        return engine.evaluate(payload.households, payload.federal_adjustments)
    except ValueError:
        raise HTTPException(status_code=422, detail="invalid calculation request") from None
    except Exception:
        raise HTTPException(status_code=503, detail="adapter evaluation failed") from None


@app.post("/payroll", response_model=list[PayrollFacts])
def payroll(payload: PayrollRequest) -> list[dict]:
    try:
        return engine.payroll(payload)
    except ValueError:
        raise HTTPException(status_code=422, detail="invalid payroll request") from None
    except Exception:
        raise HTTPException(status_code=503, detail="adapter payroll failed") from None
