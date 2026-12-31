#!/usr/bin/env python3
"""Comprehensive regression & adversarial verification suite for Financial Table Binder R06.

All token/coordinate test cases below are SYNTHETIC_TOKEN_FIXTURE (NOT real OCR output
from CEO PDF d1ad7df8... which is absent from the workspace).
"""
from __future__ import annotations

import difflib
import hashlib
import json
import pathlib
import shutil
import subprocess
import sys
import tempfile

WS = pathlib.Path(r"d:\AI-SYSTEM\DATA_ANALYST_Antigravity_Onboarding\DATA_ANALYST_Antigravity")
R05_DIR = WS / "B" / "ocr_runtime_r05_ci_repo"
R06_DIR = WS / "B" / "b_financial_table_binder_r06_candidate"
GIT_BASH = pathlib.Path(r"C:\Program Files\Git\bin\bash.exe")


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def mk_words(specs: list[tuple[str, int, int, int, int, float]]) -> list[dict]:
    return [
        {"id": i + 1, "text": t, "x": x, "y": y, "w": w, "h": h, "conf": float(c)}
        for i, (t, x, y, w, h, c) in enumerate(specs)
    ]


def line_tokens(text: str, x0: int, y: int, h: int = 24, conf: float = 95.0, char_w: int = 12, gap: int = 10) -> list[tuple]:
    out = []
    cur = x0
    for part in text.split():
        w = max(20, len(part) * char_w)
        out.append((part, cur, y, w, h, conf))
        cur += w + gap
    return out


def rotate_specs(specs: list[tuple], rotation: int, upright_w: int, upright_h: int) -> tuple[list[tuple], tuple[int, int]]:
    out = []
    for t, x, y, w, h, c in specs:
        if rotation == 90:
            out.append((t, upright_h - y - h, x, h, w, c))
        elif rotation == 180:
            out.append((t, upright_w - x - w, upright_h - y - h, w, h, c))
        elif rotation == 270:
            out.append((t, y, upright_w - x - w, h, w, c))
        else:
            out.append((t, x, y, w, h, c))
    rot_size = (upright_h, upright_w) if rotation in (90, 270) else (upright_w, upright_h)
    return out, rot_size


def assert_no_verified(obj) -> None:
    if isinstance(obj, dict):
        if obj.get("status") == "VERIFIED" or obj.get("verification") == "VERIFIED" or obj.get("verification_status") == "VERIFIED":
            raise AssertionError(f"Unexpected VERIFIED value in {obj}")
        for v in obj.values():
            assert_no_verified(v)
    elif isinstance(obj, list):
        for item in obj:
            assert_no_verified(item)


def main() -> int:
    # 0. Normalize LF on allowlist, update SHA256SUMS.txt, and write unified diff from R05
    allowlist = [
        ln.strip()
        for ln in (R06_DIR / "UPLOAD_ALLOWLIST.txt").read_text("utf-8").splitlines()
        if ln.strip() and not ln.strip().startswith("#")
    ]
    for rel in allowlist:
        p = R06_DIR / rel
        raw = p.read_bytes()
        if b"\r\n" in raw:
            p.write_bytes(raw.replace(b"\r\n", b"\n"))

    r05_sums = [ln.strip() for ln in (R05_DIR / "SHA256SUMS.txt").read_text("utf-8").splitlines() if ln.strip()]
    ordered_rels = [ln.split("  ", 1)[1] for ln in r05_sums]
    new_sums = "".join(f"{sha256_bytes((R06_DIR / rel).read_bytes())}  {rel}\n" for rel in ordered_rels)
    (R06_DIR / "SHA256SUMS.txt").write_bytes(new_sums.encode("utf-8"))

    changed, unchanged, diff_chunks = [], [], []
    for rel in ordered_rels + ["SHA256SUMS.txt"]:
        b_raw = (R05_DIR / rel).read_bytes()
        c_raw = (R06_DIR / rel).read_bytes()
        if b_raw == c_raw:
            unchanged.append(rel)
        else:
            changed.append(rel)
            diff_chunks.append(
                "".join(
                    difflib.unified_diff(
                        b_raw.decode("utf-8").splitlines(keepends=True),
                        c_raw.decode("utf-8").splitlines(keepends=True),
                        fromfile=f"a/{rel}",
                        tofile=f"b/{rel}",
                    )
                )
            )
    (R06_DIR / "DIFF_FROM_R05_f143dbfd.patch").write_bytes("".join(diff_chunks).replace("\r\n", "\n").encode("utf-8"))

    # Import R06 coordinate_binder
    sys.path.insert(0, str(R06_DIR / "deploy"))
    import coordinate_binder as b

    results: list[dict] = []

    def rec(group: str, name: str, ok: bool, detail: str):
        results.append({"group": group, "test": name, "status": "PASS" if ok else "FAIL", "detail": detail})
        print(f"[{'PASS' if ok else 'FAIL'}] [{group}] {name}: {detail}")

    # --- GROUP A: BASELINE INTEGRITY & MINIMAL PATCH SCOPE ---
    crlf = [rel for rel in allowlist if b"\r" in (R06_DIR / rel).read_bytes()]
    rec("INTEGRITY", "LF_ONLY_AND_MINIMAL_2_FILE_DIFF_VS_R05",
        len(crlf) == 0 and set(changed) == {"deploy/coordinate_binder.py", "SHA256SUMS.txt"} and len(unchanged) == 19,
        f"changed={sorted(changed)}, unchanged={len(unchanged)}, crlf={crlf}")

    with tempfile.TemporaryDirectory(prefix="r06-src-int-") as td:
        td_p = pathlib.Path(td)
        for rel in allowlist:
            dst = td_p / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(R06_DIR / rel, dst)
        posix_td = "/" + td_p.drive[0].lower() + td_p.as_posix()[2:]
        p = subprocess.run([str(GIT_BASH), "-lc", f"cd '{posix_td}' && bash ci/verify_source_integrity.sh"], capture_output=True, text=True)
        rec("INTEGRITY", "BASH_VERIFY_SOURCE_INTEGRITY_20_OF_20",
            p.returncode == 0 and "SOURCE_INTEGRITY: PASS" in p.stdout,
            f"rc={p.returncode}, stdout={p.stdout.strip()}")

    # --- GROUP B: R05 BACKWARD-COMPATIBILITY REGRESSION ---
    r05_rigid = mk_words([
        ("Mã", 600, 170, 38, 24, 95), ("số", 602, 200, 34, 24, 95),
        ("Thuyết", 700, 170, 75, 24, 94), ("minh", 710, 200, 55, 24, 94),
        ("Số", 860, 200, 30, 24, 95), ("cuối", 898, 200, 48, 24, 95), ("năm", 954, 200, 48, 24, 95),
        ("Số", 1110, 200, 30, 24, 95), ("đầu", 1148, 200, 44, 24, 95), ("năm", 1200, 200, 48, 24, 95),
        ("TỔNG", 100, 300, 70, 24, 92), ("CỘNG", 180, 300, 70, 24, 92), ("TÀI", 260, 300, 45, 24, 92), ("SẢN", 315, 300, 50, 24, 92),
        ("270", 600, 300, 45, 24, 95),
        ("1.500.000.000", 850, 300, 160, 24, 94),
        ("1.200.000.000", 1100, 300, 160, 24, 94),
    ])
    res_rigid = b.bind(r05_rigid)
    assert_no_verified(res_rigid)
    rec("REGRESSION", "R05_RIGID_ANNUAL_BACKWARD_COMPAT",
        res_rigid["status"] == "PENDING"
        and len(res_rigid["rows"]) == 1
        and res_rigid["rows"][0]["status"] == "PENDING"
        and res_rigid["rows"][0]["cells"]["CLOSE"]["value"] == 1500000000
        and res_rigid["rows"][0]["cells"]["OPEN"]["value"] == 1200000000
        and all(k in res_rigid["header"] for k in ("CLOSE", "OPEN", "split", "amount_left", "amount_right", "header_bottom")),
        f"status={res_rigid['status']}, close={res_rigid['rows'][0]['cells']['CLOSE']['value']}")

    # Non-BCTC synthetic page (as in test_container_http_synthetic.py)
    synth_non_bctc = mk_words(line_tokens("SYNTHETIC IMAGE-ONLY FIXTURE PAGE 1", 60, 70) + line_tokens("SAMPLE CODE 999 VALUE 123456", 60, 280))
    res_non = b.bind(synth_non_bctc)
    assert_no_verified(res_non)
    rec("REGRESSION", "SYNTHETIC_NON_BCTC_PAGE_NEEDS_REVIEW",
        res_non["status"] == "NEEDS_REVIEW" and res_non["reason"] == "HEADER_UNRESOLVED" and res_non["rows"] == [],
        f"status={res_non['status']}, reason={res_non['reason']}")

    # Duplicate code on same page -> NEEDS_REVIEW (DUPLICATE_CODE)
    dup_words = mk_words([
        ("Mã", 600, 170, 38, 24, 95), ("số", 602, 200, 34, 24, 95),
        ("TM", 720, 200, 40, 24, 95),
        ("Số", 860, 200, 30, 24, 95), ("cuối", 898, 200, 48, 24, 95), ("năm", 954, 200, 48, 24, 95),
        ("Số", 1110, 200, 30, 24, 95), ("đầu", 1148, 200, 44, 24, 95), ("năm", 1200, 200, 48, 24, 95),
        ("Tài", 100, 300, 40, 24, 92), ("sản", 150, 300, 40, 24, 92), ("270", 600, 300, 45, 24, 95), ("1.000", 880, 300, 70, 24, 94), ("900", 1130, 300, 60, 24, 94),
        ("Tài", 100, 350, 40, 24, 92), ("sản", 150, 350, 40, 24, 92), ("270", 600, 350, 45, 24, 95), ("2.000", 880, 350, 70, 24, 94), ("1.800", 1130, 350, 70, 24, 94),
    ])
    res_dup = b.bind(dup_words)
    assert_no_verified(res_dup)
    rec("REGRESSION", "DUPLICATE_CODE_SAME_PAGE_NEEDS_REVIEW",
        all(r["status"] == "NEEDS_REVIEW" and r.get("reason") == "DUPLICATE_CODE" for r in res_dup["rows"]) and len(res_dup["rows"]) == 2,
        f"row_reasons={[r.get('reason') for r in res_dup['rows']]}")

    # TSV load() round-trip
    with tempfile.TemporaryDirectory(prefix="r06-tsv-") as td:
        tsv_p = pathlib.Path(td) / "sample.tsv"
        tsv_p.write_text(
            "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n"
            "5\t1\t1\t1\t1\t1\t600\t200\t38\t24\t95.0\tMã\n"
            "4\t1\t1\t1\t1\t0\t0\t0\t0\t0\t-1\t\n",
            encoding="utf-8",
        )
        loaded = b.load(tsv_p)
        rec("REGRESSION", "TSV_LOAD_LEVEL5_FILTER",
            len(loaded) == 1 and loaded[0]["text"] == "Mã" and loaded[0]["x"] == 600,
            f"loaded={loaded}")

    # --- GROUP C: GENERALIZATION POSITIVE FIXTURES (ALL 6 REPRODUCED BUGS FIXED) ---
    # POS 1: Quarterly "Số cuối quý", 1-line "Mã số", abbreviated "TM", nghìn đồng, Hợp nhất
    pos1 = mk_words(
        line_tokens("BẢNG CÂN ĐỐI KẾ TOÁN HỢP NHẤT QUÝ III NĂM 2026", 100, 40)
        + line_tokens("Đơn vị tính: nghìn đồng", 1000, 90)
        + [
            ("Mã", 585, 200, 38, 24, 95), ("số", 628, 200, 34, 24, 95),
            ("TM", 720, 200, 42, 24, 95),
            ("Số", 860, 200, 30, 24, 95), ("cuối", 898, 200, 48, 24, 95), ("quý", 954, 200, 48, 24, 95),
            ("Số", 1110, 200, 30, 24, 95), ("đầu", 1148, 200, 44, 24, 95), ("năm", 1200, 200, 48, 24, 95),
            ("TỔNG", 100, 300, 70, 24, 92), ("CỘNG", 180, 300, 70, 24, 92), ("TÀI", 260, 300, 45, 24, 92), ("SẢN", 315, 300, 50, 24, 92),
            ("270", 600, 300, 45, 24, 95),
            ("2.500.000", 870, 300, 120, 24, 94),
            ("2.100.000", 1120, 300, 120, 24, 94),
        ]
    )
    res_p1 = b.bind(pos1, page_number=1)
    assert_no_verified(res_p1)
    rec("POSITIVE", "POS1_QUARTERLY_1LINE_MASO_TM_NGHIN_DONG",
        res_p1["status"] == "PENDING"
        and res_p1["header"]["code_layout"] == "SINGLE_LINE"
        and res_p1["header"]["note_layout"] == "ABBREVIATED"
        and res_p1["metadata"]["report_period_type"] == "QUARTERLY"
        and res_p1["metadata"]["scope"] == "CONSOLIDATED"
        and res_p1["metadata"]["unit"]["unit_multiplier"] == 1000
        and res_p1["rows"][0]["cells"]["CLOSE"]["value"] == 2500000,
        f"code={res_p1['header']['code_layout']}, note={res_p1['header']['note_layout']}, val={res_p1['rows'][0]['cells']['CLOSE']['value']}")

    # POS 2: Semi-annual with date headers (30/06/2026 vs 01/01/2026), NO Thuyết minh column, triệu đồng, Riêng lẻ
    pos2 = mk_words(
        line_tokens("BẢNG CÂN ĐỐI KẾ TOÁN RIÊNG BÁN NIÊN 2026", 100, 40)
        + line_tokens("ĐVT: triệu đồng", 1000, 90)
        + [
            ("Mã", 585, 200, 38, 24, 95), ("số", 628, 200, 34, 24, 95),
            ("30/06/2026", 860, 200, 130, 24, 95),
            ("01/01/2026", 1110, 200, 130, 24, 95),
            ("Nợ", 100, 300, 36, 24, 92), ("phải", 145, 300, 48, 24, 92), ("trả", 200, 300, 38, 24, 92),
            ("300", 600, 300, 45, 24, 95),
            ("850,000", 880, 300, 100, 24, 94),
            ("790,000", 1130, 300, 100, 24, 94),
        ]
    )
    res_p2 = b.bind(pos2, page_number=1)
    assert_no_verified(res_p2)
    rec("POSITIVE", "POS2_SEMI_ANNUAL_DATE_HEADERS_NO_NOTE_SEPARATE",
        res_p2["status"] == "PENDING"
        and res_p2["header"]["note_layout"] == "ABSENT"
        and res_p2["metadata"]["report_period_type"] == "SEMI_ANNUAL"
        and res_p2["metadata"]["scope"] == "SEPARATE"
        and res_p2["metadata"]["unit"]["unit_multiplier"] == 1_000_000
        and res_p2["rows"][0]["cells"]["CLOSE"]["period_date"] == "2026-06-30"
        and res_p2["rows"][0]["cells"]["CLOSE"]["value"] == 850000,
        f"note={res_p2['header']['note_layout']}, period={res_p2['rows'][0]['cells']['CLOSE']['period_date']}")

    # POS 3: 4-column multi-tier KQKD (Quý IV + Lũy kế wrapped 2 lines x Năm nay/Năm trước) + negative parens + body row "công ty mẹ"
    pos3 = mk_words(
        line_tokens("BÁO CÁO KẾT QUẢ HOẠT ĐỘNG KINH DOANH HỢP NHẤT QUÝ IV NĂM 2026", 80, 40)
        + line_tokens("Đơn vị tính: đồng", 1050, 85)
        + [
            ("Mã", 585, 200, 38, 24, 95), ("số", 628, 200, 34, 24, 95),
            ("TM", 700, 200, 42, 24, 95),
            ("Quý", 860, 155, 45, 24, 95), ("IV", 912, 155, 28, 24, 95),
            ("Lũy", 1160, 130, 44, 24, 95), ("kế", 1210, 130, 30, 24, 95), ("từ", 1246, 130, 26, 24, 95), ("đầu", 1278, 130, 42, 24, 95), ("năm", 1326, 130, 48, 24, 95),
            ("đến", 1180, 160, 42, 24, 95), ("cuối", 1228, 160, 48, 24, 95), ("quý", 1282, 160, 44, 24, 95), ("này", 1332, 160, 42, 24, 95),
            ("Năm", 800, 200, 48, 24, 95), ("nay", 854, 200, 42, 24, 95),
            ("Năm", 940, 200, 48, 24, 95), ("trước", 994, 200, 58, 24, 95),
            ("Năm", 1100, 200, 48, 24, 95), ("nay", 1154, 200, 42, 24, 95),
            ("Năm", 1260, 200, 48, 24, 95), ("trước", 1314, 200, 58, 24, 95),
            # Row 10: Doanh thu thuần
            ("Doanh", 80, 300, 70, 24, 93), ("thu", 158, 300, 40, 24, 93), ("thuần", 206, 300, 62, 24, 93),
            ("10", 600, 300, 32, 24, 95),
            ("500.000.000", 795, 300, 115, 24, 94), ("450.000.000", 935, 300, 115, 24, 94),
            ("2.100.000.000", 1090, 300, 130, 24, 94), ("1.900.000.000", 1250, 300, 130, 24, 94),
            # Row 20: Lợi nhuận gộp (must NOT be misbound as OPERATING_CASH_FLOW!)
            ("Lợi", 80, 345, 40, 24, 93), ("nhuận", 128, 345, 65, 24, 93), ("gộp", 200, 345, 42, 24, 93),
            ("20", 600, 345, 32, 24, 95),
            ("100.000.000", 795, 345, 115, 24, 94), ("90.000.000", 935, 345, 110, 24, 94),
            ("400.000.000", 1090, 345, 120, 24, 94), ("350.000.000", 1250, 345, 120, 24, 94),
            # Row 60: Lợi nhuận sau thuế (negative in parentheses)
            ("Lợi", 80, 390, 40, 24, 93), ("nhuận", 128, 390, 65, 24, 93), ("sau", 200, 390, 42, 24, 93), ("thuế", 250, 390, 48, 24, 93),
            ("60", 600, 390, 32, 24, 95),
            ("(12.500.000)", 795, 390, 120, 24, 94), ("15.000.000", 935, 390, 110, 24, 94),
            ("(45.000.000)", 1090, 390, 120, 24, 94), ("60.000.000", 1250, 390, 115, 24, 94),
            # Row 61: LNST của công ty mẹ (must NOT trigger CONFLICTING_SCOPE on Consolidated KQKD!)
            ("Lợi", 80, 435, 40, 24, 93), ("nhuận", 128, 435, 65, 24, 93), ("sau", 200, 435, 42, 24, 93), ("thuế", 250, 435, 48, 24, 93), ("công", 306, 435, 50, 24, 93), ("ty", 364, 435, 28, 24, 93), ("mẹ", 398, 435, 34, 24, 93),
            ("61", 600, 435, 32, 24, 95),
            ("(10.000.000)", 795, 435, 120, 24, 94), ("12.000.000", 935, 435, 110, 24, 94),
            ("(40.000.000)", 1090, 435, 120, 24, 94), ("50.000.000", 1250, 435, 115, 24, 94),
        ]
    )
    res_p3 = b.bind(pos3, page_number=3)
    assert_no_verified(res_p3)
    roles_p3 = [c["role"] for c in res_p3["header"]["columns"]]
    row60 = [r for r in res_p3["rows"] if r["code"] == "60"][0]
    rec("POSITIVE", "POS3_4COL_MULTITIER_KQKD_NEGATIVE_PARENS_NO_FALSE_SCOPE",
        res_p3["status"] == "PENDING"
        and roles_p3 == ["QUARTER_CURRENT", "QUARTER_PRIOR", "YTD_CURRENT", "YTD_PRIOR"]
        and res_p3["metadata"]["scope"] == "CONSOLIDATED"
        and res_p3["metadata"]["scope_status"] == "DECLARED"
        and row60["cells"]["QUARTER_CURRENT"]["value"] == -12500000
        and row60["cells"]["YTD_CURRENT"]["value"] == -45000000,
        f"roles={roles_p3}, scope={res_p3['metadata']['scope']}, ytd_npat={row60['cells']['YTD_CURRENT']['value']}")

    # POS 4: Rotated tables (90, 180, 270 degrees)
    base_specs = (
        line_tokens("BẢNG CÂN ĐỐI KẾ TOÁN HỢP NHẤT", 100, 40)
        + line_tokens("Đơn vị tính: đồng", 1000, 90)
        + [
            ("Mã", 585, 200, 38, 24, 95), ("số", 628, 200, 34, 24, 95),
            ("TM", 720, 200, 42, 24, 95),
            ("Số", 860, 200, 30, 24, 95), ("cuối", 898, 200, 48, 24, 95), ("quý", 954, 200, 48, 24, 95),
            ("Số", 1110, 200, 30, 24, 95), ("đầu", 1148, 200, 44, 24, 95), ("năm", 1200, 200, 48, 24, 95),
            ("TỔNG", 100, 300, 70, 24, 92), ("TÀI", 180, 300, 45, 24, 92), ("SẢN", 235, 300, 50, 24, 92),
            ("270", 600, 300, 45, 24, 95),
            ("9.876.543.210", 850, 300, 160, 24, 94),
            ("8.765.432.100", 1100, 300, 160, 24, 94),
        ]
    )
    rot_ok = True
    for deg in (90, 180, 270):
        rspecs, rsize = rotate_specs(base_specs, deg, 1600, 2200)
        rr = b.bind(mk_words(rspecs), rotation=deg, page_size=rsize, page_number=6)
        assert_no_verified(rr)
        if rr["status"] != "PENDING" or rr["rows"][0]["cells"]["CLOSE"]["value"] != 9876543210:
            rot_ok = False
        tok = rr["rows"][0]["cells"]["CLOSE"]["token"]
        if tok["norm_bbox"] != [850, 300, 160, 24] or tok["raw_bbox"] == tok["norm_bbox"]:
            rot_ok = False
    rec("POSITIVE", "POS4_ROTATED_90_180_270_EXACT_RESTORATION", rot_ok, "90/180/270 deg restored exact upright bbox & values")

    # POS 5: Full multi-page document (CĐKT page 1 + continuation page 2 + KQKD page 3 + LCTT page 4) -> ALL 6 INDICATORS
    p_bs1 = mk_words(
        line_tokens("BẢNG CÂN ĐỐI KẾ TOÁN HỢP NHẤT QUÝ IV NĂM 2026", 80, 40)
        + line_tokens("Đơn vị tính: triệu đồng", 1000, 90)
        + [
            ("Mã", 585, 200, 38, 24, 95), ("số", 628, 200, 34, 24, 95),
            ("TM", 720, 200, 42, 24, 95),
            ("Số", 860, 200, 30, 24, 95), ("cuối", 898, 200, 48, 24, 95), ("quý", 954, 200, 48, 24, 95),
            ("Số", 1110, 200, 30, 24, 95), ("đầu", 1148, 200, 44, 24, 95), ("năm", 1200, 200, 48, 24, 95),
            ("TỔNG", 80, 320, 70, 24, 93), ("CỘNG", 160, 320, 70, 24, 93), ("TÀI", 240, 320, 45, 24, 93), ("SẢN", 295, 320, 50, 24, 93),
            ("270", 600, 320, 45, 24, 95),
            ("10.000", 880, 320, 90, 24, 94), ("9.000", 1130, 320, 80, 24, 94),
        ]
    )
    # Page 2: continuation without repeated header!
    p_bs2 = mk_words([
        ("NỢ", 80, 120, 40, 24, 93), ("PHẢI", 130, 120, 55, 24, 93), ("TRẢ", 195, 120, 48, 24, 93),
        ("300", 600, 120, 45, 24, 95),
        ("6.000", 880, 120, 80, 24, 94), ("5.500", 1130, 120, 80, 24, 94),
        ("VỐN", 80, 180, 52, 24, 93), ("CHỦ", 140, 180, 52, 24, 93), ("SỞ", 200, 180, 36, 24, 93), ("HỮU", 244, 180, 52, 24, 93),
        ("400", 600, 180, 45, 24, 95),
        ("4.000", 880, 180, 80, 24, 94), ("3.500", 1130, 180, 80, 24, 94),
    ])
    # Page 3: KQKD (triệu đồng, Hợp nhất) — includes code 20 (Gross profit) to verify anti-misbinding
    p_is3 = mk_words(
        line_tokens("BÁO CÁO KẾT QUẢ HOẠT ĐỘNG KINH DOANH HỢP NHẤT QUÝ IV NĂM 2026", 80, 40)
        + line_tokens("Đơn vị tính: triệu đồng", 1000, 90)
        + [
            ("Mã", 585, 200, 38, 24, 95), ("số", 628, 200, 34, 24, 95),
            ("TM", 720, 200, 42, 24, 95),
            ("Năm", 860, 200, 48, 24, 95), ("nay", 914, 200, 42, 24, 95),
            ("Năm", 1110, 200, 48, 24, 95), ("trước", 1164, 200, 58, 24, 95),
            ("Doanh", 80, 300, 70, 24, 93), ("thu", 158, 300, 40, 24, 93), ("thuần", 206, 300, 62, 24, 93),
            ("10", 600, 300, 32, 24, 95), ("3.200", 880, 300, 80, 24, 94), ("2.800", 1130, 300, 80, 24, 94),
            ("Lợi", 80, 350, 40, 24, 93), ("nhuận", 128, 350, 65, 24, 93), ("gộp", 200, 350, 42, 24, 93),
            ("20", 600, 350, 32, 24, 95), ("999", 880, 350, 60, 24, 94), ("888", 1130, 350, 60, 24, 94),
            ("Lợi", 80, 400, 40, 24, 93), ("nhuận", 128, 400, 65, 24, 93), ("sau", 200, 400, 42, 24, 93), ("thuế", 250, 400, 48, 24, 93),
            ("60", 600, 400, 32, 24, 95), ("420", 880, 400, 60, 24, 94), ("380", 1130, 400, 60, 24, 94),
        ]
    )
    # Page 4: LCTT (triệu đồng, Hợp nhất) — code 20 is Operating Cash Flow (negative with '-')
    p_cf4 = mk_words(
        line_tokens("BÁO CÁO LƯU CHUYỂN TIỀN TỆ HỢP NHẤT QUÝ IV NĂM 2026", 80, 40)
        + line_tokens("Đơn vị tính: triệu đồng", 1000, 90)
        + [
            ("Mã", 585, 200, 38, 24, 95), ("số", 628, 200, 34, 24, 95),
            ("TM", 720, 200, 42, 24, 95),
            ("Kỳ", 860, 200, 34, 24, 95), ("này", 902, 200, 42, 24, 95),
            ("Kỳ", 1110, 200, 34, 24, 95), ("trước", 1152, 200, 58, 24, 95),
            ("Lưu", 80, 300, 45, 24, 93), ("chuyển", 132, 300, 72, 24, 93), ("tiền", 212, 300, 44, 24, 93), ("thuần", 264, 300, 60, 24, 93), ("từ", 332, 300, 28, 24, 93), ("hoạt", 368, 300, 48, 24, 93), ("động", 424, 300, 52, 24, 93), ("kinh", 484, 300, 45, 24, 93), ("doanh", 532, 300, 42, 24, 93),
            ("20", 600, 300, 32, 24, 95), ("-150", 880, 300, 65, 24, 94), ("210", 1130, 300, 60, 24, 94),
        ]
    )
    doc_full = b.bind_document([
        {"page": 1, "words": p_bs1, "page_size": (1600, 2200)},
        {"page": 2, "words": p_bs2, "page_size": (1600, 2200)},
        {"page": 3, "words": p_is3, "page_size": (1600, 2200)},
        {"page": 4, "words": p_cf4, "page_size": (1600, 2200)},
    ])
    assert_no_verified(doc_full)
    six = doc_full["six_indicators"]
    expected_vnd = {
        "TOTAL_ASSETS": 10_000_000_000,
        "TOTAL_LIABILITIES": 6_000_000_000,
        "TOTAL_EQUITY": 4_000_000_000,
        "NET_REVENUE": 3_200_000_000,
        "NET_PROFIT_AFTER_TAX": 420_000_000,
        "OPERATING_CASH_FLOW": -150_000_000,
    }
    six_ok = (
        doc_full["pages"][1]["continuation"] is True
        and doc_full["pages"][1]["inherited_header_from_page"] == 1
        and all(
            six[k]["status"] == "PENDING"
            and six[k]["provenance_tier"] == "REPORTED"
            and six[k]["verification_status"] == "NOT_PERFORMED"
            and six[k]["normalized_value_vnd"] == v
            and six[k]["unit_multiplier"] == 1_000_000
            and six[k]["scope"] == "CONSOLIDATED"
            and six[k]["bbox_normalized"] is not None
            for k, v in expected_vnd.items()
        )
    )
    rec("POSITIVE", "POS5_MULTIPAGE_CONTINUATION_AND_ALL_6_INDICATORS_EVIDENCE",
        six_ok,
        f"page2_cont={doc_full['pages'][1]['continuation']}, 6_indicators={ {k: six[k]['normalized_value_vnd'] for k in expected_vnd} }")

    # --- GROUP D: ALL 7 MANDATORY ADVERSARIAL / NEGATIVE TEST CATEGORIES ---
    # ADV 1: Nhầm cột (token shifted across column split boundary)
    adv1 = mk_words(
        line_tokens("BẢNG CÂN ĐỐI KẾ TOÁN HỢP NHẤT", 80, 40)
        + line_tokens("Đơn vị tính: đồng", 1000, 90)
        + [
            ("Mã", 585, 200, 38, 24, 95), ("số", 628, 200, 34, 24, 95), ("TM", 720, 200, 42, 24, 95),
            ("Số", 860, 200, 30, 24, 95), ("cuối", 898, 200, 48, 24, 95), ("năm", 954, 200, 48, 24, 95),
            ("Số", 1110, 200, 30, 24, 95), ("đầu", 1148, 200, 44, 24, 95), ("năm", 1200, 200, 48, 24, 95),
            ("TỔNG", 80, 300, 70, 24, 93), ("TÀI", 160, 300, 45, 24, 93), ("SẢN", 215, 300, 50, 24, 93),
            ("270", 600, 300, 45, 24, 95),
            # Shifted right across midpoint (~1055) -> straddles CLOSE & OPEN!
            ("1.500.000", 990, 300, 140, 24, 94),
            ("1.200.000", 1160, 300, 120, 24, 94),
        ]
    )
    r_adv1 = b.bind(adv1, page_number=1)
    assert_no_verified(r_adv1)
    rec("ADVERSARIAL", "ADV1_WRONG_COLUMN_STRADDLING_SPLIT_REJECTED",
        r_adv1["rows"][0]["status"] == "NEEDS_REVIEW" and r_adv1["rows"][0]["cells"]["CLOSE"]["status"] == "NEEDS_REVIEW",
        f"row_status={r_adv1['rows'][0]['status']}, close_reason={r_adv1['rows'][0]['cells']['CLOSE'].get('reason')}")

    # ADV 2a: Nhầm kỳ — 4 columns (2x Năm nay / Năm trước) WITHOUT distinguishing parent tier headers
    adv2a = mk_words(
        line_tokens("BÁO CÁO KẾT QUẢ HOẠT ĐỘNG KINH DOANH HỢP NHẤT", 80, 40)
        + line_tokens("Đơn vị tính: đồng", 1000, 90)
        + [
            ("Mã", 585, 200, 38, 24, 95), ("số", 628, 200, 34, 24, 95), ("TM", 700, 200, 42, 24, 95),
            ("Năm", 800, 200, 48, 24, 95), ("nay", 854, 200, 42, 24, 95),
            ("Năm", 940, 200, 48, 24, 95), ("trước", 994, 200, 58, 24, 95),
            ("Năm", 1100, 200, 48, 24, 95), ("nay", 1154, 200, 42, 24, 95),
            ("Năm", 1260, 200, 48, 24, 95), ("trước", 1314, 200, 58, 24, 95),
            ("Doanh", 80, 300, 70, 24, 93), ("thu", 158, 300, 40, 24, 93), ("thuần", 206, 300, 62, 24, 93),
            ("10", 600, 300, 32, 24, 95), ("100", 810, 300, 45, 24, 94), ("90", 950, 300, 40, 24, 94), ("400", 1110, 300, 45, 24, 94), ("350", 1270, 300, 45, 24, 94),
        ]
    )
    r_adv2a = b.bind(adv2a, page_number=1)
    assert_no_verified(r_adv2a)
    rec("ADVERSARIAL", "ADV2A_WRONG_PERIOD_4COL_MISSING_PARENT_TIERS",
        r_adv2a["status"] == "NEEDS_REVIEW" and r_adv2a["reason"] == "HEADER_AMBIGUOUS_PERIOD_TIERS",
        f"status={r_adv2a['status']}, reason={r_adv2a['reason']}")

    # ADV 2b: Nhầm kỳ — Reversed date columns (01/01/2026 on left, 31/12/2026 on right) must NOT misbind OPEN as CLOSE
    adv2b = mk_words(
        line_tokens("BẢNG CÂN ĐỐI KẾ TOÁN HỢP NHẤT", 80, 40)
        + line_tokens("Đơn vị tính: đồng", 1000, 90)
        + [
            ("Mã", 585, 200, 38, 24, 95), ("số", 628, 200, 34, 24, 95),
            ("01/01/2026", 860, 200, 130, 24, 95),
            ("31/12/2026", 1110, 200, 130, 24, 95),
            ("TỔNG", 80, 300, 70, 24, 93), ("TÀI", 160, 300, 45, 24, 93), ("SẢN", 215, 300, 50, 24, 93),
            ("270", 600, 300, 45, 24, 95),
            ("1.000", 880, 300, 80, 24, 94),
            ("2.000", 1130, 300, 80, 24, 94),
        ]
    )
    r_adv2b = b.bind(adv2b, page_number=1)
    assert_no_verified(r_adv2b)
    rec("ADVERSARIAL", "ADV2B_REVERSED_PERIOD_DATES_BIND_TO_TRUE_ROLE",
        r_adv2b["rows"][0]["cells"]["CLOSE"]["value"] == 2000 and r_adv2b["rows"][0]["cells"]["OPEN"]["value"] == 1000,
        f"CLOSE={r_adv2b['rows'][0]['cells']['CLOSE']['value']}, OPEN={r_adv2b['rows'][0]['cells']['OPEN']['value']}")

    # ADV 3: Nhầm đơn vị (missing unit, conflicting units across pages, USD non-VND)
    adv3_missing = b.bind_document([{"page": 1, "words": r05_rigid, "page_size": (1600, 2200)}])
    p_bs1_vnd = mk_words(
        line_tokens("BẢNG CÂN ĐỐI KẾ TOÁN HỢP NHẤT", 80, 40)
        + line_tokens("Đơn vị tính: đồng", 1000, 90)
        + [
            ("Mã", 585, 200, 38, 24, 95), ("số", 628, 200, 34, 24, 95), ("TM", 720, 200, 42, 24, 95),
            ("Số", 860, 200, 30, 24, 95), ("cuối", 898, 200, 48, 24, 95), ("năm", 954, 200, 48, 24, 95),
            ("Số", 1110, 200, 30, 24, 95), ("đầu", 1148, 200, 44, 24, 95), ("năm", 1200, 200, 48, 24, 95),
            ("TỔNG", 80, 300, 70, 24, 93), ("TÀI", 160, 300, 45, 24, 93), ("SẢN", 215, 300, 50, 24, 93),
            ("270", 600, 300, 45, 24, 95), ("1.000", 880, 300, 80, 24, 94), ("900", 1130, 300, 60, 24, 94),
        ]
    )
    adv3_conflict = b.bind_document([
        {"page": 1, "words": p_bs1_vnd, "page_size": (1600, 2200)},
        {"page": 2, "words": p_is3, "page_size": (1600, 2200)},  # p_is3 declares triệu đồng!
    ])
    p_usd = mk_words(
        line_tokens("BẢNG CÂN ĐỐI KẾ TOÁN HỢP NHẤT", 80, 40)
        + line_tokens("Đơn vị tính: USD", 1000, 90)
        + [
            ("Mã", 585, 200, 38, 24, 95), ("số", 628, 200, 34, 24, 95), ("TM", 720, 200, 42, 24, 95),
            ("Số", 860, 200, 30, 24, 95), ("cuối", 898, 200, 48, 24, 95), ("năm", 954, 200, 48, 24, 95),
            ("Số", 1110, 200, 30, 24, 95), ("đầu", 1148, 200, 44, 24, 95), ("năm", 1200, 200, 48, 24, 95),
            ("TỔNG", 80, 300, 70, 24, 93), ("TÀI", 160, 300, 45, 24, 93), ("SẢN", 215, 300, 50, 24, 93),
            ("270", 600, 300, 45, 24, 95), ("1.000", 880, 300, 80, 24, 94), ("900", 1130, 300, 60, 24, 94),
        ]
    )
    adv3_usd = b.bind_document([{"page": 1, "words": p_usd, "page_size": (1600, 2200)}])
    assert_no_verified([adv3_missing, adv3_conflict, adv3_usd])
    rec("ADVERSARIAL", "ADV3_WRONG_MISSING_CONFLICTING_NONVND_UNIT",
        adv3_missing["six_indicators"]["TOTAL_ASSETS"]["status"] == "NEEDS_REVIEW"
        and adv3_missing["six_indicators"]["TOTAL_ASSETS"]["normalized_value_vnd"] is None
        and adv3_conflict["status"] == "NEEDS_REVIEW"
        and adv3_conflict["six_indicators"]["TOTAL_ASSETS"]["status"] == "NEEDS_REVIEW"
        and "UNIT_CONFLICTING_UNIT" in adv3_conflict["six_indicators"]["TOTAL_ASSETS"]["reasons"]
        and adv3_usd["six_indicators"]["TOTAL_ASSETS"]["status"] == "NEEDS_REVIEW"
        and "UNIT_NON_VND_UNIT" in adv3_usd["six_indicators"]["TOTAL_ASSETS"]["reasons"],
        f"conflict_reasons={adv3_conflict['six_indicators']['TOTAL_ASSETS']['reasons']}, usd_reasons={adv3_usd['six_indicators']['TOTAL_ASSETS']['reasons']}")

    # ADV 4: Nhầm phạm vi báo cáo (missing scope + conflicting Hợp nhất vs Riêng)
    p_no_scope = mk_words(
        line_tokens("BẢNG CÂN ĐỐI KẾ TOÁN", 80, 40)
        + line_tokens("Đơn vị tính: đồng", 1000, 90)
        + [
            ("Mã", 585, 200, 38, 24, 95), ("số", 628, 200, 34, 24, 95), ("TM", 720, 200, 42, 24, 95),
            ("Số", 860, 200, 30, 24, 95), ("cuối", 898, 200, 48, 24, 95), ("năm", 954, 200, 48, 24, 95),
            ("Số", 1110, 200, 30, 24, 95), ("đầu", 1148, 200, 44, 24, 95), ("năm", 1200, 200, 48, 24, 95),
            ("TỔNG", 80, 300, 70, 24, 93), ("TÀI", 160, 300, 45, 24, 93), ("SẢN", 215, 300, 50, 24, 93),
            ("270", 600, 300, 45, 24, 95), ("1.000", 880, 300, 80, 24, 94), ("900", 1130, 300, 60, 24, 94),
        ]
    )
    adv4_missing = b.bind_document([{"page": 1, "words": p_no_scope, "page_size": (1600, 2200)}])
    adv4_conflict = b.bind_document([
        {"page": 1, "words": p_bs1, "page_size": (1600, 2200)},  # Hợp nhất, triệu đồng
        {"page": 2, "words": pos2, "page_size": (1600, 2200)},   # Riêng, triệu đồng
    ])
    assert_no_verified([adv4_missing, adv4_conflict])
    rec("ADVERSARIAL", "ADV4_WRONG_OR_MISSING_SCOPE_BLOCKED",
        "SCOPE_MISSING_SCOPE" in adv4_missing["six_indicators"]["TOTAL_ASSETS"]["reasons"]
        and adv4_conflict["status"] == "NEEDS_REVIEW"
        and "SCOPE_CONFLICTING_SCOPE" in adv4_conflict["six_indicators"]["TOTAL_ASSETS"]["reasons"],
        f"missing={adv4_missing['six_indicators']['TOTAL_ASSETS']['reasons']}, conflict={adv4_conflict['six_indicators']['TOTAL_ASSETS']['reasons']}")

    # ADV 5: Thiếu tiêu đề (no header on page 1)
    adv5 = b.bind_document([{"page": 1, "words": p_bs2, "page_size": (1600, 2200)}])
    assert_no_verified(adv5)
    rec("ADVERSARIAL", "ADV5_MISSING_HEADER_FAILS_CLOSED",
        adv5["pages"][0]["status"] == "NEEDS_REVIEW" and adv5["pages"][0]["reason"] == "HEADER_UNRESOLVED",
        f"status={adv5['pages'][0]['status']}, reason={adv5['pages'][0]['reason']}")

    # ADV 6: OCR sai chữ số & NO accounting-identity repair
    bad_nums = ["1.2O4.567", "1.23l.456", "1.234.56", "1.234,567", "1,234.567", "-", "(1.234", "1.234)", "12.34"]
    bad_parse_ok = all(b.parse(x) is None for x in bad_nums)
    p_corrupt = mk_words(
        line_tokens("BẢNG CÂN ĐỐI KẾ TOÁN HỢP NHẤT", 80, 40)
        + line_tokens("Đơn vị tính: triệu đồng", 1000, 90)
        + [
            ("Mã", 585, 200, 38, 24, 95), ("số", 628, 200, 34, 24, 95), ("TM", 720, 200, 42, 24, 95),
            ("Số", 860, 200, 30, 24, 95), ("cuối", 898, 200, 48, 24, 95), ("năm", 954, 200, 48, 24, 95),
            ("Số", 1110, 200, 30, 24, 95), ("đầu", 1148, 200, 44, 24, 95), ("năm", 1200, 200, 48, 24, 95),
            ("TỔNG", 80, 300, 70, 24, 93), ("TÀI", 160, 300, 45, 24, 93), ("SẢN", 215, 300, 50, 24, 93),
            ("270", 600, 300, 45, 24, 95), ("1.000", 880, 300, 80, 24, 94), ("900", 1130, 300, 60, 24, 94),
            ("NỢ", 80, 350, 40, 24, 93), ("PHẢI", 130, 350, 55, 24, 93), ("TRẢ", 195, 350, 48, 24, 93),
            ("300", 600, 350, 45, 24, 95), ("400", 880, 350, 60, 24, 94), ("350", 1130, 350, 60, 24, 94),
            # Equity corrupted to "6O0" — MUST stay NEEDS_REVIEW, NEVER repaired to 600 via 1000-400!
            ("VỐN", 80, 400, 52, 24, 93), ("CHỦ", 140, 400, 52, 24, 93), ("SỞ", 200, 400, 36, 24, 93), ("HỮU", 244, 400, 52, 24, 93),
            ("400", 600, 400, 45, 24, 95), ("6O0", 880, 400, 60, 24, 94), ("550", 1130, 400, 60, 24, 94),
        ]
    )
    adv6_doc = b.bind_document([{"page": 1, "words": p_corrupt, "page_size": (1600, 2200)}])
    assert_no_verified(adv6_doc)
    eq6 = adv6_doc["six_indicators"]["TOTAL_EQUITY"]
    rec("ADVERSARIAL", "ADV6_OCR_CORRUPTED_DIGIT_NO_ACCOUNTING_IDENTITY_REPAIR",
        bad_parse_ok and eq6["status"] == "NEEDS_REVIEW" and eq6["normalized_value_vnd"] is None and eq6["parsed_value"] is None,
        f"bad_parse_all_none={bad_parse_ok}, equity_status={eq6['status']}, equity_reasons={eq6['reasons']}")

    # ADV 7: Bảng tiếp nối không đủ chứng cứ (page gap, misaligned code col, width mismatch, invalid rotation)
    # 7a: Page gap (page 1 -> page 3 skipping page 2)
    adv7a = b.bind_document([
        {"page": 1, "words": p_bs1, "page_size": (1600, 2200)},
        {"page": 3, "words": p_bs2, "page_size": (1600, 2200)},
    ])
    # 7b: Misaligned Mã số column on page 2 (shifted +200px)
    p_bs2_shifted = mk_words([
        ("NỢ", 80, 120, 40, 24, 93), ("PHẢI", 130, 120, 55, 24, 93), ("TRẢ", 195, 120, 48, 24, 93),
        ("300", 800, 120, 45, 24, 95), ("6.000", 980, 120, 80, 24, 94), ("5.500", 1200, 120, 80, 24, 94),
    ])
    adv7b = b.bind_document([
        {"page": 1, "words": p_bs1, "page_size": (1600, 2200)},
        {"page": 2, "words": p_bs2_shifted, "page_size": (1600, 2200)},
    ])
    # 7c: Page width mismatch (portrait 1600 -> landscape 2400)
    adv7c = b.bind_document([
        {"page": 1, "words": p_bs1, "page_size": (1600, 2200)},
        {"page": 2, "words": p_bs2, "page_size": (2400, 1600)},
    ])
    # 7d: Rotation without page_size & unsupported rotation angle
    adv7d = b.bind(p_bs1, rotation=90, page_size=None)
    adv7e = b.bind(p_bs1, rotation=45, page_size=(1600, 2200))
    assert_no_verified([adv7a, adv7b, adv7c, adv7d, adv7e])
    rec("ADVERSARIAL", "ADV7_CONTINUATION_GAP_MISALIGN_WIDTH_AND_ROTATION_GUARDS",
        adv7a["pages"][1]["status"] == "NEEDS_REVIEW" and "CONTINUATION_PAGE_GAP" in adv7a["pages"][1].get("continuation_failures", [])
        and adv7b["pages"][1]["status"] == "NEEDS_REVIEW" and adv7b["pages"][1]["reason"] == "CONTINUATION_ALIGNMENT_INSUFFICIENT"
        and adv7c["pages"][1]["status"] == "NEEDS_REVIEW" and "CONTINUATION_PAGE_WIDTH_MISMATCH" in adv7c["pages"][1].get("continuation_failures", [])
        and adv7d["status"] == "NEEDS_REVIEW" and adv7d["reason"] == "ROTATION_PAGE_SIZE_REQUIRED"
        and adv7e["status"] == "NEEDS_REVIEW" and adv7e["reason"] == "UNSUPPORTED_ROTATION",
        f"7a={adv7a['pages'][1].get('continuation_failures')}, 7b={adv7b['pages'][1]['reason']}, 7c={adv7c['pages'][1].get('continuation_failures')}, 7d={adv7d['reason']}, 7e={adv7e['reason']}")

    passed = sum(1 for r in results if r["status"] == "PASS")
    out = {
        "schema": "r06-binder-test-report-v1",
        "fixture_type": "SYNTHETIC_TOKEN_FIXTURE_ONLY_NOT_REAL_CEO_OCR",
        "total": len(results),
        "passed": passed,
        "failed": len(results) - passed,
        "isolated_status": "PASS_ISOLATED" if passed == len(results) else "FAIL",
        "real_ceo_ocr_status": "NOT_RUN_PDF_ABSENT_IN_WORKSPACE_AND_SANDBOX_NOT_EXECUTED",
        "results": results,
    }
    (R06_DIR / "handoff_tests" / "r06_test_results.json").write_text(json.dumps(out, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    # Also save sample structured 6-indicator JSON output as evidence schema example
    ev_dir = R06_DIR / "handoff_evidence"
    ev_dir.mkdir(parents=True, exist_ok=True)
    (ev_dir / "sample_six_indicators_synthetic_output.json").write_text(
        json.dumps(doc_full["six_indicators"], indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    print(f"\nSUMMARY: {passed}/{len(results)} PASS ({out['isolated_status']}; REAL_CEO_OCR=NOT_RUN)")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
