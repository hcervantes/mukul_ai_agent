#!/usr/bin/env python3
"""score.py v2 - score pipeline results against gold sheets.

Metrics (reported per set, NEVER blended across difficulty tags):
- classification_accuracy: pages whose category matches gold (only where gold
  records the expected category for that page).
- field_accuracy: exact-cents (or exact-string for ein/state) matches over
  every gold field that has a non-null value.
- invention_rate: pipeline filled a field that gold marks null/absent.
  An invented value is a SERIOUS failure -> non-zero exit.
- unresolved_precision: pipeline "unresolvedFields" that gold also marks
  unresolved/absent (a correct refusal, not a score penalty).

Gold linkage: a gold item may carry "file"/"page" to bind it to one result
page; otherwise items are matched to extracted pages of the same form type
by best field overlap (greedy, each page used once).

Usage:
  python eval/score.py [--docs eval/docs] [--gold eval/gold] [--results eval/results]
"""

import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path

MONEY_BY_FORM = {
    "W-2": ["wages", "federalWithholding", "ssWages", "ssTax",
            "medicareWages", "medicareTax", "stateWages", "stateWithholding"],
    "1099-NEC": ["amount", "federalWithholding", "stateWages", "stateWithholding"],
    "1099-INT": ["amount", "federalWithholding"],
    "SSA-1099": ["amount", "federalWithholding"],
    "1098": ["amount", "outstandingPrincipal", "propertyTaxes", "federalWithholding"],
}
STRING_BY_FORM = {
    "W-2": ["employerName", "ein", "state", "employerStateId"],
    "1099-NEC": ["payer", "state"], "1099-INT": ["payer"],
    "SSA-1099": ["payer"], "1098": ["payer"],
}


def load_results(results_dir: Path) -> dict:
    """{setId: [page records]} for every result JSON."""
    sets = defaultdict(list)
    for path in sorted(results_dir.rglob("*.json")):
        try:
            record = json.loads(path.read_text())
        except json.JSONDecodeError:
            continue
        sets[record.get("setId", path.parent.name)].append(record)
    return sets


def field_match(gold_value, actual_value, kind):
    if kind == "cents":
        return actual_value == gold_value  # both integer cents or None
    a = (actual_value or "").strip().upper()
    g = (gold_value or "").strip().upper()
    return a == g and a != ""


def match_items(gold_items, pages):
    """Greedy match gold items -> extracted pages of the same form type."""
    used = set()
    pairs = []
    for item in gold_items:
        form = item.get("form")
        candidates = [
            (i, p) for i, p in enumerate(pages)
            if i not in used and p.get("classification", {}).get("category") == form
        ]
        if item.get("file") and item.get("page"):
            wanted = (item["file"], item["page"])
            candidates = [
                (i, p) for i, p in candidates
                if Path(p.get("file", "")).name == wanted[0] and p.get("page") == wanted[1]
            ]
        if not candidates:
            pairs.append((item, None))
            continue
        def overlap(entry):
            p = entry[1]
            ex = p.get("extraction") or {}
            keys = MONEY_BY_FORM.get(form, []) + STRING_BY_FORM.get(form, [])
            return sum(1 for k in keys if ex.get(k) is not None and item.get(k) is not None)
        best = max(candidates, key=overlap)
        used.add(best[0])
        pairs.append((item, best[1]))
    return pairs


def score_set(set_id, gold, pages):
    """Score one eval set. Returns a stats dict."""
    stats = {
        "setId": set_id,
        "difficulty": gold.get("difficulty", "?"),
        "source": gold.get("source", "?"),
        "goldFields": 0, "matched": 0, "invented": 0, "missing": 0,
        "inventions": [], "misses": [],
        "unresolvedCorrect": 0, "unresolvedTotal": 0,
        "clsTotal": 0, "clsCorrect": 0,
        "goldItems": 0, "matchedItems": 0, "unmatchedItems": [],
    }
    # classification accuracy where gold records expected categories per page
    for filename, expected in (gold.get("pages") or {}).items():
        for page_no, expected_cat in expected.items():
            stats["clsTotal"] += 1
            rec = next(
                (p for p in pages
                 if Path(p.get("file", "")).name == filename and p.get("page") == int(page_no)),
                None,
            )
            if rec and rec.get("classification", {}).get("category") == expected_cat:
                stats["clsCorrect"] += 1

    forms = (gold.get("wageIncome") or []) + (gold.get("otherIncome") or [])
    stats["goldItems"] = len(forms)
    extracted = [p for p in pages if p.get("status") == "extracted"]  # items only score against extractions
    for item, page in match_items(forms, extracted):
        if page is None:
            stats["unmatchedItems"].append(item.get("form", "?"))
            continue
        stats["matchedItems"] += 1
        form = item.get("form")
        extraction = page.get("extraction") or {}
        unresolved = extraction.get("unresolvedFields") or {}
        for key in MONEY_BY_FORM.get(form, []):
            gold_v = item.get(key, None)
            actual_v = extraction.get(key, None)
            if gold_v is None:
                if actual_v is not None:
                    stats["invented"] += 1
                    stats["inventions"].append(
                        f"{form}.{key}={actual_v} (gold: absent)")
                continue
            stats["goldFields"] += 1
            if field_match(gold_v, actual_v, "cents"):
                stats["matched"] += 1
            else:
                stats["missing"] += 1
                stats["misses"].append(
                    f"{form}.{key}: gold={gold_v} got={actual_v} ({Path(page.get('file','')).name} p{page.get('page')})")
        for key in STRING_BY_FORM.get(form, []):
            gold_v = item.get(key, None)
            actual_v = extraction.get(key, None)
            if gold_v is None:
                continue  # optional strings; absence is not invention-tested v1
            stats["goldFields"] += 1
            if field_match(gold_v, actual_v, "string"):
                stats["matched"] += 1
            else:
                stats["missing"] += 1
                stats["misses"].append(
                    f"{form}.{key}: gold={gold_v!r} got={actual_v!r}")
        # localities (W-2 boxes 18-20): repeating group, matched by locality name
        for g_loc in (item.get("localities") or []):
            a_locs = extraction.get("localities") or []
            a_loc = next((a for a in a_locs
                          if (a.get("locality") or "").strip().upper() == (g_loc.get("locality") or "").strip().upper()), None)
            if a_loc is None:
                stats["missing"] += 2
                stats["misses"].append(
                    f"{form}.localities[{g_loc.get('locality')}]: locality not extracted")
            else:
                for key in ("localWages", "localTax"):
                    stats["goldFields"] += 1
                    if a_loc.get(key) == g_loc.get(key):
                        stats["matched"] += 1
                    else:
                        stats["missing"] += 1
                        stats["misses"].append(
                            f"{form}.localities[{g_loc.get('locality')}].{key}: "
                            f"gold={g_loc.get(key)} got={a_loc.get(key)}")
        # unresolved precision: pipeline refused a field gold also lacks
        gold_keys = set(item.keys())
        for key in unresolved:
            stats["unresolvedTotal"] += 1
            if item.get(key, None) is None and key not in gold_keys:
                stats["unresolvedCorrect"] += 1
    return stats


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--gold", default="eval/gold")
    ap.add_argument("--results", default="eval/results")
    ap.add_argument("--markdown", default=None, help="also write a summary .md")
    args = ap.parse_args()

    gold_dir, results_dir = Path(args.gold), Path(args.results)
    gold_sets = sorted(gold_dir.glob("*.json"))
    if not gold_sets:
        print(f"no gold sheets in {gold_dir} - build the corpus first")
        return 2
    results = load_results(results_dir)

    all_stats, invented_total = [], 0
    for gold_path in gold_sets:
        gold = json.loads(gold_path.read_text())
        set_id = gold.get("setId", gold_path.stem)
        pages = results.get(set_id, [])  # all pages: classification happens on refused pages too
        stats = score_set(set_id, gold, pages)
        all_stats.append(stats)
        invented_total += stats["invented"]

    lines = ["# Eval results", "",
             "| set | difficulty | items | cls acc | field acc | invented | unresolved prec |",
             "|---|---|---|---|---|---|---|"]
    for s in all_stats:
        cls = f"{s['clsCorrect']}/{s['clsTotal']}" if s["clsTotal"] else "-"
        fa = f"{s['matched']}/{s['goldFields']} ({100*s['matched']/max(1,s['goldFields']):.1f}%)"
        up = f"{s['unresolvedCorrect']}/{s['unresolvedTotal']}" if s["unresolvedTotal"] else "-"
        lines.append(f"| {s['setId']} | {s['difficulty']} | {s['matchedItems']}/{s['goldItems']} "
                     f"| {cls} | {fa} | {s['invented']} | {up} |")
    lines.append("")
    serious = [f for s in all_stats if s["inventions"]]
    if serious:
        lines.append("## INVENTIONS (serious - pipeline filled fields gold marks absent)")
        for s in all_stats:
            for i in s["inventions"]:
                lines.append(f"- {s['setId']}: {i}")
    for s in all_stats:
        if s["misses"] or s["unmatchedItems"]:
            lines.append(f"## {s['setId']} misses")
            for m in s["misses"][:20]:
                lines.append(f"- {m}")
            if s["unmatchedItems"]:
                lines.append(f"- unmatched gold items: {s['unmatchedItems']}")
    report = "\n".join(lines)
    print(report)
    if args.markdown:
        Path(args.markdown).write_text(report + "\n")
        print(f"\nwrote {args.markdown}")

    if invented_total:
        print(f"\nFAIL: {invented_total} invented field(s) - serious failure")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
