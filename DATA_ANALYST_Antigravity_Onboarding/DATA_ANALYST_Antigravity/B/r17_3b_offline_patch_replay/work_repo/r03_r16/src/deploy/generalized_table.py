"""R16 Generalized Financial Table Extraction Engine (bordered + borderless).

Unifies three zero-hardcode geometric table-structure modalities into one fail-closed pipeline:
  1. PIXEL_GRID              — optional vertical-rule image detection when PDF + pypdfium2 + scipy exist.
  2. TSV_BORDERED_CLUSTER    — pure-TSV vertical '|' bar + right-aligned numeric x1 clustering.
  3. TSV_BORDERLESS_CLUSTER  — pure-TSV right-aligned numeric x1 clustering + whitespace valleys.

Supports multi-line explicit date/duration column headers (TT200/TT99) AND named multi-tier headers
(with explicit source period validation). Preserves all DA03-F01..DA03-F04 and R08/R15 fail-closed
gates: MIN_CONF = 70, strict integer syntax, no accounting-identity digit repair, no company/page/
coordinate/answer hardcoding, and output strictly PENDING or NEEDS_REVIEW (never VERIFIED).
"""
from __future__ import annotations

import argparse
import calendar
import copy
import datetime as dt
import hashlib
import json
import os
import re
import subprocess
import time
from pathlib import Path
from statistics import median
from typing import Any

try:
    from . import coordinate_binder as b
except ImportError:
    import coordinate_binder as b

SCHEMA_VERSION = "b-generalized-table-extraction-r16-v1"
MIN_CONF = 70.0
SPECS = {s["indicator_key"]: s for s in b.SIX_INDICATOR_SPECS}

# Complete canonical Vietnamese financial labels (no qualifiers accepted).
LABELS = {
    "TOTAL_ASSETS": r"tong (?:cong )?tai san",
    "TOTAL_LIABILITIES": r"no phai tra",
    "TOTAL_EQUITY": r"von chu so huu",
    "NET_REVENUE": r"doanh thu thuan(?: ve ban hang va cung cap dich vu)?",
    "NET_PROFIT_AFTER_TAX": r"loi nhuan sau thue(?: tndn| thu nhap doanh nghiep)?",
    "OPERATING_CASH_FLOW": r"luu chuyen tien thuan tu hoat dong kinh doanh",
}

DATE = r"ngay\s+(\d{1,2})\s+thang\s+(\d{1,2})\s+nam\s+(\d{4})"
NUMERIC_BODY_RE = re.compile(r"\d[.,]\d{3}[.,]\d{3}")
ROW_CODE_RE = re.compile(r"^[0-9]{2,3}[a-z]?$")


def sha(p: str | Path) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def dump(p: str | Path, v: Any) -> None:
    Path(p).write_text(json.dumps(v, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def fold(s: str) -> str:
    return re.sub(r"\s+", " ", b.fold(s)).strip()


def txt(ws: list[dict[str, Any]]) -> str:
    return " ".join(t["text"] for t in ws)


def date_of(m: re.Match[str]) -> dt.date:
    return dt.date(int(m[3]), int(m[2]), int(m[1]))


def confidence(ws: list[dict[str, Any]]) -> float:
    return min((t["conf"] for t in ws), default=-1.0)


def inside(t: dict[str, Any], l: float, r: float) -> bool:
    return l < b.cx(t) < r


def clean_border(ws: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Omit only standalone vertical bar / pure border-rule tokens. Never mutate digits or words."""
    return [t for t in ws if t["text"].strip() not in ("|", "—", "–", "_", "=")]


def strip_outer_border_tokens(ws: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Strip outer-edge pure non-alphanumeric border glyphs while retaining raw tokens for provenance."""
    kept = list(ws)
    excluded: list[dict[str, Any]] = []
    while kept and not re.search(r"[a-z0-9]", fold(kept[-1]["text"])):
        excluded.append(kept.pop())
    while kept and not re.search(r"[a-z0-9]", fold(kept[0]["text"])):
        excluded.append(kept.pop(0))
    return kept, excluded


def header_text(ws: list[dict[str, Any]]) -> str:
    """Join header words stripping standalone '|' border characters only for semantic header parsing."""
    return fold(" ".join(t["text"].strip("|") for t in ws if t["text"].strip("|")))


def parse_header(text: str, stmt: str) -> dict[str, Any] | None:
    """Parse explicit Vietnamese date or duration column headers (TT200/TT99)."""
    f = fold(text)
    if stmt == "BALANCE_SHEET":
        m = re.fullmatch(DATE, f)
        if m:
            try:
                end = date_of(m)
            except ValueError:
                return None
            return dict(end=end.isoformat(), start=None, duration=None, role="POINT_IN_TIME")
        d = b._parse_date_token(f)
        if d is not None:
            return dict(end=d.isoformat(), start=None, duration=None, role="POINT_IN_TIME")
        return None
    m = re.fullmatch(
        r"cho ky ke toan (quy\s+(?:[1-4]|i|ii|iii|iv)|(?:\d{1,2}|chin|sau|ba|muoi hai) thang) ket thuc " + DATE,
        f,
    )
    if not m:
        return None
    duration = m[1]
    try:
        end = dt.date(int(m[4]), int(m[3]), int(m[2]))
    except ValueError:
        return None
    if end.day != calendar.monthrange(end.year, end.month)[1]:
        return None
    if duration.startswith("quy "):
        q_raw = duration.split()[1]
        q = {"i": 1, "ii": 2, "iii": 3, "iv": 4}.get(q_raw, int(q_raw) if q_raw.isdigit() else 0)
        if end.month != 3 * q:
            return None
        months = 3
        role = "QUARTER"
    else:
        word = duration.removesuffix(" thang")
        months = {"chin": 9, "sau": 6, "ba": 3, "muoi hai": 12}.get(word, int(word) if word.isdigit() else 0)
        role = "EXPLICIT_MONTH_DURATION"
        if not 1 <= months <= 12:
            return None
    idx = end.year * 12 + end.month - 1 - months + 1
    start = dt.date(idx // 12, idx % 12 + 1, 1)
    return dict(end=end.isoformat(), start=start.isoformat(), duration=months, role=role)


def exact_label(key: str, raw: str, code: str) -> bool:
    """Exact complete target label validation; rejects any semantic qualifiers."""
    f = fold(raw)
    # Apostrophe is an OCR punctuation artifact in Vietnamese label text only.
    # Do not normalize any characters in numeric values or codes.
    f = re.sub(r"(?<=\w)[’'](?=\s|$)", "", f)
    # Strip optional leading VAS section/item prefix (e.g., 'A.', 'C-', '18.', 'II.')
    f = re.sub(r"^(?:[a-z]|[ivx]+|\d+)\s*[.)\-–—]\s*", "", f)
    # Arithmetic suffix retained as evidence, validated if present; never determines value.
    m = re.search(r"\s*\(\s*(\d{2,3})\s*=\s*[0-9+\-–\s]+\)\s*$", f)
    if m:
        if int(m[1]) != int(code):
            return False
        f = f[: m.start()].strip()
    return bool(re.fullmatch(LABELS[key], f))


def pixel_grid(pg: Any, width: int) -> list[float] | None:
    """Optional R15 pixel vertical-rule grid detector (requires numpy + scipy + rendered PDF page)."""
    try:
        import numpy as np
        from scipy.ndimage import binary_opening
    except ImportError:
        return None
    a = np.asarray(pg.render(scale=2).to_pil().convert("L")) < 100
    score = binary_opening(a, structure=np.ones((max(35, a.shape[0] // 18), 1), bool)).sum(axis=0)
    ids = np.flatnonzero(score > a.shape[0] * 0.25)
    groups = [g for g in np.split(ids, np.where(np.diff(ids) > 5)[0] + 1) if len(g)]
    xs = [float((g[0] + g[-1]) / 2) * width / a.shape[1] for g in groups]
    if len(xs) not in (6, 8) or min(np.diff(xs), default=0) < width * 0.025:
        return None
    return xs


def detect_tsv_table_geometry(
    words: list[dict[str, Any]],
    page_size: tuple[int, int] | list[int],
    *,
    skew_slope: float = 0.0,
) -> tuple[list[float] | None, dict[str, Any]]:
    """Generalized pure-TSV column geometry detector for BOTH bordered and borderless tables.

    Discovers [label_l, code_l, code_r, val_0_l, ..., val_k_r] (length 6 for 2-col, 8 for 4-col)
    from right-aligned numeric x1 clustering, vertical VAS code alignment, horizontal whitespace
    valleys, and optional vertical '|' border-token corroboration. Fail-closed on ambiguity.
    """
    if not words or not page_size or len(page_size) != 2:
        return None, {"mode": "UNSUPPORTED", "reason": "MISSING_WORDS_OR_PAGE_SIZE"}
    page_w, page_h = float(page_size[0]), float(page_size[1])
    if page_w <= 0 or page_h <= 0:
        return None, {"mode": "UNSUPPORTED", "reason": "INVALID_PAGE_SIZE"}

    hs = [t["h"] for t in words if 8 <= t["h"] <= 120]
    h_med = float(median(hs)) if hs else 24.0

    # 1. Collect valid formatted numeric body amounts below the top title strip.
    # Prefer thousands-formatted or >= 5-digit numbers so 4-digit header years (e.g., 2025/2026)
    # and 2-3 digit row/note codes never pollute body-column right-edge clustering.
    nums = [
        t for t in words
        if t["y"] > page_h * 0.10
        and b.parse(t["text"]) is not None
        and ("." in t["text"] or "," in t["text"] or len(re.sub(r"[^0-9]", "", t["text"])) >= 5)
    ]
    if len(nums) < 4:
        nums = [
            t for t in words
            if t["y"] > page_h * 0.10
            and b.parse(t["text"]) is not None
            and len(re.sub(r"[^0-9]", "", t["text"])) >= 4
            and not re.fullmatch(r"(?:19|20)\d{2}", t["text"])
        ]
    if len(nums) < 4:
        return None, {"mode": "UNSUPPORTED", "reason": "INSUFFICIENT_NUMERIC_TOKENS", "count": len(nums)}

    # 2. Cluster numeric tokens by deskewed right edge (x1) using bounded-diameter clustering
    # (against cluster anchor rather than single-linkage chaining) so outliers never bridge valleys.
    x1_tol = max(1.8 * h_med, 40.0)

    def _x1_eff(t: dict[str, Any]) -> float:
        return (t["x"] + t["w"]) + skew_slope * (b.cy(t) - page_h * 0.5)

    ordered = sorted(nums, key=_x1_eff)
    raw_clusters: list[list[dict[str, Any]]] = []
    for t in ordered:
        xe = _x1_eff(t)
        if not raw_clusters or (xe - _x1_eff(raw_clusters[-1][0])) > x1_tol:
            raw_clusters.append([t])
        else:
            raw_clusters[-1].append(t)

    # Corroborated value columns require >= 2 aligned numeric tokens.
    val_clusters = [cl for cl in raw_clusters if len(cl) >= 2]
    # Filter out spurious left-margin numbers if >4 clusters exist? Fail-closed: only accept exact 2 or 4!
    if len(val_clusters) not in (2, 4):
        return None, {
            "mode": "UNSUPPORTED",
            "reason": "VALUE_COLUMN_COUNT_UNSUPPORTED",
            "cluster_count": len(val_clusters),
        }

    # Verify strict horizontal separation between adjacent numeric column envelopes.
    envelopes = [
        {
            "min_x0": min(t["x"] for t in cl),
            "max_x1": max(t["x"] + t["w"] for t in cl),
            "med_x1": float(median(t["x"] + t["w"] for t in cl)),
            "count": len(cl),
        }
        for cl in val_clusters
    ]
    min_valley = max(6.0, 0.2 * h_med)
    for i in range(len(envelopes) - 1):
        if envelopes[i + 1]["min_x0"] - envelopes[i]["max_x1"] < min_valley:
            return None, {
                "mode": "UNSUPPORTED",
                "reason": "OVERLAPPING_VALUE_CLUSTERS",
                "pair": [i, i + 1],
                "envelopes": envelopes,
            }

    first_val_x0 = envelopes[0]["min_x0"]

    # 3. Detect vertical '|' border-bar clusters (present on bordered tables like KDC).
    bar_toks = [t for t in words if t["text"] == "|"]
    bar_xs: list[float] = []
    if bar_toks:
        b_ordered = sorted(b.cx(t) for t in bar_toks)
        b_cl: list[list[float]] = []
        for x in b_ordered:
            if not b_cl or x - b_cl[-1][-1] > max(1.0 * h_med, 25.0):
                b_cl.append([x])
            else:
                b_cl[-1].append(x)
        bar_xs = [float(median(cl)) for cl in b_cl if len(cl) >= 2]

    def _pick_boundary(lo: float, hi: float, *, right_aligned_pad: bool = False) -> tuple[float, bool]:
        """Pick corroborated vertical bar inside (lo, hi) if unique, else whitespace valley."""
        hits = [bx for bx in bar_xs if lo < bx < hi]
        if len(hits) == 1:
            return hits[0], True
        if right_aligned_pad:
            gap = hi - lo
            return lo + min(0.45 * gap, max(0.6 * h_med, 14.0)), False
        return (lo + hi) / 2.0, False

    # 4. Locate vertical VAS row-code column strictly left of first_val_x0.
    lines = b._group_lines(words, skew_slope=skew_slope)
    code_cands: list[tuple[dict[str, Any], list[dict[str, Any]]]] = []
    for ln in lines:
        # Must carry at least one numeric amount in the discovered value clusters
        if not any(t["x"] >= first_val_x0 - min_valley and b.parse(t["text"]) is not None for t in ln):
            continue
        for t in ln:
            if t["x"] + t["w"] < first_val_x0 - min_valley and ROW_CODE_RE.fullmatch(t["text"]):
                # Require at least one alphabetic label token to the left on same or immediately preceding line
                if any(w["x"] + w["w"] < t["x"] and re.search(r"[a-z]", fold(w["text"])) for w in ln):
                    code_cands.append((t, ln))

    if len(code_cands) < 2:
        return None, {
            "mode": "UNSUPPORTED",
            "reason": "CODE_COLUMN_UNRESOLVED",
            "code_candidate_count": len(code_cands),
        }

    # Cluster code_cands by center x to isolate the true vertical code column from stray note numbers.
    c_ordered = sorted(code_cands, key=lambda pair: b.cx(pair[0]))
    c_clusters: list[list[tuple[dict[str, Any], list[dict[str, Any]]]]] = []
    c_tol = max(2.2 * h_med, 55.0)
    for pair in c_ordered:
        if not c_clusters or (b.cx(pair[0]) - b.cx(c_clusters[-1][-1][0])) > c_tol:
            c_clusters.append([pair])
        else:
            c_clusters[-1].append(pair)

    # Prefer the largest cluster of distinct VAS row codes (codes >= 10, mostly multiples of 10 or 2-3 digits)
    def _code_cluster_score(cl: list[tuple[dict[str, Any], list[dict[str, Any]]]]) -> tuple[int, int]:
        distinct = {p[0]["text"] for p in cl}
        vas_like = sum(1 for c in distinct if len(c) in (2, 3) and c.isdigit() and (int(c) % 10 == 0 or int(c) >= 100))
        return (vas_like, len(distinct))

    best_code_cl = max(c_clusters, key=_code_cluster_score)
    if len({p[0]["text"] for p in best_code_cl}) < 2:
        return None, {"mode": "UNSUPPORTED", "reason": "CODE_COLUMN_INSUFFICIENT_DISTINCT"}

    code_toks = [p[0] for p in best_code_cl]
    code_x0 = min(t["x"] for t in code_toks)
    code_x1 = max(t["x"] + t["w"] for t in code_toks)

    # Label column right envelope on coded rows (excluding '|' bars and tokens inside code column)
    label_rights = [
        w["x"] + w["w"]
        for c_tok, ln in best_code_cl
        for w in ln
        if w["x"] + w["w"] < code_x0 - 2.0 and w["text"] != "|"
    ]
    label_lefts = [
        w["x"]
        for c_tok, ln in best_code_cl
        for w in ln
        if w["x"] + w["w"] < code_x0 - 2.0 and w["text"] != "|"
    ]
    if not label_rights or not label_lefts:
        return None, {"mode": "UNSUPPORTED", "reason": "LABEL_COLUMN_EMPTY"}

    x_label_l = max(0.0, min(label_lefts) - max(1.0 * h_med, 20.0))
    label_max_r = max(label_rights)
    bar_hits = 0

    x_code_l, hit = _pick_boundary(label_max_r, code_x0)
    bar_hits += int(hit)

    # Note column (between code_x1 and first_val_x0): check if note tokens or bar exist
    note_toks = [
        w for _, ln in best_code_cl for w in ln
        if code_x1 + 4.0 < w["x"] and w["x"] + w["w"] < first_val_x0 - 4.0 and w["text"] != "|"
    ]
    if note_toks:
        note_min_x0 = min(t["x"] for t in note_toks)
        note_max_x1 = max(t["x"] + t["w"] for t in note_toks)
        x_code_r, hit1 = _pick_boundary(code_x1, note_min_x0)
        x_val_0_l, hit2 = _pick_boundary(note_max_x1, first_val_x0)
        bar_hits += int(hit1) + int(hit2)
    else:
        # Check for bars between code_x1 and first_val_x0 (e.g., empty note column in ruled table)
        mid_bars = sorted(bx for bx in bar_xs if code_x1 < bx < first_val_x0)
        if len(mid_bars) >= 2:
            x_code_r, x_val_0_l = mid_bars[0], mid_bars[-1]
            bar_hits += 2
        else:
            gap = first_val_x0 - code_x1
            if gap >= page_w * 0.06:
                x_code_r = code_x1 + gap * 0.38
                x_val_0_l = code_x1 + gap * 0.72
            else:
                x_code_r = code_x1 + gap * 0.45
                x_val_0_l = code_x1 + gap * 0.55

    # Ensure code column width is at least 2.5% of page width
    if x_code_r - x_code_l < page_w * 0.025:
        pad = (page_w * 0.026 - (x_code_r - x_code_l)) / 2.0
        if x_code_l - pad > label_max_r and x_code_r + pad < x_val_0_l:
            x_code_l -= pad
            x_code_r += pad

    # Build inter-value boundaries (hugging col[i].max_x1 when borderless so col[i+1] can grow leftward)
    val_bounds: list[float] = [x_val_0_l]
    for i in range(len(envelopes) - 1):
        bv, hit = _pick_boundary(envelopes[i]["max_x1"], envelopes[i + 1]["min_x0"], right_aligned_pad=True)
        bar_hits += int(hit)
        val_bounds.append(bv)
    right_bars = [bx for bx in bar_xs if bx > envelopes[-1]["max_x1"]]
    if right_bars:
        x_val_end = right_bars[0]
        bar_hits += 1
    else:
        x_val_end = min(page_w, envelopes[-1]["max_x1"] + max(1.5 * h_med, 35.0))
    val_bounds.append(x_val_end)

    xs = [round(v, 2) for v in ([x_label_l, x_code_l, x_code_r] + val_bounds)]
    if len(xs) not in (6, 8) or any(xs[i + 1] <= xs[i] for i in range(len(xs) - 1)):
        return None, {"mode": "UNSUPPORTED", "reason": "INVALID_BOUNDARY_ORDER", "xs": xs}
    if min(xs[i + 1] - xs[i] for i in range(len(xs) - 1)) < page_w * 0.020:
        return None, {"mode": "UNSUPPORTED", "reason": "COLUMN_TOO_NARROW", "xs": xs}

    mode = "TSV_BORDERED_CLUSTER" if bar_hits >= 2 else "TSV_BORDERLESS_CLUSTER"
    return xs, {
        "mode": mode,
        "bar_corroborated_boundaries": bar_hits,
        "code_token_count": len(code_toks),
        "value_envelopes": envelopes,
        "xs": xs,
    }


def detect_table_geometry(
    words: list[dict[str, Any]],
    page_size: tuple[int, int] | list[int],
    *,
    pdf_page: Any = None,
    skew_slope: float = 0.0,
) -> tuple[list[float] | None, dict[str, Any]]:
    """Detect table boundaries via PIXEL_GRID (if available) or generalized pure-TSV clustering."""
    if pdf_page is not None and page_size:
        pxs = pixel_grid(pdf_page, int(page_size[0]))
        if pxs is not None:
            return pxs, {"mode": "PIXEL_GRID", "xs": [round(v, 2) for v in pxs]}
    return detect_tsv_table_geometry(words, page_size, skew_slope=skew_slope)


def anchor_labels(lines: list[list[dict[str, Any]]], xs: list[float], spec: dict[str, Any]) -> list[dict[str, Any]]:
    """Group body rows via complete amount-aligned lines; attach preceding wrapped label lines."""
    candidates: list[dict[str, Any]] = []
    for i, ln in enumerate(lines):
        code = [t for t in ln if inside(t, xs[1], xs[2]) and t["text"].isdigit() and t["text"] in spec["codes"]]
        if len(code) != 1:
            continue
        c = code[0]
        if not any(inside(t, xs[3], xs[-1]) and (NUMERIC_BODY_RE.search(t["text"]) or b.parse(t["text"]) is not None) for t in ln):
            continue
        lab = [t for t in ln if inside(t, xs[0], xs[1]) and t["text"] != "|"]
        for prev in reversed(lines[:i]):
            if b.cy(c) - max(b.cy(t) for t in prev) > 4.2 * c["h"]:
                break
            if any(b.cx(t) >= xs[1] and re.search(r"\d", t["text"]) for t in prev):
                break
            prev_lab = [t for t in prev if inside(t, xs[0], xs[1]) and t["text"] != "|"]
            if not prev_lab:
                break
            lab = prev_lab + lab
        lab, excluded_border = strip_outer_border_tokens(lab)
        f = fold(txt(lab))
        f_dedup = b._collapse_ocr_double_vowels(f)
        req = spec["label_required_all"]
        if (
            all(s in f for s in req)
            or all(s in f_dedup for s in req)
            or (spec["indicator_key"] == "TOTAL_EQUITY" and "von chu" in f)
            or (spec["indicator_key"] == "TOTAL_LIABILITIES" and "phai tra" in f)
        ):
            candidates.append(dict(code=c, label=lab, excluded_border=excluded_border, line=ln, index=i))
    return candidates


def _box_overlap_ratio(a: list[float], b_box: list[float]) -> tuple[float, float]:
    ax0, ay0, ax1, ay1 = a
    bx0, by0, bx1, by1 = b_box
    ix = max(0.0, min(ax1, bx1) - max(ax0, bx0))
    iy = max(0.0, min(ay1, by1) - max(ay0, by0))
    min_w = max(1.0, min(ax1 - ax0, bx1 - bx0))
    min_h = max(1.0, min(ay1 - ay0, by1 - by0))
    return ix / min_w, iy / min_h


class OCR:
    """Bounded crop OCR + deterministic pinned cached-region replay (works with or without PIL/Tesseract)."""

    def __init__(self, out: Path, td: Path | None, max_calls: int, prior: Path | None = None):
        self.out = out
        self.td = td
        self.max_calls = max_calls
        self.receipts: list[dict[str, Any]] = []
        self.new_calls = 0
        self.prior = prior
        self.cached: list[dict[str, Any]] = json.loads((prior / "ocr_receipts.json").read_text(encoding="utf-8")) if prior else []

    def crop(self, im: Any, box: tuple[float, float, float, float], page: int, kind: str, psm: int = 6) -> dict[str, Any] | None:
        if len(self.receipts) >= 24:
            raise ValueError("REGION_BUDGET")
        x, y, x1, y1 = map(round, box)

        # Pure-TSV deterministic cached-region replay (no PIL/pypdfium2 required when prior cache is pinned)
        if im is None:
            if not self.prior or not self.cached:
                return None
            matches = []
            for r in self.cached:
                if r["page"] != page or r["kind"] != kind:
                    continue
                rx, ry = _box_overlap_ratio([x, y, x1, y1], r["bbox"])
                if rx >= 0.70 and ry >= 0.50:
                    matches.append(r)
            if len(matches) != 1:
                return None
            prior_rec = matches[0]
            tsv_name = prior_rec["tsv_file"]
            crop_name = prior_rec["crop_file"]
            if Path(tsv_name).name != tsv_name or Path(crop_name).name != crop_name:
                raise ValueError("cache path")
            source_tsv = self.prior / tsv_name
            source_crop = self.prior / crop_name
            if sha(source_tsv) != prior_rec["tsv_sha256"] or sha(source_crop) != prior_rec["crop_sha256"]:
                raise ValueError("cached region hash mismatch")
            ident = f"cell_{len(self.receipts):02}"
            raw = self.out / (ident + ".tsv")
            raw.write_bytes(source_tsv.read_bytes())
            ws = b.load(raw)
            ordered = [t for ln in b._group_lines(ws) for t in ln]
            rec = dict(
                page=page,
                kind=kind,
                bbox=prior_rec["bbox"],
                requested_bbox=[x, y, x1, y1],
                crop_sha256=prior_rec["crop_sha256"],
                crop_file=crop_name,
                tsv_file=raw.name,
                tsv_sha256=sha(raw),
                execution_mode="PINNED_STORED_TSV_REPLAY_NO_RENDER",
                tokens=ws,
                raw_text=txt(ordered),
                min_conf=confidence(ws),
            )
            self.receipts.append(rec)
            return rec

        # Pixel-rendered mode (identical strict provenance contract to R15)
        if not (0 <= x < x1 <= im.width and 0 <= y < y1 <= im.height):
            raise ValueError("crop_bounds")
        ident = f"cell_{len(self.receipts):02}"
        impath = self.out / (ident + ".png")
        raw = self.out / (ident + ".tsv")
        im.crop((x, y, x1, y1)).save(impath)
        rec = dict(page=page, kind=kind, bbox=[x, y, x1, y1], crop_sha256=sha(impath), crop_file=impath.name, tsv_file=raw.name)
        self.receipts.append(rec)
        match = [r for r in self.cached if r["page"] == page and r["kind"] == kind and r["bbox"] == [x, y, x1, y1] and r["crop_sha256"] == rec["crop_sha256"]]
        if len(match) > 1:
            raise ValueError("ambiguous cached region")
        if match:
            prior_rec = match[0]
            source = self.prior / prior_rec["tsv_file"]
            if Path(prior_rec["tsv_file"]).name != prior_rec["tsv_file"] or Path(prior_rec["crop_file"]).name != prior_rec["crop_file"]:
                raise ValueError("cache path")
            if sha(source) != prior_rec["tsv_sha256"] or sha(self.prior / prior_rec["crop_file"]) != rec["crop_sha256"]:
                raise ValueError("cached region hash mismatch")
            raw.write_bytes(source.read_bytes())
            rec["execution_mode"] = "STORED_TSV_REPLAY"
        else:
            if self.new_calls >= self.max_calls:
                raise ValueError("OCR_BUDGET")
            if self.td is None:
                raise ValueError("TESSDATA_REQUIRED")
            self.new_calls += 1
            rec["execution_mode"] = "NEW_LOCAL_OCR"
            r = subprocess.run(
                ["tesseract", str(impath), "stdout", "--tessdata-dir", str(self.td), "-l", "vie+eng", "--psm", str(psm), "tsv"],
                env={"PATH": os.environ["PATH"], "OMP_THREAD_LIMIT": "1", "LANG": "C.UTF-8"},
                timeout=15,
                capture_output=True,
                check=True,
            )
            raw.write_bytes(r.stdout)
        rec["tsv_sha256"] = sha(raw)
        ws = b.load(raw)
        ordered = [t for ln in b._group_lines(ws) for t in ln]
        rec["tokens"] = ws
        rec["raw_text"] = txt(ordered)
        rec["min_conf"] = confidence(ws)
        return rec


def _extract_unit_anchor(words: list[dict[str, Any]], lines: list[list[dict[str, Any]]], m: dict[str, Any]) -> tuple[dict[str, Any] | None, float | None]:
    """Locate explicit VND declaration line above table body (standalone 'VND' or 'Đơn vị tính: VND')."""
    unit_lines = [ln for ln in lines if len(ln) == 1 and fold(txt(ln)) == "vnd" and confidence(ln) >= MIN_CONF]
    if len(unit_lines) == 1:
        u = unit_lines[0][0]
        return u, float(u["y"] + u["h"])
    u_info = m.get("unit") or {}
    if u_info.get("status") == "DECLARED" and u_info.get("unit_code") == "VND" and u_info.get("evidence"):
        ev0 = u_info["evidence"][0]
        tok_ids = set(ev0.get("token_ids") or [])
        utoks = [t for t in words if t["id"] in tok_ids]
        if utoks and confidence(utoks) >= MIN_CONF:
            return (
                {"text": ev0["text"], "y": min(t["y"] for t in utoks), "h": max(t["y"] + t["h"] for t in utoks) - min(t["y"] for t in utoks), "token_ids": list(tok_ids), "min_conf": confidence(utoks)},
                float(max(t["y"] + t["h"] for t in utoks)),
            )
    return None, None


def headers(
    words: list[dict[str, Any]],
    xs: list[float],
    stmt: str,
    im: Any,
    page_size: tuple[int, int] | list[int],
    n: int,
    ocr: OCR,
    m: dict[str, Any],
    *,
    inherited_unit: dict[str, Any] | None = None,
) -> tuple[dict[str, Any] | None, str | None]:
    """Resolve multi-line explicit date/duration column headers inside discovered column bands."""
    lines = b._group_lines(words)
    page_h = float(im.height if im is not None else page_size[1])
    unit_tok, top = _extract_unit_anchor(words, lines, m)
    if unit_tok is None and inherited_unit is not None:
        unit_tok = inherited_unit
        # Estimate top from statement title line
        stmt_ev = m.get("statement_evidence") or []
        top = float(max(e["line_y"] for e in stmt_ev) + 35.0) if stmt_ev else page_h * 0.12
    if unit_tok is None or top is None:
        return None, "UNIT_UNRESOLVED"

    # First amount-bearing body row defines header lower bound.
    body = [
        ln for ln in lines
        if min(t["y"] for t in ln) > top
        and any(inside(t, xs[3], xs[-1]) and NUMERIC_BODY_RE.search(t["text"]) for t in ln)
    ]
    if not body:
        return None, "BODY_UNRESOLVED"
    bottom = float(min(t["y"] for t in body[0]))
    if not 20.0 < bottom - top < page_h * 0.25:
        return None, "HEADER_GEOMETRY"

    cols: list[dict[str, Any]] = []
    for c in range(3, len(xs) - 1):
        ws = [t for ln in lines for t in ln if t["y"] >= top and t["y"] + t["h"] <= bottom and inside(t, xs[c], xs[c + 1])]
        ws = clean_border(ws)
        raw = header_text(ws)
        p = parse_header(raw, stmt)
        evidence: dict[str, Any] | None = dict(tokens=ws, raw_text=raw, source="STORED_TSV")
        if p is None or confidence(ws) < MIN_CONF:
            crop_ev = ocr.crop(im, (xs[c] + 7, top + 6, xs[c + 1] - 7, bottom - 9), n, "HEADER")
            if crop_ev is not None:
                evidence = crop_ev
                p = parse_header(evidence["raw_text"], stmt) if evidence["min_conf"] >= MIN_CONF else None
        if p is None:
            return None, "HEADER_COLUMN_UNRESOLVED"
        cols.append(dict(index=c, **p, evidence=evidence))
    if len({(c["end"], c["start"]) for c in cols}) != len(cols):
        return None, "DUPLICATE_PERIOD"
    return dict(columns=cols, unit_token=unit_tok, bounds=[top, bottom]), None


def possible_unbound_row(words: list[dict[str, Any]], spec: dict[str, Any]) -> bool:
    """A plausible same-label/code row outside the supported table cannot be silently discarded."""
    lines = b._group_lines(words)
    for i, ln in enumerate(lines):
        if not any(t["text"] in spec["codes"] for t in ln):
            continue
        nearby = [t for line in lines[max(0, i - 1) : i + 2] for t in line]
        f = fold(txt(nearby))
        if all(k in f for k in spec["label_required_all"]):
            return True
    return False


def evaluate(
    pages: list[dict[str, Any]],
    pdf: Any | None,
    period: str | None,
    scope: str | None,
    ocr: OCR,
    flow_start: str | None,
    *,
    document_sha256: str | None = None,
    notes_accounting_evidence: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Evaluate 1..9 pages with unified bordered + borderless geometric table extraction.

    Works BOTH with a live `pdf` (`pypdfium2.PdfDocument`) AND in pure-TSV mode (`pdf=None`)
    using pinned stored TSVs + optional pinned cached region OCR receipts.
    Never treats runner parameters as source evidence: `scope`, `period`, and `flow_start`
    are derived from source OCR tokens when omitted, and always cross-checked against printed text.
    """
    results: dict[str, list[dict[str, Any]]] = {k: [] for k in SPECS}
    scans: list[dict[str, Any]] = []
    unresolved: dict[str, list[int]] = {k: [] for k in SPECS}

    if not 1 <= len(pages) <= 9:
        raise ValueError("PAGE_BUDGET")
    if pdf is not None and any(not 1 <= p["page"] <= len(pdf) for p in pages):
        raise ValueError("PAGE_BUDGET")

    # Derive unique source scope across all non-notes pages; fail closed on any conflict.
    observed_scopes: set[str] = set()
    for pg in pages:
        m = b.extract_page_metadata(pg["words"], pg["page"])
        if m.get("is_notes_page"):
            continue
        if m.get("scope_reason") == "CONFLICTING_SCOPE":
            observed_scopes.update({"CONFLICT_A", "CONFLICT_B"})
        elif m.get("scope"):
            observed_scopes.add(m["scope"])
    if len(observed_scopes) > 1 or (scope is not None and observed_scopes and observed_scopes != {scope}):
        return dict(
            schema=SCHEMA_VERSION,
            six_indicators={
                k: dict(
                    indicator_key=k,
                    status="NEEDS_REVIEW",
                    verification_status="NOT_PERFORMED",
                    normalized_value_vnd=None,
                    reasons=["DOCUMENT_SCOPE_CONFLICT"],
                )
                for k in SPECS
            },
            scans=[],
        )
    effective_scope = next(iter(observed_scopes)) if len(observed_scopes) == 1 else None
    if effective_scope is None:
        return dict(
            schema=SCHEMA_VERSION,
            six_indicators={
                k: dict(
                    indicator_key=k,
                    status="NEEDS_REVIEW",
                    verification_status="NOT_PERFORMED",
                    normalized_value_vnd=None,
                    reasons=["SCOPE_MISSING_IN_SOURCE"],
                )
                for k in SPECS
            },
            scans=[],
        )

    last_unit_by_stmt: dict[str, dict[str, Any]] = {}
    last_title_dates_by_stmt: dict[str, set[str]] = {}

    for pg in pages:
        n = pg["page"]
        w, _ = b.normalize_coordinates(pg["words"], rotation=pg.get("rotation", 0), page_size=pg.get("page_size"))
        m = b.extract_page_metadata(w, n)
        stmt = m.get("statement_type")
        eligible = [s for s in SPECS.values() if s["statement_type"] == stmt]
        if not eligible or m.get("scope") != effective_scope or m["scope_status"] != "DECLARED":
            continue

        im = None
        pdf_page = None
        if pdf is not None:
            pdf_page = pdf[n - 1]
            wpt, hpt = pdf_page.get_size()
            if wpt * hpt * (300 / 72) ** 2 > 12000000:
                raise ValueError("RENDER_PIXEL_BUDGET")
            im = pdf_page.render(scale=300 / 72).to_pil()
            if list(im.size) != pg["page_size"]:
                raise ValueError("render dimension mismatch")

        skew = b._estimate_page_skew_slope(w)
        xs, geom_meta = detect_table_geometry(w, pg["page_size"], pdf_page=pdf_page, skew_slope=skew)
        if not xs:
            scans.append(dict(page=n, reason="GEOMETRY_UNSUPPORTED", geometry=geom_meta))
            for s in eligible:
                if possible_unbound_row(w, s):
                    unresolved[s["indicator_key"]].append(n)
            continue

        lines = b._group_lines(w, skew_slope=skew)
        found = [(s, r) for s in eligible for r in anchor_labels(lines, xs, s)]
        if not found:
            scans.append(dict(page=n, grid=xs, geometry=geom_meta, reason="NO_TARGET_INDICATOR_ON_PAGE", candidates=[]))
            u_cur = m.get("unit", {})
            if u_cur.get("status") == "DECLARED" and u_cur.get("unit_code") == "VND":
                ut, _ = _extract_unit_anchor(w, lines, m)
                if ut:
                    last_unit_by_stmt[stmt] = ut
            continue

        unit = m.get("unit", {})
        unit_ok = unit.get("status") == "DECLARED" and unit.get("unit_code") == "VND" and unit.get("unit_multiplier") == 1
        inh_unit = last_unit_by_stmt.get(stmt) if not unit_ok else None
        if not unit_ok and inh_unit is None:
            scans.append(dict(page=n, grid=xs, geometry=geom_meta, reason="UNIT_CONFLICT_OR_UNRESOLVED"))
            for s, _ in found:
                unresolved[s["indicator_key"]].append(n)
            continue

        h, err = headers(w, xs, stmt, im, pg["page_size"], n, ocr, m, inherited_unit=inh_unit)
        scans.append(dict(page=n, grid=xs, geometry=geom_meta, header=h, reason=err, candidates=[s["indicator_key"] for s, _ in found]))
        if not h:
            for s, _ in found:
                unresolved[s["indicator_key"]].append(n)
            continue

        if unit_ok and h.get("unit_token"):
            last_unit_by_stmt[stmt] = h["unit_token"]

        # Select target column strictly from printed source headers (latest end date, longest cumulative duration);
        # if caller supplied period/flow_start, enforce exact match without inventing source values.
        target_end = period if period is not None else max(col["end"] for col in h["columns"])
        cur = [c for c in h["columns"] if c["end"] == target_end]
        if stmt != "BALANCE_SHEET":
            if flow_start is not None:
                cur = [c for c in cur if c["start"] == flow_start]
            cur = sorted(cur, key=lambda c: c["duration"], reverse=True)
        if not cur:
            continue
        c = cur[0]
        if stmt == "BALANCE_SHEET" and len(cur) != 1:
            continue
        if stmt != "BALANCE_SHEET" and len(cur) > 1 and cur[1]["duration"] == c["duration"]:
            continue

        # Cross-check explicit source date in title; never infer requested end from runner parameters.
        titlelines = [ln for ln in lines if max(t["y"] + t["h"] for t in ln) < h["bounds"][0] and re.search(DATE, fold(txt(ln)))]
        try:
            ds = {date_of(re.search(DATE, fold(txt(ln)))).isoformat() for ln in titlelines if confidence(ln) >= MIN_CONF}
        except ValueError:
            ds = set()
        if ds:
            last_title_dates_by_stmt[stmt] = ds
        elif stmt in last_title_dates_by_stmt:
            ds = last_title_dates_by_stmt[stmt]

        for s, r in found:
            key = s["indicator_key"]
            code = r["code"]
            lab = r["label"]
            row = r["line"]
            reasons: list[str] = []

            rawlab = txt(lab)
            le: dict[str, Any] = dict(tokens=lab, raw_text=rawlab, source="STORED_TSV", excluded_border_tokens=r.get("excluded_border", []))
            if not exact_label(key, rawlab, code["text"]) or confidence(lab) < MIN_CONF:
                if not lab:
                    continue
                lo = min(t["y"] for t in lab)
                hi = max(t["y"] + t["h"] for t in lab)
                crop_le = ocr.crop(im, (xs[0] + 8, max(0, lo - 5), xs[1] - 8, hi + 5), n, "LABEL")
                if crop_le is not None:
                    le = crop_le
                    rawlab = le["raw_text"]
            if not exact_label(key, rawlab, code["text"]):
                reasons.append("SEMANTIC_LABEL_REVIEW_REQUIRED")
            if le.get("min_conf", confidence(lab)) < MIN_CONF:
                reasons.append("LABEL_LOW_CONFIDENCE")
            if code["conf"] < MIN_CONF:
                reasons.append("ROW_ANCHOR_LOW_CONFIDENCE")

            following = lines[r["index"] + 1 : r["index"] + 2]
            if following:
                ff = fold(txt(following[0]))
                if min(t["y"] for t in following[0]) - max(t["y"] + t["h"] for t in row) < 2 * code["h"] and re.search(
                    r"\b(truoc thay doi|sau thay doi|khong bao gom|loai tru)\b", ff
                ):
                    reasons.append("ADJACENT_QUALIFIER")

            cell = clean_border([t for t in row if inside(t, xs[c["index"]], xs[c["index"] + 1])])
            if len(cell) != 1 or b.parse(cell[0]["text"]) is None or cell[0]["conf"] < MIN_CONF:
                crop_ve = ocr.crop(im, (xs[c["index"]] + 7, code["y"] - 10, xs[c["index"] + 1] - 7, code["y"] + code["h"] + 10), n, "VALUE", 7)
                if crop_ve is not None:
                    ve = crop_ve
                    val = ve["raw_text"]
                    vconf = ve["min_conf"]
                    bbox = ve["bbox"]
                else:
                    ve = dict(tokens=cell, source="STORED_TSV_UNRESOLVED", raw_text=txt(cell))
                    val = cell[0]["text"] if len(cell) == 1 else None
                    vconf = cell[0]["conf"] if len(cell) == 1 else -1.0
                    bbox = [cell[0]["x"], cell[0]["y"], cell[0]["x"] + cell[0]["w"], cell[0]["y"] + cell[0]["h"]] if len(cell) == 1 else None
            else:
                t = cell[0]
                val = t["text"]
                vconf = t["conf"]
                bbox = [t["x"], t["y"], t["x"] + t["w"], t["y"] + t["h"]]
                ve = dict(tokens=cell, source="STORED_TSV_OR_OVERLAY", raw_text=val)

            v = b.parse(val) if isinstance(val, str) else None
            if v is None or vconf < MIN_CONF:
                reasons.append("VALUE_OR_UNIT_INVALID")

            profile = None
            if key == "TOTAL_ASSETS":
                profile, _ = b._context_evidence(w, n, h["bounds"][1], MIN_CONF, skew_slope=skew)
                if (
                    profile["status"] != "DECLARED"
                    and profile.get("regime") is None
                    and notes_accounting_evidence
                    and notes_accounting_evidence.get("attested")
                    and document_sha256
                ):
                    n_reg_info = notes_accounting_evidence.get("regime") or {}
                    if n_reg_info.get("status") == "DECLARED" and n_reg_info.get("regime"):
                        bs_form = profile.get("form")
                        n_reg = n_reg_info["regime"]
                        mapped_ac = (
                            b._ASSET_PROFILES.get((bs_form, n_reg))
                            if bs_form not in (None, "UNSUPPORTED")
                            else (n_reg_info.get("asset_code") if profile.get("status") == "MISSING" else None)
                        )
                        if mapped_ac:
                            profile = {
                                "form": bs_form,
                                "regime": n_reg,
                                "asset_code": mapped_ac,
                                "status": "DECLARED",
                                "regime_source": "SAME_DOCUMENT_NOTES_ACCOUNTING_REGIME_V1",
                                "document_sha256": document_sha256,
                                "evidence": list(profile.get("evidence") or []) + [
                                    {"kinds": ["NOTES_REGIME"], **e} for e in n_reg_info.get("evidence") or []
                                ],
                            }
                if profile["status"] != "DECLARED" or profile["asset_code"] != code["text"]:
                    reasons.append("ASSET_FORM_CODE_UNRESOLVED")

            if ds != {c["end"]}:
                reasons.append("TITLE_PERIOD_CONFLICT_OR_MISSING")

            results[key].append(
                dict(
                    indicator_key=key,
                    indicator_name_vi=s["indicator_name_vi"],
                    statement_type=stmt,
                    page=n,
                    row_code=code["text"],
                    row_label=rawlab,
                    raw_value=val,
                    parsed_value=v,
                    unit_code="VND",
                    unit_multiplier=1,
                    scope=effective_scope,
                    period_date=c["end"],
                    period_start=c["start"],
                    period_basis=c["role"],
                    column_role="CLOSE" if stmt == "BALANCE_SHEET" else "CURRENT",
                    column_header_text=c["evidence"]["raw_text"],
                    table_geometry_mode=geom_meta["mode"],
                    confidence=vconf,
                    bbox_raw=bbox,
                    label_evidence=le,
                    code_evidence=code,
                    value_evidence=ve,
                    period_evidence=c["evidence"],
                    title_period_evidence=titlelines,
                    source_scope_evidence=m["scope_evidence"],
                    unit_evidence=h["unit_token"],
                    asset_profile=profile,
                    reasons=reasons,
                    status="PENDING" if not reasons else "NEEDS_REVIEW",
                    verification_status="NOT_PERFORMED",
                    provenance_tier="REPORTED" if not reasons else "UNVERIFIED",
                    normalized_value_vnd=v if not reasons else None,
                )
            )

    out: dict[str, Any] = {}
    for k, rs in results.items():
        if unresolved[k]:
            out[k] = dict(
                indicator_key=k,
                status="NEEDS_REVIEW",
                verification_status="NOT_PERFORMED",
                provenance_tier="UNVERIFIED",
                normalized_value_vnd=None,
                reasons=["UNRESOLVED_ADDITIONAL_ROW"],
                unresolved_pages=unresolved[k],
                candidates=rs,
            )
        elif len(rs) == 1:
            out[k] = rs[0]
        else:
            out[k] = dict(
                indicator_key=k,
                status="NEEDS_REVIEW",
                verification_status="NOT_PERFORMED",
                provenance_tier="UNVERIFIED",
                normalized_value_vnd=None,
                reasons=["INDICATOR_NOT_FOUND" if not rs else "AMBIGUOUS_MULTIPLE_ROW_MATCHES"],
                candidates=rs,
            )
    return dict(schema=SCHEMA_VERSION, six_indicators=out, scans=scans)


def load_pages(run: Path, digest: str) -> list[dict[str, Any]]:
    """Load pinned page_* directories verifying PDF and TSV SHA-256."""
    pages = []
    for d in sorted(run.glob("page_*")):
        m = json.loads((d / "metadata.json").read_text(encoding="utf-8"))
        t = d / "ocr.tsv"
        if m["pdf_sha256"] != digest or sha(t) != m["tsv_sha256"] or m["binder_coordinate_rotation_deg"] != 0:
            raise ValueError("stored evidence mismatch")
        pages.append(
            dict(
                page=m["page"],
                words=b.load(t),
                rotation=0,
                page_size=m["render_dimensions"],
                source_document_sha256=digest,
            )
        )
    if len({p["page"] for p in pages}) != len(pages):
        raise ValueError("duplicate pages")
    return pages


def main() -> None:
    p = argparse.ArgumentParser(description="R16 Generalized Financial Table Extraction (bordered + borderless)")
    p.add_argument("--pdf", type=Path, default=None)
    p.add_argument("--sha256", required=True)
    p.add_argument("--run", type=Path, required=True)
    p.add_argument("--td", type=Path, default=None)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--period", required=True)
    p.add_argument("--scope", required=True)
    p.add_argument("--region", type=Path, default=None)
    p.add_argument("--cached", type=Path, default=None)
    p.add_argument("--flow-start", required=True)
    p.add_argument("--issuer", required=True)
    p.add_argument("--source-url", required=True)
    p.add_argument("--max-calls", type=int, default=0)
    a = p.parse_args()

    if not 0 <= a.max_calls <= 24:
        raise ValueError("OCR_BUDGET")
    if dt.date.fromisoformat(a.flow_start) > dt.date.fromisoformat(a.period):
        raise ValueError("INVALID_PERIOD")

    pdf = None
    if a.pdf is not None:
        if sha(a.pdf) != a.sha256 or a.pdf.stat().st_size > 12000000:
            raise ValueError("INPUT_IDENTITY_OR_BUDGET")
        try:
            import pypdfium2 as pdfium
            pdf = pdfium.PdfDocument(a.pdf)
        except ImportError:
            pdf = None

    if a.td is not None and a.max_calls > 0:
        if sha(a.td / "eng.traineddata") != "7d4322bd2a7749724879683fc3912cb542f19906c83bcc1a52132556427170b2":
            raise ValueError("TESSDATA_IDENTITY")
        if sha(a.td / "vie.traineddata") != "79df64caf7bcfb2a27df5042ecb6121e196eada34da774956995747636d5bfa1":
            raise ValueError("TESSDATA_IDENTITY")

    a.out.mkdir(parents=True, exist_ok=False)
    pages = load_pages(a.run, a.sha256)
    if a.region is not None:
        from replay_region import overlay
        receipt = json.loads((a.region / "receipt.json").read_text(encoding="utf-8"))
        if pdf is not None:
            import numpy as np
            from PIL import Image
            for i, r in enumerate(receipt["receipts"]):
                im = pdf[r["page"] - 1].render(scale=300 / 72).to_pil().crop(r["bbox"])
                if not np.array_equal(np.asarray(im), np.asarray(Image.open(a.region / f"p{r['page']}_{i}.png"))):
                    raise ValueError("region source pixels mismatch")
        pages = overlay(pages, receipt, a.region, a.sha256)

    o = OCR(a.out, a.td, a.max_calls, a.cached)
    started = time.monotonic()
    try:
        result = evaluate(pages, pdf, a.period, a.scope, o, a.flow_start)
        for f in result["six_indicators"].values():
            f.update(issuer=a.issuer, source_url=a.source_url, source_sha256=a.sha256)
        result.update(
            pdf_sha256=a.sha256,
            verification="NOT_PERFORMED",
            runtime_scope="LOCAL_OFFLINE_PURE_TSV_REPLAY" if pdf is None else "LOCAL_DIAGNOSTIC_NOT_R05_ATTESTED",
            new_ocr_calls=o.new_calls,
            replayed_region_calls=len(o.receipts) - o.new_calls,
            requested_flow_start=a.flow_start,
            elapsed_seconds=round(time.monotonic() - started, 3),
        )
        dump(a.out / "result.json", result)
        print(json.dumps({k: [v["status"], v.get("raw_value"), v["reasons"]] for k, v in result["six_indicators"].items()}, ensure_ascii=False))
    finally:
        dump(a.out / "ocr_receipts.json", o.receipts)


if __name__ == "__main__":
    main()
