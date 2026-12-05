# Real family document eval set — protocol

Set ID: `family_01` (add `family_02`, ... as more families land; one folder + one
gold sheet per family). Difficulty tag: `"real"`. Source: `"real-family"`.

## What to collect (per family)
A COMPLETE document set for one tax year, exactly as the client actually
uploaded it — do not clean it up. That is the point: this set measures the
pipeline on real input, including:
- multiple W-2s, 1099s of various kinds, 1098 if they own a home
- at least a couple of PHONE-PHOTO pages (crumpled paper, shadows, skew)
- at least one long-tail item (IRS letter, receipt, spreadsheet) so the
  summary path gets real-world use
- a multi-page mixed upload if the client sent one (tests F1: page-unit
  classification)

Target: 2-3 families. If they have unusually rich or poor returns, keep
them anyway — variety beats curation.

## Redaction rules (BEFORE anything touches the repo or the eval folders)
1. **SSNs: redact in the PDF/image itself** — draw opaque boxes over every
   SSN (taxpayer, spouse, dependents, employers' EINs may stay). Use a PDF
   editor with true redaction (removes the text layer, not just a black
   rectangle on top — e.g., PDF-XChange, Acrobat redaction). Verify by
   re-opening the file and trying to select/copy the area: nothing there.
2. **Do NOT alter any money value, box position, or layout.** The pipeline
   must see exactly what it would see in production; only identity is
   removed, not content.
3. **File naming**: keep it boring and unique — `w2_primary.pdf`,
   `w2_spouse.pdf`, `nec_side_gig.jpg`, `irs_letter.pdf`, ... Photos
   keep their original format (`.jpg`); do not convert.
4. Drop the files in `eval/docs/family_01/`. This folder is GITIGNORED by
   design (client data, even redacted, stays local).

## Gold sheet
Hand-write `eval/gold/family_01.json` BEFORE looking at any pipeline
output (floor truth discipline: gold written from the documents, with
citations, before the pipeline sees them). Copy the JSON skeleton from
`eval/gold/TEMPLATE.md`. Rules:
- money in integer cents; `null` for genuinely blank boxes
- bind every item with `"file"` and `"page"` so the matcher is deterministic
- add top-level `"pages"`: {`"<file>.pdf"`: {`"<page>"`: "<expected category>"}}
  for every page including long-tail pages (expected category can be
  "letter", "receipt", "other" — classification accuracy is scored, refusal
  behavior is the interesting number)
- add `"expectedWarnings"` where a human would squint — the unresolved
  precision metric uses them
- GITIGNORED as well (deny-by-default; only `synthetic_*` gold is committed)

## Preflight, then run
```bash
python eval/check_gold.py eval/gold/family_01.json --docs eval/docs/family_01
python pipeline/run_eval.py            # only the new pages run; synthetic results are reused
python eval/score.py --markdown eval/RESULTS.md
```

The numbers that matter for this set: field accuracy (now honest — real
print quality, real photos), and inventions (STILL must be 0; a wrong
"blank" on a real client document is the trust failure).
