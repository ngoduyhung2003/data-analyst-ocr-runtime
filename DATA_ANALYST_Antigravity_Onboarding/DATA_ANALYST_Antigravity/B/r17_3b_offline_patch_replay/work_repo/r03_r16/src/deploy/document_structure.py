"""Generalized Vietnamese Financial Document Page-Role Classifier (R17).

Classifies every OCR'd page into one of 8 canonical roles using multi-signal
evidence (titles, VAS form codes, regulatory addressees, table structure,
VAS row codes, and layout context) — with ZERO company-specific rules or
hardcoded page numbers:

- DISCLOSURE_LETTER   : Periodic/ad-hoc disclosure letter (Công bố thông tin / UBCKNN / SGDCK)
- COVER               : Financial statement cover page (or cover + numbered TOC)
- BALANCE_SHEET       : Bảng cân đối kế toán / Báo cáo tình hình tài chính (B 01-DN / B 01a-DN / HN)
- INCOME_STATEMENT    : Báo cáo kết quả hoạt động kinh doanh (B 02-DN / B 02a-DN / HN)
- CASH_FLOW_STATEMENT : Báo cáo lưu chuyển tiền tệ (B 03-DN / B 03a/b-DN / HN)
- EXPLANATORY_REPORT  : Variance / profit-change explanation (Giải trình biến động KQKD)
- FINANCIAL_NOTES     : Thuyết minh BCTC (B 09-DN / B 09a-DN / HN)
- UNKNOWN             : Insufficient or conflicting role evidence (fail-closed)

Metadata safety invariant:
- DISCLOSURE_LETTER, EXPLANATORY_REPORT, FINANCIAL_NOTES, and UNKNOWN NEVER
  pollute primary financial statement scope or currency unit.
- Real conflicts BETWEEN primary statements (or between an unambiguous COVER
  and a primary statement) are NEVER suppressed.
"""
from __future__ import annotations

import re
import unicodedata
from statistics import median
from typing import Any

ROLE_DISCLOSURE_LETTER = "DISCLOSURE_LETTER"
ROLE_COVER = "COVER"
ROLE_BALANCE_SHEET = "BALANCE_SHEET"
ROLE_INCOME_STATEMENT = "INCOME_STATEMENT"
ROLE_CASH_FLOW_STATEMENT = "CASH_FLOW_STATEMENT"
ROLE_EXPLANATORY_REPORT = "EXPLANATORY_REPORT"
ROLE_FINANCIAL_NOTES = "FINANCIAL_NOTES"
ROLE_UNKNOWN = "UNKNOWN"

ALL_PAGE_ROLES = (
    ROLE_DISCLOSURE_LETTER,
    ROLE_COVER,
    ROLE_BALANCE_SHEET,
    ROLE_INCOME_STATEMENT,
    ROLE_CASH_FLOW_STATEMENT,
    ROLE_EXPLANATORY_REPORT,
    ROLE_FINANCIAL_NOTES,
    ROLE_UNKNOWN,
)

PRIMARY_STATEMENT_ROLES = frozenset({
    ROLE_BALANCE_SHEET,
    ROLE_INCOME_STATEMENT,
    ROLE_CASH_FLOW_STATEMENT,
})

# Roles whose scope/unit declarations MUST NOT contaminate primary statement metadata.
METADATA_EXCLUDED_ROLES = frozenset({
    ROLE_DISCLOSURE_LETTER,
    ROLE_EXPLANATORY_REPORT,
    ROLE_FINANCIAL_NOTES,
    ROLE_UNKNOWN,
})

ROLE_TO_STATEMENT_TYPE = {
    ROLE_BALANCE_SHEET: "BALANCE_SHEET",
    ROLE_INCOME_STATEMENT: "INCOME_STATEMENT",
    ROLE_CASH_FLOW_STATEMENT: "CASH_FLOW",
    ROLE_FINANCIAL_NOTES: "NOTES",
}

_FORM_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    (ROLE_BALANCE_SHEET, re.compile(r"\b(?:mau\s+so\s*:?\s*)?b\s*\.?\s*0?1a?\s*[-—–]\s*dn(?:\s*/\s*hn)?\b")),
    (ROLE_INCOME_STATEMENT, re.compile(r"\b(?:mau\s+so\s*:?\s*)?b\s*\.?\s*0?2a?\s*[-—–]\s*dn(?:\s*/\s*hn)?\b")),
    (ROLE_CASH_FLOW_STATEMENT, re.compile(r"\b(?:mau\s+so\s*:?\s*)?b\s*\.?\s*0?3[ab]?\s*[-—–]\s*dn(?:\s*/\s*hn)?\b")),
    (ROLE_FINANCIAL_NOTES, re.compile(r"\b(?:mau\s+so\s*:?\s*)?b\s*\.?\s*0?9a?\s*[-—–]\s*dn(?:\s*/\s*hn)?\b")),
]

_NUM_FORMATTED_RE = re.compile(r"^(?:-|\()?[0-9]{1,3}(?:[.,][0-9]{3})+(?:\))?$")
_VAS_CODE_RE = re.compile(r"^[0-9]{2,3}[a-z]?$")


def _fold(s: str) -> str:
    return "".join(
        c for c in unicodedata.normalize("NFD", s.lower().replace("đ", "d"))
        if not unicodedata.combining(c)
    )


def _split_segments(ln: list[dict[str, Any]], gap_factor: float = 3.5) -> list[list[dict[str, Any]]]:
    if not ln:
        return []
    hs = [t["h"] for t in ln if t.get("h", 0) > 0]
    h_ref = median(hs) if hs else 20.0
    gap_thresh = gap_factor * h_ref
    segs: list[list[dict[str, Any]]] = []
    for t in sorted(ln, key=lambda w: w["x"]):
        if not segs or (t["x"] - (segs[-1][-1]["x"] + segs[-1][-1]["w"])) > gap_thresh:
            segs.append([t])
        else:
            segs[-1].append(t)
    return segs


def classify_page_role(
    lines: list[list[dict[str, Any]]],
    page: int | None = None,
) -> dict[str, Any]:
    """Classify a single page's structural role from grouped OCR word lines.

    Returns:
      {
        "page": page,
        "role": one of ALL_PAGE_ROLES,
        "confidence_level": "HIGH" | "MEDIUM" | "LOW",
        "is_primary_statement": bool,
        "exclude_from_primary_metadata": bool,
        "has_toc_structure": bool,
        "signals": [...],
        "evidence": [...],
      }
    """
    if not lines:
        return {
            "page": page,
            "role": ROLE_UNKNOWN,
            "confidence_level": "LOW",
            "is_primary_statement": False,
            "exclude_from_primary_metadata": True,
            "has_toc_structure": False,
            "signals": ["EMPTY_PAGE"],
            "evidence": [],
        }

    all_words = [t for ln in lines for t in ln]
    max_y = max((t["y"] + t["h"] for t in all_words), default=0)
    top_45 = max_y * 0.45 if max_y > 0 else 1e9
    top_55 = max_y * 0.55 if max_y > 0 else 1e9

    signals: list[str] = []
    evidence: list[dict[str, Any]] = []

    def add_ev(kind: str, text: str, seg: list[dict[str, Any]], role_hint: str) -> None:
        signals.append(kind)
        evidence.append({
            "kind": kind,
            "role_hint": role_hint,
            "page": page,
            "line_y": min(t["y"] for t in seg),
            "text": text,
            "token_ids": [t["id"] for t in seg],
            "min_conf": round(min(t.get("conf", 0.0) for t in seg), 2),
        })

    # Collect structural cues across lines
    disclosure_hits = 0
    explanatory_hits = 0
    explanatory_table_hits = 0
    has_cover_toc_items = 0
    has_bctc_generic_title = False
    has_ma_so_header = False
    has_period_col_header = False

    form_roles: set[str] = set()
    title_roles: set[str] = set()
    notes_title_hits = 0
    notes_section_hits = 0

    formatted_num_count = 0
    vas_code_count = 0
    word_count = len(all_words)

    for ln in lines:
        raw_full = " ".join(t["text"] for t in ln)
        fld_full = re.sub(r"\s+", " ", _fold(raw_full)).strip()
        line_y = min(t["y"] for t in ln)

        # Count numeric tokens & VAS row codes
        for t in ln:
            txt = t["text"].strip()
            if _NUM_FORMATTED_RE.fullmatch(txt):
                formatted_num_count += 1
            elif _VAS_CODE_RE.fullmatch(txt) and len(txt) in (2, 3):
                vas_code_count += 1

        # Detect cover-page numbered TOC lines (1. Bảng cân đối... / 4. Thuyết minh...)
        if re.match(r"^[1-4][.)]\s+", fld_full) and any(
            k in fld_full for k in ("tinh hinh tai chinh", "can doi ke toan", "ket qua", "luu chuyen", "thuyet minh")
        ):
            has_cover_toc_items += 1
            add_ev("COVER_TOC_ITEM", raw_full, ln, ROLE_COVER)
            continue

        # Detect disclosure letter signals (Công bố thông tin / UBCKNN / Sở GDCK / Cộng hòa XHCN VN)
        if re.search(r"\bcong\s+bo\s+thong\s+tin\b", fld_full) or "periodic information disclosure" in fld_full:
            disclosure_hits += 2
            add_ev("DISCLOSURE_TITLE", raw_full, ln, ROLE_DISCLOSURE_LETTER)
        if re.search(r"\b(?:uy\s+ban\s+chung\s+khoan|so\s+giao\s+dich\s+chung\s+khoan|state\s+securities\s+commission)\b", fld_full):
            disclosure_hits += 2
            add_ev("REGULATORY_ADDRESSEE", raw_full, ln, ROLE_DISCLOSURE_LETTER)
        if re.search(r"\b(?:cong\s+hoa\s+xa\s+hoi\s+chu\s+nghia\s+viet\s+nam|doc\s+lap\s*[-–—]\s*tu\s+do\s*[-–—]\s*hanh\s+phuc)\b", fld_full):
            disclosure_hits += 1
            add_ev("OFFICIAL_LETTERHEAD", raw_full, ln, ROLE_DISCLOSURE_LETTER)
        if re.search(r"\bkinh\s+gui\s*:", fld_full):
            disclosure_hits += 1
            add_ev("LETTER_SALUTATION", raw_full, ln, ROLE_DISCLOSURE_LETTER)

        # Detect explanatory / variance report signals (Giải trình biến động KQKD)
        if re.search(r"\bgiai\s+trinh\b", fld_full) and (
            line_y <= top_55
            or re.search(r"\b(?:bien\s+dong|chenh\s+lech|ket\s+qua\s+kinh\s+doanh|loi\s+nhuan)\b", fld_full)
        ):
            explanatory_hits += 2
            add_ev("EXPLANATORY_HEADING", raw_full, ln, ROLE_EXPLANATORY_REPORT)
        if re.search(r"\bbien\s+dong\b", fld_full) and ("%" in raw_full or "+/-" in raw_full or "tang" in fld_full):
            explanatory_table_hits += 1
            add_ev("VARIANCE_COLUMN_OR_PROSE", raw_full, ln, ROLE_EXPLANATORY_REPORT)
        if re.search(r"\b(?:doanh\s+thu|loi\s+nhuan|lntt|lnst)[^.]{0,80}\b(?:ty\s+dong|tang\s+\d+[.,]?\d*%)", fld_full):
            explanatory_hits += 1
            add_ev("NARRATIVE_PERFORMANCE_COMMENTARY", raw_full, ln, ROLE_EXPLANATORY_REPORT)
        if re.search(r"\bso\s+voi\s+cung\s+ky\b", fld_full) and re.search(r"\d+[.,]?\d*\s*%", raw_full):
            explanatory_hits += 1
            add_ev("YOY_PERCENT_COMMENTARY", raw_full, ln, ROLE_EXPLANATORY_REPORT)
        if re.search(r"\btang\s+truong\b", fld_full) and re.search(r"\b(?:doanh\s+thu|loi\s+nhuan|lntt|lnst|ty\s+dong|\d+[.,]?\d*%)\b", fld_full):
            explanatory_hits += 1
            add_ev("GROWTH_NARRATIVE_COMMENTARY", raw_full, ln, ROLE_EXPLANATORY_REPORT)

        # Detect table header cues
        if re.search(r"\bma\s+so\b|\bmaso\b", fld_full) and line_y <= top_55:
            has_ma_so_header = True
        if re.search(r"\b(?:so\s+cuoi|so\s+dau|cuoi\s+ky|dau\s+nam|nam\s+nay|nam\s+truoc|luy\s+ke|30/09|31/12|30/06|31/03)\b", fld_full) and line_y <= top_55:
            has_period_col_header = True

        # Detect generic BCTC cover title
        if re.search(r"\bbao\s+cao\s+tai\s+chinh\b", fld_full):
            has_bctc_generic_title = True

        # Inspect top-region horizontal segments for official VAS form codes & statement titles
        if line_y <= top_45:
            for seg in _split_segments(ln, gap_factor=3.5):
                raw_seg = " ".join(t["text"] for t in seg)
                fld_seg = re.sub(r"\s+", " ", _fold(raw_seg)).strip()
                if not fld_seg:
                    continue

                for r_name, pat in _FORM_PATTERNS:
                    if pat.search(fld_seg):
                        form_roles.add(r_name)
                        add_ev("VAS_FORM_CODE", raw_seg, seg, r_name)

                if re.search(r"\b(?:ban\s+)?thuyet\s+minh\s+bao\s+cao\s+tai\s+chinh\b", fld_seg):
                    notes_title_hits += 1
                    title_roles.add(ROLE_FINANCIAL_NOTES)
                    add_ev("NOTES_TITLE", raw_seg, seg, ROLE_FINANCIAL_NOTES)
                elif "bang can doi ke toan" in fld_seg or "bao cao tinh hinh tai chinh" in fld_seg:
                    title_roles.add(ROLE_BALANCE_SHEET)
                    add_ev("STATEMENT_TITLE_BS", raw_seg, seg, ROLE_BALANCE_SHEET)
                elif "ket qua hoat dong kinh doanh" in fld_seg and "giai trinh" not in fld_seg:
                    title_roles.add(ROLE_INCOME_STATEMENT)
                    add_ev("STATEMENT_TITLE_IS", raw_seg, seg, ROLE_INCOME_STATEMENT)
                elif "luu chuyen tien te" in fld_seg:
                    title_roles.add(ROLE_CASH_FLOW_STATEMENT)
                    add_ev("STATEMENT_TITLE_CF", raw_seg, seg, ROLE_CASH_FLOW_STATEMENT)

        # Notes opening sections (1. Thông tin khái quát / 2. Cơ sở lập báo cáo tài chính / Chính sách kế toán)
        if re.search(
            r"^(?:[1-4]\.|i+\.)\s*(?:thong\s+tin\s+(?:khai\s+quat|chung)|dac\s+diem\s+hoat\s+dong|co\s+so\s+lap\s+bao\s+cao|ky\s+ke\s+toan|che\s+do\s+ke\s+toan|chuan\s+muc|tom\s+tat\s+cac\s+chinh\s+sach)",
            fld_full,
        ):
            notes_section_hits += 1
            add_ev("NOTES_SECTION_HEADING", raw_full, ln, ROLE_FINANCIAL_NOTES)

    # --- Decision Logic (Multi-signal, fail-closed precedence) ---
    primary_form_roles = form_roles & PRIMARY_STATEMENT_ROLES
    primary_title_roles = title_roles & PRIMARY_STATEMENT_ROLES

    # 1. Cover page with numbered TOC (e.g., '1. Bảng cân đối... 4. Thuyết minh...')
    if has_cover_toc_items >= 2:
        return _mk_result(page, ROLE_COVER, "HIGH", signals, evidence, has_toc=True)

    # 2. Disclosure Letter (regulatory filing cover letter — NEVER a primary financial statement!)
    if disclosure_hits >= 3 and not primary_form_roles and not has_ma_so_header:
        return _mk_result(page, ROLE_DISCLOSURE_LETTER, "HIGH", signals, evidence, has_toc=False)

    # 3. Financial Notes (explicit B09 form OR Thuyết minh title in top region, NOT a primary statement)
    if (ROLE_FINANCIAL_NOTES in form_roles or notes_title_hits > 0) and not primary_form_roles and not primary_title_roles:
        return _mk_result(page, ROLE_FINANCIAL_NOTES, "HIGH", signals, evidence, has_toc=False)

    # 4. Primary Financial Statements (BS / IS / CF)
    # Require unambiguous agreement if both form and title exist.
    combined_primary = primary_form_roles | primary_title_roles
    if len(combined_primary) == 1:
        only_role = next(iter(combined_primary))
        # Guard: if explanatory heading dominates and there is NO VAS form code and NO Mã số header, it's an explanatory report!
        if explanatory_hits >= 2 and not primary_form_roles and not has_ma_so_header:
            return _mk_result(page, ROLE_EXPLANATORY_REPORT, "HIGH", signals, evidence, has_toc=False)
        conf = "HIGH" if (only_role in primary_form_roles or has_ma_so_header or has_period_col_header) else "MEDIUM"
        return _mk_result(page, only_role, conf, signals, evidence, has_toc=False)
    if len(combined_primary) > 1:
        # Conflicting primary statement titles/forms on one page -> fail closed UNKNOWN
        signals.append("CONFLICTING_PRIMARY_STATEMENT_SIGNALS")
        return _mk_result(page, ROLE_UNKNOWN, "LOW", signals, evidence, has_toc=False)

    # 5. Explanatory Report (variance explanation / narrative performance commentary without B01/02/03/09 form or Mã số)
    if (explanatory_hits >= 2 or (explanatory_hits >= 1 and explanatory_table_hits >= 1)) and not has_ma_so_header:
        return _mk_result(page, ROLE_EXPLANATORY_REPORT, "HIGH", signals, evidence, has_toc=False)

    # 6. Financial Notes continuation page (no B09 header repeated, but explicit Notes sections 1/2/3 + no Mã số)
    if notes_section_hits >= 1 and not has_ma_so_header and not primary_form_roles:
        return _mk_result(page, ROLE_FINANCIAL_NOTES, "MEDIUM", signals, evidence, has_toc=False)

    # 7. Cover page (minimal words, generic "BÁO CÁO TÀI CHÍNH [HỢP NHẤT/RIÊNG]", no numeric table body)
    if has_bctc_generic_title and word_count <= 80 and formatted_num_count == 0 and not has_ma_so_header:
        return _mk_result(page, ROLE_COVER, "HIGH", signals, evidence, has_toc=False)

    # 8. Unresolved / Unknown
    return _mk_result(page, ROLE_UNKNOWN, "LOW", signals, evidence, has_toc=False)


def _mk_result(
    page: int | None,
    role: str,
    confidence_level: str,
    signals: list[str],
    evidence: list[dict[str, Any]],
    *,
    has_toc: bool,
) -> dict[str, Any]:
    return {
        "page": page,
        "role": role,
        "confidence_level": confidence_level,
        "is_primary_statement": role in PRIMARY_STATEMENT_ROLES,
        "exclude_from_primary_metadata": role in METADATA_EXCLUDED_ROLES,
        "has_toc_structure": has_toc,
        "signals": sorted(set(signals)),
        "evidence": evidence,
    }


def summarize_document_structure(page_results: list[dict[str, Any]]) -> dict[str, Any]:
    """Summarize classified page roles and per-statement-group scope/unit isolation."""
    pages_by_role: dict[str, list[int]] = {}
    per_page: list[dict[str, Any]] = []
    groups: dict[str, dict[str, Any]] = {}

    for pr in page_results:
        pno = pr.get("page")
        m = pr.get("metadata") or {}
        ec = pr.get("effective_context") or {}
        role = m.get("page_role") or ROLE_UNKNOWN
        pages_by_role.setdefault(role, []).append(pno)
        per_page.append({
            "page": pno,
            "role": role,
            "statement_type": ec.get("statement_type") or m.get("statement_type"),
            "binder_status": pr.get("status"),
            "page_scope": m.get("scope"),
            "page_unit": (m.get("unit") or {}).get("unit_code"),
            "excluded_from_primary_metadata": role in METADATA_EXCLUDED_ROLES,
        })
        if role in PRIMARY_STATEMENT_ROLES:
            g = groups.setdefault(role, {
                "pages": [],
                "bound_pages": [],
                "declared_scopes": set(),
                "declared_units": set(),
            })
            g["pages"].append(pno)
            if pr.get("status") == "PENDING":
                g["bound_pages"].append(pno)
            if m.get("scope"):
                g["declared_scopes"].add(m["scope"])
            elif m.get("scope_reason") == "CONFLICTING_SCOPE":
                for h_sc in m.get("scope_evidence") or []:
                    g["declared_scopes"].add(h_sc["value"])
            uc = (m.get("unit") or {}).get("unit_code")
            if uc:
                g["declared_units"].add(uc)

    formatted_groups = {}
    for role, g in sorted(groups.items()):
        scopes = sorted(g["declared_scopes"])
        units = sorted(g["declared_units"])
        formatted_groups[role] = {
            "pages": sorted(g["pages"]),
            "bound_pages": sorted(g["bound_pages"]),
            "declared_scopes": scopes,
            "declared_units": units,
            "scope_conflict": len(scopes) > 1,
            "unit_conflict": len(units) > 1,
        }

    return {
        "pages_by_role": {k: sorted(v) for k, v in sorted(pages_by_role.items())},
        "per_page": per_page,
        "statement_groups": formatted_groups,
    }
