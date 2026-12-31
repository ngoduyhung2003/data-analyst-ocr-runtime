"""Deterministic Vietnamese BCTC Table-of-Contents (Mục lục) page selector.

Zero hardcoded company names or fixed statement page numbers.
Given OCR word boxes from initial probe pages (typically pages 1..2), parses printed
TOC entries for the 3 primary statements (Balance Sheet, Income Statement, Cash Flow)
and the opening Notes page (accounting regime & fiscal year), resolves printed-to-PDF
page offset when cover/TOC pages precede printed page 1, and returns a bounded page list
strictly <= `max_total_pages` (default 9).
"""
from __future__ import annotations

import re
from typing import Any

try:
    from deploy import coordinate_binder as b
except ImportError:
    import coordinate_binder as b


_SECTION_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("BALANCE_SHEET", re.compile(r"(?:bang\s+can\s+doi\s+ke\s+toan|bao\s+cao\s+tinh\s+hinh\s+tai\s+chinh)")),
    ("INCOME_STATEMENT", re.compile(r"ket\s+qua\s+hoat\s+dong\s+kinh\s+doanh")),
    ("CASH_FLOW", re.compile(r"luu\s+chuyen\s+tien\s+te")),
    ("NOTES", re.compile(r"thuyet\s+minh\s+bao\s+cao\s+tai\s+chinh")),
]

_RANGE_TAIL_RE = re.compile(r"(\d{1,3})\s*(?:[-–—]\s*(\d{1,3}))?\s*$")


def _parse_toc_entries(probe_pages: list[dict[str, Any]]) -> tuple[int | None, dict[str, tuple[int, int]], list[dict[str, Any]]]:
    """Scan probe pages for a Vietnamese BCTC Table of Contents and extract printed page spans."""
    best_toc_page: int | None = None
    best_entries: dict[str, tuple[int, int]] = {}
    best_evidence: list[dict[str, Any]] = []

    for pg in sorted(probe_pages, key=lambda x: x["page"]):
        words = pg.get("words") or []
        lines = b._group_lines(words)
        found: dict[str, tuple[int, int]] = {}
        evidence: list[dict[str, Any]] = []
        has_toc_title = False

        for ln in lines:
            raw = " ".join(t["text"] for t in ln)
            fld = re.sub(r"\s+", " ", b.fold(raw)).strip()
            if "muc luc" in fld or "noi dung" in fld or "table of contents" in fld:
                has_toc_title = True
            for sec_key, pat in _SECTION_PATTERNS:
                if sec_key in found:
                    continue
                if not pat.search(fld):
                    continue
                # Extract trailing page number or range (e.g., "4 - 5", "6", "7-8", "9 - 54")
                # Ignore form codes like B01a-DN/HN or years like 2026 by removing them before tail match.
                cleaned = re.sub(r"\b(?:19|20)\d{2}\b", "", fld)
                cleaned = re.sub(r"\bb\s*0?[1239]a?\s*-\s*dn(?:\s*/\s*hn)?\b", "", cleaned)
                cleaned = re.sub(r"[.·•_]+", " ", cleaned).strip()
                m = _RANGE_TAIL_RE.search(cleaned)
                if not m:
                    continue
                p_start = int(m.group(1))
                p_end = int(m.group(2)) if m.group(2) else p_start
                if 1 <= p_start <= p_end <= 300:
                    found[sec_key] = (p_start, p_end)
                    evidence.append({
                        "toc_page": pg["page"],
                        "section": sec_key,
                        "raw_line": raw,
                        "printed_start": p_start,
                        "printed_end": p_end,
                    })

        # Accept as valid TOC if at least 2 primary sections (or 1 primary + Notes + TOC title) matched
        primary_hits = len(set(found) & {"BALANCE_SHEET", "INCOME_STATEMENT", "CASH_FLOW"})
        if primary_hits >= 2 or (has_toc_title and len(found) >= 2):
            if len(found) > len(best_entries):
                best_toc_page = pg["page"]
                best_entries = found
                best_evidence = evidence

    return best_toc_page, best_entries, best_evidence


def parse_toc_page_plan(
    probe_pages: list[dict[str, Any]],
    page_count: int,
    *,
    max_total_pages: int = 9,
) -> dict[str, Any]:
    """Select remaining OCR pages from TOC evidence strictly within `max_total_pages` total cap.

    Returns a plan dict with:
      - `already_ocred`: sorted page numbers already OCR'd in Phase 1
      - `next_pages`: sorted remaining PDF page numbers to OCR in Phase 2
      - `total_planned_pages`: total unique pages <= max_total_pages
      - `strategy`: 'TOC_GUIDED' or 'SEQUENTIAL_FALLBACK'
      - `page_offset`: integer added to printed TOC numbers to obtain 1-based PDF page indices
      - `toc_entries` & `toc_evidence`
    """
    already = sorted({int(pg["page"]) for pg in probe_pages})
    remaining_budget = max(0, max_total_pages - len(already))
    toc_page, entries, evidence = _parse_toc_entries(probe_pages)

    if not entries or remaining_budget == 0:
        fallback = [p for p in range(1, min(page_count, max_total_pages) + 1) if p not in already][:remaining_budget]
        return {
            "strategy": "SEQUENTIAL_FALLBACK",
            "toc_page": toc_page,
            "page_offset": 0,
            "already_ocred": already,
            "next_pages": fallback,
            "total_planned_pages": len(already) + len(fallback),
            "toc_entries": entries,
            "toc_evidence": evidence,
        }

    # Determine printed-to-PDF offset safely:
    # If the earliest TOC entry starts at printed page 1 or 2 while TOC itself sits on PDF page >= printed_start,
    # printed page 1 starts right after the TOC page (offset = toc_page).
    # Otherwise, if max(printed_end) <= page_count and earliest_start > toc_page, printed == PDF (offset = 0).
    earliest_printed = min(s for s, _ in entries.values())
    latest_printed = max(e for _, e in entries.values())
    offset = 0
    if toc_page is not None and earliest_printed <= toc_page:
        cand_offset = toc_page
        if latest_printed + cand_offset <= page_count:
            offset = cand_offset
    elif toc_page is not None and earliest_printed == 1 and toc_page >= 1:
        offset = min(toc_page, max(0, page_count - latest_printed))

    def clamp_range(span: tuple[int, int]) -> list[int]:
        s, e = span[0] + offset, span[1] + offset
        return [p for p in range(max(1, s), min(page_count, e) + 1) if p not in already]

    bs_pages = clamp_range(entries["BALANCE_SHEET"]) if "BALANCE_SHEET" in entries else []
    is_pages = clamp_range(entries["INCOME_STATEMENT"]) if "INCOME_STATEMENT" in entries else []
    cf_pages = clamp_range(entries["CASH_FLOW"]) if "CASH_FLOW" in entries else []
    notes_all = clamp_range(entries["NOTES"]) if "NOTES" in entries else []
    # Only need opening 1-2 Notes pages for accounting regime (Circular) & fiscal year declaration
    notes_opening = notes_all[:2]

    # Full ideal set: all BS + IS + CF + first Notes page (plus 2nd Notes page if budget allows)
    selected: list[int] = []

    def add_unique(cands: list[int], cap: int) -> None:
        for p in cands:
            if len(selected) >= cap:
                break
            if p not in selected and p not in already and 1 <= p <= page_count:
                selected.append(p)

    # First check if BS + IS + CF + opening Notes page 1 fits entirely in remaining_budget
    core_union = []
    for grp in (bs_pages, is_pages, cf_pages, notes_opening[:1]):
        for p in grp:
            if p not in core_union:
                core_union.append(p)

    if len(core_union) <= remaining_budget:
        add_unique(core_union, remaining_budget)
        # Use any spare slot for opening Notes page 2 (often where accounting regime/fiscal year lives!)
        add_unique(notes_opening[1:2], remaining_budget)
    else:
        # Prioritized allocation within strict <= 9 cap:
        # Guarantee opening Notes page 1 (for regime/FY), first page of IS, first page of CF,
        # first + last pages of BS (first has header/date/unit/scope, last/middle have totals 270/280/300/400).
        if notes_opening:
            add_unique(notes_opening[:1], remaining_budget)
        if bs_pages:
            add_unique([bs_pages[0], bs_pages[-1]] + bs_pages[1:-1], remaining_budget)
        if is_pages:
            add_unique([is_pages[0]] + is_pages[1:], remaining_budget)
        if cf_pages:
            add_unique([cf_pages[0]] + cf_pages[1:], remaining_budget)

    selected.sort()
    return {
        "strategy": "TOC_GUIDED",
        "toc_page": toc_page,
        "page_offset": offset,
        "already_ocred": already,
        "next_pages": selected,
        "total_planned_pages": len(already) + len(selected),
        "toc_entries": {k: list(v) for k, v in entries.items()},
        "toc_evidence": evidence,
        "mapped_pdf_pages": {
            "BALANCE_SHEET": bs_pages,
            "INCOME_STATEMENT": is_pages,
            "CASH_FLOW": cf_pages,
            "NOTES_OPENING": notes_opening,
        },
    }
