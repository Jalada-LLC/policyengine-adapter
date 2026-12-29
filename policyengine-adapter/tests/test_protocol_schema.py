"""Internal derived inputs retain the backend's public amount contract."""
import pytest
from pydantic import ValidationError
from app.schemas import EvaluationRequest, FederalAdjustment, MetadataResponse


def test_supported_sweep_and_marginal_amounts_fit_internal_bound():
    request = EvaluationRequest.model_validate({"households": [{
        "year": 2025, "state": "CA", "people": [{
            "id": "p0", "age": 40,
            "ira_distributions": 2 * 1_000_000_000_000,
            "employment_income": 1_000_000_000_000 + 1_000,
        }],
    }]})
    assert request.households[0].people[0].ira_distributions == 2_000_000_000_000


def test_internal_amount_bound_is_still_enforced():
    with pytest.raises(ValidationError):
        EvaluationRequest.model_validate({"households": [{
            "year": 2025, "state": "CA", "people": [{
                "id": "p0", "age": 40, "employment_income": 2_000_000_001_001,
            }],
        }]})


def test_adjusted_federal_total_is_not_capped_at_one_persons_input():
    adjustment = FederalAdjustment(income_tax=-32_000_000_000_000,
                                  tax_before_refundable_credits=32_000_000_000_000,
                                  non_refundable_credits=1_000_000_000_000)
    assert adjustment.income_tax < 0


def test_metadata_rejects_nonfinite_parameter_values():
    with pytest.raises(ValidationError):
        MetadataResponse(engine="policyengine-us", engine_version="test",
                         engine_code_version="0123456789abcdef",
                         uprating_parameter_path="gov.irs.uprating",
                         uprating_series=[{"year": 2035, "value": float("nan")}])
