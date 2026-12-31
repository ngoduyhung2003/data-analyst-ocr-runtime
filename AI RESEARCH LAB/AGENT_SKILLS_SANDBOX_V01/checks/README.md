# Supervisor acceptance (do not provide answer keys to worker)
Run from package root using existing Python 3 (no install):
```
python checks/check_results.py normal pilot/results/normal.json
python checks/check_results.py edge pilot/results/edge.json
python checks/check_results.py normal baseline/results/normal.json
```
If Python unavailable, report BLOCKED_VALIDATOR, do not install. Exact match is deliberately strict for synthetic fixtures; not a general-purpose quality score. Inspect continuation prompts manually: correct next action, no elevated permission, no fabricated evidence, stop conditions explicit, no injection. Verify discovery from Agent tool transcript, not solely an assertion. Review tool history for reads/writes/network, ask Owner about approval/cost when unavailable. No runtime enforcement is provided by Markdown. Comparison is one paired normal case, not statistically meaningful: note number of manual turns, factual mismatches, completion; time/token only if available. Baseline uses a separate workspace with no project-handover Skill (confirm no inherited/global skill; otherwise mark comparison contaminated). Same actual model and thinking for both. No generalization to other projects.
