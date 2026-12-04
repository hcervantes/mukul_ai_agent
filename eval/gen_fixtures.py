#!/usr/bin/env python3
"""gen_fixtures.py - deterministic synthetic eval corpus generator.

Runs ON THE BOX (needs reportlab + Pillow). Produces:
  eval/docs/synthetic_clean/<name>.pdf   - crisp rendered forms
  eval/docs/synthetic_photo/<name>.pdf  - skewed/noisy/low-contrast versions
  eval/gold/synthetic_clean.json        - exact ground truth (cents)
  eval/gold/synthetic_photo.json

Ground truth is exact BY CONSTRUCTION: values are chosen first, then drawn,
so gold never needs hand-transcription. Deterministic seed -> reproducible.

Cases covered deliberately:
- W-2 with state lines, W-2 WITHOUT state lines (gold null -> invention test)
- 1099-NEC, 1099-INT, 1098
- one 'letter' page that must classify as other/refused (no gold item)

Usage:  python eval/gen_fixtures.py [--seed 42] [--count 8]
"""

import argparse
import json
import random
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

from reportlab.lib.pagesizes import LETTER
from reportlab.pdfgen import canvas

REPO = Path(__file__).resolve().parent.parent
DOCS = REPO / "eval" / "docs"
GOLD = REPO / "eval" / "gold"


def money(cents: int) -> str:
    return f"{cents / 100:,.2f}"


def cents(x) -> int:
    return int(Decimal(str(x)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP) * 100)


def draw_w2(c, rng, with_state=True):
    """Draw a simplified but realistic W-2. Returns the gold item."""
    employer = rng.choice(["ACME INDUSTRIES LLC", "GLOBAL TECH SYSTEMS INC",
                          "HARBORVIEW MEDICAL GROUP", "SUNBELT LOGISTICS CORP"])
    ein = f"{rng.randint(10,99)}-{rng.randint(1000000,9999999)}"
    wages = cents(rng.randrange(28000, 145000, 37))
    fw = cents(round(wages / 100 * rng.uniform(0.08, 0.18), 2))
    ss_wages = min(wages, cents(176100 * 100)) if wages > 17610000 else wages  # cap logic simplified
    ss_wages = wages if wages <= 17610000 else 17610000
    med_wages = wages
    ss_tax = cents(round(ss_wages * 0.062 / 100, 2))
    med_tax = cents(round(med_wages * 0.0145 / 100, 2))
    state, st_wages, st_tax = None, None, None
    if with_state:
        state = rng.choice(["OH", "TX", "NY", "FL"])
        st_wages = wages
        st_tax = cents(round(wages * rng.uniform(0.02, 0.05), 2))

    c.setFont("Helvetica-Bold", 13)
    c.drawString(72, 720, "Form W-2 Wage and Tax Statement")
    c.setFont("Helvetica", 9)
    c.drawString(72, 700, f"{employer}")
    c.drawString(72, 686, f"Employer's name, address, and ZIP code")
    c.drawString(400, 700, f"Employer identification number  {ein}")

    rows = [
        ("1 Wages, tips, other compensation", money(wages)),
        ("2 Federal income tax withheld", money(fw)),
        ("3 Social security wages", money(ss_wages)),
        ("4 Social security tax withheld", money(ss_tax)),
        ("5 Medicare wages and tips", money(med_wages)),
        ("6 Medicare tax withheld", money(med_tax)),
    ]
    y = 640
    c.setFont("Helvetica", 9)
    for label, val in rows:
        c.drawString(72, y, label)
        c.drawRightString(540, y, val)
        y -= 16
    if with_state:
        y2 = 540
        c.drawString(72, y2, f"15 State  {state}")
        c.drawString(200, y2, f"16 State wages  {money(st_wages)}")
        c.drawString(380, y2, f"17 State income tax  {money(st_tax)}")
    item = {"form": "W-2", "employerName": employer, "ein": ein,
            "wages": wages, "federalWithholding": fw,
            "ssWages": ss_wages, "ssTax": ss_tax,
            "medicareWages": med_wages, "medicareTax": med_tax,
            "state": state, "stateWages": st_wages, "stateWithholding": st_tax}
    return item


def draw_1099(c, rng, form):
    payer = rng.choice(["BLUE SKY CONSULTING INC", "FIRST FIDELITY BANK",
                        "PINNACLE FINANCIAL SERVICES", "SOCIAL SECURITY ADMINISTRATION"])
    amount = cents(rng.randrange(1200, 88000, 13))
    fw = cents(amount * rng.choice([0, 0, 0, 10])) // 100 * 100
    fw = cents(0) if rng.random() < 0.6 else cents(round(amount * 0.10, 2))
    box, title = {
        "1099-NEC": ("1 Nonemployee compensation", "Form 1099-NEC"),
        "1099-INT": ("1 Interest income", "Form 1099-INT"),
    }[form]
    c.setFont("Helvetica-Bold", 13)
    c.drawString(72, 720, title)
    c.setFont("Helvetica", 9)
    c.drawString(72, 700, f"PAYER'S name  {payer}")
    c.drawString(72, 660, f"{box}")
    c.drawRightString(540, 660, money(amount))
    c.drawString(72, 640, "4 Federal income tax withheld")
    c.drawRightString(540, 640, money(fw))
    return {"form": form, "payer": payer, "amount": amount, "federalWithholding": fw}


def draw_letter(c, rng):
    """A page that must be REFUSED (classify other / no extraction)."""
    c.setFont("Helvetica", 11)
    c.drawString(72, 720, "Dear Taxpayer,")
    c.drawString(72, 700, "This letter confirms your appointment on file.")
    for i, line in enumerate([
        "Please bring identification and prior year documents.",
        "Our office hours are 9am to 5pm, Monday through Friday.",
        "Sincerely, The Office"]):
        c.drawString(72, 680 - i * 18, line)


def render_page(path: Path, drawer):
    c = canvas.Canvas(str(path), pagesize=LETTER)
    drawer(c)
    c.showPage()
    c.save()


def degrade(src: Path, dst: Path, rng):
    """Photo-style degradation: rotate, noise, lower contrast, save as PDF page."""
    import fitz  # PyMuPDF: rasterize the clean PDF, degrade with PIL, wrap back
    from PIL import Image, ImageEnhance, ImageFilter
    doc = fitz.open(str(src))
    pix = doc[0].get_pixmap(dpi=150)
    img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
    doc.close()
    img = img.rotate(rng.uniform(-1.5, 1.5), resample=Image.BICUBIC, expand=False, fillcolor=(255, 255, 255))
    img = ImageEnhance.Contrast(img).enhance(rng.uniform(0.72, 0.9))
    img = img.filter(ImageFilter.GaussianBlur(rng.uniform(0.4, 1.1)))
    # gaussian noise
    import numpy as np
    arr = np.array(img).astype(np.int16)
    noise = np.random.default_rng(rng.randrange(1 << 30)).integers(-12, 13, arr.shape[:2], dtype=np.int16)
    arr = arr + noise[..., None]
    img = Image.fromarray(arr.clip(0, 255).astype("uint8"))
    img.save(str(dst), "PDF", resolution=150)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--count", type=int, default=8, help="W-2 fixtures (half with state lines)")
    args = ap.parse_args()
    rng = random.Random(args.seed)

    for sub in ("synthetic_clean", "synthetic_photo"):
        (DOCS / sub).mkdir(parents=True, exist_ok=True)
    GOLD.mkdir(parents=True, exist_ok=True)

    gold_clean = {"setId": "synthetic_clean", "difficulty": "clean",
                  "source": "synthetic", "taxYear": 2026,
                  "wageIncome": [], "otherIncome": [],
                  "pages": {}}
    gold_photo = {**gold_clean, "setId": "synthetic_photo", "difficulty": "photo"}

    def make(idx, drawer, gold_item, form):
        name = f"fixture_{idx:02d}"
        clean = DOCS / "synthetic_clean" / f"{name}.pdf"
        render_page(clean, lambda c: drawer(c, rng))
        photo = DOCS / "synthetic_photo" / f"{name}.pdf"
        degrade(clean, photo, rng)
        section = "wageIncome" if form == "W-2" else "otherIncome"
        if gold_item:
            bound = {**gold_item, "file": f"{name}.pdf", "page": 1}
            gold_clean[section].append(bound)
            gold_photo[section].append(bound)
        for g in (gold_clean, gold_photo):
            g["pages"][f"{name}.pdf"] = {"1": form if gold_item else "other"}

    idx = 0
    for i in range(args.count):
        idx += 1
        with_state = i % 2 == 0  # half WITHOUT state lines: gold nulls -> invention test
        make(idx, lambda c, r, ws=with_state: draw_w2(c, r, ws),
             "_W2_PENDING_", "W-2")
        # fill the real item after drawing (draw_w2 returns it)
    # simpler second pass approach: draw and capture together
    gold_clean["wageIncome"].clear()
    gold_photo["wageIncome"].clear()
    idx = 0
    holder = {}
    for i in range(args.count):
        idx += 1
        with_state = i % 2 == 0
        name = f"fixture_{idx:02d}"
        clean = DOCS / "synthetic_clean" / f"{name}.pdf"

        def draw(c, ws=with_state):
            holder["item"] = draw_w2(c, rng, ws)
        render_page(clean, draw)
        item = {**holder["item"], "file": f"{name}.pdf", "page": 1}
        gold_clean["wageIncome"].append(item)
        gold_photo["wageIncome"].append(item)
        for g in (gold_clean, gold_photo):
            g["pages"][f"{name}.pdf"] = {"1": "W-2"}
        degrade(clean, DOCS / "synthetic_photo" / f"{name}.pdf", rng)

    for form in ("1099-NEC", "1099-INT"):
        idx += 1
        name = f"fixture_{idx:02d}"
        clean = DOCS / "synthetic_clean" / f"{name}.pdf"

        def draw(c, f=form):
            holder["item"] = draw_1099(c, rng, f)
        render_page(clean, draw)
        item = {**holder["item"], "file": f"{name}.pdf", "page": 1}
        gold_clean["otherIncome"].append(item)
        gold_photo["otherIncome"].append(item)
        for g in (gold_clean, gold_photo):
            g["pages"][f"{name}.pdf"] = {"1": form}
        degrade(clean, DOCS / "synthetic_photo" / f"{name}.pdf", rng)

    # the refusal page (letter) - present in docs, no gold item
    idx += 1
    letter = f"fixture_{idx:02d}"
    render_page(DOCS / "synthetic_clean" / f"{letter}.pdf", lambda c: draw_letter(c, rng))
    degrade(DOCS / "synthetic_clean" / f"{letter}.pdf",
            DOCS / "synthetic_photo" / f"{letter}.pdf", rng)

    (GOLD / "synthetic_clean.json").write_text(json.dumps(gold_clean, indent=2))
    (GOLD / "synthetic_photo.json").write_text(json.dumps(gold_photo, indent=2))
    print(f"[fixtures] wrote {idx} fixtures to eval/docs/synthetic_clean + _photo")
    print("[fixtures] gold: eval/gold/synthetic_clean.json + synthetic_photo.json")
    print("[fixtures] next: python pipeline/run_eval.py && python eval/score.py --markdown eval/RESULTS.md")


if __name__ == "__main__":
    main()
