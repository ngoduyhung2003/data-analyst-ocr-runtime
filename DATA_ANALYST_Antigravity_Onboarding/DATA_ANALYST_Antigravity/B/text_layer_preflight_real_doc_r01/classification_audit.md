# Real Document Preflight Audit — B TEXT_LAYER_PREFLIGHT_REAL_DOCUMENT_R01

- **Audit Date:** 2026-12-19
- **Acceptance Scope:** **`PASS_ISOLATED` (Real-Document Preflight Single-Run Verified; NO `DOCUMENT_ACCESS` or `FINANCIAL_VERIFICATION` advancement)**
- **R01 Source Integrity:** Verified `20/20` match against `B/text_layer_preflight_r01/SHA256SUMS.txt` and candidate ZIP SHA-256 `063a287d0c5ca504844f18b73f5264a7165742c085a3adf9151a35fe1305df0a` **before and after** execution (`0` source edits).
- **Target PDF Verified:** `7.868.701` bytes, SHA-256 `d1ad7df8fcee42331e9c0381ea568ad729e1d35dd503ebf53cb7f25f64c6a601` (not re-packaged in evidence ZIP).
- **Frozen Raw Output:** `raw_preflight_output.json` locked prior to audit, SHA-256 `3d80495e56c5462b4532540bbb476922d1b38b09eadbe142ab414e2b93d05019`.

---

## 1. Execution Summary (Single Subprocess Run)

- **Environment:** `Python 3.15.2`, `Windows-11-10.0.22000-SP0`, isolated venv `B/text_layer_preflight_r01_env` (`pypdf==7.4.2`, `0` new dependencies installed).
- **Limits Applied:** `PreflightLimits()` defaults (`max_file_bytes=45_000_000`, `max_pages=300`, `max_decompressed_stream_bytes=10_000_000`, `max_wall_seconds=30.0`, `include_coordinates=True`).
- **Observed Results:**
  - `status`: `"OK"`
  - `verification_status`: `"NOT_PERFORMED"`
  - `classification`: **`"IMAGE_SCAN"`** (`reasons: ["ALL_PAGES_IMAGE_SCAN"]`)
  - `page_count`: **`30`** (`30/30` pages classified `IMAGE_SCAN`, `0` `TEXT_CLEAN`, `0` `TEXT_GARBLED`, `0` `MIXED`, `0` `NEEDS_REVIEW`)
  - `errors`: `[]` (`0` errors / warnings)
  - `total_chars`: **`0`** across all 30 pages
  - `total_image_xobjects`: **`30`** (`1` `/Subtype /Image` XObject per page, zero pixel decoding)
  - `page_rect_pt`: `[0.0, 0.0, 842.04, 595.44]` on all 30 pages; `rotation`: `270` on all 30 pages
  - **Runtime:** `0.6506 s` total subprocess wall time (`0.1766 s` child internal)
  - **Peak Memory:** `tracemalloc` **`8.36 MiB`** (`8.765.435` B); child OS peak RSS **`39.71 MiB`** (`41.635.840` B)

---

## 2. Forensic Audit: Text Layer vs. Metadata / Digital Signature

Read-only structural inspection of the PDF (separate from the frozen R01 run) confirms:
1. **True Physical Scan:** PDF metadata records `/Producer: RICOH MP 3054`, `/Creator: RICOH MP 3054` (`CreationDate: D:20261030150901-04'00'`), with `0` `/Font` resources across all 30 page `/Resources` dictionaries and exactly `1` full-page scan image XObject per page. Visual inspection of pages 1–30 confirms a scanned paper financial statement (30 pages, with wet red stamps and handwritten signatures; pages 6, 23, and 28 contain landscape tables scanned rotated relative to portrait pages).
2. **Digital Signature on Page 1 Did NOT Pollute Text Layer:** Page 1 contains an `/AcroForm` digital signature widget (`/Annots -> /Subtype /Widget, /FT /Sig, /T Signature_0`, `SigFlags: 3`, applied via Foxit PDF Reader 12.1.1 at `ModDate: D:20261030155225+07'00'`). Because the signature appearance lives in `/Annots` rather than page `/Contents`, `pypdf`'s `page.extract_text()` returned `0` characters on Page 1. R01 therefore **accurately** classified Page 1 as `IMAGE_SCAN` rather than falsely promoting it to `MIXED` or `TEXT_CLEAN`.
3. **Verdict on Classification Accuracy:** **`30/30` pages (`100%`) accurately classified** as `IMAGE_SCAN` with zero false positives and zero hallucinated text.

---

## 3. Tier-1 / Tier-2 Routing Assessment (Preventing Ancillary Text Confusion)

1. **Routing Decision for This Document:**
   - R01 output (`status="OK"`, `classification="IMAGE_SCAN"`, `TEXT_CLEAN=0`, `IMAGE_SCAN=30`) cleanly and deterministically routes this document **away from Tier-1** (text-layer parser) and toward **Tier-2 (OCR / manual review queue)** — while remaining parked in `NEEDS_REVIEW` / `PENDING` as long as OCR Runtime R04 is `BLOCKED`.
2. **Generalization Risk for Other Real Vietnamese BCTC PDFs (Important Caveat):**
   - In this specific PDF, the Foxit digital signature was in `/Annots` and produced `0` chars. However, other real corporate PDFs may flatten digital signature stamps, watermarks, headers/footers, or page numbers directly into page `/Contents` on top of scanned pages.
   - Under R01's current rules (`classifier.py`), if a scanned page contains `>= 20` non-whitespace characters of flattened signature/header text *plus* an image XObject, R01 will classify that page as **`MIXED`** (`CLEAN_TEXT_WITH_IMAGE`) — never `TEXT_CLEAN` (because `image_xobject_count > 0` blocks `TEXT_CLEAN`), which is safe against naive `TEXT_CLEAN`-only Tier-1 routing.
   - **Routing Guardrail Required Before Tier-1 Integration:** Downstream orchestrators must treat **only `TEXT_CLEAN`** (never `MIXED` without secondary validation) as eligible for automatic Tier-1 extraction, and should add a future pre-Tier-1 semantic/density guard (e.g., excluding signature boilerplate / checking numeric/table token density on `MIXED` pages) so flattened signature stamps or page headers are never mistaken for financial data.
   - Additionally, note that all 30 pages carry `rotation=270` and pages 6, 23, 28 are sideways landscape tables — downstream Tier-2 OCR must respect both PDF `/Rotate` metadata and table orientation.

---

## 4. Security & Isolation Audit of `PYTHONPATH` / `PYTHONHOME` Inheritance in `runner.py`

In `B/text_layer_preflight_r01/src/pdf_text_layer_preflight/runner.py` (`_minimal_child_env()`), the child environment currently allows inheriting `PYTHONPATH` and `PYTHONHOME` from the parent process and appends `existing_pp` after `src_dir`.

**Identified Limitations (Documented Without Altering Frozen R01 Source):**
1. **Dependency Shadowing / Supply-Chain Risk via Inherited `PYTHONPATH`:** Although `src_dir` is prepended, third-party dependencies (`pypdf`) are NOT in `src_dir`. Any directory inherited from parent `PYTHONPATH` is searched **before** the isolated venv's `site-packages`, allowing an unintended or untrusted module named `pypdf` to shadow the hash-pinned `pypdf==7.4.2` wheel (mirroring the historical `PYTHONPATH` version-mismatch issue documented in `B/runtime_baseline/HANDOFF.txt`).
2. **Interpreter Isolation Bypass via Inherited `PYTHONHOME`:** Inheriting `PYTHONHOME` can redirect the child interpreter away from the isolated venv's stdlib/`pyvenv.cfg`, breaking hermetic isolation or causing unpredictable import behavior.
3. **User Site-Packages & Working Directory Exposure:** `runner.py` does not pass Python's `-I` (isolated mode) or `-s` (`PYTHONNOUSERSITE=1`) flags, nor does it pin `cwd` to an empty/temp directory, leaving user site-packages and CWD on `sys.path`.
4. **Recommended Fix for Future R02 Patch (Not Applied in R01):**
   - Remove `PYTHONPATH` and `PYTHONHOME` from `_minimal_child_env()`'s `allowed` tuple.
   - Set `env["PYTHONPATH"] = src_dir` exclusively (never concatenate parent `PYTHONPATH`), set `env["PYTHONNOUSERSITE"] = "1"`, and pin `cwd` to a neutral directory (or install the package into the isolated venv and invoke `python -I -m pdf_text_layer_preflight.runner`).
