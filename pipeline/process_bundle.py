#!/usr/bin/env python3
"""process_bundle.py - turn one uploaded file into a validated extraction bundle.

The unit of classification is the PAGE (finding F1): every page of a client
upload is classified independently, then extracted with the field map chosen
BY the classification output (finding F5: never assume the form type).
Low-confidence / 'other' pages produce no extraction at all.

Pages WITHOUT a field map (IRS letters, receipts, spreadsheets, prior
returns, ...) get a SUMMARY instead: a preparer-oriented description of what
the page contains. A summary is description, never extraction - it does not
feed keyed entry, it orients the staff member opening the report.

The bundle this emits is the single input for report_builder.py:
{
  "sourceKey": ..., "file": ..., "processedAt": ...,
  "pages": [ {page, classification, confidence, extraction,
              validationIssues, summary, status} ],
  "formCounts": {...}
}

Usage:
  python pipeline/process_bundle.py <file> [--dpi N] [--out bundle.json]
"""

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
from run_page import (
    CLASSIFY_PROMPT, EXTRACT_PROMPT, DEFAULT_DPI, MAP_FOR_CATEGORY,
    MIN_CONFIDENCE, VISION_MODEL, call_model, page_to_b64, validate_fragment,
)
from run_page import EIN_RE

REPO = Path(__file__).resolve().parent.parent
SUMMARIZE_PROMPT = REPO / "prompts" / "summarize.txt"


def load_field_map(stem: str) -> dict:
    return yaml.safe_load((REPO / "field_maps" / f"{stem}.yaml").read_text())


def rotate_b64(img: str, degrees: int) -> str:
    """Rotate a base64 image counterclockwise by degrees (F13: sideways scans)."""
    if not degrees or degrees % 360 == 0:
        return img
    import base64
    import io

    from PIL import Image

    im = Image.open(io.BytesIO(base64.b64decode(img)))
    im = im.rotate(degrees, expand=True)
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode()


def ein_second_pass(img: str) -> str | None:
    """F14b: crop the top-left header region, upscale 2x, re-read the EIN.

    Triggered only when the main extraction produced no valid EIN. The zoom
    gives the model the tiny box b print at a readable size; the strict
    XX-XXXXXXX pattern still gates the result, so a wrong guess cannot pass.
    """
    import base64
    import io

    from PIL import Image

    im = Image.open(io.BytesIO(base64.b64decode(img)))
    w, h = im.size
    crop = im.crop((0, 0, int(w * 0.65), int(h * 0.35)))
    crop = crop.resize((crop.width * 2, crop.height * 2), Image.LANCZOS)
    buf = io.BytesIO()
    crop.save(buf, format="PNG")
    cimg = base64.b64encode(buf.getvalue()).decode()
    out = call_model(
        VISION_MODEL,
        [{"role": "system", "content": "You read Employer Identification Numbers. Respond with JSON only: {\"ein\": \"XX-XXXXXXX\"}"},
         {"role": "user", "content": "This is the top-left header area of a W-2 sheet (possibly showing one copy of several identical copies). Read the 9-digit Employer Identification Number (EIN) printed in box b, formatted XX-XXXXXXX (2 digits, hyphen, 7 digits). It is NOT the employee's SSN (###-##-####) and NOT a ZIP code (#####-####). If no XX-XXXXXXX number is visible, return {\"ein\": null}.", "images": [cimg]}],
    )
    return out.get("ein")


def summarize_page(img: str) -> dict:
    """Describe an unmapped page for staff. Description, not extraction."""
    return call_model(
        VISION_MODEL,
        [{"role": "system", "content": SUMMARIZE_PROMPT.read_text()},
         {"role": "user", "content": "Describe this document page for the preparer.", "images": [img]}],
    )


def process_page(img: str) -> dict:
    """Classify one page image, then extract (or summarize) as appropriate."""
    classification = call_model(
        VISION_MODEL,
        [{"role": "system", "content": CLASSIFY_PROMPT.read_text()},
         {"role": "user", "content": "Classify this document.", "images": [img]}],
    )
    category = str(classification.get("category", "other")).strip()
    confidence = float(classification.get("confidence", 0) or 0)
    try:
        rotation = int(classification.get("rotation") or 0)
    except (TypeError, ValueError):
        rotation = 0
    if rotation:
        try:
            img = rotate_b64(img, rotation)
        except Exception as e:  # rotation is best-effort; never block the page
            print(f"[bundle] rotation failed ({e}); extracting as-is", flush=True)
    page = {
        "classification": classification,
        "category": category,
        "confidence": confidence,
        "rotationApplied": rotation % 360,
        "extraction": None,
        "validationIssues": [],
        "summary": None,
        "status": "classified_only",
    }

    needs_summary = False
    if category not in MAP_FOR_CATEGORY:
        page["status"] = "no_map"
        needs_summary = True
    elif category == "other" or confidence < MIN_CONFIDENCE:
        page["status"] = "refused_low_confidence"
        needs_summary = True
    if not needs_summary:
        pass  # fall through to extraction below
    else:
        try:
            page["summary"] = summarize_page(img)
        except Exception as e:  # summary is best-effort; never blocks the bundle
            page["summary"] = {"error": f"summary failed: {e}"}
        return page

    field_map = load_field_map(MAP_FOR_CATEGORY[category])
    schema_hint = {f: (s or {}).get("from") or f for f, s in field_map["fields"].items()}
    user_content = (
        f"Extract the {category} fields from this image. "
        "Return JSON with exactly these keys (values or null): "
        + json.dumps(schema_hint)
        + '. Additionally include "unresolvedFields": {name: partial reading} '
        "for anything visible but illegible."
    )
    extraction = call_model(
        VISION_MODEL,
        [{"role": "system", "content": EXTRACT_PROMPT.read_text()},
         {"role": "user", "content": user_content, "images": [img]}],
    )
    unresolved = extraction.pop("unresolvedFields", {})
    clean, issues = validate_fragment(extraction, field_map)

    # F11 guard: a page classified as a form but yielding NO money field is
    # almost certainly a misrouted sheet (transmittal/summary), not a form
    # instance. Extracting from it risks keying TOTALS as one client's
    # amounts. Downgrade to "other" + summary, keep the original call visible.
    money_keys = [
        f for f, spec in field_map["fields"].items()
        if f in clean and clean[f] is not None
        and ((spec or {}).get("validate") or {}).get("type") == "cents"
    ]
    if not money_keys:
        page["originalCategory"] = page["category"]
        page["originalConfidence"] = page["confidence"]
        page["category"] = "other"
        page["status"] = "no_map"
        page["validationIssues"] = [
            "downgraded: classified as "
            f"'{page['originalCategory']}' but no keyable amounts found - "
            "likely a transmittal/summary sheet, routed to manual review"
        ]
        try:
            page["summary"] = summarize_page(img)
        except Exception as e:
            page["summary"] = {"error": f"summary failed: {e}"}
        return page

    # F14b: if no valid EIN came out of the main pass, try the header zoom.
    if category == "W-2" and not clean.get("ein"):
        try:
            candidate = ein_second_pass(img)
        except Exception as e:
            candidate = None
            print(f"[bundle] ein second pass failed: {e}", flush=True)
        if candidate and EIN_RE.match(str(candidate)):
            clean["ein"] = str(candidate)
            issues = [i for i in issues if not i.startswith("ein:")]
            issues.append("ein: recovered by header zoom pass - verify against the form")
            page["einSecondPass"] = True
        elif candidate:
            print(f"[bundle] ein second pass rejected {candidate!r}", flush=True)

    # if the employee name extracted cleanly, drop the redundant unreadable note
    if clean.get("employeeName") and unresolved.get("name"):
        unresolved.pop("name", None)

    page["extraction"] = {**clean, "unresolvedFields": unresolved}
    page["validationIssues"] = issues
    page["status"] = "extracted"
    return page


def process_file(path: Path, dpi: int = DEFAULT_DPI, source_key: str | None = None) -> dict:
    """Full bundle for one file: every page classified, extracted, validated."""
    import pymupdf

    if path.suffix.lower() in {".png", ".jpg", ".jpeg"}:
        total = 1
    else:
        total = pymupdf.open(str(path)).page_count

    pages = []
    for pno in range(1, total + 1):
        img, _ = page_to_b64(path, pno, dpi)
        result = process_page(img)
        result["page"] = pno
        pages.append(result)
        print(f"[bundle] page {pno}/{total}: {result['category']} "
              f"@ {result['confidence']:.2f} -> {result['status']}", flush=True)

    form_counts = {}
    for p in pages:
        if p["status"] == "extracted":
            form_counts[p["category"]] = form_counts.get(p["category"], 0) + 1

    return {
        "sourceKey": source_key,
        "file": path.name,
        "processedAt": datetime.now(timezone.utc).isoformat(),
        "pages": pages,
        "formCounts": form_counts,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("file")
    ap.add_argument("--dpi", type=int, default=DEFAULT_DPI)
    ap.add_argument("--out", default=None, help="write the bundle JSON to this path")
    args = ap.parse_args()

    path = Path(args.file)
    if not path.exists():
        print(f"missing file: {path}")
        return 2

    bundle = process_file(path, args.dpi)
    text = json.dumps(bundle, indent=2)
    if args.out:
        Path(args.out).write_text(text)
        print(f"[bundle] wrote {args.out}")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
