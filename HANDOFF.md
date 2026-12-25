# Handoff (Claude Code session)

Goal: finish the Starr Health Claims Copilot (India AI Open, Round 2). Deadline: Sun 27 Dec 2026, 11:59 PM IST. Solo round; 50% live project, 50% 20-min AI code walkthrough.

## State
- App, rules engine (v1 before 2027-01-01, v2 from it; M7 day-care + non-network co-pay), fraud flags, SOAP adapter, workbench, evals, tests are done. See README.md, ARCHITECTURE.md, CHANGELOG.md, docs/.
- Gold set: 20/20 payable and decision, field F1 0.99. Change-request evals: 1/7 before, 7/7 after. pytest: 31 pass.
- Public repo created: github.com/AAKASHO/starr-claims-copilot (push from this folder: `git push -u origin main`).

## To do
1. Push to GitHub (if not done). Keep adding real commits on later days; do not backdate.
2. Deploy to Render from render.yaml / Dockerfile (user signs in with Google in the browser). Env vars: CORE_URL=https://d1zpa9eaxy19y4.cloudfront.net, CORE_USER=sandbox, CORE_PASSWORD (secret, entered by the user in Render, never committed), GEMINI_API_KEY (secret, user enters), WORKBENCH_PASSWORD, EVAL_HOOK_ENABLED=1. Add a disk for /data if needed.
3. Verify the live link works in incognito: /healthz, POST /api/eval/claims then GET status_url, workbench login, SOAP push and reconcile.
4. Replace `<LIVE_URL>` in README.md, commit, push.
5. Untested: Gemini path (app/llm.py). Not built: Hindi handwriting, officer chat (bonus).
6. Submission needs: repo link, live link (up until 31 Jan), 3-line "what you built" (max 600 chars), and the user ticking the "I built this myself" box himself.

## Rules
- The LLM never decides a number; rules and fraud checks are plain code.
- No secrets in files or git history. Test data (claims pack, data/) is gitignored.
- Hook contract: POST /api/eval/claims {claim_id, policy_number, files, network} -> {status_url}; GET returns {status, result{decision, payable_amount, fields, fraud_flags, claim_type}}.
