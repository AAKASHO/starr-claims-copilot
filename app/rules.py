"""Deterministic adjudication rules, versioned by admission date.

No LLM is involved in any number produced here. Each line of the result carries
a reason and the policy clause it came from, so an officer can audit every rupee.

Rule versions
  v1  all claims admitted before 2027-01-01 (policy wording as of today)
  v2  claims admitted on or after 2027-01-01 (M7 change request):
      * day-care claim type: room-rent capping/proportionate deduction skipped
      * non-network hospital: extra 15% co-pay, total co-pay capped at 30%
"""
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, ROUND_HALF_UP

V2_EFFECTIVE = date(2027, 1, 1)

NON_PAYABLE = {"admission_kit", "toiletries", "attendant", "documentation", "gloves",
               "diet_attendant", "telephone", "cosmetic"}
NON_PAYABLE_LABEL = {
    "admission_kit": "Admission kit", "toiletries": "Toiletries", "attendant": "Attendant charges",
    "documentation": "Documentation charges", "gloves": "Gloves", "diet_attendant": "Diet charges for attendant",
    "telephone": "Telephone charges", "cosmetic": "Cosmetic charges",
}
PROPORTIONAL = {"nursing", "doctor_visit", "surgeon", "anaesthetist", "ot"}
SPECIFIC_WAITING = ("cataract", "hernia", "knee replacement", "hysterectomy", "kidney stone", "lithotripsy")
DAYCARE_PROCEDURES = ("cataract", "dialysis", "chemotherapy", "lithotripsy", "tonsillectomy", "endoscop",
                      "phacoemulsification")
PLANS = {
    # room limits per day (normal, icu); smart is % of sum insured
    "smart": {"room_pct": (0.01, 0.02), "cataract": 40000, "copay_age61": 0.10, "copay_all": 0.0},
    "family": {"room_abs": (6000, 12000), "cataract": 35000, "copay_age61": 0.0, "copay_all": 0.0},
    "senior": {"room_abs": (5000, 10000), "cataract": 30000, "copay_age61": 0.0, "copay_all": 0.20},
}
NON_NETWORK_COPAY = 0.15
COPAY_CAP = 0.30


def rupees(x) -> int:
    return int(Decimal(str(x)).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def rules_version(admission: date | None) -> str:
    import os
    if os.environ.get("FORCE_RULES") in ("v1", "v2"):  # lets evals replay the pre-change engine
        return os.environ["FORCE_RULES"]
    return "v2" if admission and admission >= V2_EFFECTIVE else "v1"


def years_between(dob: date, on: date) -> int:
    return on.year - dob.year - ((on.month, on.day) < (dob.month, dob.day))


def months_between(start: date, on: date) -> int:
    return (on.year - start.year) * 12 + on.month - start.month - (1 if on.day < start.day else 0)


@dataclass
class Claim:
    plan: str
    sum_insured: float
    age: int | None
    first_policy_start: date | None
    admission: date | None
    discharge: date | None
    diagnosis: str = ""
    procedure: str = ""
    discharge_says_day_care: bool = False
    room_type: str = "normal"
    room_rate: float = 0
    room_days: int = 0
    items: list = field(default_factory=list)
    network: bool | None = None  # None = unknown
    accident: bool = False


def claim_type(c: Claim) -> str:
    """Day-care when the discharge summary says so, or admission and discharge are the same date.
    The day-care claim type exists only under v2 (admission >= 2027-01-01); earlier claims are
    always 'inpatient' because they keep today's rules."""
    if rules_version(c.admission) == "v1":
        return "inpatient"
    if c.discharge_says_day_care:
        return "daycare"
    if c.admission and c.discharge and c.admission == c.discharge:
        return "daycare"
    return "inpatient"


def adjudicate(c: Claim) -> dict:
    ver = rules_version(c.admission)
    ctype = claim_type(c)
    plan = PLANS[c.plan]
    lines, notes, clauses = [], [], set()
    result = {"rules_version": ver, "claim_type": ctype, "plan": c.plan, "lines": lines, "clauses": [], "notes": notes}

    def line(label, billed, payable, reason, clause=None):
        lines.append({"label": label, "billed": billed, "payable": round(payable, 2),
                      "reason": reason, "clause": clause})
        if clause:
            clauses.add(clause)

    # --- clause 3: waiting periods (whole claim rejected) -------------------
    text = f"{c.diagnosis} {c.procedure}".lower()
    if c.first_policy_start and c.admission:
        days = (c.admission - c.first_policy_start).days
        if days < 30 and not c.accident:
            notes.append(f"Admission {days} days after policy start: initial waiting period of 30 days (clause 3.1)")
            clauses.add("3.1")
            return _reject(result, c, clauses, notes)
        if any(w in text for w in SPECIFIC_WAITING) and months_between(c.first_policy_start, c.admission) < 24:
            notes.append("Specific waiting period of 24 months not completed (clause 3.2)")
            clauses.add("3.2")
            return _reject(result, c, clauses, notes)

    # --- room limit (clause 4.1) --------------------------------------------
    skip_room_cap = ver == "v2" and ctype == "daycare"
    idx = 1 if c.room_type == "icu" else 0
    if "room_pct" in plan:
        limit = plan["room_pct"][idx] * c.sum_insured
    else:
        limit = plan["room_abs"][idx]
    proportion = 1.0
    if not skip_room_cap and c.room_rate and c.room_rate > limit:
        proportion = limit / c.room_rate
    if skip_room_cap:
        notes.append("Day-care claim: room-rent capping and proportionate deduction do not apply (change request v2)")

    for it in c.items:
        k, amt = it["key"], it["amount"]
        label = it.get("label") or k
        if k in NON_PAYABLE:
            line(label, amt, 0, f"{NON_PAYABLE_LABEL[k]} is non-payable", "5.1")
        elif k == "room_rent" and proportion < 1.0:
            paid = limit * (c.room_days or 1)
            paid = min(paid, amt)
            line(label, amt, paid, f"Room rent capped at INR {limit:,.0f}/day (billed INR {c.room_rate:,.0f}/day)", "4.1")
        elif k in PROPORTIONAL and proportion < 1.0:
            line(label, amt, float(rupees(amt * proportion)),
                 f"Paid in proportion {limit:,.0f}/{c.room_rate:,.0f} = {proportion:.4f}", "4.2")
        else:
            line(label, amt, amt, "Payable as per policy", None)

    payable = sum(l["payable"] for l in lines)
    billed = sum(l["billed"] for l in lines)

    # --- cataract sub-limit (clause 4.3), after other deductions ------------
    if "cataract" in text and payable > plan["cataract"]:
        notes.append(f"Cataract sub-limit INR {plan['cataract']:,} per eye applied (clause 4.3)")
        clauses.add("4.3")
        payable = float(plan["cataract"])

    # --- co-pay (clause 6.1), applied after all other deductions -------------
    pct = 0.0
    if plan["copay_all"]:
        pct = plan["copay_all"]
        notes.append(f"Co-pay {int(pct*100)}% applies to every admissible claim (clause 6.1)")
    elif plan["copay_age61"] and c.age is not None and c.age >= 61:
        pct = plan["copay_age61"]
        notes.append(f"Co-pay {int(pct*100)}% for insured aged 61+ (clause 6.1)")
    if pct:
        clauses.add("6.1")
    if ver == "v2" and c.network is False:
        pct_total = min(pct + NON_NETWORK_COPAY, COPAY_CAP)
        notes.append(f"Non-network hospital: +15% co-pay; total co-pay {int(round(pct_total*100))}% "
                     f"(age/plan {int(pct*100)}% + 15%, capped at 30%) (change request v2)")
        pct = pct_total
    payable = payable * (1 - pct)

    result.update(
        payable_amount=rupees(payable), billed=round(billed, 2), copay_pct=round(pct, 4),
        room_limit_per_day=round(limit, 2), room_proportion=round(proportion, 6),
        clauses=sorted(clauses | ({"5.1"} if any(l["clause"] == "5.1" for l in lines) else set())),
    )
    result["reason"] = reason_text(result, notes)
    return result


def _reject(result, c, clauses, notes):
    result.update(payable_amount=0, billed=round(sum(i["amount"] for i in c.items), 2), copay_pct=0.0,
                  room_limit_per_day=None, room_proportion=1.0, clauses=sorted(clauses))
    result["reason"] = reason_text(result, notes)
    result["rejected_by_rule"] = True
    return result


def reason_text(result, notes) -> str:
    parts = [f"Claim type: {result['claim_type']} (rules {result['rules_version']})"]
    parts += notes
    if any(l["clause"] == "5.1" for l in result["lines"]):
        parts.append("Non-payable items removed (clause 5.1)")
    if not notes and not any(l["clause"] for l in result["lines"]):
        parts.append("Payable as per policy")
    return "; ".join(parts)
