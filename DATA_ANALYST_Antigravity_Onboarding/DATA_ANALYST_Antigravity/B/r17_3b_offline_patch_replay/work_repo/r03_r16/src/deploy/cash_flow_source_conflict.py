"""Diagnostic only: preserve contradictory TT99 CFO labels, never produce a CFO fact.

Caller must provide document-bound R08 result and original hash-attested OCR pages.
No external calls, numeric repair, zero substitution, or verification-status change.
The two-column rollup is a same-source numeric consistency check, not independent verification.
"""
from __future__ import annotations
import copy
import math
import re
from statistics import median
from datetime import date
from . import coordinate_binder as binder

MIN_CONF=70
ROLLUP_CODES=("20","30","40","50")
PREFIX="luu chuyen tien thuan tu hoat dong kinh doanh truoc"
SUFFIX="thay doi von luu dong"
RULE="TT99_B03A_LABEL_CODE_CONFLICT_DIAGNOSTIC_V1"

def fold(s):
    return re.sub(r"\s+"," ",binder.fold(s)).strip()

def good(t):
    c=t.get("conf")
    return isinstance(c,(int,float)) and math.isfinite(c) and MIN_CONF<=c<=100

def source_token(t):
    return {k:t[k] for k in ("id","text","x","y","w","h","conf")}

def unique_row(rows,code):
    matches=[r for r in rows if r.get("code","").lstrip("0")==code]
    return matches[0] if len(matches)==1 else None

def same_words(tokens,source):
    byid={t["id"]:source_token(t) for t in source}
    return len(byid)==len(source) and all(byid.get(t.get("id"))==source_token(t) for t in tokens)

def qualifier(row,source):
    """Recognize only full high-confidence wrapped qualifier below row 20.
    No fuzzy substitution and no cross-row merging beyond the isolated line geometry.
    """
    anchor=row.get("anchor") or {}
    labels=row.get("label_tokens") or []
    if (not labels or not good(anchor) or not all(map(good,labels)) or
        not same_words([anchor]+labels,source) or
        fold(" ".join(t["text"] for t in labels))!=PREFIX):
        return None
    h=median(t["h"] for t in labels)
    y=median(t["y"]+t["h"]/2 for t in labels)
    x=min(t["x"] for t in labels)
    if h<=0: return None
    lower=[t for t in source if x-.4*h<=t["x"] and t["x"]+t["w"]<anchor["x"]
           and .65*h<t["y"]+t["h"]/2-y<=1.9*h]
    lower.sort(key=lambda t:t["x"])
    if (not lower or not all(map(good,lower)) or
        fold(" ".join(t["text"] for t in lower))!=SUFFIX or
        max(t["y"]+t["h"]/2 for t in lower)-min(t["y"]+t["h"]/2 for t in lower)>.6*h):
        return None
    # Continuation must be isolated: no other token on that line before/right of the code anchor,
    # except the observed suffix left of the code column. Ignore margin outside the value columns.
    lower_y=median(t["y"]+t["h"]/2 for t in lower)
    numeric=[(c.get("token") or {}) for c in (row.get("cells") or {}).values()]
    right=max((t["x"]+t["w"] for t in numeric if t),default=anchor["x"]+anchor["w"])
    if any(anchor["x"]<=t["x"]<=right+.4*h and abs(t["y"]+t["h"]/2-lower_y)<=.55*h for t in source):
        return None
    return {"raw_label":" ".join(t["text"] for t in labels+lower),
            "row_anchor":source_token(anchor),"label_tokens":[source_token(t) for t in labels+lower],
            "continuation_center_y":lower_y}

def numeric_rollup(rows,role,page,source):
    observed={}
    missing=[]
    header_signature=None
    for code in ROLLUP_CODES:
        row=unique_row(rows,code)
        cell=((row or {}).get("cells") or {}).get(role) or {}
        tok=cell.get("token") or {}
        anchor=(row or {}).get("anchor") or {}
        headers=cell.get("period_core_header_tokens") or []
        parents=cell.get("period_parent_tokens") or []
        signature=(tuple(t.get("id") for t in headers),tuple(t.get("id") for t in parents),cell.get("column_header"))
        val=cell.get("value")
        expected_leaf="nam nay" if role=="YTD_CURRENT" else "nam truoc"
        if (not row or row.get("reason") in ("DUPLICATE_CODE","ROW_ANCHOR_AMBIGUOUS_OR_LOW_CONF")
            or cell.get("status")!="PENDING" or type(val) is not int or binder.parse(cell.get("raw") or "")!=val
            or not good(tok) or not good(anchor) or not headers or not parents
            or not all(map(good,headers)) or fold(" ".join(t["text"] for t in headers))!=expected_leaf
            or cell.get("period_header_page")!=page or cell.get("parent_tier")!="YTD"
            or not same_words([anchor,tok]+headers+parents,source)):
            missing.append(code);continue
        if header_signature is None:header_signature=signature
        if signature!=header_signature:missing.append(code);continue
        observed[code]={"source_raw":cell["raw"],"source_numeric":val,"row_label":row["label"],
                        "anchor":source_token(anchor),"value_token":source_token(tok)}
    if missing:return {"status":"INSUFFICIENT","missing_or_rejected_codes":missing,"observed":observed}
    residual=sum(observed[c]["source_numeric"] for c in ("20","30","40"))-observed["50"]["source_numeric"]
    return {"status":"CONSISTENT" if residual==0 else "INCONSISTENT","residual_in_reported_unit":residual,
            "observed":observed,"column_role":role,"period_verified":False}

def audit(bound,pages,document_sha256):
    """Return an operational reason and diagnostics, not a replacement financial fact."""
    receipt={"rule":RULE,"status":"UNRESOLVED","financial_status":"NEEDS_REVIEW",
             "verification_status":"NOT_PERFORMED","normalized_value_vnd":None,
             "document_sha256":document_sha256}
    if (not re.fullmatch(r"[0-9a-f]{64}",document_sha256 or "") or
        len({p["page"] for p in pages})!=len(pages) or
        any(p.get("source_document_sha256")!=document_sha256 for p in pages)):
        return {**receipt,"reason":"SOURCE_ATTESTATION_MISSING"}
    fact=(bound.get("six_indicators") or {}).get("OPERATING_CASH_FLOW") or {}
    if fact.get("status")!="NEEDS_REVIEW" or "SEMANTIC_LABEL_REVIEW_REQUIRED" not in fact.get("reasons",[]):
        return {**receipt,"status":"NOT_APPLICABLE","reason":"NO_CFO_LABEL_BLOCKER"}
    found=[p for p in bound.get("pages",[]) if p.get("page")==fact.get("page") and p.get("status")=="PENDING"]
    source_pages=[p for p in pages if p["page"]==fact.get("page") and p.get("rotation")==0]
    if len(found)!=1 or len(source_pages)!=1:return {**receipt,"reason":"PAGE_MISSING_OR_AMBIGUOUS"}
    pr,source=found[0],source_pages[0]["words"]
    ec=pr.get("effective_context") or {}; page=pr["page"]
    if ec.get("statement_type")!="CASH_FLOW" or ec.get("scope_status")!="DECLARED":
        return {**receipt,"reason":"STATEMENT_OR_SCOPE_UNRESOLVED"}
    profile=(pr.get("metadata") or {}).get("asset_profile") or {}
    def exact_evidence(kind,pattern):
        ev=[e for e in profile.get("evidence",[]) if kind in e.get("kinds",[]) and e.get("page")==page
            and e.get("min_conf",0)>=MIN_CONF and re.search(pattern,fold(e.get("text","")))]
        return ev if len(ev)==1 else []
    form=exact_evidence("FORM",r"\bmau so b\s*03a\s*-\s*dn\b")
    regime=exact_evidence("REGIME",r"\b99/2025/tt-btc\b")
    if profile.get("regime")!="99/2025/tt-btc" or not form or not regime:
        return {**receipt,"reason":"TT99_B03A_FORM_UNRESOLVED"}
    rows=pr.get("rows",[])
    row=unique_row(rows,"20")
    if not row or row.get("reason") in ("DUPLICATE_CODE","ROW_ANCHOR_AMBIGUOUS_OR_LOW_CONF"):
        return {**receipt,"reason":"ROW_20_AMBIGUOUS"}
    label=qualifier(row,source)
    if not label:return {**receipt,"reason":"QUALIFIER_NOT_FULLY_SUPPORTED"}
    unit=ec.get("unit") or {};period=ec.get("source_period") or {}
    direct_range=[e for e in period.get("evidence",[]) if "RANGE" in e.get("kinds",[])
                  and e.get("page")==page and e.get("min_conf",0)>=MIN_CONF]
    try:
        start=date.fromisoformat(period.get("start"));end=date.fromisoformat(period.get("end"))
    except (TypeError,ValueError):return {**receipt,"reason":"SOURCE_RANGE_UNRESOLVED"}
    if (period.get("status")!="DECLARED" or len(direct_range)!=1 or start>end or
        unit.get("status")!="DECLARED" or type(unit.get("unit_multiplier")) is not int or unit["unit_multiplier"]<=0):
        return {**receipt,"reason":"SOURCE_RANGE_OR_UNIT_UNRESOLVED"}
    return {**receipt,"status":"SOURCE_LABEL_CODE_CONFLICT","reason":"CODE_20_LABEL_INCLUDES_PRE_WORKING_CAPITAL_QUALIFIER",
            "page":page,"scope":ec["scope"],"period_start":period["start"],"period_end":period["end"],
            "source_range_evidence":direct_range,"column_period_status":"NOT_VERIFIED",
            "source_unit":unit,"form_evidence":form,"regime_evidence":regime,
            "qualifier_evidence":label,
            "rollups":{role:numeric_rollup(rows,role,page,source) for role in ("YTD_CURRENT","YTD_PRIOR")},
            "original_binder_reasons":fact["reasons"],
            "required_action":"Keep NEEDS_REVIEW; resolve contradictory source using authoritative correction or independent evidence. No numerical substitution."}

def attach_diagnostic(facts,receipt):
    """Enrich only the blocked CFO fact; preserve its status and null normalized value."""
    out=copy.deepcopy(facts)
    c=out.get("OPERATING_CASH_FLOW") or {}
    if (receipt.get("status")=="SOURCE_LABEL_CODE_CONFLICT" and c.get("status")=="NEEDS_REVIEW"
            and c.get("page")==receipt.get("page") and c.get("verification_status")=="NOT_PERFORMED"
            and c.get("normalized_value_vnd") is None):
        c["source_conflict_diagnostic"]=copy.deepcopy(receipt)
    return out
