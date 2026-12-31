"""Local Development Runtime end-to-end execution on FPT Q3/2026 Consolidated PDF (<= 9 OCR pages).

Explicitly tagged LOCAL_DEVELOPMENT_RUNTIME (NOT R05_WOLFI_SANDBOX; never fakes R05 attestation).
Reuses exact r03_r16 baseline f35ce2227c380c1411ee41fcec823ea46fdc77d7 modules:
  collect_ocr.preflight_pdfium -> local page OCR (pypdfium2 5.15.2 + portable Tesseract 5.4.0 +
  pinned eng/vie tessdata) -> ocr_evidence.validate_page -> toc_selector.parse_toc_page_plan ->
  run_r16_pipeline_on_pages (R16 coordinate_binder + generalized_table + merge_extraction + CFO audit).
"""
from __future__ import annotations

import hashlib
import io
import json
import math
import os
import subprocess
import sys
import tempfile
import time
from contextlib import closing, redirect_stdout
from pathlib import Path
from typing import Any

import pypdfium2 as pdfium

WS = Path("d:/AI-SYSTEM/DATA_ANALYST_Antigravity_Onboarding/DATA_ANALYST_Antigravity")
ENV_DIR = WS / "B" / "local_dev_ocr_env"
TESS_EXE = ENV_DIR / "tesseract" / "tesseract.exe"
TESS_DIR = ENV_DIR / "tesseract"
TESSDATA = ENV_DIR / "tessdata"
REPO = WS / "B" / "b_integrated_acceptance_r01_ci_repo"
FPT_PDF = WS / "B" / "tier1_financial_extraction_r01" / "samples" / "candidate_02_fpt_q3_2026_consolidated.pdf"
OUT_DIR = WS / "B" / "local_fpt_acceptance_evidence"

EXPECTED_BYTES = 3210883
EXPECTED_SHA256 = "e32a7edba4e40fd08af58587abaf8b95c9c7b70cd120c14e5f33b6153b1c9e14"
FPT_SOURCE_URL = "https://fpt.com/api/media/20261028_FPT_BCTC_hop_nhat_Quy_3_nam_2026_5cc2369cdd.pdf"
DPI = 300
MAX_PIXELS = 12_000_000
MAX_TSV = 2_000_000
MAX_PAGES = 9

sys.path.insert(0, str(REPO / "r03_r16" / "src"))
sys.path.insert(0, str(REPO / "r03_r16" / "bridge_runtime"))

import collect_ocr
import ocr_evidence
from real_doc_sandbox_adapter import assert_no_verified, parse_tsv_words
from run_integrated_acceptance_r01 import run_r16_pipeline_on_pages
from toc_selector import parse_toc_page_plan


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def sha256_file(p: Path) -> str:
    return sha256_bytes(p.read_bytes())


def write_json(p: Path, obj: Any) -> None:
    p.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def build_local_dev_policy() -> dict[str, Any]:
    """Honest LOCAL_DEVELOPMENT_RUNTIME validation policy (never fakes R05 Wolfi or tesseract 5.5.5)."""
    env = {"PATH": str(TESS_DIR), "TESSDATA_PREFIX": str(TESSDATA), "OMP_THREAD_LIMIT": "1"}
    tess_ver = subprocess.check_output([str(TESS_EXE), "--version"], env=env, text=True).splitlines()[0].strip()
    base = ocr_evidence.policy()
    local_pol = json.loads(json.dumps(base))
    local_pol["runtime_scope"] = "LOCAL_DEVELOPMENT_RUNTIME"
    local_pol["r05_wolfi_attested"] = False
    local_pol["ocr"]["tesseract"] = tess_ver
    local_pol["ocr"]["pypdfium2"] = str(pdfium.PYPDFIUM_INFO)
    local_pol["ocr"]["pdfium"] = str(pdfium.PDFIUM_INFO)
    return local_pol


def ocr_single_page_local(pdf_path: Path, page_num: int, pdf_sha: str, page_count: int, local_policy: dict[str, Any]) -> dict[str, Any]:
    """Render 1 page via pypdfium2 5.15.2 (closing PDF before Tesseract) and OCR with portable Tesseract."""
    t0 = time.monotonic()
    with tempfile.TemporaryDirectory(prefix=f"fpt-p{page_num:02d}-") as td:
        tmp = Path(td)
        img_p = tmp / "render.png"
        with pdfium.PdfDocument(str(pdf_path)) as doc:
            assert len(doc) == page_count
            with closing(doc[page_num - 1]) as page:
                w, h = page.get_size()
                rot = int(page.get_rotation()) % 360
                bbox_pdf = list(page.get_bbox())
                with closing(page.get_textpage()) as tp:
                    has_text = tp.count_chars() > 0
                if has_text:
                    raise ValueError(f"TEXT_OR_MIXED_PAGE_UNSUPPORTED:{page_num}")
                ww, hh = math.ceil(w * DPI / 72), math.ceil(h * DPI / 72)
                if ww * hh > MAX_PIXELS or min(ww, hh) < 1:
                    raise ValueError(f"PIXEL_LIMIT:{page_num}")
                with closing(page.render(scale=DPI / 72, may_draw_forms=False)) as bitmap:
                    render_dims = [bitmap.width, bitmap.height]
                    if bitmap.width * bitmap.height > MAX_PIXELS:
                        raise ValueError(f"PIXEL_LIMIT:{page_num}")
                    with bitmap.to_pil() as pil:
                        pil.save(img_p, dpi=(DPI, DPI))
        render_bytes = img_p.read_bytes()
        render_sha = sha256_bytes(render_bytes)

        # PDF is closed before running Tesseract (low RAM footprint)
        env = {"PATH": str(TESS_DIR), "TESSDATA_PREFIX": str(TESSDATA), "OMP_THREAD_LIMIT": "1"}
        ocr_args = ["-l", "vie+eng", "--psm", "6"]
        t_ocr = time.monotonic()
        subprocess.run(
            [str(TESS_EXE), str(img_p), str(tmp / "ocr"), *ocr_args, "tsv"],
            env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=240, check=True,
        )
        ocr_sec = round(time.monotonic() - t_ocr, 3)
        tsv_bytes = (tmp / "ocr.tsv").read_bytes()
        assert 0 < len(tsv_bytes) <= MAX_TSV
        tsv_sha = sha256_bytes(tsv_bytes)

    meta = {
        "page": page_num,
        "dpi": DPI,
        "status": "RAW_OCR_COMPLETE",
        "verification": "NOT_PERFORMED",
        "pdf_sha256": pdf_sha,
        "page_count": page_count,
        "renderer": "pdfium",
        "pypdfium2": str(pdfium.PYPDFIUM_INFO),
        "pdfium": str(pdfium.PDFIUM_INFO),
        "page_rect_pt": [0.0, 0.0, float(w), float(h)],
        "page_bbox_pdf_pt": bbox_pdf,
        "pdf_rotate_deg": rot,
        "pdfium_applied_pdf_rotate": True,
        "pixel_orientation_correction_ccw_deg": 0,
        "binder_coordinate_rotation_deg": 0,
        "render_dimensions": render_dims,
        "render_sha256": render_sha,
        "tsv_sha256": tsv_sha,
        "traineddata_sha256": {
            "vie": sha256_file(TESSDATA / "vie.traineddata"),
            "eng": sha256_file(TESSDATA / "eng.traineddata"),
        },
        "tesseract": local_policy["ocr"]["tesseract"],
        "ocr_args": ocr_args,
        "ocr_seconds": ocr_sec,
        "elapsed_seconds": round(time.monotonic() - t0, 3),
        "runtime_scope": "LOCAL_DEVELOPMENT_RUNTIME",
    }
    return {"page": page_num, "metadata": meta, "tsv_bytes": tsv_bytes, "render_bytes": render_bytes}


def main() -> None:
    t_start = time.monotonic()
    if OUT_DIR.exists():
        import shutil
        shutil.rmtree(OUT_DIR)
    OUT_DIR.mkdir(parents=True)

    # 0. Verify local FPT PDF identity (zero network download)
    raw_pdf = FPT_PDF.read_bytes()
    actual_sha = sha256_bytes(raw_pdf)
    assert len(raw_pdf) == EXPECTED_BYTES and actual_sha == EXPECTED_SHA256
    del raw_pdf

    local_policy = build_local_dev_policy()

    # 1. Real PDFium preflight using exact collect_ocr.preflight_pdfium()
    buf = io.StringIO()
    with redirect_stdout(buf):
        collect_ocr.preflight_pdfium(FPT_PDF, {"pdf_sha256": actual_sha, "pdf_bytes": EXPECTED_BYTES})
    preflight = json.loads(buf.getvalue().strip())
    assert preflight["status"] == "OK"
    page_count = preflight["file_info"]["page_count"]
    by_page = {p["page_number"]: p for p in preflight["pages"]}
    write_json(OUT_DIR / "fpt_preflight_real_pdfium.json", preflight)

    # 2. Phase 1: TOC probe pages [1, 2]
    validated_pages: list[dict[str, Any]] = []
    for pno in (1, 2):
        rec = ocr_single_page_local(FPT_PDF, pno, actual_sha, page_count, local_policy)
        # Validate through exact R03 ocr_evidence.validate_page (QUOTE_NONE + rotation + 0.05pt + PNG CRC/dims)
        ocr_evidence.validate_page(
            rec["metadata"], rec["tsv_bytes"], rec["render_bytes"],
            by_page[pno], actual_sha, page_count, local_policy, historical=False,
        )
        words = parse_tsv_words(rec["tsv_bytes"].decode("utf-8"))
        validated_pages.append({"page": pno, "metadata": rec["metadata"], "tsv_bytes": rec["tsv_bytes"], "words": words})
        print(f"  Phase 1 validated page {pno}: words={len(words)} rot={rec['metadata']['pdf_rotate_deg']} dims={rec['metadata']['render_dimensions']} ocr_s={rec['metadata']['ocr_seconds']}")

    # 3. Dynamic TOC-guided page selection (<= 9 total pages)
    toc_plan = parse_toc_page_plan(validated_pages, page_count, max_total_pages=MAX_PAGES)
    write_json(OUT_DIR / "toc_selection_plan.json", toc_plan)
    print("TOC_PLAN:", json.dumps(toc_plan, ensure_ascii=False))
    next_pages = toc_plan["next_pages"]
    assert len(validated_pages) + len(next_pages) <= MAX_PAGES

    # 4. Phase 2: OCR & validate dynamically selected pages
    for pno in next_pages:
        rec = ocr_single_page_local(FPT_PDF, pno, actual_sha, page_count, local_policy)
        ocr_evidence.validate_page(
            rec["metadata"], rec["tsv_bytes"], rec["render_bytes"],
            by_page[pno], actual_sha, page_count, local_policy, historical=False,
        )
        words = parse_tsv_words(rec["tsv_bytes"].decode("utf-8"))
        validated_pages.append({"page": pno, "metadata": rec["metadata"], "tsv_bytes": rec["tsv_bytes"], "words": words})
        print(f"  Phase 2 validated page {pno}: words={len(words)} rot={rec['metadata']['pdf_rotate_deg']} dims={rec['metadata']['render_dimensions']} ocr_s={rec['metadata']['ocr_seconds']}")

    # 5. Execute exact R16 pipeline via run_r16_pipeline_on_pages() (NO runner defaults as source evidence!)
    rt_prov = json.loads((ENV_DIR / "RUNTIME_PROVENANCE.json").read_text("utf-8"))
    rt_prov["total_wall_seconds"] = round(time.monotonic() - t_start, 3)
    result = run_r16_pipeline_on_pages(
        validated_pages,
        actual_sha,
        issuer="FPT",
        source_url=FPT_SOURCE_URL,
        requested_period_end="2026-09-30",
        requested_scope="CONSOLIDATED",
        ocr_mode="NEW_LOCAL_DEV_OCR_EXECUTION",
        new_ocr_calls=len(validated_pages),
        runtime_provenance=rt_prov,
        toc_plan=toc_plan,
    )
    result["runtime_scope"] = "LOCAL_DEVELOPMENT_RUNTIME"
    result["r05_wolfi_attested"] = False
    assert_no_verified(result)

    # 6. Freeze ALL raw TSVs, metadata, manifests, and Worker extraction results immediately!
    manifest_pages = []
    for p in sorted(validated_pages, key=lambda x: x["page"]):
        pno = p["page"]
        tsv_name = f"page_{pno:02d}_raw.tsv"
        meta_name = f"page_{pno:02d}_meta.json"
        (OUT_DIR / tsv_name).write_bytes(p["tsv_bytes"])
        write_json(OUT_DIR / meta_name, p["metadata"])
        manifest_pages.append({
            "page": pno,
            "tsv_file": tsv_name,
            "tsv_sha256": p["metadata"]["tsv_sha256"],
            "render_sha256": p["metadata"]["render_sha256"],
            "render_dimensions": p["metadata"]["render_dimensions"],
            "pdf_rotate_deg": p["metadata"]["pdf_rotate_deg"],
        })

    write_json(OUT_DIR / "RUNTIME_INVENTORY.json", rt_prov)
    write_json(OUT_DIR / "ocr_manifest.json", {
        "schema": "b-local-dev-ocr-manifest-v1",
        "runtime_scope": "LOCAL_DEVELOPMENT_RUNTIME",
        "r05_wolfi_attested": False,
        "pdf_sha256": actual_sha,
        "pdf_bytes": EXPECTED_BYTES,
        "page_count": page_count,
        "ocr_mode": "NEW_LOCAL_DEV_OCR_EXECUTION",
        "new_ocr_calls": len(validated_pages),
        "pages": manifest_pages,
    })
    write_json(OUT_DIR / "fpt_r16_integrated_result.json", result)
    write_json(OUT_DIR / "six_indicators_report.json", result["six_indicators"])

    # Compute frozen EVIDENCE_SHA256SUMS.txt
    ev_files = sorted(p.relative_to(OUT_DIR).as_posix() for p in OUT_DIR.rglob("*") if p.is_file() and p.name != "EVIDENCE_SHA256SUMS.txt")
    (OUT_DIR / "EVIDENCE_SHA256SUMS.txt").write_text(
        "\n".join(f"{sha256_file(OUT_DIR / f)}  {f}" for f in ev_files) + "\n", encoding="utf-8", newline="\n"
    )

    print("\n=== FROZEN FPT LOCAL WORKER SUMMARY ===")
    print("Pages OCR'd:", [p["page"] for p in sorted(validated_pages, key=lambda x: x["page"])], "total_s:", rt_prov["total_wall_seconds"])
    print("Pending:", result["pending_count"], "/ 6 | Verified:", result["verified_count"])
    print("Notes accounting evidence:", json.dumps(result.get("notes_accounting_evidence"), ensure_ascii=False))
    print("Binder pages summary:", json.dumps(result.get("binder_pages_summary"), ensure_ascii=False))
    print("Generalized scans:", json.dumps(result.get("generalized_table_scans"), ensure_ascii=False))
    for k, v in result["six_indicators"].items():
        print(f"  {k}: status={v['status']} val={v.get('normalized_value_vnd')} raw={v.get('raw_value')} page={v.get('page')} code={v.get('row_code')} col={v.get('column_role')} period={v.get('period_start')}..{v.get('period_date')} unit={v.get('unit_code')} scope={v.get('scope')} conf={v.get('confidence')} reasons={v.get('reasons')}")


if __name__ == "__main__":
    main()
