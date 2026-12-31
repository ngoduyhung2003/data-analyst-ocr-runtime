# AB84D — READ-ONLY ASSESSMENT R01 — METADATA CLASSIFICATION AUDIT

- **TASK_ID:** `AB84D-READONLY-EVIDENCE-INTEGRATION-ASSESSMENT-R01-METADATA-AUDIT`
- **Original Report SHA-256 (unchanged):** `64219b63a64f9d786168a52d7b54595de844f4088e2bb4da2060f8a30bbb0c60`
- **Original Evidence ZIP SHA-256 (unchanged):** `c19a40d721c072fc051b41c46b26dfd238a5fd4ed6fbecd5a79fbda3c1c4f099`
- **Projection rerun:** `false`
- **DTO modified:** `false` (`POST_OUTCOME_UNRESOLVED` / `HOLD_NO_POST` preserved)

## Issue 1 — `comment_id` Classification
- **Before:** `NOT_APPLICABLE`
- **After:** `MISSING_OR_NOT_ESTABLISHED`
- **Finding:** Under `POST_OUTCOME_UNRESOLVED` / `HOLD_NO_POST`, `comment_id = null` means the comment ID is not established/verified — NOT that a comment ID is inapplicable. Absence of visible comments does not prove no historical POST occurred.

## Issue 2 — Missing Source Integrity Classification
- **Before:** `per_source_unchanged = true` (boolean) for `diagnostic_journal_db` and `inspector_pregenerated_json` despite `null` SHA-256.
- **After:** Explicit 3-state enum `per_source_integrity_status`:
  - `UNCHANGED_VERIFIED`: **6** sources
  - `MISSING_NOT_VERIFIABLE`: **2** sources (`diagnostic_journal_db`, `inspector_pregenerated_json`)
  - `CHANGED`: **0** sources
- **Finding:** No hash-based integrity is claimed for missing files.
