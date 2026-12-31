#!/usr/bin/env python3
"""Offline fixture test suite for Real Document Sandbox R01 Adapter (pre-CI verification)."""
from __future__ import annotations

import ast
import json
import pathlib
import subprocess
import sys

WS = pathlib.Path(r"d:\AI-SYSTEM\DATA_ANALYST_Antigravity_Onboarding\DATA_ANALYST_Antigravity")
PREP = WS / "B" / "b_real_doc_sandbox_r01_prep"
R06_DEPLOY = WS / "B" / "b_financial_table_binder_r06_candidate" / "deploy"
GIT_BASH = pathlib.Path(r"C:\Program Files\Git\bin\bash.exe")

# Normalize LF
for fn in ("real_doc_sandbox_adapter.py", "run_real_doc_sandbox_r01.sh"):
    p = PREP / fn
    raw = p.read_bytes()
    if b"\r\n" in raw:
        p.write_bytes(raw.replace(b"\r\n", b"\n"))

sys.path.insert(0, str(R06_DEPLOY))
sys.path.insert(0, str(PREP))
import real_doc_sandbox_adapter as adapter


def make_tsv(specs: list[tuple[str, int, int, int, int, float]]) -> str:
    rows = ["level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext"]
    for idx, (t, x, y, w, h, c) in enumerate(specs, 1):
        rows.append(f"5\t1\t1\t1\t1\t{idx}\t{x}\t{y}\t{w}\t{h}\t{c}\t{t}")
    return "\n".join(rows) + "\n"


def line_tokens(text: str, x0: int, y: int, h: int = 24, conf: float = 95.0, char_w: int = 12, gap: int = 10) -> list[tuple]:
    out = []
    cur = x0
    for part in text.split():
        w = max(20, len(part) * char_w)
        out.append((part, cur, y, w, h, conf))
        cur += w + gap
    return out


def main() -> int:
    results = []

    def rec(name: str, ok: bool, detail: str):
        results.append({"test": name, "status": "PASS" if ok else "FAIL", "detail": detail})
        print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")

    # 1. Syntax checks
    ast.parse((PREP / "real_doc_sandbox_adapter.py").read_text("utf-8"))
    posix_sh = "/" + str(PREP / "run_real_doc_sandbox_r01.sh")[0].lower() + (PREP / "run_real_doc_sandbox_r01.sh").as_posix()[2:]
    p_sh = subprocess.run([str(GIT_BASH), "-lc", f"bash -n '{posix_sh}'"], capture_output=True, text=True)
    rec("SYNTAX_PY_AND_BASH_N", p_sh.returncode == 0, f"bash -n rc={p_sh.returncode}")

    # 2. End-to-end adapter pipeline on synthetic CEO-like TSV (pdf_rotate_deg=270, pdfium_applied=True, binder_rot=0)
    tsv_p1 = make_tsv(
        line_tokens("BẢNG CÂN ĐỐI KẾ TOÁN RIÊNG QUÝ III NĂM 2026", 80, 40)
        + line_tokens("Đơn vị tính: đồng", 1000, 90)
        + [
            ("Mã", 585, 200, 38, 24, 95), ("số", 628, 200, 34, 24, 95), ("TM", 720, 200, 42, 24, 95),
            ("Số", 860, 200, 30, 24, 95), ("cuối", 898, 200, 48, 24, 95), ("quý", 954, 200, 48, 24, 95),
            ("Số", 1110, 200, 30, 24, 95), ("đầu", 1148, 200, 44, 24, 95), ("năm", 1200, 200, 48, 24, 95),
            ("TỔNG", 80, 300, 70, 24, 93), ("CỘNG", 160, 300, 70, 24, 93), ("TÀI", 240, 300, 45, 24, 93), ("SẢN", 295, 300, 50, 24, 93),
            ("270", 600, 300, 45, 24, 95), ("5.000.000", 860, 300, 120, 24, 94), ("4.500.000", 1110, 300, 120, 24, 94),
            ("NỢ", 80, 350, 40, 24, 93), ("PHẢI", 130, 350, 55, 24, 93), ("TRẢ", 195, 350, 48, 24, 93),
            ("300", 600, 350, 45, 24, 95), ("2.000.000", 860, 350, 120, 24, 94), ("1.800.000", 1110, 350, 120, 24, 94),
            ("VỐN", 80, 400, 52, 24, 93), ("CHỦ", 140, 400, 52, 24, 93), ("SỞ", 200, 400, 36, 24, 93), ("HỮU", 244, 400, 52, 24, 93),
            ("400", 600, 400, 45, 24, 95), ("3.000.000", 860, 400, 120, 24, 94), ("2.700.000", 1110, 400, 120, 24, 94),
        ]
    )
    recs = [
        {
            "page": 1,
            "pdf_rotate_deg": 270,
            "pdfium_applied_pdf_rotate": True,
            "pixel_orientation_correction_ccw_deg": 0,
            "binder_coordinate_rotation_deg": 0,
            "render_dimensions": [1600, 2200],
            "tsv": tsv_p1,
            "ocr_seconds": 1.25,
            "self_vmhwm_kib": 82000,
            "tesseract_vmhwm_kib": 145000,
        }
    ]
    doc_access = {"status": "PASS_SANDBOX", "size_bytes": 7868701, "sha256": "d1ad7df8fcee42331e9c0381ea568ad729e1d35dd503ebf53cb7f25f64c6a601", "page_count": 30}
    out = adapter.run_adapter_pipeline(recs, doc_access, batches_run=1, total_wall_seconds=2.5)
    m = out["metrics"]
    rec(
        "ADAPTER_E2E_NO_DOUBLE_ROTATION_AND_7_METRICS",
        m["5_FINANCIAL_EXTRACTION"]["pending_indicators_count"] == 3
        and m["6_EVIDENCE_COMPLETENESS"]["all_pending_indicators_have_complete_lineage"] is True
        and m["6_EVIDENCE_COMPLETENESS"]["zero_verified_confirmed"] is True
        and m["2_OCR_EXECUTION"]["orientation_corrections"]["1"]["pdf_rotate_deg"] == 270
        and m["2_OCR_EXECUTION"]["orientation_corrections"]["1"]["binder_coordinate_rotation_deg"] == 0,
        f"pending={m['5_FINANCIAL_EXTRACTION']['pending_indicators_count']}/6, pdf_rot=270, binder_rot=0",
    )

    # 3. Negative control: double-rotation guard must trigger if pdfium_applied_pdf_rotate=True & binder_rot=270
    bad_recs = [dict(recs[0], binder_coordinate_rotation_deg=270)]
    double_rot_caught = False
    try:
        adapter.run_adapter_pipeline(bad_recs, doc_access, batches_run=1, total_wall_seconds=1.0)
    except ValueError as exc:
        double_rot_caught = (str(exc) == "DOUBLE_ROTATION_GUARD_TRIGGERED")
    rec("ANTI_DOUBLE_ROTATION_GUARD_FAILS_CLOSED", double_rot_caught, f"caught={double_rot_caught}")

    # 4. Readability scorer distinguishes upright BCTC vs sideways gibberish
    rd_good = adapter.score_ocr_readability(adapter.parse_tsv_words(tsv_p1))
    rd_bad = adapter.score_ocr_readability(adapter.parse_tsv_words(make_tsv([("|||", 10, 10, 5, 20, 18), ("x~", 30, 50, 8, 12, 22)])))
    rec("READABILITY_SCORER_DISTINGUISHES_SIDEWAYS_GIBBERISH",
        rd_good["header_resolved"] is True and rd_good["bctc_cue_count"] >= 4 and rd_bad["header_resolved"] is False and rd_bad["bctc_cue_count"] == 0,
        f"good_score={rd_good['score']}, bad_score={rd_bad['score']}")

    # 5. Hard budget cap (>9 pages rejected)
    import os
    p_cap = subprocess.run(
        [sys.executable, str(PREP / "real_doc_sandbox_adapter.py"),
         "--pdf", "nonexistent.pdf", "--expected-sha256", "0" * 64, "--expected-bytes", "1", "--max-pages", "10"],
        capture_output=True, text=True,
        env={**os.environ, "PYTHONPATH": str(R06_DEPLOY)},
    )
    rec("HARD_BUDGET_CAP_REJECTS_GT_9_PAGES", p_cap.returncode != 0 and "Exceeds hard sandbox budget" in p_cap.stderr,
        f"rc={p_cap.returncode}, stderr={p_cap.stderr.strip()}")

    passed = sum(1 for r in results if r["status"] == "PASS")
    summary = {"total": len(results), "passed": passed, "status": "PASS_ISOLATED" if passed == len(results) else "FAIL", "results": results}
    (PREP / "adapter_fixture_test_results.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(f"\nSUMMARY: {passed}/{len(results)} PASS ({summary['status']})")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
