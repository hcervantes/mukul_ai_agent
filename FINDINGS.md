# MukulAI — FINDINGS

## F8 — Phase 1 E2E: upload → TaxAct entry report, VERIFIED (Nov 30, 2026)

- Full loop proven on mukulai-box1: Spaces object under documents/{userId}/{taxYear}/{id} → poll_worker --once → per-page classify/extract/validate (process_bundle.py) → TaxAct entry report (report_builder.py) written to reports/{userId}/{taxYear}/{id}.html (+ .json bundle).
- New modules this phase: pipeline/process_bundle.py (page-unit bundle), pipeline/report_builder.py (TaxAct entry-order sheet, inline flags, manual-review section), pipeline/poll_worker.py (poll, SQLite idempotency, 3-attempt retry, reports/-only writes; portal objects never moved).
- Deployment: systemd mukulai-worker.service, enabled, EnvironmentFile=.worker.env (chmod 600, gitignored), venv python path, Restart=always/30s, After=ollama.service.
- Credentials: DO Spaces keys are SCOPED per key: key-mukulai-box (worker) vs key-bgc-upload (portal). Read-only key can't upload reports — worker needs write.
- State DB at repo root: worker_state.db (jobs table, status done/error/failed_permanent).
- Gotchas: env exports don't survive new shells (use .worker.env + set -a); heredocs mangle when pasted from chat — prefer python -c one-liners for remote ops.
- Next: portal-side E2E (real upload through mybgctax.com → confirm → reports/), staff report-visibility page, W-2 boxes 4/6 field map, eval corpus.

## F9 — Phase 0 eval harness validated; synthetic baseline recorded (Dec 5, 2026)

- eval/score.py (real scorer): per-set field accuracy (exact cents), invention rate (any invention = run FAIL, exit 1), unresolved precision (correct refusals rewarded), classification accuracy; clean/photo never blended.
- eval/gen_fixtures.py: deterministic (seed 42) synthetic corpus — 8 W-2s (half with state lines deliberately blank -> invention trap), 1099-NEC, 1099-INT, 1 letter (must be refused); photo set = degraded copy (skew/blur/noise/contrast). Ground truth exact by construction; gold items bound by file+page.
- Baseline (synthetic, BOTH sets): 10/10 items matched, 82/82 fields exact (100%), 0 inventions, letter correctly refused (no_map, no extraction). Machine-drawn Helvetica at 150dpi = easiest possible input; this validates the CHAIN, not real-world accuracy.
- Trust result: 0 inventions on blank-state W-2s — the pipeline leaves blank what is blank (the F5 discipline, now measured).
- Gotchas fixed en route: gold_photo shallow-copy double-append; pymupdf import; gitignore now deny-by-default for real gold sheets (eval/gold/* allowlists synthetic_* only — future family_*.json contains client data).
- Next on this track: sanitized REAL family documents as a third set (owner redaction time, not code). Synthetic 100% must never appear in customer-facing claims.
