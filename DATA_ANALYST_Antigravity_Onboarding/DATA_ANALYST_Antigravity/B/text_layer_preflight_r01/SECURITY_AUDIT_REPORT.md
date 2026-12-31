# Dependency & Runtime Security Audit Report — B TEXT_LAYER_PREFLIGHT_R01

- **Audit Date:** 2026-12-19
- **Role:** Software Engineer & Security Reviewer
- **Scope:** Comparative security evaluation of `pdfminer.six` vs. `pypdf` for deterministic PDF text-layer preflight, plus defense-in-depth hardening and real audit execution (`pip-audit 2.10.1` + live PyPI JSON API + live OSV.dev API + GitHub Security Advisories API).
- **Decision:** **SELECT `pypdf==7.4.2` (base package only, zero extras, hash-pinned). REJECT `pdfminer.six==20260107`.**

---

## 1. Executive Summary & Package Comparison

| Criterion | `pypdf` (**SELECTED**) | `pdfminer.six` (**REJECTED**) |
|---|---|---|
| **Latest PyPI Version (2026-12-19)** | `7.4.2` (uploaded `2026-12-19T09:25:08Z`) | `20260107` (uploaded `2026-01-07T13:29:10Z`) |
| **Wheel Artifact & SHA-256** | `pypdf-7.4.2-py3-none-any.whl`<br>`50c057d2928b337757944aff50d9da4f72666381f9f94f3684f490f1380bd3f7` | `pdfminer_six-20260107-py3-none-any.whl`<br>`366585ba97e80dffa8f00cebe303d2f381884d8637af4ce422f1df3ef38111a9` |
| **License** | `BSD-3-Clause` (permissive; wheel includes `LICENSE`) | `MIT` (permissive) |
| **Python Requirement** | `>=3.10` (verified on Python `3.15.2` Windows x64) | `>=3.10` |
| **Direct Dependencies (Runtime)** | **0** on Python `>=3.11`<br>(`typing_extensions>=4.0` only on Python `3.10`) | **2 mandatory:** `charset-normalizer>=2.0.0`, `cryptography>=36.0.0` |
| **Transitive / Native Dependencies** | **0** (100% pure Python; no `[crypto]`, `[image]`, `[brotli]`, `[fonts]` installed) | `cryptography` pulls Rust-compiled native binaries, OpenSSL/BoringSSL, `cffi`, `pycparser` |
| **OCR / OpenCV / Poppler / Ghostscript / JVM** | **None (0)** | **None (0)** (optional `Pillow` extra only) |
| **`pip-audit 2.10.1` (`requirements.lock`)** | **0 vulnerabilities** (`exit code 0`) | Not installed (rejected pre-selection) |
| **OSV PyPI Ecosystem Query** | **0 vulnerabilities** | `0` *(**FALSE NEGATIVE** — see Section 2!)* |
| **OSV Direct CVE Check (Unpatched in Latest)** | **0 known unpatched CVEs** in `7.4.2` | **3 UNPATCHED 2026 CVEs** through `20260107`:<br>`CVE-2026-148941`, `CVE-2026-148942`, `CVE-2026-152863` |
| **Security Patch Cadence** | Very high (`7.2.0` -> `7.3.1` -> `7.4.0` -> `7.4.1` -> `7.4.2` in Nov–Dec 2026) | Stalled since Jan 7, 2026 (`20260107`) |

---

## 2. Critical Vulnerability Findings (Primary-Source Verified)

Raw JSON evidence captured on 2026-12-19 is stored in `evidence/dependency_security_audit.json`, `evidence/pip_audit_raw.json`, and `evidence/pip_audit_raw.log`.

### 2.1 Why `pdfminer.six==20260107` Is Rejected
1. **Three Unpatched 2026 CVEs Affecting Latest Release (`<= 20260107`):**
   - **`CVE-2026-148941`** — *Path Traversal via Image XObject Name in `ImageWriter`* (`pdfminer.six` through `20260107`).
   - **`CVE-2026-148942`** — *Denial of Service via Self-Referencing Indirect Object* in `resolve1()`/`resolve_all()` (`pdfminer.six` through `20260107`).
   - **`CVE-2026-152863`** — *ReDoS (CPU exhaustion) in `ascii85decode` via Crafted PDF* (`pdfminer.six` through `20260107`).
2. **Automated Scanner Blind Spot Discovered:** Querying `https://api.osv.dev/v1/query` by `{"package": {"name": "pdfminer.six", "ecosystem": "PyPI"}, "version": "20260107"}` currently returns `0` findings because those three 2026 CVEs are present in OSV under `/v1/vulns/CVE-...` without PyPI ecosystem range mapping yet. Relying solely on `pip-audit` without manual CVE review would have produced a **false negative**.
3. **Historical RCE Class:** `CVE-2025-64512` (`GHSA-wf5f-4jwr-ppcp`, fixed `20251107`) and `CVE-2025-70559` (`GHSA-f83h-ghpp-7wcc`, fixed `20251230`) stemmed from `pickle.loads()` in `CMapDB._load_data()`.
4. **Unnecessary Native Attack Surface:** `pdfminer.six` mandates `cryptography>=36.0.0`, pulling native Rust/OpenSSL binaries into a text-layer preflight module whose explicit security design is to reject encrypted PDFs rather than decrypt them.

### 2.2 `pypdf==7.4.2` Security Posture (Why Pure Python ≠ Automatically Safe)
- **No Universal CVE-Free Claim:** Over its history, `pypdf` has recorded **119+ OSV advisories** (primarily **CWE-400** memory/resource exhaustion and **CWE-835** infinite loops when parsing malicious PDFs). Being pure Python eliminates memory-corruption classes (buffer overflows / UAF seen in C/C++ renderers like MuPDF `CVE-2026-3308` or PDFium), **NOT** DoS, decompression bombs, quadratic parsing, or RAM exhaustion.
- **Recent Security Patches Included in `7.4.2`:**
  - `7.2.0` (`2026-11-26`): Fixed `CVE-2026-150310` (`GHSA-q8xc-gmv4-62h9`, `/Indexed` color space lookup table memory exhaustion) and `CVE-2026-150311` (`GHSA-8228-3pmm-p2wh`, embedded file attachment memory exhaustion).
  - `7.3.1` (`2026-12-08`): Early `/ToUnicode` CMap work limit (`#4613`), named destinations limit (`#4612`), outline writer work limit (`#4610`).
  - `7.4.0` (`2026-12-14`): Avoid storing `EncodedStreamObject` data during text extraction (`#4635`), article count limit (`#4634`), lazy image content loading (`#4614`).
  - `7.4.1` (`2026-12-17`): Limit memory for ASCII85 filter (`#4661`), avoid retaining `decoded_self` for image/XMP streams (`#4637`).
  - `7.4.2` (`2026-12-19`): Fix upper limit typo for ASCII85 filter (`#4675`).

---

## 3. Threat Model & Defense-in-Depth Controls Implemented in Preflight Core

| Threat Vector | Concrete Risk | Control Implemented in `pdf_text_layer_preflight` | Verified by Isolated Test |
|---|---|---|---|
| **Oversized File / Disk-to-RAM Exhaustion** | Multi-hundred-MB or GB input exhausting RAM before parsing | `structure.py`: `stat().st_size > max_file_bytes` (default 45 MB) rejects **before** reading or invoking `pypdf` | `test_07a_file_size_limit_exceeded` |
| **Non-PDF / Truncated / Corrupted Input** | Lenient parser silently returning partial text or crashing | `structure.py` checks `%PDF-` magic at offset 0, version header, `startxref`, `%%EOF`; `extractor.py` catches `PyPdfError`, `ValueError`, `EOFError`, `RecursionError` -> `REJECTED` / `NEEDS_REVIEW` | `test_05a`, `test_05b`, `test_05c` |
| **Flate/LZW/ASCII85 Decompression Bomb** | Tiny compressed stream expanding to tens/hundreds of MB (CWE-409/400) | Thread/context-safe `pypdf.apply_configuration(...)` caps `zlib`, `lzw`, `run_length`, `ascii85`, `brotli`, `jbig2`, `maximum_declared_stream_length`, `image_maximum_buffer_size` to `10 MB` (vs 75 MB default) and disables `embedded_files` (`0`) & `xfa` (`0`) | `test_07c_decompression_bomb_blocked` (16 KB -> 16 MB bomb blocked in 13.4 ms, 1.66 MiB peak tracemalloc) |
| **Excessive Pages / Huge Text Streams** | 10,000-page PDF or giant text dump exhausting CPU/RAM | `max_pages=300` enforced before page loop; `max_chars_per_page=200_000`, `max_total_chars=5_000_000`, `max_spans_per_page=50_000` enforced live inside `visitor_text` | `test_07b`, `test_07d` |
| **Infinite Loop / Cyclic XObjects** | Self-referencing Form XObjects or malformed streams hanging worker | Visited `(idnum, generation)` cycle guard + `max_xobject_recursion_depth=10`; `xform_maximum_invocations_per_extraction=2000`; wall-clock deadline checked in `visitor_operand_before` and `visitor_text`; hard `subprocess.run(timeout=...)` kill in `run_preflight_isolated` | `test_12_cyclic_form_xobject_safe`, `test_13_subprocess_isolation_decompression_bomb` |
| **Image Decoder Attack Surface** | Exploiting Pillow/JBIG2/TIFF/JPEG decoders inside scanned PDFs | Zero `Pillow` / `jbig2dec` installed; never calls `page.images` or decodes `/Image` stream bytes — inspects `/Resources -> /XObject` `/Subtype == /Image` dictionary metadata only | `test_03_image_scan_pdf`, `test_04a`, `test_04b` |
| **Encrypted PDFs** | Triggering crypto dependencies or failing ambiguously | `reader.is_encrypted` fails closed (`REJECTED`, `ENCRYPTED_PDF`) without calling `.decrypt()` or installing `cryptography` | `test_06_encrypted_pdf` |
| **Secret Leakage Across Process Boundary** | Untrusted parser reading parent environment tokens | `runner.py` constructs minimal allowlisted child env (`_minimal_child_env()`), stripping `OCR_SANDBOX_SECRET` and all non-allowlisted variables | `test_09_subprocess_isolation_and_json_contract` |
| **Silent Hallucination on Unreliable Text** | Garbled/PUA/mojibake text layer mistakenly passed as clean financial text | Deterministic Unicode metrics (`U+FFFD`, PUA, control chars, `(cid:NNN)`, orphan combining marks, UTF-8 mojibake, low `alnum_ratio`) classify as `TEXT_GARBLED` or `NEEDS_REVIEW`; verbatim `raw_text` preserved; `verification_status` locked to `NOT_PERFORMED` | `test_08a`, `test_08b`, `test_08c`, `test_10`, `test_11` |

---

## 4. Residual Risks & Linux Sandbox Requirements (Not Claimed Solved Here)

1. **OS-Level Memory Ceiling (`RLIMIT_AS` / `cgroup`):** Windows local isolated tests measure `tracemalloc` and `PeakWorkingSetSize` (`30.84 MiB` cold subprocess RSS, `65.39 MiB` test runner peak), which are telemetry observations, **not** hard OS cgroup enforcement. Future Linux sandbox/container deployment should add `RLIMIT_CPU` and `cgroup` memory limits alongside `run_preflight_isolated`.
2. **Real BCTC Legacy Font Encodings (TCVN3 / VNI / Custom Subset CMaps):** Synthetic tests validate UTF-8 Vietnamese Unicode, PUA, `U+FFFD`, `(cid:NNN)`, and UTF-8-as-Latin-1 mojibake. Some legacy Vietnamese corporate PDFs encode Vietnamese using custom ASCII-range fonts (e.g., `.VnTime` / TCVN3 or VNI-Times) whose characters fall in printable Latin-1 without triggering `U+FFFD`/PUA. Detecting TCVN3/VNI accurately requires testing against approved real HNX/HOSE/AAN BCTC PDFs in a subsequent gate — **no claim** of real BCTC readiness is made in R01.
3. **Python 3.10 Compatibility Note:** On Python 3.10, `pypdf==7.4.2` declares `typing_extensions>=4.0; python_version < "3.11"`. If deployed on Python 3.10 instead of Python `>=3.11`, add hash-pinned `typing_extensions` to the target environment's lockfile.
