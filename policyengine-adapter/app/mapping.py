"""Neutral household input mapping and normalized PolicyEngine output fields."""
from __future__ import annotations
from typing import TYPE_CHECKING
from app.schemas import MAX_QUALIFIED_BUSINESSES, Household, Person, FederalBreakdown
if TYPE_CHECKING:
    from policyengine_us import Simulation

POLICYENGINE_AMT_NON_AGI_INPUT = "amt_non_agi_income"

# Jalada-registered tax-unit input (see calculation.py): cash carried in from
# earlier years, which must not count toward the non-itemizer cash deduction.
CHARITABLE_CASH_CARRYOVER_INPUT = "jalada_charitable_cash_carryover"

# Jalada-registered person inputs (see calculation.py): one slot per separately
# priced section 199A business.
QBI_BY_BUSINESS_INPUT = "jalada_qbi_by_business"
QBI_BUSINESS_SLOTS = MAX_QUALIFIED_BUSINESSES
QBI_BUSINESS_FIELDS = ("income", "w2_wages", "unadjusted_basis_qualified_property", "is_sstb")


def qbi_business_input(slot: int, field: str) -> str:
    return f"jalada_qbi_business_{slot}_{field}"

PERSON_FIELD_TO_VARIABLE = {
    "is_blind": "is_blind",
    "employment_income": "employment_income",
    "self_employment_income": "self_employment_income",
    "s_corp_shareholder_medicare_wages": "s_corp_shareholder_medicare_wages",
    "partnership_s_corp_income": "partnership_s_corp_income",
    "rental_income": "rental_income",
    "farm_income": "farm_income",
    "taxable_interest": "taxable_interest_income",
    "tax_exempt_interest": "tax_exempt_interest_income",
    "qualified_dividends": "qualified_dividend_income",
    "ordinary_dividends": "non_qualified_dividend_income",
    "long_term_capital_gains": "long_term_capital_gains",
    "short_term_capital_gains": "short_term_capital_gains",
    "ira_distributions": "taxable_ira_distributions",
    "pension_income": "taxable_pension_income",
    "social_security": "social_security_retirement",
    "unemployment_compensation": "unemployment_compensation",
    "alimony_income": "alimony_income",
    "other_income": "miscellaneous_income",
    "traditional_ira_contributions": "traditional_ira_contributions",
    "self_employed_health_insurance_premiums": "self_employed_health_insurance_premiums",
    "self_employed_pension_contributions": "self_employed_pension_contributions_desired",
    "traditional_401k_contributions": "traditional_401k_contributions_desired",
    "alimony_expense": "alimony_expense",
    "charitable_cash_donations": "charitable_cash_donations",
    "charitable_non_cash_donations": "charitable_non_cash_donations",
    "charitable_appreciated_property_donations": "charitable_capital_gain_donations",
    # policyengine-us derives mortgage_interest from deductible + non-deductible
    # interest; home_mortgage_interest is the input the deduction reads.
    "mortgage_interest": "home_mortgage_interest",
    "real_estate_taxes": "real_estate_taxes",
    "investment_interest_expense": "investment_interest_expense",
    "casualty_loss": "casualty_loss",
    "student_loan_interest": "student_loan_interest",
    "business_is_sstb": "business_is_sstb",
    "w2_wages_from_qualified_business": "w2_wages_from_qualified_business",
    "unadjusted_basis_qualified_property": "unadjusted_basis_qualified_property",
}


# Set explicitly (true or false) when supplied; see Person.ira_active_participant.
IRA_ACTIVE_PARTICIPANT_INPUT = "ira_active_participant"


def inferred_ira_active_participant(person: Person) -> bool:
    """PolicyEngine's own default for a person who supplies no coverage value."""
    return person.traditional_401k_contributions > 0 or person.self_employed_pension_contributions > 0


TAX_UNIT_FIELD_TO_VARIABLE = {
    "health_savings_account_ald": "health_savings_account_ald",
}


class HouseholdMapping:
    @staticmethod
    def _medicare_wages(household: Household, payroll_wages, indexes: list[int]) -> dict[str, float]:
        return {
            person.id: person.medicare_wages if person.medicare_wages is not None else float(payroll_wages[index])
            for person, index in zip(household.people, indexes, strict=True)
        }


    @staticmethod
    def _federal_breakdowns(
        simulation: Simulation,
        year: int,
        member_indexes: list[list[int]],
    ) -> list[FederalBreakdown]:
        """Extract one federal waterfall per tax unit from a multi-household run."""

        def values(variable: str):
            return simulation.calculate(variable, year)

        gross_income = simulation.calculate("irs_gross_income", year)
        adjustments = values("above_the_line_deductions")
        standard_deduction = values("standard_deduction")
        basic_standard_deduction = values("basic_standard_deduction")
        additional_standard_deduction = values("additional_standard_deduction")
        senior_deduction = values("additional_senior_deduction")
        itemized_deductions = values("taxable_income_deductions_if_itemizing")
        deductions_applied = values("taxable_income_deductions")
        qbi_deduction = values("qualified_business_income_deduction")
        itemizing = values("tax_unit_itemizes")
        ordinary_tax = values("income_tax_main_rates")
        capital_gains_tax = values("capital_gains_tax")
        tax_before_credits = values("income_tax_before_credits")
        non_refundable_credits = values("income_tax_capped_non_refundable_credits")
        tax_before_refundable_credits = values("income_tax_before_refundable_credits")
        refundable_credits = values("income_tax_refundable_credits")

        return [
            FederalBreakdown(
                total_income=sum(
                    float(gross_income[person_index])
                    for person_index in household_member_indexes
                ),
                adjustments=float(adjustments[index]),
                standard_deduction=float(standard_deduction[index]),
                basic_standard_deduction=float(basic_standard_deduction[index]),
                additional_standard_deduction=float(
                    additional_standard_deduction[index]
                ),
                senior_deduction=float(senior_deduction[index]),
                itemized_deductions=float(itemized_deductions[index]),
                deductions_applied=float(deductions_applied[index]),
                qbi_deduction=float(qbi_deduction[index]),
                itemizing=bool(itemizing[index]),
                ordinary_tax=float(ordinary_tax[index]),
                capital_gains_tax=float(capital_gains_tax[index]),
                tax_before_credits=float(tax_before_credits[index]),
                non_refundable_credits=float(non_refundable_credits[index]),
                tax_before_refundable_credits=float(
                    tax_before_refundable_credits[index]
                ),
                refundable_credits=float(refundable_credits[index]),
            )
            for index, household_member_indexes in enumerate(member_indexes)
        ]


    @staticmethod
    def _state_amt_many(
        simulation: Simulation, state: str, year: int, count: int
    ) -> list[float]:
        name = f"{state.lower()}_amt"
        if name not in simulation.tax_benefit_system.variables:
            return [0.0] * count
        values = simulation.calculate(name, year)
        return [float(values[index]) for index in range(count)]


    def _situation(self, household: Household) -> dict:
        """Map the neutral household schema onto a policyengine-us situation dict."""
        year = str(household.year)
        people: dict[str, dict] = {}
        for person in household.people:
            people[person.id] = self._person_entry(person, year)

        self._add_charitable_carryovers(household, people, year)

        member_ids = [person.id for person in household.people]
        tax_unit: dict = {"members": member_ids}
        if household.charitable_carryover_cash:
            tax_unit[CHARITABLE_CASH_CARRYOVER_INPUT] = {year: household.charitable_carryover_cash}
        iso_exercise_spread = sum(person.iso_exercise_spread for person in household.people)
        if iso_exercise_spread > 0:
            tax_unit[POLICYENGINE_AMT_NON_AGI_INPUT] = {year: iso_exercise_spread}
        if household.filing_status is not None:
            tax_unit["filing_status"] = {year: household.filing_status}
        if household.adjustments_to_income:
            tax_unit["above_the_line_deductions"] = {
                year: household.adjustments_to_income
            }
        if household.itemized_deductions:
            # Override the itemized-COMPONENTS subtotal (policyengine_us's
            # itemized_taxable_income_deductions), not the full if-itemizing
            # deduction stack (taxable_income_deductions_if_itemizing). The
            # engine's gov.irs.deductions.deductions_if_itemizing parameter
            # sums itemized_taxable_income_deductions with QBI, wagering-loss,
            # and the 2025-2028 OBBBA add-ons (additional_senior_deduction,
            # tip_income_deduction, overtime_income_deduction,
            # auto_loan_interest_deduction) — setting the override here lets
            # those statutory add-ons still layer on top instead of being
            # replaced wholesale. tax_unit_itemizes also reads this same
            # components variable when comparing against standard_deduction,
            # so the std-vs-itemized election still excludes those add-ons,
            # matching policyengine_us's own itemize/standard comparison.
            tax_unit["itemized_taxable_income_deductions"] = {
                year: household.itemized_deductions
            }
        if household.medical_expenses:
            tax_unit["itemized_medical_expenses"] = {year: household.medical_expenses}
        for field, variable in TAX_UNIT_FIELD_TO_VARIABLE.items():
            value = getattr(household, field)
            if value:
                tax_unit[variable] = {year: value}

        situation = {
            "people": people,
            "tax_units": {"tax_unit": tax_unit},
            "households": {
                "household": {
                    "members": member_ids,
                    "state_name": {year: household.state},
                }
            },
            "marital_units": self._marital_units(household),
        }
        return situation


    def _situation_many(
        self, households: list[Household]
    ) -> tuple[dict, list[list[int]]]:
        """Map household copies into one policyengine-us situation."""
        people: dict[str, dict] = {}
        tax_units: dict[str, dict] = {}
        household_entries: dict[str, dict] = {}
        marital_units: dict[str, dict] = {}
        member_indexes: list[list[int]] = []
        next_person_index = 0

        # PolicyEngine stores a supplied input as one array for everyone in the
        # simulation and defaults the omitted rows to false, so once any person
        # supplies IRA coverage every person must carry an explicit value.
        explicit_coverage = any(
            person.ira_active_participant is not None
            for household in households for person in household.people
        )
        for household_index, household in enumerate(households):
            single = self._situation(household)
            if explicit_coverage:
                for person in household.people:
                    single["people"][person.id][IRA_ACTIVE_PARTICIPANT_INPUT] = {
                        str(household.year): person.ira_active_participant
                        if person.ira_active_participant is not None
                        else inferred_ira_active_participant(person)
                    }
            id_map: dict[str, str] = {}
            indexes: list[int] = []
            for person_index, person in enumerate(household.people):
                remapped_id = f"p{household_index}_{person_index}"
                id_map[person.id] = remapped_id
                people[remapped_id] = single["people"][person.id]
                indexes.append(next_person_index)
                next_person_index += 1
            member_indexes.append(indexes)

            tax_unit = dict(next(iter(single["tax_units"].values())))
            tax_unit["members"] = [
                id_map[member_id] for member_id in tax_unit["members"]
            ]
            tax_units[f"tax_unit_{household_index}"] = tax_unit

            household_entry = dict(next(iter(single["households"].values())))
            household_entry["members"] = [
                id_map[member_id] for member_id in household_entry["members"]
            ]
            household_entries[f"household_{household_index}"] = household_entry

            for unit_index, unit in enumerate(single["marital_units"].values()):
                remapped_unit = dict(unit)
                remapped_unit["members"] = [
                    id_map[member_id] for member_id in unit["members"]
                ]
                marital_units[
                    f"marital_unit_{household_index}_{unit_index}"
                ] = remapped_unit

        return (
            {
                "people": people,
                "tax_units": tax_units,
                "households": household_entries,
                "marital_units": marital_units,
            },
            member_indexes,
        )


    def _person_entry(self, person: Person, year: str) -> dict:
        entry: dict = {"age": {year: person.age}}
        for field, variable in PERSON_FIELD_TO_VARIABLE.items():
            value = getattr(person, field)
            if isinstance(value, bool):
                if value:
                    entry[variable] = {year: value}
            elif value:
                entry[variable] = {year: value}
        if person.qualified_businesses:
            entry[QBI_BY_BUSINESS_INPUT] = {year: True}
            for slot, business in enumerate(person.qualified_businesses):
                for field in QBI_BUSINESS_FIELDS:
                    value = getattr(business, field)
                    if value:
                        entry[qbi_business_input(slot, field)] = {year: value}
        return entry


    @staticmethod
    def _add_charitable_carryovers(household: Household, people: dict[str, dict], year: str) -> None:
        """Carried-in gifts are deducted under the same AGI limits as current gifts."""
        primary = next(person for person in household.people if person.role == "primary")
        entry = people[primary.id]
        _add_amount(entry, "charitable_cash_donations", year, household.charitable_carryover_cash)
        _add_amount(entry, "charitable_non_cash_donations", year, household.charitable_carryover_non_cash)
        _add_amount(
            entry, "charitable_capital_gain_donations", year,
            household.charitable_carryover_appreciated_property,
        )


    def _marital_units(self, household: Household) -> dict:
        """Adults share one marital unit; each dependent gets its own, matching
        how the PolicyEngine household builder groups members."""
        adults = [p.id for p in household.people if p.role in ("primary", "spouse")]
        units: dict[str, dict] = {"marital_unit": {"members": adults}}
        for person in household.people:
            if person.role == "dependent":
                units[f"{person.id}_marital_unit"] = {"members": [person.id]}
        return units


def _add_amount(entry: dict, variable: str, year: str, amount: float) -> None:
    if amount:
        entry[variable] = {year: entry.get(variable, {}).get(year, 0.0) + amount}
