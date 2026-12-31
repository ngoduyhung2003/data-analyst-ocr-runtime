"""Offline Vietnamese Financial Table Binder (R06) — candidate extraction only.

TSV coordinates at native rendered DPI (with optional rotation normalization).
No hardcoded company, page index, fixed column x, or expected financial answer.
No accounting-identity digit repair; all results remain PENDING or NEEDS_REVIEW
(never VERIFIED).
"""
from __future__ import annotations

import csv
import calendar
import datetime as _dt
import json
import re
import sys
import unicodedata
from pathlib import Path
from statistics import median
from typing import Any

BINDER_SCHEMA_VERSION = "b-financial-table-binder-r06-da03-r01-v1"

# Strict integer token parser: plain digits, Vietnamese dot thousands, or comma thousands,
# optionally signed with leading '-' or accounting parentheses '(...)'.
# Rejects mixed separators, decimals, malformed grouping, stray letters, or bare dashes.
_NUM_DOT = r"(?:[0-9]{1,3}(?:\.[0-9]{3})+)"
_NUM_COMMA = r"(?:[0-9]{1,3}(?:,[0-9]{3})+)"
_NUM_PLAIN = r"(?:[0-9]+)"
_NUM_BODY = rf"(?:{_NUM_DOT}|{_NUM_COMMA}|{_NUM_PLAIN})"
_NUM_RE = re.compile(rf"^(?:-{_NUM_BODY}|\({_NUM_BODY}\)|{_NUM_BODY})$")

_DATE_RE = re.compile(r"^(\d{1,2})[./-](\d{1,2})[./-](\d{4})$")
_ROW_CODE_RE = re.compile(r"^[0-9]{2,3}[a-z]?$")

# Canonical leaf-column phrase specs (folded, stripped of punctuation).
# Ordered longest-first so multi-word phrases match before shorter sub-phrases.
_LEAF_PHRASES: list[tuple[str, str, list[str]]] = [
    # Balance Sheet / Point-in-time (CLOSE / OPEN)
    ("CLOSE", "BALANCE_SHEET", ["so", "cuoi", "nam"]),
    ("CLOSE", "BALANCE_SHEET", ["so", "cuoi", "ky"]),
    ("CLOSE", "BALANCE_SHEET", ["so", "cuoi", "quy"]),
    ("CLOSE", "BALANCE_SHEET", ["cuoi", "nam"]),
    ("CLOSE", "BALANCE_SHEET", ["cuoi", "ky"]),
    ("CLOSE", "BALANCE_SHEET", ["cuoi", "quy"]),
    ("OPEN", "BALANCE_SHEET", ["so", "dau", "nam"]),
    ("OPEN", "BALANCE_SHEET", ["so", "dau", "ky"]),
    ("OPEN", "BALANCE_SHEET", ["so", "dau", "quy"]),
    ("OPEN", "BALANCE_SHEET", ["dau", "nam"]),
    ("OPEN", "BALANCE_SHEET", ["dau", "ky"]),
    ("OPEN", "BALANCE_SHEET", ["dau", "quy"]),
    # Flow statements (KQKD / LCTT): Annual, Quarterly, Semi-annual
    ("CURRENT", "FLOW", ["6", "thang", "dau", "nam", "nay"]),
    ("PRIOR", "FLOW", ["6", "thang", "dau", "nam", "truoc"]),
    ("CURRENT", "FLOW", ["6", "thang", "nam", "nay"]),
    ("PRIOR", "FLOW", ["6", "thang", "nam", "truoc"]),
    ("CURRENT", "FLOW", ["nam", "nay"]),
    ("PRIOR", "FLOW", ["nam", "truoc"]),
    ("CURRENT", "FLOW", ["ky", "nay"]),
    ("PRIOR", "FLOW", ["ky", "truoc"]),
    ("CURRENT", "FLOW", ["quy", "nay"]),
    ("PRIOR", "FLOW", ["quy", "truoc"]),
]

# Six required VAS TT200 financial indicators (generalized: statement + code + label check).
SIX_INDICATOR_SPECS: list[dict[str, Any]] = [
    {
        "indicator_key": "TOTAL_ASSETS",
        "indicator_name_vi": "Tổng tài sản",
        "statement_type": "BALANCE_SHEET",
        "codes": {"270", "280"},
        "label_required_all": ("tong", "tai san"),
        "preferred_roles": ("CLOSE",),
    },
    {
        "indicator_key": "TOTAL_LIABILITIES",
        "indicator_name_vi": "Nợ phải trả",
        "statement_type": "BALANCE_SHEET",
        "codes": {"300"},
        "label_required_all": ("no phai tra",),
        "preferred_roles": ("CLOSE",),
    },
    {
        "indicator_key": "TOTAL_EQUITY",
        "indicator_name_vi": "Vốn chủ sở hữu",
        "statement_type": "BALANCE_SHEET",
        "codes": {"400"},
        "label_required_all": ("von chu so huu",),
        "preferred_roles": ("CLOSE",),
    },
    {
        "indicator_key": "NET_REVENUE",
        "indicator_name_vi": "Doanh thu thuần",
        "statement_type": "INCOME_STATEMENT",
        "codes": {"10", "010"},
        "label_required_all": ("doanh thu thuan",),
        "preferred_roles": ("YTD_CURRENT", "SEMI_ANNUAL_CURRENT", "CURRENT", "QUARTER_CURRENT"),
    },
    {
        "indicator_key": "NET_PROFIT_AFTER_TAX",
        "indicator_name_vi": "Lợi nhuận sau thuế",
        "statement_type": "INCOME_STATEMENT",
        "codes": {"60", "060"},
        "label_required_all": ("loi nhuan sau thue",),
        "preferred_roles": ("YTD_CURRENT", "SEMI_ANNUAL_CURRENT", "CURRENT", "QUARTER_CURRENT"),
    },
    {
        "indicator_key": "OPERATING_CASH_FLOW",
        "indicator_name_vi": "Lưu chuyển tiền thuần từ hoạt động kinh doanh",
        "statement_type": "CASH_FLOW",
        "codes": {"20", "020"},
        "label_required_all": ("luu chuyen tien thuan", "kinh doanh"),
        "preferred_roles": ("YTD_CURRENT", "SEMI_ANNUAL_CURRENT", "CURRENT", "QUARTER_CURRENT"),
    },
]


def fold(s: str) -> str:
    return "".join(
        c for c in unicodedata.normalize("NFD", s.lower().replace("đ", "d"))
        if not unicodedata.combining(c)
    )


def _clean_tok(s: str) -> str:
    return fold(s).strip(".,:;()[]{}")


def load(path: str | Path) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    with open(path, encoding="utf-8") as f:
        for i, r in enumerate(csv.DictReader(f, delimiter="\t"), 2):
            if r["level"] != "5" or not r["text"].strip():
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


def cx(t: dict[str, Any]) -> float:
    return t["x"] + t["w"] / 2


def cy(t: dict[str, Any]) -> float:
    return t["y"] + t["h"] / 2


def overlap(a: dict[str, Any], b: dict[str, Any]) -> float:
    mh = min(a["h"], b["h"])
    if mh <= 0:
        return 0.0
    return max(0.0, min(a["y"] + a["h"], b["y"] + b["h"]) - max(a["y"], b["y"])) / mh


def normalize_coordinates(
    words: list[dict[str, Any]],
    rotation: int = 0,
    page_size: tuple[int, int] | list[int] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Normalize word bounding boxes from a rotated page back to upright reading order.

    `rotation` is clockwise degrees (0, 90, 180, 270) that the input coordinates are rotated
    relative to upright reading order. Requires `page_size=(width, height)` when rotation != 0.
    Preserves `raw_bbox` and `norm_bbox` on every word.
    """
    if rotation not in (0, 90, 180, 270):
        raise ValueError("UNSUPPORTED_ROTATION")
    if rotation != 0:
        if (
            not isinstance(page_size, (tuple, list))
            or len(page_size) != 2
            or not all(isinstance(v, (int, float)) and v > 0 for v in page_size)
        ):
            raise ValueError("ROTATION_PAGE_SIZE_REQUIRED")
        img_w, img_h = float(page_size[0]), float(page_size[1])
        norm_size = [int(img_h), int(img_w)] if rotation in (90, 270) else [int(img_w), int(img_h)]
    else:
        img_w = float(page_size[0]) if page_size and len(page_size) == 2 else 0.0
        img_h = float(page_size[1]) if page_size and len(page_size) == 2 else 0.0
        norm_size = [int(img_w), int(img_h)] if img_w > 0 and img_h > 0 else None

    out: list[dict[str, Any]] = []
    for w in words:
        rx, ry, rw, rh = w["x"], w["y"], w["w"], w["h"]
        if rotation == 0:
            nx, ny, nw, nh = rx, ry, rw, rh
        elif rotation == 90:
            nx, ny, nw, nh = ry, int(round(img_w - rx - rw)), rh, rw
        elif rotation == 180:
            nx, ny, nw, nh = int(round(img_w - rx - rw)), int(round(img_h - ry - rh)), rw, rh
        else:  # 270
            nx, ny, nw, nh = int(round(img_h - ry - rh)), rx, rh, rw
        if nw < 0 or nh < 0 or nx < -2 or ny < -2:
            raise ValueError("ROTATION_BOUNDS_INVALID")
        item = dict(w)
        item["raw_bbox"] = [rx, ry, rw, rh]
        item["x"], item["y"], item["w"], item["h"] = nx, ny, nw, nh
        item["norm_bbox"] = [nx, ny, nw, nh]
        out.append(item)
    meta = {
        "input_rotation_deg": rotation,
        "input_page_size": list(page_size) if page_size else None,
        "normalized_page_size": norm_size,
    }
    return out, meta


def _group_lines(words: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    if not words:
        return []
    ordered = sorted(words, key=lambda t: (cy(t), t["x"]))
    lines: list[list[dict[str, Any]]] = []
    for tok in ordered:
        placed = False
        for line in reversed(lines):
            ref = line[0]
            if overlap(ref, tok) >= 0.45 or abs(cy(ref) - cy(tok)) <= 0.45 * min(ref["h"], tok["h"]):
                line.append(tok)
                placed = True
                break
        if not placed:
            lines.append([tok])
    for line in lines:
        line.sort(key=lambda t: t["x"])
    lines.sort(key=lambda ln: min(t["y"] for t in ln))
    return lines


def extract_page_metadata(words: list[dict[str, Any]], page: int | None = None) -> dict[str, Any]:
    """Extract statement type, reporting scope, currency unit, and period cues from page text."""
    lines = _group_lines(words)

    stmt_hits: list[dict[str, Any]] = []
    scope_hits: list[dict[str, Any]] = []
    unit_hits: list[dict[str, Any]] = []
    period_hits: list[dict[str, Any]] = []

    for ln in lines:
        raw_line = " ".join(t["text"] for t in ln)
        fld = re.sub(r"\s+", " ", fold(raw_line)).strip()
        line_y = min(t["y"] for t in ln)
        tok_ids = [t["id"] for t in ln]

        # Statement type detection
        if "bang can doi ke toan" in fld or "bao cao tinh hinh tai chinh" in fld:
            stmt_hits.append({"value": "BALANCE_SHEET", "text": raw_line, "line_y": line_y, "page": page, "token_ids": tok_ids})
        if "ket qua hoat dong kinh doanh" in fld:
            stmt_hits.append({"value": "INCOME_STATEMENT", "text": raw_line, "line_y": line_y, "page": page, "token_ids": tok_ids})
        if "luu chuyen tien te" in fld:
            stmt_hits.append({"value": "CASH_FLOW", "text": raw_line, "line_y": line_y, "page": page, "token_ids": tok_ids})

        # Reporting scope detection (only on report/statement title lines, never on body rows like "LNST của công ty mẹ")
        is_title_like = any(
            k in fld
            for k in (
                "bao cao", "bang can doi", "ket qua hoat dong", "luu chuyen tien te",
                "tinh hinh tai chinh", "bao cao tai chinh",
            )
        ) and not any(b in fld for b in ("loi nhuan", "co dong", "thu nhap", "chi phi"))
        if is_title_like:
            has_cons = "hop nhat" in fld
            has_sep = bool(re.search(r"\b(rieng le|rieng|cong ty me)\b", fld))
            if has_cons:
                scope_hits.append({"value": "CONSOLIDATED", "text": raw_line, "line_y": line_y, "page": page, "token_ids": tok_ids})
            if has_sep:
                scope_hits.append({"value": "SEPARATE", "text": raw_line, "line_y": line_y, "page": page, "token_ids": tok_ids})

        # Currency unit detection (explicit unit declaration line required)
        if re.search(r"\b(don vi tinh|dvt|don vi)\b", fld):
            unit_rec = None
            if re.search(r"\b(usd|eur|gbp|jpy|sgd)\b", fld):
                unit_rec = ("NON_VND", None, raw_line)
            elif re.search(r"\bty\s*(dong|vnd)\b", fld):
                unit_rec = ("BILLION_VND", 1_000_000_000, raw_line)
            elif re.search(r"\btrieu\s*(dong|vnd)\b", fld):
                unit_rec = ("MILLION_VND", 1_000_000, raw_line)
            elif re.search(r"\b(nghin|ngan)\s*(dong|vnd)\b", fld):
                unit_rec = ("THOUSAND_VND", 1_000, raw_line)
            elif re.search(r"\b(dong viet nam|vnd|dong)\b", fld):
                unit_rec = ("VND", 1, raw_line)
            if unit_rec:
                unit_hits.append(
                    {
                        "unit_code": unit_rec[0],
                        "unit_multiplier": unit_rec[1],
                        "text": unit_rec[2],
                        "line_y": line_y,
                        "page": page,
                        "token_ids": tok_ids,
                    }
                )

        # Period cue detection
        if re.search(r"\b(ban nien|6 thang dau nam|sau thang dau nam)\b", fld):
            period_hits.append({"period_type": "SEMI_ANNUAL", "text": raw_line, "line_y": line_y, "page": page})
        elif re.search(r"\bquy\s*(i|ii|iii|iv|1|2|3|4)\b", fld):
            period_hits.append({"period_type": "QUARTERLY", "text": raw_line, "line_y": line_y, "page": page})
        elif re.search(r"\b(nam tai chinh|ket thuc ngay 31[./-]12|tai ngay 31[./-]12|bctc nam|bao cao tai chinh nam)\b", fld):
            period_hits.append({"period_type": "ANNUAL", "text": raw_line, "line_y": line_y, "page": page})

    # Resolve statement type fail-closed
    stmt_vals = sorted({h["value"] for h in stmt_hits})
    if len(stmt_vals) == 1:
        stmt_type, stmt_status = stmt_vals[0], "DECLARED"
    elif len(stmt_vals) > 1:
        stmt_type, stmt_status = None, "CONFLICTING_STATEMENT_TYPE"
    else:
        stmt_type, stmt_status = None, "MISSING_STATEMENT_TYPE"

    # Resolve scope fail-closed
    scope_vals = sorted({h["value"] for h in scope_hits})
    if len(scope_vals) == 1:
        scope_val, scope_status, scope_reason = scope_vals[0], "DECLARED", None
    elif len(scope_vals) > 1:
        scope_val, scope_status, scope_reason = None, "NEEDS_REVIEW", "CONFLICTING_SCOPE"
    else:
        scope_val, scope_status, scope_reason = None, "NEEDS_REVIEW", "MISSING_SCOPE"

    # Resolve unit fail-closed
    unit_codes = sorted({h["unit_code"] for h in unit_hits})
    if len(unit_codes) == 1 and unit_codes[0] != "NON_VND":
        u0 = unit_hits[0]
        unit_val = {
            "status": "DECLARED",
            "reason": None,
            "unit_code": u0["unit_code"],
            "unit_multiplier": u0["unit_multiplier"],
            "unit_raw": u0["text"],
            "evidence": unit_hits,
        }
    elif len(unit_codes) == 1 and unit_codes[0] == "NON_VND":
        unit_val = {
            "status": "NEEDS_REVIEW",
            "reason": "NON_VND_UNIT",
            "unit_code": "NON_VND",
            "unit_multiplier": None,
            "unit_raw": unit_hits[0]["text"],
            "evidence": unit_hits,
        }
    elif len(unit_codes) > 1:
        unit_val = {
            "status": "NEEDS_REVIEW",
            "reason": "CONFLICTING_UNIT",
            "unit_code": None,
            "unit_multiplier": None,
            "unit_raw": None,
            "evidence": unit_hits,
        }
    else:
        unit_val = {
            "status": "NEEDS_REVIEW",
            "reason": "MISSING_UNIT",
            "unit_code": None,
            "unit_multiplier": None,
            "unit_raw": None,
            "evidence": [],
        }

    # Resolve period cue
    p_types = sorted({h["period_type"] for h in period_hits})
    if "QUARTERLY" in p_types:
        period_type = "QUARTERLY"
    elif "SEMI_ANNUAL" in p_types:
        period_type = "SEMI_ANNUAL"
    elif "ANNUAL" in p_types:
        period_type = "ANNUAL"
    else:
        period_type = None

    return {
        "statement_type": stmt_type,
        "statement_status": stmt_status,
        "statement_evidence": stmt_hits,
        "scope": scope_val,
        "scope_status": scope_status,
        "scope_reason": scope_reason,
        "scope_evidence": scope_hits,
        "unit": unit_val,
        "report_period_type": period_type,
        "report_period_evidence": period_hits,
    }


def _parse_date_token(tok_text: str) -> _dt.date | None:
    m = _DATE_RE.fullmatch(tok_text.strip(".,:;()"))
    if not m:
        return None
    d, mo, y = map(int, m.groups())
    try:
        return _dt.date(y, mo, d)
    except ValueError:
        return None


# Observed form/header profiles, not a legal-form registry.
# Only these explicit pairs are supported by this scoped patch.
_ASSET_PROFILES = {("b01-dn", "200/2014/tt-btc"): "270",
                   ("b01a-dn", "99/2025/tt-btc"): "280"}
_DATE_TEXT = r"(\d{1,2})\s*(?:thang|[./-])\s*(\d{1,2})\s*(?:nam|[./-])\s*(\d{4})"


def _strict_date(groups):
    try:
        d, m, y = map(int, groups)
        return _dt.date(y, m, d).isoformat()
    except (ValueError, TypeError):
        return None


def _context_evidence(words, page, limit, min_conf):
    forms, regimes, points, ranges, quarters, evidence, bad = set(), set(), set(), set(), set(), [], set()
    for ln in _group_lines([t for t in words if t["y"] + t["h"] <= limit]):
        raw = " ".join(t["text"] for t in ln)
        f = re.sub(r"\s+", " ", fold(raw)).strip()
        hits = []
        if re.match(r"^mau so\b", f):
            m = re.match(r"^mau so\s*:?\s*(b\s*0?1a?\s*-\s*dn)\s*$", f)
            forms.add(re.sub(r"\s+", "", m[1]) if m else "UNSUPPORTED")
            hits.append("FORM")
        if re.search(r"\bthong tu\b", f) and re.search(r"\btt\s*-\s*btc\b", f):
            ms = re.findall(r"\b(\d+\s*/\s*\d{4}\s*/\s*tt\s*-\s*btc)\b", f)
            regimes.update(re.sub(r"\s+", "", m) for m in ms)
            hits.append("REGIME")
        if re.match(r"^tai ngay\b", f):
            m = re.fullmatch(r"tai ngay\s+" + _DATE_TEXT, f)
            points.add(_strict_date(m.groups()) if m else None)
            hits.append("POINT")
        if re.match(r"^(ky ke toan\s+)?tu ngay\b", f):
            m = re.fullmatch(r"(?:ky ke toan\s+)?tu ngay\s+" + _DATE_TEXT + r"\s+den ngay\s+" + _DATE_TEXT, f)
            ranges.add((_strict_date(m.groups()[:3]), _strict_date(m.groups()[3:])) if m else (None, None))
            hits.append("RANGE")
        m = re.fullmatch(r"quy\s*(i|ii|iii|iv|[1-4])\s+nam\s+(\d{4})", f)
        if m:
            q = {"i":1,"ii":2,"iii":3,"iv":4}.get(m[1], int(m[1]) if m[1].isdigit() else 0)
            quarters.add((q, int(m[2])))
            hits.append("QUARTER")
        if hits:
            evidence.append({"kinds": hits, "page": page, "text": raw,
                             "token_ids": [t["id"] for t in ln],
                             "min_conf": min(t["conf"] for t in ln)})
            if min(t["conf"] for t in ln) < min_conf:
                bad.update(hits)
    form = next(iter(forms)) if len(forms) == 1 else None
    regime = next(iter(regimes)) if len(regimes) == 1 else None
    profile = {"form": form, "regime": regime, "asset_code": _ASSET_PROFILES.get((form, regime)),
               "status": "MISSING" if not forms and not regimes else "UNRESOLVED",
               "evidence": [e for e in evidence if set(e["kinds"]) & {"FORM","REGIME"}]}
    if profile["asset_code"] and not bad & {"FORM","REGIME"}:
        profile["status"] = "DECLARED"
    point = next(iter(points)) if len(points) == 1 else None
    span = next(iter(ranges)) if len(ranges) == 1 else (None, None)
    quarter = next(iter(quarters)) if len(quarters) == 1 else None
    period = {"point": point, "start": span[0], "end": span[1], "quarter": quarter,
              "status": "MISSING" if not (points or ranges or quarters) else "DECLARED",
              "evidence": [e for e in evidence if set(e["kinds"]) & {"POINT","RANGE","QUARTER"}]}
    if (len(points)>1 or len(ranges)>1 or len(quarters)>1 or None in points
        or (ranges and (not all(span) or span[0]>span[1]))
        or points and ranges and point != span[1] or bad & {"POINT","RANGE","QUARTER"}):
        period["status"] = "UNRESOLVED"
    # A quarter declaration can corroborate its year, not silently supply fiscal-year start.
    if quarter and any(d and int(d[:4]) != quarter[1] for d in (point,span[1])):
        period["status"] = "UNRESOLVED"
    return profile, period


def _merge_continuation_context(cur, prior, fields):
    if not prior or prior.get("status") == "MISSING":
        return cur
    if prior.get("status") == "UNRESOLVED":
        return {**cur, "status": "UNRESOLVED", "evidence": prior["evidence"] + cur["evidence"]}
    if cur.get("status") == "MISSING":
        return prior
    if cur.get("status") != "DECLARED" or any(cur.get(k) != prior.get(k) for k in fields):
        return {**cur, "status": "UNRESOLVED", "evidence": prior["evidence"] + cur["evidence"]}
    return cur


def _resolve_indicator_period(role, cell, ec):
    p = ec.get("source_period") or {}
    result = {"period_date": None, "period_start": None, "period_basis": None,
              "period_evidence": p.get("evidence", [])}
    if p.get("status") == "UNRESOLVED":
        return result, "PERIOD_SOURCE_UNRESOLVED"
    point, start, end = p.get("point"), p.get("start"), p.get("end")
    headers = cell.get("period_header_tokens") or []
    parents = cell.get("period_parent_tokens") or []
    if role and (not headers or any(t.get("conf",0)<cell.get("min_conf",70) for t in headers+parents)):
        return result, "PERIOD_HEADER_EVIDENCE_INSUFFICIENT"
    if role:
        result["period_evidence"] = result["period_evidence"] + [
            {"kind":"BOUND_COLUMN","page":cell.get("period_header_page"),"tokens":headers,"parent_tokens":parents}
        ]
    if role == "CLOSE":
        date = cell.get("period_date")
        if date:
            try:
                if _dt.date.fromisoformat(date).isoformat() != date:
                    return result, "PERIOD_DATE_INVALID"
            except (ValueError, TypeError):
                return result, "PERIOD_DATE_INVALID"
            if (point and date != point) or (end and date != end):
                return result, "PERIOD_DATE_CONFLICT"
            result["period_evidence"] = result["period_evidence"] + [{"kind":"COLUMN_DATE","page":cell.get("period_header_page"),"tokens":cell["period_header_tokens"]}]
        date = date or point or end
        if not date:
            return result, "PERIOD_DATE_MISSING"
        if p.get("quarter") and int(date[:4]) != p["quarter"][1]:
            return result, "PERIOD_DATE_CONFLICT"
        return {**result,"period_date":date,"period_basis":"POINT_IN_TIME"}, None
    if not start or not end:
        return result, "PERIOD_RANGE_MISSING"
    if cell.get("period_date") and cell["period_date"] != end:
        return result, "PERIOD_DATE_CONFLICT"
    if role not in ("CURRENT","YTD_CURRENT","QUARTER_CURRENT","SEMI_ANNUAL_CURRENT"):
        return result, "PERIOD_ROLE_UNSUPPORTED"
    d0,d1 = _dt.date.fromisoformat(start),_dt.date.fromisoformat(end)
    months = (d1.year-d0.year)*12+d1.month-d0.month+1
    if role in ("QUARTER_CURRENT","SEMI_ANNUAL_CURRENT"):
        expect = 3 if role == "QUARTER_CURRENT" else 6
        if months != expect or d0.day != 1 or d1.day != calendar.monthrange(d1.year,d1.month)[1]:
            return result, "PERIOD_RANGE_ROLE_CONFLICT"
    # YTD requires explicit source range + existing parent header, not just a quarter title.
    if role == "YTD_CURRENT" and (cell.get("parent_tier") != "YTD" or months>12
                                  or not parents
                                  or not re.search(r"\bluy ke tu dau nam\b", fold(cell.get("period_parent_label") or ""))):
        return result, "PERIOD_RANGE_ROLE_CONFLICT"
    return {**result,"period_date":end,"period_start":start,
            "period_basis":{"CURRENT":"SOURCE_RANGE","YTD_CURRENT":"YTD","QUARTER_CURRENT":"QUARTER",
                            "SEMI_ANNUAL_CURRENT":"SEMI_ANNUAL"}[role]}, None


def _exact_target_label(row, key):
    lbl = re.sub(r"\s+", " ", fold(row.get("label",""))).strip()
    # Permit only the exact observed total label and its matching simple identity suffix.
    if key == "TOTAL_ASSETS":
        return bool(re.fullmatch(r"tong (?:cong )?tai san(?:\s*\(\s*" + re.escape(row["code"]) + r"\s*=\s*100\s*\+\s*200\s*\))?", lbl))
    if key == "OPERATING_CASH_FLOW":
        lbl = re.sub(r"^(?:[ivx]+\.|[0-9]+[.)])\s*", "", lbl)
        return lbl == "luu chuyen tien thuan tu hoat dong kinh doanh"
    return True


def _find_code_anchor(words: list[dict[str, Any]], header_y_ref: float, h_med: float, max_x: float) -> dict[str, Any] | None:
    """Locate 'Mã số' anchor either on 1 line or 2 stacked lines to the left of value columns."""
    band_top = header_y_ref - 3.5 * h_med
    band_bot = header_y_ref + 2.2 * h_med
    in_band = [t for t in words if band_top <= cy(t) <= band_bot and cx(t) < max_x]

    candidates: list[dict[str, Any]] = []

    # 1. Single merged token "maso"
    for t in in_band:
        if _clean_tok(t["text"]) in ("maso", "ma_so"):
            candidates.append(
                {
                    "layout": "SINGLE_LINE",
                    "tokens": [t],
                    "code": t,
                    "sub": t,
                    "x": t["x"],
                    "y": t["y"],
                    "w": t["w"],
                    "h": t["h"],
                }
            )

    # 2. Adjacent single-line "Mã" + "số"
    for a in in_band:
        if _clean_tok(a["text"]) != "ma":
            continue
        same_row = sorted(
            (t for t in in_band if t["id"] != a["id"] and overlap(a, t) >= 0.45 and t["x"] >= a["x"]),
            key=lambda t: t["x"],
        )
        for b in same_row:
            gap = b["x"] - (a["x"] + a["w"])
            if _clean_tok(b["text"]) == "so" and -0.2 * h_med <= gap <= 2.5 * h_med:
                x0 = min(a["x"], b["x"])
                y0 = min(a["y"], b["y"])
                x1 = max(a["x"] + a["w"], b["x"] + b["w"])
                y1 = max(a["y"] + a["h"], b["y"] + b["h"])
                candidates.append(
                    {
                        "layout": "SINGLE_LINE",
                        "tokens": [a, b],
                        "code": dict(id=a["id"], text=f"{a['text']} {b['text']}", x=x0, y=y0, w=x1 - x0, h=y1 - y0, conf=min(a["conf"], b["conf"])),
                        "sub": b,
                        "x": x0,
                        "y": y0,
                        "w": x1 - x0,
                        "h": y1 - y0,
                    }
                )
                break

    # 3. Two-line stacked "Mã" above "số"
    for a in in_band:
        if _clean_tok(a["text"]) != "ma":
            continue
        below = [
            t for t in in_band
            if t["id"] != a["id"]
            and _clean_tok(t["text"]) == "so"
            and 0 < cy(t) - cy(a) < 2.8 * h_med
            and abs(cx(t) - cx(a)) <= 1.8 * h_med
        ]
        if len(below) == 1:
            b = below[0]
            x0 = min(a["x"], b["x"])
            y0 = min(a["y"], b["y"])
            x1 = max(a["x"] + a["w"], b["x"] + b["w"])
            y1 = max(a["y"] + a["h"], b["y"] + b["h"])
            candidates.append(
                {
                    "layout": "MULTI_LINE",
                    "tokens": [a, b],
                    "code": a,
                    "sub": b,
                    "x": x0,
                    "y": y0,
                    "w": x1 - x0,
                    "h": y1 - y0,
                }
            )

    if len(candidates) != 1:
        return None
    return candidates[0]


def _find_note_anchor(
    words: list[dict[str, Any]],
    header_y_ref: float,
    h_med: float,
    code_right: float,
    first_col_left: float,
) -> dict[str, Any] | None:
    """Locate optional 'Thuyết minh' / 'TM' anchor strictly between Mã số and first amount column."""
    band_top = header_y_ref - 3.5 * h_med
    band_bot = header_y_ref + 2.2 * h_med
    between = [
        t for t in words
        if band_top <= cy(t) <= band_bot and code_right - 0.3 * h_med < cx(t) < first_col_left
    ]
    if not between:
        return None

    # Abbreviated TM / T.M / Th.minh
    abbr = [t for t in between if _clean_tok(t["text"]) in ("tm", "t.m", "th.minh", "thminh")]
    if len(abbr) == 1:
        t = abbr[0]
        return {"layout": "ABBREVIATED", "tokens": [t], "note": t, "x": t["x"], "y": t["y"], "w": t["w"], "h": t["h"]}

    # Full "Thuyết minh" (1-line or 2-line) or lone "minh" (backward compatible with R05)
    minh = [t for t in between if _clean_tok(t["text"]) == "minh"]
    if len(minh) == 1:
        m = minh[0]
        thuyet = [t for t in between if _clean_tok(t["text"]) == "thuyet" and abs(cx(t) - cx(m)) <= 3.0 * h_med]
        toks = thuyet + [m]
        x0 = min(t["x"] for t in toks)
        y0 = min(t["y"] for t in toks)
        x1 = max(t["x"] + t["w"] for t in toks)
        y1 = max(t["y"] + t["h"] for t in toks)
        layout = "SINGLE_LINE" if thuyet and overlap(thuyet[0], m) >= 0.45 else "MULTI_LINE"
        return {"layout": layout, "tokens": toks, "note": m, "x": x0, "y": y0, "w": x1 - x0, "h": y1 - y0}

    return None


def _detect_leaf_columns(words: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], str | None]:
    """Find leaf value-column headers (phrase-based or date-based) on the same header row."""
    lines = _group_lines(words)
    best_cols: list[dict[str, Any]] = []
    best_score = -1

    for ln in lines:
        used_ids: set[int] = set()
        cols: list[dict[str, Any]] = []
        n = len(ln)
        i = 0
        while i < n:
            matched = None
            for role, family, phrase in _LEAF_PHRASES:
                plen = len(phrase)
                if i + plen <= n:
                    seg = ln[i:i + plen]
                    if any(t["id"] in used_ids for t in seg):
                        continue
                    if [_clean_tok(t["text"]) for t in seg] == phrase:
                        # Ensure adjacent tokens in a phrase are reasonably close horizontally
                        h_ref = median(t["h"] for t in seg)
                        gaps_ok = all(
                            seg[k + 1]["x"] - (seg[k]["x"] + seg[k]["w"]) <= 2.2 * h_ref
                            for k in range(plen - 1)
                        )
                        if gaps_ok:
                            matched = (role, family, seg, " ".join(t["text"] for t in seg))
                            break
            if matched:
                role, family, seg, label = matched
                for t in seg:
                    used_ids.add(t["id"])
                cols.append(
                    {
                        "base_role": role,
                        "role": role,
                        "family": family,
                        "tokens": seg,
                        "label": label,
                        "x0": min(t["x"] for t in seg),
                        "x1": max(t["x"] + t["w"] for t in seg),
                        "y0": min(t["y"] for t in seg),
                        "y1": max(t["y"] + t["h"] for t in seg),
                        "period_date": None,
                    }
                )
                i += len(seg)
            else:
                # Check date header token (e.g., 31/12/2026 or 30/09/2026)
                dt = _parse_date_token(ln[i]["text"])
                if dt is not None:
                    t = ln[i]
                    used_ids.add(t["id"])
                    cols.append(
                        {
                            "base_role": "DATE",
                            "role": "DATE",
                            "family": "DATE",
                            "tokens": [t],
                            "label": t["text"],
                            "x0": t["x"],
                            "x1": t["x"] + t["w"],
                            "y0": t["y"],
                            "y1": t["y"] + t["h"],
                            "period_date": dt,
                        }
                    )
                i += 1

        if len(cols) >= 2:
            # A cumulative parent label contains "dau nam" / "cuoi quy" but
            # those substrings do not constitute balance-sheet leaf columns.
            if "luy ke" in fold(" ".join(t["text"] for t in ln)) and all(
                c["family"] == "BALANCE_SHEET" for c in cols
            ):
                continue
            # Prefer phrase columns over stray date lines, and larger clean column sets
            phrase_cnt = sum(1 for c in cols if c["family"] != "DATE")
            score = phrase_cnt * 10 + len(cols)
            if score > best_score:
                best_score = score
                best_cols = cols

    if len(best_cols) < 2:
        return [], "HEADER_UNRESOLVED"

    # Sort left to right
    best_cols.sort(key=lambda c: c["x0"])

    # If date-based columns (exact 2 distinct dates): later date = CLOSE, earlier = OPEN
    if all(c["family"] == "DATE" for c in best_cols):
        if len(best_cols) != 2:
            return [], "HEADER_AMBIGUOUS_DATE_COLUMNS"
        d0, d1 = best_cols[0]["period_date"], best_cols[1]["period_date"]
        if d0 == d1:
            return [], "HEADER_AMBIGUOUS_DUPLICATE_PERIOD"
        if d0 > d1:
            best_cols[0]["base_role"] = best_cols[0]["role"] = "CLOSE"
            best_cols[1]["base_role"] = best_cols[1]["role"] = "OPEN"
        else:
            best_cols[0]["base_role"] = best_cols[0]["role"] = "OPEN"
            best_cols[1]["base_role"] = best_cols[1]["role"] = "CLOSE"
        best_cols[0]["family"] = best_cols[1]["family"] = "BALANCE_SHEET"

    # Filter out mixed stray date tokens if phrase columns exist
    if any(c["family"] != "DATE" for c in best_cols):
        best_cols = [c for c in best_cols if c["family"] != "DATE"]
        if len(best_cols) < 2:
            return [], "HEADER_UNRESOLVED"

    # Reject mixed families (e.g., CLOSE + PRIOR)
    fams = {c["family"] for c in best_cols}
    if len(fams) != 1:
        return [], "HEADER_MIXED_COLUMN_FAMILIES"

    # Check multi-tier parent headers directly above leaf columns (for 4-column KQKD/LCTT or 2-column with explicit quarter/YTD)
    h_med = median(t["h"] for c in best_cols for t in c["tokens"])
    leaf_y_top = min(c["y0"] for c in best_cols)
    parent_band = [
        t for t in words
        if leaf_y_top - 4.0 * h_med <= cy(t) < leaf_y_top - 0.1 * h_med
        and t["x"] + t["w"] >= best_cols[0]["x0"] - 2.0 * h_med
    ]
    parent_lines = _group_lines(parent_band)

    def _find_parent_tier_groups() -> list[dict[str, Any]]:
        groups: list[dict[str, Any]] = []
        for pln in parent_lines:
            # Segment parent line by large horizontal gaps (> 3.0 * h_med) into distinct tier labels
            segs: list[list[dict[str, Any]]] = []
            for t in pln:
                if not segs or (t["x"] - (segs[-1][-1]["x"] + segs[-1][-1]["w"])) > 3.0 * h_med:
                    segs.append([t])
                else:
                    segs[-1].append(t)
            for seg in segs:
                raw_t = " ".join(t["text"] for t in seg)
                fld_t = fold(raw_t)
                tier = None
                if "luy ke" in fld_t:
                    tier = "YTD"
                elif re.search(r"\b(6 thang|sau thang|ban nien)\b", fld_t):
                    tier = "SEMI_ANNUAL"
                elif re.search(r"\bquy\s*(i|ii|iii|iv|1|2|3|4|nay)\b", fld_t) and "cuoi quy" not in fld_t:
                    tier = "QUARTER"
                if tier:
                    groups.append(
                        {
                            "tier": tier,
                            "label": raw_t,
                            "tokens": seg,
                            "x0": min(t["x"] for t in seg),
                            "x1": max(t["x"] + t["w"] for t in seg),
                            "cx": (min(t["x"] for t in seg) + max(t["x"] + t["w"] for t in seg)) / 2,
                        }
                    )
        return groups

    parent_groups = _find_parent_tier_groups()

    # Validate role uniqueness / pair structure
    if len(best_cols) == 2:
        roles = [c["base_role"] for c in best_cols]
        if set(roles) not in ({"CLOSE", "OPEN"}, {"CURRENT", "PRIOR"}):
            return [], "HEADER_AMBIGUOUS_DUPLICATE_PERIOD"
        # Attach optional single parent tier (e.g., "Quý IV" above "Năm nay / Năm trước")
        if len(parent_groups) == 1 and set(roles) == {"CURRENT", "PRIOR"}:
            pg = parent_groups[0]
            pair_left, pair_right = best_cols[0]["x0"], best_cols[1]["x1"]
            if pair_left - 2.0 * h_med <= pg["cx"] <= pair_right + 2.0 * h_med:
                for c in best_cols:
                    c["parent_tier"] = pg["tier"]
                    c["parent_label"] = pg["label"]
                    c["parent_tokens"] = pg["tokens"]
                    c["role"] = f"{pg['tier']}_{c['base_role']}"
                    c["label"] = f"{pg['label']} - {c['label']}"
    elif len(best_cols) == 4:
        # Must be 2 pairs of (CURRENT, PRIOR) with 2 DISTINCT parent tiers (e.g., QUARTER + YTD)
        p1_roles = {best_cols[0]["base_role"], best_cols[1]["base_role"]}
        p2_roles = {best_cols[2]["base_role"], best_cols[3]["base_role"]}
        if p1_roles != {"CURRENT", "PRIOR"} or p2_roles != {"CURRENT", "PRIOR"}:
            return [], "HEADER_AMBIGUOUS_PERIOD_TIERS"
        pair_spans = [
            (best_cols[0]["x0"], best_cols[1]["x1"], [best_cols[0], best_cols[1]]),
            (best_cols[2]["x0"], best_cols[3]["x1"], [best_cols[2], best_cols[3]]),
        ]
        assigned_tiers: list[str] = []
        for x_l, x_r, pair_cols in pair_spans:
            hits = [pg for pg in parent_groups if x_l - 2.0 * h_med <= pg["cx"] <= x_r + 2.0 * h_med]
            if len(hits) != 1:
                return [], "HEADER_AMBIGUOUS_PERIOD_TIERS"
            pg = hits[0]
            assigned_tiers.append(pg["tier"])
            for c in pair_cols:
                c["parent_tier"] = pg["tier"]
                c["parent_label"] = pg["label"]
                c["parent_tokens"] = pg["tokens"]
                c["role"] = f"{pg['tier']}_{c['base_role']}"
                c["label"] = f"{pg['label']} - {c['label']}"
        if len(set(assigned_tiers)) != 2:
            return [], "HEADER_AMBIGUOUS_DUPLICATE_PERIOD"
    else:
        return [], "HEADER_UNSUPPORTED_COLUMN_COUNT"

    return best_cols, None


def header(words: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Detect Vietnamese BCTC table header (single-tier or multi-tier, 1-line or 2-line Mã số, TM/full/absent Note)."""
    res, _ = _detect_header_with_reason(words)
    return res


def _detect_header_with_reason(words: list[dict[str, Any]]) -> tuple[dict[str, Any] | None, str | None]:
    cols, err = _detect_leaf_columns(words)
    if err or not cols:
        return None, err or "HEADER_UNRESOLVED"

    h_med = median(t["h"] for c in cols for t in c["tokens"])
    header_y_ref = median((c["y0"] + c["y1"]) / 2 for c in cols)
    first_col_left = cols[0]["x0"]

    code_anc = _find_code_anchor(words, header_y_ref, h_med, first_col_left)
    if code_anc is None:
        return None, "HEADER_CODE_ANCHOR_MISSING"

    code_right = code_anc["x"] + code_anc["w"]
    note_anc = _find_note_anchor(words, header_y_ref, h_med, code_right, first_col_left)

    # Compute column boundaries strictly from midpoints (no hardcoded pixel X)
    left_guard = (note_anc["x"] + note_anc["w"]) if note_anc is not None else code_right
    amount_left = (left_guard + first_col_left) / 2.0
    col_centers = [(c["x0"] + c["x1"]) / 2.0 for c in cols]
    avg_step = (col_centers[-1] - col_centers[0]) / max(1, len(cols) - 1)
    amount_right = cols[-1]["x1"] + max(1.5 * h_med, avg_step * 0.35)

    columns_meta: list[dict[str, Any]] = []
    for idx, c in enumerate(cols):
        c_left = amount_left if idx == 0 else (col_centers[idx - 1] + col_centers[idx]) / 2.0
        c_right = amount_right if idx == len(cols) - 1 else (col_centers[idx] + col_centers[idx + 1]) / 2.0
        columns_meta.append(
            {
                "role": c["role"],
                "base_role": c["base_role"],
                "family": c["family"],
                "label": c["label"],
                "parent_tier": c.get("parent_tier"),
                "parent_label": c.get("parent_label"),
                "parent_tokens": c.get("parent_tokens", []),
                "period_date": c["period_date"].isoformat() if c.get("period_date") else None,
                "left": c_left,
                "right": c_right,
                "center": col_centers[idx],
                "tokens": c["tokens"],
            }
        )

    header_bottom = max(
        [c["y1"] for c in cols]
        + [code_anc["y"] + code_anc["h"]]
        + ([note_anc["y"] + note_anc["h"]] if note_anc else [])
    )

    out: dict[str, Any] = {
        "code": code_anc["code"],
        "sub": code_anc["sub"],
        "code_layout": code_anc["layout"],
        "code_box": [code_anc["x"], code_anc["y"], code_anc["w"], code_anc["h"]],
        "note": note_anc["note"] if note_anc else None,
        "note_layout": note_anc["layout"] if note_anc else "ABSENT",
        "code_tol": max(h_med * 0.9, code_anc["w"] * 0.55),
        "amount_left": amount_left,
        "amount_right": amount_right,
        "header_bottom": header_bottom,
        "columns": columns_meta,
        "column_family": cols[0]["family"],
        "h_median": h_med,
    }
    # Preserve R05 backward-compatible keys when CLOSE & OPEN exist
    role_map = {cm["role"]: cm for cm in columns_meta}
    if "CLOSE" in role_map and "OPEN" in role_map:
        out["CLOSE"] = role_map["CLOSE"]["tokens"]
        out["OPEN"] = role_map["OPEN"]["tokens"]
        out["split"] = (role_map["CLOSE"]["center"] + role_map["OPEN"]["center"]) / 2.0
    return out, None


def parse(s: str) -> int | None:
    """Strict integer VND-style token parser; no repair, guessed zero, or separator substitution."""
    if not isinstance(s, str):
        return None
    s = s.strip()
    if not s or not _NUM_RE.fullmatch(s):
        return None
    neg = s.startswith("(") and s.endswith(")")
    body = s[1:-1] if neg else s
    cleaned = body.replace(".", "").replace(",", "")
    val = int(cleaned)
    return -val if neg else val


def _bind_rows_with_header(
    words: list[dict[str, Any]],
    h: dict[str, Any],
    min_conf: float,
    y_min: float,
) -> list[dict[str, Any]]:
    code_ref = h["code"]
    code_cx = cx(code_ref)
    code_tol = h["code_tol"]
    label_right_limit = h["code_box"][0] - code_tol * 0.25 if "code_box" in h else (code_ref["x"] - code_tol)

    codes = [
        t for t in words
        if t["y"] >= y_min
        and abs(cx(t) - code_cx) <= code_tol
        and _ROW_CODE_RE.fullmatch(t["text"])
    ]
    codes.sort(key=lambda t: t["y"])

    columns = h["columns"]
    out: list[dict[str, Any]] = []
    for code in codes:
        row = [
            t for t in words
            if overlap(code, t) >= 0.55 and abs(cy(t) - cy(code)) <= 0.6 * max(code["h"], t["h"])
        ]
        labels = sorted((t for t in row if t["x"] + t["w"] <= label_right_limit), key=lambda t: t["x"])
        r: dict[str, Any] = {
            "code": code["text"],
            "anchor": code,
            "label": " ".join(t["text"] for t in labels),
            "label_tokens": labels,
            "cells": {},
            "status": "NEEDS_REVIEW",
        }
        if code["text"] in {"270","280","20","020"}:
            # Nearby uncoded label-line fragments cannot be discarded as harmless.
            fragments = [t for t in words if t["x"] + t["w"] <= label_right_limit
                         and 0.6 * code["h"] < abs(cy(t)-cy(code)) <= 1.8 * code["h"]
                         and not any(overlap(a,t)>=0.55 for a in codes)
                         and re.search(r"[a-z]", fold(t["text"]))]
            if fragments:
                r["adjacent_label_tokens"] = fragments
        peers = [t for t in codes if t["id"] != code["id"] and overlap(t, code) >= 0.5]
        if peers or not labels or code["conf"] < min_conf:
            r["reason"] = "ROW_ANCHOR_AMBIGUOUS_OR_LOW_CONF"
            out.append(r)
            continue

        # Check for stray numeric tokens overlapping the gap between Mã số / Note and amount_left
        for col in columns:
            role, left, right = col["role"], col["left"], col["right"]
            ts = [t for t in row if t["x"] < right and t["x"] + t["w"] > left]
            if len(ts) != 1:
                r["cells"][role] = {
                    "status": "NEEDS_REVIEW",
                    "reason": "TOKEN_COUNT",
                    "tokens": ts,
                    "column_header": col["label"],
                }
                continue
            t = ts[0]
            v = parse(t["text"])
            other = [a for a in codes if a["id"] != code["id"] and overlap(t, a) >= 0.5]
            # Strict containment inside column region prevents column-shift misbinding
            if v is None or t["conf"] < min_conf or other or t["x"] < left or (t["x"] + t["w"]) > right:
                r["cells"][role] = {
                    "status": "NEEDS_REVIEW",
                    "reason": "TOKEN_AMBIGUOUS_OR_LOW_CONF",
                    "tokens": ts,
                    "column_header": col["label"],
                }
                continue
            r["cells"][role] = {
                "status": "PENDING",
                "raw": t["text"],
                "value": v,
                "token": t,
                "y_overlap": overlap(code, t),
                "column_header": col["label"],
                "period_date": col.get("period_date"),
                "period_header_tokens": col.get("tokens", []),
                "period_parent_tokens": col.get("parent_tokens", []),
                "period_parent_label": col.get("parent_label"),
                "period_header_page": h.get("source_page"),
                "min_conf": min_conf,
                "parent_tier": col.get("parent_tier"),
            }

        if all(r["cells"].get(col["role"], {}).get("status") == "PENDING" for col in columns):
            r["status"] = "PENDING"
        out.append(r)

    # No code may silently be accepted more than once on a page.
    for r in out:
        if sum(z["code"] == r["code"] for z in out) > 1:
            r["status"] = "NEEDS_REVIEW"
            r["reason"] = "DUPLICATE_CODE"
    return out


def bind(
    words: list[dict[str, Any]],
    min_conf: float = 70,
    *,
    rotation: int = 0,
    page_size: tuple[int, int] | list[int] | None = None,
    prior_context: dict[str, Any] | None = None,
    page_number: int | None = None,
) -> dict[str, Any]:
    """Bind a single page of OCR word tokens into structured financial row candidates.

    Backward-compatible with R05 `bind(words, min_conf=70)`.
    Never returns VERIFIED; all outputs remain PENDING or NEEDS_REVIEW.
    """
    try:
        norm_words, rot_meta = normalize_coordinates(words, rotation=rotation, page_size=page_size)
    except ValueError as exc:
        return {
            "schema": BINDER_SCHEMA_VERSION,
            "status": "NEEDS_REVIEW",
            "verification": "NOT_PERFORMED",
            "reason": str(exc),
            "page": page_number,
            "rows": [],
        }

    meta = extract_page_metadata(norm_words, page=page_number)
    h, hdr_err = _detect_header_with_reason(norm_words)

    if h is not None:
        family = h["columns"][0]["family"]
        # The explicit statement title must agree with the bound column family.
        if ((meta.get("statement_type") == "BALANCE_SHEET" and family != "BALANCE_SHEET")
                or (meta.get("statement_type") in {"INCOME_STATEMENT","CASH_FLOW"} and family != "FLOW")):
            return {"schema":BINDER_SCHEMA_VERSION,"status":"NEEDS_REVIEW",
                    "verification":"NOT_PERFORMED","reason":"HEADER_STATEMENT_FAMILY_CONFLICT",
                    "page":page_number,"rotation":rot_meta,"metadata":meta,"continuation":False,"rows":[]}
        meta["asset_profile"], meta["source_period"] = _context_evidence(
            norm_words, page_number, h["header_bottom"], min_conf)
        h["source_page"] = page_number
        h["normalized_page_size"] = rot_meta.get("normalized_page_size")
        rows = _bind_rows_with_header(norm_words, h, min_conf=min_conf, y_min=h["header_bottom"])
        return {
            "schema": BINDER_SCHEMA_VERSION,
            "status": "PENDING",
            "verification": "NOT_PERFORMED",
            "page": page_number,
            "rotation": rot_meta,
            "metadata": meta,
            "header": h,
            "continuation": False,
            "rows": rows,
        }

    # If no explicit header on this page, attempt strict fail-closed continuation ONLY if prior_context provided
    if prior_context is not None and hdr_err in ("HEADER_UNRESOLVED", "HEADER_CODE_ANCHOR_MISSING"):
        return _try_continuation_bind(norm_words, rot_meta, meta, prior_context, min_conf, page_number)

    return {
        "schema": BINDER_SCHEMA_VERSION,
        "status": "NEEDS_REVIEW",
        "verification": "NOT_PERFORMED",
        "reason": hdr_err or "HEADER_UNRESOLVED",
        "page": page_number,
        "rotation": rot_meta,
        "metadata": meta,
        "continuation": False,
        "rows": [],
    }


def _try_continuation_bind(
    norm_words: list[dict[str, Any]],
    rot_meta: dict[str, Any],
    meta: dict[str, Any],
    prior: dict[str, Any],
    min_conf: float,
    page_number: int | None,
) -> dict[str, Any]:
    failures: list[str] = []
    prior_hdr = prior.get("header")
    prior_page = prior.get("last_bound_page")

    if prior_hdr is None:
        failures.append("CONTINUATION_NO_PRIOR_HEADER")
    if page_number is None or prior_page is None or page_number != prior_page + 1:
        failures.append("CONTINUATION_PAGE_GAP")

    # Conflicting statement / scope / unit declarations block continuation
    if meta["statement_type"] and prior.get("statement_type") and meta["statement_type"] != prior["statement_type"]:
        failures.append("CONTINUATION_STATEMENT_CONFLICT")
    if meta["scope"] and prior.get("scope") and meta["scope"] != prior["scope"]:
        failures.append("CONTINUATION_SCOPE_CONFLICT")
    p_unit = (prior.get("unit") or {}).get("unit_code")
    c_unit = (meta.get("unit") or {}).get("unit_code")
    if c_unit and p_unit and c_unit != p_unit:
        failures.append("CONTINUATION_UNIT_CONFLICT")

    # Canvas width compatibility guard (prevents portrait-to-landscape X drift)
    p_size = prior_hdr.get("normalized_page_size") if prior_hdr else None
    c_size = rot_meta.get("normalized_page_size")
    if p_size and c_size:
        if abs(c_size[0] - p_size[0]) / max(1.0, float(p_size[0])) > 0.05:
            failures.append("CONTINUATION_PAGE_WIDTH_MISMATCH")

    if failures:
        return {
            "schema": BINDER_SCHEMA_VERSION,
            "status": "NEEDS_REVIEW",
            "verification": "NOT_PERFORMED",
            "reason": "CONTINUATION_EVIDENCE_INSUFFICIENT",
            "continuation_failures": failures,
            "page": page_number,
            "rotation": rot_meta,
            "metadata": meta,
            "continuation": False,
            "rows": [],
        }

    # Must have >= 1 aligned row anchor AND >= 1 PENDING cell strictly inside inherited columns
    rows = _bind_rows_with_header(norm_words, prior_hdr, min_conf=min_conf, y_min=0.0)
    if rows:
        meta["asset_profile"], meta["source_period"] = _context_evidence(
            norm_words, page_number, min(r["anchor"]["y"] for r in rows), min_conf)
    valid_cells = sum(
        1 for r in rows for c in r.get("cells", {}).values() if c.get("status") == "PENDING"
    )
    if not rows or valid_cells == 0:
        return {
            "schema": BINDER_SCHEMA_VERSION,
            "status": "NEEDS_REVIEW",
            "verification": "NOT_PERFORMED",
            "reason": "CONTINUATION_ALIGNMENT_INSUFFICIENT",
            "continuation_failures": ["NO_ALIGNED_NUMERIC_ROWS_FOR_CONTINUATION"],
            "page": page_number,
            "rotation": rot_meta,
            "metadata": meta,
            "continuation": False,
            "rows": [],
        }

    return {
        "schema": BINDER_SCHEMA_VERSION,
        "status": "PENDING",
        "verification": "NOT_PERFORMED",
        "page": page_number,
        "rotation": rot_meta,
        "metadata": meta,
        "header": prior_hdr,
        "continuation": True,
        "inherited_header_from_page": prior_hdr.get("source_page"),
        "continuation_evidence": {
            "prior_bound_page": prior_page,
            "aligned_row_count": len(rows),
            "valid_numeric_cell_count": valid_cells,
        },
        "rows": rows,
    }


def bind_document(pages: list[dict[str, Any]], min_conf: float = 70) -> dict[str, Any]:
    """Bind a multi-page financial statement document with fail-closed continuation & metadata tracking."""
    ordered_pages = sorted(pages, key=lambda p: p["page"])
    page_results: list[dict[str, Any]] = []

    doc_scopes: set[str] = set()
    doc_units: set[str] = set()
    active_ctx: dict[str, Any] | None = None

    for pg in ordered_pages:
        pno = pg["page"]
        res = bind(
            pg["words"],
            min_conf=min_conf,
            rotation=pg.get("rotation", 0),
            page_size=pg.get("page_size"),
            prior_context=active_ctx,
            page_number=pno,
        )
        m = res.get("metadata") or {}
        if m.get("scope"):
            doc_scopes.add(m["scope"])
        if (m.get("unit") or {}).get("unit_code"):
            doc_units.add(m["unit"]["unit_code"])

        # Resolve effective metadata (inherit ONLY when unambiguous across document)
        if res["status"] == "PENDING":
            eff_stmt = m.get("statement_type") or (active_ctx.get("statement_type") if res.get("continuation") and active_ctx else None)
            eff_scope = m.get("scope") or (active_ctx.get("scope") if active_ctx else None)
            eff_unit = m.get("unit") if (m.get("unit") or {}).get("status") == "DECLARED" else (active_ctx.get("unit") if active_ctx else m.get("unit"))
            profile = m.get("asset_profile", {"status":"MISSING","evidence":[]})
            period = m.get("source_period", {"status":"MISSING","evidence":[]})
            if res.get("continuation") and active_ctx:
                profile = _merge_continuation_context(profile, active_ctx.get("asset_profile"), ("form","regime","asset_code"))
                period = _merge_continuation_context(period, active_ctx.get("source_period"), ("point","start","end","quarter"))
            res["effective_context"] = {
                "asset_profile": profile,
                "source_period": period,
                "statement_type": eff_stmt,
                "scope": eff_scope if len(doc_scopes) <= 1 else None,
                "scope_status": "DECLARED" if (eff_scope and len(doc_scopes) == 1) else ("NEEDS_REVIEW"),
                "scope_reason": "CONFLICTING_SCOPE" if len(doc_scopes) > 1 else (None if eff_scope else "MISSING_SCOPE"),
                "unit": (
                    {
                        "status": "NEEDS_REVIEW",
                        "reason": "CONFLICTING_UNIT",
                        "unit_code": None,
                        "unit_multiplier": None,
                        "unit_raw": None,
                    }
                    if len(doc_units) > 1
                    else eff_unit
                ),
                "report_period_type": m.get("report_period_type") or (active_ctx.get("report_period_type") if active_ctx else None),
            }
            active_ctx = {
                "header": res["header"],
                "asset_profile": profile,
                "source_period": period,
                "last_bound_page": pno,
                "statement_type": eff_stmt,
                "scope": eff_scope if len(doc_scopes) <= 1 else None,
                "unit": res["effective_context"]["unit"],
                "report_period_type": res["effective_context"]["report_period_type"],
            }
        else:
            # Break continuation chain on unresolved page so subsequent pages cannot leapfrog a gap
            active_ctx = None
        page_results.append(res)

    # Second pass: if a later page introduced a conflicting scope or unit, invalidate document-wide scope/unit fail-closed
    if len(doc_scopes) > 1 or len(doc_units) > 1:
        for pr in page_results:
            ec = pr.get("effective_context")
            if not ec:
                continue
            if len(doc_scopes) > 1:
                ec["scope"] = None
                ec["scope_status"] = "NEEDS_REVIEW"
                ec["scope_reason"] = "CONFLICTING_SCOPE"
            if len(doc_units) > 1:
                ec["unit"] = {
                    "status": "NEEDS_REVIEW",
                    "reason": "CONFLICTING_UNIT",
                    "unit_code": None,
                    "unit_multiplier": None,
                    "unit_raw": None,
                }

    doc_status = "PENDING" if any(p["status"] == "PENDING" for p in page_results) and len(doc_scopes) <= 1 and len(doc_units) <= 1 else "NEEDS_REVIEW"
    out = {
        "schema": BINDER_SCHEMA_VERSION,
        "status": doc_status,
        "verification": "NOT_PERFORMED",
        "document_scopes_observed": sorted(doc_scopes),
        "document_units_observed": sorted(doc_units),
        "pages": page_results,
    }
    out["six_indicators"] = extract_six_indicators(out)
    return out


def extract_six_indicators(doc_result: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Extract the 6 target VAS financial indicators with strict statement+code+label matching.

    Every indicator includes full provenance (page, row, column, raw value, unit, period, scope,
    bbox, confidence, normalized VND value). Missing or ambiguous evidence -> NEEDS_REVIEW.
    Never returns VERIFIED; never repairs digits using accounting identities.
    """
    out: dict[str, dict[str, Any]] = {}
    pages = doc_result.get("pages", [])

    for spec in SIX_INDICATOR_SPECS:
        key = spec["indicator_key"]
        matches: list[tuple[dict[str, Any], dict[str, Any]]] = []

        for pr in pages:
            if pr.get("status") != "PENDING":
                continue
            ec = pr.get("effective_context") or {}
            if ec.get("statement_type") != spec["statement_type"]:
                continue
            for row in pr.get("rows", []):
                if row.get("code") not in spec["codes"]:
                    continue
                lbl_fold = re.sub(r"\s+", " ", fold(row.get("label", ""))).strip()
                if all(req in lbl_fold for req in spec["label_required_all"]):
                    matches.append((pr, row))

        if len(matches) == 0:
            out[key] = {
                "indicator_key": key,
                "indicator_name_vi": spec["indicator_name_vi"],
                "status": "NEEDS_REVIEW",
                "verification_status": "NOT_PERFORMED",
                "provenance_tier": "UNVERIFIED",
                "reasons": ["INDICATOR_NOT_FOUND"],
                "normalized_value_vnd": None,
            }
            continue

        if len(matches) > 1:
            out[key] = {
                "indicator_key": key,
                "indicator_name_vi": spec["indicator_name_vi"],
                "status": "NEEDS_REVIEW",
                "verification_status": "NOT_PERFORMED",
                "provenance_tier": "UNVERIFIED",
                "reasons": ["AMBIGUOUS_MULTIPLE_ROW_MATCHES"],
                "match_pages": [m[0].get("page") for m in matches],
                "normalized_value_vnd": None,
            }
            continue

        pr, row = matches[0]
        ec = pr.get("effective_context") or {}
        cells = row.get("cells") or {}

        # Select preferred current-period column role
        chosen_role = None
        for rname in spec["preferred_roles"]:
            if rname in cells:
                chosen_role = rname
                break

        reasons: list[str] = []
        if chosen_role is None:
            reasons.append("TARGET_PERIOD_COLUMN_NOT_FOUND")
            cell = {}
        else:
            cell = cells[chosen_role]
            if row.get("status") != "PENDING":
                reasons.append(f"ROW_STATUS_{row.get('reason') or row.get('status')}")
            if cell.get("status") != "PENDING":
                reasons.append(f"CELL_STATUS_{cell.get('reason') or cell.get('status')}")

        if key == "TOTAL_ASSETS":
            profile = ec.get("asset_profile") or {}
            if profile.get("status") != "DECLARED" or profile.get("asset_code") != row.get("code"):
                reasons.append("ASSET_FORM_CODE_UNRESOLVED")
        if key in {"TOTAL_ASSETS","OPERATING_CASH_FLOW"}:
            if not _exact_target_label(row, key) or row.get("adjacent_label_tokens"):
                reasons.append("SEMANTIC_LABEL_REVIEW_REQUIRED")
            if any(t.get("conf",0) < cell.get("min_conf",70) for t in row.get("label_tokens",[])):
                reasons.append("LABEL_LOW_CONFIDENCE")
        resolved_period, period_reason = _resolve_indicator_period(chosen_role, cell, ec)
        if period_reason:
            reasons.append(period_reason)

        unit_info = ec.get("unit") or {}
        if unit_info.get("status") != "DECLARED" or unit_info.get("unit_multiplier") is None:
            reasons.append(f"UNIT_{unit_info.get('reason') or 'UNDECLARED'}")
        if ec.get("scope_status") != "DECLARED" or not ec.get("scope"):
            reasons.append(f"SCOPE_{ec.get('scope_reason') or 'UNDECLARED'}")

        tok = cell.get("token") or {}
        parsed_val = cell.get("value")
        mult = unit_info.get("unit_multiplier")
        if type(parsed_val) is not int or type(mult) is not int or mult <= 0 or parse(cell.get("raw") or "") != parsed_val:
            reasons.append("VALUE_OR_UNIT_INVALID")
        norm_vnd = parsed_val * mult if not reasons else None

        out[key] = {
            "indicator_key": key,
            "indicator_name_vi": spec["indicator_name_vi"],
            "status": "PENDING" if not reasons else "NEEDS_REVIEW",
            "verification_status": "NOT_PERFORMED",
            "provenance_tier": "REPORTED" if not reasons else "UNVERIFIED",
            "reasons": reasons,
            "statement_type": spec["statement_type"],
            "scope": ec.get("scope"),
            "period_type": ec.get("report_period_type"),
            "column_role": chosen_role,
            "column_header_text": cell.get("column_header"),
            **resolved_period,
            "asset_profile": ec.get("asset_profile") if key == "TOTAL_ASSETS" else None,
            "row_label_tokens": row.get("label_tokens", []),
            "adjacent_label_tokens": row.get("adjacent_label_tokens", []),
            "page": pr.get("page"),
            "continuation_from_page": pr.get("inherited_header_from_page") if pr.get("continuation") else None,
            "row_code": row.get("code"),
            "row_label": row.get("label"),
            "raw_value": cell.get("raw"),
            "parsed_value": parsed_val,
            "unit_raw": unit_info.get("unit_raw"),
            "unit_code": unit_info.get("unit_code"),
            "unit_multiplier": mult,
            "normalized_value_vnd": norm_vnd,
            "bbox_raw": tok.get("raw_bbox"),
            "bbox_normalized": tok.get("norm_bbox"),
            "confidence": tok.get("conf"),
        }
    return out


if __name__ == "__main__":
    for path in sys.argv[1:]:
        result = bind(load(path))
        Path(path).with_suffix(".json").write_text(json.dumps(result, ensure_ascii=False, indent=2))
        print(path, result["status"], len(result["rows"]))
