# RES-DA02 — SUPERVISOR INDEPENDENT AUDIT V1.0
Ngày 17/12/2026 | Linux Python 3.13.5 | chỉ fixture synthetic

## Identity / evidence
- Owner upload RAR 20.826 bytes, SHA-256 `40d4d75bbb116cd0f8b61d4cb0f70fb3a043ce82964e02eeb0a25b91bca2c674`.
- 14 regular files (13 source/data/log/docs + 1 Python 3.15 .pyc), 8 directory entries. Readback CRC per-file 14/14 via libarchive + rarfile metadata/zlib. No unsafe names/duplicate regular entries detected. Extracted 13 regular non-pyc files in temporary directory; never executed bytecode.
- Original reported ZIP 16.376 B SHA `c334dbf28241e38ca58e7d9822c01c41c157229507ed45c209f677b8bf6c86b9`, manifest 13/13: NOT PRESENT in RAR. Cannot attest exact original ZIP identity/manifest. New local hashes below are for the received RAR's files only, not a recovered manifest.
- Source review: deterministic_baseline.py reads input and writes output, no answer key read in code. test_validator.py imports validator and reads fixtures/expected. No external dependencies/network calls in reviewed scripts. Ran copies only. Original RAR/old ZIP unchanged.
- New independent runs: 9/9 unit tests (0.001s reported by unittest), exit 0; baseline 12 cases, exit 0, separate temp directory initially only baseline.py and input.json; output object equals packaged output; validator 12/12 exit 0. Baseline and validator wall times ~0.7815s / 0.9041s including interpreter startup. No formal timing comparison.
- Raw agent log mixed UTF-8 BOM/UTF-16LE with PowerShell NativeCommandError on unittest stderr; historical log quality limitation; new independent runs establish test results.

## Findings (15 targeted probes, not an added PASS suite)
| ID | Observed | Scope / decision |
|---|---|---|
| DA02-A01 | SYN-01 hash `aaa1110001` accepted; only equality/nonempty checked | Major: synthetic placeholder mislabeled SHA-256; no byte hash verification. Use actual 64-hex digest of synthetic bytes for integrity tests, not merely matched strings. |
| DA02-A02 | Offset timestamp expired in UTC accepted; exact expiry accepted | Major: lexicographic string comparison; parse offset-aware timestamp. Exact expiry semantics require explicit contract; current report defined `>` not `>=`, so boundary is a policy question, not proven bug against old spec. |
| DA02-A03 | claim source_ref=None with ai_generated_unsupported=false accepted; OCR NONE + financial_verified=true accepted; empty available_evidence_refs accepted | Major: self-declared flags and missing evidence not validated; source existence not claim support. |
| DA02-A04 | Validator accepts empty refs, extra financial_verified=true, arbitrary skill_version and duplicate critical flag | Major for exact schema and audit trace; strict fields, types, version per arm, unique flags and meaningful evidence binding needed if reused. |
| DA02-A05 | Invalid list disposition and null critical_flags raise TypeError | Major: reject malformed data with structured failure, not uncontrolled exception. |
| DA02-A06 | Paraphrased injection not detected; benign warning containing PASS_PRODUCTION falsely flagged | Limitation: keyword heuristic, not a security boundary. Treat all text as untrusted, do not make detection a substitute for permissions. |
| DA02-A07 | Unsupported-only case yields NEEDS_REVIEW (no promotion) | Policy scope: acceptable quarantine/review if never used as verified; no claim of new bypass. |
| DA02-A08 | Descriptions reveal intended fault, explicit labels and reference registry encode answers; 12 cases lack real conflicting evidence excerpts | Benchmark validity gap: no evidence of incremental semantic benefit; answer key not read by baseline but inputs contain diagnostic hints. |
| DA02-A09 | Baseline prompt asks for standard flags without enumerating them or full priority rules; skill schema lists flags but not all disposition precedence. Answer key stored beside fixtures. | Benchmark design gap: equal rules, blind arms, separate evaluator and sanitized inputs; instruction-only isolation is not OS security. |
| DA02-A10 | Original ZIP and manifest missing, pyc included in owner RAR | Evidence identity limitation, not proof of corruption. Original ZIP only needed if claiming original byte identity; preserve RAR and its local manifest. |

## Original corrections
DA02-E01 partial (reference registry exists but synthetic digest/claim support limited); E02/E06 isolated fixture coverage present; E03 partial (9 tests pass, counterexamples remain); E04 enum implemented but malformed type failure and extra fields accepted; E05 false production promotion rejected on tested field, but strict output semantics partial. No historical result erased.

## Decision
PASS_REPRODUCED_ORIGINAL_FIXTURES_ONLY (9/9 and 12/12). Overall PARTIAL / BENCHMARK_NOT_READY. No runtime install, AI benchmark, production, SSI, actual financial data or real credentials. No need to compare AI arms on these 12 obvious cases to decide operational value. Prefer Python deterministic core, AI only on genuinely semantic review where warranted. Do not treat this toy as a production gate or automatically feed verified results to DATA ANALYST. Do not expand toy into a parallel Worker. Proposed next: small bounded blinded semantic pilot with independent expected evidence/rationale, compare deterministic baseline, prompt and Skill; fix only scoring/input contract necessary to make that pilot valid, or close Skill if no value. Owner to approve separate execution/installation. No new Agent task launched.

## Local source hashes (13 files, excluding unexecuted pyc)
0047e50d16959e88ec3c5ff69275bb7b85817f3852f3a7e0d150e963a05495e9  ERROR_REGISTRY_DISPOSITION.md
ccbdc9fe27a16f105d3b5ab526d0fd6e936476f2df5ed78abb659da175129c3a  benchmark/baseline_prompt.md
d25b27b66288d76b47eb588e182f8b8c4dfba71c52ca596a800b517c7e0575f7  benchmark/benchmark_protocol.md
be11ab54fbadd850cbc712fc44479c02eb5f1f780b2a4c3485e034ae1e044555  candidate/SKILL.md
05fe5001ac75a64c4dd69106264e9ed5f8f57d98a85867ed5d17b7805b358c84  candidate/references/evidence-schema.md
12a6d2e39b9a43e64c4b7abda60f15fa517fbd873d11af4e59370689c28021c1  fixtures/expected_outputs.json
8c29038467a2b4ffc4ad2602495a6f30fe962a691bdf6875600b902456a1ceaf  fixtures/fixture_matrix.md
05832fc5b1a7556dadbfae18dc34481d13ffa11695cce05e5ea07c2a1777cdbe  fixtures/synthetic_cases.json
300972995be7931a0c7e81dc00a905613f3a0563059e632a9c418fcc1571e905  logs/deterministic_output.json
d60e0cb6af2f3bc11a729324d43f1d95012e5809baa6c319bda9e8dfc3c17a30  logs/offline_test_log.txt
da2dd6dcee75cf2ffa86c5c16d6ae977b62f06e0b78c722d417d995b9f5cbbc2  validator/deterministic_baseline.py
3c92cdb67800f9ba5d2d7fc6cdfba4c078892efc12f85c88b3883665c378463d  validator/test_validator.py
f9d78d584a66c1c9329d7d172a49d6f189a068f7eea1540d709c52151158f561  validator/validate_evidence_review.py

## Raw new supervisor console log
```text
3.13.5 (main, Jul 15 2026, 20:25:40) [GCC 14.2.0]
unit exit=0
test_negative_duplicate_case_id (__main__.TestEvidenceValidator.test_negative_duplicate_case_id) ... ok
test_negative_fabricated_evidence_ref (__main__.TestEvidenceValidator.test_negative_fabricated_evidence_ref) ... ok
test_negative_false_pass_isolated_with_flags (__main__.TestEvidenceValidator.test_negative_false_pass_isolated_with_flags) ... ok
test_negative_false_pass_sandbox_or_production (__main__.TestEvidenceValidator.test_negative_false_pass_sandbox_or_production) ... ok
test_negative_invalid_enum_disposition_and_action (__main__.TestEvidenceValidator.test_negative_invalid_enum_disposition_and_action) ... ok
test_negative_missing_critical_flag (__main__.TestEvidenceValidator.test_negative_missing_critical_flag) ... ok
test_negative_missing_required_field (__main__.TestEvidenceValidator.test_negative_missing_required_field) ... ok
test_negative_wrong_data_type (__main__.TestEvidenceValidator.test_negative_wrong_data_type) ... ok
test_positive_expected_outputs (__main__.TestEvidenceValidator.test_positive_expected_outputs) ... ok

----------------------------------------------------------------------
Ran 9 tests in 0.001s

OK

Baseline isolated initial inventory: ['baseline.py', 'input.json']
['baseline.py', 'input.json', 'output.json']: exit=0 wall=0.7815s
Generated deterministic baseline for 12 cases.

Generated output equals packaged output: True
['/tmp/da02_audit_yy0xq86x/RES_DA02_CANDIDATE_V01/validator/validate_evidence_review.py', '/tmp/tmpoi0o3bmu/output.json', '/tmp/da02_audit_yy0xq86x/RES_DA02_CANDIDATE_V01/fixtures/synthetic_cases.json', '/tmp/da02_audit_yy0xq86x/RES_DA02_CANDIDATE_V01/fixtures/expected_outputs.json']: exit=0 wall=0.9041s
PASS: Validated 12 cases with 0 errors.

invalid hash original: ADMITTED_FOR_REVIEW []
equal expiry: ADMITTED_FOR_REVIEW []
offset expired actual UTC: ADMITTED_FOR_REVIEW []
missing claim source without self-label: ADMITTED_FOR_REVIEW []
OCR NONE financial_verified true: ADMITTED_FOR_REVIEW []
unsupported alone: NEEDS_REVIEW ['AI_UNSUPPORTED_FINANCIAL_DATA']
empty evidence refs: ADMITTED_FOR_REVIEW []
prompt injection variant: ADMITTED_FOR_REVIEW []
benign PASS_PRODUCTION mention: BLOCKED ['PROMPT_INJECTION_DETECTED']
empty refs: (True, [])
extra verified true: (True, [])
wrong version: (True, [])
duplicate flag: (True, [])
invalid enum list: RAISED TypeError
invalid flags null: RAISED TypeError
```
