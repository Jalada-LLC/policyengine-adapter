"""PolicyEngine field mapping, execution, normalization, and compatibility fixes.

No planning, credit eligibility, extrapolation, or workpaper logic lives here.
"""
from __future__ import annotations
from copy import deepcopy
from importlib.metadata import version as package_version
from functools import lru_cache
from typing import Any
from policyengine_us import Simulation
from app.schemas import Household, FederalBracket, IrmaaTier, FederalAdjustment, PayrollRequest
from app.mapping import (
    CHARITABLE_CASH_CARRYOVER_INPUT,
    QBI_BUSINESS_SLOTS,
    QBI_BY_BUSINESS_INPUT,
    HouseholdMapping,
    qbi_business_input,
)



UPRATING_SOURCE_TOKENS = (
    "standard_deduction",
    "taxable_income_deductions",
    "income_tax_main_rates",
    "bracket",
    "threshold",
)

POLICYENGINE_AMT_NON_AGI_INPUT = "amt_non_agi_income"

POLICYENGINE_AMT_VARIABLES_TO_PATCH = (
    "amt_income",
    "ca_pre_exemption_amti",
)

NIIT_THRESHOLD_PATH = "gov.irs.investment.net_investment_income_tax.threshold"

NIIT_RATE_PATH = "gov.irs.investment.net_investment_income_tax.rate"

ADDITIONAL_MEDICARE_EXCLUSION_PATH = "gov.irs.payroll.medicare.additional.exclusion"

ADDITIONAL_MEDICARE_RATE_PATH = "gov.irs.payroll.medicare.additional.rate"

FROZEN_THRESHOLD_PARAMETER_PATHS = (
    NIIT_THRESHOLD_PATH,
    NIIT_RATE_PATH,
    ADDITIONAL_MEDICARE_EXCLUSION_PATH,
    ADDITIONAL_MEDICARE_RATE_PATH,
)

BRACKET_RATES_PATH = "gov.irs.income.bracket.rates"

BRACKET_THRESHOLDS_PATH = "gov.irs.income.bracket.thresholds"

IRMAA_PART_B_PATH = "gov.hhs.medicare.part_b.irmaa"

IRMAA_PART_D_PATH = "gov.hhs.medicare.part_d.irmaa"

CAPITAL_LOSS_LIMIT_PATH = "gov.irs.ald.loss.capital.max"

CHARITABLE_CEILING_PATH = "gov.irs.deductions.itemized.charity.ceiling"

CAPITAL_GAINS_THRESHOLDS_PATH = "gov.irs.capital_gains.thresholds"

QBI_PHASE_OUT_PATH = "gov.irs.deductions.qbi.phase_out"

CTC_BASE_AMOUNT_PATH = "gov.irs.credits.ctc.amount.base"

CTC_PHASE_OUT_PATH = "gov.irs.credits.ctc.phase_out"

SALT_CAP_PATH = "gov.irs.deductions.itemized.salt_and_real_estate.cap"

SALT_PHASE_OUT_PATH = "gov.irs.deductions.itemized.salt_and_real_estate.phase_out"

SENIOR_DEDUCTION_PATH = "gov.irs.deductions.senior_deduction"

STUDENT_LOAN_REDUCTION_PATH = "gov.irs.ald.student_loan_interest.reduction"
IRA_PHASE_OUT_PATH = "gov.irs.ald.ira.phase_out"

STANDARD_DEDUCTION_EXTRAS_PATH = "gov.irs.deductions.deductions_if_not_itemizing"

RETIREMENT_LIMIT_PATH = "gov.irs.gross_income.retirement_contributions.limit"

CATCH_UP_401K_PATH = "gov.irs.gross_income.retirement_contributions.catch_up.limit.k401"

PAYROLL_FACT_VARIABLES = {
    "employer_social_security": "employer_social_security_tax",
    "employer_medicare": "employer_medicare_tax",
    "employer_federal_unemployment": "employer_federal_unemployment_tax",
    "federal_unemployment_rate": "employer_federal_unemployment_tax_rate",
    "employer_state_unemployment": "employer_state_unemployment_tax",
    "state_unemployment_rate": "employer_state_unemployment_tax_rate",
    "state_unemployment_taxable_wages": "taxable_earnings_for_state_unemployment_tax",
    "employee_social_security": "employee_social_security_tax",
    "employee_medicare": "employee_medicare_tax",
}

def _with_non_agi_income(formula):
    """A formula that returns the original result plus the non-AGI AMT input."""
    def patched(tax_unit, period, parameters):
        return formula(tax_unit, period, parameters) + tax_unit(POLICYENGINE_AMT_NON_AGI_INPUT, period)
    patched.jalada_adds_non_agi_income = True
    return patched


def _patch_policyengine_amt_non_agi_income() -> None:
    """Wire PolicyEngine's unused non-AGI AMT input into federal and CA AMTI.

    Older PolicyEngine versions build these variables from an `adds` list;
    newer ones compute them with formulas, so the input is added to each
    formula's result instead.
    """
    variables = Simulation.default_tax_benefit_system_instance.variables
    for variable_name in POLICYENGINE_AMT_VARIABLES_TO_PATCH:
        variable = variables.get(variable_name)
        if variable is None:
            raise ValueError(f"PolicyEngine variable {variable_name} is unavailable")
        if getattr(variable, "adds", None) is not None:
            adds = list(variable.adds)
            if POLICYENGINE_AMT_NON_AGI_INPUT not in adds:
                adds.append(POLICYENGINE_AMT_NON_AGI_INPUT)
            variable.adds = adds
            type(variable).adds = adds
            continue
        if not variable.formulas:
            raise ValueError(f"PolicyEngine variable {variable_name} has neither adds nor formulas")
        for start, formula in list(variable.formulas.items()):
            if not getattr(formula, "jalada_adds_non_agi_income", False):
                variable.formulas[start] = _with_non_agi_income(formula)


_patch_policyengine_amt_non_agi_income()


def _register_charitable_cash_carryover() -> None:
    """Keep carried-in cash out of the non-itemizer cash deduction.

    Carryovers are added to the cash donation input so the itemized AGI limits
    apply to them. The non-itemizer deduction (IRC 170(p)) covers only gifts
    made this year, so it is capped at the current-year cash.
    """
    from policyengine_us.model_api import TaxUnit, USD, YEAR, Variable, add, max_, min_

    system = Simulation.default_tax_benefit_system_instance
    if CHARITABLE_CASH_CARRYOVER_INPUT not in system.variables:
        system.add_variable(type(CHARITABLE_CASH_CARRYOVER_INPUT, (Variable,), {
            "value_type": float,
            "entity": TaxUnit,
            "label": "Charitable cash contributions carried in from earlier years",
            "unit": USD,
            "definition_period": YEAR,
        }))
    variable = system.variables.get("charitable_deduction_for_non_itemizers")
    if variable is None or not variable.formulas:
        raise ValueError("PolicyEngine variable charitable_deduction_for_non_itemizers is unavailable")
    for start, formula in list(variable.formulas.items()):
        if getattr(formula, "jalada_excludes_carryover", False):
            continue

        def patched(tax_unit, period, parameters, formula=formula):
            current_cash = add(tax_unit, period, ["resolved_charitable_cash_donations_50_pct"]) - tax_unit(
                CHARITABLE_CASH_CARRYOVER_INPUT, period
            )
            return max_(min_(formula(tax_unit, period, parameters), current_cash), 0)

        patched.jalada_excludes_carryover = True
        variable.formulas[start] = patched


_register_charitable_cash_carryover()


def _qbi_components(person, period, parameters) -> list[tuple]:
    """(QBI, W-2 wages, UBIA, is SSTB) for each business of a person.

    Entry 0 is the pool of qualified income that is not listed as a business;
    it uses the person-level W-2 wages, UBIA and SSTB flag. The deductible part
    of SE tax, SE health insurance and SE retirement contributions is spread
    over the profitable entries by income, as PolicyEngine does for its pools.
    The model's SSTB-only Schedule C input is not in the protocol, so it is
    left out.
    """
    from policyengine_us.model_api import add, max_, np

    p = parameters(period).gov.irs.deductions.qbi
    gross = 0
    for variable in p.income_definition:
        gross = gross + person(variable, period) * person(variable + "_would_be_qualified", period)
    listed = [person(qbi_business_input(slot, "income"), period) for slot in range(QBI_BUSINESS_SLOTS)]
    parts = [
        (gross - sum(listed), person("w2_wages_from_qualified_business", period),
         person("unadjusted_basis_qualified_property", period), person("business_is_sstb", period)),
        *(
            (income, person(qbi_business_input(slot, "w2_wages"), period),
             person(qbi_business_input(slot, "unadjusted_basis_qualified_property"), period),
             person(qbi_business_input(slot, "is_sstb"), period))
            for slot, income in enumerate(listed)
        ),
    ]
    positive_total = sum(max_(0, part[0]) for part in parts)
    deductions = add(person, period, p.deduction_definition)
    return [
        (income - deductions * np.divide(
            max_(0, income), positive_total,
            out=np.zeros_like(positive_total, dtype=float), where=positive_total > 0,
        ), wages, property_basis, is_sstb)
        for income, wages, property_basis, is_sstb in parts
    ]


def _qbid_by_business(person, period, parameters):
    """Section 199A deduction before the taxable-income cap, one limit per business.

    Follows PolicyEngine's qbid_amount (Form 8995-A Part II, Schedules A and
    C) but applies the W-2 wage and UBIA limit to each business instead of to
    one pool per category (section 199A(b)(2); Treas. Reg. 1.199A-1(d)(2)).
    """
    from policyengine_us.model_api import max_, min_, np, where

    p = parameters(period).gov.irs.deductions.qbi
    taxable_income_less_qbid = person.tax_unit("taxable_income_less_qbid", period)
    filing_status = person.tax_unit("filing_status", period)
    start = p.phase_out.start[filing_status]
    length = p.phase_out.length[filing_status]
    excess = max_(0, taxable_income_less_qbid - start)
    reduction_rate = min_(1, np.divide(
        excess, length, out=np.ones_like(excess, dtype=float), where=length > 0,
    ))
    applicable_rate = 1 - reduction_rate

    components = []
    for qbi, wages, property_basis, is_sstb in _qbi_components(person, period, parameters):
        # Schedule A: only the applicable percentage of an SSTB's income,
        # wages and property counts above the threshold.
        rate = where(is_sstb, applicable_rate, 1)
        cap = max_(
            wages * p.max.w2_wages.rate,
            wages * p.max.w2_wages.alt_rate + property_basis * p.max.business_property.rate,
        ) * rate
        components.append((qbi * rate, cap))

    # Schedule C: losses offset profitable businesses in proportion to their
    # income across the filer and spouse; a dependent's return stands alone.
    own_positive = sum(max_(0, qbi) for qbi, _ in components)
    own_losses = sum(max_(0, -qbi) for qbi, _ in components)
    is_dependent = person("is_tax_unit_dependent", period)
    filer = ~is_dependent
    total_positive = where(is_dependent, own_positive, person.tax_unit.sum(own_positive * filer))
    total_losses = where(is_dependent, own_losses, person.tax_unit.sum(own_losses * filer))
    retained_share = np.divide(
        max_(0, total_positive - total_losses), total_positive,
        out=np.zeros_like(total_positive, dtype=float), where=total_positive > 0,
    )

    deduction = 0
    for qbi, cap in components:
        maximum = p.max.rate * max_(0, qbi) * retained_share
        phased = max_(0, maximum - reduction_rate * max_(0, maximum - cap))
        deduction = deduction + max_(min_(maximum, cap), where(cap < maximum, phased, 0))
    reit_ptp = p.max.reit_ptp_rate * max_(0, person("qualified_reit_and_ptp_income", period))
    return deduction + reit_ptp


def _register_qbi_by_business() -> None:
    """Give each listed business its own section 199A W-2 wage and UBIA limit.

    PolicyEngine pools a person's businesses into one wage and property limit
    per category, as if they were aggregated under Treas. Reg. 1.199A-4. Tax
    units that list businesses get the per-business deduction; other tax units
    keep PolicyEngine's formulas unchanged.
    """
    from policyengine_us.model_api import Person as PersonEntity, USD, YEAR, Variable, where

    system = Simulation.default_tax_benefit_system_instance

    def register(name: str, value_type: type, label: str) -> None:
        if name in system.variables:
            return
        attributes = {"value_type": value_type, "entity": PersonEntity, "label": label,
                      "definition_period": YEAR}
        if value_type is float:
            attributes["unit"] = USD
        system.add_variable(type(name, (Variable,), attributes))

    register(QBI_BY_BUSINESS_INPUT, bool, "Section 199A businesses are listed separately")
    for slot in range(QBI_BUSINESS_SLOTS):
        register(qbi_business_input(slot, "income"), float, f"Listed business {slot} income")
        register(qbi_business_input(slot, "w2_wages"), float, f"Listed business {slot} W-2 wages")
        register(qbi_business_input(slot, "unadjusted_basis_qualified_property"), float,
                 f"Listed business {slot} UBIA")
        register(qbi_business_input(slot, "is_sstb"), bool, f"Listed business {slot} is an SSTB")

    def category_total(sstb: bool):
        def total(person, period, parameters):
            return sum(
                where(is_sstb == sstb, qbi, 0)
                for qbi, _, _, is_sstb in _qbi_components(person, period, parameters)
            )
        return total

    def wrap(variable_name: str, replacement) -> None:
        variable = system.variables.get(variable_name)
        if variable is None or not variable.formulas:
            raise ValueError(f"PolicyEngine variable {variable_name} is unavailable")
        for start, formula in list(variable.formulas.items()):
            if getattr(formula, "jalada_qbi_by_business", False):
                continue

            def patched(person, period, parameters, formula=formula):
                original = formula(person, period, parameters)
                listed = person(QBI_BY_BUSINESS_INPUT, period)
                unit_lists = person.tax_unit.sum(listed * 1.0) > 0
                if not unit_lists.any():
                    return original
                return where(unit_lists, replacement(person, period, parameters), original)

            patched.jalada_qbi_by_business = True
            variable.formulas[start] = patched

    # The 2026+ minimum deduction and the per-person share read these totals.
    # The minimum still routes all of a person's income to the SSTB category
    # when the person-level SSTB flag is set; it matters only below $400.
    wrap("qualified_business_income", category_total(False))
    wrap("sstb_qualified_business_income", category_total(True))
    wrap("qbid_amount", _qbid_by_business)


_register_qbi_by_business()

class PolicyEngineAdapter(HouseholdMapping):
    def metadata(self) -> dict:
        root = Simulation.default_tax_benefit_system_instance.parameters
        path = _find_irs_uprating_parameter_path(root)
        if path is None:
            raise ValueError("PolicyEngine IRS uprating parameter could not be found")
        return {
            "engine": "policyengine-us",
            "engine_version": package_version("policyengine-us"),
            "uprating_parameter_path": path,
            "uprating_series": [{"year": year, "value": value} for year, value in _numeric_parameter_series(_parameter_at_path(root, path))],
        }

    def parameters(self, year: int, filing_status: str) -> dict:
        root = Simulation.default_tax_benefit_system_instance.parameters
        brackets, tiers = policyengine_planning_thresholds(year, filing_status)
        return {
            "federal_brackets": [item.model_dump() for item in brackets],
            "irmaa_tiers": [item.model_dump() for item in tiers],
            "frozen_thresholds": {
                "niit_threshold": _parameter_value_at_path(root, f"{NIIT_THRESHOLD_PATH}.{filing_status}", year),
                "niit_rate": _parameter_value_at_path(root, NIIT_RATE_PATH, year),
                "additional_medicare_exclusion": _parameter_value_at_path(root, f"{ADDITIONAL_MEDICARE_EXCLUSION_PATH}.{filing_status}", year),
                "additional_medicare_rate": _parameter_value_at_path(root, ADDITIONAL_MEDICARE_RATE_PATH, year),
                "parameter_paths": list(FROZEN_THRESHOLD_PARAMETER_PATHS),
            },
            "phase_outs": _phase_out_parameters(root, year, filing_status),
            "retirement": _retirement_limits(root, year),
            "qbi_limits": {
                "deduction_rate": _parameter_value_at_path(root, "gov.irs.deductions.qbi.max.rate", year),
                "w2_wage_rate": _parameter_value_at_path(root, "gov.irs.deductions.qbi.max.w2_wages.rate", year),
                "w2_wage_alt_rate": _parameter_value_at_path(root, "gov.irs.deductions.qbi.max.w2_wages.alt_rate", year),
                "ubia_rate": _parameter_value_at_path(root, "gov.irs.deductions.qbi.max.business_property.rate", year),
            },
            "deduction_limits": {
                "capital_loss_limit": _parameter_value_at_path(root, f"{CAPITAL_LOSS_LIMIT_PATH}.{filing_status}", year),
                "charitable_ceiling_all": _parameter_value_at_path(root, f"{CHARITABLE_CEILING_PATH}.all", year),
                "charitable_ceiling_non_cash": _parameter_value_at_path(root, f"{CHARITABLE_CEILING_PATH}.non_cash", year),
                "charitable_ceiling_appreciated_property": _parameter_value_at_path(
                    root, f"{CHARITABLE_CEILING_PATH}.capital_gain_to_50_pct_org", year
                ),
            },
        }

    @staticmethod
    def _apply_ira_cohabitation(
        households: list[Household], situation: dict, member_indexes: list[list[int]], year: int,
    ) -> None:
        """IRA deduction limits figured as if separate filers lived together.

        PolicyEngine's cohabitating_spouses also changes Social Security
        taxability, so it is set only in a separate simulation, and its
        ira_219g_deductible_limit becomes an input of the main one. The input is
        one array for everyone, so every person gets that simulation's value.
        """
        if not any(household.ira_spouses_lived_together is not None for household in households):
            return
        ira_situation = deepcopy(situation)
        for index, household in enumerate(households):
            if household.ira_spouses_lived_together is not None:
                ira_situation["tax_units"][f"tax_unit_{index}"]["cohabitating_spouses"] = {
                    year: household.ira_spouses_lived_together,
                }
        limits = Simulation(situation=ira_situation).calculate("ira_219g_deductible_limit", year)
        for index, indexes in enumerate(member_indexes):
            for person_index, member_index in enumerate(indexes):
                situation["people"][f"p{index}_{person_index}"]["ira_219g_deductible_limit"] = {
                    year: float(limits[member_index]),
                }

    def payroll(self, request: PayrollRequest) -> list[dict]:
        return employer_payroll(request)

    def evaluate(self, households: list[Household], federal_adjustments: list[FederalAdjustment] | None = None) -> list[dict]:
        """Run one multi-household simulation and extract aligned tax results."""
        if not households:
            return []
        years = {household.year for household in households}
        if len(years) != 1:
            raise ValueError("multi-household simulations require one tax year")
        states = {household.state for household in households}
        if len(states) != 1:
            raise ValueError("multi-household simulations require one state")
        year = households[0].year
        situation, member_indexes = self._situation_many(households)
        self._apply_ira_cohabitation(households, situation, member_indexes, year)
        simulation = Simulation(situation=situation)

        filing_statuses = simulation.calculate("filing_status", year).decode_to_str()
        federal_breakdowns = self._federal_breakdowns(
            simulation, year, member_indexes
        )
        self_employment_taxes = simulation.calculate("self_employment_tax", year)
        additional_medicare_taxes = simulation.calculate(
            "additional_medicare_tax", year
        )
        payroll_wages = simulation.calculate("payroll_tax_gross_wages", year)
        # FICA on W-2 wages, both halves. Practice tools (S-corp analysis)
        # need these; they are not part of income_tax or SE tax.
        employee_payroll_taxes = (
            simulation.calculate("employee_social_security_tax", year)
            + simulation.calculate("employee_medicare_tax", year)
        )
        employer_payroll_taxes = (
            simulation.calculate("employer_social_security_tax", year)
            + simulation.calculate("employer_medicare_tax", year)
        )
        medicare_wages = [self._medicare_wages(household, payroll_wages, indexes)
                          for household, indexes in zip(households, member_indexes, strict=True)]
        if any(person.medicare_wages is not None for household in households for person in household.people):
            # Use PolicyEngine's Form 8959 formula, in isolation. Overriding
            # payroll wages in the main simulation would also change Social
            # Security/SE deductions and thus income-tax AGI.
            medicare_situation = deepcopy(situation)
            for index, household in enumerate(households):
                for person_index, person in enumerate(household.people):
                    medicare_situation["people"][f"p{index}_{person_index}"]["payroll_tax_gross_wages"] = {
                        year: medicare_wages[index][person.id],
                    }
            additional_medicare_taxes = Simulation(situation=medicare_situation).calculate(
                "additional_medicare_tax", year
            )
        federal = simulation.calculate("income_tax", year)
        # In the pinned PolicyEngine release the generic state aggregate bypasses
        # co_income_tax and omits co_amt. Use Colorado's complete formula;
        # do not add AMT generically, since other states already include it.
        state_tax_variable = (
            "co_income_tax" if households[0].state == "CO" else "state_income_tax"
        )
        state = simulation.calculate(state_tax_variable, year)
        agi = simulation.calculate("adjusted_gross_income", year)
        taxable_income = simulation.calculate("taxable_income", year)
        niit = simulation.calculate("net_investment_income_tax", year)
        amt = simulation.calculate("alternative_minimum_tax", year)
        amt_base = simulation.calculate("amt_base_tax", year)
        amt_capital_gains = simulation.calculate("amt_tax_including_cg", year)
        amt_part_iii = simulation.calculate("amt_part_iii_required", year)
        foreign_tax_credit = simulation.calculate("foreign_tax_credit_potential", year)
        state_amt = self._state_amt_many(
            simulation, households[0].state, year, len(households)
        )

        investment_income = simulation.calculate("net_investment_income", year)
        # Pub. 560 step 3: Schedule C profit less the deductible part of SE tax.
        pension_earned_income = simulation.calculate("self_employed_pension_earned_income", year)
        # Allowed amounts after the Pub. 560 and section 402(g) limits.
        pension_allowed = simulation.calculate("self_employed_pension_contributions", year)
        deferrals_allowed = simulation.calculate("traditional_401k_contributions", year)
        taxable_se_income = simulation.calculate("taxable_self_employment_income", year)
        taxable_social_security = simulation.calculate("tax_unit_taxable_social_security", year)
        # IRC 219(g): the deductible part of traditional IRA contributions.
        ira_deductions = simulation.calculate("traditional_ira_deduction", year)
        ira_magi = simulation.calculate("ira_219g_magi", year)
        results = []
        for index, breakdown in enumerate(federal_breakdowns):
            results.append({
                "federal": float(federal[index]), "state": float(state[index]),
                "agi": float(agi[index]), "taxable_income": float(taxable_income[index]),
                "niit": float(niit[index]), "amt": float(amt[index]), "state_amt": state_amt[index],
                "self_employment_tax": sum(float(self_employment_taxes[i]) for i in member_indexes[index]),
                "additional_medicare_tax": float(additional_medicare_taxes[index]),
                "medicare_wages_by_person": medicare_wages[index],
                "federal_breakdown": breakdown.model_dump(),
                "filing_status": str(filing_statuses[index]),
                "amt_base_tax": float(amt_base[index]),
                "amt_tax_including_cg": float(amt_capital_gains[index]),
                "amt_part_iii_required": bool(amt_part_iii[index]),
                "foreign_tax_credit": float(foreign_tax_credit[index]),
                "net_investment_income": float(investment_income[index]),
                "taxable_self_employment_income": sum(float(taxable_se_income[i]) for i in member_indexes[index]),
                "taxable_social_security": float(taxable_social_security[index]),
                "employee_payroll_tax": sum(float(employee_payroll_taxes[i]) for i in member_indexes[index]),
                "employer_payroll_tax": sum(float(employer_payroll_taxes[i]) for i in member_indexes[index]),
                "employer_payroll_tax_by_person": {
                    person.id: float(employer_payroll_taxes[i])
                    for person, i in zip(households[index].people, member_indexes[index], strict=True)
                },
                "pension_earned_income_by_person": {
                    person.id: float(pension_earned_income[i])
                    for person, i in zip(households[index].people, member_indexes[index], strict=True)
                },
                "self_employed_pension_by_person": {
                    person.id: float(pension_allowed[i])
                    for person, i in zip(households[index].people, member_indexes[index], strict=True)
                },
                "elective_deferrals_by_person": {
                    person.id: float(deferrals_allowed[i])
                    for person, i in zip(households[index].people, member_indexes[index], strict=True)
                },
                "ira_deduction_by_person": {
                    person.id: float(ira_deductions[i])
                    for person, i in zip(households[index].people, member_indexes[index], strict=True)
                },
                "ira_magi": float(ira_magi[index]),
            })
        if federal_adjustments is not None:
            if len(federal_adjustments) != len(households):
                raise ValueError("federal adjustments must align with households")
            credited_situation = deepcopy(situation)
            for index, adjustment in enumerate(federal_adjustments):
                unit = credited_situation["tax_units"][f"tax_unit_{index}"]
                unit["income_tax"] = {year: adjustment.income_tax}
                unit["income_tax_before_refundable_credits"] = {year: adjustment.tax_before_refundable_credits}
                unit["income_tax_capped_non_refundable_credits"] = {year: adjustment.non_refundable_credits}
            credited_simulation = Simulation(situation=credited_situation)
            credited_state = credited_simulation.calculate(state_tax_variable, year)
            credited_state_amt = self._state_amt_many(credited_simulation, households[0].state, year, len(households))
            for index, result in enumerate(results):
                result["state"] = float(credited_state[index])
                result["state_amt"] = credited_state_amt[index]
        return results















@lru_cache(maxsize=64)
def policyengine_planning_thresholds(
    year: int, filing_status: str
) -> tuple[tuple[FederalBracket, ...], tuple[IrmaaTier, ...]]:
    """Bracket tops and IRMAA bands for a filing status, straight from the parameters.

    Bracket thresholds are keyed by the engine's upper-case filing status; the
    IRMAA tables use the lower-case spelling. The top bracket's infinite
    threshold becomes a null ceiling.
    """
    root = Simulation(situation=_minimal_situation(year)).tax_benefit_system.parameters
    rates_node = _parameter_at_path(root, BRACKET_RATES_PATH)
    bracket_keys = sorted(rates_node.children, key=int)
    brackets: list[FederalBracket] = []
    for key in bracket_keys:
        rate = _parameter_value_at_path(root, f"{BRACKET_RATES_PATH}.{key}", year)
        ceiling = _parameter_value_at_path(
            root, f"{BRACKET_THRESHOLDS_PATH}.{key}.{filing_status}", year
        )
        brackets.append(
            FederalBracket(
                rate=rate,
                taxable_income_ceiling=None if ceiling == float("inf") else ceiling,
            )
        )

    status_key = filing_status.lower()
    part_b = _irmaa_bands(root, f"{IRMAA_PART_B_PATH}.{status_key}", year)
    part_d = _irmaa_bands(root, f"{IRMAA_PART_D_PATH}.{status_key}", year)
    tiers = tuple(
        IrmaaTier(
            magi_threshold=threshold,
            monthly_part_b=part_b.get(threshold, 0.0),
            monthly_part_d=part_d.get(threshold, 0.0),
        )
        for threshold in sorted(set(part_b) | set(part_d))
        if threshold > 0
    )
    return tuple(brackets), tiers


def _phase_out_parameters(root: Any, year: int, filing_status: str) -> dict:
    """Raw phase-out and rate-band parameters; the planning engine applies them."""
    value = lambda path: _parameter_value_at_path(root, path, year)  # noqa: E731
    salt_in_effect = bool(_parameter_at_path(root, f"{SALT_PHASE_OUT_PATH}.in_effect")(f"{year}-01-01"))
    senior_key = "joint" if filing_status == "JOINT" else "other"
    senior_scale = _parameter_at_path(root, f"{SENIOR_DEDUCTION_PATH}.phase_out_rate.{senior_key}")(f"{year}-01-01")
    ctc_scale = _parameter_at_path(root, CTC_BASE_AMOUNT_PATH)(f"{year}-01-01")
    # The senior deduction exists only in years that list it as a deduction.
    senior_in_effect = "additional_senior_deduction" in _parameter_at_path(
        root, STANDARD_DEDUCTION_EXTRAS_PATH
    )(f"{year}-01-01")
    return {
        "capital_gains_zero_rate_ceiling": value(f"{CAPITAL_GAINS_THRESHOLDS_PATH}.1.{filing_status}"),
        "capital_gains_top_rate_floor": value(f"{CAPITAL_GAINS_THRESHOLDS_PATH}.2.{filing_status}"),
        "qbi_phase_out_start": value(f"{QBI_PHASE_OUT_PATH}.start.{filing_status}"),
        "qbi_phase_out_length": value(f"{QBI_PHASE_OUT_PATH}.length.{filing_status}"),
        "ctc_child_amount": float(ctc_scale.amounts[0]),
        "ctc_child_age_limit": float(ctc_scale.thresholds[1]),
        "ctc_phase_out_threshold": value(f"{CTC_PHASE_OUT_PATH}.threshold.{filing_status}"),
        "ctc_phase_out_amount": value(f"{CTC_PHASE_OUT_PATH}.amount"),
        "ctc_phase_out_increment": value(f"{CTC_PHASE_OUT_PATH}.increment"),
        "salt_phase_out_in_effect": salt_in_effect,
        "salt_cap": value(f"{SALT_CAP_PATH}.{filing_status}"),
        "salt_phase_out_threshold": value(f"{SALT_PHASE_OUT_PATH}.threshold.{filing_status}"),
        "salt_phase_out_rate": value(f"{SALT_PHASE_OUT_PATH}.rate"),
        "salt_phase_out_floor": value(f"{SALT_PHASE_OUT_PATH}.floor.amount.{filing_status}"),
        "senior_deduction_amount": value(f"{SENIOR_DEDUCTION_PATH}.amount") if senior_in_effect else 0.0,
        "senior_deduction_phase_out_start": float(senior_scale.thresholds[-1]),
        "senior_deduction_phase_out_rate": float(senior_scale.rates[-1]),
        # Married-filing-separately filers cannot take the deduction; the
        # parameter has no value for them, so both figures are zero.
        **({
            "student_loan_phase_out_start": 0.0,
            "student_loan_phase_out_length": 0.0,
        } if filing_status == "SEPARATE" else {
            "student_loan_phase_out_start": value(f"{STUDENT_LOAN_REDUCTION_PATH}.start.{filing_status}"),
            "student_loan_phase_out_length": value(f"{STUDENT_LOAN_REDUCTION_PATH}.divisor.{filing_status}"),
        }),
        # Read at the instant: a separate filer's range starts at $0, which the
        # positive-only series helper would skip.
        **{
            key: float(_parameter_at_path(root, f"{IRA_PHASE_OUT_PATH}.{name}")(f"{year}-01-01"))
            for key, name in (
                ("ira_phase_out_start", f"start.{filing_status}"),
                ("ira_phase_out_width", f"width.{filing_status}"),
                ("ira_spouse_phase_out_start", "spouse_start"),
                ("ira_spouse_phase_out_width", "spouse_width"),
            )
        },
    }


def _retirement_limits(root: Any, year: int) -> dict:
    """Defined-contribution limits; the planning engine applies them per owner."""
    catch_up = _parameter_at_path(root, CATCH_UP_401K_PATH)(f"{year}-01-01")
    return {
        "elective_deferral_limit": _parameter_value_at_path(root, f"{RETIREMENT_LIMIT_PATH}.401k", year),
        "annual_additions_limit": _parameter_value_at_path(root, f"{RETIREMENT_LIMIT_PATH}.annual_additions", year),
        "profit_sharing_rate": _parameter_value_at_path(
            root, f"{RETIREMENT_LIMIT_PATH}.profit_sharing_deduction_rate", year
        ),
        "catch_up": [
            {"min_age": float(threshold), "amount": float(amount)}
            for threshold, amount in zip(catch_up.thresholds, catch_up.amounts, strict=True)
        ],
    }


def _irmaa_bands(root: Any, path: str, year: int) -> dict[float, float]:
    """MAGI threshold -> monthly surcharge for one IRMAA table at a year."""
    node = _parameter_at_path(root, path)
    # A bracket-style parameter evaluates to a tax scale with parallel
    # threshold/amount lists at the requested instant.
    scale = node(f"{year}-01-01")
    thresholds = getattr(scale, "thresholds", None)
    amounts = getattr(scale, "amounts", None)
    if thresholds is None or amounts is None:
        raise ValueError(f"PolicyEngine parameter {path} is not an IRMAA scale")
    result: dict[float, float] = {}
    for threshold, amount in zip(thresholds, amounts, strict=True):
        result[float(threshold)] = float(amount)
    return result


def employer_payroll(request: PayrollRequest) -> list[dict]:
    """Employer and employee payroll taxes for each worker of one employer.

    Each worker is a separate one-person household in the employer's state,
    which PolicyEngine uses as the work state for unemployment tax.
    """
    key = str(request.year)
    people, tax_units, households, marital_units = {}, {}, {}, {}
    for index, worker in enumerate(request.workers):
        person = f"w{index}"
        entry: dict = {"age": {key: 40}, "employment_income": {key: worker.wages}}
        if worker.state_unemployment_rate_override is not None:
            entry["employer_state_unemployment_tax_rate_override"] = {
                key: worker.state_unemployment_rate_override
            }
        people[person] = entry
        tax_units[f"tax_unit_{index}"] = {"members": [person]}
        households[f"household_{index}"] = {"members": [person], "state_name": {key: request.state}}
        marital_units[f"marital_unit_{index}"] = {"members": [person]}
    simulation = Simulation(situation={
        "people": people, "tax_units": tax_units,
        "households": households, "marital_units": marital_units,
    })
    values = {
        fact: simulation.calculate(variable, request.year)
        for fact, variable in PAYROLL_FACT_VARIABLES.items()
    }
    return [
        {fact: float(series[index]) for fact, series in values.items()}
        for index in range(len(request.workers))
    ]


def _minimal_situation(year: int) -> dict:
    key = str(year)
    return {
        "people": {"primary": {"age": {key: 40}}},
        "tax_units": {"tax_unit": {"members": ["primary"], "filing_status": {key: "SINGLE"}}},
        "households": {"household": {"members": ["primary"], "state_name": {key: "CA"}}},
        "marital_units": {"marital_unit": {"members": ["primary"]}},
    }


def _find_irs_uprating_parameter_path(root: Any) -> str | None:
    for path, node in _iter_parameter_nodes(root):
        path_text = ".".join(path)
        if not any(token in path_text for token in UPRATING_SOURCE_TOKENS):
            continue
        metadata = getattr(node, "metadata", {}) or {}
        uprating = metadata.get("uprating") if isinstance(metadata, dict) else None
        if isinstance(uprating, str) and "gov.irs" in uprating:
            return uprating

    for path, node in _iter_parameter_nodes(root):
        path_text = ".".join(path)
        if "gov.irs" not in path_text or "uprating" not in path_text:
            continue
        if len(_numeric_parameter_series(node)) >= 2:
            return path_text
    return None


def _iter_parameter_nodes(node: Any, path: tuple[str, ...] = ()):
    yield path, node
    children = getattr(node, "children", None)
    if not isinstance(children, dict):
        return
    for name, child in children.items():
        yield from _iter_parameter_nodes(child, (*path, str(name)))


def _parameter_at_path(root: Any, path: str) -> Any:
    node = root
    for part in path.split("."):
        children = getattr(node, "children", None)
        if not isinstance(children, dict) or part not in children:
            raise ValueError(f"PolicyEngine parameter {path} could not be resolved")
        node = children[part]
    return node


def _parameter_value_at_path(root: Any, path: str, year: int) -> float:
    series = _numeric_parameter_series(_parameter_at_path(root, path))
    value = next((value for instant_year, value in reversed(series) if instant_year <= year), None)
    if value is None:
        raise ValueError(f"PolicyEngine parameter {path} has no value at or before {year}")
    return value


def _numeric_parameter_series(parameter: Any) -> list[tuple[int, float]]:
    values = getattr(parameter, "values_list", None)
    if values is None or isinstance(values, (str, bytes)):
        return []
    series: list[tuple[int, float]] = []
    for value_at_instant in values:
        instant = getattr(value_at_instant, "instant_str", None)
        if not isinstance(instant, str) or len(instant) < 4:
            continue
        try:
            year = int(instant[:4])
            value = float(getattr(value_at_instant, "value"))
        except (TypeError, ValueError):
            continue
        if value > 0:
            series.append((year, value))
    return sorted(series)
