# CAD-M2-04-R01 SUMMARY — TARGETED CORRECTNESS PATCH

- **Baseline Commit:** `2387e8c00a8ece71ca75c0b27c796ab30b7d82ef` (main working tree untouched)
- **Input Candidate V1:** `CAD_M2_04_CANDIDATE.zip` (`70,218` bytes, SHA-256 `5d5cf3a46a239488dd9be9a8c1e1b1d0350319e214b11cd12609af83710c06c5`, untouched)
- **Targeted Regression (`python -X dev`):** **12/12 PASS** (`0.676s`, exit code `0`, `TARGETED_REGRESSION_R01.log`)
- **Full Regression (`python -X dev`):** **107/107 PASS** (`59.603s`, exit code `0`, `0` warnings, `FULL_REGRESSION_R01.log`) — 101 existing tests preserved (with BUG-01 contract update in `test_01`) + 6 new R01 corrective tests.

## Corrective Fixes Verified

- **BUG-01 (`INVALID_ORIENTATION_LOWER_BOUND`):** `PASS` — Replaced `same_bucket_parallel_or_collinear_pairs_lower_bound` with `directional_candidate_statistics` (`is_verified_lower_bound: false`, explicit `same_bucket_candidate_pairs`, `verified_directional_relations_count`, `unexamined_directional_pairs_possible`). Verified against exact independent counterexample (`test_01`).
- **BUG-02 (`GLOBAL_BOUNDED_WORKLOAD_BUDGET`):** `PASS` — Unified global candidate-pair and output-relation budgets across combined LINE + lazy CIRCLE workload (`sequential_line_then_circle`), with full `workload_accounting`. Verified on 6 concentric circles with budget `1/1` (`examined_circle_pairs=1`, `returned_relations=1`, `generated_relations=2`, `truncated=True`) and mixed LINE/CIRCLE (`test_02`, `test_03`).
- **BUG-03 (`CURVED_GEOMETRY_BOUNDING_BOX`):** `PASS` — Exact planar WCS arc bounding box (`_planar_arc_bbox_and_midpoint`) covering cardinal extrema `0/90/180/270 deg` for `ARC` and `LWPOLYLINE` `bulge_arc`. Verified on independent counterexample `bulge=+1` -> `[0, -5, 10, 0]`, `bulge=-1` -> `[0, 20, 10, 25]`, and arc crossing 0° (`test_04`).
- **BUG-04 (`TWO_CURVE_CLOSED_LOOP_CLASSIFICATION`):** `PASS` — Geometric validity check for 2-edge cycles: complementary semicircular ARCs -> `closed_loop_candidate`; reversed coincident LINEs and identical overlapping ARCs -> `coincident_or_overlapping_pair` (`test_05`).
- **INT-01 (`CLI BOUNDED MODE INTEGRATION`):** `PASS` — Added `--analysis-mode`, `--max-candidate-pairs`, `--max-output-relations` to both `geometry_analyzer.py` and `drawing_structure.py` CLIs; preserves `exact` default; rejects `<= 0` budgets with exit code `2` (`test_06`).
- **EVD-01 (`RSS MEASUREMENT`):** `PASS` — Fixed 64-bit Windows `GetCurrentProcess()` `restype=c_void_p` + `K32GetProcessMemoryInfo` (self-check OK: `18.62 MB`), with `null` + `UNAVAILABLE` fallback (never `0.0`).
- **EVD-02 (`EXACT BASELINE PATCH APPLICABILITY`):** `PASS` — `git apply --check` & `git apply` exit code `0` on fresh commit `2387e8c0`, all 10 files verified (`PATCH_APPLICABILITY_EVIDENCE.json`).

## Acceptance Gates Status

| Gate | Status | Evidence |
|---|---|---|
| **G0 — Baseline & Resource Integrity** | `PASS` | HEAD `2387e8c0` clean; V1 ZIP SHA-256 & CRC & 16/16 manifest MATCH; Task D JSON & real DXF SHA-256 MATCH. |
| **G1 — Reuse & License Provenance** | `PASS` | `OMNICAD_REUSE_REPORT.md`, `third_party/omnicad/LICENSE`, `PROVENANCE.md` preserved; `dimension_consistency.py` 20/20 PASS. |
| **G2 — Performance Correctness & Global Budget** | `PASS` | BUG-01 & BUG-02 verified (`test_01`, `test_02`, `test_03`). |
| **G3 — Native Dimension Extraction Preservation** | `PASS` | `cad_parser.py` dimension extraction & 20/20 OmniCAD tests preserved. |
| **G4 — Curved Geometry & Topology Correctness** | `PASS` | BUG-03 & BUG-04 verified (`test_04`, `test_05`). |
| **G5 — Existing Regression Preservation** | `PASS` | 107/107 PASS (`FULL_REGRESSION_R01.log`, exit code `0`). |
| **G6 — Generalization & Independent Fixtures** | `PASS` | 24/24 synthetic DXF regression fixtures + independent R01 counterexample fixtures PASS. |
| **G7 — Real Drawing Benchmark** | `BLOCKED` | `BLOCKED_LOW_RAM` (`RAM_PREFLIGHT_GIB = 0.88 GiB < 1.00 GiB` safety gate); 0 runs executed; no retry per Supervisor limits. |
| **G8 — Source Preservation & Candidate Integrity** | `PASS` | V1 ZIP, main working tree, Task D JSON (`2/10`, `EVIDENCE_GATE_NONCONFORMANCE_PENDING_CLASSIFICATION`), and real DXF untouched; `BASELINE_TO_R01.diff` verified cleanly on exact baseline; R01 ZIP CRC OK. |
