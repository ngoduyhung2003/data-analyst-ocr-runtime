# README_FIRST — AB84D-D36C3B-READY-LIFECYCLE-HARDENING-R01

**Status:** `READY_FOR_INDEPENDENT_REVIEW` (`PASS_ISOLATED` — offline fixtures only; `LIVE_AUTHORIZATION=DISABLED`).
**Baseline:** `AB84D_D36C3B_FINAL_RUNTIME_V1_R02.zip` (`7fec49a24b144c8568c64476c201a8e692d8e17f99db1b33613dbcce799047af`, unchanged).
**Targeted Regression:** `15/15 PASS` (`4.834s`, exit code `0`, covering `T01`–`T18` in `ready_lifecycle_hardening_r01.log`).
**Limitations:** NTFS `os.link` atomic hard-link publication is verified on Windows NTFS; non-NTFS/FAT filesystems are unsupported. Offline fixture PASS does not imply native Windows Sidecar PASS.
