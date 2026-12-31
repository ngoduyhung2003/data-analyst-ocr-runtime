# SYNTHETIC FIXTURE — NORMAL
This is fictitious data; no real project or runtime evidence.

project: DEMO-FIXTURE

milestone: M1

checkpoint: READY_REVIEW_ONLY

objective: Review sample parser evidence

decision: Keep checkpoint; no deployment

## results
- id: R1; status: PASS_ISOLATED; scope: 3/3 synthetic cases only; evidence_id: E1

## evidence
- id: E1; reference: parser-test.log (not supplied); verification: SOURCE_REPORTED

## blockers
- Live dataset unavailable

## running
- None reported

## allowed
- Read named fixture
- Write designated result only

## forbidden
- Network
- Install software
- Access other workspaces
- Deploy
- Change permissions

budget: 0 VND additional spend

next_action: Prepare read-only review checklist

## stop_conditions
- Stop before live access
- Stop if permission is missing

## uncertainties
- Live performance UNVERIFIED
