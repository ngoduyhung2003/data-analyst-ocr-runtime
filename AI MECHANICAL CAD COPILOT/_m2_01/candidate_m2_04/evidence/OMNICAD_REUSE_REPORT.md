# OMNICAD REUSE REPORT — CAD-M2-04

- **Source Archive 1:** `OmniCAD-Skill-main%20%28cad%20skill%29.zip` (SHA-256: `71057627d28f385b4ccfd0b96665b6bd39036631636b6e662b1a5aa69b74c06b`, MIT License)
- **Source Archive 2:** `CAD_RES_OMNICAD_01_OFFLINE_PILOT_V01 (1).zip` (SHA-256: `ddd7c5a8d616018fdfb86bf33da5eb0849484b4967e45859c58a5e7ac7d7417d`)
- **Resource Index:** `OMNICAD_V13_RESOURCE_INDEX_20261208.json` (SHA-256: `fcda74e6982cc782a165b39e008e706f350511f16f6cbfea861dc751ff0a6785`)
- **License & Provenance:** MIT License (`third_party/omnicad/LICENSE`) and `third_party/omnicad/PROVENANCE.md` preserved verbatim. No unverified OmniGB standard tables imported into Verified Knowledge Registry.

| Source Path | Function / Algorithm | Classification | Target Module | Rationale & Limitations |
|---|---|---|---|---|
| `pilot/mechcad/dimension_consistency.py` (`52dab09b92be655c...`) | `audit()` + 20 unit tests | `REUSE_DIRECTLY` | `mechcad/dimension_consistency.py`, `tests/test_dimension_consistency.py` | Audited 20/20 PASS_ISOLATED; preserves reviewed handle bindings, WCS XY, explicit mm, `PASS_NUMERIC_SCOPE`/`UNVERIFIED`/`FAIL_NUMERIC_SCOPE` semantics. |
| `src/omnicad/units.py` (`bb83263026e346c0...`) | `measurement`, `model_tolerance`, `dimension_factor` | `REUSE_WITH_ADAPTER` | `mechcad/cad_parser.py` (`effective_style.dimlfac`) | Reused explicit unit and `dimlfac` scale factor concepts without importing job-manifest schema. |
| `src/omnicad/dimensions.py` (`d5e09e53e5e9d7bc...`) | `geometry_errors`, `style_errors` | `RESEARCH_REFERENCE` | `mechcad/cad_parser.py` (`_extract_dimension_data`) | Manifest-driven verifier; native `defpoint`, `get_measurement()`, `override()` patterns adopted for general DXF readback. |
| `src/omnicad/dxf.py` (`2357a21a331e5d4e...`) | `compare`, `duplicates`, `text_collisions` | `RESEARCH_REFERENCE` | N/A | Manifest-bound spec comparison; CAD Copilot already has 3D `geometric_relationships.py` and `cad_parser.py` duplicate detection. |
| `src/omnicad/primitives.py` (`70e76ce5bb7e1e45...`) | `intersect`, `compare` | `RESEARCH_REFERENCE` | N/A | 2D manifest primitive checks; CAD Copilot uses exact 3D segment distance (`segment_closest_distance_3d`). |
| `src/omnicad/draft_audit.py`, `draft_layout.py`, `acceptance.py` | Layout & acceptance rules | `NOT_APPLICABLE` | N/A | Tied to OmniCAD job manifests and OmniGB standards; excluded from M2-04 scope. |
