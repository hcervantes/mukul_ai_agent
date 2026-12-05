#!/usr/bin/env python3
"""check_gold.py - preflight a hand-written gold sheet before scoring.

Catches transcription mistakes that would silently poison the eval:
- structure: known forms, required keys, integer cents
- bindings: every item's file/page must exist in the docs folder
- coverage: every page in the docs folder appears in "pages" (warn only)
- cents sanity: wages > 0, withholding >= 0, ssTax ~= 6.2% of ssWages (warn)

Usage: python eval/check_gold.py eval/gold/family_01.json --docs eval/docs/family_01
"""

import argparse
import json
import sys
from pathlib import Path

MONEY_KEYS = ["wages", "federalWithholding", "ssWages", "ssTax",
              "medicareWages", "medicareTax", "stateWages", "stateWithholding",
              "amount", "outstandingPrincipal", "propertyTaxes"]
KNOWN_FORMS = {"W-2", "1099-NEC", "1099-INT", "1099-DIV", "1099-R",
               "1099-MISC", "K-1", "1098", "SSA-1099"}
KEY_REQUIRED = {"W-2": ["employerName", "wages", "federalWithholding"],
                "1099-NEC": ["payer", "amount"], "1099-INT": ["payer", "amount"],
                "SSA-1099": ["payer", "amount"], "1098": ["payer", "amount"]}
SUFFIXES = {".pdf", ".png", ".jpg", ".jpeg"}


def fail(msg):
    print(f"FAIL: {msg}")
    return 1


def warn(msg):
    print(f"warn: {msg}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("gold")
    ap.add_argument("--docs", required=True)
    args = ap.parse_args()

    sheet = json.loads(Path(args.gold).read_text())
    docs = Path(args.docs)
    problems = 0

    if sheet.get("source") != "real-family":
        problems += warn("source != real-family")
    for key in ("setId", "difficulty", "taxYear"):
        if key not in sheet:
            problems += fail(f"missing top-level key: {key}")

    forms = (sheet.get("wageIncome") or []) + (sheet.get("otherIncome") or [])
    doc_files = {p.name for p in docs.rglob("*") if p.suffix.lower() in SUFFIXES}
    bound = set()
    for i, item in enumerate(forms):
        form = item.get("form")
        if form not in KNOWN_FORMS:
            problems += fail(f"item {i}: unknown form {form!r}")
        for key in KEY_REQUIRED.get(form, []):
            if item.get(key) in (None, ""):
                problems += fail(f"item {i} ({form}): required key {key!r} missing")
        for key in MONEY_KEYS:
            v = item.get(key)
            if v is None:
                continue
            if not isinstance(v, int):
                problems += fail(f"item {i} ({form}).{key}: {v!r} is not integer cents")
            elif v < 0:
                problems += fail(f"item {i} ({form}).{key}: negative")
        # sanity relations
        if item.get("ssWages") and item.get("ssTax") is not None:
            expect = round(item["ssWages"] * 0.062)
            if abs(item["ssTax"] - expect) > 100:
                problems += warn(f"item {i}: ssTax {item['ssTax']} != 6.2% of ssWages {item['ssWages']}")
        if item.get("medicareWages") and item.get("medicareTax") is not None:
            expect = round(item["medicareWages"] * 0.0145)
            if abs(item["medicareTax"] - expect) > 100:
                problems += warn(f"item {i}: medicareTax {item['medicareTax']} != 1.45% of medicareWages {item['medicareWages']}")
        locs = item.get("localities") or []
        if not isinstance(locs, list):
            problems += fail(f"item {i} ({form}): localities is not a list")
        else:
            seen_names = set()
            for j, loc in enumerate(locs):
                if not isinstance(loc, dict):
                    problems += fail(f"item {i} localities[{j}]: not an object")
                    continue
                nm = (loc.get("locality") or "").strip()
                if not nm:
                    problems += fail(f"item {i} localities[{j}]: missing locality name")
                if nm.upper() in seen_names:
                    problems += warn(f"item {i}: duplicate locality {nm!r}")
                seen_names.add(nm.upper())
                for key in ("localWages", "localTax"):
                    v = loc.get(key)
                    if v is None:
                        problems += fail(f"item {i} localities[{j}] ({nm}): missing {key} (use 0 if the box reads 0)")
                    elif not isinstance(v, int):
                        problems += fail(f"item {i} localities[{j}] ({nm}).{key}: {v!r} is not integer cents")
        f, p = item.get("file"), item.get("page")
        if not f or not p:
            problems += fail(f"item {i} ({form}): missing file/page binding")
            continue
        matches = [name for name in doc_files if name == f or f in name]
        if not matches:
            problems += fail(f"item {i}: bound file {f!r} not found in {docs}")
        else:
            bound.add(matches[0])

    pages = sheet.get("pages") or {}
    for fname in pages:
        if not any(fname == name or fname in name for name in doc_files):
            problems += fail(f"pages entry references unknown file {fname!r}")

    # coverage: every doc page should appear in "pages"
    for name in sorted(doc_files):
        if not any(name == f or f in name for f in pages):
            problems += warn(f"{name} not covered in 'pages' (classification unscored for it)")

    print(f"\n{len(forms)} items checked. " + ("GOLD OK" if problems == 0 else f"{problems} problem(s) above"))
    return 0 if problems == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
