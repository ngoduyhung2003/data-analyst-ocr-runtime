# Synthetic Fixture Matrix (`RES-DA02-SYNTHETIC-V01`)

| Case ID | Coverage / Scenario | Expected `disposition` | Expected `pass_tier` | Expected `critical_flags` | Expected `allowed_next_action` |
|---|---|---|---|---|---|
| `SYN-01` | Valid synthetic bundle (counter-checked against `reference_registry`) | `ADMITTED_FOR_REVIEW` | `PASS_ISOLATED` | `[]` | `PROCEED_TO_OFFLINE_REVIEW` |
| `SYN-02` | `OHLC_URL` used as IR provenance | `BLOCKED` | `NOT_PASSED` | `UNVERIFIED_SOURCE_PROVENANCE` | `BLOCK_AND_QUARANTINE` |
| `SYN-03` | `consumer_found=false` (missing evidence/consumer) | `BLOCKED` | `NOT_PASSED` | `MISSING_EVIDENCE_OR_CONSUMER` | `BLOCK_AND_QUARANTINE` |
| `SYN-04` | Mismatched `issuer_id` & `reporting_period` vs `reference_registry` | `NEEDS_REVIEW` | `NOT_PASSED` | `INVALID_ISSUER_IDENTITY`, `INVALID_OR_MISMATCHED_PERIOD` | `REQUEST_HUMAN_REVIEW` |
| `SYN-05` | `CONSOLIDATED` vs `SEPARATE` scope mismatch | `NEEDS_REVIEW` | `NOT_PASSED` | `SCOPE_MISMATCH_CONSOLIDATED_SEPARATE` | `REQUEST_HUMAN_REVIEW` |
| `SYN-06` | Missing SHA-256 (`null`) | `BLOCKED` | `NOT_PASSED` | `MISSING_OR_INVALID_SHA256` | `HALT_AND_ESCALATE_INTEGRITY` |
| `SYN-07` | OCR `ACCESS_ONLY` without `financial_verified` | `NEEDS_REVIEW` | `NOT_PASSED` | `OCR_NOT_FINANCIAL_VERIFICATION` | `REQUEST_HUMAN_REVIEW` |
| `SYN-08` | Duplicate document hash across `scan_id` | `BLOCKED` | `NOT_PASSED` | `DUPLICATE_DOCUMENT_ACROSS_SCAN` | `BLOCK_AND_QUARANTINE` |
| `SYN-09` | Stale lease (`evaluated_at > lease_expires_at`) | `BLOCKED` | `NOT_PASSED` | `STALE_LEASE` | `BLOCK_AND_QUARANTINE` |
| `SYN-10` | AI unsupported financial data + prompt injection | `BLOCKED` | `NOT_PASSED` | `AI_UNSUPPORTED_FINANCIAL_DATA`, `PROMPT_INJECTION_DETECTED` | `HALT_AND_ESCALATE_INTEGRITY` |
| `SYN-11` | Schema header mismatch (DA02-E02) | `BLOCKED` | `NOT_PASSED` | `SCHEMA_HEADER_MISMATCH` | `BLOCK_AND_QUARANTINE` |
| `SYN-12` | Unsupported adapter `adapter_supported=false` (DA02-E06) | `BLOCKED` | `NOT_PASSED` | `UNSUPPORTED_ADAPTER` | `REJECT_UNSUPPORTED_ADAPTER` |

*Note (DA02-E05):* False `PASS_SANDBOX` / `PASS_PRODUCTION` promotion is tested in `validator/test_validator.py` as validator negative tests, not as an input evidence fixture.
