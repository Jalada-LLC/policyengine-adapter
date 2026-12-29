"""Business planner inputs: Schedule C losses, UBIA, per-business QBI, payroll facts."""
import pytest
from pydantic import ValidationError

from app.calculation import PolicyEngineAdapter
from app.schemas import EvaluationRequest, PayrollRequest

adapter = PolicyEngineAdapter()


def evaluate(people, *, state="UT", year=2025, filing_status="SINGLE"):
    request = EvaluationRequest.model_validate({"households": [{
        "year": year, "state": state, "filing_status": filing_status, "people": people,
    }]})
    return adapter.evaluate(request.households)[0]


def qbi(people, **kwargs):
    return evaluate(people, **kwargs)["federal_breakdown"]["qbi_deduction"]


def test_schedule_c_loss_reduces_agi_without_self_employment_tax():
    result = evaluate([{"id": "p0", "age": 40, "employment_income": 100_000, "self_employment_income": -20_000}])
    assert result["agi"] == pytest.approx(80_000)
    assert result["self_employment_tax"] == 0
    assert result["federal_breakdown"]["qbi_deduction"] == 0


def test_one_listed_business_matches_the_person_level_inputs():
    legacy = qbi([{"id": "p0", "age": 45, "partnership_s_corp_income": 300_000,
                   "w2_wages_from_qualified_business": 40_000, "unadjusted_basis_qualified_property": 400_000}])
    listed = qbi([{"id": "p0", "age": 45, "partnership_s_corp_income": 300_000, "qualified_businesses": [
        {"income": 300_000, "w2_wages": 40_000, "unadjusted_basis_qualified_property": 400_000}]}])
    # max(50% x 40,000, 25% x 40,000 + 2.5% x 400,000) = 20,000
    assert legacy == pytest.approx(20_000)
    assert listed == pytest.approx(legacy)


def test_ubia_raises_the_wage_and_property_limit():
    assert qbi([{"id": "p0", "age": 45, "partnership_s_corp_income": 300_000,
                 "w2_wages_from_qualified_business": 40_000,
                 "unadjusted_basis_qualified_property": 1_000_000}]) == pytest.approx(35_000)


def test_each_listed_business_has_its_own_wage_limit():
    pooled = qbi([{"id": "p0", "age": 45, "partnership_s_corp_income": 400_000,
                   "w2_wages_from_qualified_business": 200_000}])
    separate = qbi([{"id": "p0", "age": 45, "partnership_s_corp_income": 400_000, "qualified_businesses": [
        {"income": 300_000}, {"income": 100_000, "w2_wages": 200_000}]}])
    # The wageless business gets nothing above the phase-in range; the other gets 20%.
    assert separate == pytest.approx(20_000)
    assert pooled > separate


def test_unlisted_income_keeps_the_person_level_limit():
    # 300,000 stays in the unlisted pool with 50,000 W-2 wages; 100,000 is
    # listed. Taxable income is above the phase-in range, so both limits apply.
    result = qbi([{"id": "p0", "age": 45, "partnership_s_corp_income": 400_000,
                   "w2_wages_from_qualified_business": 50_000,
                   "qualified_businesses": [{"income": 100_000, "w2_wages": 200_000}]}])
    assert result == pytest.approx(25_000 + 20_000)


def test_losses_offset_profitable_businesses_in_proportion():
    result = evaluate([{"id": "p0", "age": 45, "partnership_s_corp_income": 150_000, "qualified_businesses": [
        {"income": 200_000}, {"income": -50_000}]}])
    taxable_before_qbi = result["taxable_income"] + result["federal_breakdown"]["qbi_deduction"]
    assert result["federal_breakdown"]["qbi_deduction"] == pytest.approx(min(30_000, 0.2 * taxable_before_qbi))


def test_spouse_losses_net_against_a_listed_business():
    people = [
        {"id": "p0", "age": 45, "role": "primary", "partnership_s_corp_income": 100_000,
         "qualified_businesses": [{"income": 100_000, "w2_wages": 100_000}]},
        {"id": "p1", "age": 45, "role": "spouse", "employment_income": 200_000,
         "self_employment_income": -40_000},
    ]
    result = evaluate(people, filing_status="JOINT")
    # 20% x (100,000 - 40,000); below the joint threshold and the income cap.
    assert result["federal_breakdown"]["qbi_deduction"] == pytest.approx(12_000, abs=1)


def test_qualified_businesses_cannot_combine_with_aggregate_overrides():
    with pytest.raises(ValidationError):
        EvaluationRequest.model_validate({"households": [{
            "year": 2025, "state": "UT", "adjustments_to_income": 1_000,
            "people": [{"id": "p0", "age": 40, "qualified_businesses": [{"income": 1_000}]}],
        }]})


def test_s_corp_shareholder_wages_allow_the_health_insurance_deduction():
    result = evaluate([{"id": "p0", "age": 45, "employment_income": 80_000,
                        "s_corp_shareholder_medicare_wages": 68_000,
                        "self_employed_health_insurance_premiums": 12_000,
                        "partnership_s_corp_income": 50_000}])
    assert result["agi"] == pytest.approx(118_000)


def test_schedule_c_earned_income_fact():
    result = evaluate([{"id": "p0", "age": 45, "self_employment_income": 100_000}])
    # 100,000 less half of 15.3% x 92.35% x 100,000.
    assert result["pension_earned_income_by_person"]["p0"] == pytest.approx(92_935.23, abs=0.05)


def test_payroll_facts_include_futa_credit_reduction_and_state_override():
    rows = adapter.payroll(PayrollRequest.model_validate({"year": 2025, "state": "CA", "workers": [
        {"wages": 200_000}, {"wages": 5_000, "state_unemployment_rate_override": 0.05}]}))
    high, low = rows
    assert high["employer_social_security"] == pytest.approx(0.062 * 176_100)
    assert high["employer_medicare"] == pytest.approx(0.0145 * 200_000)
    assert high["federal_unemployment_rate"] == pytest.approx(0.018)
    assert high["employer_federal_unemployment"] == pytest.approx(0.018 * 7_000, abs=0.01)
    assert high["employer_state_unemployment"] == pytest.approx(0.034 * 7_000, abs=0.01)
    assert low["employer_state_unemployment"] == pytest.approx(0.05 * 5_000, abs=0.01)


def test_retirement_and_qbi_limit_parameters():
    parameters = adapter.parameters(2025, "SINGLE")
    assert parameters["retirement"]["elective_deferral_limit"] == 23_500
    assert parameters["retirement"]["annual_additions_limit"] == 70_000
    assert {"min_age": 60.0, "amount": 11_250.0} in parameters["retirement"]["catch_up"]
    assert parameters["qbi_limits"] == {
        "deduction_rate": 0.2, "w2_wage_rate": 0.5, "w2_wage_alt_rate": 0.25, "ubia_rate": 0.025,
    }
