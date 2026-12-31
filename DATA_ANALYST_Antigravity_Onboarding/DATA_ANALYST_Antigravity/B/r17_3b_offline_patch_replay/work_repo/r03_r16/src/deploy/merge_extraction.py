"""R16 Offline integration seam after Unified R02/R08/R16, never a financial verifier.

Backward-compatible with R15 `merge_grid.merge(...)` while recording generalized provenance.
Caller supplies independently pinned source/evidence and requested scope/period.
Existing accepted facts and semantic conflicts are strictly immutable (fail-closed).
"""
from __future__ import annotations

from copy import deepcopy
from typing import Any

try:
    from .generalized_table import MIN_CONF, SPECS, b, exact_label
except ImportError:
    from generalized_table import MIN_CONF, SPECS, b, exact_label


def merge(
    document: dict[str, Any],
    fallback: dict[str, Any],
    *,
    sha: str,
    issuer: str,
    url: str | None,
    period: str | None,
    flow_start: str | None,
    scope: str | None,
) -> dict[str, Any]:
    """Fail-closed merge of generalized geometric fallback into primary binder output."""
    old = document["six_indicators"]
    if set(old) != set(SPECS) or set(fallback["six_indicators"]) != set(SPECS):
        raise ValueError("INDICATOR_SCHEMA")
    if fallback["pdf_sha256"] != sha or fallback["verification"] != "NOT_PERFORMED":
        raise ValueError("FALLBACK_SOURCE_OR_VERIFICATION")
    if any(v.get("source_sha256", sha) != sha or v.get("status") == "VERIFIED" for v in old.values()):
        raise ValueError("BASELINE_SOURCE_OR_VERIFICATION")

    out = deepcopy(document)
    decisions: dict[str, str] = {}
    scopes = document.get("document_scopes_observed", [])

    for k, v in fallback["six_indicators"].items():
        orig = old[k]
        if orig["status"] != "NEEDS_REVIEW" or orig.get("reasons") != ["INDICATOR_NOT_FOUND"]:
            decisions[k] = "PRESERVED_BASELINE"
            continue
        if v["status"] != "PENDING":
            decisions[k] = "FALLBACK_UNRESOLVED"
            continue
        if (
            v["source_sha256"] != sha
            or v["issuer"] != issuer
            or v["source_url"] != url
            or len(scopes) != 1
            or (scope is not None and scopes != [scope])
            or v["scope"] != scopes[0]
            or (period is not None and v["period_date"] != period)
            or not v.get("period_date")
            or (SPECS[k]["statement_type"] != "BALANCE_SHEET" and (not v.get("period_start") or (flow_start is not None and v["period_start"] != flow_start)))
            or v["statement_type"] != SPECS[k]["statement_type"]
            or v["row_code"] not in SPECS[k]["codes"]
            or not exact_label(k, v["row_label"], v["row_code"])
            or v["verification_status"] != "NOT_PERFORMED"
            or v["provenance_tier"] != "REPORTED"
            or v["reasons"]
            or v["confidence"] < MIN_CONF
            or v["unit_code"] != "VND"
            or v["unit_multiplier"] != 1
            or b.parse(v["raw_value"]) != v["normalized_value_vnd"]
            or v["normalized_value_vnd"] is None
        ):
            decisions[k] = "FALLBACK_GATE_REJECTED"
            continue
        if k == "TOTAL_ASSETS" and (
            not v.get("asset_profile")
            or v["asset_profile"].get("status") != "DECLARED"
            or v["asset_profile"].get("asset_code") != v["row_code"]
        ):
            decisions[k] = "ASSET_PROFILE_REJECTED"
            continue
        pg = [p for p in document["pages"] if p["page"] == v["page"]]
        if len(pg) != 1 or pg[0].get("reason") != "HEADER_UNRESOLVED":
            decisions[k] = "BASELINE_PAGE_GATE_REJECTED"
            continue
        out["six_indicators"][k] = deepcopy(v)
        geom_mode = v.get("table_geometry_mode") or "GRID"
        decisions[k] = f"GENERALIZED_FALLBACK_PENDING:{geom_mode}"

    out["grid_fallback_decisions"] = decisions
    out["generalized_fallback_decisions"] = decisions
    return out
