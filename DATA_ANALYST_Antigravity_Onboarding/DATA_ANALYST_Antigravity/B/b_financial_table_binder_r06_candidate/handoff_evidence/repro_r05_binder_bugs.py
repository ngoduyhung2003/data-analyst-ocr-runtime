#!/usr/bin/env python3
"""Empirical reproduction of coordinate_binder.py limitations on exact R05 source (f143dbfd).
Uses SYNTHETIC_TOKEN_FIXTURE only (NOT real OCR from CEO PDF).
"""
import hashlib
import json
import pathlib
import sys

R05_DEPLOY = pathlib.Path(r"d:\AI-SYSTEM\DATA_ANALYST_Antigravity_Onboarding\DATA_ANALYST_Antigravity\B\ocr_runtime_r05_ci_repo\deploy")
BINDER_PATH = R05_DEPLOY / "coordinate_binder.py"
print("R05_BINDER_SHA256:", hashlib.sha256(BINDER_PATH.read_bytes()).hexdigest())

sys.path.insert(0, str(R05_DEPLOY))
import coordinate_binder as r05


def mk_words(specs):
    """specs: list of (text, x, y, w, h, conf)"""
    return [
        {"id": i + 1, "text": t, "x": x, "y": y, "w": w, "h": h, "conf": float(c)}
        for i, (t, x, y, w, h, c) in enumerate(specs)
    ]


def standard_row(y=300):
    return [
        ("TỔNG", 100, y, 70, 24, 92),
        ("CỘNG", 180, y, 70, 24, 92),
        ("TÀI", 260, y, 45, 24, 92),
        ("SẢN", 315, y, 50, 24, 92),
        ("270", 600, y, 45, 24, 95),
        ("1.500.000.000", 850, y, 160, 24, 94),
        ("1.200.000.000", 1100, y, 160, 24, 94),
    ]


cases = {}

# 0. Control: exact rigid layout R05 expects
cases["CTRL_R05_RIGID_ANNUAL_2LINE_MASO_THUYETMINH"] = mk_words([
    ("Mã", 600, 170, 38, 24, 95),
    ("số", 602, 200, 34, 24, 95),
    ("Thuyết", 700, 170, 75, 24, 94),
    ("minh", 710, 200, 55, 24, 94),
    ("Số", 860, 200, 30, 24, 95),
    ("cuối", 898, 200, 48, 24, 95),
    ("năm", 954, 200, 48, 24, 95),
    ("Số", 1110, 200, 30, 24, 95),
    ("đầu", 1148, 200, 44, 24, 95),
    ("năm", 1200, 200, 48, 24, 95),
] + standard_row())

# H1: "Số cuối quý" instead of "Số cuối năm"
cases["H1_QUARTERLY_SO_CUOI_QUY"] = mk_words([
    ("Mã", 600, 170, 38, 24, 95),
    ("số", 602, 200, 34, 24, 95),
    ("Thuyết", 700, 170, 75, 24, 94),
    ("minh", 710, 200, 55, 24, 94),
    ("Số", 860, 200, 30, 24, 95),
    ("cuối", 898, 200, 48, 24, 95),
    ("quý", 954, 200, 48, 24, 95),
    ("Số", 1110, 200, 30, 24, 95),
    ("đầu", 1148, 200, 44, 24, 95),
    ("năm", 1200, 200, 48, 24, 95),
] + standard_row())

# H2: "Mã số" on single line (same row as Số cuối năm)
cases["H2_SINGLE_LINE_MA_SO"] = mk_words([
    ("Mã", 585, 200, 38, 24, 95),
    ("số", 628, 200, 34, 24, 95),
    ("Thuyết", 700, 170, 75, 24, 94),
    ("minh", 710, 200, 55, 24, 94),
    ("Số", 860, 200, 30, 24, 95),
    ("cuối", 898, 200, 48, 24, 95),
    ("năm", 954, 200, 48, 24, 95),
    ("Số", 1110, 200, 30, 24, 95),
    ("đầu", 1148, 200, 44, 24, 95),
    ("năm", 1200, 200, 48, 24, 95),
] + standard_row())

# H3: "Thuyết minh" abbreviated as "TM"
cases["H3_ABBREVIATED_TM"] = mk_words([
    ("Mã", 600, 170, 38, 24, 95),
    ("số", 602, 200, 34, 24, 95),
    ("TM", 720, 200, 42, 24, 95),
    ("Số", 860, 200, 30, 24, 95),
    ("cuối", 898, 200, 48, 24, 95),
    ("năm", 954, 200, 48, 24, 95),
    ("Số", 1110, 200, 30, 24, 95),
    ("đầu", 1148, 200, 44, 24, 95),
    ("năm", 1200, 200, 48, 24, 95),
] + standard_row())

# H4: Page 2 continuation without repeated header
cases["H4_CONTINUATION_PAGE_NO_HEADER"] = mk_words(standard_row(y=120))

# H5: Rotated 90 deg clockwise table (1600x2200 -> rotated coordinates: x' = H - y - h, y' = x, w' = h, h' = w)
H_PAGE = 2200
rot_specs = []
for t, x, y, w, h, c in [
    ("Mã", 600, 170, 38, 24, 95),
    ("số", 602, 200, 34, 24, 95),
    ("Thuyết", 700, 170, 75, 24, 94),
    ("minh", 710, 200, 55, 24, 94),
    ("Số", 860, 200, 30, 24, 95),
    ("cuối", 898, 200, 48, 24, 95),
    ("năm", 954, 200, 48, 24, 95),
    ("Số", 1110, 200, 30, 24, 95),
    ("đầu", 1148, 200, 44, 24, 95),
    ("năm", 1200, 200, 48, 24, 95),
] + standard_row():
    rot_specs.append((t, H_PAGE - y - h, x, h, w, c))
cases["H5_ROTATED_90_TABLE"] = mk_words(rot_specs)

# H6: KQKD multi-tier header (Quý IV / Lũy kế x Năm nay / Năm trước)
cases["H6_KQKD_MULTITIER_QUY_LUYKE"] = mk_words([
    ("Mã", 585, 200, 38, 24, 95),
    ("số", 628, 200, 34, 24, 95),
    ("TM", 700, 200, 42, 24, 95),
    ("Quý", 860, 165, 45, 24, 95),
    ("IV", 912, 165, 28, 24, 95),
    ("Năm", 800, 200, 48, 24, 95),
    ("nay", 854, 200, 42, 24, 95),
    ("Năm", 940, 200, 48, 24, 95),
    ("trước", 994, 200, 58, 24, 95),
    ("Lũy", 1180, 165, 44, 24, 95),
    ("kế", 1230, 165, 30, 24, 95),
    ("Năm", 1100, 200, 48, 24, 95),
    ("nay", 1154, 200, 42, 24, 95),
    ("Năm", 1240, 200, 48, 24, 95),
    ("trước", 1294, 200, 58, 24, 95),
    ("Doanh", 100, 300, 70, 24, 93),
    ("thu", 178, 300, 40, 24, 93),
    ("thuần", 226, 300, 62, 24, 93),
    ("10", 600, 300, 32, 24, 95),
    ("500.000.000", 805, 300, 120, 24, 94),
    ("450.000.000", 945, 300, 120, 24, 94),
    ("2.100.000.000", 1105, 300, 130, 24, 94),
    ("1.900.000.000", 1245, 300, 130, 24, 94),
])

summary = {}
for name, words in cases.items():
    res = r05.bind(words)
    summary[name] = {
        "status": res.get("status"),
        "reason": res.get("reason"),
        "row_count": len(res.get("rows", [])),
    }
    print(f"{name}: status={res.get('status')} reason={res.get('reason')} rows={len(res.get('rows', []))}")

out_p = pathlib.Path(r"C:\Users\Asus-FPT\.gemini\antigravity\brain\4fa9c3f1-49c1-4443-ba0e-dcfefa9f7f8f\scratch\r05_repro_results.json")
out_p.write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
