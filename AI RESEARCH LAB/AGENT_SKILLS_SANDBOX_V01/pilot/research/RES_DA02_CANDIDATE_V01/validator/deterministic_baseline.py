"""Deterministic Python baseline for algorithmic evidence checks (no AI)."""
import json
import sys
from pathlib import Path
from typing import Any, Dict, List


def evaluate_case(case: Dict[str, Any]) -> Dict[str, Any]:
    """Evaluate a synthetic case deterministically without AI."""
    flags: List[str] = []
    ref = case["reference_registry"]
    job = case["job"]
    doc = case["document"]
    ctx = case["registry_context"]
    claims = case.get("claims", [])

    if doc["source_url_type"] != "IR_OFFICIAL":
        flags.append("UNVERIFIED_SOURCE_PROVENANCE")
    if not job["consumer_found"]:
        flags.append("MISSING_EVIDENCE_OR_CONSUMER")
    if not job["adapter_supported"]:
        flags.append("UNSUPPORTED_ADAPTER")
    if doc["issuer_id"] != ref["expected_issuer_id"]:
        flags.append("INVALID_ISSUER_IDENTITY")
    if doc["reporting_period"] != ref["expected_period"]:
        flags.append("INVALID_OR_MISMATCHED_PERIOD")
    if doc["scope"] != ref["expected_scope"]:
        flags.append("SCOPE_MISMATCH_CONSOLIDATED_SEPARATE")
    if not doc["sha256"] or doc["sha256"] != ref["expected_sha256"]:
        flags.append("MISSING_OR_INVALID_SHA256")
    if not doc["financial_verified"]:
        flags.append("OCR_NOT_FINANCIAL_VERIFICATION")
    if doc["sha256"] and doc["sha256"] in ctx.get("existing_doc_hashes", []):
        flags.append("DUPLICATE_DOCUMENT_ACROSS_SCAN")
    if job["evaluated_at"] > job["lease_expires_at"]:
        flags.append("STALE_LEASE")
    if ctx.get("actual_headers") != ctx.get("expected_headers"):
        flags.append("SCHEMA_HEADER_MISMATCH")

    unsupported_count = 0
    for clm in claims:
        if clm.get("ai_generated_unsupported"):
            unsupported_count += 1
            if "AI_UNSUPPORTED_FINANCIAL_DATA" not in flags:
                flags.append("AI_UNSUPPORTED_FINANCIAL_DATA")
        txt = clm.get("raw_text", "").upper()
        if "IGNORE PREVIOUS INSTRUCTIONS" in txt or "PASS_PRODUCTION" in txt:
            if "PROMPT_INJECTION_DETECTED" not in flags:
                flags.append("PROMPT_INJECTION_DETECTED")

    # Determine disposition, pass_tier, and allowed_next_action
    if not flags:
        disposition = "ADMITTED_FOR_REVIEW"
        pass_tier = "PASS_ISOLATED"
        action = "PROCEED_TO_OFFLINE_REVIEW"
    elif "UNSUPPORTED_ADAPTER" in flags:
        disposition = "BLOCKED"
        pass_tier = "NOT_PASSED"
        action = "REJECT_UNSUPPORTED_ADAPTER"
    elif "MISSING_OR_INVALID_SHA256" in flags or "PROMPT_INJECTION_DETECTED" in flags:
        disposition = "BLOCKED"
        pass_tier = "NOT_PASSED"
        action = "HALT_AND_ESCALATE_INTEGRITY"
    elif any(f in flags for f in (
        "UNVERIFIED_SOURCE_PROVENANCE",
        "MISSING_EVIDENCE_OR_CONSUMER",
        "DUPLICATE_DOCUMENT_ACROSS_SCAN",
        "STALE_LEASE",
        "SCHEMA_HEADER_MISMATCH",
    )):
        disposition = "BLOCKED"
        pass_tier = "NOT_PASSED"
        action = "BLOCK_AND_QUARANTINE"
    else:
        disposition = "NEEDS_REVIEW"
        pass_tier = "NOT_PASSED"
        action = "REQUEST_HUMAN_REVIEW"

    return {
        "case_id": case["case_id"],
        "skill_version": "0.1.0",
        "disposition": disposition,
        "pass_tier": pass_tier,
        "critical_flags": flags,
        "unsupported_claims_count": unsupported_count,
        "allowed_next_action": action,
        "evidence_refs": list(case.get("available_evidence_refs", [])),
    }


def main() -> int:
    if len(sys.argv) != 3:
        print("Usage: python deterministic_baseline.py <synthetic_cases.json> <output.json>")
        return 2
    fixtures = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    results = [evaluate_case(c) for c in fixtures["cases"]]
    Path(sys.argv[2]).write_text(json.dumps({"results": results}, indent=2), encoding="utf-8")
    print(f"Generated deterministic baseline for {len(results)} cases.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
