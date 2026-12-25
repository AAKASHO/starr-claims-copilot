# Architecture

```mermaid
flowchart LR
  U[Officer / test hook] -->|upload or POST /api/eval/claims| API[FastAPI]
  API -->|insert 'queued'| DB[(SQLite: claims, bills, audit, policies)]
  API -->|enqueue| W[Worker pool, 3 attempts + backoff]
  W --> OCR[pdftoppm + Tesseract, cached by file hash]
  OCR --> EX[Page classifier + extractor, source page kept per field]
  W --> CORE[SOAP adapter]
  CORE -->|GetPolicy: plan, DOB, sum insured, policy start| EX
  EX --> RULES[Rules engine v1/v2 by admission date]
  EX --> FRAUD[Fraud signals]
  RULES --> DEC[Decision: approve / partial / reject / query]
  FRAUD --> DEC
  DEC --> DB
  DB --> WB[Officer workbench: queue, claim view, override, metrics]
  WB -->|approve / override + reason| AUD[(Audit log)]
  WB -->|SubmitClaimDecision, idempotent RequestId| CORE
  LLM[Gemini, optional] -.->|vision fallback, plain-language explanation| W
```

## Principle: the LLM never decides a number
Everything that changes money or outcome is plain, tested code: the extracted fields feed `app/rules.py`
(room-rent proportion, non-payables, waiting periods, cataract sub-limit, co-pay, day-care, non-network) and
`app/fraud.py`. The LLM is optional and sits at the edges (reading pages OCR cannot read, and explaining an
already-computed decision). Reasons: reproducibility (same input -> same rupee), auditability (each line
carries a clause), cost (the full pipeline costs ₹0 per claim without an LLM) and data residency (fewer
documents leave the India region). Citations come from the **actual policy text**: `app/policy_text.py` returns
the clause wording for each clause the engine applied, so a citation cannot be hallucinated.

## Components
| File | Responsibility |
|---|---|
| `app/ocr.py` | PDF -> page images -> Tesseract, per page, cached on file hash + dpi + layout mode |
| `app/extract.py` | Page classification (bill, discharge, prescription, ID, lab, other) and structured extraction. Repairs OCR damage (`107, 800.00`, `600. 00`, `400.90` paise noise). Each field remembers `file` + `page` |
| `app/pipeline.py` | Orchestration. **Self-consistency check**: if bill lines do not add up to the printed total, re-OCR at other dpi/layout; accept a variant only if its lines reconcile with a total the document prints. If no variant reconciles the gap is real: `total_mismatch` |
| `app/rules.py` | Versioned rules (`v1` < 2027-01-01 <= `v2`). Returns line-by-line payable with reason + clause |
| `app/fraud.py` | duplicate_bill, impossible_dates, total_mismatch, name_age_mismatch |
| `app/soap.py` | SOAP 1.1 client: session lifecycle, retries, idempotent submit, status reconcile |
| `app/worker.py` | Queue consumer: progress steps, retries (3 attempts, exponential backoff), failure recorded, never raised to the API |
| `app/main.py` | Test hook, workbench, override, push/reconcile, metrics |
| `evals/` | Gold-set evals and change-request evals |

## Data model (SQLite)
- `claims(id, claim_id, policy_number, status, progress, attempts, network, files_json, result_json, decision, payable, claim_type, officer_decision, officer_payable, officer_reason, core_ref, core_status, created, finished)`
- `bills(claim_id, bill_no, total)`: duplicate-bill detection across claims (same bill number in a different claim)
- `audit(ts, claim_id, actor, action, detail)`: every automated and human action: receive, auto_decision (with rules version), override (from/to + reason), core push, reconcile, failures
- `policies(policy_number, json)`: member cache from the core system, so a claim is not blocked by a 2-6 s SOAP call twice

## Decisions and trade-offs
- **Tesseract + regex first, LLM second.** The synthetic documents are print-quality; OCR + parsing reaches F1 0.99
  on the gold set at zero marginal cost and works offline. Cost: it will not read handwriting (the Hindi bonus is not done);
  `app/llm.py` has a Gemini vision fallback hook that I could not exercise from my sandbox, so treat it as untested.
- **OCR is noisy in a predictable way**, so I treat arithmetic as a checksum rather than trusting any single read.
  The same logic that catches a tampered bill (lines != total) is used to *repair* an OCR misread (15,000 read as 15,900).
- **approve vs partial**: approve = payable >= 95% of billed (only trivial non-payables removed), partial below.
  Calibrated on the gold set: the largest "approve" gap is 1.5% of billed and the smallest "partial" gap is 9.1%, so 95% sits in the empty band between them; documented in `pipeline.APPROVE_RATIO`.
- **Fraud flags always route to `query`**: the system never auto-rejects on suspicion, a human decides.
- **Duplicate bills are compared across claims, not within one**: scans can legitimately repeat a page in a single claim.
- **Idempotency**: the SOAP `RequestId` is a hash of claim + decision + amount + revision. Re-clicking "push" or a retry
  after a timeout returns the first result; an officer override creates a new revision and a new RequestId.
- **SQLite on a single node** is a demo trade-off; the schema maps 1:1 to Postgres and the queue is a thin layer over `claims.status`.
- **Network status unknown** (the hospital is not in a registry yet): no extra co-pay is applied and the workbench shows it in red for the officer to set.

## Data residency
Hosting region and model endpoint are configuration, not code. Deploy in an India region (Mumbai); documents never leave
the deployment unless `GEMINI_API_KEY` is set, and then only page images for unreadable pages go to an India-region endpoint
(Vertex AI `asia-south1`). Details and the on-prem option (Docker Compose, no LLM) are in `docs/ROLLOUT.md`.
