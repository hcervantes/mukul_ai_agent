#!/usr/bin/env python3
"""report_builder.py - TaxAct-ready entry report from an extraction bundle.

TaxAct has no public API and its license prohibits automated access, so this
report is a PREPARER'S ENTRY SHEET: every extracted form printed in the order
TaxAct prompts for it, money in dollars ready to key, and every unresolved
field / validation issue shown inline exactly where the keyer needs it.

Output: one self-contained HTML file (print-friendly) plus the bundle JSON
kept alongside for later integrations.

Usage:
  python pipeline/report_builder.py bundle.json --out entry_report.html
"""

import argparse
import html
import json
import sys
from pathlib import Path

# TaxAct entry order: (field, label shown to preparer, kind)
# 'cents' fields render as dollars; 'text' as-is; 'ein'/'code' verbatim.
ENTRY_ORDER = {
    "W-2": [
        ("employerName", "Employer's name", "text"),
        ("employerAddress", "Employer's address", "text"),
        ("employeeName", "Employee's name (Box E)", "text"),
        ("ein", "Employer EIN (box b)", "ein"),
        ("wages", "Box 1 - Wages, tips, other comp.", "cents"),
        ("federalWithholding", "Box 2 - Federal income tax withheld", "cents"),
        ("ssWages", "Box 3 - Social security wages", "cents"),
        ("ssTax", "Box 4 - Social security tax withheld", "cents"),
        ("medicareWages", "Box 5 - Medicare wages and tips", "cents"),
        ("medicareTax", "Box 6 - Medicare tax withheld", "cents"),
        ("state", "Box 15 - State", "code"),
        ("employerStateId", "Box 15 - Employer's state ID", "text"),
        ("stateWages", "Box 16 - State wages", "cents"),
        ("stateWithholding", "Box 17 - State income tax", "cents"),
        ("__localities__", "Boxes 18-20 - Local wages / tax (per city)", "localities"),
    ],
    "1099-NEC": [
        ("payer", "Payer's name", "text"),
        ("amount", "Box 1 - Nonemployee compensation", "cents"),
        ("federalWithholding", "Box 4 - Federal income tax withheld", "cents"),
        ("state", "Box 6 - State", "code"),
        ("stateWages", "Box 7 - State income", "cents"),
        ("stateWithholding", "Box 5 - State tax withheld", "cents"),
    ],
    "1099-INT": [
        ("payer", "Payer's name", "text"),
        ("amount", "Box 1 - Interest income", "cents"),
        ("federalWithholding", "Box 4 - Federal income tax withheld", "cents"),
    ],
    "1098": [
        ("payer", "Lender's name", "text"),
        ("amount", "Box 1 - Mortgage interest received", "cents"),
        ("outstandingPrincipal", "Box 2 - Outstanding principal (01/31)", "cents"),
        ("propertyTaxes", "Box 10 - Property taxes paid from escrow", "cents"),
    ],
    "SSA-1099": [
        ("payer", "Payer's name", "text"),
        ("amount", "Box 5 - Net benefits", "cents"),
        ("federalWithholding", "Box 6 - Voluntary federal tax withheld", "cents"),
    ],
}

S = lambda s: html.escape(str(s))


def dollars(cents):
    if cents is None:
        return ""
    return f"{cents / 100:,.2f}"


def field_rows(page):
    rows = []
    for field, label, kind in ENTRY_ORDER[page["category"]]:
        ex = page["extraction"] or {}
        # ENTRY_ORDER may use display-only names (e.g. "__localities__");
        # map them to the real extraction key.
        v = ex.get("localities") if field == "__localities__" else ex.get(field)
        unresolved = ex.get("unresolvedFields") or {}
        flagged = field in unresolved
        shown = ""
        if kind == "localities":
            for entry in (v or []):
                rows.append({
                    "label": f"Box 18/19/20 - {entry.get('locality', '?')} (local wages / tax)",
                    "value": f"{dollars(entry.get('localWages'))} / {dollars(entry.get('localTax'))}",
                    "flag": "",
                })
            if not v:
                rows.append({"label": label, "value": "(none)", "flag": ""})
            continue
        if kind == "cents":
            shown = dollars(v)
        elif v is not None:
            shown = str(v)
        rows.append({
            "label": label,
            "value": shown,
            "flag": "UNREADABLE - see image" if flagged else "",
        })
    return rows


def render_form(page, doc_idx, form_idx):
    cat = page["category"]
    rows = field_rows(page)
    issues = page.get("validationIssues") or []
    unresolved = (page["extraction"] or {}).get("unresolvedFields") or {}
    h = [f'<div class="form">']
    h.append(f'<h3>{S(cat)} <span class="muted">- document {doc_idx}, page {page["page"]}</span></h3>')
    h.append('<table><tr><th>TaxAct field</th><th>Value</th><th>Flags</th></tr>')
    for r in rows:
        cls = ' class="flag"' if r["flag"] else ""
        h.append(f'<tr{cls}><td>{S(r["label"])}</td><td class="val">{S(r["value"])}</td>'
                 f'<td class="flagcell">{S(r["flag"])}</td></tr>')
    if unresolved:
        for name, partial in unresolved.items():
            if all(not r["flag"] or name not in r["flag"] for r in rows):
                h.append(f'<tr class="flag"><td>{S(name)} (outside entry fields)</td>'
                         f'<td class="val">{S(partial)}</td><td class="flagcell">UNREADABLE</td></tr>')
    h.append('</table>')
    if issues:
        h.append('<ul class="issues">')
        for i in issues:
            h.append(f'<li>{S(i)}</li>')
        h.append('</ul>')
    else:
        h.append('<p class="clean">All checks passed.</p>')
    h.append('</div>')
    return "".join(h)


def render_report(bundle) -> str:
    pages = bundle["pages"]
    extracted = [p for p in pages if p["status"] == "extracted"]
    review = [p for p in pages if p["status"] != "extracted"]
    key = bundle.get("sourceKey") or bundle.get("file") or ""
    parts = [p for p in str(key).split("/") if p]
    client_id = parts[1] if len(parts) > 3 and parts[0] == "documents" else ""
    tax_year = parts[2] if len(parts) > 3 and parts[0] == "documents" else ""

    h = ['<!doctype html><html lang="en"><head><meta charset="utf-8">']
    h.append('<meta name="viewport" content="width=device-width, initial-scale=1">')
    h.append('<title>MukulAI Entry Report</title><style>')
    h.append("""
    body { font-family: 'Segoe UI', Arial, sans-serif; color: #111; margin: 32px; font-size: 14px; }
    h1 { font-size: 22px; margin: 0 0 4px; }
    h2 { font-size: 17px; margin-top: 28px; }
    h3 { font-size: 15px; margin: 18px 0 6px; }
    .muted { color: #666; font-weight: normal; font-size: 12px; }
    .meta { color: #555; font-size: 12px; margin-bottom: 18px; }
    table { border-collapse: collapse; width: 100%; margin-bottom: 4px; }
    th, td { border: 1px solid #ccc; padding: 5px 8px; text-align: left; }
    th { background: #f0f0f0; font-size: 12px; }
    td.val { font-family: Consolas, monospace; font-size: 14px; }
    tr.flag td { background: #fff7e0; }
    .flagcell { color: #b45309; font-size: 12px; font-weight: 600; }
    ul.issues { color: #b91c1c; font-size: 12px; margin: 2px 0 0; }
    .clean { color: #15803d; font-size: 12px; margin: 2px 0 0; }
    .box { border: 1px solid #999; padding: 10px 14px; margin: 10px 0; background: #fafafa; }
    .warn { border-color: #d97706; background: #fffbeb; }
    @media print { body { margin: 12mm; } .form { page-break-inside: avoid; } }
    """)
    h.append('</style></head><body>')
    h.append('<h1>Tax Data Entry Report</h1>')
    h.append(f'<p class="meta">Client ID: {S(client_id) or "(local file)"}'
             + (f' &middot; Tax year: {S(tax_year)}' if tax_year else '')
             + f' &middot; Source: {S(bundle.get("file"))}'
             + f' &middot; Generated: {S(bundle["processedAt"])} (MukulAI, on-premise)</p>')

    h.append(f'<h2>Summary</h2>')
    counts = ", ".join(f"{S(k)}: {v}" for k, v in (bundle.get("formCounts") or {}).items()) or "none"
    h.append(f'<div class="box"><b>Extracted forms:</b> {counts}'
             + (f' &middot; <b>Pages needing manual review:</b> {len(review)}' if review else '')
             + '</div>')

    h.append('<h2>Forms - key into TaxAct in this order</h2>')
    if not extracted:
        h.append('<div class="box warn">No forms were confidently extracted. '
                 'All pages are listed under manual review below.</div>')
    for i, p in enumerate(extracted, 1):
        h.append(render_form(p, doc_idx=i, form_idx=i))

    if review:
        h.append('<h2>Other documents (no keyable form fields)</h2>')
        h.append('<p class="muted">AI-generated descriptions to orient you - '
                 'verify against the source document. No values below are keyed entry data.</p>')
        for p in review:
            reason = {
                "no_map": "no field map for this category yet",
                "refused_low_confidence": "classification below confidence threshold or 'other'",
                "classified_only": "classified but not extracted",
            }.get(p["status"], p["status"])
            s = p.get("summary") or {}
            if not s or s.get("error"):
                h.append(f'<div class="box warn">Page {p["page"]}: {S(p["category"])} '
                         f'@ {p["confidence"]:.2f} &mdash; {S(reason)}. '
                         + (S(s.get("error", "no summary generated")) if s else "No summary generated.")
                         + ' Review the source document.</div>')
                continue
            h.append('<div class="form">')
            h.append(f'<h3>{S(s.get("documentType") or p["category"])} '
                     f'<span class="muted">- page {p["page"]} ({S(reason)})</span></h3>')
            if s.get("sender"):
                h.append(f'<p><b>From:</b> {S(s["sender"])}</p>')
            if s.get("date"):
                h.append(f'<p><b>Date:</b> {S(s["date"])}</p>')
            if s.get("summary"):
                h.append(f'<p>{S(s["summary"])}</p>')
            amounts = s.get("keyAmounts") or []
            if amounts:
                h.append('<table><tr><th>Amount on page</th><th>Value</th><th>Note</th></tr>')
                for a in amounts:
                    h.append(f'<tr><td>{S(a.get("label", ""))}</td>'
                             f'<td class="val">{S(a.get("value", ""))}</td>'
                             f'<td class="flagcell">{S(a.get("note") or "")}</td></tr>')
                h.append('</table>')
            if s.get("actionRequired"):
                h.append(f'<div class="box warn"><b>Action requested:</b> {S(s["actionRequired"])}</div>')
            h.append('</div>')

    h.append('<p class="muted">Generated by MukulAI from client documents. '
             'AI extraction is a preparation aid; the preparer remains responsible '
             'for verifying every entry against the source document.</p>')
    h.append('</body></html>')
    return "".join(h)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("bundle", help="bundle JSON from process_bundle.py")
    ap.add_argument("--out", default="entry_report.html")
    args = ap.parse_args()

    bundle = json.loads(Path(args.bundle).read_text())
    Path(args.out).write_text(render_report(bundle), encoding="utf-8")
    print(f"[report] wrote {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
