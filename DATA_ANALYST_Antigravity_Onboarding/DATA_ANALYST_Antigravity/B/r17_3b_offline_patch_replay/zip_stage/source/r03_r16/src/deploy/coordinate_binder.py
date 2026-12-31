"""Offline Vietnamese Financial Table Binder (R07) — candidate extraction only.

Built strictly on top of RES-DA03 (preserving DA03-F01..DA03-F04 verbatim).
TSV coordinates at native rendered DPI (with optional rotation normalization and
bounded rigid-body scan-skew compensation for row/line grouping only — raw_bbox
and norm_bbox are preserved untouched).

Key R07 guarantees:
- No hardcoded company, page index, fixed column x, or expected financial answer.
- Multi-signal header recognition (semantic + geometry + column structure +
  vertical code/numeric corroboration + table context); never single fuzzy match.
- Raw tokens, confidences, and bboxes are never mutated; all normalizations are
  recorded separately with rule name and corroborating evidence.
- Explicit Notes (Thuyết minh BCTC / B09a-DN) separation from primary statements.
- Document-level reporting scope inheritance ONLY when unambiguous & >= min_conf.
- Independent cell-level validation while preserving strict row-anchor & duplicate-
  code fail-closed guards.
- Numeric confidence threshold (min_conf=70) is NEVER weakened; no accounting-
  identity digit repair; all results remain PENDING or NEEDS_REVIEW (never VERIFIED).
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

try:
    from . import document_structure as doc_struct
except ImportError:
    import document_structure as doc_struct

BINDER_SCHEMA_VERSION = "b-financial-table-binder-r17-da03-v1"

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

# Exact concatenated Vietnamese leaf phrases (no edit distance — purely whitespace-merged OCR).
# Maps folded alpha-numeric concatenation -> (role, family, canonical_words).
_MERGED_LEAF_MAP: dict[str, tuple[str, str, list[str]]] = {
    "".join(phrase): (role, family, phrase)
    for role, family, phrase in _LEAF_PHRASES
    if len(phrase) >= 2
}

# Six required VAS TT200 / TT99 financial indicators (generalized: statement + code + label check).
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


def _collapse_ocr_double_vowels(s: str) -> str:
    """Collapse repeated identical vowels caused by stacked Vietnamese diacritics (e.g., ĐÀẦUNĂM -> daaunam -> daunam)."""
    return re.sub(r"([aeiouy])\1+", r"\1", s)


def _levenshtein(a: str, b: str) -> int:
    if a == b:
        return 0
    if not a:
        return len(b)
    if not b:
        return len(a)
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        curr = [i]
        for j, cb in enumerate(b, 1):
            cost = 0 if ca == cb else 1
            curr.append(min(curr[-1] + 1, prev[j] + 1, prev[j - 1] + cost))
        prev = curr
    return prev[-1]


def load(path: str | Path) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    with open(path, encoding="utf-8", errors="replace", newline="") as f:
        for i, r in enumerate(csv.DictReader(f, delimiter="\t", quoting=csv.QUOTE_NONE), 2):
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


def cx(t: dict[str, Any]) -> float:
    return t["x"] + t["w"] / 2


def cy(t: dict[str, Any]) -> float:
    return t["y"] + t["h"] / 2


def overlap(a: dict[str, Any], b: dict[str, Any]) -> float:
    mh = min(a["h"], b["h"])
    if mh <= 0:
        return 0.0
    return max(0.0, min(a["y"] + a["h"], b["y"] + b["h"]) - max(a["y"], b["y"])) / mh


def _overlap_deskewed(a: dict[str, Any], b: dict[str, Any], slope: float) -> float:
    """Vertical overlap between `a` and `b` after rigid-body scan-skew shift of `b` onto `a`'s x-coordinate."""
    if slope == 0.0:
        return overlap(a, b)
    mh = min(a["h"], b["h"])
    if mh <= 0:
        return 0.0
    shift = slope * (cx(b) - cx(a))
    by0 = b["y"] - shift
    by1 = by0 + b["h"]
    return max(0.0, min(a["y"] + a["h"], by1) - max(a["y"], by0)) / mh


def _estimate_page_skew_slope(words: list[dict[str, Any]]) -> float:
    """Estimate mild flatbed scan skew slope dy/dx (strictly bounded to |m| <= 0.03, ~1.7 deg).

    Uses only adjacent high-confidence normal-height word pairs separated horizontally by
    200..2500 px that lie on the same visual line (|dy| <= 0.03 * dx + 4 and |dy| <= 1.2 * h).
    Returns 0.0 on upright pages or whenever evidence is sparse/inconsistent.
    """
    if len(words) < 12:
        return 0.0
    hs = [t["h"] for t in words if 10 <= t["h"] <= 120 and t.get("conf", 0) >= 60]
    if len(hs) < 10:
        return 0.0
    h_med = median(hs)
    # Build local horizontal chains using adjacent-token vertical proximity (left-to-right)
    cands = [
        t for t in words
        if 0.6 * h_med <= t["h"] <= 1.6 * h_med
        and t.get("conf", 0) >= 70
        and t["w"] >= 10
        and t["text"].strip("|_-=")
    ]
    if len(cands) < 12:
        return 0.0
    ordered = sorted(cands, key=lambda t: (t["x"], cy(t)))
    chains: list[list[dict[str, Any]]] = []
    for tok in ordered:
        best_chain = None
        best_dist = 1e9
        for ch in chains:
            last = ch[-1]
            dx = cx(tok) - cx(last)
            if dx <= 0 or dx > 12.0 * h_med:
                continue
            dy = abs(cy(tok) - cy(last))
            if dy <= 0.35 * h_med and dx < best_dist:
                best_dist = dx
                best_chain = ch
        if best_chain is not None:
            best_chain.append(tok)
        else:
            chains.append([tok])

    slopes: list[float] = []
    for ch in chains:
        if len(ch) < 3:
            continue
        dx = cx(ch[-1]) - cx(ch[0])
        if dx < max(250.0, 8.0 * h_med):
            continue
        m = (cy(ch[-1]) - cy(ch[0])) / dx
        if abs(m) <= 0.03:
            slopes.append(m)

    if len(slopes) < 5:
        return 0.0
    m_med = median(slopes)
    # Reject if skew is negligible (< 0.003 ~ 0.17 deg) or noisy (MAD > 0.004)
    if abs(m_med) < 0.003:
        return 0.0
    mad = median(abs(s - m_med) for s in slopes)
    if mad > 0.004:
        return 0.0
    return m_med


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


def _group_lines(words: list[dict[str, Any]], skew_slope: float = 0.0) -> list[list[dict[str, Any]]]:
    if not words:
        return []
    ordered = sorted(words, key=lambda t: (cy(t) - skew_slope * cx(t), t["x"]))
    lines: list[list[dict[str, Any]]] = []
    for tok in ordered:
        placed = False
        tok_y_deskew = cy(tok) - skew_slope * cx(tok)
        for line in reversed(lines):
            ref = line[0]
            ref_y_deskew = median(cy(w) - skew_slope * cx(w) for w in line)
            ref_h = median(w["h"] for w in line)
            dy_deskew = abs(tok_y_deskew - ref_y_deskew)
            if (
                _overlap_deskewed(ref, tok, skew_slope) >= 0.45
                or dy_deskew <= 0.45 * min(ref_h, tok["h"])
            ):
                line.append(tok)
                placed = True
                break
        if not placed:
            lines.append([tok])
    for line in lines:
        line.sort(key=lambda t: t["x"])
    lines.sort(key=lambda ln: min(t["y"] for t in ln))
    return lines


def _split_horizontal_segments(ln: list[dict[str, Any]], gap_factor: float = 3.5) -> list[list[dict[str, Any]]]:
    """Split a visual line into distinct horizontal blocks when separated by large gaps
    (e.g., left company header vs right Mẫu số / Thông tư box, or stray right-edge scan bars)."""
    if not ln:
        return []
    hs = [t["h"] for t in ln if t["h"] > 0]
    h_ref = median(hs) if hs else 20.0
    gap_thresh = gap_factor * h_ref
    segs: list[list[dict[str, Any]]] = []
    for t in sorted(ln, key=lambda w: w["x"]):
        if not segs or (t["x"] - (segs[-1][-1]["x"] + segs[-1][-1]["w"])) > gap_thresh:
            segs.append([t])
        else:
            segs[-1].append(t)
    return segs


def _is_notes_page(lines: list[list[dict[str, Any]]], page: int | None) -> tuple[bool, list[dict[str, Any]]]:
    """Detect whether a page is a Notes to Financial Statements page (Thuyết minh BCTC / Mẫu số B 09a - DN).

    Strictly distinguishes real Notes pages from Cover pages containing a numbered table of contents
    (e.g., '4. Thuyết minh báo cáo tài chính  Mẫu số B09a - DN' in the lower half of a cover page).
    """
    if not lines:
        return False, []
    max_y = max(t["y"] + t["h"] for ln in lines for t in ln)
    top_limit = max_y * 0.40 if max_y > 0 else 1e9

    notes_hits: list[dict[str, Any]] = []
    has_cover_toc = False
    for ln in lines:
        raw_full = " ".join(t["text"] for t in ln)
        fld_full = re.sub(r"\s+", " ", fold(raw_full)).strip()
        if re.match(r"^[1-4][.)]\s+", fld_full) and any(
            k in fld_full for k in ("tinh hinh tai chinh", "ket qua", "luu chuyen", "thuyet minh")
        ):
            has_cover_toc = True
            continue
        line_y = min(t["y"] for t in ln)
        if line_y > top_limit:
            continue
        for seg in _split_horizontal_segments(ln, gap_factor=3.5):
            raw_seg = " ".join(t["text"] for t in seg)
            fld_seg = re.sub(r"\s+", " ", fold(raw_seg)).strip()
            if re.search(r"\b(?:ban\s+)?thuyet\s+minh\s+bao\s+cao\s+tai\s+chinh\b", fld_seg):
                notes_hits.append({
                    "kind": "NOTES_TITLE",
                    "value": "NOTES",
                    "text": raw_seg,
                    "line_y": min(t["y"] for t in seg),
                    "page": page,
                    "token_ids": [t["id"] for t in seg],
                    "min_conf": min(t["conf"] for t in seg),
                })
            elif re.search(r"\b(?:mau\s+so\s*:?\s*)?b\s*\.?\s*0?9a?\s*[-—–]\s*dn(?:\s*/\s*hn)?\b", fld_seg):
                notes_hits.append({
                    "kind": "NOTES_FORM",
                    "value": "NOTES",
                    "text": raw_seg,
                    "line_y": min(t["y"] for t in seg),
                    "page": page,
                    "token_ids": [t["id"] for t in seg],
                    "min_conf": min(t["conf"] for t in seg),
                })

    if notes_hits and not has_cover_toc:
        return True, notes_hits
    return False, []


def extract_page_metadata(words: list[dict[str, Any]], page: int | None = None, *, min_conf: float = 70.0) -> dict[str, Any]:
    """Extract page role, statement type, reporting scope, currency unit, and period cues.

    Uses generalized multi-signal page-role classification (R17) so DISCLOSURE_LETTER,
    EXPLANATORY_REPORT, and FINANCIAL_NOTES pages are cleanly separated from primary
    financial statements and never pollute primary statement scope or currency unit.
    """
    skew = _estimate_page_skew_slope(words)
    lines = _group_lines(words, skew_slope=skew)
    role_info = doc_struct.classify_page_role(lines, page=page)
    page_role = role_info["role"]

    is_notes, notes_hits = _is_notes_page(lines, page)
    if is_notes or page_role == doc_struct.ROLE_FINANCIAL_NOTES:
        if not notes_hits:
            notes_hits = role_info.get("evidence") or []
        return {
            "page_role": doc_struct.ROLE_FINANCIAL_NOTES,
            "page_role_info": role_info,
            "exclude_from_primary_metadata": True,
            "statement_type": "NOTES",
            "statement_status": "DECLARED_NOTES",
            "statement_evidence": notes_hits,
            "is_notes_page": True,
            "scope": None,
            "scope_status": "NOT_APPLICABLE_NOTES",
            "scope_reason": "NOTES_PAGE",
            "scope_evidence": [],
            "unit": {
                "status": "NOT_APPLICABLE_NOTES",
                "reason": "NOTES_PAGE",
                "unit_code": None,
                "unit_multiplier": None,
                "unit_raw": None,
                "evidence": [],
            },
            "report_period_type": None,
            "report_period_evidence": [],
            "continuation_marker": any("tiep theo" in fold(" ".join(t["text"] for t in ln)) for ln in lines[:15]),
        }

    stmt_hits: list[dict[str, Any]] = []
    scope_hits: list[dict[str, Any]] = []
    unit_hits: list[dict[str, Any]] = []
    period_hits: list[dict[str, Any]] = []
    continuation_marker = False

    max_y = max((t["y"] + t["h"] for t in words), default=0)
    top_title_cut = max_y * 0.45 if max_y > 0 else 1e9

    for ln in lines:
        raw_line = " ".join(t["text"] for t in ln)
        fld = re.sub(r"\s+", " ", fold(raw_line)).strip()
        line_y = min(t["y"] for t in ln)
        tok_ids = [t["id"] for t in ln]

        if line_y <= top_title_cut and re.search(r"\(\s*tiep\s+theo\s*\)", fld):
            continuation_marker = True

        # Statement type detection
        if "bang can doi ke toan" in fld or "bao cao tinh hinh tai chinh" in fld:
            stmt_hits.append({"value": "BALANCE_SHEET", "text": raw_line, "line_y": line_y, "page": page, "token_ids": tok_ids})
        if "ket qua hoat dong kinh doanh" in fld:
            stmt_hits.append({"value": "INCOME_STATEMENT", "text": raw_line, "line_y": line_y, "page": page, "token_ids": tok_ids})
        if "luu chuyen tien te" in fld:
            stmt_hits.append({"value": "CASH_FLOW", "text": raw_line, "line_y": line_y, "page": page, "token_ids": tok_ids})

        # Reporting scope detection (evaluate per horizontal block so stray border '|' does not corrupt min_conf)
        for seg in _split_horizontal_segments(ln, gap_factor=3.5):
            raw_seg = " ".join(t["text"] for t in seg)
            fld_seg = re.sub(r"\s+", " ", fold(raw_seg)).strip()
            seg_tok_ids = [t["id"] for t in seg]
            seg_min_conf = min(t["conf"] for t in seg)
            is_title_like = any(
                k in fld_seg
                for k in (
                    "bao cao", "bang can doi", "ket qua hoat dong", "luu chuyen tien te",
                    "tinh hinh tai chinh", "bao cao tai chinh",
                )
            ) and not any(b in fld_seg for b in ("loi nhuan", "co dong", "thu nhap", "chi phi"))
            if is_title_like:
                has_cons = "hop nhat" in fld_seg
                has_sep = bool(re.search(r"\b(rieng le|rieng|cong ty me)\b", fld_seg))
                if has_cons:
                    scope_hits.append({
                        "value": "CONSOLIDATED",
                        "text": raw_seg,
                        "line_y": min(t["y"] for t in seg),
                        "page": page,
                        "token_ids": seg_tok_ids,
                        "min_conf": seg_min_conf,
                    })
                if has_sep:
                    scope_hits.append({
                        "value": "SEPARATE",
                        "text": raw_seg,
                        "line_y": min(t["y"] for t in seg),
                        "page": page,
                        "token_ids": seg_tok_ids,
                        "min_conf": seg_min_conf,
                    })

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

    # Resolve scope fail-closed (require min_conf on scope evidence)
    scope_vals = sorted({h["value"] for h in scope_hits})
    if len(scope_vals) == 1:
        if any(h.get("min_conf", 0.0) >= min_conf for h in scope_hits):
            scope_val, scope_status, scope_reason = scope_vals[0], "DECLARED", None
        else:
            scope_val, scope_status, scope_reason = None, "NEEDS_REVIEW", "SCOPE_LOW_CONFIDENCE"
    elif len(scope_vals) > 1:
        scope_val, scope_status, scope_reason = None, "NEEDS_REVIEW", "CONFLICTING_SCOPE"
    else:
        scope_val, scope_status, scope_reason = None, "NEEDS_REVIEW", "MISSING_SCOPE"

    # R14: standalone currency declaration between statement title and table body.
    # Never infer unit from amounts, cover, notes, or a low-confidence token.
    if not unit_hits and stmt_type and scope_val:
        title_y = min(h["line_y"] for h in stmt_hits)
        body_y = min((min(t["y"] for t in ln) for ln in lines
                      if any(re.search(r"\d[.,]\d{3}[.,]\d{3}", t["text"]) for t in ln)), default=0)
        candidates = []
        for ln in lines:
            if len(ln) != 1:
                continue
            t = ln[0]
            if title_y < t["y"] < body_y and t["conf"] >= min_conf and fold(t["text"]).strip() in ("vnd", "usd", "eur", "gbp", "jpy", "sgd"):
                candidates.append(t)
        if len(candidates) == 1:
            t = candidates[0]
            is_vnd = fold(t["text"]).strip() == "vnd"
            unit_hits.append(dict(unit_code="VND" if is_vnd else "NON_VND", unit_multiplier=1 if is_vnd else None, text=t["text"], line_y=t["y"], page=page, token_ids=[t["id"]]))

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
        "page_role": page_role,
        "page_role_info": role_info,
        "exclude_from_primary_metadata": page_role in (
            doc_struct.ROLE_DISCLOSURE_LETTER,
            doc_struct.ROLE_EXPLANATORY_REPORT,
            doc_struct.ROLE_FINANCIAL_NOTES,
        ),
        "statement_type": stmt_type,
        "statement_status": stmt_status,
        "statement_evidence": stmt_hits,
        "is_notes_page": False,
        "scope": scope_val,
        "scope_status": scope_status,
        "scope_reason": scope_reason,
        "scope_evidence": scope_hits,
        "unit": unit_val,
        "report_period_type": period_type,
        "report_period_evidence": period_hits,
        "continuation_marker": continuation_marker,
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
# Only these explicit (form, regime) pairs are supported (DA03-F01 + consolidated /HN forms).
# Both explicit form code AND explicit circular declaration are strictly required.
_ASSET_PROFILES = {
    ("b01-dn", "200/2014/tt-btc"): "270",
    ("b01-dn/hn", "200/2014/tt-btc"): "270",
    ("b01a-dn", "200/2014/tt-btc"): "270",
    ("b01a-dn/hn", "200/2014/tt-btc"): "270",
    ("b01a-dn", "99/2025/tt-btc"): "280",
    ("b01a-dn/hn", "99/2025/tt-btc"): "280",
}
_DATE_TEXT = r"(\d{1,2})\s*(?:thang|[./-])\s*(\d{1,2})\s*(?:nam|[./-])\s*(\d{4})"


def _strict_date(groups):
    try:
        d, m, y = map(int, groups)
        return _dt.date(y, m, d).isoformat()
    except (ValueError, TypeError):
        return None


def _context_evidence(words, page, limit, min_conf, *, skew_slope: float = 0.0):
    """Extract form/regime profile and explicit period date/range/quarter from page header region.

    Segments two-column Vietnamese header lines by wide horizontal gaps (> 3.5 * h_med)
    so left-column company name/address does not mask right-column 'Mẫu số B 01a - DN'
    or '(Kèm theo Thông tư số 99/2025/TT-BTC)' blocks, and stray border '|' artifacts
    do not pollute min_conf. Supports both single-line and 2-line wrapped Vietnamese
    date-range declarations ('Cho kỳ hoạt động từ ngày ... / đến ngày ...') while
    requiring strict token-level confidence >= min_conf on every matched date token.
    Preserves all RES-DA03 DA03-F01 and DA03-F02 strictness.
    """
    forms, regimes, points, ranges, quarters, evidence, bad = set(), set(), set(), set(), set(), [], set()
    top_words = [t for t in words if t["y"] + t["h"] <= limit]
    grouped_lines = _group_lines(top_words, skew_slope=skew_slope)
    line_segments: list[list[list[dict[str, Any]]]] = [
        _split_horizontal_segments(ln, gap_factor=3.5) for ln in grouped_lines
    ]

    _RANGE_PHRASE_RE = re.compile(r"\btu ngay\s+" + _DATE_TEXT + r"\s+den ngay\s+" + _DATE_TEXT + r"\b")
    _OPEN_START_RE = re.compile(r"\btu ngay\s+" + _DATE_TEXT + r"\s*$")
    _CONT_END_RE = re.compile(r"\bden ngay\s+" + _DATE_TEXT + r"\s*$")

    for ln_idx, segs in enumerate(line_segments):
        # Skip comparative multi-column table header rows (e.g., 'Từ ngày 01/01/2026 | Từ ngày 01/01/2025'
        # or 'đến ngày 30/09/2026 | đến ngày 30/09/2025') so comparative column headers are never
        # misread as conflicting document-level period ranges.
        full_ln_f = re.sub(r"\s+", " ", fold(" ".join(t["text"] for s in segs for t in s))).strip()
        is_comparative_col_date_row = (
            len(re.findall(r"\b\d{1,2}[./-]\d{1,2}[./-]\d{4}\b", full_ln_f)) >= 2
            and not re.search(r"\btu\s+ngay\s+\d{1,2}[./-]\d{1,2}[./-]\d{4}\s+den\s+ngay\s+\d{1,2}[./-]\d{1,2}[./-]\d{4}\b", full_ln_f)
        )
        # Evaluate each horizontally separated header block (e.g., left issuer vs right Mẫu số/Thông tư)
        for seg in segs:
            raw = " ".join(t["text"] for t in seg)
            f = re.sub(r"\s+", " ", fold(raw)).strip()
            if not f or f in ("|", "-", "_", "="):
                continue
            if is_comparative_col_date_row and re.match(r"^(?:tu|tir|den)\s+ngay\b", f):
                continue
            hits = []
            span_toks_override: list[dict[str, Any]] | None = None
            if re.match(r"^mau so\b", f):
                m = re.match(r"^mau so\s*:?\s*(b\s*0?[123]a?\s*-\s*dn(?:\s*/\s*hn)?)\s*$", f)
                if m:
                    f_norm = re.sub(r"\s+", "", m[1])
                    if f_norm.startswith("b01") or f_norm.startswith("b1"):
                        forms.add(f_norm)
                        hits.append("FORM")
                else:
                    forms.add("UNSUPPORTED")
                    hits.append("FORM")
            elif re.fullmatch(r"b\s*0?1a?\s*-\s*dn(?:\s*/\s*hn)?", f):
                forms.add(re.sub(r"\s+", "", f))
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
            else:
                # General Vietnamese single-line range header ('Cho kỳ hoạt động từ ngày ... đến ngày ...')
                m_rng = _RANGE_PHRASE_RE.search(f)
                if m_rng:
                    ranges.add((_strict_date(m_rng.groups()[:3]), _strict_date(m_rng.groups()[3:])))
                    hits.append("RANGE")
                    stoks = _tokens_for_folded_span(seg, m_rng.start(), m_rng.end())
                    if stoks:
                        span_toks_override = stoks
                else:
                    # Two-line wrapped range header: 'Cho kỳ hoạt động từ ngày DD/MM/YYYY' + next line 'đến ngày DD/MM/YYYY'
                    m_st = _OPEN_START_RE.search(f)
                    if m_st and ln_idx + 1 < len(line_segments):
                        seg_x0 = min(t["x"] for t in seg)
                        seg_x1 = max(t["x"] + t["w"] for t in seg)
                        for nxt_seg in line_segments[ln_idx + 1]:
                            nxt_x0 = min(t["x"] for t in nxt_seg)
                            nxt_x1 = max(t["x"] + t["w"] for t in nxt_seg)
                            # Must overlap horizontally (same header column, e.g. right-side block)
                            if min(seg_x1, nxt_x1) < max(seg_x0, nxt_x0):
                                continue
                            nxt_f = re.sub(r"\s+", " ", fold(" ".join(t["text"] for t in nxt_seg))).strip()
                            m_en = _CONT_END_RE.search(nxt_f)
                            if m_en:
                                st_toks = _tokens_for_folded_span(seg, m_st.start(), m_st.end())
                                en_toks = _tokens_for_folded_span(nxt_seg, m_en.start(), m_en.end())
                                comb_toks = st_toks + en_toks
                                if comb_toks:
                                    ranges.add((_strict_date(m_st.groups()), _strict_date(m_en.groups())))
                                    hits.append("RANGE")
                                    span_toks_override = comb_toks
                                break
            m = re.fullmatch(r"quy\s*(i|ii|iii|iv|[1-4])\s+nam\s+(\d{4})", f)
            if m:
                q = {"i": 1, "ii": 2, "iii": 3, "iv": 4}.get(m[1], int(m[1]) if m[1].isdigit() else 0)
                quarters.add((q, int(m[2])))
                hits.append("QUARTER")
            if hits:
                eval_toks = span_toks_override if (span_toks_override and hits == ["RANGE"]) else seg
                seg_min_conf = min(t["conf"] for t in eval_toks)
                evidence.append({
                    "kinds": hits,
                    "page": page,
                    "text": " ".join(t["text"] for t in eval_toks),
                    "token_ids": [t["id"] for t in eval_toks],
                    "min_conf": seg_min_conf,
                })
                if seg_min_conf < min_conf:
                    bad.update(hits)
    form = next(iter(forms)) if len(forms) == 1 else None
    regime = next(iter(regimes)) if len(regimes) == 1 else None
    profile = {
        "form": form,
        "regime": regime,
        "asset_code": _ASSET_PROFILES.get((form, regime)),
        "status": "MISSING" if not forms and not regimes else "UNRESOLVED",
        "evidence": [e for e in evidence if set(e["kinds"]) & {"FORM", "REGIME"}],
    }
    if profile["asset_code"] and not bad & {"FORM", "REGIME"}:
        profile["status"] = "DECLARED"
    point = next(iter(points)) if len(points) == 1 else None
    span = next(iter(ranges)) if len(ranges) == 1 else (None, None)
    quarter = next(iter(quarters)) if len(quarters) == 1 else None
    period = {
        "point": point,
        "start": span[0],
        "end": span[1],
        "quarter": quarter,
        "status": "MISSING" if not (points or ranges or quarters) else "DECLARED",
        "evidence": [e for e in evidence if set(e["kinds"]) & {"POINT", "RANGE", "QUARTER"}],
    }
    has_period_conflict = bool(
        len(points) > 1 or len(ranges) > 1 or len(quarters) > 1 or None in points
        or (ranges and (not all(span) or span[0] > span[1]))
        or (points and ranges and point != span[1])
        or (quarter and any(d and int(d[:4]) != quarter[1] for d in (point, span[1])))
    )
    has_low_conf_period = bool(bad & {"POINT", "RANGE", "QUARTER"})
    if has_period_conflict or has_low_conf_period:
        period["status"] = "UNRESOLVED"
        period["unresolved_low_conf_only"] = bool(has_low_conf_period and not has_period_conflict)
    return profile, period


def _merge_continuation_context(cur, prior, fields):
    """Merge context across contiguous same-statement pages fail-closed.

    Allows a continuation page that repeats only a subset of fields (e.g., repeating
    'Quý 3 Năm 2026' without repeating 'Tại ngày 30 tháng 09 năm 2026') to inherit
    the missing complementary fields from the prior page of the SAME statement, while
    failing closed to UNRESOLVED on any value conflict or year mismatch.
    """
    if not prior or prior.get("status") == "MISSING":
        return cur
    if prior.get("status") == "UNRESOLVED":
        return {**cur, "status": "UNRESOLVED", "unresolved_low_conf_only": False, "evidence": prior["evidence"] + cur["evidence"]}
    if cur.get("status") == "MISSING":
        return prior
    if cur.get("status") != "DECLARED":
        return {**cur, "status": "UNRESOLVED", "unresolved_low_conf_only": False, "evidence": prior["evidence"] + cur["evidence"]}

    merged = dict(cur)
    merged["evidence"] = list(prior.get("evidence") or []) + list(cur.get("evidence") or [])
    for k in fields:
        cv, pv = cur.get(k), prior.get(k)
        if cv is not None and pv is not None and cv != pv:
            return {**merged, "status": "UNRESOLVED", "unresolved_low_conf_only": False}
        merged[k] = cv if cv is not None else pv

    # Cross-field consistency checks for period contexts
    if "point" in fields:
        pt, st, en, qt = merged.get("point"), merged.get("start"), merged.get("end"), merged.get("quarter")
        if (st is None) != (en is None):
            return {**merged, "status": "UNRESOLVED", "unresolved_low_conf_only": False}
        if st and en and st > en:
            return {**merged, "status": "UNRESOLVED", "unresolved_low_conf_only": False}
        if pt and en and pt != en:
            return {**merged, "status": "UNRESOLVED", "unresolved_low_conf_only": False}
        if qt and any(d and int(d[:4]) != qt[1] for d in (pt, en)):
            return {**merged, "status": "UNRESOLVED", "unresolved_low_conf_only": False}
    return merged


def _resolve_indicator_period(role, cell, ec):
    p = ec.get("source_period") or {}
    min_c = max(70, cell.get("min_conf", 70))
    result = {
        "period_date": None,
        "period_start": None,
        "period_basis": None,
        "period_evidence": p.get("evidence", []),
    }
    col_start = cell.get("column_period_start")
    col_end = cell.get("column_period_end")
    col_range_toks = cell.get("column_period_range_tokens") or []
    notes_fy_info = ec.get("notes_fiscal_year_info") or {}
    used_col_direct_range = False

    # Priority 1 (R17.3b): Direct two-line explicit date range inside the CURRENT column itself
    # ('Từ ngày DD/MM/YYYY' above 'đến ngày DD/MM/YYYY', every token >= min_conf >= 70),
    # corroborated by same-document Notes fiscal-year declaration (valid 64-hex document_sha256).
    # Never uses low-confidence page subtitle tokens (< 70) and fails closed on any date conflict.
    if (
        role == "CURRENT"
        and ec.get("statement_type") in {"CASH_FLOW", "INCOME_STATEMENT"}
        and col_start and col_end
        and len(col_range_toks) == 6
        and all(t.get("conf", 0) >= min_c for t in col_range_toks)
        and notes_fy_info.get("status") == "DECLARED"
        and re.fullmatch(r"[0-9a-f]{64}", str(notes_fy_info.get("document_sha256") or ""))
    ):
        try:
            col_d0 = _dt.date.fromisoformat(col_start)
            col_d1 = _dt.date.fromisoformat(col_end)
            col_dates_valid = col_d0.isoformat() == col_start and col_d1.isoformat() == col_end and col_d0 < col_d1
        except (ValueError, TypeError):
            col_dates_valid = False
        if (
            col_dates_valid
            and (notes_fy_info.get("start_month"), notes_fy_info.get("start_day")) == (col_d0.month, col_d0.day)
        ):
            p_status = p.get("status")
            no_source_conflict = (
                p_status in (None, "MISSING")
                or (p_status == "UNRESOLVED" and p.get("unresolved_low_conf_only") is True)
                or (
                    p_status == "DECLARED"
                    and p.get("start") in (None, col_start)
                    and p.get("end") in (None, col_end)
                    and p.get("point") in (None, col_end)
                )
            )
            if p.get("quarter") and col_d1.year != p["quarter"][1]:
                no_source_conflict = False
            if no_source_conflict and (p_status != "DECLARED" or not p.get("start") or not p.get("end")):
                used_col_direct_range = True
                point, start, end = None, col_start, col_end
                # Exclude any low-confidence (< min_c) page subtitle evidence from period_evidence
                result["period_evidence"] = [
                    ev for ev in (p.get("evidence") or []) if ev.get("min_conf", 0) >= min_c
                ] + [
                    {
                        "kind": "COLUMN_EXPLICIT_DATE_RANGE_ATTESTED_BY_NOTES_FY",
                        "page": cell.get("period_header_page"),
                        "start": col_start,
                        "end": col_end,
                        "min_conf": min(t["conf"] for t in col_range_toks),
                        "tokens": col_range_toks,
                        "notes_fiscal_year": notes_fy_info,
                    }
                ]

    if not used_col_direct_range:
        if p.get("status") == "UNRESOLVED":
            return result, "PERIOD_SOURCE_UNRESOLVED"
        point, start, end = p.get("point"), p.get("start"), p.get("end")
        # If column also carries a high-confidence explicit date range, it must not conflict with DECLARED source_period
        if (
            role == "CURRENT"
            and col_start and col_end
            and len(col_range_toks) == 6
            and all(t.get("conf", 0) >= min_c for t in col_range_toks)
            and ((start and col_start != start) or (end and col_end != end))
        ):
            return result, "PERIOD_DATE_CONFLICT"
    headers = cell.get("period_header_tokens") or []
    core_headers = cell.get("period_core_header_tokens") or headers
    parents = cell.get("period_parent_tokens") or []
    # Require every discriminating core leaf-header token and every parent token to be >= min_conf
    if role and (not core_headers or any(t.get("conf", 0) < min_c for t in core_headers + parents)):
        return result, "PERIOD_HEADER_EVIDENCE_INSUFFICIENT"
    if role:
        result["period_evidence"] = result["period_evidence"] + [
            {
                "kind": "BOUND_COLUMN",
                "page": cell.get("period_header_page"),
                "tokens": headers,
                "core_tokens": core_headers,
                "parent_tokens": parents,
            }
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
            result["period_evidence"] = result["period_evidence"] + [
                {"kind": "COLUMN_DATE", "page": cell.get("period_header_page"), "tokens": cell["period_header_tokens"]}
            ]
        date = date or point or end
        if not date:
            return result, "PERIOD_DATE_MISSING"
        if p.get("quarter") and int(date[:4]) != p["quarter"][1]:
            return result, "PERIOD_DATE_CONFLICT"
        return {**result, "period_date": date, "period_basis": "POINT_IN_TIME"}, None
    if not start or not end:
        linked = ec.get("linked_ytd_period") or {}
        fy_linked = ec.get("notes_fiscal_year_period") or {}
        if (role == "YTD_CURRENT" and linked.get("status") == "LINKED"
                and ec.get("statement_type") == "INCOME_STATEMENT"
                and linked.get("recipient_page") == cell.get("period_header_page")
                and p.get("status") == "DECLARED"
                and not start and not end and linked.get("start") and linked.get("end")):
            start, end = linked["start"], linked["end"]
            result["period_evidence"] = result["period_evidence"] + [
                {"kind": "CROSS_STATEMENT_EXPLICIT_RANGE", "receipt": linked}
            ]
        elif (role == "YTD_CURRENT" and fy_linked.get("status") == "LINKED"
                and ec.get("statement_type") in {"INCOME_STATEMENT", "CASH_FLOW"}
                and p.get("status") == "DECLARED"
                and not start and not end and fy_linked.get("start") and fy_linked.get("end")):
            start, end = fy_linked["start"], fy_linked["end"]
            result["period_evidence"] = result["period_evidence"] + [
                {"kind": "NOTES_FISCAL_YEAR_ATTESTED_RANGE", "receipt": fy_linked}
            ]
        else:
            return result, "PERIOD_RANGE_MISSING"
    if cell.get("period_date") and cell["period_date"] != end:
        return result, "PERIOD_DATE_CONFLICT"
    if cell.get("column_year") is not None and int(end[:4]) != cell["column_year"]:
        return result, "PERIOD_YEAR_CONFLICT"
    if role not in ("CURRENT", "YTD_CURRENT", "QUARTER_CURRENT", "SEMI_ANNUAL_CURRENT"):
        return result, "PERIOD_ROLE_UNSUPPORTED"
    d0, d1 = _dt.date.fromisoformat(start), _dt.date.fromisoformat(end)
    months = (d1.year - d0.year) * 12 + d1.month - d0.month + 1
    if role in ("QUARTER_CURRENT", "SEMI_ANNUAL_CURRENT"):
        expect = 3 if role == "QUARTER_CURRENT" else 6
        if months != expect or d0.day != 1 or d1.day != calendar.monthrange(d1.year, d1.month)[1]:
            return result, "PERIOD_RANGE_ROLE_CONFLICT"
    # YTD requires explicit source range + either explicit 'luy ke tu dau nam' parent header,
    # OR concise 'luy ke' paired with a sibling QUARTER tier on a 4-column table AND corroborated
    # by same-document Notes fiscal-year start matching d0 (never defaulting 01/01!).
    parent_check_text = cell.get("period_parent_normalized_label") or cell.get("period_parent_label") or ""
    has_explicit_ytd_phrase = bool(re.search(r"\bluy ke tu dau nam\b", fold(parent_check_text)))
    notes_fy_info = ec.get("notes_fiscal_year_info") or {}
    has_attested_paired_ytd = (
        bool(re.search(r"\bluy ke\b", fold(parent_check_text)))
        and bool(cell.get("has_sibling_quarter_tier"))
        and notes_fy_info.get("status") == "DECLARED"
        and (notes_fy_info.get("start_month"), notes_fy_info.get("start_day")) == (d0.month, d0.day)
    )
    if role == "YTD_CURRENT" and (
        cell.get("parent_tier") != "YTD"
        or months > 12
        or not parents
        or not (has_explicit_ytd_phrase or has_attested_paired_ytd)
    ):
        return result, "PERIOD_RANGE_ROLE_CONFLICT"
    if role == "YTD_CURRENT" and has_attested_paired_ytd and not has_explicit_ytd_phrase:
        result["period_evidence"] = result["period_evidence"] + [
            {"kind": "NOTES_FISCAL_YEAR_CORROBORATED_YTD", "notes_fiscal_year": notes_fy_info}
        ]
    return {
        **result,
        "period_date": end,
        "period_start": start,
        "period_basis": {
            "CURRENT": "SOURCE_RANGE",
            "YTD_CURRENT": "YTD",
            "QUARTER_CURRENT": "QUARTER",
            "SEMI_ANNUAL_CURRENT": "SEMI_ANNUAL",
        }[role],
    }, None


def _exact_target_label(row, key, *, label_override: str | None = None):
    lbl = re.sub(r"\s+", " ", fold(label_override if label_override is not None else row.get("label", ""))).strip()
    # Permit only the exact observed total label and its matching simple identity suffix (DA03-F01 / DA03-F03).
    if key == "TOTAL_ASSETS":
        return bool(
            re.fullmatch(
                r"tong (?:cong )?tai san(?:\s*[\(\{]\s*" + re.escape(row["code"]) + r"\s*=\s*100\s*\+\s*200\s*[\)\}])?",
                lbl,
            )
        )
    if key == "OPERATING_CASH_FLOW":
        lbl = re.sub(r"^(?:[ivx]+\.|[0-9]+[.)])\s*", "", lbl)
        return bool(
            re.fullmatch(
                r"luu chuyen tien thuan tu(?:\s*/\s*[\(\{]\s*su dung vao\s*[\)\}])?\s+hoat dong kinh doanh",
                lbl,
            )
        )
    return True


def _corroborate_code_anchor_with_body(
    words: list[dict[str, Any]],
    cand_x: float,
    cand_w: float,
    header_bottom: float,
    cols: list[dict[str, Any]],
    h_med: float,
    skew_slope: float,
) -> dict[str, Any]:
    """Independent structural corroboration for an OCR-corrupted code-column anchor:
    verifies >= 3 vertically aligned VAS row codes directly beneath cand_x AND
    >= 2 of those rows carrying valid label tokens (left) + numeric amounts (right)."""
    code_cx = cand_x + cand_w / 2.0
    code_tol = max(h_med * 0.9, cand_w * 0.6)
    col_x0 = cols[0]["x0"] - 1.5 * h_med
    col_x1 = cols[-1]["x1"] + max(2.0 * h_med, 120.0)
    below_codes = [
        t for t in words
        if t["y"] > header_bottom
        and abs(cx(t) - code_cx) <= code_tol
        and _ROW_CODE_RE.fullmatch(t["text"])
    ]
    below_codes.sort(key=lambda t: t["y"])
    distinct_codes = {t["text"] for t in below_codes}
    rows_with_numeric_and_label = 0
    for c_tok in below_codes:
        row_toks = [
            t for t in words
            if _overlap_deskewed(c_tok, t, skew_slope) >= 0.50
            and abs((cy(t) - cy(c_tok)) - skew_slope * (cx(t) - cx(c_tok))) <= 0.65 * max(c_tok["h"], t["h"])
        ]
        has_lbl = any(t["x"] + t["w"] < cand_x - 0.25 * code_tol and re.search(r"[a-z]", fold(t["text"])) for t in row_toks)
        has_num = any(t["x"] >= col_x0 and t["x"] + t["w"] <= col_x1 and parse(t["text"]) is not None for t in row_toks)
        if has_lbl and has_num:
            rows_with_numeric_and_label += 1
    return {
        "corroborated": len(distinct_codes) >= 3 and rows_with_numeric_and_label >= 2,
        "aligned_code_count": len(distinct_codes),
        "corroborated_numeric_row_count": rows_with_numeric_and_label,
    }


def _find_code_anchor(
    words: list[dict[str, Any]],
    header_y_ref: float,
    h_med: float,
    max_x: float,
    *,
    cols: list[dict[str, Any]] | None = None,
    skew_slope: float = 0.0,
) -> dict[str, Any] | None:
    """Locate 'Mã số' anchor either on 1 line or 2 stacked lines to the left of value columns.

    Falls back to multi-signal corroborated recovery ONLY when exact match is absent and
    >= 3 vertically aligned VAS codes + >= 2 coded numeric rows directly corroborate the column.
    """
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
                    "normalization": None,
                }
            )

    # 2. Adjacent single-line "Mã" + "số"
    for a in in_band:
        if _clean_tok(a["text"]) != "ma":
            continue
        same_row = sorted(
            (t for t in in_band if t["id"] != a["id"] and _overlap_deskewed(a, t, skew_slope) >= 0.45 and t["x"] >= a["x"]),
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
                        "code": dict(
                            id=a["id"],
                            text=f"{a['text']} {b['text']}",
                            x=x0,
                            y=y0,
                            w=x1 - x0,
                            h=y1 - y0,
                            conf=min(a["conf"], b["conf"]),
                        ),
                        "sub": b,
                        "x": x0,
                        "y": y0,
                        "w": x1 - x0,
                        "h": y1 - y0,
                        "normalization": None,
                    }
                )
                break

    # 3. Two-line stacked "Mã" above "số" (must genuinely sit on a lower line, not 1px skewed side-by-side)
    for a in in_band:
        if _clean_tok(a["text"]) != "ma":
            continue
        below = [
            t for t in in_band
            if t["id"] != a["id"]
            and _clean_tok(t["text"]) == "so"
            and _overlap_deskewed(a, t, skew_slope) < 0.45
            and 0.55 * h_med <= cy(t) - cy(a) < 2.8 * h_med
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
                    "normalization": None,
                }
            )

    if len(candidates) == 1:
        return candidates[0]
    if len(candidates) > 1:
        return None

    # 4. Multi-signal corroborated OCR-noisy code-anchor recovery (ONLY when exact match absent & cols known)
    if not cols:
        return None
    header_bottom = max(c["y1"] for c in cols)
    min_left_x = min((t["x"] for t in in_band), default=0.0)
    noisy_cands: list[dict[str, Any]] = []

    # 4a. Stacked exact "Mã" above OCR-corrupted short 2-3 char token (e.g., "$0", "s0", "50")
    for a in in_band:
        if _clean_tok(a["text"]) != "ma":
            continue
        below_noisy = [
            t for t in in_band
            if t["id"] != a["id"]
            and 1 <= len(t["text"]) <= 3
            and re.fullmatch(r"[\$s5][o0]", fold(t["text"]))
            and _overlap_deskewed(a, t, skew_slope) < 0.45
            and 0.55 * h_med <= cy(t) - cy(a) < 2.8 * h_med
            and abs(cx(t) - cx(a)) <= 1.8 * h_med
        ]
        if len(below_noisy) == 1:
            b = below_noisy[0]
            x0, y0 = min(a["x"], b["x"]), min(a["y"], b["y"])
            x1, y1 = max(a["x"] + a["w"], b["x"] + b["w"]), max(a["y"] + a["h"], b["y"] + b["h"])
            corr = _corroborate_code_anchor_with_body(words, x0, x1 - x0, max(header_bottom, y1), cols, h_med, skew_slope)
            if corr["corroborated"]:
                noisy_cands.append({
                    "layout": "MULTI_LINE_CORROBORATED",
                    "tokens": [a, b],
                    "code": a,
                    "sub": b,
                    "x": x0,
                    "y": y0,
                    "w": x1 - x0,
                    "h": y1 - y0,
                    "normalization": {
                        "target": "CODE_ANCHOR",
                        "rule": "MULTI_SIGNAL_STACKED_MA_SO_OCR",
                        "raw": f"{a['text']} {b['text']}",
                        "normalized": "ma so",
                        "token_ids": [a["id"], b["id"]],
                        "conf": min(a["conf"], b["conf"]),
                        "signals": [
                            "EXACT_MA_PREFIX",
                            "STACKED_BELOW_GEOMETRY",
                            "VERTICAL_VAS_CODE_ALIGNMENT",
                            "CODED_NUMERIC_BODY_ROWS",
                        ],
                        "corroboration": corr,
                    },
                })

    # 4b. Single OCR-corrupted "Mã số" token (e.g., "Misi", "Mas0") corroborated by vertical VAS codes
    if not noisy_cands:
        for t in in_band:
            ft = _clean_tok(t["text"])
            if not (3 <= len(ft) <= 6) or ft in ("tm", "chi", "tieu", "tai", "san", "von", "quy", "nam"):
                continue
            if not ft.startswith("m") or _levenshtein(ft, "maso") > 2:
                continue
            # Must sit clearly to the right of the left label column
            if t["x"] <= min_left_x + 3.0 * h_med:
                continue
            corr = _corroborate_code_anchor_with_body(
                words, t["x"], t["w"], max(header_bottom, t["y"] + t["h"]), cols, h_med, skew_slope
            )
            if corr["corroborated"]:
                noisy_cands.append({
                    "layout": "SINGLE_LINE_CORROBORATED",
                    "tokens": [t],
                    "code": t,
                    "sub": t,
                    "x": t["x"],
                    "y": t["y"],
                    "w": t["w"],
                    "h": t["h"],
                    "normalization": {
                        "target": "CODE_ANCHOR",
                        "rule": "MULTI_SIGNAL_SINGLE_MASO_OCR",
                        "raw": t["text"],
                        "normalized": "ma so",
                        "token_ids": [t["id"]],
                        "conf": t["conf"],
                        "signals": [
                            "LEXICAL_M_PREFIX_DIST_LE_2",
                            "LEFT_OF_VALUE_COLUMNS_GEOMETRY",
                            "VERTICAL_VAS_CODE_ALIGNMENT",
                            "CODED_NUMERIC_BODY_ROWS",
                        ],
                        "corroboration": corr,
                    },
                })

    if len(noisy_cands) == 1:
        return noisy_cands[0]
    return None


def _find_note_anchor(
    words: list[dict[str, Any]],
    header_y_ref: float,
    h_med: float,
    code_right: float,
    first_col_left: float,
    *,
    skew_slope: float = 0.0,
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
        layout = "SINGLE_LINE" if thuyet and _overlap_deskewed(thuyet[0], m, skew_slope) >= 0.45 else "MULTI_LINE"
        return {"layout": layout, "tokens": toks, "note": m, "x": x0, "y": y0, "w": x1 - x0, "h": y1 - y0}

    return None


def _match_merged_leaf_at(ln: list[dict[str, Any]], idx: int, used_ids: set[int]) -> tuple[str, str, list[dict[str, Any]], str, list[dict[str, Any]], dict[str, Any]] | None:
    """Match a whitespace-merged or stacked-diacritic-doubled Vietnamese leaf column phrase
    (e.g., 'SÓCUÓIQUÝ' -> 'so cuoi quy', 'SÓ' + 'ĐÀẦUNĂM' -> 'so dau nam').

    Never accepted on text alone — caller MUST corroborate via multi-signal body alignment!
    """
    t = ln[idx]
    if t["id"] in used_ids:
        return None
    ft = re.sub(r"[^a-z0-9]", "", _clean_tok(t["text"]))
    # Case 1: Single merged token matching exact concatenated canonical phrase (e.g., SÓCUÓIQUÝ -> socuoiquy)
    if ft in _MERGED_LEAF_MAP:
        role, family, phrase = _MERGED_LEAF_MAP[ft]
        norm_rec = {
            "target": "LEAF_COLUMN",
            "role": role,
            "rule": "VN_MERGED_LEAF_EXACT_CONCAT",
            "raw": t["text"],
            "normalized": " ".join(phrase),
            "token_ids": [t["id"]],
            "conf": t["conf"],
        }
        return role, family, [t], t["text"], [t], norm_rec

    # Case 2: Optional prefix "so" + merged/diacritic-doubled tail (e.g., "SÓ" + "ĐÀẦUNĂM" -> so + daunam)
    if ft == "so" and idx + 1 < len(ln) and ln[idx + 1]["id"] not in used_ids:
        nxt = ln[idx + 1]
        h_ref = median([t["h"], nxt["h"]])
        gap = nxt["x"] - (t["x"] + t["w"])
        if -0.2 * h_ref <= gap <= 2.2 * h_ref:
            fn = re.sub(r"[^a-z0-9]", "", _clean_tok(nxt["text"]))
            fn_dedup = _collapse_ocr_double_vowels(fn)
            cand_key = f"so{fn}" if f"so{fn}" in _MERGED_LEAF_MAP else (f"so{fn_dedup}" if f"so{fn_dedup}" in _MERGED_LEAF_MAP else None)
            if cand_key:
                role, family, phrase = _MERGED_LEAF_MAP[cand_key]
                rule = "VN_MERGED_LEAF_PREFIX_PLUS_CONCAT" if cand_key == f"so{fn}" else "VN_MERGED_LEAF_OCR_DOUBLE_VOWEL"
                norm_rec = {
                    "target": "LEAF_COLUMN",
                    "role": role,
                    "rule": rule,
                    "raw": f"{t['text']} {nxt['text']}",
                    "normalized": " ".join(phrase),
                    "token_ids": [t["id"], nxt["id"]],
                    "conf": min(t["conf"], nxt["conf"]),
                }
                # Core discriminating token is the tail (`nxt`), never just optional prefix `so`
                return role, family, [t, nxt], f"{t['text']} {nxt['text']}", [nxt], norm_rec

    # Case 3: Single merged token with stacked-diacritic double vowel (e.g., SÓĐÀẦUNĂM -> sodaunam)
    ft_dedup = _collapse_ocr_double_vowels(ft)
    if ft_dedup != ft and ft_dedup in _MERGED_LEAF_MAP:
        role, family, phrase = _MERGED_LEAF_MAP[ft_dedup]
        norm_rec = {
            "target": "LEAF_COLUMN",
            "role": role,
            "rule": "VN_MERGED_LEAF_OCR_DOUBLE_VOWEL",
            "raw": t["text"],
            "normalized": " ".join(phrase),
            "token_ids": [t["id"]],
            "conf": t["conf"],
        }
        return role, family, [t], t["text"], [t], norm_rec
    return None


def _corroborate_noisy_leaf_columns(
    words: list[dict[str, Any]],
    cols: list[dict[str, Any]],
    skew_slope: float,
) -> dict[str, Any]:
    """Multi-signal structural corroboration required whenever ANY leaf column used OCR normalization.

    Verifies that directly beneath the proposed leaf columns there exist >= 2 distinct rows
    carrying BOTH valid VAS row codes to the left AND valid numeric amounts inside each proposed column.
    """
    h_med = median(t["h"] for c in cols for t in c["tokens"])
    header_bottom = max(c["y1"] for c in cols)
    first_left = cols[0]["x0"]
    col_centers = [(c["x0"] + c["x1"]) / 2.0 for c in cols]
    avg_step = (col_centers[-1] - col_centers[0]) / max(1, len(cols) - 1)
    bounds: list[tuple[float, float]] = []
    for idx, c in enumerate(cols):
        c_l = (first_left - avg_step * 0.40) if idx == 0 else (col_centers[idx - 1] + col_centers[idx]) / 2.0
        c_r = (cols[-1]["x1"] + max(1.5 * h_med, avg_step * 0.35)) if idx == len(cols) - 1 else (col_centers[idx] + col_centers[idx + 1]) / 2.0
        bounds.append((c_l, c_r))

    below_codes = [
        t for t in words
        if t["y"] > header_bottom
        and t["x"] + t["w"] < first_left
        and _ROW_CODE_RE.fullmatch(t["text"])
    ]
    per_col_hits = [0] * len(cols)
    corroborated_rows = 0
    for c_tok in below_codes:
        row_toks = [
            t for t in words
            if _overlap_deskewed(c_tok, t, skew_slope) >= 0.50
            and abs((cy(t) - cy(c_tok)) - skew_slope * (cx(t) - cx(c_tok))) <= 0.65 * max(c_tok["h"], t["h"])
        ]
        hit_this_row = 0
        for idx, (bl, br) in enumerate(bounds):
            if any(t["x"] >= bl and (t["x"] + t["w"]) <= br and parse(t["text"]) is not None for t in row_toks):
                per_col_hits[idx] += 1
                hit_this_row += 1
        if hit_this_row >= 2:
            corroborated_rows += 1

    ok = corroborated_rows >= 2 and all(cnt >= 2 for cnt in per_col_hits)
    return {
        "corroborated": ok,
        "corroborated_rows": corroborated_rows,
        "per_col_numeric_hits": per_col_hits,
    }


def _detect_leaf_columns(
    words: list[dict[str, Any]],
    *,
    skew_slope: float = 0.0,
) -> tuple[list[dict[str, Any]], str | None, list[dict[str, Any]]]:
    """Find leaf value-column headers (phrase-based, date-based, or multi-signal corroborated merged phrases)."""
    lines = _group_lines(words, skew_slope=skew_slope)
    best_cols: list[dict[str, Any]] = []
    best_score = -1
    best_norms: list[dict[str, Any]] = []

    for ln in lines:
        used_ids: set[int] = set()
        cols: list[dict[str, Any]] = []
        line_norms: list[dict[str, Any]] = []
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
                        h_ref = median(t["h"] for t in seg)
                        gaps_ok = all(
                            seg[k + 1]["x"] - (seg[k]["x"] + seg[k]["w"]) <= 2.2 * h_ref
                            for k in range(plen - 1)
                        )
                        if gaps_ok:
                            # Core discriminating tokens: drop optional leading "so" ONLY for 3-token
                            # Balance Sheet phrases ("so cuoi quy" -> core ["cuoi","quy"]) because
                            # ["cuoi","quy"] is itself a complete canonical _LEAF_PHRASES entry.
                            core_toks = seg[1:] if (len(phrase) == 3 and phrase[0] == "so") else seg
                            matched = (role, family, seg, " ".join(t["text"] for t in seg), core_toks, None)
                            break
            if matched is None:
                merged_hit = _match_merged_leaf_at(ln, i, used_ids)
                if merged_hit is not None:
                    matched = merged_hit
            if matched:
                role, family, seg, label, core_toks, norm_rec = matched
                for t in seg:
                    used_ids.add(t["id"])
                if norm_rec is not None:
                    line_norms.append(norm_rec)
                cols.append(
                    {
                        "base_role": role,
                        "role": role,
                        "family": family,
                        "tokens": seg,
                        "core_tokens": core_toks,
                        "label": label,
                        "x0": min(t["x"] for t in seg),
                        "x1": max(t["x"] + t["w"] for t in seg),
                        "y0": min(t["y"] for t in seg),
                        "y1": max(t["y"] + t["h"] for t in seg),
                        "period_date": None,
                        "used_normalization": norm_rec is not None,
                    }
                )
                i += len(seg)
            else:
                # Explicit comparative year leaf column: "Năm YYYY" (e.g., Năm 2026 | Năm 2025).
                # Exclude wrapped 3-line full-date cells where "ngày DD tháng MM" sits directly above "năm YYYY"
                # (those multi-line bordered date headers are handled by the bordered grid engine).
                yr_matched = False
                if i + 2 <= n and ln[i]["id"] not in used_ids and ln[i + 1]["id"] not in used_ids:
                    if _clean_tok(ln[i]["text"]) == "nam" and re.fullmatch(r"20\d{2}", _clean_tok(ln[i + 1]["text"])):
                        seg = ln[i:i + 2]
                        h_ref = median(t["h"] for t in seg)
                        sx0 = min(t["x"] for t in seg)
                        sx1 = max(t["x"] + t["w"] for t in seg)
                        sy0 = min(t["y"] for t in seg)
                        above_date_frag = any(
                            sy0 - 2.4 * h_ref <= cy(w) < sy0
                            and w["x"] + w["w"] >= sx0 - 1.5 * h_ref
                            and w["x"] <= sx1 + 1.5 * h_ref
                            and _clean_tok(w["text"]) in ("thang", "ngay")
                            for w in words
                        )
                        same_line_date_prefix = (
                            i >= 2
                            and _clean_tok(ln[i - 2]["text"]) == "thang"
                            and re.fullmatch(r"\d{1,2}", _clean_tok(ln[i - 1]["text"]))
                        )
                        if not above_date_frag and not same_line_date_prefix and seg[1]["x"] - (seg[0]["x"] + seg[0]["w"]) <= 2.2 * h_ref:
                            yr_val = int(_clean_tok(seg[1]["text"]))
                            for t in seg:
                                used_ids.add(t["id"])
                            cols.append(
                                {
                                    "base_role": "YEAR",
                                    "role": "YEAR",
                                    "family": "YEAR",
                                    "tokens": seg,
                                    "core_tokens": seg,
                                    "label": " ".join(t["text"] for t in seg),
                                    "x0": sx0,
                                    "x1": sx1,
                                    "y0": sy0,
                                    "y1": max(t["y"] + t["h"] for t in seg),
                                    "period_date": None,
                                    "column_year": yr_val,
                                    "used_normalization": False,
                                }
                            )
                            i += 2
                            yr_matched = True
                if not yr_matched:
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
                                "core_tokens": [t],
                                "label": t["text"],
                                "x0": t["x"],
                                "x1": t["x"] + t["w"],
                                "y0": t["y"],
                                "y1": t["y"] + t["h"],
                                "period_date": dt,
                                "used_normalization": False,
                            }
                        )
                    i += 1

        if len(cols) >= 2:
            # A cumulative parent label contains "dau nam" / "cuoi quy" (or OCR "lay/livy ke tu dau nam")
            # — those substrings do NOT constitute balance-sheet leaf columns (DA03-F04).
            line_fold = fold(" ".join(t["text"] for t in ln))
            if (
                "luy ke" in line_fold
                or re.search(r"\bl[a-z]{1,4}\s+ke\s+tu\s+dau\s+nam\b", line_fold)
            ) and all(c["family"] == "BALANCE_SHEET" for c in cols):
                continue

            # If ANY column on this candidate header line used OCR normalization, require
            # independent multi-signal corroboration from coded numeric rows below!
            if any(c.get("used_normalization") for c in cols):
                cols_sorted_tmp = sorted(cols, key=lambda c: c["x0"])
                corr = _corroborate_noisy_leaf_columns(words, cols_sorted_tmp, skew_slope)
                if not corr["corroborated"]:
                    continue
                for nr in line_norms:
                    nr["signals"] = [
                        "SEMANTIC_MERGED_DECOMPOSITION",
                        "HORIZONTAL_COLUMN_PAIR_GEOMETRY",
                        "VERTICAL_CODED_NUMERIC_ALIGNMENT",
                    ]
                    nr["corroboration"] = corr

            exact_phrase_cnt = sum(1 for c in cols if c["family"] != "DATE" and not c.get("used_normalization"))
            phrase_cnt = sum(1 for c in cols if c["family"] != "DATE")
            # For 2-line comparative flow date-range headers ('Từ ngày 01/01/YYYY' above 'đến ngày 30/09/YYYY'),
            # prefer the closing/end-date row ('đến ngày') over the opening/start-date row ('từ ngày').
            end_date_bonus = 0
            if all(c["family"] == "DATE" for c in cols):
                if re.search(r"\bden\b(?:\s+\S+){0,2}\s+\bngay\b", line_fold):
                    end_date_bonus = 5
                elif re.search(r"\bt[ui]r?\s+ngay\b", line_fold):
                    end_date_bonus = -1
            score = exact_phrase_cnt * 15 + phrase_cnt * 10 + len(cols) + end_date_bonus
            if score > best_score:
                best_score = score
                best_cols = cols
                best_norms = line_norms

    if len(best_cols) < 2:
        return [], "HEADER_UNRESOLVED", []

    best_cols.sort(key=lambda c: c["x0"])

    # If date-based columns (exact 2 distinct dates):
    # Distinguish flow-period range columns ('Từ ngày ... / đến ngày DD/MM/YYYY') from
    # balance-sheet point-in-time columns ('30/09/2026 | 31/12/2025').
    if all(c["family"] == "DATE" for c in best_cols):
        if len(best_cols) != 2:
            return [], "HEADER_AMBIGUOUS_DATE_COLUMNS", []
        d0, d1 = best_cols[0]["period_date"], best_cols[1]["period_date"]
        if d0 == d1:
            return [], "HEADER_AMBIGUOUS_DUPLICATE_PERIOD", []
        # Check if the date header line itself (or line directly above) declares 'đến ngày' / 'từ ngày'
        h_ref_dt = median(t["h"] for c in best_cols for t in c["tokens"])
        dt_y0 = min(c["y0"] for c in best_cols)
        dt_y1 = max(c["y1"] for c in best_cols)
        dt_x0 = best_cols[0]["x0"] - 8.0 * h_ref_dt
        near_range_toks = sorted(
            (
                w for w in words
                if dt_y0 - 2.6 * h_ref_dt <= cy(w) <= dt_y1 + 2.6 * h_ref_dt
                and w["x"] >= dt_x0
            ),
            key=lambda w: (w["y"], w["x"]),
        )
        near_joined = " ".join(_clean_tok(w["text"]) for w in near_range_toks)
        is_flow_date_range_cols = bool(re.search(r"\bden\b(?:\s+\S+){0,2}\s+\bngay\b", near_joined))
        if is_flow_date_range_cols:
            if d0 > d1:
                best_cols[0]["base_role"] = best_cols[0]["role"] = "CURRENT"
                best_cols[1]["base_role"] = best_cols[1]["role"] = "PRIOR"
            else:
                best_cols[0]["base_role"] = best_cols[0]["role"] = "PRIOR"
                best_cols[1]["base_role"] = best_cols[1]["role"] = "CURRENT"
            best_cols[0]["family"] = best_cols[1]["family"] = "FLOW"
            best_cols[0]["column_year"] = d0.year
            best_cols[1]["column_year"] = d1.year
        else:
            if d0 > d1:
                best_cols[0]["base_role"] = best_cols[0]["role"] = "CLOSE"
                best_cols[1]["base_role"] = best_cols[1]["role"] = "OPEN"
            else:
                best_cols[0]["base_role"] = best_cols[0]["role"] = "OPEN"
                best_cols[1]["base_role"] = best_cols[1]["role"] = "CLOSE"
            best_cols[0]["family"] = best_cols[1]["family"] = "BALANCE_SHEET"

    # If explicit comparative year columns (2 or 4 columns of 'Năm YYYY'):
    # Every adjacent pair must be consecutive years (|y0 - y1| == 1); higher year = CURRENT, lower = PRIOR.
    if all(c["family"] == "YEAR" for c in best_cols):
        if len(best_cols) not in (2, 4):
            return [], "HEADER_UNSUPPORTED_COLUMN_COUNT", []
        pair_years: list[tuple[int, int]] = []
        for idx in range(0, len(best_cols), 2):
            c0, c1 = best_cols[idx], best_cols[idx + 1]
            y0, y1 = c0["column_year"], c1["column_year"]
            if abs(y0 - y1) != 1:
                return [], "HEADER_AMBIGUOUS_DUPLICATE_PERIOD", []
            if y0 > y1:
                c0["base_role"] = c0["role"] = "CURRENT"
                c1["base_role"] = c1["role"] = "PRIOR"
                pair_years.append((y0, y1))
            else:
                c0["base_role"] = c0["role"] = "PRIOR"
                c1["base_role"] = c1["role"] = "CURRENT"
                pair_years.append((y1, y0))
            c0["family"] = c1["family"] = "FLOW"
        if len(pair_years) == 2 and pair_years[0] != pair_years[1]:
            return [], "HEADER_AMBIGUOUS_PERIOD_TIERS", []

    # Filter out mixed stray date tokens if phrase columns exist
    if any(c["family"] != "DATE" for c in best_cols):
        best_cols = [c for c in best_cols if c["family"] != "DATE"]
        if len(best_cols) < 2:
            return [], "HEADER_UNRESOLVED", []

    fams = {c["family"] for c in best_cols}
    if len(fams) != 1:
        return [], "HEADER_MIXED_COLUMN_FAMILIES", []

    # Check multi-tier parent headers directly above leaf columns
    h_med = median(t["h"] for c in best_cols for t in c["tokens"])
    leaf_y_top = min(c["y0"] for c in best_cols)
    parent_band = [
        t for t in words
        if leaf_y_top - 4.0 * h_med <= cy(t) < leaf_y_top - 0.1 * h_med
        and t["x"] + t["w"] >= best_cols[0]["x0"] - 2.0 * h_med
    ]
    parent_lines = _group_lines(parent_band, skew_slope=skew_slope)

    def _find_parent_tier_groups() -> list[dict[str, Any]]:
        groups: list[dict[str, Any]] = []
        for pln in parent_lines:
            segs: list[list[dict[str, Any]]] = []
            for t in pln:
                if not segs or (t["x"] - (segs[-1][-1]["x"] + segs[-1][-1]["w"])) > 2.2 * h_med:
                    segs.append([t])
                else:
                    segs[-1].append(t)
            for seg in segs:
                raw_t = " ".join(t["text"] for t in seg)
                fld_t = fold(raw_t)
                tier = None
                norm_label = None
                norm_rec = None
                if "luy ke" in fld_t:
                    tier = "YTD"
                elif re.search(r"\b(l[a-z]{1,4})\s+ke\s+tu\s+dau\s+nam\b", fld_t):
                    # Multi-signal YTD parent prefix recovery: requires exact "ke tu dau nam"
                    # suffix + leading l-prefixed short OCR word (e.g., Lay/Livy) directly above FLOW leaf pair.
                    tier = "YTD"
                    norm_label = re.sub(r"\b(l[a-z]{1,4})(\s+ke\s+tu\s+dau\s+nam)\b", r"luy\2", fld_t)
                    norm_rec = {
                        "target": "PARENT_TIER",
                        "tier": "YTD",
                        "rule": "VN_YTD_PARENT_EXACT_SUFFIX_OCR_PREFIX",
                        "raw": raw_t,
                        "normalized": norm_label,
                        "token_ids": [t["id"] for t in seg],
                        "min_conf": min(t["conf"] for t in seg),
                        "signals": [
                            "EXACT_KE_TU_DAU_NAM_SUFFIX",
                            "ABOVE_FLOW_LEAF_PAIR_GEOMETRY",
                        ],
                    }
                elif re.search(r"\b(6 thang|sau thang|ban nien)\b", fld_t):
                    tier = "SEMI_ANNUAL"
                elif re.search(r"\bquy\s*(i|ii|iii|iv|1|2|3|4|nay)\b", fld_t) and "cuoi quy" not in fld_t:
                    tier = "QUARTER"
                if tier:
                    groups.append(
                        {
                            "tier": tier,
                            "label": raw_t,
                            "normalized_label": norm_label,
                            "normalization": norm_rec,
                            "tokens": seg,
                            "x0": min(t["x"] for t in seg),
                            "x1": max(t["x"] + t["w"] for t in seg),
                            "cx": (min(t["x"] for t in seg) + max(t["x"] + t["w"] for t in seg)) / 2,
                        }
                    )
        return groups

    parent_groups = _find_parent_tier_groups()

    if len(best_cols) == 2:
        roles = [c["base_role"] for c in best_cols]
        if set(roles) not in ({"CLOSE", "OPEN"}, {"CURRENT", "PRIOR"}):
            return [], "HEADER_AMBIGUOUS_DUPLICATE_PERIOD", []
        if len(parent_groups) == 1 and set(roles) == {"CURRENT", "PRIOR"}:
            pg = parent_groups[0]
            pair_left, pair_right = best_cols[0]["x0"], best_cols[1]["x1"]
            if pair_left - 2.0 * h_med <= pg["cx"] <= pair_right + 2.0 * h_med:
                if pg.get("normalization"):
                    best_norms.append(pg["normalization"])
                for c in best_cols:
                    c["parent_tier"] = pg["tier"]
                    c["parent_label"] = pg["label"]
                    c["parent_normalized_label"] = pg.get("normalized_label")
                    c["parent_tokens"] = pg["tokens"]
                    c["role"] = f"{pg['tier']}_{c['base_role']}"
                    c["label"] = f"{pg['label']} - {c['label']}"
    elif len(best_cols) == 4:
        p1_roles = {best_cols[0]["base_role"], best_cols[1]["base_role"]}
        p2_roles = {best_cols[2]["base_role"], best_cols[3]["base_role"]}
        if p1_roles != {"CURRENT", "PRIOR"} or p2_roles != {"CURRENT", "PRIOR"}:
            return [], "HEADER_AMBIGUOUS_PERIOD_TIERS", []
        pair_spans = [
            (best_cols[0]["x0"], best_cols[1]["x1"], [best_cols[0], best_cols[1]]),
            (best_cols[2]["x0"], best_cols[3]["x1"], [best_cols[2], best_cols[3]]),
        ]
        assigned_tiers: list[str] = []
        for x_l, x_r, pair_cols in pair_spans:
            hits = [pg for pg in parent_groups if x_l - 2.0 * h_med <= pg["cx"] <= x_r + 2.0 * h_med]
            if len(hits) != 1:
                return [], "HEADER_AMBIGUOUS_PERIOD_TIERS", []
            pg = hits[0]
            assigned_tiers.append(pg["tier"])
            if pg.get("normalization"):
                best_norms.append(pg["normalization"])
            for c in pair_cols:
                c["parent_tier"] = pg["tier"]
                c["parent_label"] = pg["label"]
                c["parent_normalized_label"] = pg.get("normalized_label")
                c["parent_tokens"] = pg["tokens"]
                c["role"] = f"{pg['tier']}_{c['base_role']}"
                c["label"] = f"{pg['label']} - {c['label']}"
        if len(set(assigned_tiers)) != 2:
            return [], "HEADER_AMBIGUOUS_DUPLICATE_PERIOD", []
        if set(assigned_tiers) == {"QUARTER", "YTD"}:
            for c in best_cols:
                if c.get("parent_tier") == "YTD":
                    c["has_sibling_quarter_tier"] = True
    else:
        return [], "HEADER_UNSUPPORTED_COLUMN_COUNT", []

    return best_cols, None, best_norms


def header(words: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Detect Vietnamese BCTC table header (single-tier or multi-tier, 1-line or 2-line Mã số, TM/full/absent Note)."""
    res, _ = _detect_header_with_reason(words)
    return res


def _refine_column_bounds_from_geometry(
    words: list[dict[str, Any]],
    cols: list[dict[str, Any]],
    left_guard: float,
    header_bottom: float,
    h_med: float,
    default_bounds: list[tuple[float, float]],
    *,
    skew_slope: float = 0.0,
) -> tuple[list[tuple[float, float]], dict[str, Any]]:
    """Refine numeric column boundaries using right-aligned numeric clustering and whitespace valleys.

    Solves left-edge clipping on right-aligned borderless tables where a narrow right-aligned header
    (e.g., 'Số cuối kỳ') sits to the right of wide 13–15 digit numbers below it, while failing closed
    to `default_bounds` whenever clusters are sparse (< 2 tokens/col), overlapping, or ambiguous
    (so single-row straddling tokens remain strictly rejected).
    """
    k = len(cols)
    if k < 2:
        return default_bounds, {"mode": "HEADER_MIDPOINT_DEFAULT", "reason": "COL_COUNT_LT_2"}

    col_centers = [(c["x0"] + c["x1"]) / 2.0 for c in cols]
    min_step = min(col_centers[i + 1] - col_centers[i] for i in range(k - 1))
    if min_step <= 0:
        return default_bounds, {"mode": "HEADER_MIDPOINT_DEFAULT", "reason": "NON_MONOTONIC_COLS"}

    # Collect genuine multi-digit formatted numeric tokens below header and right of left_guard.
    # Exclude small 1-3 digit row/note codes by requiring thousands separator or >= 4 digits.
    num_toks = [
        t for t in words
        if t["y"] > header_bottom
        and t["x"] > left_guard
        and parse(t["text"]) is not None
        and (
            "." in t["text"]
            or "," in t["text"]
            or len(re.sub(r"[^0-9]", "", t["text"])) >= 4
        )
    ]
    if len(num_toks) < 2 * k:
        return default_bounds, {
            "mode": "HEADER_MIDPOINT_DEFAULT",
            "reason": "INSUFFICIENT_NUMERIC_TOKENS",
            "numeric_token_count": len(num_toks),
        }

    # 1D clustering on deskewed right edge x1 (tight right-alignment in accounting tables).
    # Tolerance is bounded strictly below a third of inter-column spacing so adjacent columns cannot merge.
    x1_tol = min(max(1.8 * h_med, 35.0), min_step * 0.28)

    def _x1_eff(t: dict[str, Any]) -> float:
        return (t["x"] + t["w"]) + skew_slope * (cy(t) - header_bottom)

    ordered = sorted(num_toks, key=_x1_eff)
    clusters: list[list[dict[str, Any]]] = []
    for t in ordered:
        xe = _x1_eff(t)
        if not clusters or (xe - _x1_eff(clusters[-1][0])) > x1_tol:
            clusters.append([t])
        else:
            clusters[-1].append(t)

    # Keep only corroborated vertical clusters (>= 2 numeric tokens each)
    strong = [cl for cl in clusters if len(cl) >= 2]
    if len(strong) != k:
        return default_bounds, {
            "mode": "HEADER_MIDPOINT_DEFAULT",
            "reason": "CLUSTER_COUNT_MISMATCH",
            "strong_cluster_count": len(strong),
            "expected_columns": k,
        }

    envelopes: list[dict[str, Any]] = []
    for idx, cl in enumerate(strong):
        min_x0 = min(t["x"] for t in cl)
        max_x1 = max(t["x"] + t["w"] for t in cl)
        med_x1 = median(t["x"] + t["w"] for t in cl)
        c = cols[idx]
        # Each cluster must geometrically align with its corresponding header column:
        # header interval [c.x0, c.x1] must overlap or sit within 0.35 * min_step of cluster envelope.
        if c["x1"] < min_x0 - min_step * 0.35 or c["x0"] > max_x1 + min_step * 0.35:
            return default_bounds, {
                "mode": "HEADER_MIDPOINT_DEFAULT",
                "reason": "CLUSTER_HEADER_MISALIGNED",
                "column_index": idx,
            }
        envelopes.append({
            "column_index": idx,
            "role": c["role"],
            "count": len(cl),
            "min_x0": min_x0,
            "max_x1": max_x1,
            "median_x1": round(med_x1, 1),
        })

    # Fail-closed separation check: strictly positive horizontal whitespace valleys between
    # left_guard -> col[0] and every adjacent pair col[i] -> col[i+1].
    min_valley = max(4.0, 0.15 * h_med)
    if envelopes[0]["min_x0"] - left_guard < min_valley:
        return default_bounds, {
            "mode": "HEADER_MIDPOINT_DEFAULT",
            "reason": "LEFT_GUARD_OVERLAP",
            "envelopes": envelopes,
        }
    for i in range(k - 1):
        if envelopes[i + 1]["min_x0"] - envelopes[i]["max_x1"] < min_valley:
            return default_bounds, {
                "mode": "HEADER_MIDPOINT_DEFAULT",
                "reason": "ADJACENT_CLUSTER_OVERLAP",
                "pair": [i, i + 1],
                "envelopes": envelopes,
            }

    # Build refined bounds respecting right-aligned accounting geometry:
    # Numbers are right-aligned and grow LEFTWARD on wider rows (including continuation pages),
    # so the inter-column split hugs col[i].max_x1 + bounded_pad rather than drifting rightward
    # when col[i+1] happens to contain narrower numbers on the header page.
    refined: list[tuple[float, float]] = []
    splits: list[float] = []
    for i in range(k - 1):
        gap = envelopes[i + 1]["min_x0"] - envelopes[i]["max_x1"]
        pad = min(0.45 * gap, max(0.6 * h_med, 14.0))
        splits.append(envelopes[i]["max_x1"] + pad)
    for i in range(k):
        if i == 0:
            # Never tighten past left_guard; expand leftward to protect wide numbers in col 0
            c_left = min(default_bounds[0][0], (left_guard + envelopes[0]["min_x0"]) / 2.0)
            c_left = max(left_guard + 1.0, c_left)
        else:
            c_left = splits[i - 1]
        if i == k - 1:
            c_right = max(default_bounds[-1][1], envelopes[-1]["max_x1"] + max(1.0 * h_med, 15.0))
        else:
            c_right = splits[i]
        if c_right <= c_left:
            return default_bounds, {"mode": "HEADER_MIDPOINT_DEFAULT", "reason": "INVALID_REFINED_SPAN"}
        refined.append((c_left, c_right))

    return refined, {
        "mode": "RIGHT_ALIGNED_CLUSTER_VALLEY",
        "numeric_token_count": len(num_toks),
        "x1_tolerance": round(x1_tol, 2),
        "envelopes": envelopes,
        "valleys": [[round(l, 1), round(r, 1)] for l, r in refined],
    }


def _detect_header_with_reason(
    words: list[dict[str, Any]],
    *,
    skew_slope: float | None = None,
) -> tuple[dict[str, Any] | None, str | None]:
    slope = _estimate_page_skew_slope(words) if skew_slope is None else skew_slope
    cols, err, norms = _detect_leaf_columns(words, skew_slope=slope)
    if err or not cols:
        return None, err or "HEADER_UNRESOLVED"

    h_med = median(t["h"] for c in cols for t in c["tokens"])
    header_y_ref = median((c["y0"] + c["y1"]) / 2 for c in cols)
    first_col_left = cols[0]["x0"]

    code_anc = _find_code_anchor(words, header_y_ref, h_med, first_col_left, cols=cols, skew_slope=slope)
    if code_anc is None:
        return None, "HEADER_CODE_ANCHOR_MISSING"
    if code_anc.get("normalization"):
        norms.append(code_anc["normalization"])

    code_right = code_anc["x"] + code_anc["w"]
    note_anc = _find_note_anchor(words, header_y_ref, h_med, code_right, first_col_left, skew_slope=slope)

    left_guard = (note_anc["x"] + note_anc["w"]) if note_anc is not None else code_right
    amount_left = (left_guard + first_col_left) / 2.0
    col_centers = [(c["x0"] + c["x1"]) / 2.0 for c in cols]
    avg_step = (col_centers[-1] - col_centers[0]) / max(1, len(cols) - 1)
    amount_right = cols[-1]["x1"] + max(1.5 * h_med, avg_step * 0.35)

    header_bottom = max(
        [c["y1"] for c in cols]
        + [code_anc["y"] + code_anc["h"]]
        + ([note_anc["y"] + note_anc["h"]] if note_anc else [])
    )

    default_bounds: list[tuple[float, float]] = []
    for idx in range(len(cols)):
        c_left = amount_left if idx == 0 else (col_centers[idx - 1] + col_centers[idx]) / 2.0
        c_right = amount_right if idx == len(cols) - 1 else (col_centers[idx] + col_centers[idx + 1]) / 2.0
        default_bounds.append((c_left, c_right))

    refined_bounds, col_geom = _refine_column_bounds_from_geometry(
        words, cols, left_guard, header_bottom, h_med, default_bounds, skew_slope=slope
    )
    amount_left = refined_bounds[0][0]
    amount_right = refined_bounds[-1][1]

    def _extract_column_explicit_date_range(col_obj, c_left_b, c_right_b):
        """Extract an explicit 2-line date range ('Từ ngày DD/MM/YYYY' above 'đến ngày DD/MM/YYYY')
        strictly confined within [c_left_b, c_right_b] of a FLOW CURRENT column. Fail-closed on any ambiguity."""
        if (
            col_obj.get("family") != "FLOW"
            or col_obj.get("role") != "CURRENT"
            or col_obj.get("period_date") is None
            or len(col_obj.get("core_tokens") or []) != 1
        ):
            return None
        end_tok = col_obj["core_tokens"][0]
        end_dt = col_obj["period_date"]
        if end_tok["x"] < c_left_b or (end_tok["x"] + end_tok["w"]) > c_right_b:
            return None

        def _in_col_strict(tok):
            return tok["x"] >= c_left_b and (tok["x"] + tok["w"]) <= c_right_b

        # 1) Find explicit 'đến' + 'ngày' on the SAME line immediately left of end_tok within this column
        end_line_left = sorted(
            (
                w for w in words
                if w["id"] != end_tok["id"]
                and _in_col_strict(w)
                and abs(cy(w) - cy(end_tok)) <= 0.75 * h_med
                and (w["x"] + w["w"]) <= end_tok["x"] + 0.5 * h_med
            ),
            key=lambda w: w["x"],
        )
        den_tok = end_ngay_tok = None
        for idx_w in range(len(end_line_left) - 1, -1, -1):
            cl = _clean_tok(end_line_left[idx_w]["text"])
            if end_ngay_tok is None and cl == "ngay":
                end_ngay_tok = end_line_left[idx_w]
            elif end_ngay_tok is not None and cl == "den":
                den_tok = end_line_left[idx_w]
                break
        if den_tok is None or end_ngay_tok is None:
            return None

        # 2) Find UNIQUE full 4-digit start date directly above end_tok strictly within [c_left_b, c_right_b]
        upper_band = [
            w for w in words
            if _in_col_strict(w)
            and (col_obj["y0"] - 2.6 * h_med) <= cy(w) < (col_obj["y0"] - 0.3 * h_med)
        ]
        start_date_hits = []
        for w in upper_band:
            dt_cand = _parse_date_token(w["text"])
            if dt_cand is not None:
                start_date_hits.append((dt_cand, w))
        if len(start_date_hits) != 1:
            return None
        start_dt, start_tok = start_date_hits[0]
        if start_dt >= end_dt:
            return None

        # 3) Find explicit 'từ' + 'ngày' on the SAME line immediately left of start_tok within this column
        start_line_left = sorted(
            (
                w for w in upper_band
                if w["id"] != start_tok["id"]
                and abs(cy(w) - cy(start_tok)) <= 0.75 * h_med
                and (w["x"] + w["w"]) <= start_tok["x"] + 0.5 * h_med
            ),
            key=lambda w: w["x"],
        )
        tu_tok = start_ngay_tok = None
        for idx_w in range(len(start_line_left) - 1, -1, -1):
            cl = _clean_tok(start_line_left[idx_w]["text"])
            if start_ngay_tok is None and cl == "ngay":
                start_ngay_tok = start_line_left[idx_w]
            elif start_ngay_tok is not None and cl == "tu":
                tu_tok = start_line_left[idx_w]
                break
        if tu_tok is None or start_ngay_tok is None:
            return None

        return {
            "start": start_dt.isoformat(),
            "end": end_dt.isoformat(),
            "tokens": [tu_tok, start_ngay_tok, start_tok, den_tok, end_ngay_tok, end_tok],
        }

    columns_meta: list[dict[str, Any]] = []
    for idx, c in enumerate(cols):
        c_left, c_right = refined_bounds[idx]
        col_rng = _extract_column_explicit_date_range(c, c_left, c_right)
        columns_meta.append(
            {
                "role": c["role"],
                "base_role": c["base_role"],
                "family": c["family"],
                "label": c["label"],
                "parent_tier": c.get("parent_tier"),
                "parent_label": c.get("parent_label"),
                "parent_normalized_label": c.get("parent_normalized_label"),
                "parent_tokens": c.get("parent_tokens", []),
                "has_sibling_quarter_tier": bool(c.get("has_sibling_quarter_tier", False)),
                "period_date": c["period_date"].isoformat() if c.get("period_date") else None,
                "column_period_start": col_rng["start"] if col_rng else None,
                "column_period_end": col_rng["end"] if col_rng else None,
                "column_period_range_tokens": col_rng["tokens"] if col_rng else [],
                "column_year": c.get("column_year"),
                "left": c_left,
                "right": c_right,
                "center": col_centers[idx],
                "tokens": c["tokens"],
                "core_tokens": c.get("core_tokens", c["tokens"]),
            }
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
        "column_geometry": col_geom,
        "column_family": cols[0]["family"],
        "h_median": h_med,
        "skew_slope": round(slope, 6),
        "header_normalizations": norms,
    }
    role_map = {cm["role"]: cm for cm in columns_meta}
    if "CLOSE" in role_map and "OPEN" in role_map:
        out["CLOSE"] = role_map["CLOSE"]["tokens"]
        out["OPEN"] = role_map["OPEN"]["tokens"]
        out["split"] = role_map["CLOSE"]["right"] if role_map["CLOSE"]["left"] < role_map["OPEN"]["left"] else role_map["OPEN"]["right"]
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
    *,
    skew_slope: float = 0.0,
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
            if _overlap_deskewed(code, t, skew_slope) >= 0.55
            and abs((cy(t) - cy(code)) - skew_slope * (cx(t) - cx(code))) <= 0.6 * max(code["h"], t["h"])
        ]
        raw_labels = sorted((t for t in row if t["x"] + t["w"] <= label_right_limit), key=lambda t: t["x"])
        # If a multi-line wrapped row has its VAS code vertically centered between line 1 (slightly above)
        # and line 2 (slightly below), strict >= 0.55 overlap can miss line 1. Capture line 1 strictly
        # within |dy| <= 0.95 * max(code.h, t.h) and non-overlapping any other coded row.
        if not raw_labels:
            centered_above = sorted(
                (
                    t for t in words
                    if t["x"] + t["w"] <= label_right_limit
                    and 0.0 <= (cy(code) - cy(t)) + skew_slope * (cx(t) - cx(code)) <= 0.95 * max(code["h"], t["h"])
                    and not any(a["id"] != code["id"] and _overlap_deskewed(a, t, skew_slope) >= 0.50 for a in codes)
                ),
                key=lambda t: t["x"],
            )
            if centered_above:
                raw_labels = centered_above
        # Exclude ONLY outer-edge pure non-alphanumeric border/scan glyphs (e.g., '|', '—', '_')
        # while retaining raw tokens in excluded_border_tokens. Never strips any word/digit/qualifier.
        excluded_border: list[dict[str, Any]] = []
        labels = list(raw_labels)
        while labels and not re.search(r"[a-z0-9]", fold(labels[-1]["text"])):
            excluded_border.append(labels.pop())
        while labels and not re.search(r"[a-z0-9]", fold(labels[0]["text"])):
            excluded_border.append(labels.pop(0))
        r: dict[str, Any] = {
            "code": code["text"],
            "anchor": code,
            "label": " ".join(t["text"] for t in labels),
            "label_tokens": labels,
            "cells": {},
            "status": "NEEDS_REVIEW",
        }
        if excluded_border:
            r["excluded_border_tokens"] = excluded_border
        if code["text"] in {"270", "280", "20", "020"}:
            # Nearby uncoded label-line fragments cannot be discarded as harmless (DA03-F03).
            # Exclude tokens already assigned to this row's own `labels` so centered-code line 1
            # tokens are never double-counted as conflicting adjacent fragments.
            label_ids = {t["id"] for t in labels}
            fragments = sorted(
                (
                    t for t in words
                    if t["id"] not in label_ids
                    and t["x"] + t["w"] <= label_right_limit
                    and 0.6 * code["h"] < abs((cy(t) - cy(code)) - skew_slope * (cx(t) - cx(code))) <= 1.8 * code["h"]
                    and not any(_overlap_deskewed(a, t, skew_slope) >= 0.55 for a in codes)
                    and re.search(r"[a-z]", fold(t["text"]))
                ),
                key=lambda t: (t["y"], t["x"]),
            )
            if fragments:
                r["adjacent_label_tokens"] = fragments
            # Also capture all same-band label-column words left of code_box (including fractured
            # OCR tokens whose vertical boxes slightly drifted) for diagnostic region-OCR geometry.
            row_band_all = sorted(
                (
                    t for t in words
                    if t["x"] + t["w"] <= label_right_limit
                    and abs((cy(t) - cy(code)) - skew_slope * (cx(t) - cx(code))) <= 1.15 * max(code["h"], 24)
                    and not any(a["id"] != code["id"] and _overlap_deskewed(a, t, skew_slope) >= 0.55 for a in codes)
                ),
                key=lambda t: (t["y"], t["x"]),
            )
            if len(row_band_all) > len(labels):
                r["row_band_label_tokens"] = row_band_all
        peers = [t for t in codes if t["id"] != code["id"] and _overlap_deskewed(t, code, skew_slope) >= 0.5]
        if peers or not labels or code["conf"] < min_conf:
            r["reason"] = "ROW_ANCHOR_AMBIGUOUS_OR_LOW_CONF"
            out.append(r)
            continue

        for col in columns:
            role, left, right = col["role"], col["left"], col["right"]
            ts = [t for t in row if t["x"] < right and t["x"] + t["w"] > left]
            if len(ts) != 1:
                r["cells"][role] = {
                    "status": "NEEDS_REVIEW",
                    "reason": "TOKEN_COUNT",
                    "tokens": ts,
                    "column_header": col["label"],
                    "period_date": col.get("period_date"),
                    "column_period_start": col.get("column_period_start"),
                    "column_period_end": col.get("column_period_end"),
                    "column_period_range_tokens": col.get("column_period_range_tokens", []),
                    "column_year": col.get("column_year"),
                    "has_sibling_quarter_tier": bool(col.get("has_sibling_quarter_tier", False)),
                    "period_header_tokens": col.get("tokens", []),
                    "period_core_header_tokens": col.get("core_tokens", col.get("tokens", [])),
                    "period_parent_tokens": col.get("parent_tokens", []),
                    "period_parent_label": col.get("parent_label"),
                    "period_parent_normalized_label": col.get("parent_normalized_label"),
                    "period_header_page": h.get("source_page"),
                    "min_conf": min_conf,
                    "parent_tier": col.get("parent_tier"),
                }
                continue
            t = ts[0]
            v = parse(t["text"])
            other = [a for a in codes if a["id"] != code["id"] and _overlap_deskewed(t, a, skew_slope) >= 0.5]
            if v is None or t["conf"] < min_conf or other or t["x"] < left or (t["x"] + t["w"]) > right:
                r["cells"][role] = {
                    "status": "NEEDS_REVIEW",
                    "reason": "TOKEN_AMBIGUOUS_OR_LOW_CONF",
                    "tokens": ts,
                    "column_header": col["label"],
                    "period_date": col.get("period_date"),
                    "column_period_start": col.get("column_period_start"),
                    "column_period_end": col.get("column_period_end"),
                    "column_period_range_tokens": col.get("column_period_range_tokens", []),
                    "column_year": col.get("column_year"),
                    "has_sibling_quarter_tier": bool(col.get("has_sibling_quarter_tier", False)),
                    "period_header_tokens": col.get("tokens", []),
                    "period_core_header_tokens": col.get("core_tokens", col.get("tokens", [])),
                    "period_parent_tokens": col.get("parent_tokens", []),
                    "period_parent_label": col.get("parent_label"),
                    "period_parent_normalized_label": col.get("parent_normalized_label"),
                    "period_header_page": h.get("source_page"),
                    "min_conf": min_conf,
                    "parent_tier": col.get("parent_tier"),
                }
                continue
            r["cells"][role] = {
                "status": "PENDING",
                "raw": t["text"],
                "value": v,
                "token": t,
                "y_overlap": _overlap_deskewed(code, t, skew_slope),
                "column_header": col["label"],
                "period_date": col.get("period_date"),
                "column_period_start": col.get("column_period_start"),
                "column_period_end": col.get("column_period_end"),
                "column_period_range_tokens": col.get("column_period_range_tokens", []),
                "column_year": col.get("column_year"),
                "has_sibling_quarter_tier": bool(col.get("has_sibling_quarter_tier", False)),
                "period_header_tokens": col.get("tokens", []),
                "period_core_header_tokens": col.get("core_tokens", col.get("tokens", [])),
                "period_parent_tokens": col.get("parent_tokens", []),
                "period_parent_label": col.get("parent_label"),
                "period_parent_normalized_label": col.get("parent_normalized_label"),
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

    Backward-compatible with R05/R06/RES-DA03 `bind(words, min_conf=70)`.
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

    skew = _estimate_page_skew_slope(norm_words)
    rot_meta["estimated_skew_slope"] = round(skew, 6)
    meta = extract_page_metadata(norm_words, page=page_number, min_conf=min_conf)

    # Non-primary pages (Notes, Disclosure Letter, Explanatory Report) are never primary financial tables.
    if meta.get("is_notes_page"):
        return {
            "schema": BINDER_SCHEMA_VERSION,
            "status": "NEEDS_REVIEW",
            "verification": "NOT_PERFORMED",
            "reason": "NOTES_PAGE_NON_PRIMARY_STATEMENT",
            "page": page_number,
            "rotation": rot_meta,
            "metadata": meta,
            "continuation": False,
            "rows": [],
        }
    if meta.get("page_role") in (doc_struct.ROLE_DISCLOSURE_LETTER, doc_struct.ROLE_EXPLANATORY_REPORT):
        return {
            "schema": BINDER_SCHEMA_VERSION,
            "status": "NEEDS_REVIEW",
            "verification": "NOT_PERFORMED",
            "reason": f"{meta['page_role']}_NON_PRIMARY_STATEMENT",
            "page": page_number,
            "rotation": rot_meta,
            "metadata": meta,
            "continuation": False,
            "rows": [],
        }

    h, hdr_err = _detect_header_with_reason(norm_words, skew_slope=skew)

    if h is not None:
        family = h["columns"][0]["family"]
        # The explicit statement title must agree with the bound column family (DA03-F04).
        if (
            (meta.get("statement_type") == "BALANCE_SHEET" and family != "BALANCE_SHEET")
            or (meta.get("statement_type") in {"INCOME_STATEMENT", "CASH_FLOW"} and family != "FLOW")
        ):
            return {
                "schema": BINDER_SCHEMA_VERSION,
                "status": "NEEDS_REVIEW",
                "verification": "NOT_PERFORMED",
                "reason": "HEADER_STATEMENT_FAMILY_CONFLICT",
                "page": page_number,
                "rotation": rot_meta,
                "metadata": meta,
                "continuation": False,
                "rows": [],
            }
        meta["asset_profile"], meta["source_period"] = _context_evidence(
            norm_words, page_number, h["header_bottom"], min_conf, skew_slope=skew
        )
        h["source_page"] = page_number
        h["normalized_page_size"] = rot_meta.get("normalized_page_size")
        rows = _bind_rows_with_header(norm_words, h, min_conf=min_conf, y_min=h["header_bottom"], skew_slope=skew)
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
        return _try_continuation_bind(norm_words, rot_meta, meta, prior_context, min_conf, page_number, skew_slope=skew)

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
    *,
    skew_slope: float = 0.0,
) -> dict[str, Any]:
    failures: list[str] = []
    prior_hdr = prior.get("header")
    prior_page = prior.get("last_bound_page")

    if prior_hdr is None:
        failures.append("CONTINUATION_NO_PRIOR_HEADER")
    if page_number is None or prior_page is None or page_number != prior_page + 1:
        failures.append("CONTINUATION_PAGE_GAP")

    if meta["statement_type"] and prior.get("statement_type") and meta["statement_type"] != prior["statement_type"]:
        failures.append("CONTINUATION_STATEMENT_CONFLICT")
    if meta["scope"] and prior.get("scope") and meta["scope"] != prior["scope"]:
        failures.append("CONTINUATION_SCOPE_CONFLICT")
    p_unit = (prior.get("unit") or {}).get("unit_code")
    c_unit = (meta.get("unit") or {}).get("unit_code")
    if c_unit and p_unit and c_unit != p_unit:
        failures.append("CONTINUATION_UNIT_CONFLICT")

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

    rows = _bind_rows_with_header(norm_words, prior_hdr, min_conf=min_conf, y_min=0.0, skew_slope=skew_slope)
    if rows:
        meta["asset_profile"], meta["source_period"] = _context_evidence(
            norm_words, page_number, min(r["anchor"]["y"] for r in rows), min_conf, skew_slope=skew_slope
        )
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


def _period_link_header(pg, *, min_conf):
    """Read identity and form evidence from bounded top-line segments; no fuzzy name matching."""
    words, _ = normalize_coordinates(
        pg["words"], rotation=pg.get("rotation", 0), page_size=pg.get("page_size")
    )
    lines = _group_lines(words, skew_slope=_estimate_page_skew_slope(words))[:12]
    issuers, forms = [], []
    for ln in lines:
        for seg in _split_horizontal_segments(ln, gap_factor=3.5):
            raw = " ".join(t["text"] for t in seg)
            f = " ".join(fold(raw).split())
            name = re.sub(r"^doanh nghiep\s*:\s*", "", f)
            if re.fullmatch(r"(?:cong ty|tong cong ty)\s+[\w .,&()/-]+", name) and len(name.split()) >= 4:
                issuers.append({
                    "name": name, "raw": raw, "page": pg["page"],
                    "tokens": seg, "min_conf": min(t["conf"] for t in seg),
                })
            form = re.fullmatch(r"mau so\s*:?\s*(b\s*0[123]a\s*-\s*dn)", f)
            if form:
                # Separator glyph quality is immaterial to form identity; the
                # literal separator is still required, and its raw confidence retained.
                substantive = [t for t in seg if re.search(r"[a-z0-9]", fold(t["text"]))]
                forms.append({
                    "form": re.sub(r"\s+", "", form[1]), "raw": raw, "page": pg["page"],
                    "tokens": seg, "min_conf": min(t["conf"] for t in substantive),
                })
    return {
        "issuer": issuers[0] if len(issuers) == 1 else None,
        "form": forms[0] if len(forms) == 1 and forms[0]["min_conf"] >= min_conf else None,
    }


def _link_income_ytd_period(page_results, ordered_pages, document_sha256, min_conf, *,
                            single_doc_scope, doc_scope_evidence, doc_units):
    """Conservative opt-in cross-statement link. Never extrapolate a fiscal start date.

    Caller must attest that all supplied pages were rendered from the identical
    hash-verified document. A digest string alone is not a PDF verification;
    the caller owns this provenance contract. Only an income statement's
    YTD_CURRENT cell may consume the linked range, not its quarterly columns.
    """
    def stop(reason):
        return {"status": "NOT_LINKED", "reason": reason}

    if not isinstance(document_sha256, str) or not re.fullmatch(r"[0-9a-f]{64}", document_sha256):
        return stop("DOCUMENT_PROVENANCE_NOT_ATTESTED")
    if min_conf < 70:
        return stop("PERIOD_LINK_CONFIDENCE_FLOOR")
    nos = [pg["page"] for pg in ordered_pages]
    if (not nos or any(type(n) is not int or n < 1 for n in nos)
            or len(nos) != len(set(nos))
            or any(pg.get("source_document_sha256") != document_sha256 for pg in ordered_pages)):
        return stop("DOCUMENT_PAGE_PROVENANCE_CONFLICT")
    if not single_doc_scope or len(doc_units) != 1 or not doc_scope_evidence:
        return stop("DOCUMENT_SCOPE_OR_UNIT_UNRESOLVED")

    def ec(pr):
        return pr.get("effective_context") or {}
    def ctx(pr):
        return ec(pr).get("source_period") or {}

    primary = [p for p in page_results if ec(p).get("statement_type") in
               {"BALANCE_SHEET", "INCOME_STATEMENT", "CASH_FLOW"}]
    bs = [p for p in primary if ec(p)["statement_type"] == "BALANCE_SHEET"]
    inc = [p for p in primary if ec(p)["statement_type"] == "INCOME_STATEMENT"]
    cf = [p for p in primary if ec(p)["statement_type"] == "CASH_FLOW"]
    if not bs or len(inc) != 1 or len(cf) != 1:
        return stop("PRIMARY_STATEMENT_BUNDLE_AMBIGUOUS")
    income, cash = inc[0], cf[0]
    # Narrow scope: exactly one contiguous BS -> IS -> CF bundle, no
    # unknown/intervening primary pages and no extra bound tables.
    seq = bs + [income, cash]
    pnos = [p["page"] for p in seq]
    if pnos != list(range(pnos[0], pnos[0]+len(pnos))) or any(
        p["status"] != "PENDING" or ec(p).get("scope_status") != "DECLARED"
        or ec(p).get("scope") != single_doc_scope
        or (ec(p).get("unit") or {}).get("status") != "DECLARED"
        or ctx(p).get("status") != "DECLARED" for p in seq
    ):
        return stop("PRIMARY_STATEMENT_CONTEXT_CONFLICT")
    if any(p["status"] == "PENDING" and p["page"] not in pnos for p in page_results):
        return stop("ADDITIONAL_BOUND_TABLE")
    if any(p.get("metadata", {}).get("statement_type") in
           {"BALANCE_SHEET", "INCOME_STATEMENT", "CASH_FLOW"}
           and p["page"] not in pnos for p in page_results):
        return stop("ADDITIONAL_UNRESOLVED_PRIMARY_STATEMENT")
    if income.get("continuation") or cash.get("continuation"):
        return stop("FLOW_STATEMENT_CONTINUATION_UNSUPPORTED")

    # Explicit quarter on recipient and explicit range on the donor, not a
    # range previously inferred/borrowed. All BS dates and quarters must agree.
    ip, cp = ctx(income), ctx(cash)
    if ip.get("start") or ip.get("end") or ip.get("point"):
        return stop("RECIPIENT_ALREADY_HAS_DATE_CONTEXT")
    quarter = ip.get("quarter")
    if not isinstance(quarter, (list, tuple)) or len(quarter) != 2:
        return stop("RECIPIENT_QUARTER_MISSING")
    q, y = quarter
    if type(q) is not int or type(y) is not int or q not in (1, 2, 3, 4):
        return stop("RECIPIENT_QUARTER_INVALID")
    try:
        # v1 deliberately supports only calendar fiscal years. These dates
        # are consistency checks, not the source of the output range.
        start, end = cp.get("start"), cp.get("end")
        d0, d1 = _dt.date.fromisoformat(start), _dt.date.fromisoformat(end)
        if d0.isoformat() != start or d1.isoformat() != end:
            return stop("DONOR_RANGE_INVALID")
        if d0 != _dt.date(y, 1, 1) or d1 != _dt.date(y, q*3, calendar.monthrange(y, q*3)[1]):
            return stop("QUARTER_RANGE_CONFLICT_OR_NONCALENDAR_YEAR")
    except (TypeError, ValueError):
        return stop("DONOR_RANGE_INVALID")
    if cp.get("point") not in (None, end) or cp.get("quarter") not in (None, quarter, tuple(quarter), list(quarter)):
        return stop("DONOR_PERIOD_CONFLICT")
    if any(ctx(p).get("point") != end or list(ctx(p).get("quarter") or []) != list(quarter)
           or ctx(p).get("start") is not None or ctx(p).get("end") is not None for p in bs):
        return stop("BALANCE_PERIOD_CONFLICT")

    def source_evidence(p, kind, source_page=None):
        seen = []
        for ev in ctx(p).get("evidence") or []:
            if kind in (ev.get("kinds") or []):
                if ev.get("min_conf", 0) < min_conf:
                    return []
                if source_page is None or ev.get("page") == source_page:
                    seen.append(ev)
        return seen
    ie = source_evidence(income, "QUARTER", income["page"])
    ce = source_evidence(cash, "RANGE", cash["page"])
    be = source_evidence(bs[0], "POINT", bs[0]["page"])
    if not ie or not ce or not be:
        return stop("EXPLICIT_PERIOD_EVIDENCE_MISSING")

    # Same issuer name on all primary pages, plus a matching scope
    # declaration. Scope-page names are corroborative only; the primary
    # names each need full confidence. No approximate issuer matching.
    by_no = {p["page"]: p for p in ordered_pages}
    try:
        required = set(pnos) | {e["page"] for e in doc_scope_evidence}
        ids = {n: _period_link_header(by_no[n], min_conf=min_conf) for n in required}
    except (KeyError, ValueError, TypeError):
        return stop("ISSUER_OR_FORM_EVIDENCE_UNAVAILABLE")
    identities = [ids[n]["issuer"] for n in sorted(required)]
    if any(not a for a in identities) or len({a["name"] for a in identities}) != 1:
        return stop("ISSUER_NAME_CONFLICT_OR_MISSING")
    if any(ids[n]["issuer"]["min_conf"] < min_conf for n in pnos):
        return stop("PRIMARY_ISSUER_LOW_CONFIDENCE")
    if any(e.get("min_conf", 0) < min_conf or e.get("value") != single_doc_scope
           for e in doc_scope_evidence):
        return stop("SCOPE_EVIDENCE_CONFLICT")
    expected_forms = {"BALANCE_SHEET": "b01a-dn", "INCOME_STATEMENT": "b02a-dn", "CASH_FLOW": "b03a-dn"}
    if any(not ids[p["page"]]["form"] or ids[p["page"]]["form"]["form"] != expected_forms[ec(p)["statement_type"]]
           for p in seq):
        return stop("STATEMENT_FORM_CONFLICT_OR_MISSING")

    # Anchor regime on the explicit BS date page and each flow statement.
    # Other BS continuation pages may omit the regime, but not declare a
    # conflicting one. This is printed-form support, not a legal inference.
    regimes = [((p.get("metadata") or {}).get("asset_profile") or {}) for p in seq]
    if any(r.get("regime") not in (None, "99/2025/tt-btc") for r in regimes):
        return stop("REGIME_CONFLICT")
    for p in (bs[0], income, cash):
        profile = (p.get("metadata") or {}).get("asset_profile") or {}
        if profile.get("regime") != "99/2025/tt-btc" or not any(
            "REGIME" in (e.get("kinds") or []) and e.get("min_conf", 0) >= min_conf
            for e in profile.get("evidence") or []
        ):
            return stop("REGIME_EVIDENCE_MISSING")

    receipt = {
        "status": "LINKED", "rule": "SAME_DOCUMENT_EXPLICIT_RANGE_TRIANGULATION_V1",
        "document_sha256": document_sha256, "recipient_page": income["page"],
        "donor_page": cash["page"], "balance_anchor_page": bs[0]["page"],
        "start": start, "end": end, "quarter": list(quarter),
        "scope": single_doc_scope, "issuer_evidence": identities,
        "form_evidence": [ids[n]["form"] for n in pnos],
        "scope_evidence": list(doc_scope_evidence),
        "period_evidence": ie + ce + be,
    }
    # Separate field, never mutate source_period. Only _resolve_indicator_period
    # can consume this receipt, and only for YTD_CURRENT on this recipient.
    ec(income)["linked_ytd_period"] = receipt
    return receipt


_REGIME_ASSET_CODE = {
    "200/2014/tt-btc": "270",
    "99/2025/tt-btc": "280",
}

# Companion Ministry of Finance circulars governing Consolidated Financial Statement presentation
# (Circular 202/2014/TT-BTC and its amendment Circular 43/2026/TT-BTC). They complement — rather than
# conflict with — the enterprise accounting regime circular (200/2014/TT-BTC or 99/2025/TT-BTC).
_CONSOLIDATION_COMPANION_CIRCULARS = frozenset({
    "202/2014/tt-btc",
    "43/2026/tt-btc",
})

_NOTES_FY_RE = re.compile(
    r"(?:ky\s+ke\s+toan(?:\s+nam)?|nam\s+tai\s+chinh)[^.]{0,140}?"
    r"(?:bat\s+dau\s+)?(?:tu|vao)\s+ngay\s+(\d{1,2})\s*(?:thang|[./-])\s*(\d{1,2})"
    r"(?:\s+hang\s+nam)?[^.]{0,60}?"
    r"(?:den|ket\s+thuc(?:\s+vao)?)\s+ngay\s+(\d{1,2})\s*(?:thang|[./-])\s*(\d{1,2})"
)


def _tokens_for_folded_span(toks: list[dict[str, Any]], start_char: int, end_char: int) -> list[dict[str, Any]]:
    """Map a character span in joined folded token text back to exact source tokens."""
    out: list[dict[str, Any]] = []
    pos = 0
    for i, t in enumerate(toks):
        ft = re.sub(r"\s+", " ", fold(t["text"])).strip()
        if not ft:
            continue
        if pos > 0:
            pos += 1
        t_start = pos
        t_end = pos + len(ft)
        if t_end > start_char and t_start < end_char:
            out.append(t)
        pos = t_end
    return out


def _extract_notes_accounting_evidence(
    ordered_pages: list[dict[str, Any]],
    page_results: list[dict[str, Any]],
    document_sha256: str | None,
    min_conf: float,
) -> dict[str, Any]:
    """Extract accounting regime (Circular 99/2025 or 200/2014) and fiscal year from attested
    Notes to Financial Statements (Thuyết minh BCTC) pages of the SAME PDF.

    Fail-closed:
    - Requires 64-hex document_sha256 AND every page carrying source_document_sha256 == document_sha256.
    - Requires min_conf >= 70 on all matched source tokens.
    - Distinguishes active circular from superseded-circular references ('thay thế Thông tư số 200/2014/TT-BTC').
    - Never defaults runner parameters as source evidence.
    """
    empty_regime = {"status": "MISSING", "regime": None, "asset_code": None, "evidence": [], "superseded_references": []}
    empty_fy = {"status": "MISSING", "start_month": None, "start_day": None, "end_month": None, "end_day": None, "evidence": []}

    if not isinstance(document_sha256, str) or not re.fullmatch(r"[0-9a-f]{64}", document_sha256):
        return {"attested": False, "reason": "DOCUMENT_PROVENANCE_NOT_ATTESTED", "regime": empty_regime, "fiscal_year": empty_fy}
    if min_conf < 70:
        return {"attested": False, "reason": "CONFIDENCE_FLOOR_BELOW_70", "regime": empty_regime, "fiscal_year": empty_fy}
    if not ordered_pages or any(pg.get("source_document_sha256") != document_sha256 for pg in ordered_pages):
        return {"attested": False, "reason": "DOCUMENT_PAGE_PROVENANCE_CONFLICT", "regime": empty_regime, "fiscal_year": empty_fy}

    notes_pnos = {
        pr["page"] for pr in page_results
        if (pr.get("metadata") or {}).get("is_notes_page") is True
    }
    if not notes_pnos:
        return {"attested": True, "notes_pages_scanned": [], "regime": empty_regime, "fiscal_year": empty_fy}

    by_no = {pg["page"]: pg for pg in ordered_pages}
    active_regimes: set[str] = set()
    low_conf_regime = False
    regime_ev: list[dict[str, Any]] = []
    companion_ev: list[dict[str, Any]] = []
    superseded_ev: list[dict[str, Any]] = []

    fy_pairs: set[tuple[int, int, int, int]] = set()
    low_conf_fy = False
    fy_ev: list[dict[str, Any]] = []
    seen_regime_keys: set[tuple] = set()
    seen_fy_keys: set[tuple] = set()

    for pno in sorted(notes_pnos):
        pg = by_no[pno]
        words, _ = normalize_coordinates(pg["words"], rotation=pg.get("rotation", 0), page_size=pg.get("page_size"))
        lines = _group_lines(words, skew_slope=_estimate_page_skew_slope(words))

        # Sliding 1..3-line windows capture wrapped Vietnamese Notes sentences without mixing distant paragraphs.
        for win_size in (1, 2, 3):
            for idx in range(len(lines) - win_size + 1):
                win_toks = [t for ln in lines[idx : idx + win_size] for t in ln if re.sub(r"\s+", " ", fold(t["text"])).strip()]
                if not win_toks:
                    continue
                folded = " ".join(re.sub(r"\s+", " ", fold(t["text"])).strip() for t in win_toks)

                # 1) Accounting regime: explicit 'thong tu ... N/YYYY/tt-btc'
                for m in re.finditer(r"thong\s+tu(?:\s+so)?\s+(\d+\s*/\s*\d{4}\s*/\s*tt\s*-\s*btc)\b", folded):
                    reg = re.sub(r"\s+", "", m.group(1))
                    span_toks = _tokens_for_folded_span(win_toks, m.start(), m.end())
                    if not span_toks:
                        continue
                    tids = tuple(t["id"] for t in span_toks)
                    if (pno, reg, tids) in seen_regime_keys:
                        continue
                    seen_regime_keys.add((pno, reg, tids))
                    mc = min(t["conf"] for t in span_toks)
                    prefix = folded[max(0, m.start() - 45) : m.start()]
                    is_superseded = bool(re.search(r"\b(?:thay\s+the|truoc\s+day|het\s+hieu\s+luc)\b", prefix))
                    ev_item = {
                        "page": pno,
                        "regime": reg,
                        "text": " ".join(t["text"] for t in span_toks),
                        "token_ids": list(tids),
                        "min_conf": mc,
                        "superseded_reference": is_superseded,
                    }
                    if is_superseded:
                        superseded_ev.append(ev_item)
                    elif reg in _CONSOLIDATION_COMPANION_CIRCULARS:
                        ev_item["companion_consolidation_circular"] = True
                        companion_ev.append(ev_item)
                    else:
                        regime_ev.append(ev_item)
                        active_regimes.add(reg)
                        if mc < min_conf:
                            low_conf_regime = True

                # 2) Fiscal year: explicit 'kỳ kế toán năm / năm tài chính ... từ ngày DD/MM ... đến/kết thúc ngày DD/MM'
                for m in _NOTES_FY_RE.finditer(folded):
                    sd, sm, ed, em = map(int, m.groups())
                    try:
                        _dt.date(2026, sm, sd)
                        _dt.date(2026, em, ed)
                    except ValueError:
                        continue
                    span_toks = _tokens_for_folded_span(win_toks, m.start(), m.end())
                    if not span_toks:
                        continue
                    tids = tuple(t["id"] for t in span_toks)
                    key = (pno, sm, sd, em, ed, tids)
                    if key in seen_fy_keys:
                        continue
                    seen_fy_keys.add(key)
                    mc = min(t["conf"] for t in span_toks)
                    fy_ev.append({
                        "page": pno,
                        "start_month": sm,
                        "start_day": sd,
                        "end_month": em,
                        "end_day": ed,
                        "text": " ".join(t["text"] for t in span_toks),
                        "token_ids": list(tids),
                        "min_conf": mc,
                    })
                    fy_pairs.add((sm, sd, em, ed))
                    if mc < min_conf:
                        low_conf_fy = True

    # Resolve regime fail-closed
    if not active_regimes:
        reg_res = {
            **empty_regime,
            "companion_consolidation_circulars": companion_ev,
            "superseded_references": superseded_ev,
        }
    elif len(active_regimes) == 1 and not low_conf_regime:
        only_reg = next(iter(active_regimes))
        ac = _REGIME_ASSET_CODE.get(only_reg)
        reg_res = {
            "status": "DECLARED" if ac else "UNRESOLVED",
            "regime": only_reg,
            "asset_code": ac,
            "document_sha256": document_sha256,
            "rule": "SAME_DOCUMENT_NOTES_ACCOUNTING_REGIME_V1",
            "evidence": regime_ev,
            "companion_consolidation_circulars": companion_ev,
            "superseded_references": superseded_ev,
        }
    else:
        reg_res = {
            "status": "UNRESOLVED",
            "regime": None,
            "asset_code": None,
            "document_sha256": document_sha256,
            "reason": "NOTES_REGIME_CONFLICT_OR_LOW_CONF",
            "observed_regimes": sorted(active_regimes),
            "evidence": regime_ev,
            "companion_consolidation_circulars": companion_ev,
            "superseded_references": superseded_ev,
        }

    # Resolve fiscal year fail-closed
    if not fy_pairs:
        fy_res = empty_fy
    elif len(fy_pairs) == 1 and not low_conf_fy:
        sm, sd, em, ed = next(iter(fy_pairs))
        fy_res = {
            "status": "DECLARED",
            "start_month": sm,
            "start_day": sd,
            "end_month": em,
            "end_day": ed,
            "document_sha256": document_sha256,
            "rule": "SAME_DOCUMENT_NOTES_FISCAL_YEAR_V1",
            "evidence": fy_ev,
        }
    else:
        fy_res = {
            "status": "UNRESOLVED",
            "start_month": None,
            "start_day": None,
            "end_month": None,
            "end_day": None,
            "document_sha256": document_sha256,
            "reason": "NOTES_FISCAL_YEAR_CONFLICT_OR_LOW_CONF",
            "evidence": fy_ev,
        }

    return {
        "attested": True,
        "notes_pages_scanned": sorted(notes_pnos),
        "regime": reg_res,
        "fiscal_year": fy_res,
    }


def _apply_notes_accounting_evidence(
    page_results: list[dict[str, Any]],
    notes_ev: dict[str, Any],
    document_sha256: str | None,
) -> None:
    """Attach attested same-document Notes accounting regime & fiscal year evidence fail-closed."""
    if not notes_ev.get("attested") or not document_sha256:
        return

    # 1) Apply attested Notes accounting regime to Balance Sheet pages missing circular declaration
    reg_info = notes_ev.get("regime") or {}
    if reg_info.get("status") == "DECLARED" and reg_info.get("regime") and reg_info.get("asset_code"):
        n_reg = reg_info["regime"]
        n_ac = reg_info["asset_code"]
        for pr in page_results:
            ec = pr.get("effective_context")
            if not ec or ec.get("statement_type") != "BALANCE_SHEET":
                continue
            prof = ec.get("asset_profile") or {}
            if prof.get("status") == "DECLARED":
                continue
            # Never override an explicit conflicting circular on the Balance Sheet itself
            if prof.get("regime") is not None:
                continue
            bs_form = prof.get("form")
            if bs_form == "UNSUPPORTED":
                continue
            # If BS declared a form, require valid (form, notes_regime) pair; if BS omitted form, require Notes regime only
            if bs_form is not None:
                mapped_code = _ASSET_PROFILES.get((bs_form, n_reg))
                if not mapped_code:
                    continue
            else:
                # If BS had low-conf form evidence (status=UNRESOLVED with FORM evidence), do not override!
                if prof.get("status") != "MISSING":
                    continue
                mapped_code = n_ac
            ec["asset_profile"] = {
                "form": bs_form,
                "regime": n_reg,
                "asset_code": mapped_code,
                "status": "DECLARED",
                "regime_source": "SAME_DOCUMENT_NOTES_ACCOUNTING_REGIME_V1",
                "document_sha256": document_sha256,
                "evidence": list(prof.get("evidence") or []) + [
                    {"kinds": ["NOTES_REGIME"], **e} for e in reg_info.get("evidence") or []
                ],
            }

    # 2) Apply attested Notes fiscal year start to flow pages with corroborated same-document end date
    fy_info = notes_ev.get("fiscal_year") or {}
    if fy_info.get("status") != "DECLARED":
        return
    sm, sd = fy_info["start_month"], fy_info["start_day"]
    em, ed = fy_info["end_month"], fy_info["end_day"]

    # Collect unique Balance Sheet point date from the same document (never from runner parameters!)
    bs_points: set[str] = set()
    bs_point_ev: list[dict[str, Any]] = []
    for pr in page_results:
        ec = pr.get("effective_context") or {}
        if ec.get("statement_type") != "BALANCE_SHEET":
            continue
        sp = ec.get("source_period") or {}
        if sp.get("status") == "DECLARED" and sp.get("point"):
            bs_points.add(sp["point"])
            bs_point_ev.extend(sp.get("evidence") or [])
    unique_bs_point = next(iter(bs_points)) if len(bs_points) == 1 else None

    for pr in page_results:
        ec = pr.get("effective_context")
        if not ec or ec.get("statement_type") not in {"INCOME_STATEMENT", "CASH_FLOW"}:
            continue
        # Always attach attested same-document Notes fiscal year info so paired 4-col YTD columns
        # can corroborate fiscal-year start date without ever assuming 01/01.
        ec["notes_fiscal_year_info"] = fy_info
        sp = ec.get("source_period") or {}
        if sp.get("status") != "DECLARED" or sp.get("start") or sp.get("end"):
            continue
        quarter = sp.get("quarter")
        cand_end = sp.get("point") or unique_bs_point
        if not cand_end:
            continue
        try:
            d_end = _dt.date.fromisoformat(cand_end)
        except ValueError:
            continue
        if quarter:
            q, y = quarter
            if (sm, sd, em, ed) == (1, 1, 12, 31):
                expected_q_end = _dt.date(y, q * 3, calendar.monthrange(y, q * 3)[1])
                if d_end != expected_q_end:
                    continue
            elif d_end.year not in (y, y + 1):
                continue
        start_year = d_end.year if (d_end.month, d_end.day) >= (sm, sd) else d_end.year - 1
        try:
            d_start = _dt.date(start_year, sm, sd)
        except ValueError:
            continue
        if d_start > d_end or (d_end - d_start).days > 366:
            continue
        ec["notes_fiscal_year_period"] = {
            "status": "LINKED",
            "rule": "SAME_DOCUMENT_NOTES_FISCAL_YEAR_V1",
            "document_sha256": document_sha256,
            "start": d_start.isoformat(),
            "end": d_end.isoformat(),
            "notes_fiscal_year": fy_info,
            "end_date_evidence": sp.get("evidence") or bs_point_ev,
        }


def bind_document(pages: list[dict[str, Any]], min_conf: float = 70, *,
                  document_sha256: str | None = None) -> dict[str, Any]:
    """Bind a multi-page financial statement document with fail-closed continuation & metadata tracking."""
    ordered_pages = sorted(pages, key=lambda p: p["page"])
    page_results: list[dict[str, Any]] = []

    doc_scopes: set[str] = set()
    doc_scope_evidence: list[dict[str, Any]] = []
    doc_scope_low_conf = False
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
        p_role = m.get("page_role") or doc_struct.ROLE_UNKNOWN
        is_excluded_non_primary = bool(m.get("exclude_from_primary_metadata")) or bool(m.get("is_notes_page"))
        # R17 Metadata Isolation: DISCLOSURE_LETTER, EXPLANATORY_REPORT, and FINANCIAL_NOTES
        # NEVER pollute primary statement scope or currency unit.
        # COVER participates in scope (inheritance & cover-vs-primary conflict check), NOT unit.
        # All PRIMARY_STATEMENT_ROLES (and any actually bound financial table) participate in BOTH,
        # so real conflicts between primary statements are NEVER ignored.
        if not is_excluded_non_primary:
            scope_eligible = (
                p_role in doc_struct.PRIMARY_STATEMENT_ROLES
                or p_role == doc_struct.ROLE_COVER
                or res["status"] == "PENDING"
                or p_role == doc_struct.ROLE_UNKNOWN
            )
            unit_eligible = (
                p_role in doc_struct.PRIMARY_STATEMENT_ROLES
                or res["status"] == "PENDING"
            )
            if scope_eligible:
                if m.get("scope"):
                    doc_scopes.add(m["scope"])
                    doc_scope_evidence.extend(m.get("scope_evidence") or [])
                elif m.get("scope_reason") == "CONFLICTING_SCOPE":
                    for h_sc in m.get("scope_evidence") or []:
                        doc_scopes.add(h_sc["value"])
                        doc_scope_evidence.append(h_sc)
                elif m.get("scope_reason") == "SCOPE_LOW_CONFIDENCE":
                    doc_scope_low_conf = True
            if unit_eligible and (m.get("unit") or {}).get("unit_code"):
                doc_units.add(m["unit"]["unit_code"])

        if res["status"] == "PENDING":
            eff_stmt = m.get("statement_type") or (
                active_ctx.get("statement_type") if res.get("continuation") and active_ctx else None
            )
            eff_scope = m.get("scope") or (active_ctx.get("scope") if active_ctx else None)
            eff_unit = (
                m.get("unit")
                if (m.get("unit") or {}).get("status") == "DECLARED"
                else (active_ctx.get("unit") if active_ctx else m.get("unit"))
            )
            profile = m.get("asset_profile", {"status": "MISSING", "evidence": []})
            period = m.get("source_period", {"status": "MISSING", "evidence": []})

            # Contiguous same-statement continuation: applies BOTH to header-less continuations
            # AND to repeated-header continuations of the exact same statement type (e.g., Balance Sheet
            # Liabilities page '(tiếp theo)' following Assets page on page_n - 1).
            # NEVER merges across different statement types (preserves DA03-F02 test_19).
            is_contiguous_same_stmt = (
                active_ctx is not None
                and pno == active_ctx.get("last_bound_page", -999) + 1
                and eff_stmt is not None
                and eff_stmt == active_ctx.get("statement_type")
            )
            if (res.get("continuation") or is_contiguous_same_stmt) and active_ctx:
                if res.get("continuation"):
                    profile = _merge_continuation_context(profile, active_ctx.get("asset_profile"), ("form", "regime", "asset_code"))
                period = _merge_continuation_context(period, active_ctx.get("source_period"), ("point", "start", "end", "quarter"))

            res["effective_context"] = {
                "asset_profile": profile,
                "source_period": period,
                "statement_type": eff_stmt,
                "scope": eff_scope if len(doc_scopes) <= 1 else None,
                "scope_status": "DECLARED" if (eff_scope and len(doc_scopes) == 1) else "NEEDS_REVIEW",
                "scope_reason": "CONFLICTING_SCOPE" if len(doc_scopes) > 1 else (None if eff_scope else "MISSING_SCOPE"),
                "scope_source": "PAGE_OR_ACTIVE_CONTEXT" if eff_scope else None,
                "scope_evidence": m.get("scope_evidence") or [],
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
            # Break continuation chain on unresolved/cover/notes page so subsequent pages cannot leapfrog a gap
            active_ctx = None
        page_results.append(res)

    # Second pass: document-wide scope inheritance (when single unambiguous high-conf scope exists,
    # e.g., Cover page 'BÁO CÁO TÀI CHÍNH RIÊNG') and fail-closed conflict invalidation.
    single_doc_scope = next(iter(doc_scopes)) if (len(doc_scopes) == 1 and not doc_scope_low_conf) else None
    for pr in page_results:
        ec = pr.get("effective_context")
        if not ec:
            continue
        if len(doc_scopes) > 1:
            ec["scope"] = None
            ec["scope_status"] = "NEEDS_REVIEW"
            ec["scope_reason"] = "CONFLICTING_SCOPE"
            ec["scope_source"] = "DOCUMENT_CONFLICT"
        elif single_doc_scope and not ec.get("scope"):
            ec["scope"] = single_doc_scope
            ec["scope_status"] = "DECLARED"
            ec["scope_reason"] = None
            ec["scope_source"] = "DOCUMENT_LEVEL_INHERITED"
            ec["scope_evidence"] = list(doc_scope_evidence)
        if len(doc_units) > 1:
            ec["unit"] = {
                "status": "NEEDS_REVIEW",
                "reason": "CONFLICTING_UNIT",
                "unit_code": None,
                "unit_multiplier": None,
                "unit_raw": None,
            }

    notes_accounting_evidence = _extract_notes_accounting_evidence(
        ordered_pages, page_results, document_sha256, min_conf
    )
    _apply_notes_accounting_evidence(page_results, notes_accounting_evidence, document_sha256)

    period_link_receipt = _link_income_ytd_period(
        page_results, ordered_pages, document_sha256, min_conf,
        single_doc_scope=single_doc_scope, doc_scope_evidence=doc_scope_evidence, doc_units=doc_units,
    )

    doc_status = (
        "PENDING"
        if any(p["status"] == "PENDING" for p in page_results) and len(doc_scopes) <= 1 and len(doc_units) <= 1
        else "NEEDS_REVIEW"
    )
    out = {
        "schema": BINDER_SCHEMA_VERSION,
        "status": doc_status,
        "verification": "NOT_PERFORMED",
        "document_structure": doc_struct.summarize_document_structure(page_results),
        "document_scopes_observed": sorted(doc_scopes),
        "document_scope_evidence": doc_scope_evidence,
        "notes_accounting_evidence": notes_accounting_evidence,
        "period_link_receipt": period_link_receipt,
        "document_units_observed": sorted(doc_units),
        "pages": page_results,
    }
    out["six_indicators"] = extract_six_indicators(out)
    return out


def extract_six_indicators(doc_result: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Extract the 6 target VAS financial indicators with strict statement+code+label matching
    and independent cell-level validation.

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
                elif key == "OPERATING_CASH_FLOW" and row.get("adjacent_label_tokens"):
                    # Support genuine 2-line wrapped VAS B03a-DN/HN Operating Cash Flow label
                    # ('Lưu chuyển tiền thuần từ/(sử dụng vào) hoạt động' + below-line 'kinh doanh')
                    # ONLY when the exact combined text matches _exact_target_label (strictly rejects
                    # any qualifier such as 'trước thay đổi vốn lưu động' — preserving DA03-F03!).
                    anc = row.get("anchor") or {}
                    below_adj = [t for t in row["adjacent_label_tokens"] if t["y"] > anc.get("y", 0)]
                    above_adj = [t for t in row["adjacent_label_tokens"] if t["y"] <= anc.get("y", 0)]
                    if below_adj and not above_adj:
                        comb_raw = (row.get("label", "") + " " + " ".join(t["text"] for t in below_adj)).strip()
                        if _exact_target_label(row, key, label_override=comb_raw):
                            matches.append((pr, row))

        if len(matches) == 0:
            # Non-authoritative diagnostics (NEVER promotes to PENDING):
            # (1) Coded row matching spec["codes"] whose label failed exact match due to OCR noise/gluing
            # (2) Label-matched row whose code column contains a conflicting code (flags high-conf conflicts!)
            cand_label_diags: list[dict[str, Any]] = []
            code_conflict_diags: list[dict[str, Any]] = []
            for pr in pages:
                if pr.get("status") != "PENDING":
                    continue
                ec = pr.get("effective_context") or {}
                if ec.get("statement_type") != spec["statement_type"]:
                    continue
                for row in pr.get("rows", []):
                    ltoks = row.get("label_tokens") or []
                    # For diagnostic regional OCR geometry on fractured/wrapped rows, include
                    # same-band label tokens + below-line wrapped fragments strictly inside label column.
                    anc_y = (row.get("anchor") or {}).get("y", 0)
                    diag_toks_map = {t["id"]: t for t in ltoks}
                    for t in row.get("row_band_label_tokens") or []:
                        diag_toks_map[t["id"]] = t
                    for t in row.get("adjacent_label_tokens") or []:
                        if t["y"] > anc_y:
                            diag_toks_map[t["id"]] = t
                    diag_toks = sorted(diag_toks_map.values(), key=lambda t: (t["y"], t["x"]))
                    lbl_bbox = (
                        [
                            min(t["x"] for t in diag_toks),
                            min(t["y"] for t in diag_toks),
                            max(t["x"] + t["w"] for t in diag_toks) - min(t["x"] for t in diag_toks),
                            max(t["y"] + t["h"] for t in diag_toks) - min(t["y"] for t in diag_toks),
                        ]
                        if diag_toks else None
                    )
                    lbl_fold = re.sub(r"\s+", " ", fold(row.get("label", ""))).strip()
                    lbl_nospace = re.sub(r"[^a-z0-9]", "", lbl_fold)
                    if row.get("code") in spec["codes"]:
                        lbl_dedup = _collapse_ocr_double_vowels(lbl_fold)
                        nospace_match = all(re.sub(r"[^a-z0-9]", "", req) in lbl_nospace for req in spec["label_required_all"])
                        lmin_c = min((t.get("conf", -1) for t in diag_toks), default=-1)
                        if all(req in lbl_dedup for req in spec["label_required_all"]) or nospace_match or (diag_toks and lmin_c < 70.0):
                            cand_label_diags.append({
                                "page": pr.get("page"),
                                "row_code": row.get("code"),
                                "code_conf": (row.get("anchor") or {}).get("conf"),
                                "raw_label": row.get("label"),
                                "label_min_conf": lmin_c,
                                "label_bbox_xywh": lbl_bbox,
                                "label_tokens": diag_toks,
                                "diagnostic_note": "OCR_CORRUPTED_OR_GLUED_LABEL_REQUIRES_REGION_OCR",
                            })
                    elif all(req in lbl_fold for req in spec["label_required_all"]):
                        anc = row.get("anchor") or {}
                        anc_conf = anc.get("conf", -1)
                        code_conflict_diags.append({
                            "page": pr.get("page"),
                            "expected_codes": sorted(spec["codes"]),
                            "observed_raw_code": row.get("code"),
                            "observed_code_conf": anc_conf,
                            "high_conf_code_conflict": anc_conf >= 70.0,
                            "anchor_bbox_xywh": [anc["x"], anc["y"], anc["w"], anc["h"]] if anc else None,
                            "raw_label": row.get("label"),
                            "label_min_conf": min((t.get("conf", -1) for t in ltoks), default=-1),
                            "diagnostic_note": (
                                "HIGH_CONF_CODE_CONFLICT_NO_SPECULATIVE_REWRITE"
                                if anc_conf >= 70.0
                                else "LOW_CONF_CODE_ANCHOR_REQUIRES_REGION_OCR"
                            ),
                        })
            entry: dict[str, Any] = {
                "indicator_key": key,
                "indicator_name_vi": spec["indicator_name_vi"],
                "status": "NEEDS_REVIEW",
                "verification_status": "NOT_PERFORMED",
                "provenance_tier": "UNVERIFIED",
                "reasons": ["INDICATOR_NOT_FOUND"],
                "normalized_value_vnd": None,
            }
            if cand_label_diags:
                entry["candidate_label_diagnostics"] = cand_label_diags
            if code_conflict_diags:
                entry["code_conflict_diagnostics"] = code_conflict_diags
                if any(d.get("high_conf_code_conflict") for d in code_conflict_diags):
                    entry["reasons"].append("OBSERVED_ROW_CODE_CONFLICT")
            out[key] = entry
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

        chosen_role = None
        for rname in spec["preferred_roles"]:
            if rname in cells:
                chosen_role = rname
                break

        reasons: list[str] = []
        row_structural_reason = row.get("reason")
        if row_structural_reason in ("ROW_ANCHOR_AMBIGUOUS_OR_LOW_CONF", "DUPLICATE_CODE"):
            reasons.append(f"ROW_STATUS_{row_structural_reason}")

        if chosen_role is None:
            reasons.append("TARGET_PERIOD_COLUMN_NOT_FOUND")
            cell = {}
        else:
            cell = cells[chosen_role]
            # Independent cell-level validation: evaluate the target cell independently of unrelated
            # sibling columns (e.g., OPEN low-conf does not invalidate a clean CLOSE cell), while
            # structural row anchor failures (checked above) still block the entire row.
            if cell.get("status") != "PENDING":
                reasons.append(f"CELL_STATUS_{cell.get('reason') or cell.get('status')}")

        if key == "TOTAL_ASSETS":
            profile = ec.get("asset_profile") or {}
            if profile.get("status") != "DECLARED" or profile.get("asset_code") != row.get("code"):
                reasons.append("ASSET_FORM_CODE_UNRESOLVED")
        if key in {"TOTAL_ASSETS", "OPERATING_CASH_FLOW"}:
            wrapped_cfo_ok = False
            eval_label_tokens = list(row.get("label_tokens", []))
            if key == "OPERATING_CASH_FLOW" and row.get("adjacent_label_tokens"):
                anc_y = (row.get("anchor") or {}).get("y", 0)
                below_adj = [t for t in row["adjacent_label_tokens"] if t["y"] > anc_y]
                above_adj = [t for t in row["adjacent_label_tokens"] if t["y"] <= anc_y]
                if below_adj and not above_adj:
                    comb_raw = (row.get("label", "") + " " + " ".join(t["text"] for t in below_adj)).strip()
                    if _exact_target_label(row, key, label_override=comb_raw):
                        wrapped_cfo_ok = True
                        eval_label_tokens = eval_label_tokens + below_adj
            if not wrapped_cfo_ok and (not _exact_target_label(row, key) or row.get("adjacent_label_tokens")):
                reasons.append("SEMANTIC_LABEL_REVIEW_REQUIRED")
            if any(t.get("conf", 0) < cell.get("min_conf", 70) for t in eval_label_tokens):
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

        # Diagnostic info for rejected single-token cells (strictly separated from accepted raw_value!)
        cand_diag = None
        if cell.get("status") != "PENDING" and len(cell.get("tokens") or []) == 1:
            dtok = cell["tokens"][0]
            cand_diag = {
                "raw_text": dtok.get("text"),
                "confidence": dtok.get("conf"),
                "bbox_raw": dtok.get("raw_bbox"),
                "bbox_normalized": dtok.get("norm_bbox"),
                "cell_reason": cell.get("reason"),
            }

        sibling_status = {
            rname: {"status": cobj.get("status"), "reason": cobj.get("reason")}
            for rname, cobj in cells.items()
            if rname != chosen_role
        }
        alternate_period_cells = {
            rname: {
                "status": cobj.get("status"),
                "raw_value": cobj.get("raw"),
                "parsed_value": cobj.get("value"),
                "confidence": (cobj.get("token") or {}).get("conf"),
                "column_header": cobj.get("column_header"),
                "parent_tier": cobj.get("parent_tier"),
                "column_year": cobj.get("column_year"),
            }
            for rname, cobj in cells.items()
            if rname != chosen_role and cobj.get("status") == "PENDING"
        }
        row_anchor_diag = None
        if row_structural_reason == "ROW_ANCHOR_AMBIGUOUS_OR_LOW_CONF":
            anc = row.get("anchor") or {}
            row_anchor_diag = {
                "raw_code": anc.get("text"),
                "confidence": anc.get("conf"),
                "bbox_raw": anc.get("raw_bbox") or ([anc["x"], anc["y"], anc["w"], anc["h"]] if anc else None),
                "token_id": anc.get("id"),
            }

        out[key] = {
            "indicator_key": key,
            "indicator_name_vi": spec["indicator_name_vi"],
            "status": "PENDING" if not reasons else "NEEDS_REVIEW",
            "verification_status": "NOT_PERFORMED",
            "provenance_tier": "REPORTED" if not reasons else "UNVERIFIED",
            "reasons": reasons,
            "statement_type": spec["statement_type"],
            "scope": ec.get("scope"),
            "scope_source": ec.get("scope_source"),
            "period_type": ec.get("report_period_type"),
            "column_role": chosen_role,
            "column_header_text": cell.get("column_header"),
            **resolved_period,
            "asset_profile": ec.get("asset_profile") if key == "TOTAL_ASSETS" else None,
            "row_status": row.get("status"),
            "row_anchor_diagnostic": row_anchor_diag,
            "sibling_cells_status": sibling_status,
            "alternate_period_cells": alternate_period_cells,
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
            "rejected_cell_diagnostic": cand_diag,
            "header_normalizations": (pr.get("header") or {}).get("header_normalizations", []),
        }
    return out


if __name__ == "__main__":
    for path in sys.argv[1:]:
        result = bind(load(path))
        Path(path).with_suffix(".json").write_text(json.dumps(result, ensure_ascii=False, indent=2))
        print(path, result["status"], len(result["rows"]))
