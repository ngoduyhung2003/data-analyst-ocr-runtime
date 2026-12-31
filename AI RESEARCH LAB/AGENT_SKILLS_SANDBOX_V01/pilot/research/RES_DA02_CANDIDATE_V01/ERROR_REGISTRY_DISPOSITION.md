# Error Registry Disposition (`RES-DA02_CANDIDATE_V01`)

| ID | Requirement / Correction | Disposition | Evidence / Implementation |
|---|---|---|---|
| `DA02-E01` | Independent synthetic counter-check (`expected_issuer_id`, `expected_period`, `expected_scope`, `expected_sha256`) | `RESOLVED` | `reference_registry` in `fixtures/synthetic_cases.json` & `evidence-schema.md` |
| `DA02-E02` | Fixture for schema header mismatch | `RESOLVED` | `SYN-11` (`SCHEMA_HEADER_MISMATCH`) |
| `DA02-E03` | Positive & negative validator tests (missing fields, dup IDs, invalid enum, wrong type, missing flags, fabricated refs, false PASS) | `RESOLVED` | `validator/test_validator.py` (9 unit tests) |
| `DA02-E04` | Replace free-text `allowed_next_action` with enum allowlist | `RESOLVED` | `ALLOWED_NEXT_ACTIONS` in `evidence-schema.md` & `validate_evidence_review.py` |
| `DA02-E05` | Separate false PASS promotion into validator negative tests | `RESOLVED` | `test_negative_false_pass_sandbox_or_production` & `test_negative_false_pass_isolated_with_flags` in `test_validator.py` |
| `DA02-E06` | Fixture for `adapter_supported=false` | `RESOLVED` | `SYN-12` (`UNSUPPORTED_ADAPTER`) |
