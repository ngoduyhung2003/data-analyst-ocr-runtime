# CAD-RES-OMNICAD-01 — Candidate 0.1

**PASS_ISOLATED_PILOT**: 20 synthetic DXF tests; not product integration or acceptance. M2 Real Drawing Pilot remains BLOCKED_MISSING_REAL_DRAWING. Existing product HEAD is not modified. No paid cost, Ollama, AutoCAD, COM, installs, or source edits.

## Run in a separate folder (existing ezdxf required)

```
python -B -X dev -m unittest discover -s tests -v
```

Demo: see `examples/demo_bindings.json` and `examples/demo_report.json`. To reproduce:

```
import json
from mechcad.dimension_consistency import audit
with open('examples/demo_bindings.json', encoding='utf-8') as f:
    spec = json.load(f)
report = audit('examples/synthetic_dimension_demo.dxf', **spec)
print(json.dumps(report, indent=2, allow_nan=False))
```

## Contract and limits

Caller supplies reviewed SHA-256, nonempty explicit dimension-handle to feature-handle bindings, expected positive nominal mm, and an explicit numeric comparison epsilon (not a manufacturing tolerance). This is an asserted review, not authenticated approval. Only native model-space WCS XY LINE (linear/aligned full-length) and CIRCLE (radius/diameter) with $INSUNITS=4. No guessing units or annotation association. No general dimension chain, paper-space, block INSERT, tolerance/limit dimensions, projected length of oblique lines, angular or GD&T acceptance. `PASS_NUMERIC_SCOPE` compares design vs independent geometry vs dimension witness; it does NOT verify rendered glyphs, rounding, stale anonymous dimension blocks or actual manufactured dimensions. Literal matching override is UNVERIFIED; simple numeric discrepancy is FAIL. Unsupported styles or cases remain UNVERIFIED. Source hash checked before/after; does not rule out concurrent change-and-restore. Do not run on actively edited files. No source mutation by the module. No source claim from screenshots.

## Reference intake (not executed)

- `dimensions.py`, `units.py`, `dxf.py`: dimension and object verification (M2/M3)
- `draft_audit.py`, `acceptance.py`, `records.py`: chain/acceptance/evidence (M3/M6)
- `draft_layout.py`: layout/collision candidate (M3/M5)
- `backend.py`, `supervisor.py`: AutoCAD/native session (M5, separate approval)

## Technical Lead handoff

Maintain master timeline. Before merge, finish or resume real drawing pilot on approved source, then evaluate necessity using real drawing findings. Review this candidate with full current source in a separate folder. Only copy the new module/tests when scope and Owner-approved merge are established. Keep upstream MIT notice and provenance if reusing code. Run targeted tests and full regression once after merge. Do not change DXF, requirements, gateway, Windows settings or install packages automatically. No push without explicit approval. No AI inference necessary for these deterministic checks. Keep omitted formats/features UNVERIFIED; do not call this drawing acceptance. No reliance on OmniGB for ISO/ASME/TCVN.
