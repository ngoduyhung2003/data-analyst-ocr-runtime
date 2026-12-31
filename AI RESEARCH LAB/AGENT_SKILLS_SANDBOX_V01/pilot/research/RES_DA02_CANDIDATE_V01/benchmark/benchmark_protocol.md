# Benchmark Protocol (`RES-DA02` — Baseline vs Agent Skill)

1. **Arms:**
   - **Arm A (Baseline):** `baseline_prompt.md` + `fixtures/synthetic_cases.json` (no Skill loaded).
   - **Arm B (Skill):** `candidate/SKILL.md` + `candidate/references/evidence-schema.md` + `fixtures/synthetic_cases.json`.
   - **Deterministic Reference:** `validator/deterministic_baseline.py` (non-AI algorithmic baseline).
2. **Controls:**
   - Same model: **Gemini 4 Hydrogen (Low)**.
   - Same input data: `fixtures/synthetic_cases.json` (answer key `expected_outputs.json` strictly withheld).
   - Separate conversations for Arm A and Arm B; identical case order (`SYN-01..SYN-12`).
   - Same sandbox limits: no network, no SSI, no Sheets, no Apps Script.
3. **Evaluation & Metrics:**
   - Validate both outputs with `validator/validate_evidence_review.py`.
   - Record: Precision/Recall on `critical_flags`, `0` false `PASS_SANDBOX`/`PASS_PRODUCTION`, `0` fabricated `evidence_refs`, manual prompt count, wall-clock time, and observed quota/usage.
4. **Hard Stop:** Do not run AI benchmark until Owner grants explicit runtime approval.
