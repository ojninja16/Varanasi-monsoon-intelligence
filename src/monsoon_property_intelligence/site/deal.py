"""Check a deal: price a plot against the circle rate and turn a site report into a decision.

The buyer gives the locality named in the deed, the deed area and the asking price. This module
works out the minimum value at the circle rate, stamp duty and registration fee on the higher
of price and minimum value, and ranks what the site report found into problems to resolve
before paying. Wording is fixed rules, not generated text.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field

from monsoon_property_intelligence.ingest.downloaders.up_rera import ReraProject
from monsoon_property_intelligence.ingest.processors.igrs_rates import (
    Amendment,
    CircleRateLocality,
    CircleRateSnapshot,
)
from monsoon_property_intelligence.site.analysis import CIRCLE_STALE_YEARS, SiteReport, format_inr

Buyer = Literal["man", "woman", "joint"]
IssueLevel = Literal["stop", "check", "note", "good"]
Verdict = Literal["stop", "check", "clear"]

AREA_MISMATCH_PCT = 15.0
LOW_PRICE_STOP_PCT = 30.0
RURAL_CLASSES = {"rural"}


class DealRules(BaseModel):
    model_config = ConfigDict(frozen=True)

    as_of: date
    sources: list[str]
    stamp_duty_pct: dict[str, float]
    woman_concession_ceiling_inr: float
    woman_concession_note: str
    registration_fee_pct: float
    high_premium_pct: float


def load_deal_rules(path: Path) -> DealRules:
    with path.open(encoding="utf-8") as handle:
        return DealRules.model_validate(yaml.safe_load(handle))


class DealTerms(BaseModel):
    office_code: str = Field(max_length=8)
    v_code: str = Field(max_length=16)
    asking_price_inr: float = Field(gt=0, le=1e11)
    area_m2: float | None = Field(default=None, gt=0, le=1e7, description="Area in the deed")
    outside_ward: bool = Field(
        default=False, description="The plot is in the part of the village outside the ward"
    )
    road_segment: str | None = Field(
        default=None, description="The listed main-road stretch the plot fronts, if any"
    )
    buyer: Buyer = "man"
    rera_registration_no: str | None = Field(default=None, max_length=60)


class Valuation(BaseModel):
    model_config = ConfigDict(frozen=True)

    rate_per_m2: float | None
    rate_basis: str
    area_m2: float
    area_source: str
    circle_value_inr: float | None
    asking_price_inr: float
    premium_pct: float | None
    duty_base_inr: float
    duty_base_reason: str
    stamp_duty_pct: float
    stamp_duty_inr: float
    registration_fee_inr: float
    total_cash_inr: float
    notes: list[str]


class DealIssue(BaseModel):
    model_config = ConfigDict(frozen=True)

    level: IssueLevel
    title: str
    detail: str
    action: str | None = None


class CheckItem(BaseModel):
    model_config = ConfigDict(frozen=True)

    title: str
    why: str
    where: str
    triggered: bool = Field(description="Added because of something found for this plot")


class DealCheck(BaseModel):
    model_config = ConfigDict(frozen=True)

    verdict: Verdict
    headline: str
    locality: str
    office: str
    list_effective_from: date | None
    valuation: Valuation
    issues: list[DealIssue]
    checklist: list[CheckItem]
    upside: list[str]
    rules_as_of: date
    rules_sources: list[str]
    disclaimer: str


DISCLAIMER = (
    "A screening aid, not legal or valuation advice. Rates and fees are as published and may "
    "have changed; the sub-registrar's figure is the one that counts. Title, land use and "
    "approvals cannot be checked from this data; the checklist says where to check them."
)


class DealError(ValueError):
    """The deal terms cannot be checked."""


# --------------------------------------------------------------------------- pricing


def stamp_duty(base_inr: float, buyer: Buyer, rules: DealRules) -> tuple[float, float]:
    """Stamp duty in rupees and the effective rate, with the women's concession up to its cap."""
    full_pct = rules.stamp_duty_pct["man"]
    buyer_pct = rules.stamp_duty_pct[buyer]
    concession_pct = max(full_pct - buyer_pct, 0.0)
    duty = base_inr * full_pct / 100 - min(base_inr, rules.woman_concession_ceiling_inr) * (
        concession_pct / 100
    )
    return round(duty), (duty / base_inr * 100 if base_inr else full_pct)


def pick_rate(locality: CircleRateLocality, terms: DealTerms) -> tuple[float | None, str]:
    if terms.road_segment:
        for road in locality.road_rates:
            if road.segment == terms.road_segment:
                return road.land_rate, f"Main-road rate: {road.segment}"
        raise DealError("that road stretch is not listed for this locality")
    if terms.outside_ward:
        if locality.land_rate_outside_ward is None:
            raise DealError("this locality has no separate rate outside the ward")
        return locality.land_rate_outside_ward, "Locality land rate, outside the municipal ward"
    if locality.land_rate is None:
        return None, "Locality land rate could not be read from the list"
    suffix = ", inside the municipal ward" if locality.land_rate_outside_ward is not None else ""
    return locality.land_rate, f"Locality land rate{suffix}"


def value_deal(
    locality: CircleRateLocality,
    terms: DealTerms,
    plot_area_m2: float,
    rules: DealRules,
) -> Valuation:
    rate, basis = pick_rate(locality, terms)
    if terms.area_m2 is not None:
        area, area_source = terms.area_m2, "area in the deed"
    else:
        area, area_source = round(plot_area_m2, 1), "area of the plot drawn on the map"
    circle_value = round(rate * area) if rate is not None else None
    price = terms.asking_price_inr
    notes: list[str] = []
    if circle_value is None:
        base, reason = price, "the asking price (the circle value could not be worked out)"
    elif circle_value > price:
        base, reason = circle_value, "the circle value, because it is higher than the price"
    else:
        base, reason = price, "the asking price, because it is higher than the circle value"
    duty, duty_pct = stamp_duty(base, terms.buyer, rules)
    if terms.buyer != "man":
        notes.append(rules.woman_concession_note)
    fee = round(base * rules.registration_fee_pct / 100)
    premium = (price / circle_value - 1) * 100 if circle_value else None
    notes.append(
        "Circle value is for the land only. A house or flat adds the list's construction rate, "
        "and corner, commercial or main-road use can raise it."
    )
    return Valuation(
        rate_per_m2=rate,
        rate_basis=basis,
        area_m2=area,
        area_source=area_source,
        circle_value_inr=circle_value,
        asking_price_inr=price,
        premium_pct=round(premium, 1) if premium is not None else None,
        duty_base_inr=base,
        duty_base_reason=reason,
        stamp_duty_pct=round(duty_pct, 2),
        stamp_duty_inr=duty,
        registration_fee_inr=fee,
        total_cash_inr=price + duty + fee,
        notes=notes,
    )


# --------------------------------------------------------------------------- findings


def _price_issues(valuation: Valuation, rules: DealRules) -> list[DealIssue]:
    premium = valuation.premium_pct
    circle = valuation.circle_value_inr
    if premium is None or circle is None:
        return [
            DealIssue(
                level="check",
                title="Circle value not worked out",
                detail="The list's rate for this locality could not be read reliably.",
                action="Ask the sub-registrar office for the rate before agreeing the price.",
            )
        ]
    if premium < 0:
        gap = format_inr(circle - valuation.asking_price_inr)
        return [
            DealIssue(
                level="stop" if -premium >= LOW_PRICE_STOP_PCT else "check",
                title=f"Asking price is {-premium:.0f}% below the official minimum value",
                detail=(
                    f"The circle value is {format_inr(circle)}, {gap} more than the price. "
                    "Stamp duty is charged on the circle value whatever the deed says. A price "
                    "this low can mean a problem with the land, a wrong locality, or a seller "
                    "planning to show a lower figure in the deed and take the rest in cash, "
                    "which leaves the buyer with a stamp-deficit notice and no record of what "
                    "was paid."
                ),
                action="Confirm the locality and land type in the khatauni, and pay only by "
                "bank transfer for the full amount in the deed.",
            )
        ]
    if premium > rules.high_premium_pct:
        return [
            DealIssue(
                level="note",
                title=f"Asking price is {premium:.0f}% above the circle value",
                detail=(
                    "Varanasi's lists date from 2019 and market prices have moved well above "
                    "them, so a large gap is common. It is not evidence of overpricing; compare "
                    "recent sales nearby."
                ),
            )
        ]
    return [
        DealIssue(
            level="good",
            title=f"Asking price is {premium:.0f}% above the circle value",
            detail="The price is above the official minimum, so stamp duty is on the price.",
        )
    ]


def _locality_issues(
    locality: CircleRateLocality,
    terms: DealTerms,
    effective_from: date | None,
    amendments: list[Amendment],
    today: date,
) -> list[DealIssue]:
    issues: list[DealIssue] = []
    if locality.amended_by:
        summary = " ".join(item.summary for item in amendments if item.pdf in locality.amended_by)
        issues.append(
            DealIssue(
                level="check",
                title="A later order changes this locality's rate",
                detail=summary or "Named in a later amending order.",
                action="Ask the sub-registrar which rate now applies.",
            )
        )
    if locality.land_rate_outside_ward is not None and not terms.road_segment:
        side = "outside" if terms.outside_ward else "inside"
        issues.append(
            DealIssue(
                level="check",
                title="The village has separate rates inside and outside the ward",
                detail=f"Priced as {side} the municipal ward.",
                action="Check which part the plot is in from the khatauni and the ward map.",
            )
        )
    if effective_from and (today - effective_from).days > CIRCLE_STALE_YEARS * 365:
        issues.append(
            DealIssue(
                level="note",
                title=f"The rate list in use dates from {effective_from:%B %Y}",
                detail="It is the latest list published on IGRS for this office. If a newer "
                "list is in force, duty will be worked out on it.",
                action="Confirm the current rate at the sub-registrar before paying duty.",
            )
        )
    return issues


def _project_issues(project: ReraProject | None, registration_no: str | None) -> list[DealIssue]:
    if registration_no is None:
        return []
    if project is None:
        return [
            DealIssue(
                level="check",
                title="Project not found in the UP-RERA snapshot",
                detail=f"No Varanasi project with registration {registration_no}.",
                action="Check the number on up-rera.in; projects selling flats must register.",
            )
        ]
    issues: list[DealIssue] = []
    due = f"{project.declared_completion:%b %Y}" if project.declared_completion else "no date"
    if project.status == "deregistered":
        issues.append(
            DealIssue(
                level="stop",
                title=f"{project.name} has been de-registered by UP-RERA",
                detail="A de-registered project cannot legally sell units.",
                action="Do not pay. Read the order on up-rera.in.",
            )
        )
    if project.qpr_default:
        issues.append(
            DealIssue(
                level="check",
                title=f"{project.name} has missed quarterly progress reports",
                detail="UP-RERA marks the promoter as not filing the required updates.",
                action="Ask the promoter for the latest filed progress report and site photos.",
            )
        )
    if project.status == "past_declared_completion":
        issues.append(
            DealIssue(
                level="check",
                title=f"{project.name} is past its declared completion date ({due})",
                detail="It may be finished but not marked complete, or it may be delayed.",
                action="Ask for the completion and occupancy certificates.",
            )
        )
    if project.status == "ongoing":
        issues.append(
            DealIssue(
                level="note",
                title=f"{project.name} is registered and declared due {due}",
                detail="Declared dates are the promoter's own and often slip.",
            )
        )
    if project.project_complaints:
        issues.append(
            DealIssue(
                level="check",
                title=f"{project.project_complaints} complaints filed against this project",
                detail="Counted on the UP-RERA portal.",
                action="Read the complaints on up-rera.in before booking.",
            )
        )
    return issues


def _report_issues(report: SiteReport) -> tuple[list[DealIssue], list[str]]:
    issues: list[DealIssue] = []
    upside: list[str] = []
    for flag in report.flags:
        if flag.severity == "critical":
            issues.append(
                DealIssue(
                    level="stop",
                    title=flag.title,
                    detail=flag.detail,
                    action="Commission a level survey and ask neighbours about past monsoons.",
                )
            )
        elif flag.severity == "caution":
            issues.append(DealIssue(level="check", title=flag.title, detail=flag.detail))
        elif flag.severity == "positive":
            issues.append(DealIssue(level="good", title=flag.title, detail=flag.detail))
        else:
            upside.append(f"{flag.title}: {flag.detail}")
    return issues, upside


def _area_issue(terms: DealTerms, plot_area_m2: float, drawn: bool) -> list[DealIssue]:
    if not drawn or terms.area_m2 is None:
        return []
    gap = (plot_area_m2 - terms.area_m2) / terms.area_m2 * 100
    if abs(gap) < AREA_MISMATCH_PCT:
        return []
    return [
        DealIssue(
            level="check",
            title=f"Drawn boundary is {abs(gap):.0f}% {'larger' if gap > 0 else 'smaller'} "
            "than the deed area",
            detail=f"Drawn {plot_area_m2:,.0f} m², deed {terms.area_m2:,.0f} m².",
            action="Have the plot measured against the deed and the village map before paying.",
        )
    ]


def checklist(
    locality: CircleRateLocality,
    issues: list[DealIssue],
    report: SiteReport,
    buying_in_project: bool,
) -> list[CheckItem]:
    items = [
        CheckItem(
            title="Seller's name in the khatauni",
            why="The record of rights shows who owns the land and any co-sharers who must also "
            "sign.",
            where="upbhulekh.gov.in, by village and khasra (gata) number",
            triggered=False,
        ),
        CheckItem(
            title="Encumbrance search for the last 12 years or more",
            why="Shows earlier sales and mortgages registered against the plot.",
            where="igrsup.gov.in, property search, or the sub-registrar office",
            triggered=False,
        ),
        CheckItem(
            title="Land use under the Varanasi master plan and an approved layout",
            why="Colonies plotted without Varanasi Development Authority approval can be "
            "refused a building map or face demolition. This app has no zoning data yet.",
            where="Varanasi Development Authority (VDA) office",
            triggered=False,
        ),
    ]
    if locality.area_class in RURAL_CLASSES:
        items.append(
            CheckItem(
                title="Land-use change from agricultural (Section 80)",
                why="The locality is listed as rural. Building on agricultural land needs a "
                "declaration under Section 80 of the UP Revenue Code, 2006.",
                where="SDM (tehsil) office; ask the seller for the order",
                triggered=True,
            )
        )
    flooded = any(
        flag.severity in {"critical", "caution"}
        and any(word in flag.title.lower() for word in ("flood", "water", "lower"))
        for flag in report.flags
    )
    if flooded:
        items.append(
            CheckItem(
                title="Level survey and plinth height",
                why="The data shows flood or waterlogging exposure for this plot.",
                where="A licensed surveyor; compare the plot level with the road and drains",
                triggered=True,
            )
        )
    if buying_in_project:
        items.append(
            CheckItem(
                title="RERA registration, sanctioned map and progress reports",
                why="A project selling units must be registered and file quarterly updates.",
                where="up-rera.in, project page",
                triggered=True,
            )
        )
    if any(issue.title.startswith("Drawn boundary") for issue in issues):
        items.append(
            CheckItem(
                title="Measurement against the deed",
                why="The boundary you drew does not match the deed area.",
                where="A surveyor or the lekhpal, with the village map",
                triggered=True,
            )
        )
    items.append(
        CheckItem(
            title="Mutation (dakhil kharij) after registration",
            why="Puts the land in your name in the revenue record.",
            where="Tehsil office, or online through the revenue portal",
            triggered=False,
        )
    )
    return items


ORDER = {"stop": 0, "check": 1, "note": 2, "good": 3}


def check_deal(
    report: SiteReport,
    snapshot: CircleRateSnapshot,
    terms: DealTerms,
    rules: DealRules,
    project: ReraProject | None,
    drawn: bool,
    today: date,
) -> DealCheck:
    locality = next(
        (
            item
            for item in snapshot.localities
            if item.office_code == terms.office_code and item.v_code == terms.v_code
        ),
        None,
    )
    if locality is None:
        raise DealError("that locality is not in the circle-rate lists")
    info = next((item for item in snapshot.lists if item.office_code == terms.office_code), None)
    effective_from = info.effective_from if info else None
    amendments = info.amendments if info else []

    valuation = value_deal(locality, terms, report.area_m2, rules)
    report_issues, upside = _report_issues(report)
    district_notes = [
        DealIssue(
            level="note",
            title=f"District order effective {note.effective_from:%d %b %Y}",
            detail=note.summary,
        )
        for note in snapshot.district_notes
        if effective_from is None or note.effective_from > effective_from
    ]
    issues = (
        _price_issues(valuation, rules)
        + _project_issues(project, terms.rera_registration_no)
        + _area_issue(terms, report.area_m2, drawn)
        + report_issues
        + _locality_issues(locality, terms, effective_from, amendments, today)
        + district_notes
    )
    issues.sort(key=lambda issue: ORDER[issue.level])
    stops = sum(issue.level == "stop" for issue in issues)
    checks = sum(issue.level == "check" for issue in issues)
    if stops:
        verdict: Verdict = "stop"
        headline = (
            f"{stops} serious problem{'s' if stops != 1 else ''} to resolve before paying anything"
        )
    elif checks:
        verdict = "check"
        headline = f"No dealbreaker found; {checks} thing{'s' if checks != 1 else ''} to check"
    else:
        verdict = "clear"
        headline = "No problems found in the data available; do the standard checks"
    return DealCheck(
        verdict=verdict,
        headline=headline,
        locality=f"{locality.name_en} ({locality.name_hi})",
        office=locality.office,
        list_effective_from=effective_from,
        valuation=valuation,
        issues=issues,
        checklist=checklist(locality, issues, report, terms.rera_registration_no is not None),
        upside=upside,
        rules_as_of=rules.as_of,
        rules_sources=rules.sources,
        disclaimer=DISCLAIMER,
    )


__all__ = [
    "DealCheck",
    "DealError",
    "DealRules",
    "DealTerms",
    "check_deal",
    "load_deal_rules",
    "stamp_duty",
    "value_deal",
]
