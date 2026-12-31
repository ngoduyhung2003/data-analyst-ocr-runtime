"""Generalized Dynamic Financial Document Page Discovery (R17).

Replaces blind SEQUENTIAL_FALLBACK when a Vietnamese BCTC PDF lacks a Table of
Contents (Mục lục). Driven strictly by observed page roles, structural cues,
and live Notes accounting evidence — NEVER hardcoding company names or fixed
page numbers.

Budget guarantee:
- Reuses all already-OCR'd pages first (0 new OCR calls).
- Enforces an immutable hard cap `max_new_full_pages` (default 9) across the
  entire discovery run, including all probing pages.
- Stops immediately once BS, IS, CF (with operating cash flow row), and
  same-document Notes accounting regime + fiscal year are all discovered.
"""
from __future__ import annotations

import re
import time
from typing import Any, Callable

try:
    from deploy import coordinate_binder as binder
    from deploy import document_structure as doc_struct
    from toc_selector import parse_toc_page_plan
except ImportError:
    import coordinate_binder as binder
    import document_structure as doc_struct
    from toc_selector import parse_toc_page_plan

MAX_NEW_FULL_PAGES_HARD_CAP = 9
MAX_NOTES_PROBE_PAGES = 4
MAX_CF_CONTINUATION_PAGES = 3


class PageBudgetExceeded(RuntimeError):
    """Raised if caller attempts to exceed the hard full-page OCR budget."""


def _page_has_cfo_signal(words: list[dict[str, Any]]) -> bool:
    """Check whether a CASH_FLOW_STATEMENT page already contains the Operating Cash Flow subtotal."""
    lines = binder._group_lines(words, skew_slope=binder._estimate_page_skew_slope(words))
    for ln in lines:
        raw = " ".join(t["text"] for t in ln)
        fld = re.sub(r"\s+", " ", binder.fold(raw)).strip()
        if "luu chuyen tien thuan tu" in fld and "kinh doanh" in fld:
            return True
    # Also recognize bound CF page containing code '20' / '020' in its code column
    res = binder.bind(words)
    if res.get("status") == "PENDING" and any(r.get("code") in {"20", "020"} for r in res.get("rows") or []):
        return True
    return False


def _notes_evidence_status(
    pages_by_no: dict[int, dict[str, Any]],
    role_map: dict[int, str],
    pdf_sha256: str,
    min_conf: float = 70.0,
) -> dict[str, Any]:
    """Evaluate Notes accounting regime & fiscal year evidence on currently discovered Notes pages."""
    notes_pnos = sorted(p for p, r in role_map.items() if r == doc_struct.ROLE_FINANCIAL_NOTES)
    if not notes_pnos:
        return {"regime_declared": False, "fy_declared": False, "notes_pages": []}

    ordered = []
    stub_results = []
    for pno in notes_pnos:
        pg = pages_by_no[pno]
        meta = pg.get("metadata") or {}
        ordered.append({
            "page": pno,
            "words": pg["words"],
            "rotation": meta.get("binder_coordinate_rotation_deg", 0),
            "page_size": meta.get("render_dimensions") or pg.get("page_size"),
            "source_document_sha256": pdf_sha256,
        })
        stub_results.append({
            "page": pno,
            "metadata": {"is_notes_page": True, "page_role": doc_struct.ROLE_FINANCIAL_NOTES},
        })

    ev = binder._extract_notes_accounting_evidence(ordered, stub_results, pdf_sha256, min_conf)
    return {
        "regime_declared": (ev.get("regime") or {}).get("status") == "DECLARED",
        "fy_declared": (ev.get("fiscal_year") or {}).get("status") == "DECLARED",
        "regime_status": (ev.get("regime") or {}).get("status"),
        "fy_status": (ev.get("fiscal_year") or {}).get("status"),
        "notes_pages": notes_pnos,
        "evidence": ev,
    }


def _classify_existing_page(pg: dict[str, Any]) -> dict[str, Any]:
    words = pg.get("words") or []
    skew = binder._estimate_page_skew_slope(words)
    lines = binder._group_lines(words, skew_slope=skew)
    return doc_struct.classify_page_role(lines, page=pg["page"])


def discover_document_pages(
    existing_pages: list[dict[str, Any]],
    page_count: int,
    ocr_page_fn: Callable[[int], dict[str, Any]],
    *,
    pdf_sha256: str,
    max_new_full_pages: int = MAX_NEW_FULL_PAGES_HARD_CAP,
    min_conf: float = 70.0,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Dynamically discover missing primary statements & opening Notes pages within a strict budget.

    Args:
        existing_pages: Already-OCR'd validated page dicts (reused at 0 cost).
        page_count: Total pages in the PDF.
        ocr_page_fn: Callback taking 1-based page number -> validated page dict.
        pdf_sha256: Attested 64-hex PDF SHA-256.
        max_new_full_pages: Hard cap on NEW full-page OCR calls (<= 9).
        min_conf: Confidence floor (>= 70.0).

    Returns:
        (all_pages_sorted, discovery_report)
    """
    if not (0 <= max_new_full_pages <= MAX_NEW_FULL_PAGES_HARD_CAP):
        raise PageBudgetExceeded(f"INVALID_PAGE_BUDGET:{max_new_full_pages}")

    t_start = time.monotonic()
    pages_by_no: dict[int, dict[str, Any]] = {int(p["page"]): p for p in existing_pages}
    reused_pages = sorted(pages_by_no.keys())
    role_info_map: dict[int, dict[str, Any]] = {}
    role_map: dict[int, str] = {}
    for pno, pg in sorted(pages_by_no.items()):
        ri = _classify_existing_page(pg)
        role_info_map[pno] = ri
        role_map[pno] = ri["role"]

    trace: list[dict[str, Any]] = []
    new_pages: list[int] = []

    def do_ocr(target_page: int, reason: str) -> str:
        if len(new_pages) >= max_new_full_pages:
            raise PageBudgetExceeded("NEW_FULL_PAGE_BUDGET_EXHAUSTED")
        if target_page in pages_by_no or not (1 <= target_page <= page_count):
            raise ValueError(f"INVALID_TARGET_PAGE:{target_page}")
        t0 = time.monotonic()
        pg = ocr_page_fn(target_page)
        elapsed = round(time.monotonic() - t0, 3)
        pages_by_no[target_page] = pg
        new_pages.append(target_page)
        ri = _classify_existing_page(pg)
        role_info_map[target_page] = ri
        role_map[target_page] = ri["role"]
        trace.append({
            "step": len(new_pages),
            "target_page": target_page,
            "reason": reason,
            "detected_role": ri["role"],
            "signals": ri["signals"],
            "elapsed_seconds": elapsed,
            "cumulative_new_pages": len(new_pages),
        })
        return ri["role"]

    # Step 1: Check if an explicit Table of Contents exists on already-OCR'd pages
    probe_list = [pages_by_no[p] for p in sorted(pages_by_no)]
    toc_plan = parse_toc_page_plan(probe_list, page_count, max_total_pages=len(pages_by_no) + max_new_full_pages)
    if toc_plan.get("strategy") == "TOC_GUIDED":
        for pno in toc_plan.get("next_pages") or []:
            if len(new_pages) >= max_new_full_pages:
                break
            if pno not in pages_by_no:
                do_ocr(pno, "TOC_GUIDED_MAPPED_PAGE")
        strategy = "TOC_GUIDED"
    else:
        strategy = "DYNAMIC_BOUNDARY_DISCOVERY"
        # Step 2: Evidence-driven dynamic boundary search when TOC is absent
        stop_reason = "BUDGET_EXHAUSTED"
        while len(new_pages) < max_new_full_pages:
            bs_pages = sorted(p for p, r in role_map.items() if r == doc_struct.ROLE_BALANCE_SHEET)
            is_pages = sorted(p for p, r in role_map.items() if r == doc_struct.ROLE_INCOME_STATEMENT)
            cf_pages = sorted(p for p, r in role_map.items() if r == doc_struct.ROLE_CASH_FLOW_STATEMENT)
            notes_pages = sorted(p for p, r in role_map.items() if r == doc_struct.ROLE_FINANCIAL_NOTES)
            cf_has_cfo = any(_page_has_cfo_signal(pages_by_no[p]["words"]) for p in cf_pages)
            notes_st = _notes_evidence_status(pages_by_no, role_map, pdf_sha256, min_conf=min_conf)

            # Early exit once all required sections + attested Notes regime/FY are present
            if bs_pages and is_pages and cf_pages and cf_has_cfo and notes_st["regime_declared"] and notes_st["fy_declared"]:
                stop_reason = "ALL_SECTIONS_AND_NOTES_EVIDENCE_FOUND"
                break

            next_target: int | None = None
            next_reason = ""

            # Priority 1: Still missing BS or IS -> advance sequentially from frontier
            if not bs_pages or not is_pages:
                cand = (max(pages_by_no) + 1) if pages_by_no else 1
                if cand <= page_count:
                    next_target = cand
                    next_reason = "FRONTIER_SCAN_FOR_BS_OR_IS"

            # Priority 2: Have BS & IS, still missing CASH_FLOW_STATEMENT
            elif not cf_pages:
                after_is = max(is_pages)
                # If Notes already discovered beyond IS, binary-search any un-OCR'd gap between IS and first Notes
                if notes_pages and notes_pages[0] > after_is + 1:
                    gap = [p for p in range(after_is + 1, notes_pages[0]) if p not in pages_by_no]
                    if gap:
                        next_target = gap[len(gap) // 2]
                        next_reason = "BINARY_PROBE_GAP_BETWEEN_IS_AND_NOTES_FOR_CF"
                if next_target is None:
                    known_after_is = sorted(p for p in pages_by_no if p >= after_is)
                    frontier = known_after_is[-1]
                    # Check if stuck in > 3 consecutive explanatory/unknown pages after IS -> bounded stride +2
                    non_primary_tail = 0
                    for p in reversed(known_after_is):
                        if role_map[p] in (doc_struct.ROLE_EXPLANATORY_REPORT, doc_struct.ROLE_UNKNOWN):
                            non_primary_tail += 1
                        else:
                            break
                    step = 2 if (non_primary_tail >= 3 and frontier + 2 <= page_count) else 1
                    cand = frontier + step
                    while cand <= page_count and cand in pages_by_no:
                        cand += 1
                    if cand <= page_count:
                        next_target = cand
                        next_reason = (
                            "STRIDED_PROBE_PAST_EXPLANATORY_FOR_CF"
                            if step > 1
                            else "FRONTIER_STEP_AFTER_IS_FOR_CF"
                        )

            # Priority 3: Found CF, but Operating Cash Flow subtotal not yet on discovered CF pages
            # Only step into CF continuation if the page immediately after CF has NOT already been classified
            # (e.g., if max(cf_pages) + 1 is already FINANCIAL_NOTES, CF ended -> fall through to Notes!).
            elif (
                not cf_has_cfo
                and len(cf_pages) < MAX_CF_CONTINUATION_PAGES
                and (max(cf_pages) + 1) <= page_count
                and (max(cf_pages) + 1) not in pages_by_no
            ):
                next_target = max(cf_pages) + 1
                next_reason = "CF_CONTINUATION_FOR_OPERATING_CASH_FLOW"

            # Priority 4: Have BS, IS, CF -> locate opening FINANCIAL_NOTES page (immediately after CF)
            elif not notes_pages:
                # Start scanning forward from max(cf_pages) + 1 (stepping past any remaining CF pages)
                anchor = max(cf_pages)
                cand = anchor + 1
                while cand <= page_count and cand in pages_by_no:
                    cand += 1
                if cand <= page_count:
                    next_target = cand
                    next_reason = "FRONTIER_STEP_AFTER_CF_FOR_FINANCIAL_NOTES"

            # Priority 5: Have FINANCIAL_NOTES, but regime or fiscal year still MISSING -> check next opening Notes page
            elif (not notes_st["regime_declared"] or not notes_st["fy_declared"]) and len(notes_pages) < MAX_NOTES_PROBE_PAGES:
                # Also backfill earlier Notes page if we jumped past the true Notes start via stride
                first_note = notes_pages[0]
                if cf_pages and first_note > max(cf_pages) + 1 and (first_note - 1) not in pages_by_no:
                    next_target = first_note - 1
                    next_reason = "BACKFILL_OPENING_NOTES_PAGE_FOR_REGIME_AND_FY"
                else:
                    cand = max(notes_pages) + 1
                    while cand <= page_count and cand in pages_by_no:
                        cand += 1
                    if cand <= page_count:
                        next_target = cand
                        next_reason = "NEXT_OPENING_NOTES_PAGE_FOR_REGIME_AND_FY"

            if next_target is None:
                stop_reason = "NO_MORE_ELIGIBLE_DISCOVERY_TARGETS"
                break

            do_ocr(next_target, next_reason)

    final_notes = _notes_evidence_status(pages_by_no, role_map, pdf_sha256, min_conf=min_conf)
    if strategy == "TOC_GUIDED":
        stop_reason = "TOC_GUIDED_COMPLETE"
    elif (
        any(r == doc_struct.ROLE_BALANCE_SHEET for r in role_map.values())
        and any(r == doc_struct.ROLE_INCOME_STATEMENT for r in role_map.values())
        and any(r == doc_struct.ROLE_CASH_FLOW_STATEMENT for r in role_map.values())
        and any(_page_has_cfo_signal(pages_by_no[p]["words"]) for p, r in role_map.items() if r == doc_struct.ROLE_CASH_FLOW_STATEMENT)
        and final_notes["regime_declared"]
        and final_notes["fy_declared"]
    ):
        stop_reason = "ALL_SECTIONS_AND_NOTES_EVIDENCE_FOUND"

    all_pages = [pages_by_no[p] for p in sorted(pages_by_no)]
    report = {
        "schema": "b-dynamic-page-discovery-r17-v1",
        "strategy": strategy,
        "stop_reason": stop_reason,
        "page_count": page_count,
        "reused_pages": reused_pages,
        "reused_page_count": len(reused_pages),
        "new_full_pages_ocred": new_pages,
        "new_full_page_ocr_calls": len(new_pages),
        "max_new_full_pages_budget": max_new_full_pages,
        "total_pages_in_session": len(all_pages),
        "roles_discovered": {str(p): role_map[p] for p in sorted(role_map)},
        "notes_discovery_status": {
            "notes_pages": final_notes["notes_pages"],
            "regime_declared": final_notes["regime_declared"],
            "regime_status": final_notes.get("regime_status"),
            "regime": ((final_notes.get("evidence") or {}).get("regime") or {}).get("regime"),
            "fy_declared": final_notes["fy_declared"],
            "fy_status": final_notes.get("fy_status"),
        },
        "discovery_elapsed_seconds": round(time.monotonic() - t_start, 3),
        "trace": trace,
    }
    return all_pages, report
