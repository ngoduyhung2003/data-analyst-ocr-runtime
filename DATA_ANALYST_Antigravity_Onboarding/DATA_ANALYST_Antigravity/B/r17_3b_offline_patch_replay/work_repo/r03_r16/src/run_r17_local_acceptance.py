#!/usr/bin/env python3
"""R17 Local Development Integrated Acceptance Runner (LOCAL_DEVELOPMENT_RUNTIME).

Executes the full R17 generalized financial document understanding pipeline on the
local FPT Q3/2026 Consolidated PDF using the isolated B/local_dev_ocr_env runtime:
  1. Verifies & reuses the 9 frozen FPT TSVs (pages 1..9) from B/local_fpt_acceptance_evidence (0 new calls).
  2. Runs dynamic boundary discovery (page_discovery.py, hard cap <= 9 new full-page OCR calls).
  3. Validates every newly OCR'd page through R03 ocr_evidence.validate_page (honest local policy).
  4. Runs R17 coordinate_binder (8-role classifier, scoped metadata isolation, 2-tier comparative
     year headers, Notes accounting regime & fiscal year evidence).
  5. Runs bounded geometry-driven regional OCR (bounded_regional_ocr.py, hard cap <= 12 regional calls).
  6. Freezes all Worker outputs, raw TSVs, regional receipts, budget ledger, and SHA-256 manifest
     BEFORE any independent inspection.

Scope guarantee:
- Explicitly labeled `LOCAL_DEVELOPMENT_RUNTIME`, `r05_wolfi_attested = False`.
- NEVER emits VERIFIED (`verified_count = 0`); NEVER lowers min_conf = 70.
- NEVER writes PDF into evidence directory.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import subprocess
import sys
import time
from contextlib import closing
from pathlib import Path
from typing import Any

SRC_DIR = Path(__file__).resolve().parent
CAND_ROOT = SRC_DIR.parents[1]
WS_ROOT = CAND_ROOT.parents[1]
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))
BRIDGE_DIR = CAND_ROOT / "r03_r16" / "bridge_runtime"
if str(BRIDGE_DIR) not in sys.path:
    sys.path.insert(0, str(BRIDGE_DIR))

import collect_ocr
import ocr_evidence
import page_discovery
from deploy import bounded_regional_ocr as bro
from deploy import cash_flow_source_conflict as cfo
from deploy import coordinate_binder as binder
from real_doc_sandbox_adapter import assert_no_verified, parse_tsv_words

FPT_PDF = WS_ROOT / "B" / "tier1_financial_extraction_r01" / "samples" / "candidate_02_fpt_q3_2026_consolidated.pdf"
FPT_SHA = "e32a7edba4e40fd08af58587abaf8b95c9c7b70cd120c14e5f33b6153b1c9e14"
FPT_BYTES = 3210883
FPT_URL = "https://fpt.com/api/media/20261028_FPT_BCTC_hop_nhat_Quy_3_nam_2026_5cc2369cdd.pdf"

FROZEN_EVID = WS_ROOT / "B" / "local_fpt_acceptance_evidence"
PASS1_CACHE = WS_ROOT / "B" / "r17_mission_cache"
LOCAL_ENV = WS_ROOT / "B" / "local_dev_ocr_env"
TESS_EXE = LOCAL_ENV / "tesseract" / "tesseract.exe"
TESSDATA_DIR = LOCAL_ENV / "tessdata"
PROV_JSON = LOCAL_ENV / "RUNTIME_PROVENANCE.json"

OUT_DIR = WS_ROOT / "B" / "r17_fpt_acceptance_evidence"
SCHEMA = "b-r17-generalized-doc-understanding-local-v1"
DPI = 300
PRIOR_MISSION_FULL_PAGE_CALLS = 4  # 1 aborted validation attempt on p10 + 3 cached clean pages [10,11,12]
MAX_NEW_FULL_PAGES = 9 - PRIOR_MISSION_FULL_PAGE_CALLS  # 5 remaining => strictly <= 9 total across mission!
PRIOR_MISSION_REGIONAL_CALLS = 6   # 6 regional calls spent in Pass 1 (3 regions x 2 recipes)
MAX_REGIONAL_CALLS = 12 - PRIOR_MISSION_REGIONAL_CALLS  # 6 remaining => strictly <= 12 total across mission!


def sha_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def sha_file(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def write_json(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def load_verified_frozen_pages() -> list[dict[str, Any]]:
    """Verify & load pages 1..9 from B/local_fpt_acceptance_evidence against its SHA-256 manifest."""
    sums_map: dict[str, str] = {}
    for line in (FROZEN_EVID / "EVIDENCE_SHA256SUMS.txt").read_text(encoding="utf-8").splitlines():
        if line.strip():
            h, rel = line.strip().split("  ", 1)
            sums_map[rel] = h

    reused: list[dict[str, Any]] = []
    for pno in range(1, 10):
        tsv_name = f"page_{pno:02d}_raw.tsv"
        meta_name = f"page_{pno:02d}_meta.json"
        tsv_bytes = (FROZEN_EVID / tsv_name).read_bytes()
        meta_bytes = (FROZEN_EVID / meta_name).read_bytes()
        assert sha_bytes(tsv_bytes) == sums_map[tsv_name], f"FROZEN_TSV_HASH_MISMATCH:{tsv_name}"
        assert sha_bytes(meta_bytes) == sums_map[meta_name], f"FROZEN_META_HASH_MISMATCH:{meta_name}"
        meta = json.loads(meta_bytes.decode("utf-8"))
        assert meta["page"] == pno and meta["tsv_sha256"] == sha_bytes(tsv_bytes)
        reused.append({
            "page": pno,
            "origin": "REUSED_FROZEN_LOCAL_TSV",
            "metadata": meta,
            "tsv_bytes": tsv_bytes,
            "words": parse_tsv_words(tsv_bytes.decode("utf-8")),
        })
    return reused


def build_local_validation_policy() -> dict[str, Any]:
    """Honest local validation policy (explicitly NOT R05 Wolfi)."""
    import pypdfium2 as pdfium

    prov = json.loads(PROV_JSON.read_text(encoding="utf-8"))
    base = ocr_evidence.policy()
    local_pol = json.loads(json.dumps(base))
    local_pol["runtime_scope"] = "LOCAL_DEVELOPMENT_RUNTIME"
    local_pol["r05_wolfi_attested"] = False
    local_pol["ocr"]["tesseract"] = prov["tesseract_provenance"]["version_output"].splitlines()[0].strip()
    local_pol["ocr"]["pypdfium2"] = str(pdfium.PYPDFIUM_INFO)
    local_pol["ocr"]["pdfium"] = str(pdfium.PDFIUM_INFO)
    return local_pol


def ocr_single_page_local(
    pdf_path: Path,
    page_no: int,
    preflight_page: dict[str, Any],
    page_count: int,
    local_policy: dict[str, Any],
) -> dict[str, Any]:
    """Render 1 page via real pypdfium2 + OCR via isolated portable Tesseract + validate via R03."""
    import tempfile
    import pypdfium2 as pdfium

    t0 = time.monotonic()
    with tempfile.TemporaryDirectory(prefix=f"r17-p{page_no:02d}-") as td:
        tmp = Path(td)
        img_p = tmp / "render.png"
        with closing(pdfium.PdfDocument(str(pdf_path))) as doc:
            assert len(doc) == page_count
            with closing(doc[page_no - 1]) as page:
                rot = int(page.get_rotation()) % 360
                w_pt, h_pt = page.get_size()
                bbox_pdf = list(page.get_bbox())
                with closing(page.render(scale=DPI / 72, may_draw_forms=False)) as bm:
                    render_dims = [bm.width, bm.height]
                    with bm.to_pil() as pil:
                        pil.save(img_p, dpi=(DPI, DPI))
        render_bytes = img_p.read_bytes()

        env = {"PATH": str(TESS_EXE.parent), "TESSDATA_PREFIX": str(TESSDATA_DIR), "OMP_THREAD_LIMIT": "1"}
        ocr_args = ["-l", "vie+eng", "--psm", "6"]
        t_ocr = time.monotonic()
        subprocess.run(
            [str(TESS_EXE), str(img_p), str(tmp / "ocr"), *ocr_args, "tsv"],
            env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=90, check=True,
        )
        ocr_sec = round(time.monotonic() - t_ocr, 3)
        tsv_bytes = (tmp / "ocr.tsv").read_bytes()

    elapsed = round(time.monotonic() - t0, 3)
    meta = {
        "page": page_no,
        "dpi": DPI,
        "status": "RAW_OCR_COMPLETE",
        "verification": "NOT_PERFORMED",
        "pdf_sha256": FPT_SHA,
        "page_count": page_count,
        "renderer": "pdfium",
        "pypdfium2": local_policy["ocr"]["pypdfium2"],
        "pdfium": local_policy["ocr"]["pdfium"],
        "page_rect_pt": [0.0, 0.0, float(w_pt), float(h_pt)],
        "page_bbox_pdf_pt": [float(v) for v in bbox_pdf],
        "pdf_rotate_deg": rot,
        "pdfium_applied_pdf_rotate": True,
        "pixel_orientation_correction_ccw_deg": 0,
        "binder_coordinate_rotation_deg": 0,
        "render_dimensions": render_dims,
        "render_sha256": sha_bytes(render_bytes),
        "tsv_sha256": sha_bytes(tsv_bytes),
        "traineddata_sha256": dict(local_policy["ocr"]["traineddata_sha256"]),
        "tesseract": local_policy["ocr"]["tesseract"],
        "ocr_args": ocr_args,
        "ocr_seconds": ocr_sec,
        "elapsed_seconds": elapsed,
        "runtime_scope": "LOCAL_DEVELOPMENT_RUNTIME",
    }
    # Validate through R03 ocr_evidence.validate_page (QUOTE_NONE TSV, PNG CRC/dims, geometry <= 0.05pt)
    ocr_evidence.validate_page(
        meta, tsv_bytes, render_bytes, preflight_page, FPT_SHA, page_count, local_policy, historical=False
    )
    words = parse_tsv_words(tsv_bytes.decode("utf-8"))
    print(f"  [NEW_OCR] page {page_no:02d}: words={len(words)} rot={rot} dims={render_dims} ocr_s={ocr_sec}", flush=True)
    return {
        "page": page_no,
        "origin": "NEW_LOCAL_DEV_FULL_PAGE_OCR",
        "metadata": meta,
        "tsv_bytes": tsv_bytes,
        "words": words,
    }


def load_pass1_cached_pages() -> list[dict[str, Any]]:
    """Load & SHA-256 verify pages 10..12 already OCR'd in R17 Pass 1 (0 new calls)."""
    if not (PASS1_CACHE / "PASS1_EVIDENCE_SHA256SUMS.txt").is_file():
        return []
    sums_map: dict[str, str] = {}
    for line in (PASS1_CACHE / "PASS1_EVIDENCE_SHA256SUMS.txt").read_text(encoding="utf-8").splitlines():
        if line.strip():
            h, rel = line.strip().split("  ", 1)
            sums_map[rel] = h
    cached: list[dict[str, Any]] = []
    pdir = PASS1_CACHE / "new_full_pages"
    for pno in (10, 11, 12):
        tsv_rel = f"new_full_pages/page_{pno:02d}_raw.tsv"
        meta_rel = f"new_full_pages/page_{pno:02d}_meta.json"
        if not (pdir / f"page_{pno:02d}_raw.tsv").is_file():
            continue
        tsv_bytes = (pdir / f"page_{pno:02d}_raw.tsv").read_bytes()
        meta_bytes = (pdir / f"page_{pno:02d}_meta.json").read_bytes()
        assert sha_bytes(tsv_bytes) == sums_map[tsv_rel]
        assert sha_bytes(meta_bytes) == sums_map[meta_rel]
        meta = json.loads(meta_bytes.decode("utf-8"))
        cached.append({
            "page": pno,
            "origin": "R17_PASS1_NEW_FULL_PAGE_OCR",
            "metadata": meta,
            "tsv_bytes": tsv_bytes,
            "words": parse_tsv_words(tsv_bytes.decode("utf-8")),
        })
    return cached


def apply_cached_pass1_regional_recoveries(
    binder_records: list[dict[str, Any]],
    out_reg_dir: Path,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Replay verified Pass 1 RECOVERED regional tokens (p4 TOTAL_ASSETS, p6 TOTAL_EQUITY) without re-spending OCR calls."""
    import copy
    import shutil

    rec_path = PASS1_CACHE / "regional_ocr" / "regional_ocr_receipt.json"
    if not rec_path.is_file():
        return binder_records, []
    p1_receipt = json.loads(rec_path.read_text(encoding="utf-8"))
    working = copy.deepcopy(binder_records)
    replayed_recs: list[dict[str, Any]] = []
    cached_dst = out_reg_dir / "pass1_reused"
    cached_dst.mkdir(parents=True, exist_ok=True)
    shutil.copy2(rec_path, cached_dst / "pass1_regional_ocr_receipt.json")

    for rec in p1_receipt.get("records") or []:
        if rec.get("status") != "RECOVERED":
            continue
        pno = rec["page"]
        pg = next(p for p in working if p["page"] == pno)
        excl_ids = {t["id"] for t in rec["original_tokens"]}
        pg["words"] = [t for t in pg["words"] if t["id"] not in excl_ids] + rec["replacement_tokens"]
        # Copy verified crop/variant TSV directory for full evidence completeness
        src_sub = PASS1_CACHE / "regional_ocr" / f"region_{rec['region_id']:02d}_{rec['kind'].lower()}_p{pno:02d}"
        if src_sub.is_dir():
            shutil.copytree(src_sub, cached_dst / src_sub.name, dirs_exist_ok=True)
        replayed_recs.append(rec)
    return working, replayed_recs


def main() -> int:
    t_total = time.monotonic()
    assert FPT_PDF.is_file(), f"Missing PDF: {FPT_PDF}"
    pdf_bytes = FPT_PDF.read_bytes()
    assert len(pdf_bytes) == FPT_BYTES and sha_bytes(pdf_bytes) == FPT_SHA, "FPT_PDF_HASH_MISMATCH"
    del pdf_bytes

    if OUT_DIR.exists():
        import shutil
        shutil.rmtree(OUT_DIR)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    new_pages_dir = OUT_DIR / "new_full_pages"
    new_pages_dir.mkdir(parents=True, exist_ok=True)
    reg_dir = OUT_DIR / "regional_ocr"

    local_policy = build_local_validation_policy()
    runtime_prov = json.loads(PROV_JSON.read_text(encoding="utf-8"))

    # 1. Real PDFium preflight on FPT PDF
    from contextlib import redirect_stdout
    t_pf = time.monotonic()
    pf_buf = io.StringIO()
    with redirect_stdout(pf_buf):
        collect_ocr.preflight_pdfium(FPT_PDF, {"pdf_sha256": FPT_SHA, "pdf_bytes": FPT_BYTES})
    preflight = json.loads(pf_buf.getvalue().strip())
    preflight_s = round(time.monotonic() - t_pf, 3)
    page_count = preflight["file_info"]["page_count"]
    preflight_by_no = {p["page_number"]: p for p in preflight["pages"]}
    write_json(OUT_DIR / "fpt_preflight_real_pdfium.json", preflight)

    # 2. Reuse verified frozen pages 1..9 + Pass-1 cached pages 10..12 (0 new OCR calls)
    reused_pages = load_verified_frozen_pages()
    pass1_pages = load_pass1_cached_pages()
    seed_pages = reused_pages + pass1_pages
    print(
        f"Seeded pages: frozen={[p['page'] for p in reused_pages]}, "
        f"pass1_cached={[p['page'] for p in pass1_pages]} (remaining full-page budget={MAX_NEW_FULL_PAGES})",
        flush=True,
    )

    # 3. Dynamic boundary discovery (strictly within remaining full-page budget so total mission <= 9)
    def ocr_cb(pno: int) -> dict[str, Any]:
        return ocr_single_page_local(FPT_PDF, pno, preflight_by_no[pno], page_count, local_policy)

    all_pages, disc_report = page_discovery.discover_document_pages(
        seed_pages,
        page_count,
        ocr_cb,
        pdf_sha256=FPT_SHA,
        max_new_full_pages=MAX_NEW_FULL_PAGES,
        min_conf=70.0,
    )
    write_json(OUT_DIR / "discovery_report.json", disc_report)
    cum_full = PRIOR_MISSION_FULL_PAGE_CALLS + disc_report["new_full_page_ocr_calls"]
    assert cum_full <= 9, f"CUMULATIVE_FULL_PAGE_BUDGET_EXCEEDED:{cum_full}"
    print(
        f"DISCOVERY: strategy={disc_report['strategy']} stop={disc_report['stop_reason']} "
        f"pass2_new={disc_report['new_full_pages_ocred']} cumulative_mission_full_pages={cum_full}/9 "
        f"elapsed={disc_report['discovery_elapsed_seconds']}s",
        flush=True,
    )

    # Save ALL newly OCR'd R17 pages (Pass 1 [10,11,12] + Pass 2 new pages) into new_full_pages/
    new_pages_manifest = []
    for pg in all_pages:
        if pg["origin"] in ("R17_PASS1_NEW_FULL_PAGE_OCR", "NEW_LOCAL_DEV_FULL_PAGE_OCR"):
            pno = pg["page"]
            tsv_name = f"page_{pno:02d}_raw.tsv"
            meta_name = f"page_{pno:02d}_meta.json"
            (new_pages_dir / tsv_name).write_bytes(pg["tsv_bytes"])
            write_json(new_pages_dir / meta_name, pg["metadata"])
            new_pages_manifest.append({
                "page": pno,
                "origin": pg["origin"],
                "tsv_file": f"new_full_pages/{tsv_name}",
                "tsv_sha256": pg["metadata"]["tsv_sha256"],
                "render_sha256": pg["metadata"]["render_sha256"],
                "render_dimensions": pg["metadata"]["render_dimensions"],
                "pdf_rotate_deg": pg["metadata"]["pdf_rotate_deg"],
                "ocr_seconds": pg["metadata"]["ocr_seconds"],
            })

    # 4. Build binder input records & run R17 primary bind BEFORE any regional OCR
    binder_records = []
    page_meta_by_no = {}
    for pg in sorted(all_pages, key=lambda x: x["page"]):
        meta = pg["metadata"]
        page_meta_by_no[pg["page"]] = meta
        binder_records.append({
            "page": pg["page"],
            "words": pg["words"],
            "rotation": meta.get("binder_coordinate_rotation_deg", 0),
            "page_size": meta["render_dimensions"],
            "source_document_sha256": FPT_SHA,
        })

    before_doc = binder.bind_document(binder_records, document_sha256=FPT_SHA)
    write_json(OUT_DIR / "before_regional_ocr_six_indicators.json", before_doc["six_indicators"])
    print(
        f"BEFORE REGIONAL OCR: pending={sum(v['status']=='PENDING' for v in before_doc['six_indicators'].values())}/6 "
        f"scopes={before_doc['document_scopes_observed']} units={before_doc['document_units_observed']} "
        f"notes_regime={before_doc['notes_accounting_evidence']['regime'].get('status')}:{before_doc['notes_accounting_evidence']['regime'].get('regime')} "
        f"notes_fy={before_doc['notes_accounting_evidence']['fiscal_year'].get('status')}",
        flush=True,
    )

    # 5. Replay verified Pass-1 regional recoveries + run Bounded Regional OCR on remaining targets (total <= 12)
    seeded_records, p1_replayed = apply_cached_pass1_regional_recoveries(binder_records, reg_dir)
    reg_receipt, updated_records, final_doc = bro.recover_regions_bounded(
        FPT_PDF,
        seeded_records,
        page_meta_by_no,
        FPT_SHA,
        reg_dir,
        tesseract_exe=str(TESS_EXE),
        tessdata_dir=TESSDATA_DIR,
        max_regional_calls=MAX_REGIONAL_CALLS,
    )
    # Attach Pass-1 replayed regional receipts onto their indicators for complete provenance
    for rec in p1_replayed:
        ind = final_doc["six_indicators"][rec["indicator"]]
        ind.setdefault("regional_ocr_receipts", []).insert(0, {
            "region_id": rec["region_id"],
            "pass": 1,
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
    cum_reg = PRIOR_MISSION_REGIONAL_CALLS + reg_receipt["regional_ocr_calls_used"]
    assert cum_reg <= 12, f"CUMULATIVE_REGIONAL_BUDGET_EXCEEDED:{cum_reg}"
    print(
        f"REGIONAL OCR: pass2_used={reg_receipt['regional_ocr_calls_used']}/{MAX_REGIONAL_CALLS} "
        f"cumulative_mission_regional={cum_reg}/12 "
        f"before_any_regional={sum(v['status']=='PENDING' for v in before_doc['six_indicators'].values())}/6 "
        f"after={sum(v['status']=='PENDING' for v in final_doc['six_indicators'].values())}/6 "
        f"elapsed={reg_receipt['elapsed_seconds']}s",
        flush=True,
    )

    # 6. Cash-flow source conflict diagnostic + post-extraction consistency check (NO runner defaults!)
    cfo_diag = cfo.audit(final_doc, updated_records, FPT_SHA)
    final_doc["six_indicators"] = cfo.attach_diagnostic(final_doc["six_indicators"], cfo_diag)
    for ind in final_doc["six_indicators"].values():
        if ind.get("status") == "PENDING":
            if ind.get("scope") != "CONSOLIDATED":
                ind["reasons"].append("REQUESTED_SCOPE_MISMATCH")
            if ind.get("period_date") != "2026-09-30":
                ind["reasons"].append("REQUESTED_PERIOD_MISMATCH")
            if ind["reasons"]:
                ind["status"] = "NEEDS_REVIEW"
                ind["provenance_tier"] = "UNVERIFIED"
                ind["normalized_value_vnd"] = None
        ind.update(issuer="FPT", source_sha256=FPT_SHA, source_url=FPT_URL)

    assert_no_verified(final_doc)
    pending_keys = [k for k, v in final_doc["six_indicators"].items() if v["status"] == "PENDING"]
    total_wall = round(time.monotonic() - t_total, 3)

    all_new_pages = sorted([p["page"] for p in pass1_pages] + disc_report["new_full_pages_ocred"])
    budget_ledger = {
        "schema": "b-r17-budget-runtime-ledger-v1",
        "runtime_scope": "LOCAL_DEVELOPMENT_RUNTIME",
        "r05_wolfi_attested": False,
        "pdf_sha256": FPT_SHA,
        "pdf_bytes": FPT_BYTES,
        "page_count": page_count,
        "reused_frozen_pages": [p["page"] for p in reused_pages],
        "reused_frozen_page_count": len(reused_pages),
        "new_full_pages_ocred_total": all_new_pages,
        "prior_aborted_validation_attempts": 1,
        "pass1_new_full_pages": [p["page"] for p in pass1_pages],
        "pass2_new_full_pages": disc_report["new_full_pages_ocred"],
        "cumulative_mission_full_page_ocr_calls": cum_full,
        "max_mission_full_pages_budget": 9,
        "pass1_regional_ocr_calls": PRIOR_MISSION_REGIONAL_CALLS,
        "pass2_regional_ocr_calls": reg_receipt["regional_ocr_calls_used"],
        "cumulative_mission_regional_ocr_calls": cum_reg,
        "max_mission_regional_ocr_calls_budget": 12,
        "pass1_regional_replayed_count": len(p1_replayed),
        "pass2_regional_regions_attempted": reg_receipt["regions_attempted"],
        "preflight_seconds": preflight_s,
        "pass2_discovery_full_page_ocr_seconds": disc_report["discovery_elapsed_seconds"],
        "pass2_regional_ocr_seconds": reg_receipt["elapsed_seconds"],
        "pass2_total_wall_seconds": total_wall,
        "new_full_pages_manifest": new_pages_manifest,
    }
    write_json(OUT_DIR / "budget_and_runtime_ledger.json", budget_ledger)
    write_json(OUT_DIR / "RUNTIME_INVENTORY.json", runtime_prov)

    integrated_result = {
        "schema": SCHEMA,
        "runtime_scope": "LOCAL_DEVELOPMENT_RUNTIME",
        "r05_wolfi_attested": False,
        "verification": "NOT_PERFORMED",
        "verified_count": 0,
        "issuer": "FPT",
        "source_url": FPT_URL,
        "pdf_sha256": FPT_SHA,
        "requested_scope_check_only": "CONSOLIDATED",
        "requested_period_end_check_only": "2026-09-30",
        "document_structure": final_doc["document_structure"],
        "document_scopes_observed": final_doc["document_scopes_observed"],
        "document_units_observed": final_doc["document_units_observed"],
        "notes_accounting_evidence": final_doc["notes_accounting_evidence"],
        "period_link_receipt": final_doc["period_link_receipt"],
        "source_conflict_diagnostic": cfo_diag,
        "discovery_report": disc_report,
        "regional_ocr_summary": {
            "pass1_regional_calls": PRIOR_MISSION_REGIONAL_CALLS,
            "pass2_regional_calls": reg_receipt["regional_ocr_calls_used"],
            "cumulative_mission_regional_calls": cum_reg,
            "pass1_replayed_recoveries": [r["indicator"] for r in p1_replayed],
            "pass2_regions_attempted": reg_receipt["regions_attempted"],
            "before_any_regional_pending": sum(v["status"] == "PENDING" for v in before_doc["six_indicators"].values()),
            "after_all_regional_pending": len(pending_keys),
            "pass2_elapsed_seconds": reg_receipt["elapsed_seconds"],
        },
        "budget_and_runtime_ledger": budget_ledger,
        "pending_count": len(pending_keys),
        "pending_indicators": pending_keys,
        "six_indicators": final_doc["six_indicators"],
        "binder_pages_summary": [
            {
                "page": p["page"],
                "role": (p.get("metadata") or {}).get("page_role"),
                "status": p["status"],
                "continuation": p.get("continuation", False),
                "reason": p.get("reason"),
                "statement_type": (p.get("effective_context") or p.get("metadata") or {}).get("statement_type"),
                "column_geometry_mode": ((p.get("header") or {}).get("column_geometry") or {}).get("mode"),
            }
            for p in final_doc["pages"]
        ],
    }
    # Reconcile discovery_report so it never carries stale intermediate notes_discovery_status
    # or conflates Pass-2 seeded pages with pre-R17 frozen baseline pages.
    final_notes_ev = final_doc["notes_accounting_evidence"]
    disc_report["reconciliation"] = {
        "pre_r17_frozen_pages": [p["page"] for p in reused_pages],
        "pre_r17_frozen_page_count": len(reused_pages),
        "r17_pass1_new_full_pages": [p["page"] for p in pass1_pages],
        "r17_pass2_new_full_pages": disc_report["new_full_pages_ocred"],
        "r17_all_valid_new_full_pages": all_new_pages,
        "r17_aborted_validation_attempts": 1,
        "cumulative_mission_full_page_ocr_calls": cum_full,
        "notes_status_reconciled_with_final_binder": True,
    }
    disc_report["notes_discovery_status"] = {
        "notes_pages": final_notes_ev.get("notes_pages_scanned", []),
        "regime_declared": (final_notes_ev.get("regime") or {}).get("status") == "DECLARED",
        "regime_status": (final_notes_ev.get("regime") or {}).get("status"),
        "regime": (final_notes_ev.get("regime") or {}).get("regime"),
        "fy_declared": (final_notes_ev.get("fiscal_year") or {}).get("status") == "DECLARED",
        "fy_status": (final_notes_ev.get("fiscal_year") or {}).get("status"),
    }
    write_json(OUT_DIR / "discovery_report.json", disc_report)
    write_json(OUT_DIR / "fpt_r17_integrated_result.json", integrated_result)
    write_json(OUT_DIR / "six_indicators_report.json", final_doc["six_indicators"])

    # Freeze manifest EVIDENCE_SHA256SUMS.txt across ALL evidence files (confirm 0 PDFs!)
    assert not list(OUT_DIR.rglob("*.pdf")), "PDF_LEAKED_INTO_EVIDENCE"
    all_files = sorted(
        p.relative_to(OUT_DIR).as_posix()
        for p in OUT_DIR.rglob("*")
        if p.is_file() and p.name != "EVIDENCE_SHA256SUMS.txt"
    )
    manifest_lines = [f"{sha_file(OUT_DIR / rel)}  {rel}" for rel in all_files]
    (OUT_DIR / "EVIDENCE_SHA256SUMS.txt").write_text("\n".join(manifest_lines) + "\n", encoding="utf-8")

    # Readback-verify every entry
    for line in manifest_lines:
        h, rel = line.split("  ", 1)
        assert sha_file(OUT_DIR / rel) == h, f"MANIFEST_READBACK_FAIL:{rel}"

    print(f"\n=== FROZEN R17 FPT WORKER SUMMARY ({len(manifest_lines)}/{len(manifest_lines)} manifest PASS) ===")
    print(f"Pending: {len(pending_keys)}/6 | Verified: 0 | Pass2 wall: {total_wall}s")
    print(f"Cumulative Budget: full_pages={cum_full}/9, regional_calls={cum_reg}/12")
    for k, v in final_doc["six_indicators"].items():
        print(
            f"  {k}: status={v['status']} val={v.get('normalized_value_vnd')} raw={v.get('raw_value')} "
            f"p={v.get('page')} code={v.get('row_code')} col={v.get('column_role')} "
            f"period={v.get('period_start')}..{v.get('period_date')} unit={v.get('unit_code')} "
            f"scope={v.get('scope')} conf={v.get('confidence')} reasons={v.get('reasons')}"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
