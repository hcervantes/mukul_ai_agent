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

## F10 - Real-document baseline: two family sets (phone photos, HEIC->jpg)

- Sets: family_01 (2 W-2s incl. OH localities boxes 18-20, 1099-NEC $887K), family_02 (1099-NEC w/ state boxes 5-7, 4 IRS letters, 3 spreadsheets). Difficulty tag "real"; results NEVER blended with synthetic.
- Headline trust metric: **0 invented fields on real client documents** across both sets. Blank/zero boxes stayed empty; no hallucinated SSNs/employers/amounts. The F5 discipline held on real photos.
- Field accuracy (post map-fixes): family_01 ~30/31 (sole miss: 1-cent medicareTax, paper-vs-model arbitration pending), family_02 6/6 (100%). Classification: family_01 3/3; family_02 8/9 — see F11.
- Real-world misses that synthetic could not catch, both fixed in maps (commit 816c28b):
  1. Payer address bleed: model returned payer NAME + full mailing address block. Fix: name-only clause added to all four 1099-family maps (W-2 map already had it).
  2. Printed $0.00 read as null: NEC box 4 printed 0.00, model returned null (absent). Fix: "a printed zero is a value" rule on withholding fields.
- Process findings (eval-harness lessons, keep visible):
  - Version skew: banked results go stale when field maps change — scorer demands new fields, old records have none. Reprocess a set's results after any map change touching it (rm eval/results/<set>/*.json; runner reprocesses only missing pages).
  - A placeholder category in gold ("<WHAT IT ACTUALLY IS>") sailed through preflight (which checks files, not category vocabulary) and scored as a classification miss. Category strings are scored by exact ==; preflight only validates filenames.
  - Gold-sheet realism worked as designed: local wage bases that don't sum to box 1 (correct, not fixed), $0.00 vs blank distinction exercised, two-family household W-2s.
- Next: W-2 box 15 state ID + NEC boxes 5-7 are now map-complete for OH practice; remaining known gap is 1099-INT/SSA state boxes (untested on real docs).

## F11 - Classifier calls 1099 transmittal cover sheet "1099-NEC" at 0.95 confidence

- Input: payer's summary list of all 1099s issued (1096-style transmittal, one page). Classifier: 1099-NEC (0.95). Correct answer: "other" — nothing keyable; a transmittal is not a form instance.
- Why it matters: high-confidence wrong classification routes an unkeyable page into a field map, inviting extraction hallucination on a summary page (amounts printed on a 1096 are TOTALS, not the payer's per-recipient amounts — extracting would key wrong numbers).
- Mitigation applied: classify prompt now names transmittals/summary sheets as "other" (commit 0d4f21). Re-tested on this document: STILL 1099-NEC (0.95) — the clause was not enough for this page; the sheet apparently presents form-like content strongly enough to override prose guidance. Standing miss (cls 8/9 on family_02 is the honest number). Next options: few-shot example in the prompt (a transmittal and its correct "other" label), or a post-classify guard rule (page with form category but zero extractable per-recipient fields downgrades to "other").

## F12 - Localities rows crashed report_builder: KeyError 'flag' (production incident, Dec 5)

- W-2s with boxes 18-20 populated built rows with keys "shown"/"flagged"/"unresolved", but the render loop reads "value"/"flag" -> KeyError 'flag' after successful extraction, on every W-2 with local wages. 4 real client bundles failed 3 attempts each and parked as failed_permanent.
- Fixed (421f62): locality rows use the same {"label","value","flag"} shape as all other rows.
- Lesson 1: row schema in field_rows is an implicit contract with render_form; adding a new "kind" needs the row keys checked against the render loop, not just against the eval harness (synthetic + family sets have no localities populated, so Phase 0 was green while prod was red - eval blind spot, add a synthetic W-2 with boxes 18-20 filled).
- Lesson 2: failed_permanent does not self-heal on code fix; must requeue jobs in worker_state.db.
- Lesson 3: worker failure messages should include the traceback, not just the exception repr (bare 'flag' cost an afternoon of guessing).

## F13 - Live sideways multi-copy W-2 test (Dec 9): validator catches SSN-as-EIN; localities missed

- Test upload: real-world worst case - W-2 sheet rotated 90 deg with MULTIPLE copies of the same W-2 on one page (Copy 1/2 style employer printout), localities in tiny print at bottom of each copy.
- WORKED AS DESIGNED: model grabbed the employee SSN (###-##-####) for box b EIN -> EIN pattern validator rejected it -> flagged in report, nothing wrong reached keyed entry. Mechanical validation is the safety net on degraded input.
- MISSED: two locality entries (boxes 18-20) not extracted - tiny print + rotation + multi-copy layout; model returned empty rather than guessing (safe direction, still a miss).
- Fixes: ein hint now names box b format/location and forbids the box d SSN; new fields employerAddress + employeeName (Box E); localities hint now instructs multi-copy sheets (read the clearest copy), rotated pages, and "visibly present but blurry -> unresolvedFields, never []".
- Structural note: composite multi-copy pages are a REAL recurring input class (employer printouts, scanner sheets). Extraction handles them since copies are identical, but localities-print and copy-mixing needs watching.
- VERIFIED Dec 9 (second live test, same doc): classify now returns "rotation"; bundle rotated 90 before extraction -> BOTH locality entries extracted (Miamisburg, Loveland) that two rounds of hint-tuning could not get. PREPROCESSING BEATS PROMPTING for degraded input (the product lesson). Remaining: EIN now returns NULL instead of a wrong number (honest failure; validator still the net); hint updated to name the every-copy-top-left location and exclude SSN/ZIP. If EIN still nulls on this class, next escalation is a crop-and-zoom second pass on the box b region, not more prose.

## F14 - Report rendered "(none)" for localities that WERE extracted (render-layer bug, Dec 10)

- Symptom: bundle JSON showed both locality entries (Miamisburg, Loveland); the HTML report showed "(none)" for the same run. field_rows looked up ENTRY_ORDER's display name "__localities__" in the extraction, but the extractor writes the key "localities" -> lookup always None.
- Broken since the localities feature shipped, invisible because eval scores the JSON bundle and never checks the HTML. Same class as F12: the render layer has no eval coverage. eval blind spot #2.
- Fix: field_rows maps "__localities__" -> "localities" (display-name indirection documented).
- Lesson: the eval needs an HTML-level smoke check: for a known bundle, assert key fields appear in the rendered report text (string search), so JSON-vs-HTML drift can never ship silently again.
