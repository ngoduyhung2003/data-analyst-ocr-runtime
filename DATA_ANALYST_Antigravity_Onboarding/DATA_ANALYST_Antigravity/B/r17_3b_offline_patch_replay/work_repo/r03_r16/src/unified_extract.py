"""Offline orchestration for PDF preflight and hash-pinned OCR evidence replay."""
import argparse
import hashlib
import json
from pathlib import Path
from zipfile import BadZipFile

from pdf_text_layer_preflight import run_preflight_isolated
from deploy import coordinate_binder as binder
from deploy import cash_flow_source_conflict
from real_doc_sandbox_adapter import parse_tsv_words
import region_replay


def digest(data):
    return hashlib.sha256(data).hexdigest()


def replay_records(manifest_path, pdf_hash, page_count, manifest_sha256=None):
    raw_manifest = manifest_path.read_bytes()
    if manifest_sha256 is not None and digest(raw_manifest) != manifest_sha256:
        raise ValueError("OCR_MANIFEST_HASH_MISMATCH")
    manifest = json.loads(raw_manifest.decode("utf-8"))
    if manifest["pdf_sha256"] != pdf_hash:
        raise ValueError("OCR_PDF_HASH_MISMATCH")
    records = []
    seen = set()
    for entry in manifest["pages"]:
        page = entry["page"]
        if type(page) is not int or not 1 <= page <= page_count or page in seen:
            raise ValueError("OCR_INVALID_OR_DUPLICATE_PAGE")
        seen.add(page)
        tsv_path = manifest_path.parent / entry["tsv_file"]
        if tsv_path.resolve().parent != manifest_path.parent.resolve():
            raise ValueError("OCR_TSV_OUTSIDE_EVIDENCE_DIRECTORY")
        raw = tsv_path.read_bytes()
        if digest(raw) != entry["tsv_sha256"]:
            raise ValueError(f"OCR_TSV_HASH_MISMATCH_PAGE_{page}")
        size = entry["render_dimensions"]
        if len(size) != 2 or any(type(axis) is not int or axis <= 0 for axis in size):
            raise ValueError(f"OCR_INVALID_RENDER_DIMENSIONS_PAGE_{page}")
        record = {"page": page, "words": parse_tsv_words(raw.decode("utf-8")),
                  "rotation": 0, "page_size": size}
        if manifest_sha256 is not None:
            record["source_document_sha256"] = pdf_hash
        records.append(record)
    return sorted(records, key=lambda record: record["page"]), manifest["pages"]


def run(pdf, issuer, period, scope, expected_sha256, source_url=None, replay=None, *,
        replay_sha256=None, region_archive=None, region_sha256=None):
    preflight = run_preflight_isolated(pdf)
    pdf_hash = preflight.get("file_info", {}).get("sha256")
    page_count = preflight.get("file_info", {}).get("page_count")
    result = {
        "schema": "b-unified-extraction-r02-replay-v1",
        "issuer": issuer,
        "requested_period_end": period,
        "requested_scope": scope,
        "source_url": source_url,
        "source_sha256": pdf_hash,
        "expected_sha256": expected_sha256,
        "preflight": preflight,
        "outcome": "PARTIAL",
        "ocr_evidence": [],
        "ocr_manifest_sha256": replay_sha256,
        "new_ocr_calls": 0,
        "issues": [],
    }
    records = []
    if not pdf_hash or pdf_hash != expected_sha256:
        result["issues"].append("DOCUMENT_ACCESS:PDF_HASH_UNAVAILABLE_OR_MISMATCH")
    elif preflight["status"] != "OK" or not page_count:
        result["issues"].append("DOCUMENT_ACCESS:PREFLIGHT_NOT_OK")
    elif replay:
        try:
            records, result["ocr_evidence"] = replay_records(replay, pdf_hash, page_count,
                                                              replay_sha256)
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            result["issues"].append(f"EVIDENCE_VALIDATION:{exc}")
    else:
        classes = {page["classification"] for page in preflight["pages"]}
        if classes - {"TEXT_CLEAN"}:
            result["issues"].append("OCR:NO_LOCAL_RUNTIME_OR_PINNED_REPLAY")
        if "TEXT_CLEAN" in classes:
            result["issues"].append("TABLE_STRUCTURE:NO_TEXT_SPAN_TO_WORD_BOX_ADAPTER")
    result["ocr_mode"] = "STORED_TSV_REPLAY" if records else "SKIPPED"
    result["unbound_pages"] = sorted(set(range(1, (page_count or 0) + 1)) -
                                      {record["page"] for record in records})
    result["stage_status"] = {
        "region_ocr_recovery": "SKIPPED_NO_REGION_ARCHIVE",
        "source_conflict_r01": "SKIPPED_NO_ATTESTED_PAGES",
        "period_link_r08": "SKIPPED_NO_ATTESTED_PAGES",
    }
    attested = bool(records and replay_sha256)
    document = binder.bind_document(records, document_sha256=pdf_hash if attested else None)
    if attested:
        result["stage_status"]["period_link_r08"] = (
            "LINKED" if document.get("period_link_receipt") else "NO_LINK")
    if region_archive is not None:
        if attested and region_sha256:
            try:
                document, result["region_replay"] = region_replay.replay(
                    region_archive, region_sha256, pdf_hash, records, result["ocr_evidence"], document)
                result["stage_status"]["region_ocr_recovery"] = "REPLAYED_STORED_ATTEMPTS"
            except (OSError, BadZipFile, ValueError, KeyError, TypeError, AttributeError) as exc:
                result["stage_status"]["region_ocr_recovery"] = "REJECTED"
                result["issues"].append(f"EVIDENCE_VALIDATION:{exc}")
        else:
            result["stage_status"]["region_ocr_recovery"] = "SKIPPED_NO_ATTESTED_INPUT"
    if attested:
        diagnostic = cash_flow_source_conflict.audit(document, records, pdf_hash)
        result["source_conflict_diagnostic"] = diagnostic
        result["stage_status"]["source_conflict_r01"] = diagnostic["status"]
        document["six_indicators"] = cash_flow_source_conflict.attach_diagnostic(
            document["six_indicators"], diagnostic)
    for indicator in document["six_indicators"].values():
        if not records:
            indicator["status"] = "NEEDS_REVIEW"
            indicator["reasons"] = result["issues"].copy() or ["OCR:NO_EVIDENCE_PAGES"]
        elif indicator["status"] == "PENDING":
            if indicator.get("scope") != scope:
                indicator["reasons"].append("SCOPE_OR_UNIT:SCOPE_MISMATCH")
            if indicator.get("period_date") != period:
                indicator["reasons"].append("PERIOD_BINDING:PERIOD_MISMATCH")
            if indicator["reasons"]:
                indicator["status"] = "NEEDS_REVIEW"
        indicator.update(issuer=issuer, source_sha256=pdf_hash, source_url=source_url)
    result["binder_document"] = document
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pdf", type=Path)
    parser.add_argument("--issuer", required=True)
    parser.add_argument("--period-end", required=True, help="YYYY-MM-DD")
    parser.add_argument("--scope", choices=["SEPARATE", "CONSOLIDATED"], required=True)
    parser.add_argument("--sha256", required=True, help="Expected PDF SHA-256 from acquisition")
    parser.add_argument("--source-url")
    parser.add_argument("--replay", type=Path, help="Pinned OCR manifest JSON")
    parser.add_argument("--replay-sha256", help="Trusted SHA-256 of the PDF-bound OCR manifest")
    parser.add_argument("--region-archive", type=Path, help="Archived Region OCR candidate and receipts")
    parser.add_argument("--region-sha256", help="Trusted SHA-256 of the Region OCR archive")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.replay_sha256 and not args.replay:
        parser.error("--replay-sha256 requires --replay")
    if bool(args.region_archive) != bool(args.region_sha256):
        parser.error("--region-archive and --region-sha256 must be used together")
    result = run(args.pdf, args.issuer, args.period_end, args.scope, args.sha256.lower(),
                 args.source_url, args.replay,
                 replay_sha256=args.replay_sha256.lower() if args.replay_sha256 else None,
                 region_archive=args.region_archive,
                 region_sha256=args.region_sha256.lower() if args.region_sha256 else None)
    with args.output.open("x", encoding="utf-8", newline="\n") as output:
        json.dump(result, output, ensure_ascii=False, indent=2)
        output.write("\n")


if __name__ == "__main__":
    main()
