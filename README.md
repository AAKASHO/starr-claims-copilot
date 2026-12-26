# Starr Health Claims Copilot

AI-first claims copilot for a health insurer (India AI Open, Round 2, Forward Deployed Engineer · Scale).
Documents in -> extracted fields with source pages -> deterministic adjudication with a reason and policy clause on every line ->
fraud signals -> officer workbench -> idempotent push to the legacy SOAP core -> audit trail and evals.

**Live:** https://starr-claims-copilot-u6fr.onrender.com · workbench `/workbench` · health `/healthz`
**Test logins:** workbench user `officer` / password `officer48` on the live deployment (`officer123` is the local default; HTTP basic; change with `WORKBENCH_USER`/`WORKBENCH_PASSWORD`).

## Results (gold set of 20 claims, reproducible: `python -m evals.run_evals -v`)
| Metric | Result |
|---|---|
| Field-level F1 (patient, admission, discharge, diagnosis, total billed) | **0.99** macro (patient 1.00, admission 1.00, discharge 0.95, diagnosis 1.00, total 1.00) |
| Payable amount | **20/20 exact**, mean abs error ₹0 |
| Decision accuracy (approve / partial / reject / query) | **20/20** |
| Cost per claim | **₹0** (OCR + code); optional LLM cost is metered in `/api/metrics` |
| Latency per claim (cold OCR, 2 CPUs) | ~3 s typical; 10-16 s when a bill needs re-OCR to reconcile |

The one missed field is CLM016's discharge date: the documents say 14 Oct (before the 16 Oct admission, the planted fraud),
the gold value is 17 Oct. It is correctly flagged `impossible_dates` and sent to `query`; the true date is not recoverable from the documents.

### Change request M7: before / after (`python -m evals.cr_eval`, `FORCE_RULES=v1 python -m evals.cr_eval`)
| Suite | Before (v1 engine) | After (shipped) |
|---|---|---|
| 7 new own cases: day-care, non-network, both, 31 Dec / 1 Jan boundary | 1/7 | **7/7** |
| Gold set payable exact / decision accuracy | 20/20 · 20/20 | 20/20 · 20/20 (no regression) |
| Unit tests (`pytest`) | 0 for v2 | 31 passing |

## Run it
```bash
# Docker (installs Tesseract + Poppler): http://localhost:8000/workbench
cp .env.example .env   # set CORE_PASSWORD (starr-sandbox for the sandbox), optional GEMINI_API_KEY
docker compose up --build

# or locally (needs tesseract-ocr and poppler-utils installed)
pip install -r requirements.txt pytest
CORE_URL=https://d1zpa9eaxy19y4.cloudfront.net CORE_PASSWORD=... uvicorn app.main:app --port 8000
pytest -q tests
python -m evals.run_evals --claims <claims dir> --gold <gold_set_20.json> --index <claims_index.json>
```

### Test hook (kept exactly as specified)
`POST /api/eval/claims` with `{"claim_id","policy_number","files":[urls],"network":true}` -> `{"status_url"}`;
`GET <status_url>` -> `{"status": "queued|processing|ready|failed", "result": {"decision","payable_amount","fields":{...},"fraud_flags":[...],"claim_type":"inpatient|daycare"}}`.
Enabled with `EVAL_HOOK_ENABLED=1` (default on; set `0` to disable).

## Feature status
| Item | Status |
|---|---|
| M1 Discovery, architecture, rollout | Done: `docs/ROLLOUT.md`, `ARCHITECTURE.md` |
| M2 Ingestion: multi-file upload, page classification, structured extraction, async + retries + progress | Done (OCR + parsing). Handwriting: not supported |
| M3 Adjudication: deterministic rules, line reasons, clause citations from the real policy text | Done |
| M4 Fraud: duplicate bills across claims, impossible dates, total mismatch, name/age mismatch | Done |
| M5 Workbench: queue, source-page links per field, approve/override with reason, metrics | Done |
| M6 SOAP adapter: sessions, retries, idempotent push, reconcile | Done (see "Not verified" below) |
| M7 Change request: day-care + non-network co-pay, versioned by date, tests, changelog, evals | Done |
| G1 Evals / G2 Audit trail | Done |
| Bonus: Docker Compose on-prem | Done. Hindi handwriting and officer chat: **not done** |

### Not verified / known limits (honest list)
- The optional Gemini calls (`app/llm.py`) were written but **not exercised end-to-end** (no key or network in my build sandbox).
  Everything reported above is the OCR + rules path.
- The SOAP adapter was written against the sandbox's published contract; member data for evals was pulled from the live sandbox
  (`evals/members.json`). The push/reconcile path is covered by design (idempotent RequestId, retry, re-login) but check its status on the deployed workbench.
- Hospital network registry is empty: network status comes from the hook flag or the officer. Unknown applies no extra co-pay.
- Hidden-claim accuracy beyond the 20 gold claims is unmeasured; across all 60 supplied claims the engine flags
  11 claims (6 total mismatches, 2 duplicate bills, 2 name/age mismatches, 1 impossible date) and decides 26 partial / 15 approve / 11 query / 8 reject.
  The 40 non-gold claims have not been hand-verified.
- SQLite + in-process queue = single node. Fine for the demo, not for 40,000 claims/month (see ARCHITECTURE trade-offs).

## AI usage log
Written with Claude (Anthropic) at the author's direction, 25-27 Dec 2026: Claude drafted the OCR/extraction code, rules engine, SOAP adapter,
workbench, tests and docs; the author approved the plan and the design split (the LLM never decides a number). Tesseract does the OCR and no
model call is made on the evaluated path. `docs/WALKTHROUGH.md` explains every module and the likely review questions.
