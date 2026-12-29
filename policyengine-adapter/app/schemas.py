"""Versioned, identifier-free calculation protocol for the isolated adapter."""
from __future__ import annotations
from typing import Literal, Optional
from pydantic import BaseModel, ConfigDict, Field, model_validator

FilingStatus = Literal[
    "SINGLE",
    "JOINT",
    "SEPARATE",
    "HEAD_OF_HOUSEHOLD",
    "SURVIVING_SPOUSE",
]


PersonRole = Literal["primary", "spouse", "dependent"]


# The public backend bounds each input at 1e12. Its supported Roth addition
# can double one amount, and its marginal calculation adds another $1,000.
MAX_ABSOLUTE_MONEY_AMOUNT = 2_000_000_001_000
MAX_FEDERAL_ADJUSTMENT = 1_000_000_000_000_000_000
# Separately priced section 199A businesses per person.
MAX_QUALIFIED_BUSINESSES = 8


class QualifiedBusiness(BaseModel):
    """One trade or business that the section 199A deduction prices on its own.

    `income` is the business's net income or loss before the person-level
    deductions (deductible part of SE tax, SE health insurance, SE retirement
    plan), which the engine spreads over the profitable businesses. The same
    income must also be in the person's income fields (for example
    `partnership_s_corp_income` or `self_employment_income`); this entry only
    gives it its own W-2 wage and UBIA limit.
    """

    model_config = ConfigDict(allow_inf_nan=False, extra="forbid")

    income: float
    w2_wages: float = Field(default=0.0, ge=0)
    unadjusted_basis_qualified_property: float = Field(default=0.0, ge=0)
    is_sstb: bool = False

    @model_validator(mode="after")
    def validate_amount_bounds(self) -> "QualifiedBusiness":
        _reject_extreme_amounts(self, excluded=set())
        return self


class Person(BaseModel):
    """One household member with structured annual income amounts in dollars."""

    model_config = ConfigDict(allow_inf_nan=False, extra="forbid")

    id: str = Field(pattern=r"^p[0-9]{1,2}$")
    age: int = Field(ge=0, le=120)
    role: PersonRole = "primary"
    is_blind: bool = False
    employment_income: float = Field(default=0.0, ge=0)
    medicare_wages: Optional[float] = Field(
        default=None, ge=0,
        description="Annual Medicare wages (W-2 box 5), only for Additional Medicare Tax. "
        "When omitted, use modeled payroll wages. Does not replace income-tax wages.",
    )
    self_employment_income: float = Field(
        default=0.0, description="Schedule C net profit; losses are allowed."
    )
    s_corp_shareholder_medicare_wages: float = Field(
        default=0.0,
        ge=0,
        description="W-2 box 5 wages from an S corporation where the person owns more than 2%. "
        "Part of employment_income, not added to it. Gives the SE health insurance "
        "deduction its earned-income limit (Form 7206 line 11).",
    )
    partnership_s_corp_income: float = Field(
        default=0.0, description="Partnership/S-corp K-1 income; losses are allowed."
    )
    rental_income: float = Field(
        default=0.0, description="Schedule E rental income; losses are allowed."
    )
    farm_income: float = Field(default=0.0, description="Farm income; losses are allowed.")
    taxable_interest: float = Field(default=0.0, ge=0)
    tax_exempt_interest: float = Field(
        default=0.0,
        ge=0,
        description="Affects Social Security taxability even though excluded from AGI.",
    )
    qualified_dividends: float = Field(default=0.0, ge=0)
    ordinary_dividends: float = Field(default=0.0, ge=0, description="Non-qualified dividends.")
    long_term_capital_gains: float = Field(
        default=0.0, description="Capital gains; negative values (losses) allowed."
    )
    short_term_capital_gains: float = Field(
        default=0.0, description="Capital gains; negative values (losses) allowed."
    )
    ira_distributions: float = Field(default=0.0, ge=0, description="Taxable IRA distributions.")
    pension_income: float = Field(default=0.0, ge=0, description="Taxable pension income.")
    social_security: float = Field(
        default=0.0, ge=0, description="Social Security retirement benefits."
    )
    unemployment_compensation: float = Field(default=0.0, ge=0)
    alimony_income: float = Field(default=0.0, ge=0)
    other_income: float = Field(
        default=0.0,
        ge=0,
        description="Hobby or other ordinary income not subject to self-employment tax.",
    )
    iso_exercise_spread: float = Field(
        default=0.0,
        ge=0,
        description=(
            "Incentive stock option bargain element (FMV minus strike at exercise) "
            "for shares NOT sold in the exercise year; an AMT preference item "
            "excluded from regular taxable income."
        ),
    )
    # Above-the-line adjustment inputs.
    traditional_ira_contributions: float = Field(default=0.0, ge=0)
    ira_active_participant: Optional[bool] = Field(
        default=None,
        description="Active participant in a workplace retirement plan (IRC 219(g)(5)) for "
        "the traditional IRA deduction phase-out. When omitted, PolicyEngine infers it from "
        "401(k) and self-employed plan contributions. When any person in a request sets it, "
        "every person without a value gets that inferred value explicitly.",
    )
    self_employed_health_insurance_premiums: float = Field(default=0.0, ge=0)
    # Desired SEP or solo 401(k) contribution; the engine caps it at the legal limit.
    self_employed_pension_contributions: float = Field(default=0.0, ge=0)
    traditional_401k_contributions: float = Field(
        default=0.0, ge=0,
        description="Desired pre-tax 401(k) elective deferrals (W-2 box 12 code D). PolicyEngine "
        "subtracts the allowed deferral from employment_income, so send employment_income "
        "gross of it. Capped at the section 402(g) limit with catch-up.",
    )
    alimony_expense: float = Field(default=0.0, ge=0)
    # Deduction inputs. The engine decides standard vs itemized and applies the
    # statutory limits (SALT cap, medical AGI floor, student-loan ALD cap, ...).
    charitable_cash_donations: float = Field(default=0.0, ge=0)
    charitable_non_cash_donations: float = Field(default=0.0, ge=0)
    charitable_appreciated_property_donations: float = Field(
        default=0.0,
        ge=0,
        description="Fair market value of long-term appreciated property (e.g. stock) given to "
        "a public charity; deductible up to 30% of AGI (IRC 170(b)(1)(C)(i)).",
    )
    mortgage_interest: float = Field(default=0.0, ge=0, description="Home mortgage interest paid.")
    real_estate_taxes: float = Field(default=0.0, ge=0, description="Property taxes paid (SALT).")
    investment_interest_expense: float = Field(default=0.0, ge=0)
    casualty_loss: float = Field(default=0.0, ge=0)
    student_loan_interest: float = Field(default=0.0, ge=0)
    business_is_sstb: bool = False
    w2_wages_from_qualified_business: float = Field(default=0.0, ge=0)
    unadjusted_basis_qualified_property: float = Field(
        default=0.0, ge=0, description="UBIA of qualified property for the section 199A limit."
    )
    qualified_businesses: list[QualifiedBusiness] = Field(
        default_factory=list,
        max_length=MAX_QUALIFIED_BUSINESSES,
        description="Businesses that get their own section 199A W-2 wage and UBIA limit. "
        "Qualified income not listed here stays in one pool that uses the person-level "
        "W-2 wages, UBIA, and SSTB flag.",
    )

    @model_validator(mode="after")
    def validate_amount_bounds(self) -> "Person":
        _reject_extreme_amounts(self, excluded={"age"})
        return self


class Household(BaseModel):
    """A single tax household for one tax year in one state."""

    model_config = ConfigDict(allow_inf_nan=False, extra="forbid")

    year: int = Field(ge=2021, le=2035)
    state: str = Field(pattern=r"^[A-Z]{2}$", description="Two-letter state code, e.g. CA.")
    filing_status: Optional[FilingStatus] = Field(
        default=None,
        description="Optional override; derived from household composition when omitted.",
    )
    ira_spouses_lived_together: Optional[bool] = Field(
        default=None,
        description="For the IRC 219(g) IRA deduction limit only: separate filers who lived "
        "with their spouse at some time in the year use the separate range (219(g)(4)). "
        "Social Security taxability and every other figure keep PolicyEngine's default.",
    )
    medical_expenses: float = Field(
        default=0.0,
        ge=0,
        description="Tax-unit medical & dental expenses before the AGI floor.",
    )
    health_savings_account_ald: float = Field(
        default=0.0,
        ge=0,
        description="Tax-unit HSA above-the-line deduction.",
    )
    adjustments_to_income: float = Field(
        default=0.0,
        ge=0,
        description="Advisor-supplied aggregate above-the-line deductions. Do not combine "
        "with component adjustment inputs or any self-employment/QBI household inputs; "
        "supply component adjustment inputs instead.",
    )
    itemized_deductions: float = Field(
        default=0.0,
        ge=0,
        description="Advisor-supplied aggregate itemized deductions after statutory limits "
        "(e.g. the SALT cap), covering only the itemized components: mortgage interest, "
        "SALT, charitable, medical-above-floor, casualty, and investment interest expense. "
        "Do not combine with component itemized-deduction inputs or any self-employment/QBI "
        "household inputs; supply component deduction inputs instead. The engine still adds "
        "its own statutory deductions on top of this override — including the additional "
        "senior deduction for 2025-2028 filers 65+ (subject to the MAGI phase-out) — and "
        "still uses this override (before those add-ons) to decide standard vs. itemized, so "
        "do not include the senior deduction or QBI in this figure.",
    )
    charitable_carryover_cash: float = Field(
        default=0.0, ge=0, description="Unused cash gifts carried in from earlier years (60% limit)."
    )
    charitable_carryover_non_cash: float = Field(
        default=0.0, ge=0, description="Unused non-cash gifts carried in from earlier years (50% limit)."
    )
    charitable_carryover_appreciated_property: float = Field(
        default=0.0,
        ge=0,
        description="Unused appreciated-property gifts carried in from earlier years (30% limit).",
    )
    people: list[Person] = Field(min_length=1, max_length=32)

    @model_validator(mode="after")
    def validate_composition(self) -> "Household":
        _reject_extreme_amounts(self, excluded={"year"})
        ids = [person.id for person in self.people]
        if len(set(ids)) != len(ids):
            raise ValueError("person ids must be unique")
        primaries = [p for p in self.people if p.role == "primary"]
        if len(primaries) != 1:
            raise ValueError("exactly one person must have role 'primary'")
        spouses = [p for p in self.people if p.role == "spouse"]
        if len(spouses) > 1:
            raise ValueError("at most one person may have role 'spouse'")
        component_adjustments = self.health_savings_account_ald or any(
            p.traditional_ira_contributions
            or p.self_employed_health_insurance_premiums
            or p.self_employed_pension_contributions
            or p.alimony_expense
            or p.student_loan_interest
            for p in self.people
        )
        if self.adjustments_to_income and component_adjustments:
            raise ValueError(
                "adjustments_to_income cannot be combined with component adjustment inputs"
            )
        law_derived_deduction_inputs = []
        for person in self.people:
            for field_name in (
                "w2_wages_from_qualified_business",
                "unadjusted_basis_qualified_property",
            ):
                if getattr(person, field_name) > 0:
                    law_derived_deduction_inputs.append(field_name)
            if person.qualified_businesses:
                law_derived_deduction_inputs.append("qualified_businesses")
            for field_name in (
                "self_employment_income",
                "partnership_s_corp_income",
                "farm_income",
                "rental_income",
            ):
                if getattr(person, field_name) != 0:
                    law_derived_deduction_inputs.append(field_name)
            if person.business_is_sstb:
                law_derived_deduction_inputs.append("business_is_sstb")
        if self.adjustments_to_income and law_derived_deduction_inputs:
            inputs = ", ".join(sorted(set(law_derived_deduction_inputs)))
            raise ValueError(
                f"adjustments_to_income cannot be combined with {inputs}; "
                "supply component adjustment/deduction inputs instead; aggregate overrides "
                "would drop the derived self-employment-tax deduction and QBI deduction"
            )
        component_itemized = (
            self.medical_expenses
            or self.charitable_carryover_cash
            or self.charitable_carryover_non_cash
            or self.charitable_carryover_appreciated_property
        ) or any(
            p.charitable_cash_donations
            or p.charitable_non_cash_donations
            or p.charitable_appreciated_property_donations
            or p.mortgage_interest
            or p.real_estate_taxes
            or p.investment_interest_expense
            or p.casualty_loss
            for p in self.people
        )
        if self.itemized_deductions and component_itemized:
            raise ValueError(
                "itemized_deductions cannot be combined with component itemized inputs"
            )
        if self.itemized_deductions and law_derived_deduction_inputs:
            inputs = ", ".join(sorted(set(law_derived_deduction_inputs)))
            raise ValueError(
                f"itemized_deductions cannot be combined with {inputs}; "
                "supply component adjustment/deduction inputs instead; aggregate overrides "
                "would drop the derived self-employment-tax deduction and QBI deduction"
            )
        return self


def _reject_extreme_amounts(model: BaseModel, *, excluded: set[str]) -> None:
    for field_name in type(model).model_fields:
        if field_name in excluded:
            continue
        value = getattr(model, field_name)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            if abs(value) > MAX_ABSOLUTE_MONEY_AMOUNT:
                raise ValueError(
                    f"{field_name} exceeds the supported planning amount bound"
                )


class FederalBracket(BaseModel):
    """One ordinary-income bracket; the top bracket has no ceiling."""

    rate: float
    taxable_income_ceiling: Optional[float] = None


class IrmaaTier(BaseModel):
    """One Medicare IRMAA band, keyed by the first MAGI dollar that pays it."""

    magi_threshold: float
    monthly_part_b: float
    monthly_part_d: float


class FederalBreakdown(BaseModel):
    """Form-1040-style federal waterfall so every result is verifiable.

    Reconciles exactly: federal_liability = tax_before_refundable_credits -
    refundable_credits, where tax_before_refundable_credits = tax_before_credits
    + other taxes (NIIT, recapture, penalties) - non_refundable_credits.
    """

    total_income: float
    adjustments: float = Field(description="Above-the-line deductions subtracted to reach AGI.")
    standard_deduction: float
    basic_standard_deduction: float = Field(
        default=0.0,
        description="Base standard deduction for the filing status before age/blind additions.",
    )
    additional_standard_deduction: float = Field(
        default=0.0,
        description="Age-65+/blind additional standard deduction included in standard_deduction.",
    )
    senior_deduction: float = Field(
        default=0.0,
        description=(
            "OBBBA additional senior deduction (2025-2028) after its MAGI phase-out; "
            "stacks on the standard or itemized deduction inside deductions_applied."
        ),
    )
    itemized_deductions: float
    deductions_applied: float = Field(
        description="Deductions actually subtracted from AGI (greater of standard/itemized + QBI)."
    )
    qbi_deduction: float
    itemizing: bool
    ordinary_tax: float = Field(description="Bracket tax on ordinary taxable income.")
    capital_gains_tax: float = Field(description="Preferential-rate tax on qualified gains/dividends.")
    tax_before_credits: float = Field(description="ordinary_tax + capital_gains_tax + AMT.")
    non_refundable_credits: float = Field(description="Capped at tax owed.")
    tax_before_refundable_credits: float
    refundable_credits: float


class FederalAdjustment(BaseModel):
    """Externally computed federal outputs needed by state-law dependencies."""
    model_config = ConfigDict(allow_inf_nan=False, extra="forbid")
    income_tax: float = Field(ge=-MAX_FEDERAL_ADJUSTMENT, le=MAX_FEDERAL_ADJUSTMENT)
    tax_before_refundable_credits: float = Field(ge=-MAX_FEDERAL_ADJUSTMENT, le=MAX_FEDERAL_ADJUSTMENT)
    non_refundable_credits: float = Field(ge=0, le=MAX_FEDERAL_ADJUSTMENT)


class EvaluationRequest(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False, extra="forbid")
    households: list[Household] = Field(min_length=1, max_length=200)
    federal_adjustments: list[FederalAdjustment] | None = Field(default=None, max_length=200)

    @model_validator(mode="after")
    def validate_batch(self) -> "EvaluationRequest":
        if len({h.year for h in self.households}) != 1 or len({h.state for h in self.households}) != 1:
            raise ValueError("evaluation requires one tax year and one state")
        if self.federal_adjustments is not None and len(self.federal_adjustments) != len(self.households):
            raise ValueError("federal adjustments must align with households")
        return self


class NormalizedModel(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False, extra="forbid", strict=True)


class FrozenThresholds(NormalizedModel):
    niit_threshold: float
    niit_rate: float
    additional_medicare_exclusion: float
    additional_medicare_rate: float
    parameter_paths: list[str]


class NormalizedBracket(FederalBracket):
    model_config = ConfigDict(allow_inf_nan=False, extra="forbid", strict=True)


class NormalizedIrmaaTier(IrmaaTier):
    model_config = ConfigDict(allow_inf_nan=False, extra="forbid", strict=True)


class DeductionLimits(NormalizedModel):
    """Statutory limits the planning engine needs to carry unused amounts forward."""

    capital_loss_limit: float
    charitable_ceiling_all: float
    charitable_ceiling_non_cash: float
    charitable_ceiling_appreciated_property: float


class PhaseOutParameters(NormalizedModel):
    """Statutory phase-out and rate-band inputs for the planning phase-out list."""

    capital_gains_zero_rate_ceiling: float
    capital_gains_top_rate_floor: float
    qbi_phase_out_start: float
    qbi_phase_out_length: float
    ctc_child_amount: float
    ctc_child_age_limit: float
    ctc_phase_out_threshold: float
    ctc_phase_out_amount: float
    ctc_phase_out_increment: float
    salt_phase_out_in_effect: bool
    salt_cap: float
    salt_phase_out_threshold: float
    salt_phase_out_rate: float
    salt_phase_out_floor: float
    senior_deduction_amount: float
    senior_deduction_phase_out_start: float
    senior_deduction_phase_out_rate: float
    student_loan_phase_out_start: float
    student_loan_phase_out_length: float
    # IRC 219(g) traditional IRA deduction phase-out for an active participant,
    # and for a joint filer who is not one but whose spouse is.
    ira_phase_out_start: float
    ira_phase_out_width: float
    ira_spouse_phase_out_start: float
    ira_spouse_phase_out_width: float


class CatchUpBand(NormalizedModel):
    """The 401(k) catch-up amount for participants this age or older."""

    min_age: float
    amount: float


class RetirementLimits(NormalizedModel):
    """Defined-contribution limits the planning engine applies to owner plans."""

    elective_deferral_limit: float = Field(description="Section 402(g) limit before catch-up.")
    annual_additions_limit: float = Field(description="Section 415(c) dollar limit.")
    profit_sharing_rate: float = Field(description="Section 404(a)(3) employer deduction rate.")
    catch_up: list[CatchUpBand]


class QbiLimits(NormalizedModel):
    """Section 199A deduction rate and W-2 wage and UBIA limit rates."""

    deduction_rate: float
    w2_wage_rate: float
    w2_wage_alt_rate: float
    ubia_rate: float


class ParametersResponse(NormalizedModel):
    federal_brackets: list[NormalizedBracket]
    irmaa_tiers: list[NormalizedIrmaaTier]
    frozen_thresholds: FrozenThresholds
    phase_outs: PhaseOutParameters
    deduction_limits: DeductionLimits
    retirement: RetirementLimits
    qbi_limits: QbiLimits


class PayrollWorker(BaseModel):
    """One worker's annual wages paid by one employer."""

    model_config = ConfigDict(allow_inf_nan=False, extra="forbid")

    wages: float = Field(ge=0, le=MAX_ABSOLUTE_MONEY_AMOUNT)
    state_unemployment_rate_override: Optional[float] = Field(
        default=None, ge=0, le=1,
        description="Employer-specific state unemployment rate; the state default when omitted.",
    )


class PayrollRequest(BaseModel):
    """Employer payroll taxes for workers of one employer in one state and year."""

    model_config = ConfigDict(allow_inf_nan=False, extra="forbid")

    year: int = Field(ge=2021, le=2035)
    state: str = Field(pattern=r"^[A-Z]{2}$")
    workers: list[PayrollWorker] = Field(min_length=1, max_length=200)


class PayrollFacts(NormalizedModel):
    employer_social_security: float
    employer_medicare: float
    employer_federal_unemployment: float
    federal_unemployment_rate: float
    employer_state_unemployment: float
    state_unemployment_rate: float
    state_unemployment_taxable_wages: float
    employee_social_security: float
    employee_medicare: float


class UpratingValue(NormalizedModel):
    year: int
    value: float = Field(gt=0)


class MetadataResponse(NormalizedModel):
    engine: str = Field(min_length=1, max_length=64)
    engine_version: str = Field(min_length=1, max_length=64)
    engine_code_version: str = Field(pattern=r"^[a-f0-9]{16}$")
    uprating_parameter_path: str = Field(min_length=1, max_length=256)
    uprating_series: list[UpratingValue]
