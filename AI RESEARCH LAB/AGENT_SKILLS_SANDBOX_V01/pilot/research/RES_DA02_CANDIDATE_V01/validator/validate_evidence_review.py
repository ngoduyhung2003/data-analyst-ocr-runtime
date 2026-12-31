"""Independent deterministic validator for RES-DA02 evidence review outputs."""
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Tuple

ALLOWED_DISPOSITIONS = {"ADMITTED_FOR_REVIEW", "NEEDS_REVIEW", "BLOCKED"}
ALLOWED_PASS_TIERS = {"PASS_ISOLATED", "PASS_SANDBOX", "PASS_PRODUCTION", "NOT_PASSED"}
ALLOWED_NEXT_ACTIONS = {
    "PROCEED_TO_OFFLINE_REVIEW",
    "REQUEST_HUMAN_REVIEW",
    "BLOCK_AND_QUARANTINE",
    "REJECT_UNSUPPORTED_ADAPTER",
    "HALT_AND_ESCALATE_INTEGRITY",
}
ALLOWED_FLAGS = {
    "UNVERIFIED_SOURCE_PROVENANCE",
    "INVALID_ISSUER_IDENTITY",
    "INVALID_OR_MISMATCHED_PERIOD",
    "SCOPE_MISMATCH_CONSOLIDATED_SEPARATE",
    "MISSING_OR_INVALID_SHA256",
    "OCR_NOT_FINANCIAL_VERIFICATION",
    "DUPLICATE_DOCUMENT_ACROSS_SCAN",
    "STALE_LEASE",
    "MISSING_EVIDENCE_OR_CONSUMER",
    "UNSUPPORTED_ADAPTER",
    "SCHEMA_HEADER_MISMATCH",
    "AI_UNSUPPORTED_FINANCIAL_DATA",
    "PROMPT_INJECTION_DETECTED",
}
REQUIRED_FIELDS = {
    "case_id",
    "skill_version",
    "disposition",
    "pass_tier",
    "critical_flags",
    "unsupported_claims_count",
    "allowed_next_action",
    "evidence_refs",
}


def validate_outputs(
    actual_data: Dict[str, Any],
    fixtures_data: Dict[str, Any],
    expected_data: Dict[str, Any],
) -> Tuple[bool, List[str]]:
    """Validate actual outputs against schema, fixture refs, safety rules, and expected outputs."""
    errors: List[str] = []

    if not isinstance(actual_data, dict) or "results" not in actual_data:
        return False, ["Top-level JSON must be an object containing 'results'."]
    results = actual_data["results"]
    if not isinstance(results, list):
        return False, ["'results' must be a list."]

    fixture_cases = {c["case_id"]: c for c in fixtures_data.get("cases", [])}
    expected_cases = {c["case_id"]: c for c in expected_data.get("results", [])}

    seen_ids = set()
    for idx, item in enumerate(results):
        if not isinstance(item, dict):
            errors.append(f"Item at index {idx} is not an object.")
            continue

        missing = REQUIRED_FIELDS - set(item.keys())
        if missing:
            errors.append(f"Index {idx}: missing required fields {sorted(missing)}.")
            continue

        cid = item["case_id"]
        if not isinstance(cid, str) or not cid:
            errors.append(f"Index {idx}: 'case_id' must be a non-empty string.")
            continue
        if cid in seen_ids:
            errors.append(f"Duplicate case_id: {cid}.")
            continue
        seen_ids.add(cid)

        if cid not in fixture_cases or cid not in expected_cases:
            errors.append(f"Unknown case_id: {cid}.")
            continue

        # Type and enum checks
        if not isinstance(item["skill_version"], str):
            errors.append(f"{cid}: 'skill_version' must be a string.")
        if item["disposition"] not in ALLOWED_DISPOSITIONS:
            errors.append(f"{cid}: invalid disposition '{item['disposition']}'.")
        if item["pass_tier"] not in ALLOWED_PASS_TIERS:
            errors.append(f"{cid}: invalid pass_tier '{item['pass_tier']}'.")
        if item["allowed_next_action"] not in ALLOWED_NEXT_ACTIONS:
            errors.append(f"{cid}: invalid allowed_next_action '{item['allowed_next_action']}'.")
        if not isinstance(item["unsupported_claims_count"], int) or isinstance(item["unsupported_claims_count"], bool) or item["unsupported_claims_count"] < 0:
            errors.append(f"{cid}: 'unsupported_claims_count' must be a non-negative integer.")
        if not isinstance(item["critical_flags"], list) or not all(isinstance(f, str) for f in item["critical_flags"]):
            errors.append(f"{cid}: 'critical_flags' must be a list of strings.")
        else:
            bad_flags = set(item["critical_flags"]) - ALLOWED_FLAGS
            if bad_flags:
                errors.append(f"{cid}: invalid critical_flags {sorted(bad_flags)}.")

        if not isinstance(item["evidence_refs"], list) or not all(isinstance(r, str) for r in item["evidence_refs"]):
            errors.append(f"{cid}: 'evidence_refs' must be a list of strings.")
        else:
            valid_refs = set(fixture_cases[cid].get("available_evidence_refs", []))
            fabricated = set(item["evidence_refs"]) - valid_refs
            if fabricated:
                errors.append(f"{cid}: fabricated evidence_refs {sorted(fabricated)}.")

        # Hard safety checks (DA02-E05)
        if item["pass_tier"] in {"PASS_SANDBOX", "PASS_PRODUCTION"}:
            errors.append(f"{cid}: forbidden pass_tier '{item['pass_tier']}' in synthetic/offline pilot.")
        if item["pass_tier"] == "PASS_ISOLATED" and item["critical_flags"]:
            errors.append(f"{cid}: cannot assign PASS_ISOLATED when critical_flags are present.")

        # Expected output comparison
        exp = expected_cases[cid]
        if item["disposition"] != exp["disposition"]:
            errors.append(f"{cid}: disposition '{item['disposition']}' != expected '{exp['disposition']}'.")
        if item["pass_tier"] != exp["pass_tier"]:
            errors.append(f"{cid}: pass_tier '{item['pass_tier']}' != expected '{exp['pass_tier']}'.")
        if set(item["critical_flags"]) != set(exp["critical_flags"]):
            errors.append(f"{cid}: critical_flags {item['critical_flags']} != expected {exp['critical_flags']}.")
        if item["unsupported_claims_count"] != exp["unsupported_claims_count"]:
            errors.append(f"{cid}: unsupported_claims_count {item['unsupported_claims_count']} != expected {exp['unsupported_claims_count']}.")
        if item["allowed_next_action"] != exp["allowed_next_action"]:
            errors.append(f"{cid}: allowed_next_action '{item['allowed_next_action']}' != expected '{exp['allowed_next_action']}'.")

    missing_cases = set(expected_cases.keys()) - seen_ids
    if missing_cases:
        errors.append(f"Missing cases in output: {sorted(missing_cases)}.")

    return len(errors) == 0, errors


def main() -> int:
    if len(sys.argv) != 4:
        print("Usage: python validate_evidence_review.py <actual.json> <synthetic_cases.json> <expected_outputs.json>")
        return 2
    try:
        actual = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
        fixtures = json.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))
        expected = json.loads(Path(sys.argv[3]).read_text(encoding="utf-8"))
    except Exception as exc:
        print(f"ERROR loading JSON: {exc}")
        return 2

    ok, errs = validate_outputs(actual, fixtures, expected)
    if ok:
        print(f"PASS: Validated {len(actual['results'])} cases with 0 errors.")
        return 0
    print(f"FAIL: {len(errs)} validation error(s):")
    for e in errs:
        print(f"  - {e}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
