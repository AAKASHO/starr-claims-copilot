# Walkthrough notes (for the 20-minute code review)

## 60-second story
Starr Health reads 10-40 pages per claim by hand. This copilot reads the pages (OCR), extracts the facts, applies the policy
rules in code, flags suspicious documents, and shows an officer a decision with a reason on every rupee and a link to the source page.
The LLM is optional and never produces a number.

## Which decisions are kept out of the LLM, and why
Payable amount, room-rent proportion, non-payables, waiting periods, sub-limits, co-pay, day-care, non-network co-pay, the decision, and every fraud flag.
Money must be reproducible and auditable: the same documents must give the same rupee, and each line must cite a clause.
An LLM can be wrong confidently; a unit-tested function can be wrong only in a way a test shows.

## How an officer can trust a number
Claim view -> every extracted field has a source link that opens the page image; the line table shows billed vs payable, the reason and the clause;
the policy citation panel quotes the real clause text (`app/policy_text.py`, not generated); the audit log shows who/what decided and which rules version.

## How the change request was handled
`rules_version(admission)` picks v1 (< 2027-01-01) or v2. v2 adds day-care (skip room cap) and the 15% non-network co-pay capped at 30% total.
Claims already in the queue keep v1 because the version comes from the claim's admission date, not from deploy time. Tests include 31 Dec / 1 Jan.
Evals went 1/7 -> 7/7 on new cases with no gold-set regression (`python -m evals.cr_eval`).
"How did you roll out without breaking queued claims?": version by admission date + same result for old claims + before/after evals + the audit log records the version used.

## Module tour (read in this order)
1. `app/rules.py`: `adjudicate()`; walk CLM003 (room 18,000 vs limit 10,000 -> proportion 0.5556 -> ₹83,767).
2. `app/extract.py`: `clean_line`, `parse_bill`, `extract_claim`: OCR repair and source-page tracking.
3. `app/pipeline.py`: `process()` and `process_files()`: the arithmetic checksum with re-OCR.
4. `app/fraud.py`, `app/soap.py`, `app/worker.py`, `app/main.py`.

## Likely questions
- *Why Tesseract and not a vision LLM?* Print-quality documents, ₹0, offline, residency. Weakness: handwriting. A vision fallback hook exists (`llm.transcribe_page`) and is untested.
- *What if OCR misreads a digit?* Bills must add up; mismatch triggers re-OCR at other dpi/layout; if nothing reconciles it is flagged for a human (CLM013 is repaired, CLM008 is flagged).
- *Why approve at 95%?* Calibrated: gold "approve" gaps <= 1.5%, "partial" gaps >= 9.1%; any value between works; 95% is the midpoint.
- *Why does the fraud flag mean `query`, not `reject`?* A false accusation costs more than a human minute.
- *Idempotency?* RequestId = hash(claim, decision, amount, revision); same push twice returns the first result.
- *Scaling to 40,000/month?* Postgres + a real queue (SQS/Celery), horizontal workers, object storage; the code already separates job state from processing.
- *What is not done?* Handwriting/Hindi, officer chat, hospital network registry, Gemini path untested, single-node SQLite.
