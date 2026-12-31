# DATA ANALYST — PDF Text-Layer Preflight Core (`B TEXT_LAYER_PREFLIGHT_R01`)

- **Project:** DATA ANALYST — Master Timeline V2.0, Giai đoạn 3 (Luồng B / EXTRACTION)
- **Candidate Status:** **`PASS_ISOLATED`** *(deterministic synthetic fixtures only; NOT tested on real BCTC PDFs; NOT `PASS_SANDBOX` or `PASS_PRODUCTION_RUN`)*
- **Date:** 2026-12-19
- **Runtime Budget / Cost:** 0 USD, offline tests, zero paid APIs, zero OCR/LLM calls, zero production changes.

---

## 1. Purpose & Scope Boundaries

Standalone, deterministic, read-only PDF text-layer preflight core reusable inside existing Luồng B:
- Pre-parse streaming SHA-256, size bound (`<= 45 MB`), `%PDF-` magic, header version, `startxref`, and `%%EOF` validation.
- Page count (`<= 300`), encryption detection (fail-closed `REJECTED`), and tightened `pypdf 7.4.2` `Configuration` decompression/work limits (`10 MB` cap per stream, `embedded_files=0`, `xfa=0`).
- Per-page verbatim `raw_text` extraction with preserved `page_index` (0-based), `page_number` (1-based), `page_rect_pt`, `rotation`, and character/span `(x, y)` coordinates + `tm`/`cm` matrices.
- Cycle-safe `/Resources -> /XObject` `/Subtype /Image` counting with **zero pixel decoding** and **zero Pillow/OCR/OpenCV/Poppler/Ghostscript/JVM**.
- Conservative classification into `TEXT_CLEAN`, `TEXT_GARBLED`, `IMAGE_SCAN`, `MIXED`, or `NEEDS_REVIEW`.
- Hard invariants: `verification_status == "NOT_PERFORMED"`, never writes financial data, never guesses missing/garbled text, never calls OCR or LLM APIs.

---

## 2. Package Layout

```
text_layer_preflight_r01/
├── README.md
├── CAPABILITY_INVENTORY.md
├── SECURITY_AUDIT_REPORT.md
├── INTEGRATION_INTERFACE.md
├── requirements.lock                        # Hash-pinned pypdf==7.4.2 only
├── SHA256SUMS.txt                           # SHA-256 manifest of all deliverable files
├── src/
│   └── pdf_text_layer_preflight/
│       ├── __init__.py
│       ├── config.py                        # PreflightLimits dataclass
│       ├── models.py                        # Classification enum & report schema
│       ├── structure.py                     # Pre-parse SHA-256, magic, size, EOF checks
│       ├── classifier.py                    # Deterministic Unicode quality & classification
│       ├── extractor.py                     # pypdf 7.4.2 engine + Configuration guards
│       └── runner.py                        # Subprocess-isolated CLI & API wrapper
├── tests/
│   ├── fixture_builder.py                   # Pure-stdlib synthetic PDF 1.4 fixture builder
│   ├── test_preflight_core.py               # 21 isolated unit & security tests
│   └── run_benchmark_and_audit.py           # Reproducible test + runtime/RAM benchmark
└── evidence/
    ├── test_run_raw.log                     # Raw unittest execution output (21/21 OK)
    ├── test_and_benchmark_results.json      # Structured test results + latency/RAM metrics
    ├── dependency_security_audit.json       # Live PyPI + OSV CVE audit capture (2026-12-19)
    ├── pip_audit_raw.log                    # pip-audit 2.10.1 CLI output (exit code 0)
    └── pip_audit_raw.json                   # pip-audit 2.10.1 JSON report (0 vulns)
```

---

## 3. Reproducible Isolated Setup & Verification (Windows PowerShell / Linux)

```powershell
# 1. Create clean isolated virtual environment (Python >= 3.11)
python -m venv .venv_preflight_r01

# 2. Install hash-pinned runtime dependency (only pypdf==7.4.2, zero extras)
.\.venv_preflight_r01\Scripts\python.exe -m pip install --require-hashes --only-binary=:all: --no-deps -r requirements.lock
.\.venv_preflight_r01\Scripts\python.exe -m pip check

# 3. Run all 21 isolated automated tests + runtime/RAM telemetry benchmark
.\.venv_preflight_r01\Scripts\python.exe tests\run_benchmark_and_audit.py

# 4. Run CLI directly on a local PDF
$env:PYTHONPATH = "src"
.\.venv_preflight_r01\Scripts\python.exe -m pdf_text_layer_preflight.runner path\to\sample.pdf
```

---

## 4. Observed Isolated Test & Telemetry Summary

Environment: `Python 3.15.2`, `Windows-11-10.0.22000-SP0 (AMD64)`, `pypdf==7.4.2`.

- **Automated Tests:** **`21 / 21 PASS`** (`0` failures, `0` errors, `1.328s` total) covering all 8 required categories:
  1. Valid text-layer PDF (`TEXT_CLEAN`, exact SHA-256 & `(x, y)` spans)
  2. Vietnamese Unicode PDF via `/ToUnicode` CMap (`TEXT_CLEAN`, verbatim diacritics, `garbled_ratio=0.0`)
  3. Scanned image-only PDF (`IMAGE_SCAN`, `image_xobject_count=1`, zero pixel decode)
  4. Mixed single-page and multi-page text/image PDFs (`MIXED`)
  5. Truncated (`PDF_EOF_MARKER_MISSING`), corrupted (`MALFORMED_OR_CORRUPT_PDF`), non-PDF, and empty files (`REJECTED` / `NEEDS_REVIEW`)
  6. Encrypted PDF (`REJECTED` / `ENCRYPTED_PDF`, zero `cryptography` dependency)
  7. Resource limit guards: file size cap, page count cap, 16 MB `FlateDecode` decompression bomb (`DECOMPRESSION_OR_PARSER_LIMIT_EXCEEDED`), per-page char cap, cyclic Form XObject guard, and isolated subprocess secret scrubbing
  8. Unreliable text layers: PUA + `U+FFFD` + `(cid:NNN)` (`TEXT_GARBLED`), UTF-8 Vietnamese mojibake (`TEXT_GARBLED`), symbol soup (`TEXT_GARBLED`), borderline garbled ratio (`NEEDS_REVIEW`), clean+garbled multi-page (`NEEDS_REVIEW`), empty page (`NEEDS_REVIEW`)
- **Runtime & Memory Metrics (measured on synthetic fixtures):**
  - 1-page Vietnamese Unicode (in-process): `8.97 ms`, peak `tracemalloc` `197.16 KiB`
  - 1-page Vietnamese Unicode (cold isolated subprocess): `373.92 ms` wall (`13.58 ms` child internal), peak OS RSS **`30.84 MiB`**
  - 16 MB `FlateDecode` decompression bomb (16 KiB compressed): rejected in `13.42 ms`, peak `tracemalloc` **`1.66 MiB`**
  - 50-page synthetic text PDF (1,250 lines): `569.86 ms`, peak `tracemalloc` **`2.02 MiB`**
- **Dependency Audit:** `pip-audit 2.10.1` exit `0` (`0` vulnerabilities on `pypdf==7.4.2`).

---

## 5. Explicit Non-Claims & Limitations

1. **No Real BCTC Claim:** All tests ran exclusively on synthetic PDF 1.4 fixtures. Real Vietnamese financial statements (legacy TCVN3/VNI fonts, rotated multi-column scans, large multi-hundred-page filings, broken corporate PDF generators) have **not** been tested here and require a separate approved real-document sandbox gate.
2. **No Financial Extraction or Verification:** This module extracts text-layer evidence and page classification only. It does **not** parse accounting line items, does **not** compute ratios/valuations, and **never** outputs `VERIFIED`.
3. **No Production / Worker Changes:** Existing baselines (`B/runtime_baseline`, `B/python_preflight`, `B/image_preflight`, `B/m4_*`, `G2_B1_R02_WORK`) were verified intact and left completely untouched.
