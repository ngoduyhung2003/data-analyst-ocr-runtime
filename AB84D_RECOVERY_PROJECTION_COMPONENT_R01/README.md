# AB84D_RECOVERY_PROJECTION_COMPONENT_R01

**Version:** `0.1.0-r01`  
**Status:** Isolated CLI & Versioned Packaging Candidate (awaiting Master Supervisor independent acceptance — NOT self-promoted to Maturity Level B)  
**Mode:** Strictly offline, read-only, zero network/Registry CAS/Runtime mutations.

## Baseline Core Pins (Unmodified)
- `runtime_r053_projection_adapter.py`: `208ba05d79eaffc4bc6e40f6ab65adefefa3be0bcdce79fe89085f6c0c450d9a`
- `registry_schema_v2.py`: `18c3018e2dc1126454be81936244e02b999796629800a709e49baf4f2ca41c85`

## Usage

```bash
PYTHONDONTWRITEBYTECODE=1 python -B recovery_projection_cli.py project --config config.json
# or via stdin:
PYTHONDONTWRITEBYTECODE=1 python -B recovery_projection_cli.py project < config.json
```

- **stdout:** Deterministic JSON response envelope (`sort_keys=True`, `indent=2`, trailing LF).
- **stderr:** Sanitized JSON error envelope (`{"detail":...,"error_code":...}`). Never leaks secrets or raw DB bodies.
- **Implicit output files:** None.

## Exit Code Contract

| Code | Name | Meaning |
|---:|---|---|
| `0` | `EXIT_OK` | Successful projection (`PROJECTED_COMPLETE` or `PROJECTED_PARTIAL`) |
| `2` | `EXIT_INVALID_INPUT` | Malformed JSON, empty input, unknown keys, missing required config field |
| `3` | `EXIT_MISSING_REQUIRED_SOURCE` | Missing required or explicitly specified input file |
| `4` | `EXIT_IDENTITY_CONFLICT` | Identity conflict quarantined (`REMOTE_IDENTITY_MISMATCH`) |
| `5` | `EXIT_INTEGRITY_FAILURE` | Source SHA-256 changed, pin mismatch, or module load failure |
| `6` | `EXIT_SCHEMA_VALIDATION_FAILURE` | Schema v2 DTO validation or evidence contract failure |
| `7` | `EXIT_SECRET_HYGIENE_FAILURE` | Secret/credential or raw body leakage rejected |
| `10` | `EXIT_INTERNAL_ERROR` | Unexpected internal execution error |

## Response Envelope Contract
- `component_name`, `component_version`, `schema_version` (`2`), `execution_status`
- `record_id`, `payload_sha256`, `classification`, `recovery_decision`, `comment_id_status` (`MISSING_OR_NOT_ESTABLISHED` when `comment_id=null`)
- `source_integrity`: per-source `{status: "UNCHANGED_VERIFIED" | "CHANGED" | "MISSING_NOT_VERIFIABLE", before_sha256, after_sha256}`
- `missing_sources`, `reconciliation_report`, `authority_flags` (all `false`), `dto` (unmodified core Schema v2 DTO)
