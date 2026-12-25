"""Fraud and quality signals. Pure functions over extracted data, no LLM."""
from datetime import date
from .extract import name_sim


def fraud_flags(fields: dict, seen_bills: list[dict], claim_id: str, today: date | None = None) -> tuple[list[str], dict]:
    """Return (flags, evidence). `seen_bills` are bills stored from OTHER claims."""
    flags, ev = [], {}
    adm, dis = fields.get("admission_date"), fields.get("discharge_date")

    # impossible dates
    bad = []
    if adm and dis and dis < adm:
        bad.append(f"discharge {dis} is before admission {adm}")
    for b in fields.get("bills", []):
        pass
    bd = fields.get("bill_dates") or []
    for d in bd:
        if adm and d and d < adm:
            bad.append(f"bill dated {d} before admission {adm}")
    if adm and today and adm > today:
        bad.append(f"admission {adm} is in the future")
    if bad:
        flags.append("impossible_dates")
        ev["impossible_dates"] = bad

    # total vs line items
    tm = []
    for b in fields.get("bills", []):
        if b.get("total") is not None and b.get("lines_sum") is not None and abs(b["total"] - b["lines_sum"]) > 1.0:
            tm.append(f"bill {b.get('bill_no')}: printed total {b['total']:,.2f} vs lines {b['lines_sum']:,.2f}")
    if tm:
        flags.append("total_mismatch")
        ev["total_mismatch"] = tm

    # duplicate bill across claims (same bill number, different claim)
    dup = []
    mine = {b.get("bill_no") for b in fields.get("bills", []) if b.get("bill_no")}
    for sb in seen_bills:
        if sb["claim_id"] != claim_id and sb["bill_no"] in mine:
            dup.append(f"bill {sb['bill_no']} already submitted in claim {sb['claim_id']}")
    if dup:
        flags.append("duplicate_bill")
        ev["duplicate_bill"] = dup

    # name / age mismatch between documents
    nm = []
    names = {k: v for k, v in (fields.get("names") or {}).items() if v}
    ref = names.get("id") or names.get("discharge") or names.get("bill")
    for k, v in names.items():
        if name_sim(ref, v) < 0.75:
            nm.append(f"{k} name '{v}' differs from '{ref}'")
    ages = []
    if fields.get("discharge_age") is not None:
        ages.append(("discharge summary", fields["discharge_age"]))
    if fields.get("bill_age") is not None and 0 < fields["bill_age"] < 110:
        ages.append(("bill", fields["bill_age"]))
    if fields.get("age_from_dob") is not None:
        ages.append(("member record", fields["age_from_dob"]))
    for i in range(len(ages)):
        for j in range(i + 1, len(ages)):
            if abs(ages[i][1] - ages[j][1]) > 3:
                nm.append(f"age {ages[i][1]} ({ages[i][0]}) vs {ages[j][1]} ({ages[j][0]})")
    if nm:
        flags.append("name_age_mismatch")
        ev["name_age_mismatch"] = nm
    return flags, ev
