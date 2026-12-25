"""M7 change-request evals: 7 own cases (day-care, non-network, both, cut-off boundary).

Expected values are worked out by hand from the change request, NOT taken from the engine.
Each case runs the full parse -> adjudicate path on bill/discharge/ID page text.
Run:  python -m evals.cr_eval          (after: shipped rules)
      FORCE_RULES=v1 python -m evals.cr_eval   (before: pre-change engine)
"""
import json
import os
import sys
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import pipeline  # noqa: E402

PLAN_NAME = {"smart": "Starr Smart Health", "family": "Starr Family Floater", "senior": "Starr Senior Care"}

CASES = [
    dict(id="CR1_daycare_dialysis_family", plan="family", si=500000, dob="1986-03-01", adm="2027-01-12", dis="2027-01-12",
         dx="Dialysis", proc="Haemodialysis", rent=8000, days=1, network=True,
         items=[("Room rent", 8000), ("Nursing charges", 1000), ("Pharmacy", 4000), ("Consumables", 1000), ("Gloves", 250)],
         exp=dict(decision="approve", payable=14000, claim_type="daycare")),
    dict(id="CR2_nonnetwork_senior_cap", plan="senior", si=500000, dob="1960-06-10", adm="2027-01-20", dis="2027-01-24",
         dx="Pneumonia", proc="Medical management", rent=4000, days=4, network=False,
         items=[("Room rent", 16000), ("Pharmacy", 34000)],
         exp=dict(decision="partial", payable=35000, claim_type="inpatient")),
    dict(id="CR3_both_smart_61plus", plan="smart", si=1000000, dob="1963-05-05", adm="2027-02-03", dis="2027-02-03",
         dx="Carcinoma breast", proc="Chemotherapy day care", rent=15000, days=1, network=False,
         items=[("Room rent", 15000), ("Pharmacy", 60000), ("Diagnostics", 5000)],
         exp=dict(decision="partial", payable=60000, claim_type="daycare")),
    dict(id="CR4_day_before_cutoff", plan="family", si=500000, dob="1986-03-01", adm="2026-12-31", dis="2026-12-31",
         dx="Dialysis", proc="Haemodialysis day care", rent=0, days=0, network=False,
         items=[("Pharmacy", 20000)],
         exp=dict(decision="approve", payable=20000, claim_type="inpatient")),
    dict(id="CR5_cutoff_day_nonnetwork", plan="family", si=500000, dob="1986-03-01", adm="2027-01-01", dis="2027-01-03",
         dx="Typhoid fever", proc="Medical management", rent=0, days=0, network=False,
         items=[("Pharmacy", 20000)],
         exp=dict(decision="partial", payable=17000, claim_type="inpatient")),
    dict(id="CR6_daycare_cataract_senior", plan="senior", si=300000, dob="1957-02-02", adm="2027-03-10", dis="2027-03-10",
         dx="Cataract", proc="Phacoemulsification with IOL", rent=5000, days=1, network=True,
         items=[("Room rent", 5000), ("Nursing charges", 800), ("Surgeon fees", 20000), ("Implants", 12000)],
         exp=dict(decision="partial", payable=24000, claim_type="daycare")),
    dict(id="CR7_both_senior_capped", plan="senior", si=500000, dob="1957-02-02", adm="2027-04-04", dis="2027-04-04",
         dx="Kidney stones", proc="Ureteroscopic lithotripsy", rent=0, days=0, network=False,
         items=[("Pharmacy", 10000)],
         exp=dict(decision="partial", payable=7000, claim_type="daycare")),
]


def pages_for(c):
    dob, adm = date.fromisoformat(c["dob"]), date.fromisoformat(c["adm"])
    age = adm.year - dob.year - ((adm.month, adm.day) < (dob.month, dob.day))
    total = sum(a for _, a in c["items"])
    lines = "\n".join(f"{n} {a:,.2f}" for n, a in c["items"])
    room = f"Room: Single room @ Rs {c['rent']:,}/day x {c['days']}\n" if c["rent"] else ""
    bill = (f"Test Hospital\nFINAL BILL / INVOICE\nBill No: T/2027/{c['id']}\nBill Date: {c['dis']}\nPatient: Test Patient\n"
            f"Age / Sex: {age}/M\nPolicy No: STH0000001\nAdmitted: {c['adm']}\nDischarged: {c['dis']}\n{room}"
            f"Particulars Amount (Rs)\n{lines}\nTOTAL {total:,.2f}\n")
    dis = (f"Test Hospital\nDISCHARGE SUMMARY\nName: Test Patient\nAge: {age} years\nDate of admission: {c['adm']}\n"
           f"Date of discharge: {c['dis']}\nDiagnosis: {c['dx']} (X00)\nProcedure: {c['proc']}\n")
    idc = (f"STARR HEALTH INSURANCE\nMember: Test Patient\nPolicy No: STH0000001\nPlan: {PLAN_NAME[c['plan']]}\n"
           f"DOB: {c['dob']}\nSum insured: Rs {c['si']:,}\n")
    return [{"file": "bill.txt", "page": 1, "text": bill}, {"file": "discharge.txt", "page": 1, "text": dis},
            {"file": "id.txt", "page": 1, "text": idc}]


def run():
    ok = 0
    rows = []
    for c in CASES:
        member = {"plan": c["plan"].upper(), "dob": date.fromisoformat(c["dob"]), "sum_insured": c["si"],
                  "first_policy_start": date(2020, 1, 1), "age": None, "name": "Test Patient"}
        r = pipeline.process(c["id"], "STH0000001", pages_for(c), member, [], network=c["network"])
        got = dict(decision=r["decision"], payable=r["payable_amount"], claim_type=r["claim_type"])
        good = got == c["exp"]
        ok += good
        rows.append((c["id"], c["exp"], got, good))
    print(f"rules mode: {os.environ.get('FORCE_RULES', 'by admission date (shipped)')}")
    for r in rows:
        print(("PASS " if r[3] else "FAIL "), r[0], "expected", r[1], "got", r[2])
    print(f"change-request cases passed: {ok}/{len(CASES)}")
    return ok, len(CASES)


if __name__ == "__main__":
    run()
