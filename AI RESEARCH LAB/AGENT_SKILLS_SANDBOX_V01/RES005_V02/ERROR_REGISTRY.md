# RES-005 — Error Registry

- HND-001: Pilot v0.1 normal `running=[]` instead of `["None reported"]`. Old validator reproduced mismatch. Contract ambiguity is a possible contributor; model causality unverified. FIX-01/02: precise literal mapping. Regression: test_running, test_running_unknown, test_edge_running.
- HND-002: Baseline v0.1 normal continuation omitted milestone and uncertainty. Old validator did not enforce them. FIX-03/04/05: exact template and independent checker against expected fixture facts. Regression: test_each_prompt_line_required (11 deletion cases), test_injection_append, test_empty_evidence_marker.
- v0.2 validator and patch tested in isolated Linux/Python environment. Both historical valid v0.1 prompts are rejected under the new format, as expected; do not retroactively downgrade their v0.1 results.
- Status: candidate fixes implemented; actual Antigravity v0.2 regression PENDING.
