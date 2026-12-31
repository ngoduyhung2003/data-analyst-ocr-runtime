# CAD-M2-04 SUMMARY — GEOMETRY, DIMENSION & PERFORMANCE UPGRADE

- **Baseline Commit:** `2387e8c00a8ece71ca75c0b27c796ab30b7d82ef` (main working tree untouched)
- **Python / Dependencies:** Python 3.15.2 (Win64), `ezdxf 1.4.5`, `pdfplumber 0.11.11` (in isolated `.venv_m2_03b`; zero new dependencies installed)
- **Full Regression (`python -X dev`):** **101/101 PASS** (`61.252s`, exit code `0`, `0` warnings) — 75 baseline + 20 OmniCAD `dimension_consistency` + 6 M2-04 upgrade tests (including all 24 DXF regression fixtures).

## Acceptance Gates Status

| Gate | Status | Evidence |
|---|---|---|
| **G0 — Baseline & Resource Integrity** | `PASS` | HEAD `2387e8c0` clean; all 3 OmniCAD resources SHA-256 + CRC MATCH; Task D JSON & real DXF SHA-256 MATCH; RAM `2.98 GiB >= 1 GiB`. |
| **G1 — Reuse & License Provenance** | `PASS` | `OMNICAD_REUSE_REPORT.md`, `third_party/omnicad/LICENSE`, `third_party/omnicad/PROVENANCE.md` preserved; no OmniGB imported. |
| **G2 — Performance Correctness** | `PASS` | `mode="exact"` preserves distant parallel/perpendicular & exact 3D checks; `mode="bounded"` enforces `max_candidate_pairs`/`max_output_relations` pre-materialization + orientation-bucket lower bounds (`test_01`, `test_02`). |
| **G3 — Native Dimension Extraction** | `PASS` | `cad_parser.py` extracts `raw_dimtype`, `dimension_type_name`, `definition_points`, `native_measurement`, `measurement_semantics`, `effective_style` (`dimlfac`), `text_override_status`; `dimension_consistency.py` 20/20 PASS; 3 real DXF dimensions (`1FB8`, `16D69`, `19B9A`) extracted (`1169.0 mm`, `dimlfac=5.0`). |
| **G4 — ARC & LWPOLYLINE Extraction/Topology** | `PASS` | 1,215/1,215 ARCs (100%) and 1,462/1,462 LWPOLYLINEs (41,295 straight + 3 degenerate) extracted; non-planar extrusions & degenerate segments flagged; `insufficient_topology` reduced 76.5% (`3,495 -> 821`). |
| **G5 — Existing Regression Preservation** | `PASS` | 101/101 PASS (`FULL_REGRESSION.log`, exit code `0`). |
| **G6 — Generalization & Independent Fixtures** | `PASS` | 24/24 synthetic DXF regression fixtures PASS (labeled as regression fixtures, not unseen holdout) + independent M2-04 geometric/dimension fixtures PASS. |
| **G7 — Real Drawing Benchmark** | `PARTIAL` | Completed within 120s limit (`61.129s` end-to-end: parser `14.452s`, bounded rels `12.317s`, topology `9.399s` on `55,591` edges, region+ann `24.96s`; Python traced peak `142.21 MB`; SHA-256 unchanged). Exceeds stretch target (`<10s` additional / `<30s` total) and `process_rss_peak_mb` readback returned `0.0` (psapi call needs `GetProcessMemoryInfo` handle check). |
| **G8 — Source Preservation & Candidate Integrity** | `PASS` | Main repo untouched; Task D JSON untouched; real DXF SHA-256 unchanged; `CAD_M2_04_CANDIDATE.zip` + `SHA256SUMS.txt` verified. |

## Task D Handover & Remaining Limitations
- **Task D Evidence Preserved:** `PILOT_RESULT_M2_REAL_DRAWING_TASK_D.json` (SHA-256 `25290867...`, benchmark `2/10 — FAIL_QUESTION_SCOPE`, `EVIDENCE_GATE_NONCONFORMANCE_PENDING_CLASSIFICATION`) preserved untouched for M4 handover.
- **Remaining Limitations:** `SPLINE` (461), `ELLIPSE` (357), `INSERT` block explosion (44), and `HATCH` (232) remain out of topology scope; region/annotation clustering on 17k+ objects takes `24.96s` and can be further optimized post-M2-04 if needed.
