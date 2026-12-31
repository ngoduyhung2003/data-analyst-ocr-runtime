"""Bounded Geometry-Driven Regional OCR Recovery (R17).

Handles low-confidence numeric cells, low-confidence row code anchors, and
low-confidence/glued row labels on already-bound primary financial statement
pages by cropping tightly bounded regions from the attested PDF render and
running 2 independent preprocessing recipes (`up2`, `auto3`).

Strict safety invariants (NEVER violated):
1. Hard cap `max_regional_calls <= 12` across the entire document run.
2. Original full-page raw TSV and tokens are NEVER overwritten; every crop,
   variant image, raw regional TSV, SHA-256, and consensus decision is retained.
3. Confidence floor `min_conf = 70.0` is NEVER lowered.
4. NEVER repairs numbers via accounting identities.
5. NEVER speculatively rewrites a high-confidence observed row code (e.g. `69`
   at conf >= 70 -> `60`) — conflicting high-confidence codes remain strictly
   `NEEDS_REVIEW`.
6. Numeric cell recovery requires 2/2 exact recipe consensus (`r1 == r2`),
   `conf >= 70.0` on both recipes, valid strict `binder.parse()`, AND exact
   digit-sequence preservation vs raw full-page OCR (`digits(r1) == digits(raw)`).
   Any disagreement or digit delta remains strictly `NEEDS_REVIEW`.
7. Row code anchor recovery requires 2/2 exact consensus matching the original
   code text (`r1 == r2 == original.text`) at `conf >= 70.0`.
8. Row label recovery requires 2/2 recipe consensus where BOTH recipes contain
   every required semantic phrase of the indicator at token `conf >= 70.0`.
"""
from __future__ import annotations

import copy
import csv
import hashlib
import io
import json
import math
import os
import re
import subprocess
import time
from contextlib import closing
from pathlib import Path
from typing import Any

try:
    from . import coordinate_binder as binder
except ImportError:
    import coordinate_binder as binder

DPI = 300
MAX_PIXELS = 14_000_000
MAX_REGION_PIXELS = 2_000_000
MIN_CONF = 70.0
MAX_REGIONAL_CALLS_HARD_CAP = 12
TIMEOUT_SECONDS = 10
RECIPES = ("up2", "auto3")


class RegionalReject(ValueError):
    pass


def _need(ok: bool, reason: str) -> None:
    if not ok:
        raise RegionalReject(reason)


def _sha_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _sha_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _words_sha(words: list[dict[str, Any]]) -> str:
    return hashlib.sha256(
        json.dumps(words, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    ).hexdigest()


def _box(tok: dict[str, Any]) -> list[int]:
    return [int(tok["x"]), int(tok["y"]), int(tok["w"]), int(tok["h"])]


def _intersection(a: list[int], b: list[int]) -> int:
    x, y, w, h = a
    X, Y, W, H = b
    return max(0, min(x + w, X + W) - max(x, X)) * max(0, min(y + h, Y + H) - max(y, Y))


def _digits_only(s: str) -> str:
    return re.sub(r"[^0-9]", "", s or "")


def _safe_crop_box(
    target_box: list[int],
    page_words: list[dict[str, Any]],
    exclude_ids: set[int],
    page_size: list[int],
    pad_candidates: tuple[tuple[int, int], ...] = ((12, 8), (8, 6), (4, 4), (2, 2)),
) -> list[int]:
    """Compute a padded crop box that strictly avoids intersecting any non-target word."""
    W, H = int(page_size[0]), int(page_size[1])
    x, y, w, h = target_box
    _need(w >= 6 and h >= 6 and w <= 1600 and h <= 200, "TARGET_BBOX_OUT_OF_RANGE")
    for px, py in pad_candidates:
        cx0 = max(0, x - px)
        cy0 = max(0, y - py)
        cx1 = min(W, x + w + px)
        cy1 = min(H, y + h + py)
        cand = [cx0, cy0, cx1 - cx0, cy1 - cy0]
        if cand[2] <= 0 or cand[3] <= 0:
            continue
        if cand[2] * cand[3] * 9 > MAX_REGION_PIXELS:
            continue
        if not any(_intersection(cand, _box(t)) > 0 for t in page_words if t["id"] not in exclude_ids):
            return cand
    raise RegionalReject("CROP_OVERLAPS_NEIGHBORING_WORD")


CROP_QUIET_BORDER = 16


def _preprocess(crop_img, recipe: str):
    from PIL import Image, ImageOps

    im = crop_img.convert("L")
    if recipe == "up2":
        scale = 2
        im = im.resize((im.width * 2, im.height * 2), Image.Resampling.LANCZOS)
    elif recipe == "auto3":
        scale = 3
        im = ImageOps.autocontrast(im, cutoff=1)
        im = im.resize((im.width * 3, im.height * 3), Image.Resampling.LANCZOS)
    else:
        raise RegionalReject(f"UNKNOWN_RECIPE:{recipe}")
    # Standard Tesseract LSTM quiet white margin around cropped region
    im = ImageOps.expand(im, border=CROP_QUIET_BORDER, fill=255)
    _need(im.width * im.height <= MAX_REGION_PIXELS, "REGION_PIXEL_LIMIT")
    return im, scale


def _parse_region_tsv(tsv_text: str, scale: int, crop_box: list[int], *, border: int = CROP_QUIET_BORDER) -> list[dict[str, Any]]:
    rows = [
        r for r in csv.DictReader(io.StringIO(tsv_text), delimiter="\t", quoting=csv.QUOTE_NONE)
        if r.get("level") == "5" and (r.get("text") or "").strip()
    ]
    out: list[dict[str, Any]] = []
    for r in rows:
        txt = r["text"].strip()
        conf = float(r["conf"])
        _need(math.isfinite(conf) and 0.0 <= conf <= 100.0, "INVALID_OCR_CONF")
        vx, vy, vw, vh = int(r["left"]), int(r["top"]), int(r["width"]), int(r["height"])
        x = max(0, vx - border)
        y = max(0, vy - border)
        x2 = min(crop_box[2] * scale, vx + vw - border)
        y2 = min(crop_box[3] * scale, vy + vh - border)
        _need(x2 > x and y2 > y, "OCR_BOX_OUTSIDE_CROP")
        left = crop_box[0] + math.floor(x / scale)
        top = crop_box[1] + math.floor(y / scale)
        right = crop_box[0] + math.ceil(x2 / scale)
        bottom = crop_box[1] + math.ceil(y2 / scale)
        out.append({
            "text": txt,
            "conf": conf,
            "bbox_in_variant": [vx, vy, vw, vh],
            "bbox_original_page": [left, top, max(1, right - left), max(1, bottom - top)],
        })
    return out


def _render_page_image(pdf_path: Path, page_no: int, page_meta: dict[str, Any]):
    import pypdfium2 as pdfium

    expected_dims = page_meta.get("render_dimensions")
    expected_rot = page_meta.get("pdf_rotate_deg")
    ccw = int(page_meta.get("pixel_orientation_correction_ccw_deg", 0))
    _need(ccw in (0, 90, 180, 270), "ORIENTATION_UNSUPPORTED")
    with closing(pdfium.PdfDocument(str(pdf_path))) as doc:
        _need(1 <= page_no <= len(doc), "PDF_PAGE_OUT_OF_RANGE")
        with closing(doc[page_no - 1]) as page:
            if expected_rot is not None:
                _need(page.get_rotation() == expected_rot, "PDF_ROTATION_MISMATCH")
            w, h = page.get_size()
            _need(0 < math.ceil(w * DPI / 72) * math.ceil(h * DPI / 72) <= MAX_PIXELS, "PAGE_PIXEL_LIMIT")
            with closing(page.render(scale=DPI / 72, may_draw_forms=False)) as bm:
                im = bm.to_pil().convert("RGB")
    if ccw:
        im = im.rotate(ccw, expand=True)
    if expected_dims is not None:
        _need(list(im.size) == list(expected_dims), "RENDER_DIMENSIONS_MISMATCH")
    return im


def _run_tesseract(
    tesseract_exe: str,
    tessdata_dir: Path,
    image_path: Path,
    lang: str,
    psm: int = 7,
) -> tuple[bytes, int, float]:
    env = dict(os.environ)
    env["OMP_THREAD_LIMIT"] = "1"
    args = [
        tesseract_exe,
        str(image_path),
        "stdout",
        "--tessdata-dir",
        str(tessdata_dir),
        "-l",
        lang,
        "--psm",
        str(psm),
        "tsv",
    ]
    t0 = time.monotonic()
    res = subprocess.run(args, env=env, capture_output=True, timeout=TIMEOUT_SECONDS)
    elapsed = round(time.monotonic() - t0, 3)
    return res.stdout, res.returncode, elapsed


def _find_eligible_targets(
    doc_result: dict[str, Any],
    working_pages: list[dict[str, Any]],
    attempted_keys: set[tuple],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Identify eligible low-confidence / unparseable targets on bound primary pages.

    Returns (eligible_targets, skipped_conflict_records).
    NEVER modifies already-PENDING indicators and NEVER targets high-conf code conflicts.
    """
    specs_by_key = {s["indicator_key"]: s for s in binder.SIX_INDICATOR_SPECS}
    pages_by_no = {p["page"]: p for p in working_pages}
    eligible: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []

    for ind_key, ind in doc_result["six_indicators"].items():
        if ind.get("status") == "PENDING":
            continue
        spec = specs_by_key[ind_key]

        # 0) Explicitly record & skip high-confidence code conflicts (e.g., raw code 69 at conf=81.1)
        for ccd in ind.get("code_conflict_diagnostics") or []:
            if ccd.get("high_conf_code_conflict"):
                ck = ("SKIP_HIGH_CONF_CODE", ind_key, ccd.get("page"), ccd.get("observed_raw_code"))
                if ck not in attempted_keys:
                    attempted_keys.add(ck)
                    skipped.append({
                        "indicator": ind_key,
                        "kind": "CODE_CONFLICT_SKIPPED",
                        "page": ccd.get("page"),
                        "observed_raw_code": ccd.get("observed_raw_code"),
                        "observed_code_conf": ccd.get("observed_code_conf"),
                        "expected_codes": ccd.get("expected_codes"),
                        "status": "SKIPPED_HIGH_CONF_CODE_CONFLICT",
                        "reason": "NO_SPECULATIVE_CODE_REWRITE_HIGH_CONF_RAW",
                    })

        # 1) Row Label target: bound primary page has exact VAS row code, but label was OCR-glued/low-conf
        for cld in ind.get("candidate_label_diagnostics") or []:
            pno = cld.get("page")
            if pno not in pages_by_no:
                continue
            ltoks = cld.get("label_tokens") or []
            if not ltoks or cld.get("label_min_conf", 100.0) >= MIN_CONF:
                continue
            tk = ("ROW_LABEL", ind_key, pno, cld.get("row_code"))
            if tk in attempted_keys:
                continue
            eligible.append({
                "key": tk,
                "kind": "ROW_LABEL",
                "indicator": ind_key,
                "spec": spec,
                "page": pno,
                "row_code": cld.get("row_code"),
                "original_tokens": ltoks,
                "target_bbox": cld.get("label_bbox_xywh"),
                "lang": "vie+eng",
            })

        # 2) Row Anchor target: bound row has low-confidence code anchor (< 70)
        rad = ind.get("row_anchor_diagnostic")
        if rad and ind.get("page") in pages_by_no:
            pno = ind["page"]
            if (rad.get("confidence") or 100.0) < MIN_CONF:
                tk = ("ROW_ANCHOR", ind_key, pno, rad.get("raw_code"))
                if tk not in attempted_keys:
                    pg = pages_by_no[pno]
                    matched = [t for t in pg["words"] if t["id"] == rad.get("token_id")]
                    if len(matched) == 1:
                        eligible.append({
                            "key": tk,
                            "kind": "ROW_ANCHOR",
                            "indicator": ind_key,
                            "spec": spec,
                            "page": pno,
                            "row_code": rad.get("raw_code"),
                            "original_tokens": matched,
                            "target_bbox": _box(matched[0]),
                            "lang": "eng",
                        })

        # 3) Numeric Cell target: bound row's target cell failed with low-conf or unparseable punctuation
        rcd = ind.get("rejected_cell_diagnostic")
        if rcd and ind.get("page") in pages_by_no:
            pno = ind["page"]
            raw_txt = rcd.get("raw_text") or ""
            raw_conf = rcd.get("confidence")
            is_low_or_unparseable = (
                (isinstance(raw_conf, (int, float)) and raw_conf < MIN_CONF)
                or binder.parse(raw_txt) is None
            )
            if is_low_or_unparseable and _digits_only(raw_txt):
                tk = ("NUMERIC_CELL", ind_key, pno, ind.get("row_code"), ind.get("column_role"))
                if tk not in attempted_keys:
                    pg = pages_by_no[pno]
                    rb = rcd.get("bbox_raw")
                    matched = [
                        t for t in pg["words"]
                        if _box(t) == rb and t["text"] == raw_txt and t["conf"] == raw_conf
                    ]
                    if len(matched) == 1:
                        eligible.append({
                            "key": tk,
                            "kind": "NUMERIC_CELL",
                            "indicator": ind_key,
                            "spec": spec,
                            "page": pno,
                            "row_code": ind.get("row_code"),
                            "column_role": ind.get("column_role"),
                            "original_tokens": matched,
                            "target_bbox": _box(matched[0]),
                            "lang": "eng",
                        })

    return eligible, skipped


def recover_regions_bounded(
    pdf_path: Path,
    pages: list[dict[str, Any]],
    page_meta_by_no: dict[int, dict[str, Any]],
    expected_pdf_sha256: str,
    out_dir: Path,
    *,
    tesseract_exe: str,
    tessdata_dir: Path,
    max_regional_calls: int = MAX_REGIONAL_CALLS_HARD_CAP,
) -> tuple[dict[str, Any], list[dict[str, Any]], dict[str, Any]]:
    """Run bounded geometry-driven regional OCR across <= max_regional_calls total OCR calls.

    Returns:
      (receipt, updated_working_pages, final_binder_doc)
    Original `pages` list is never mutated.
    """
    _need(0 <= max_regional_calls <= MAX_REGIONAL_CALLS_HARD_CAP, "REGIONAL_BUDGET_OVER_CAP")
    _need(_sha_file(pdf_path) == expected_pdf_sha256, "PDF_SHA256_MISMATCH")
    _need(Path(tesseract_exe).is_file(), "TESSERACT_EXE_MISSING")
    _need((tessdata_dir / "eng.traineddata").is_file() and (tessdata_dir / "vie.traineddata").is_file(), "TESSDATA_MISSING")

    out_dir.mkdir(parents=True, exist_ok=True)
    t_start = time.monotonic()
    orig_hashes = {p["page"]: _words_sha(p["words"]) for p in pages}

    working = copy.deepcopy(pages)
    baseline_doc = binder.bind_document(working, document_sha256=expected_pdf_sha256)
    current_doc = baseline_doc

    calls_used = 0
    region_idx = 0
    attempted_keys: set[tuple] = set()
    records: list[dict[str, Any]] = []
    rendered_cache: dict[int, Any] = {}

    try:
        # At most 2 passes (e.g., pass 1 recovers a row label -> pass 2 sees its numeric cell if also unparseable)
        for pass_no in (1, 2):
            eligible, skipped = _find_eligible_targets(current_doc, working, attempted_keys)
            records.extend(skipped)
            if not eligible or calls_used + len(RECIPES) > max_regional_calls:
                break

            any_applied_this_pass = False
            for tgt in eligible:
                if calls_used + len(RECIPES) > max_regional_calls:
                    records.append({
                        "indicator": tgt["indicator"],
                        "kind": tgt["kind"],
                        "page": tgt["page"],
                        "status": "SKIPPED_BUDGET_LIMIT",
                        "reason": "REGIONAL_OCR_BUDGET_EXHAUSTED",
                    })
                    break

                attempted_keys.add(tgt["key"])
                region_idx += 1
                reg_dir = out_dir / f"region_{region_idx:02d}_{tgt['kind'].lower()}_p{tgt['page']:02d}"
                reg_dir.mkdir(parents=True, exist_ok=True)

                pno = tgt["page"]
                pg = next(p for p in working if p["page"] == pno)
                rec: dict[str, Any] = {
                    "region_id": region_idx,
                    "pass": pass_no,
                    "indicator": tgt["indicator"],
                    "kind": tgt["kind"],
                    "page": pno,
                    "row_code": tgt.get("row_code"),
                    "column_role": tgt.get("column_role"),
                    "status": "NOT_RECOVERED",
                    "original_tokens": copy.deepcopy(tgt["original_tokens"]),
                    "attempts": [],
                }
                records.append(rec)

                try:
                    excl_ids = {t["id"] for t in tgt["original_tokens"]}
                    # For multi-token/wrapped ROW_LABEL targets, also exclude any fractured low-conf
                    # token whose bounding box lies strictly inside target_bbox (same row's label cell).
                    if tgt["kind"] == "ROW_LABEL":
                        tb = tgt["target_bbox"]
                        for w in pg["words"]:
                            if (
                                w["x"] >= tb[0] - 4
                                and w["x"] + w["w"] <= tb[0] + tb[2] + 4
                                and w["y"] >= tb[1] - 4
                                and w["y"] + w["h"] <= tb[1] + tb[3] + 4
                            ):
                                excl_ids.add(w["id"])
                        rec["original_tokens"] = [copy.deepcopy(t) for t in pg["words"] if t["id"] in excl_ids]
                    crop_box = _safe_crop_box(tgt["target_bbox"], pg["words"], excl_ids, pg["page_size"])
                    rec["crop_bbox"] = crop_box

                    if pno not in rendered_cache:
                        rendered_cache[pno] = _render_page_image(pdf_path, pno, page_meta_by_no[pno])
                    im = rendered_cache[pno]
                    x, y, w, h = crop_box
                    crop_im = im.crop((x, y, x + w, y + h))
                    crop_path = reg_dir / "crop.png"
                    crop_im.save(crop_path)
                    rec["crop_sha256"] = _sha_file(crop_path)

                    parsed_attempts: list[dict[str, Any]] = []
                    # Use PSM 6 (block) for multi-line wrapped row labels (height > 50 px), PSM 7 (single line) otherwise.
                    use_psm = 6 if (tgt["kind"] == "ROW_LABEL" and crop_box[3] > 55) else 7
                    for recipe in RECIPES:
                        variant, scale = _preprocess(crop_im, recipe)
                        var_path = reg_dir / f"{recipe}.png"
                        variant.save(var_path)
                        tsv_bytes, rc, sec = _run_tesseract(
                            tesseract_exe, tessdata_dir, var_path, lang=tgt["lang"], psm=use_psm
                        )
                        calls_used += 1
                        tsv_path = reg_dir / f"{recipe}.tsv"
                        tsv_path.write_bytes(tsv_bytes)
                        att: dict[str, Any] = {
                            "recipe": recipe,
                            "lang": tgt["lang"],
                            "psm": use_psm,
                            "scale": scale,
                            "image_sha256": _sha_file(var_path),
                            "tsv_sha256": _sha_bytes(tsv_bytes),
                            "returncode": rc,
                            "seconds": sec,
                        }
                        rec["attempts"].append(att)
                        _need(rc == 0 and len(tsv_bytes) <= 65536, "TESSERACT_EXECUTION_FAILED")
                        toks = _parse_region_tsv(tsv_bytes.decode("utf-8", errors="replace"), scale, crop_box)
                        att["tokens"] = toks
                        att["joined_text"] = " ".join(t["text"] for t in toks)
                        att["min_conf"] = min((t["conf"] for t in toks), default=-1.0)
                        parsed_attempts.append(att)

                    # Apply kind-specific STRICT FAIL-CLOSED consensus gate
                    next_id = max((t["id"] for t in pg["words"]), default=0) + 1
                    new_tokens: list[dict[str, Any]] = []

                    if tgt["kind"] == "NUMERIC_CELL":
                        orig = tgt["original_tokens"][0]
                        orig_digits = _digits_only(orig["text"])
                        for att in parsed_attempts:
                            _need(len(att["tokens"]) == 1, "NUMERIC_NOT_SINGLE_TOKEN")
                            tok = att["tokens"][0]
                            _need(binder.parse(tok["text"]) is not None, "NUMERIC_UNPARSEABLE")
                            _need(tok["conf"] >= MIN_CONF, "NUMERIC_LOW_CONFIDENCE")
                            _need(_digits_only(tok["text"]) == orig_digits, "NUMERIC_DIGIT_SEQUENCE_CONFLICT_WITH_RAW")
                        t0_txt = parsed_attempts[0]["tokens"][0]["text"]
                        _need(all(a["tokens"][0]["text"] == t0_txt for a in parsed_attempts), "NUMERIC_RECIPE_TEXT_CONFLICT")
                        primary_tok = parsed_attempts[0]["tokens"][0]
                        bx = primary_tok["bbox_original_page"]
                        new_tokens = [{
                            "id": next_id,
                            "text": primary_tok["text"],
                            "x": bx[0], "y": bx[1], "w": bx[2], "h": bx[3],
                            "conf": primary_tok["conf"],
                            "raw_bbox": bx,
                            "norm_bbox": bx,
                            "regional_ocr_source": f"region_{region_idx:02d}_up2",
                        }]
                        rec["consensus_rule"] = "NUMERIC_2_RECIPE_EXACT_TEXT_AND_DIGITS_MIN_CONF_70_V1"

                    elif tgt["kind"] == "ROW_ANCHOR":
                        orig = tgt["original_tokens"][0]
                        for att in parsed_attempts:
                            _need(len(att["tokens"]) == 1, "ANCHOR_NOT_SINGLE_TOKEN")
                            tok = att["tokens"][0]
                            _need(tok["text"] == orig["text"], "ANCHOR_CODE_CONFLICT_WITH_RAW")
                            _need(tok["conf"] >= MIN_CONF, "ANCHOR_LOW_CONFIDENCE")
                        primary_tok = parsed_attempts[0]["tokens"][0]
                        bx = primary_tok["bbox_original_page"]
                        new_tokens = [{
                            "id": next_id,
                            "text": primary_tok["text"],
                            "x": bx[0], "y": bx[1], "w": bx[2], "h": bx[3],
                            "conf": primary_tok["conf"],
                            "raw_bbox": bx,
                            "norm_bbox": bx,
                            "regional_ocr_source": f"region_{region_idx:02d}_up2",
                        }]
                        rec["consensus_rule"] = "ROW_ANCHOR_2_RECIPE_EXACT_CODE_MATCH_MIN_CONF_70_V1"

                    elif tgt["kind"] == "ROW_LABEL":
                        req_phrases = tgt["spec"]["label_required_all"]
                        for att in parsed_attempts:
                            _need(len(att["tokens"]) >= 1, "LABEL_EMPTY")
                            fld_j = re.sub(r"\s+", " ", binder.fold(att["joined_text"])).strip()
                            _need(all(req in fld_j for req in req_phrases), "LABEL_SEMANTIC_PHRASE_MISSING")
                            if tgt["indicator"] in ("TOTAL_ASSETS", "OPERATING_CASH_FLOW"):
                                _need(
                                    binder._exact_target_label({"code": tgt.get("row_code") or ""}, tgt["indicator"], label_override=att["joined_text"]),
                                    "LABEL_NOT_EXACT_CANONICAL",
                                )
                                _need(att["min_conf"] >= MIN_CONF, "LABEL_TOKEN_LOW_CONFIDENCE")
                            else:
                                # Require every token covering each required semantic phrase to have conf >= 70
                                for req in req_phrases:
                                    pos = fld_j.find(req)
                                    matched_span = binder._tokens_for_folded_span(att["tokens"], pos, pos + len(req))
                                    _need(len(matched_span) >= 1 and all(t["conf"] >= MIN_CONF for t in matched_span), "LABEL_PHRASE_LOW_CONFIDENCE")
                        # Confirm folded word-sequence consistency between recipes (ignoring single bracket glyph OCR noise)
                        w0 = re.sub(r"[^a-z0-9\s]", " ", binder.fold(parsed_attempts[0]["joined_text"])).split()
                        w1 = re.sub(r"[^a-z0-9\s]", " ", binder.fold(parsed_attempts[1]["joined_text"])).split()
                        _need(w0 == w1, "LABEL_RECIPE_DISAGREEMENT")
                        for offset, pt in enumerate(parsed_attempts[0]["tokens"]):
                            bx = pt["bbox_original_page"]
                            new_tokens.append({
                                "id": next_id + offset,
                                "text": pt["text"],
                                "x": bx[0], "y": bx[1], "w": bx[2], "h": bx[3],
                                "conf": pt["conf"],
                                "raw_bbox": bx,
                                "norm_bbox": bx,
                                "regional_ocr_source": f"region_{region_idx:02d}_up2",
                            })
                        rec["consensus_rule"] = "ROW_LABEL_2_RECIPE_SEMANTIC_PHRASE_MIN_CONF_70_V1"

                    # Ensure none of the replacement tokens overlap any non-target word
                    for nt in new_tokens:
                        _need(
                            not any(_intersection(_box(nt), _box(w_other)) > 0 for w_other in pg["words"] if w_other["id"] not in excl_ids),
                            "REPLACEMENT_OVERLAPS_OTHER_WORD",
                        )

                    # Apply to trial copy and re-bind; verify no already-PENDING indicator regresses!
                    trial = copy.deepcopy(working)
                    tpg = next(p for p in trial if p["page"] == pno)
                    tpg["words"] = [t for t in tpg["words"] if t["id"] not in excl_ids] + new_tokens
                    after_doc = binder.bind_document(trial, document_sha256=expected_pdf_sha256)

                    # Guard: NEVER regress an already-PENDING indicator!
                    for k_prev, v_prev in current_doc["six_indicators"].items():
                        if v_prev.get("status") == "PENDING":
                            _need(
                                after_doc["six_indicators"][k_prev].get("status") == "PENDING"
                                and after_doc["six_indicators"][k_prev].get("normalized_value_vnd") == v_prev.get("normalized_value_vnd"),
                                f"REGRESSION_ON_EXISTING_PENDING:{k_prev}",
                            )
                    _need(
                        all(v.get("verification_status") == "NOT_PERFORMED" and v.get("status") != "VERIFIED" for v in after_doc["six_indicators"].values()),
                        "UNEXPECTED_VERIFIED_STATUS",
                    )

                    working = trial
                    current_doc = after_doc
                    any_applied_this_pass = True
                    rec["status"] = "RECOVERED"
                    rec["replacement_tokens"] = new_tokens
                    rec["post_indicator_status"] = current_doc["six_indicators"][tgt["indicator"]]["status"]
                    rec["post_indicator_reasons"] = current_doc["six_indicators"][tgt["indicator"]]["reasons"]
                except (RegionalReject, subprocess.SubprocessError, ValueError, OSError) as exc:
                    rec["reason"] = str(exc)

            if not any_applied_this_pass:
                break
    finally:
        for im in rendered_cache.values():
            try:
                im.close()
            except Exception:
                pass

    # Verify original input pages were NEVER mutated
    _need(all(_words_sha(p["words"]) == orig_hashes[p["page"]] for p in pages), "INPUT_PAGES_MUTATED")
    _need(calls_used <= max_regional_calls, "REGIONAL_BUDGET_VIOLATED")

    # Attach regional OCR provenance to recovered indicators without altering values
    for rec in records:
        if rec.get("status") == "RECOVERED":
            ind = current_doc["six_indicators"][rec["indicator"]]
            ind.setdefault("regional_ocr_receipts", []).append({
                "region_id": rec["region_id"],
                "kind": rec["kind"],
                "page": rec["page"],
                "crop_bbox": rec["crop_bbox"],
                "crop_sha256": rec["crop_sha256"],
                "consensus_rule": rec["consensus_rule"],
                "original_tokens": rec["original_tokens"],
                "replacement_tokens": rec["replacement_tokens"],
                "attempts": [
                    {k: a[k] for k in ("recipe", "lang", "scale", "image_sha256", "tsv_sha256", "joined_text", "min_conf", "seconds")}
                    for a in rec["attempts"]
                ],
            })

    receipt = {
        "schema": "b-bounded-regional-ocr-r17-v1",
        "pdf_sha256": expected_pdf_sha256,
        "min_conf": MIN_CONF,
        "recipes": list(RECIPES),
        "max_regional_calls_budget": max_regional_calls,
        "regional_ocr_calls_used": calls_used,
        "regions_attempted": region_idx,
        "elapsed_seconds": round(time.monotonic() - t_start, 3),
        "before_pending_count": sum(v["status"] == "PENDING" for v in baseline_doc["six_indicators"].values()),
        "after_pending_count": sum(v["status"] == "PENDING" for v in current_doc["six_indicators"].values()),
        "verified_count": 0,
        "records": records,
    }
    (out_dir / "regional_ocr_receipt.json").write_text(
        json.dumps(receipt, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return receipt, working, current_doc
