#!/bin/bash
set -euo pipefail
PYTHONPATH=r15_work/candidate python r15_work/candidate/grid_table.py \
 --pdf r12_work/inputs/KDC_Q3_2026.pdf \
 --sha256 40013ea1bf1e990e144a5e9e6a404197d792c810af5c13f1e5c14c4c05697352 \
 --run r12_work/kdc_run --td r11_work/tessdata --out r15_work/kdc_reproduction \
 --period 2026-09-30 --scope CONSOLIDATED --region r15_work/r13/evidence \
 --cached r15_work/kdc_final --flow-start 2026-01-01 --issuer KDC \
 --source-url 'https://www.kdc.vn/files/documents/BCTC%20Hop%20Nhat%2030.09.2026_VN.pdf' --max-calls 0
