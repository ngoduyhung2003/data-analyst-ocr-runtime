"""R16 End-to-End Deterministic Replay Runner (CEO, KDC, GMD) — 0 new OCR calls, 0 VERIFIED."""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
WS = ROOT.parent.parent
sys.path.insert(0, str(ROOT / "deploy"))

import coordinate_binder as binder
import generalized_table as gt
import merge_extraction as mx
import replay_region

EXTRACTED = WS / "B" / "r16_inputs_extracted"
R15 = EXTRACTED / "r15_candidate" / "r15_work"
R03 = EXTRACTED / "r03_bridge"
R12 = EXTRACTED / "r12_evidence"
EV_OUT = ROOT / "evidence"
EV_OUT.mkdir(parents=True, exist_ok=True)


def sha256_file(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def assert_no_verified(obj) -> None:
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k in ("status", "verification", "verification_status") and v == "VERIFIED":
                raise AssertionError(f"Forbidden VERIFIED value on key {k}")
            assert_no_verified(v)
    elif isinstance(obj, list):
        for item in obj:
            assert_no_verified(item)


def _load_manifest_records(manifest_path: Path, pdf_hash: str, page_count: int, manifest_sha256: str):
    raw_manifest = manifest_path.read_bytes()
    assert hashlib.sha256(raw_manifest).hexdigest() == manifest_sha256, "OCR_MANIFEST_HASH_MISMATCH"
    manifest = json.loads(raw_manifest.decode("utf-8"))
    assert manifest["pdf_sha256"] == pdf_hash, "OCR_PDF_HASH_MISMATCH"
    records = []
    seen = set()
    for entry in manifest["pages"]:
        page = entry["page"]
        assert type(page) is int and 1 <= page <= page_count and page not in seen
        seen.add(page)
        tsv_path = manifest_path.parent / entry["tsv_file"]
        assert tsv_path.resolve().parent == manifest_path.parent.resolve()
        raw = tsv_path.read_bytes()
        assert hashlib.sha256(raw).hexdigest() == entry["tsv_sha256"]
        size = entry["render_dimensions"]
        records.append({
            "page": page,
            "words": binder.load(tsv_path),
            "rotation": 0,
            "page_size": size,
            "source_document_sha256": pdf_hash,
        })
    return sorted(records, key=lambda r: r["page"]), manifest["pages"]


def run_ceo() -> dict:
    sys.path.insert(0, str(R03 / "src"))
    import region_replay
    from deploy import cash_flow_source_conflict as cfo
    from deploy import coordinate_binder as r08_binder
    from real_doc_sandbox_adapter import parse_tsv_words

    sha = "d1ad7df8fcee42331e9c0381ea568ad729e1d35dd503ebf53cb7f25f64c6a601"
    # Load via R03 exact parser for R03 pinned region_replay SHA-256 attestation
    manifest_path = R03 / "evidence" / "ceo_ocr" / "manifest.json"
    raw_manifest = manifest_path.read_bytes()
    assert hashlib.sha256(raw_manifest).hexdigest() == "018c3b037ffe37e722466cdd0332f7dd8a9cc7ffb0d6bb572d47c6f0cae16495"
    manifest = json.loads(raw_manifest.decode("utf-8"))
    records_r03 = []
    for entry in manifest["pages"]:
        tsv_path = manifest_path.parent / entry["tsv_file"]
        raw = tsv_path.read_bytes()
        assert hashlib.sha256(raw).hexdigest() == entry["tsv_sha256"]
        records_r03.append({
            "page": entry["page"],
            "words": parse_tsv_words(raw.decode("utf-8")),
            "rotation": 0,
            "page_size": entry["render_dimensions"],
            "source_document_sha256": sha,
        })
    records_r03.sort(key=lambda r: r["page"])
    ev = manifest["pages"]

    # Step A: Verify R03 pinned region_replay untouched (R08 binder_sha256 pinned in region_ocr_input.zip)
    doc_r08 = r08_binder.bind_document(records_r03, document_sha256=sha)
    doc_r08_rec, receipt = region_replay.replay(
        R03 / "evidence" / "region_ocr_input.zip",
        "1cd170acb9779e8c1d734599b0768b92814ab6e6640341fb394af2c15e36be9a",
        sha,
        records_r03,
        ev,
        doc_r08,
    )
    # Step B: Run R16 coordinate_binder directly on raw CEO records (4/6 before region overlay)
    # AND on the exact same recovered CEO token records (5/6 after region overlay)!
    records_r16, _ = _load_manifest_records(
        manifest_path, sha, 30, "018c3b037ffe37e722466cdd0332f7dd8a9cc7ffb0d6bb572d47c6f0cae16495"
    )
    doc_r16_raw = binder.bind_document(records_r16, document_sha256=sha)
    # Apply the verified replacement tokens from R03 receipt onto R16 records to verify R16 binder parity
    import copy
    records_r16_rec = copy.deepcopy(records_r16)
    by_p = {p["page"]: p for p in records_r16_rec}
    for target in receipt["receipt"]["targets"]:
        if target["status"] != "RECOVERED_PENDING":
            continue
        orig_tok = target["original_token"]
        repl_tok = dict(target["replacement_token"])
        pg = by_p[target["page"]]
        pg["words"] = [repl_tok if w["id"] == orig_tok["id"] else w for w in pg["words"]]
    doc = binder.bind_document(records_r16_rec, document_sha256=sha)
    doc["six_indicators"] = cfo.attach_diagnostic(doc["six_indicators"], cfo.audit(doc, records_r16_rec, sha))

    expected = json.loads((R03 / "evidence" / "CEO_R03_REGRESSION.json").read_text(encoding="utf-8"))["binder_document"]["six_indicators"]
    fields = ("status", "normalized_value_vnd", "raw_value", "period_date", "period_start", "scope", "row_code", "page", "reasons")
    for k, v in doc["six_indicators"].items():
        got = {f: v.get(f) for f in fields}
        exp = {f: expected[k].get(f) for f in fields}
        assert got == exp, f"CEO R16 mismatch on {k}: got={got} exp={exp}"

    # Verify fail-closed merge seam leaves CEO unchanged (no INDICATOR_NOT_FOUND)
    placeholder = dict(pdf_sha256=sha, verification="NOT_PERFORMED", six_indicators={k: dict(status="NEEDS_REVIEW") for k in gt.SPECS})
    merged = mx.merge(doc, placeholder, sha=sha, issuer="CEO", url=None, scope="SEPARATE", period="2026-09-30", flow_start="2026-01-01")
    assert merged["six_indicators"] == doc["six_indicators"]
    assert_no_verified(merged)
    gt.dump(EV_OUT / "ceo_r16_raw_bound.json", doc_r16_raw)
    gt.dump(EV_OUT / "ceo_r16_bound.json", doc)
    gt.dump(EV_OUT / "ceo_r16_merged.json", merged["six_indicators"])
    return merged["six_indicators"]


def run_kdc() -> dict:
    sha = "40013ea1bf1e990e144a5e9e6a404197d792c810af5c13f1e5c14c4c05697352"
    url = "https://www.kdc.vn/wp-content/uploads/2026/10/BCTC-Hop-nhat-Quy-3-2026.pdf"
    # Match exact source_url pinned in R15 kdc_checked/result.json
    r15_kdc = json.loads((R15 / "kdc_checked" / "result.json").read_text(encoding="utf-8"))
    url = r15_kdc["six_indicators"]["TOTAL_EQUITY"]["source_url"]

    kdc_run = R12 / "r12_work" / "kdc_run"
    r13_ev = R15 / "r13" / "evidence"
    r15_cached = R15 / "kdc_checked"
    pdf_path = R12 / "r12_work" / "inputs" / "KDC_Q3_2026.pdf"
    assert sha256_file(pdf_path) == sha

    pages_raw = gt.load_pages(kdc_run, sha)
    receipt = json.loads((r13_ev / "receipt.json").read_text(encoding="utf-8"))
    pages = replay_region.overlay(pages_raw, receipt, r13_ev, sha)

    # 1) Primary binder R16 on KDC
    doc = binder.bind_document(pages, document_sha256=sha)
    # 2) Generalized geometric table extraction (PURE-TSV bordered clustering + pinned cached header crops, 0 new OCR!)
    kdc_cache_out = EV_OUT / "kdc_r16_replay_cells"
    if kdc_cache_out.exists():
        import shutil
        shutil.rmtree(kdc_cache_out)
    kdc_cache_out.mkdir(parents=True)

    o = gt.OCR(kdc_cache_out, None, 0, prior=r15_cached)
    fallback = gt.evaluate(pages, None, "2026-09-30", "CONSOLIDATED", o, "2026-01-01")
    for f in fallback["six_indicators"].values():
        f.update(issuer="KDC", source_url=url, source_sha256=sha)
    fallback.update(
        pdf_sha256=sha,
        verification="NOT_PERFORMED",
        runtime_scope="LOCAL_OFFLINE_PURE_TSV_REPLAY",
        new_ocr_calls=o.new_calls,
        replayed_region_calls=len(o.receipts) - o.new_calls,
    )
    gt.dump(kdc_cache_out / "ocr_receipts.json", o.receipts)
    gt.dump(EV_OUT / "kdc_r16_primary_binder.json", doc)
    gt.dump(EV_OUT / "kdc_r16_generalized_fallback.json", fallback)

    merged = mx.merge(doc, fallback, sha=sha, issuer="KDC", url=url, scope="CONSOLIDATED", period="2026-09-30", flow_start="2026-01-01")
    assert_no_verified(merged)
    gt.dump(EV_OUT / "kdc_r16_merged.json", merged["six_indicators"])
    gt.dump(EV_OUT / "kdc_r16_merge_decisions.json", merged["generalized_fallback_decisions"])
    return merged["six_indicators"], fallback["scans"], o.new_calls, len(o.receipts)


def run_gmd() -> dict:
    sha = "f8961bd4d8fcee2256af4c51e798ef389cee1dc033b408d53e4c552b4efae3ac"
    url = "https://www.gemadept.com.vn/wp-content/uploads/2026/10/20261030-GMD-Bao-cao-tai-chinh-me-Q3.2026.pdf"
    root = R12 / "r11_work" / "candidate" / "evidence" / "run"
    pdf_path = R12 / "r11_work" / "inputs" / "GMD_Q3_2026_SEPARATE.pdf"
    assert sha256_file(pdf_path) == sha

    pages = []
    for p in sorted(root.glob("page_*_meta.json")):
        m = json.loads(p.read_text(encoding="utf-8"))
        t = root / p.name.replace("_meta.json", "_raw.tsv")
        assert sha256_file(t) == m["tsv_sha256"] and m["binder_coordinate_rotation_deg"] == 0
        pages.append(dict(page=m["page"], words=binder.load(t), page_size=m["render_dimensions"], rotation=0, source_document_sha256=sha))

    # 1) Primary binder R16 on GMD (with QUOTE_NONE + right-aligned cluster valley + outer border exclusion)
    doc = binder.bind_document(pages, document_sha256=sha)

    # 2) Generalized geometric table extraction diagnostic on GMD (proves borderless geometry detection!)
    gmd_cache_out = EV_OUT / "gmd_r16_replay_cells"
    if gmd_cache_out.exists():
        import shutil
        shutil.rmtree(gmd_cache_out)
    gmd_cache_out.mkdir(parents=True)

    o = gt.OCR(gmd_cache_out, None, 0, prior=None)
    fallback = gt.evaluate(pages, None, "2026-09-30", "SEPARATE", o, "2026-01-01")
    for f in fallback["six_indicators"].values():
        f.update(issuer="GMD", source_url=url, source_sha256=sha)
    fallback.update(
        pdf_sha256=sha,
        verification="NOT_PERFORMED",
        runtime_scope="LOCAL_OFFLINE_PURE_TSV_REPLAY",
        new_ocr_calls=o.new_calls,
        replayed_region_calls=len(o.receipts) - o.new_calls,
    )
    gt.dump(gmd_cache_out / "ocr_receipts.json", o.receipts)
    gt.dump(EV_OUT / "gmd_r16_primary_binder.json", doc)
    gt.dump(EV_OUT / "gmd_r16_generalized_fallback.json", fallback)

    merged = mx.merge(doc, fallback, sha=sha, issuer="GMD", url=url, scope="SEPARATE", period="2026-09-30", flow_start="2026-01-01")
    assert_no_verified(merged)
    gt.dump(EV_OUT / "gmd_r16_merged.json", merged["six_indicators"])
    gt.dump(EV_OUT / "gmd_r16_merge_decisions.json", merged["generalized_fallback_decisions"])
    return merged["six_indicators"], doc, fallback["scans"], o.new_calls


if __name__ == "__main__":
    ceo = run_ceo()
    print("CEO R16:", {k: (v["status"], v.get("normalized_value_vnd"), v.get("reasons")) for k, v in ceo.items()})
    kdc, kdc_scans, kdc_new, kdc_rep = run_kdc()
    print(f"KDC R16 (new_ocr={kdc_new}, replayed_crops={kdc_rep}):")
    for k, v in kdc.items():
        print(f"  {k}: {v['status']} val={v.get('normalized_value_vnd')} mode={v.get('table_geometry_mode')} reasons={v.get('reasons')}")
    print("  KDC scans:", [(s["page"], s.get("geometry", {}).get("mode"), s.get("reason")) for s in kdc_scans])
    gmd, gmd_doc, gmd_scans, gmd_new = run_gmd()
    print(f"GMD R16 (new_ocr={gmd_new}):")
    for k, v in gmd.items():
        diag = v.get("rejected_cell_diagnostic") or v.get("candidate_label_diagnostics")
        print(f"  {k}: {v['status']} val={v.get('normalized_value_vnd')} raw={v.get('raw_value')} page={v.get('page')} reasons={v.get('reasons')} diag={bool(diag)}")
    print("  GMD binder col_geom:", [(p["page"], (p.get("header") or {}).get("column_geometry", {}).get("mode")) for p in gmd_doc["pages"] if p.get("header")])
    print("  GMD generalized scans:", [(s["page"], s.get("geometry", {}).get("mode"), s.get("reason")) for s in gmd_scans])
