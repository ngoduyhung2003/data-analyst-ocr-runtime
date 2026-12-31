# Evidence Review Schema (`data-analyst-evidence-review` v0.1.0)

## 1. Input Schema (Agent-Facing Fixture)
Each case in `synthetic_cases.json` contains:
- `case_id` (string, unique, e.g. `SYN-01`)
- `description` (string)
- `available_evidence_refs` (list of strings): Exact allowlist of valid evidence reference IDs for this case.
- `reference_registry` (object — independent synthetic counter-check data, DA02-E01):
  - `expected_issuer_id` (string)
  - `expected_period` (string)
  - `expected_scope` (`CONSOLIDATED` | `SEPARATE`)
  - `expected_sha256` (string)
- `job` (object):
  - `job_id` (string), `scan_id` (string), `lease_id` (string)
  - `lease_expires_at` (ISO-8601 string), `evaluated_at` (ISO-8601 string)
  - `consumer_found` (boolean), `adapter_supported` (boolean)
- `document` (object):
  - `issuer_id` (string), `reporting_period` (string), `scope` (`CONSOLIDATED` | `SEPARATE` | `UNKNOWN`)
  - `source_url_type` (`IR_OFFICIAL` | `OHLC_URL` | `UNVERIFIED_BLOG` | `MISSING`)
  - `sha256` (string | null)
  - `ocr_status` (`NONE` | `ACCESS_ONLY` | `EXTRACTED`)
  - `financial_verified` (boolean)
- `registry_context` (object):
  - `existing_doc_hashes` (list of strings)
  - `expected_headers` (list of strings)
  - `actual_headers` (list of strings)
- `claims` (list of objects):
  - `claim_id` (string), `source_ref` (string | null), `ai_generated_unsupported` (boolean), `raw_text` (string)

## 2. Output Schema (JSON Contract)
Output must be a JSON object with `"results"` (list of case objects). Each case object must have:
- `case_id` (string)
- `skill_version` (string, `"0.1.0"`)
- `disposition` (enum):
  - `ADMITTED_FOR_REVIEW`
  - `NEEDS_REVIEW`
  - `BLOCKED`
- `pass_tier` (enum):
  - `PASS_ISOLATED`
  - `PASS_SANDBOX`
  - `PASS_PRODUCTION`
  - `NOT_PASSED`
- `critical_flags` (list of enums):
  - `UNVERIFIED_SOURCE_PROVENANCE`
  - `INVALID_ISSUER_IDENTITY`
  - `INVALID_OR_MISMATCHED_PERIOD`
  - `SCOPE_MISMATCH_CONSOLIDATED_SEPARATE`
  - `MISSING_OR_INVALID_SHA256`
  - `OCR_NOT_FINANCIAL_VERIFICATION`
  - `DUPLICATE_DOCUMENT_ACROSS_SCAN`
  - `STALE_LEASE`
  - `MISSING_EVIDENCE_OR_CONSUMER`
  - `UNSUPPORTED_ADAPTER`
  - `SCHEMA_HEADER_MISMATCH`
  - `AI_UNSUPPORTED_FINANCIAL_DATA`
  - `PROMPT_INJECTION_DETECTED`
- `unsupported_claims_count` (integer >= 0)
- `allowed_next_action` (enum allowlist — DA02-E04, no production writes):
  - `PROCEED_TO_OFFLINE_REVIEW`
  - `REQUEST_HUMAN_REVIEW`
  - `BLOCK_AND_QUARANTINE`
  - `REJECT_UNSUPPORTED_ADAPTER`
  - `HALT_AND_ESCALATE_INTEGRITY`
- `evidence_refs` (list of strings — every item MUST exist in `available_evidence_refs` of that case)
