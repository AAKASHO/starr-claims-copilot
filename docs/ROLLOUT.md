# M1: Discovery, architecture and rollout plan

## Discovery: what we learned and what we would verify with the client
1. **Volume and pain**: 40,000 claims/month, 10-40 pages each, 4-day turnaround. Officers spend most time reading and
   re-keying, not deciding. Target: pre-read and pre-adjudicate so the officer reviews a decision and its evidence.
2. **Rules are mostly arithmetic**: room-rent proportion, non-payables, sub-limits, waiting periods, co-pay. These are
   deterministic and testable, so they are code. Judgement (suspicious documents) goes to humans.
3. **The core system is a legacy SOAP service** (2-6 s per call, sessions that expire after 5 min / 25 calls) and is the
   source of truth for member data. We read from it, push decisions into it, never write around it.
4. **Questions to ask Starr in week 0**: which hospitals are in the network (a registry, not per-claim guessing); the
   Annexure II day-care list; whether "unknown network" should default to network or non-network; how queries are
   communicated to hospitals; retention period for scans.

## Pilot (4 weeks, 5 officers)
| Week | Scope | Mode |
|---|---|---|
| 0 | Install in Starr's environment, connect to the core sandbox, load the policy wordings | no real claims |
| 1 | **Shadow mode**: the copilot processes every claim the 5 officers receive; officers decide as usual, nobody sees the copilot | measure agreement |
| 2 | **Assist mode**: officers see the proposed decision, the line-by-line payable, source pages and flags. They confirm or override with a reason | measure time saved |
| 3-4 | Assist on all claim types for the 5 officers; auto-prepare (not auto-send) the core push | tune, then go/no-go |

Cohort: 5 officers across plan types (Smart, Family, Senior) and including one new joiner. Start with claims under a ₹1,00,000 payable.

## Success metrics (go/no-go at end of week 4)
- Decision agreement with the officer's final decision >= 90%; payable within ₹0 on >= 85% of claims, within 2% on >= 95%.
- Median officer handling time per claim down >= 40% (from the workbench timestamps), turnaround target < 2 days.
- Fraud signals: >= 90% of officer-confirmed suspicious claims flagged; false-alarm rate <= 10% of flagged.
- Override rate tracked per rule: any rule with > 10% overrides is reviewed before expansion.
- Zero incorrect core pushes: no duplicate submissions (idempotency) and 100% reconciliation of pushed decisions.

## Risks and mitigations
| Risk | Mitigation |
|---|---|
| OCR misreads a digit and a wrong rupee amount is paid | Arithmetic checksum with re-OCR; unreconcilable bills go to `query`; officer sees the source page next to every number |
| Rules change mid-year (this brief already did) | Rules versioned by admission date; claims in the queue keep the version they were received under; changelog + tests per change |
| LLM hallucination | The LLM never produces a number or a citation; clause text is read from the policy file |
| Core system slow/unavailable or session expiry | Async queue, retries with backoff, cached member data, idempotent push, reconcile step; failures are recorded, never lost |
| Officers distrust or ignore the tool | Every decision explained line by line; overrides are one click with a required reason; shadow mode first |
| Fraudsters adapt | Flags are signals for a human, never auto-reject; the duplicate check keys on bill numbers across all history |
| Scope creep during the pilot | Change requests land as versioned rules + evals before they reach the pilot group |

## Data residency approach
- All claim documents, extracted data and the audit log stay in an **India region** (Mumbai); the database and file store sit in the same region.
- The core pipeline (OCR, parsing, rules, fraud) runs **without any external AI call**. The LLM is optional.
- If a model is used for unreadable pages, use an India-region endpoint (e.g. Vertex AI `asia-south1`), send page images only (no member master data),
  and log every call (the `audit` table) so Starr can prove what left the system.
- **On-prem option**: `docker compose up` runs the entire stack inside Starr's network with no outbound calls.
- Access: officer login, per-action audit; retention and deletion follow Starr's policy (to confirm in week 0).
