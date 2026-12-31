#!/usr/bin/env python3
"""Independent Real Document Sandbox Adapter (R01) connecting OCR Runtime R05 (page_ocr.py)
with Financial Table Binder R06 (coordinate_binder.py).

Design guarantees:
- Does NOT modify deploy/app.py or deploy/page_ocr.py.
- Runs inside hardened --network none --read-only container (non-root UID 10001).
- Prevents double rotation: PDFium page.render() already applies PDF /Rotate once, so
  normal upright TSV coordinates are passed to Binder R06 with binder_coordinate_rotation_deg=0.
  Only when initial upright OCR on a rendered page is unreadable (physically sideways landscape
  scan) does the adapter test 90/270 deg pixel rotation in /tmp and still pass rotation=0 to
  Binder R06 because Tesseract ran directly on upright pixels.
- Enforces strict <= 9 pages, <= 3 batches (never OCRs all 30 pages).
- Never emits VERIFIED; never repairs OCR digits using accounting identities.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from contextlib import closing
from pathlib import Path
from typing import Any

from deploy import coordinate_binder as binder

ADAPTER_SCHEMA = "b-real-doc-sandbox-r01-v1"

_BCTC_READABILITY_CUES = (
    "bang can doi",
    "ket qua hoat dong",
    "luu chuyen tien te",
    "tai san",
    "no phai tra",
    "von chu so huu",
    "doanh thu",
    "loi nhuan",
    "ma so",
    "thuyet minh",
    "don vi tinh",
    "so cuoi",
    "so dau",
    "nam nay",
    "ky nay",
)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while True:
            chunk = f.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def parse_tsv_words(tsv_text: str) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for i, r in enumerate(csv.DictReader(io.StringIO(tsv_text), delimiter="\t", quoting=csv.QUOTE_NONE), 2):
        if r.get("level") != "5" or not (r.get("text") or "").strip():
            continue
        x, y, w, h = map(int, (r["left"], r["top"], r["width"], r["height"]))
        out.append(
            dict(
                id=i,
                text=r["text"].strip(),
                x=x,
                y=y,
                w=w,
                h=h,
                conf=float(r["conf"]),
            )
        )
    return out


def score_ocr_readability(words: list[dict[str, Any]]) -> dict[str, Any]:
    """Score upright readability without hardcoding any company or page number."""
    conf60 = sum(1 for w in words if w["conf"] >= 60.0)
    full_folded = " ".join(binder.fold(w["text"]) for w in words)
    cue_hits = [c for c in _BCTC_READABILITY_CUES if c in full_folded]
    hdr_resolved = binder.header(words) is not None
    is_notes_start = "thuyet minh bao cao tai chinh" in full_folded
    return {
        "word_count": len(words),
        "conf60_count": conf60,
        "bctc_cue_count": len(cue_hits),
        "bctc_cues": cue_hits,
        "header_resolved": hdr_resolved,
        "is_notes_start": is_notes_start,
        "score": (500 if hdr_resolved else 0) + len(cue_hits) * 40 + conf60,
    }


def assert_no_verified(obj: Any) -> None:
    if isinstance(obj, dict):
        for k in ("status", "verification", "verification_status"):
            if obj.get(k) == "VERIFIED":
                raise AssertionError(f"Forbidden VERIFIED state found in key {k}")
        for v in obj.values():
            assert_no_verified(v)
    elif isinstance(obj, list):
        for item in obj:
            assert_no_verified(item)


def read_self_vmhwm_kib() -> int:
    try:
        for ln in Path("/proc/self/status").read_text("utf-8").splitlines():
            if ln.startswith("VmHWM:"):
                return int(ln.split()[1])
    except OSError:
        pass
    return 0


def _try_rotated_pixel_ocr(pdf_path: Path, page_num: int, work_dir: Path, dpi: int = 300) -> list[dict[str, Any]]:
    """Fallback ONLY when upright page_ocr.py output is unreadable (physically sideways scan).

    Renders page once with pypdfium2 (which already applies PDF /Rotate), tests 90 deg and 270 deg
    Pillow rotation in /tmp, runs Tesseract 5.5.5, and returns candidate records.
    """
    import pypdfium2 as pdfium

    cands: list[dict[str, Any]] = []
    with pdfium.PdfDocument(str(pdf_path)) as doc:
        with closing(doc[page_num - 1]) as page:
            with closing(page.render(scale=dpi / 72, may_draw_forms=False)) as bitmap:
                base_pil = bitmap.to_pil()
    try:
        env = {
            "PATH": os.environ.get("PATH", "/opt/venv/bin:/usr/local/bin:/usr/bin:/bin"),
            "OMP_THREAD_LIMIT": "1",
            "LANG": "C.UTF-8",
            "TESSDATA_PREFIX": os.environ.get("TESSDATA_PREFIX", "/usr/share/tesseract-ocr/5/tessdata"),
        }
        # PIL rotate(angle, expand=True) is counter-clockwise: 90 = 90 CCW (fixes 90 CW scan), 270 = 90 CW (fixes 270 CW scan)
        for pil_ccw_deg in (90, 270):
            rot_dir = work_dir / f"rot_{pil_ccw_deg}"
            rot_dir.mkdir(parents=True, exist_ok=True)
            img_p = rot_dir / "render_rot.png"
            rot_img = base_pil.rotate(pil_ccw_deg, expand=True)
            rot_dims = [rot_img.width, rot_img.height]
            rot_img.save(img_p, dpi=(dpi, dpi))
            rot_img.close()
            t0 = time.monotonic()
            subprocess.run(
                ["tesseract", str(img_p), str(rot_dir / "ocr"), "-l", "vie+eng", "--psm", "6", "tsv"],
                env=env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=180,
                check=True,
            )
            ocr_sec = round(time.monotonic() - t0, 3)
            tsv_txt = (rot_dir / "ocr.tsv").read_text("utf-8")
            words = parse_tsv_words(tsv_txt)
            rd = score_ocr_readability(words)
            cands.append(
                {
                    "pixel_orientation_correction_ccw_deg": pil_ccw_deg,
                    "render_dimensions": rot_dims,
                    "render_sha256": sha256_file(img_p),
                    "tsv": tsv_txt,
                    "tsv_sha256": sha256_text(tsv_txt),
                    "ocr_seconds": ocr_sec,
                    "readability": rd,
                }
            )
    finally:
        base_pil.close()
    return cands


def run_page_ocr_live(pdf_path: Path, page_num: int, work_dir: Path) -> dict[str, Any]:
    """Invoke exact deploy/page_ocr.py unmodified, with anti-double-rotation & sideways fallback."""
    out_dir = work_dir / f"p{page_num}"
    out_dir.mkdir(parents=True, exist_ok=True)
    child_env = {
        "PATH": os.environ.get("PATH", "/opt/venv/bin:/usr/local/bin:/usr/bin:/bin"),
        "TESSDATA_PREFIX": os.environ.get("TESSDATA_PREFIX", "/usr/share/tesseract-ocr/5/tessdata"),
        "OMP_THREAD_LIMIT": "1",
        "LANG": "C.UTF-8",
        "PYTHONDONTWRITEBYTECODE": "1",
        "OCR_AS_MB": os.environ.get("OCR_AS_MB", "0"),
    }
    proc = subprocess.run(
        [sys.executable, "/app/page_ocr.py", str(pdf_path), str(page_num), str(out_dir)],
        env=child_env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        timeout=260,
        text=True,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"page_ocr.py failed on page {page_num} (rc={proc.returncode})")

    res0 = json.loads((out_dir / "result.json").read_text("utf-8"))
    tsv0 = res0.get("tsv", "")
    words0 = parse_tsv_words(tsv0)
    rd0 = score_ocr_readability(words0)

    chosen = {
        "page": page_num,
        "pdf_rotate_deg": res0.get("rotation", 0),
        "pdfium_applied_pdf_rotate": True,
        "pixel_orientation_correction_ccw_deg": 0,
        "binder_coordinate_rotation_deg": 0,  # NEVER pass pdf_rotate_deg here (prevents double rotation!)
        "page_rect_pt": res0.get("page_rect_pt"),
        "render_dimensions": res0.get("render_dimensions"),
        "render_sha256": res0.get("render_sha256"),
        "tsv": tsv0,
        "tsv_sha256": res0.get("tsv_sha256"),
        "ocr_seconds": res0.get("ocr_seconds", 0.0),
        "elapsed_seconds": res0.get("elapsed_seconds", 0.0),
        "self_vmhwm_kib": res0.get("self_vmhwm_kib", 0),
        "tesseract_vmhwm_kib": res0.get("tesseract_vmhwm_kib", 0),
        "traineddata_sha256": res0.get("traineddata_sha256"),
        "tesseract": res0.get("tesseract"),
        "pypdfium2": res0.get("pypdfium2"),
        "pdfium": res0.get("pdfium"),
        "readability": rd0,
        "orientation_fallback_attempted": False,
    }

    # Only attempt sideways pixel-rotation fallback if initial upright OCR looks sideways/unreadable
    needs_orient_check = (not rd0["header_resolved"]) and (rd0["bctc_cue_count"] == 0 or rd0["conf60_count"] < 15)
    if needs_orient_check and tsv0 is not None:
        chosen["orientation_fallback_attempted"] = True
        rot_cands = _try_rotated_pixel_ocr(pdf_path, page_num, out_dir)
        best_rot = max(rot_cands, key=lambda c: c["readability"]["score"])
        # Adopt rotated orientation ONLY if it clearly improves readability & unlocks BCTC cues or header
        if (
            best_rot["readability"]["score"] >= rd0["score"] + 80
            and (best_rot["readability"]["header_resolved"] or best_rot["readability"]["bctc_cue_count"] >= 2)
        ):
            chosen.update(
                {
                    "pixel_orientation_correction_ccw_deg": best_rot["pixel_orientation_correction_ccw_deg"],
                    "render_dimensions": best_rot["render_dimensions"],
                    "render_sha256": best_rot["render_sha256"],
                    "tsv": best_rot["tsv"],
                    "tsv_sha256": best_rot["tsv_sha256"],
                    "ocr_seconds": round(chosen["ocr_seconds"] + best_rot["ocr_seconds"], 3),
                    "readability": best_rot["readability"],
                }
            )
    return chosen


def run_adapter_pipeline(
    page_records: list[dict[str, Any]],
    doc_access: dict[str, Any],
    batches_run: int,
    total_wall_seconds: float,
) -> dict[str, Any]:
    """Pure deterministic adapter core: connects page_ocr records -> Binder R06 -> 7 metrics.

    Directly unit-testable on offline fixtures without Docker/PDFium.
    """
    binder_pages: list[dict[str, Any]] = []
    for rec in page_records:
        # Strict anti-double-rotation check: if PDFium already applied /Rotate to render.png,
        # binder_coordinate_rotation_deg MUST be 0 unless caller explicitly provides unrotated coordinates.
        b_rot = rec.get("binder_coordinate_rotation_deg", 0)
        if rec.get("pdfium_applied_pdf_rotate") and b_rot != 0:
            raise ValueError("DOUBLE_ROTATION_GUARD_TRIGGERED")
        words = rec["words"] if "words" in rec else parse_tsv_words(rec.get("tsv", ""))
        binder_pages.append(
            {
                "page": rec["page"],
                "words": words,
                "rotation": b_rot,
                "page_size": rec.get("render_dimensions"),
            }
        )

    doc_out = binder.bind_document(binder_pages)
    assert_no_verified(doc_out)

    pages_out = doc_out.get("pages", [])
    six = doc_out.get("six_indicators", {})

    pending_ind = [k for k, v in six.items() if v.get("status") == "PENDING"]
    needs_rev_ind = [k for k, v in six.items() if v.get("status") != "PENDING"]
    all_rows = [r for p in pages_out for r in p.get("rows", [])]
    pending_rows = [r for r in all_rows if r.get("status") == "PENDING"]

    # Check evidence completeness for every PENDING indicator
    ev_complete_pending = all(
        six[k].get("page") is not None
        and six[k].get("row_code") is not None
        and six[k].get("column_role") is not None
        and six[k].get("raw_value") is not None
        and six[k].get("unit_multiplier") is not None
        and six[k].get("normalized_value_vnd") is not None
        and six[k].get("bbox_normalized") is not None
        and six[k].get("verification_status") == "NOT_PERFORMED"
        for k in pending_ind
    )

    metrics = {
        "schema": ADAPTER_SCHEMA,
        "verification_status": "NOT_PERFORMED",
        "1_DOCUMENT_ACCESS": doc_access,
        "2_OCR_EXECUTION": {
            "pages_ocred": len(page_records),
            "batches_run": batches_run,
            "page_numbers": [r["page"] for r in page_records],
            "orientation_corrections": {
                str(r["page"]): {
                    "pdf_rotate_deg": r.get("pdf_rotate_deg", 0),
                    "pdfium_applied_pdf_rotate": r.get("pdfium_applied_pdf_rotate", True),
                    "pixel_orientation_correction_ccw_deg": r.get("pixel_orientation_correction_ccw_deg", 0),
                    "binder_coordinate_rotation_deg": r.get("binder_coordinate_rotation_deg", 0),
                    "fallback_attempted": r.get("orientation_fallback_attempted", False),
                }
                for r in page_records
            },
        },
        "3_HEADER_RECOGNITION": {
            "pages_with_explicit_header": sum(1 for p in pages_out if p.get("status") == "PENDING" and not p.get("continuation")),
            "pages_bound_by_continuation": sum(1 for p in pages_out if p.get("status") == "PENDING" and p.get("continuation")),
            "pages_unresolved": sum(1 for p in pages_out if p.get("status") != "PENDING"),
            "per_page_status": [
                {
                    "page": p.get("page"),
                    "status": p.get("status"),
                    "continuation": p.get("continuation", False),
                    "reason": p.get("reason"),
                    "statement_type": (p.get("effective_context") or p.get("metadata") or {}).get("statement_type"),
                    "columns": [c.get("role") for c in (p.get("header") or {}).get("columns", [])],
                }
                for p in pages_out
            ],
        },
        "4_TABLE_BINDING": {
            "total_rows_bound": len(all_rows),
            "pending_rows": len(pending_rows),
            "needs_review_rows": len(all_rows) - len(pending_rows),
            "statements_detected": sorted(
                {
                    (p.get("effective_context") or p.get("metadata") or {}).get("statement_type")
                    for p in pages_out
                    if (p.get("effective_context") or p.get("metadata") or {}).get("statement_type")
                }
            ),
            "document_scopes_observed": doc_out.get("document_scopes_observed", []),
            "document_units_observed": doc_out.get("document_units_observed", []),
        },
        "5_FINANCIAL_EXTRACTION": {
            "pending_indicators_count": len(pending_ind),
            "total_target_indicators": 6,
            "pending_indicators": pending_ind,
            "needs_review_indicators": needs_rev_ind,
            "summary_by_indicator": {
                k: {
                    "status": v.get("status"),
                    "provenance_tier": v.get("provenance_tier"),
                    "page": v.get("page"),
                    "row_code": v.get("row_code"),
                    "column_role": v.get("column_role"),
                    "raw_value": v.get("raw_value"),
                    "unit_code": v.get("unit_code"),
                    "normalized_value_vnd": v.get("normalized_value_vnd"),
                    "reasons": v.get("reasons", []),
                }
                for k, v in six.items()
            },
        },
        "6_EVIDENCE_COMPLETENESS": {
            "raw_tsv_saved_count": sum(1 for r in page_records if r.get("tsv") is not None),
            "all_pending_indicators_have_complete_lineage": ev_complete_pending,
            "zero_verified_confirmed": True,
        },
        "7_RUNTIME_AND_MEMORY": {
            "total_wall_seconds": round(total_wall_seconds, 3),
            "sum_ocr_seconds": round(sum(float(r.get("ocr_seconds", 0.0)) for r in page_records), 3),
            "max_page_self_vmhwm_kib": max((int(r.get("self_vmhwm_kib", 0)) for r in page_records), default=0),
            "max_tesseract_vmhwm_kib": max((int(r.get("tesseract_vmhwm_kib", 0)) for r in page_records), default=0),
            "adapter_peak_vmhwm_kib": read_self_vmhwm_kib(),
        },
    }
    assert_no_verified(metrics)
    return {"metrics": metrics, "binder_document": doc_out, "six_indicators": six}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pdf", type=Path, required=True)
    ap.add_argument("--expected-sha256", required=True)
    ap.add_argument("--expected-bytes", type=int, required=True)
    ap.add_argument("--max-pages", type=int, default=9)
    ap.add_argument("--batch-size", type=int, default=3)
    ap.add_argument("--max-batches", type=int, default=3)
    ap.add_argument("--emit-bundle-stdout", action="store_true")
    ap.add_argument("--out-dir", type=Path)
    args = ap.parse_args()

    if args.max_pages > 9 or args.batch_size > 3 or args.max_batches > 3:
        raise SystemExit("ERROR: Exceeds hard sandbox budget (max 9 pages, 3 batches of 3)")

    t_start = time.monotonic()
    if not args.pdf.is_file():
        raise SystemExit("ERROR: Target PDF missing inside sandbox")
    actual_bytes = args.pdf.stat().st_size
    actual_sha = sha256_file(args.pdf)
    if actual_bytes != args.expected_bytes or actual_sha != args.expected_sha256.lower():
        raise SystemExit(f"ERROR: Target PDF verification failed (bytes={actual_bytes}, sha256={actual_sha})")

    import pypdfium2 as pdfium
    with pdfium.PdfDocument(str(args.pdf)) as doc:
        page_count = len(doc)

    doc_access = {
        "status": "PASS_SANDBOX",
        "size_bytes": actual_bytes,
        "sha256": actual_sha,
        "page_count": page_count,
        "ocr_cap_pages": min(args.max_pages, page_count),
    }

    page_records: list[dict[str, Any]] = []
    statements_seen: set[str] = set()
    batches_run = 0

    with tempfile.TemporaryDirectory(prefix="rds-r01-", dir="/tmp") as td:
        work_dir = Path(td)
        max_p = min(args.max_pages, page_count)
        for batch_idx in range(args.max_batches):
            p_start = batch_idx * args.batch_size + 1
            p_end = min(p_start + args.batch_size - 1, max_p)
            if p_start > max_p:
                break
            batches_run += 1
            notes_hit_after_all_three = False
            for pno in range(p_start, p_end + 1):
                rec = run_page_ocr_live(args.pdf, pno, work_dir)
                page_records.append(rec)
                words = parse_tsv_words(rec["tsv"])
                pmeta = binder.extract_page_metadata(words, page=pno)
                if pmeta.get("statement_type"):
                    statements_seen.add(pmeta["statement_type"])
                if {"BALANCE_SHEET", "INCOME_STATEMENT", "CASH_FLOW"} <= statements_seen and rec["readability"]["is_notes_start"]:
                    notes_hit_after_all_three = True
            if notes_hit_after_all_three:
                break

    total_wall = time.monotonic() - t_start
    result = run_adapter_pipeline(page_records, doc_access, batches_run, total_wall)

    # Assemble clean output file map (NO PDF bytes ever included!)
    files_map: dict[str, str] = {
        "sandbox_metrics_summary.json": json.dumps(result["metrics"], indent=2, ensure_ascii=False) + "\n",
        "six_indicators_report.json": json.dumps(result["six_indicators"], indent=2, ensure_ascii=False) + "\n",
        "binder_r06_document_output.json": json.dumps(result["binder_document"], indent=2, ensure_ascii=False) + "\n",
    }
    for rec in page_records:
        pno = rec["page"]
        files_map[f"page_{pno:02d}_raw.tsv"] = rec["tsv"]
        meta_copy = {k: v for k, v in rec.items() if k != "tsv"}
        files_map[f"page_{pno:02d}_meta.json"] = json.dumps(meta_copy, indent=2, ensure_ascii=False) + "\n"

    if args.emit_bundle_stdout:
        sys.stdout.write(json.dumps({"schema": ADAPTER_SCHEMA, "files": files_map}, ensure_ascii=False))
        sys.stdout.flush()
    elif args.out_dir:
        args.out_dir.mkdir(parents=True, exist_ok=True)
        for name, content in files_map.items():
            (args.out_dir / name).write_text(content, encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
