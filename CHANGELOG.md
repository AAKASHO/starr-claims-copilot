# Changelog

## [2.0.0] 2026-12-25: Change request M7 (policy year starting 1 Jan 2027)

**Why:** Starr Health approved two changes for its new policy year. They apply only to claims with an
admission date on or after 1 Jan 2027. Claims admitted earlier keep the old rules, so claims already in
the queue (and any re-processed late) get exactly the same result as before.

### Added
- **Rules versioning by admission date** (`app/rules.py`: `rules_version()`): `v1` before 2027-01-01, `v2` on or after.
  Every decision records the rules version it used (visible in the workbench, the audit log and the result).
- **Day-care claim type.** A claim is day-care when the discharge summary says "day care"/"day-care", or
  admission and discharge fall on the same date. Under v2, room-rent capping and the proportionate deduction
  (clauses 4.1/4.2) are skipped. Non-payables (5.1), waiting periods (3.x), the cataract sub-limit (4.3) and
  co-pay (6.1) still apply. The type is shown in the officer workbench and in the decision reason.
- **Non-network co-pay.** Under v2 a hospital outside Starr's network adds a 15% co-pay on top of the plan/age
  co-pay (Smart 10% at 61+, Senior 20%), applied after all other deductions and capped at 30% in total.
  The test hook's `"network"` flag drives it; in the workbench the officer sets it when it is unknown.
- Test hook result now includes `"claim_type": "inpatient" | "daycare"`. Nothing else in the hook changed.
- 26 unit tests including the 31 Dec 2026 / 1 Jan 2027 boundary; 7 new eval cases (`evals/cr_eval.py`).

### Behaviour decisions to confirm with the client
- Network status **unknown** applies no extra 15% (the officer must set it; the workbench highlights it).
- Before 2027 the claim type is always `inpatient`, even for same-day admissions, because day-care does not exist under v1.

### Evals (before -> after)
| Suite | Before (v1 engine) | After (shipped) |
|---|---|---|
| Own change-request cases (7) | 1/7 | **7/7** |
| Gold set payable exact match | 20/20 | 20/20 (no regression) |
| Gold set decision accuracy | 20/20 | 20/20 (no regression) |

## [1.0.0] 2026-12-25: Initial release
Ingestion (OCR + parsing), adjudication, fraud signals, officer workbench, SOAP adapter, audit log, evals.
