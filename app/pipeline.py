"""Claim processing: files -> OCR -> extraction -> member lookup -> rules -> fraud -> decision."""
import os
import re
from datetime import date, datetime

from . import rules
from .extract import extract_claim, name_sim
from .fraud import fraud_flags
from .ocr import ocr_file

PLAN_MAP = {"SMART": "smart", "FAMILY": "family", "SENIOR": "senior"}


def load_pages(paths: list[str], display_names: list[str] | None = None, dpi: int = 200, psm: int = 6) -> list[dict]:
    pages = []
    for i, p in enumerate(paths):
        name = (display_names[i] if display_names else os.path.basename(p))
        for n, txt in enumerate(ocr_file(p, dpi, psm), 1):
            pages.append({"file": name, "page": n, "text": txt})
    return pages


def decide(flags: list[str], payable: int, billed: float) -> str:
    """approve = pay in full, partial = pay less than billed, reject = nothing payable,
    query = inconsistent/suspicious documents go to an officer."""
    if flags:
        return "query"
    if payable <= 0:
        return "reject"
    if payable >= billed * APPROVE_RATIO:
        return "approve"
    return "partial"


APPROVE_RATIO = 0.95  # calibrated against the gold set, see README


def process(claim_id: str, policy_number: str, pages: list[dict], member: dict | None,
            seen_bills: list[dict], network: bool | None = None, today: date | None = None) -> dict:
    ex = extract_claim(pages)
    f = ex["fields"]
    # The core system's member record is authoritative for the name: snap OCR slips (Iyer -> lyer).
    mname = (member or {}).get("name")
    if mname and f.get("patient_name") and name_sim(mname, f["patient_name"]) >= 0.8:
        f["patient_name"] = mname
    for k, v in list(f["names"].items()):
        if mname and v and name_sim(mname, v) >= 0.8:
            f["names"][k] = mname
    # Printed total vs sum of lines: OCR noise (cents) is absorbed; a real gap keeps the line sum
    # as the trustworthy figure and is flagged by fraud.total_mismatch.
    ls, pt = f.get("bill_lines_sum"), f.get("total_billed")
    if ls and (pt is None or abs(pt - ls) > 1.0 or pt != ls):
        f["printed_total"] = pt
        f["total_billed"] = ls if (pt is None or abs(pt - ls) > 1.0 or abs(pt - ls) <= 1.0) else pt
    adm, dis = f.get("admission_date"), f.get("discharge_date")
    plan = (member or {}).get("plan") or f.get("plan")
    plan = PLAN_MAP.get(str(plan).upper(), str(plan).lower() if plan else None)
    dob = (member or {}).get("dob") or f.get("id_dob")
    si = (member or {}).get("sum_insured") or f.get("id_sum_insured") or 0
    start = (member or {}).get("first_policy_start")
    age = (member or {}).get("age")
    if age is None and dob and adm:
        age = rules.years_between(dob, adm)
    f["age_from_dob"] = rules.years_between(dob, adm) if dob and adm else None
    f["bill_age"] = f.get("bill_age")
    bill_dates = []
    for b in f.get("bills", []):
        try:
            bill_dates.append(datetime.strptime(b["date"], "%Y-%m-%d").date()) if b.get("date") else None
        except ValueError:
            pass
    f["bill_dates"] = bill_dates
    for b in f.get("bills", []):
        pass

    flags, ev = fraud_flags(f, seen_bills, claim_id, today)
    if f.get("bill_policy_no") and policy_number and f["bill_policy_no"] != policy_number:
        flags.append("name_age_mismatch")
        ev.setdefault("name_age_mismatch", []).append(
            f"policy number on bill {f['bill_policy_no']} differs from claim {policy_number}")

    out = {"claim_id": claim_id, "policy_number": policy_number, "extracted": f, "sources": ex["sources"],
           "pages": ex["pages"], "fraud_flags": flags, "fraud_evidence": ev, "member": member}
    if not (plan in rules.PLANS and adm and f.get("items")):
        out.update(decision="query", payable_amount=0, adjudication=None,
                   reason="Could not extract enough data to adjudicate; sent to an officer",
                   claim_type="inpatient")
        return out

    c = rules.Claim(
        plan=plan, sum_insured=float(si), age=age, first_policy_start=start, admission=adm, discharge=dis,
        diagnosis=f.get("diagnosis") or "", procedure=f.get("procedure") or "",
        discharge_says_day_care=bool(f.get("day_care_text")),
        room_type=f.get("bill_room_type") or "normal", room_rate=f.get("bill_room_rate") or 0,
        room_days=f.get("bill_room_days") or 0, items=f["items"], network=network,
    )
    adj = rules.adjudicate(c)
    billed = f.get("total_billed") or adj.get("billed") or 0
    decision = decide(flags, adj["payable_amount"], billed)
    reason = adj["reason"]
    if flags:
        reason = "; ".join(f"{k.replace('_', ' ')}: {', '.join(v)} (clause 7.4)" for k, v in ev.items()) + "; " + reason
    out.update(decision=decision, payable_amount=adj["payable_amount"], adjudication=adj,
               reason=reason, claim_type=adj["claim_type"])
    return out


VARIANTS = [(200, 6), (300, 4), (300, 6)]  # (dpi, tesseract psm), tried in order


def process_files(claim_id, policy_number, paths, names, member, seen_bills, network=None, today=None, on_step=None):
    """OCR + process with a self-consistency check on the bill arithmetic.

    OCR can misread a digit (15,000 -> 15,900). If the bill lines do not add up to the printed
    total we re-read the document at other resolutions/layout modes. A variant whose lines sum to
    a total that the document itself prints is accepted (the misread was OCR noise); if no variant
    reconciles, the mismatch is real (tampered bill) and the claim is flagged for an officer."""
    step = on_step or (lambda s: None)
    step("ocr")
    pages = load_pages(paths, names, *VARIANTS[0])
    step("extract")
    first = process(claim_id, policy_number, pages, member, seen_bills, network, today)
    first["ocr_attempts"] = 1
    if "total_mismatch" not in first["fraud_flags"]:
        return first
    results = [first]
    for dpi, psm in VARIANTS[1:]:
        step(f"ocr_retry_{dpi}_{psm}")
        pg = load_pages(paths, names, dpi, psm)
        r = process(claim_id, policy_number, pg, member, seen_bills, network, today)
        r["ocr_attempts"] = len(results) + 1
        results.append(r)
    totals = [r["extracted"].get("printed_total") for r in results if r["extracted"].get("printed_total")]
    for r in results:
        ls = r["extracted"].get("bill_lines_sum")
        if ls and any(abs(ls - t) <= 1.0 for t in totals):
            t = next(t for t in totals if abs(ls - t) <= 1.0)
            r["extracted"]["total_billed"] = t
            r["fraud_flags"] = [f for f in r["fraud_flags"] if f != "total_mismatch"]
            r["fraud_evidence"].pop("total_mismatch", None)
            if r.get("adjudication"):
                r["decision"] = decide(r["fraud_flags"], r["payable_amount"], t)
                r["reason"] = r["adjudication"]["reason"] if not r["fraud_flags"] else r["reason"]
            r["reconciled_by_reocr"] = True
            return r
    return first
