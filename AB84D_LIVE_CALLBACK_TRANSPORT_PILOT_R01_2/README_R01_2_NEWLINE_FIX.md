# AB84D Callback Pilot R01.2 — Narrow newline correction

Scope:
- Corrected checksum sidecar serialization to emit one real LF byte (0x0A), not the two literal bytes backslash+n.
- Corrected the matching unit-test assertion so it expects the real LF.
- No OneDrive access, no Worker execution, no AgentAPI, no GitHub, no Runtime R04 changes.
- This is a local offline patch candidate only. It is not integrated into the Windows pilot workspace and does not authorize publishing.

Files:
- run_callback_transport_pilot_r01_1.py
- test_callback_transport_pilot_r01_1.py

Known limitation:
- Two distinct filesystem entries are not crash-atomic. Exception-path cleanup is covered; abrupt power loss may leave a partial pair and must be treated as a blocker without retry.
