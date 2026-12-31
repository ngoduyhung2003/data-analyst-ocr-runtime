# BLOCKER REPORT — B TIER 1 FINANCIAL EXTRACTION R01

- **Project:** DATA ANALYST — Master Timeline V2.0, Giai đoạn 3 (Luồng B / EXTRACTION)
- **Date:** 2026-12-19
- **Overall Acceptance Verdict:** **`BLOCKED`** *(stopped strictly per Section A after exhausting the 3-PDF new-candidate budget with 0 suitable machine-readable `TEXT_CLEAN` non-financial 2026 BCTC PDFs; no parser built on synthetic assumptions; no classifier modification; no infinite retries)*
- **R02 Baseline Integrity:** `DATA_ANALYST_B_TEXT_LAYER_PREFLIGHT_R02_CANDIDATE.zip` SHA-256 `d5f44e6a99e5ec73dd098ef4acf8a868f7264d396b8f7fe29900821c462898be` verified intact; R02 source untouched (`21/21` manifest match).

---

## 1. Acceptance Breakdown (Required Four Dimensions)

| Dimension | Status | Evidence Summary |
|---|---|---|
| **`REAL_DOCUMENT_PREFLIGHT`** | **`PASS_ISOLATED` (Preflight Execution) / `BLOCKED` (Tier-1 Input Suitability)** | Unmodified Preflight R02 executed cleanly via isolated subprocess (`pypdf==7.4.2`, `-I`, neutral `cwd`) on 3 new official 2026 non-financial BCTC PDFs (plus prior CEO PDF = 4 real PDFs total). Result: **0/3 new candidates** (`0/4` total) have a clean machine-readable text layer (`2/3` are `IMAGE_SCAN`, `1/3` is `MIXED` with severely corrupted scanner-OCR text). |
| **`FINANCIAL_EXTRACTION`** | **`NOT_STARTED` (`BLOCKED`)** | Stopped strictly per Section A ("Nếu không có tài liệu phù hợp, báo BLOCKED và dừng trước khi xây parser dựa trên giả định"). Zero parser code written on assumptions; zero financial numbers fabricated or written. |
| **`EVIDENCE_VALIDATION`** | **`NOT_STARTED` (`BLOCKED`)** | Blocked by absence of a verified text-layer real BCTC input. No `SUPPORTED` financial facts claimed; no `DOCUMENT_ACCESS` or `FINANCIAL_VERIFICATION` advancement. |
| **`GENERALIZATION_LIMITATIONS`** | **DOCUMENTED WITH REAL EVIDENCE** | See Section 3 below: (a) overwhelming dominance of wet-signed/scanned PDFs in 2026 Vietnamese non-financial IR disclosures; (b) critical Preflight R02 edge case discovered on HPG's embedded dirty English-only OCR layer. |

---

## 2. Candidate Acquisition & Unmodified Preflight R02 Results (Strict Budget: 3/3 Used)

No local text-layer BCTC PDF existed in the DATA ANALYST workspace (only the prior CEO PDF, already proven `IMAGE_SCAN 30/30`). Three official 2026 non-financial consolidated BCTC PDFs were acquired directly from official corporate IR domains (full URLs, IR pages, timestamps, and hashes in `provenance.json`):

| # | Issuer / Period / Scope | Official IR PDF URL | Size (B) | SHA-256 | Preflight R02 Output (Unmodified) | Tier-1 Suitability |
|---|---|---|---|---|---|---|
| 0 *(Prior)* | **CEO** — Q3 2026 Separate | Work B3 / Supervisor | `7.868.701` | `d1ad7df8...c6a601` | `IMAGE_SCAN` (`30/30` pages, `0` chars, `0` errors) | **UNSUITABLE** (100% scan) |
| **1/3** | **HPG** (Tập đoàn Hòa Phát) — Q3 2026 Consolidated | `https://file.hoaphat.com.vn/hoaphat-com-vn/2026/11/bao-cao-tai-chinh-hop-nhat-quy-iii-2026.pdf` | `7.200.670` | `22a4061c...bbf5ec9` | `MIXED` (`36/36` pages, `1` img/page, `vn_diacritics=0`, `garbled_ratio=0.0`, `7.38s`) | **UNSUITABLE** — raw text audit proves **broken scanner OCR layer** over scanned pages (corrupted numbers `6.409.372.800.r8s`, corrupted dates `0U0u2026`, corrupted VAS codes `ll0`, `4oo`, corrupted headings `rAI sAN`, `BAo cAo xrr QUA KINH DoANH`, `<o<:lo> -rI.i O`) |
| **2/3** | **FPT** (CTCP FPT) — Q3 2026 Consolidated | `https://fpt.com/api/media/20261028_FPT_BCTC_hop_nhat_Quy_3_nam_2026_5cc2369cdd.pdf` | `3.210.883` | `e32a7edb...3b1c9e14` | `IMAGE_SCAN` (`54/54` pages, `0` chars, `0` errors, `1.05s`) | **UNSUITABLE** (100% scan) |
| **3/3** | **KDC** (Tập đoàn KIDO) — Q3 2026 Consolidated | `https://www.kdc.vn/files/documents/BCTC%20Hop%20Nhat%2030.09.2026_VN.pdf` | `11.972.797` | `40013ea1...05697352` | `IMAGE_SCAN` (`57/57` pages, `0` chars, `0` errors, `1.16s`) | **UNSUITABLE** (100% scan — Google Search indexed KDC via server-side OCR, not a PDF text layer) |

Additionally, read-only HTTP `HEAD` size inspection across 10+ other official Vietnamese non-financial corporate IR sites (`PNJ` 9.0 MB, `DHG` 17.7 MB, `BMP` 8.5 MB, `KDH` 9.8 MB, `MSN` 47.2 MB, `DIC` 12.5–22.1 MB, `VRE` 9.6 MB, `DGC` 10.8 MB, `GMD` 8.2 MB, `NLG` 8.5 MB, `PDR` 26.7 MB, `VPID/IDV` 11.5 MB, `ILA` 6.5 MB, `FPT EN` 3.2–8.9 MB) showed the same pattern of multi-megabyte scanned filings across 2026 Vietnamese non-financial BCTC disclosures.

---

## 3. Generalization Limitations & Key Technical Findings

1. **Market Coverage Constraint for Tier 1 on Vietnamese Non-Financial BCTC (2026):**
   - Under Vietnamese Circular 200/2014 & Circular 99/2025 corporate disclosure practice, the majority of non-financial issuers print, wet-sign/wet-stamp, and scan BCTC filings to PDF. Consequently, Tier 1 (text-layer deterministic extraction) cannot substitute for Tier 2 (OCR) across the broad HOSE/HNX/UPCoM non-financial market without a curated/verified text-layer corpus.
2. **Critical Preflight R02 Finding on Embedded Dirty Scanner OCR (HPG Candidate #1):**
   - HPG's Q3 2026 PDF contains a full-page scan image **plus** a low-quality English/ASCII scanner OCR text layer (`6.409.372.800.r8s`, `Tii srin ngin hgn`, `voN cu0 sO HoU (4oo = 410)`).
   - Because that broken OCR uses printable ASCII/Latin-1 characters (zero `U+FFFD`, zero PUA, zero `(cid:NNN)`), unmodified Preflight R02 calculated `garbled_ratio=0.0` and classified all 36 pages as `MIXED` (rather than `TEXT_GARBLED`).
   - Positively, R02 **did NOT** classify HPG as `TEXT_CLEAN` (because `image_xobject_count == 1`), proving our conservative `TEXT_CLEAN`-only Tier-1 admission boundary prevented silent corruption of financial figures (`6.409.372.800.r8s`).
   - However, before any future Tier-1 system ever considers `MIXED` pages, a dedicated OCR-noise detector (checking mixed digit-letter numeric corruption such as `[0-9]\.[0-9]*[a-zA-Z]`, abnormal casing inside Vietnamese words, and `vietnamese_diacritic_chars == 0` on Vietnamese filings) is required.
3. **Search Engine Indexing Trap:**
   - Google Search returning exact financial figures from a `.pdf` URL (observed for `kdc.vn`) does **not** prove the PDF has a text layer — Google performs server-side OCR during search indexing. Only running Preflight R02 on the raw PDF bytes establishes true text-layer availability.

---

## 4. Recommended Single Next Decision for Master Supervisor

Choose one path before authorizing further Tier 1 parser coding:
- **Option A (Recommended for Tier 1 R01):** Supervisor/Work B3 supplies **one pre-verified digital-native `TEXT_CLEAN` non-financial BCTC PDF** (e.g., from HNX/HOSE acquired corpus via Work B3 or a known digital-native non-financial issuer, including 2025/2026 audited/quarterly digital exports) so Tier 1 Extraction R01 can be built and audited against real clean ground truth without burning blind discovery budget; **OR**
- **Option B (Strategic Architecture):** Prioritize unblocking **Tier 2 OCR** (resolving OCR R04 dependency/image blockers) in parallel, given empirical evidence that 4/4 tested 2026 non-financial Vietnamese BCTC PDFs (`CEO`, `HPG`, `FPT`, `KDC`) require OCR rather than pure Tier-1 text-layer extraction.
