# Proposed Integration Interface — PDF Text-Layer Preflight Core (R01) with Luồng B

- **Status:** `DESIGN_PROPOSAL_ONLY` (no Worker, trigger, Apps Script, spreadsheet, or queue created or modified in R01)
- **Alignment:** Master Timeline V2.0, Giai đoạn 3 (Luồng B — EXTRACTION), deterministic-first two-tier architecture.

---

## 1. Position in Existing Luồng B Flow

```
[B.4 Discovery / HNX Acquisition]  (existing, untouched; Work B3 owns acquisition)
            │
            ▼  (local/staged PDF bytes + source URL + acquisition SHA-256)
┌──────────────────────────────────────────────────────────┐
│  PDF Text-Layer Preflight Core (R01 — THIS CANDIDATE)    │
│  - Pre-parse: SHA-256, size <= 45 MB, %PDF-, %%EOF       │
│  - Parser: pypdf 7.4.2 (0 transitive deps on Py>=3.11)   │
│  - Subprocess-isolated, hard timeout, decompression caps │
│  - Output: per-page classification + raw_text + spans    │
│  - Strict invariant: verification_status = NOT_PERFORMED │
└───────────┬──────────────────┬──────────────────┬────────┘
            │                  │                  │
     TEXT_CLEAN             MIXED          IMAGE_SCAN / TEXT_GARBLED /
            │                  │             NEEDS_REVIEW / REJECTED
            ▼                  ▼                  ▼
  [Future Tier-1]     [Hybrid Routing]    [Quarantine / Future Tier-2]
  Deterministic       Clean pages ->      Keep status NEEDS_REVIEW /
  text/coordinate     Tier-1; scan/mixed  PENDING in Finance_Evidence;
  parser (NOT built   pages -> Tier-2     do NOT auto-escalate to OCR
  in R01)             or NEEDS_REVIEW     while OCR R04 is BLOCKED.
```

---

## 2. Python Library & Subprocess CLI Contract

### 2.1 In-Process Python API
```python
from pdf_text_layer_preflight import PreflightLimits, preflight_pdf

report = preflight_pdf(
    pdf_path="/path/to/staged.pdf",
    limits=PreflightLimits(
        max_file_bytes=45_000_000,
        max_pages=300,
        max_decompressed_stream_bytes=10_000_000,
        max_wall_seconds=30.0,
        include_coordinates=True,
    ),
)
payload: dict = report.to_dict()
```

### 2.2 Isolated Subprocess API (Recommended for Untrusted PDFs)
```python
from pdf_text_layer_preflight import PreflightLimits, run_preflight_isolated

payload: dict = run_preflight_isolated(
    pdf_path="/path/to/staged.pdf",
    limits=PreflightLimits(),
)
```

### 2.3 CLI Invocation
```bash
python -m pdf_text_layer_preflight.runner /path/to/staged.pdf \
    --output /path/to/preflight_report.json
```

---

## 3. Canonical Output Contract (`schema_version = "pdf-text-layer-preflight-v1"`)

| Field | Type | Guarantee / Rule |
|---|---|---|
| `schema_version` | `str` | `"pdf-text-layer-preflight-v1"` |
| `parser` | `{"name": "pypdf", "version": "7.4.2"}` | Exact runtime parser identity |
| `file_info.sha256` | `str \| null` | Streamed SHA-256 hex digest computed pre-parse (`null` if file missing or exceeds `max_file_bytes`) |
| `file_info.size_bytes` | `int` | Exact byte length |
| `file_info.is_encrypted` | `bool \| null` | True triggers fail-closed `REJECTED` (`ENCRYPTED_PDF`) |
| `file_info.page_count` | `int \| null` | Verified `1 <= page_count <= max_pages` before extraction |
| `status` | `"OK" \| "REJECTED" \| "PARTIAL"` | Structural/limit/encryption failures always return `"REJECTED"` |
| `verification_status` | `"NOT_PERFORMED"` | **Hard invariant.** Preflight never sets `VERIFIED` and never writes financial figures |
| `classification` | Enum | `TEXT_CLEAN` \| `TEXT_GARBLED` \| `IMAGE_SCAN` \| `MIXED` \| `NEEDS_REVIEW` |
| `reasons` | `list[str]` | Deterministic machine-readable reason codes |
| `page_summary` | `dict[str, int]` | Counts per classification across all pages |
| `pages[i]` | Object | Preserves `page_index` (0-based), `page_number` (1-based), `classification`, `reasons`, `page_rect_pt`, `rotation`, verbatim `raw_text`, `image_xobject_count`, `inline_image_detected`, `text_quality_metrics`, and `spans` (`text`, `x`, `y`, `tm`, `cm`, `font_name`, `font_size`) |
| `telemetry` | Object | `elapsed_seconds`, `peak_tracemalloc_bytes`, `process_rss_bytes`, `executed_in_subprocess` |
| `errors` | `list[dict]` | Structured parse warnings/errors (never silently swallowed) |

---

## 4. Mapping to Existing Luồng B Contracts (`Finance_Evidence` & `Research_Status`)

Per `G2_B1_R02_WORK/input/DATA_ANALYST_G2_B1_INTEGRATION_DESIGN_R02.md`:

1. **Digest Verification (`document_id` / SHA-256):**
   - Caller compares `report.file_info.sha256` against the SHA-256 recorded during HTTP Range Acquisition (Work B3) before accepting any extracted text layer. Mismatch -> fail closed (`NEEDS_REVIEW`).
2. **Evidence & Status Semantics (NO schema changes to Sheets):**
   - Preflight writes **zero financial columns** (`earnings_vnd`, `weighted_shares`, `eps_calculated`, `eps_reported`, `parent_profit_vnd` remain untouched/blank).
   - `verification_status` remains `PENDING` (or `NEEDS_REVIEW` on rejected/garbled/unreliable documents) — **never** upgraded to `VERIFIED`.
   - Provenance metadata (bounded JSON summary: `schema_version`, `parser`, `sha256`, `classification`, `page_summary`, `reasons`) fits within existing `notes` / `details` provenance envelopes without adding columns or tabs.
3. **Downstream Compatibility with `coordinate_binder.py`:**
   - `pages[i].spans` preserves exact PDF user-space `(x, y)` coordinates, `tm`/`cm` matrices, `font_size`, and `page_rect_pt` (`[0, 0, W, H]`), allowing a future Tier-1 adapter to normalize PDF bottom-left coordinates `(x, y_pdf)` into top-left coordinates `(x, H - y_pdf)` compatible with `coordinate_binder.py` without modifying `coordinate_binder.py`.
4. **Gate Boundary Before Real BCTC Integration:**
   - R01 is **synthetic-fixture verified (`PASS_ISOLATED`) only**. Before integrating into Luồng B sandbox or production:
     1. Run read-only preflight validation on a bounded set of real acquired HNX/HOSE/AAN BCTC PDFs (separately approved task).
     2. Calibrate `garbled_ratio` / legacy Vietnamese font (TCVN3/VNI/subset ToUnicode) edge cases on real filings.
     3. Verify Linux container/sandbox execution (`VmHWM` / `RLIMIT_CPU` / `RLIMIT_AS`) and owner approval.
