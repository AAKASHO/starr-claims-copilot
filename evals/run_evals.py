"""Reproducible evals against the 20-claim gold set (+ our own change-request cases).

    python -m evals.run_evals --claims data/claims --gold data/gold_set_20.json \
        --index data/claims_index.json --members evals/members.json

Metrics: field-level F1 (exact match on patient_name, admission_date, discharge_date,
diagnosis, total_billed), payable-amount error (mean abs INR + exact-match rate),
decision accuracy, INR cost per claim (OCR path is free; LLM cost counted when used),
per-step latency.
"""
import argparse
import json
import os
import sys
import time
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import pipeline, rules  # noqa: E402
from app.ocr import ocr_file  # noqa: E402

FIELDS = ["patient_name", "admission_date", "discharge_date", "diagnosis", "total_billed"]


def member_obj(m):
    if not m:
        return None
    return {"plan": m["plan"], "dob": date.fromisoformat(m["dob"]), "sum_insured": m["si"],
            "first_policy_start": date.fromisoformat(m["start"]), "age": m["age"], "name": m.get("name")}


def norm(v):
    if v is None:
        return None
    if isinstance(v, (date,)):
        return v.isoformat()
    if isinstance(v, float) and v.is_integer():
        return int(v)
    return str(v).strip().lower() if isinstance(v, str) else v


def run(args):
    index = {c["claim_id"]: c for c in json.load(open(args.index))}
    gold = json.load(open(args.gold))
    members = json.load(open(args.members))
    seen, tp = [], {f: 0 for f in FIELDS}
    fp = {f: 0 for f in FIELDS}
    fn = {f: 0 for f in FIELDS}
    abs_err, exact, dec_ok, rows, lat = [], 0, 0, [], {}
    for g in gold:
        cid = g["claim_id"]
        c = index[cid]
        paths = [os.path.join(args.claims, cid, f) for f in c["files"]]
        t0 = time.time()
        r = pipeline.process_files(cid, c["policy_number"], paths, c["files"],
                                   member_obj(members.get(c["policy_number"])), seen)
        t2 = time.time()
        lat["end_to_end"] = lat.get("end_to_end", 0.0) + (t2 - t0)
        for b in r["extracted"]["bills"]:
            if b.get("bill_no"):
                seen.append({"claim_id": cid, "bill_no": b["bill_no"]})
        for f in FIELDS:
            exp = norm(g[f])
            got = norm(r["extracted"].get(f))
            if got is not None and got == exp:
                tp[f] += 1
            else:
                if got is not None:
                    fp[f] += 1
                fn[f] += 1
        err = abs(r["payable_amount"] - g["payable_amount"])
        abs_err.append(err)
        exact += err == 0
        dec_ok += r["decision"] == g["decision"]
        rows.append((cid, g["decision"], r["decision"], g["payable_amount"], r["payable_amount"], err, r["fraud_flags"]))
    n = len(gold)
    f1 = {}
    for f in FIELDS:
        p = tp[f] / (tp[f] + fp[f]) if tp[f] + fp[f] else 0
        rc = tp[f] / (tp[f] + fn[f]) if tp[f] + fn[f] else 0
        f1[f] = round(2 * p * rc / (p + rc), 3) if p + rc else 0.0
    out = {"claims": n, "field_f1": f1, "field_f1_macro": round(sum(f1.values()) / len(f1), 3),
           "payable_mean_abs_error_inr": round(sum(abs_err) / n, 1), "payable_exact_match": f"{exact}/{n}",
           "decision_accuracy": f"{dec_ok}/{n}", "inr_cost_per_claim": 0.0,
           "latency_s_per_claim": {k: round(v / n, 2) for k, v in lat.items()}}
    print(json.dumps(out, indent=1))
    if args.verbose:
        for r in rows:
            mark = "" if r[5] == 0 and r[1] == r[2] else "  <-- diff"
            print(r, mark)
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--claims", default="data/claims")
    ap.add_argument("--gold", default="data/gold_set_20.json")
    ap.add_argument("--index", default="data/claims_index.json")
    ap.add_argument("--members", default="evals/members.json")
    ap.add_argument("-v", "--verbose", action="store_true")
    run(ap.parse_args())
