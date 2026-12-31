#!/usr/bin/env python3
"""Host-side Integrated Real Document Acceptance R01 orchestrator (R05 Wolfi -> R03 -> R16).

Design guarantees:
- Locks newly built R05 Wolfi ImageID (linux/amd64, UID 10001, 16 pinned venv packages, Tesseract 5.5.5).
- Runs R05 Wolfi strictly isolated (--network none --read-only --cap-drop ALL --security-opt no-new-privileges:true
  --user 10001:10001 --memory 512m --cpus 1 --pids-limit 64).
- Two-phase TOC-guided OCR strictly bounded to <= 9 total pages (Phase 1 probes pages [1, 2] for Mục lục;
  Phase 2 OCRs <= 7 TOC-selected pages covering BS, IS, CF, and opening Notes pages for regime & fiscal year).
- Validates every page through R03 ocr_evidence.py (QUOTE_NONE TSV, PNG CRC/dimensions, traineddata hashes).
- Runs R16 generalized extraction (coordinate_binder with Notes accounting regime/fiscal-year evidence +
  generalized_table pure-TSV fallback + merge_extraction + cash_flow_source_conflict).
- NEVER defaults runner CLI parameters as source evidence; NEVER emits VERIFIED; NEVER writes PDF or multi-MB
  PNG renders into evidence directory (stores render_sha256 + render_dimensions + raw TSVs + JSON reports).
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any

SRC_DIR = Path(__file__).resolve().parent
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from ocr_evidence import (
    MAX_LINE,
    MAX_PAGES,
    MAX_PDF_BYTES,
    RUNTIME_DIR,
    RUNTIME_FILES,
    check,
    policy,
    sha,
    validate_page,
)
import page_discovery
from real_doc_sandbox_adapter import assert_no_verified, parse_tsv_words
from toc_selector import parse_toc_page_plan
from deploy import cash_flow_source_conflict as cfo
from deploy import coordinate_binder as binder
from deploy import generalized_table as gt
from deploy import merge_extraction as mx

SCHEMA = "b-integrated-acceptance-r01-v1"
DOCKER_SECONDS = 720
MAX_REGIONAL_CALLS = 12
MAX_REGIONAL_ARTIFACT_BYTES = 2_000_000


def parse_pages_arg(spec: str | None, page_count: int, max_pages: int) -> list[int] | None:
    """Strictly validate optional comma-separated explicit bounded page list (<= max_pages <= 9)."""
    if spec is None or not spec.strip():
        return None
    raw = spec.strip()
    check(re.fullmatch(r"\d+(?:,\d+)*", raw) is not None, "INVALID_PAGES_SPEC")
    pages = [int(tok) for tok in raw.split(",")]
    check(len(pages) == len(set(pages)), "DUPLICATE_PAGES_IN_SPEC")
    check(1 <= len(pages) <= max_pages <= MAX_PAGES, "PAGES_SPEC_OVER_BUDGET")
    check(all(1 <= p <= page_count for p in pages), "PAGES_SPEC_OUT_OF_RANGE")
    return sorted(pages)


def verify_and_save_regional_artifacts(
    payload: dict[str, Any],
    out_dir: Path,
    *,
    max_bytes: int = MAX_REGIONAL_ARTIFACT_BYTES,
) -> dict[str, Any]:
    """Fail-closed host verification of bounded regional OCR output from hardened R05 container."""
    receipt = payload.get("receipt")
    check(isinstance(receipt, dict), "REGIONAL_RECEIPT_MISSING")
    check(receipt.get("schema") == "b-bounded-regional-ocr-r17-v1", "REGIONAL_RECEIPT_SCHEMA_MISMATCH")
    check(receipt.get("verified_count") == 0, "REGIONAL_RECEIPT_VERIFIED_FORBIDDEN")
    check(float(receipt.get("min_conf", 0.0)) >= 70.0, "REGIONAL_MIN_CONF_BELOW_POLICY")
    calls_used = int(receipt.get("regional_ocr_calls_used", -1))
    check(0 <= calls_used <= MAX_REGIONAL_CALLS, "REGIONAL_CALLS_OVER_CAP")

    raw_artifacts = payload.get("artifacts")
    check(isinstance(raw_artifacts, dict), "REGIONAL_ARTIFACTS_MISSING")

    decoded: dict[str, bytes] = {}
    total_bytes = 0
    for rel, b64_val in sorted(raw_artifacts.items()):
        check(isinstance(rel, str) and isinstance(b64_val, str), "REGIONAL_ARTIFACT_TYPE_INVALID")
        check(re.fullmatch(r"[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)?", rel) is not None, f"REGIONAL_UNSAFE_PATH:{rel}")
        parts = rel.split("/")
        check(all(p not in (".", "..") and not p.startswith(".") for p in parts), f"REGIONAL_HIDDEN_PATH:{rel}")
        check(rel.lower().endswith((".png", ".tsv", ".json")), f"REGIONAL_FORBIDDEN_SUFFIX:{rel}")
        data = base64.b64decode(b64_val.encode("ascii"), validate=True)
        total_bytes += len(data)
        check(total_bytes <= max_bytes, "REGIONAL_ARTIFACTS_OVER_SIZE_LIMIT")
        decoded[rel] = data

    # Verify every crop/image/TSV SHA-256 recorded in receipt against actual decoded bytes!
    by_sha = {sha(v): k for k, v in decoded.items()}
    for rec in receipt.get("records", []):
        if not isinstance(rec, dict):
            continue
        crop_h = rec.get("crop_sha256")
        if crop_h is not None:
            check(crop_h in by_sha, f"REGIONAL_CROP_HASH_MISSING:{crop_h}")
        for att in rec.get("attempts", []):
            if att.get("image_sha256") is not None:
                check(att["image_sha256"] in by_sha, f"REGIONAL_IMAGE_HASH_MISSING:{att['image_sha256']}")
            if att.get("tsv_sha256") is not None:
                check(att["tsv_sha256"] in by_sha, f"REGIONAL_TSV_HASH_MISSING:{att['tsv_sha256']}")

    reg_root = out_dir / "regional_ocr"
    reg_root.mkdir(parents=True, exist_ok=True)
    saved_manifest: dict[str, str] = {}
    for rel, data in sorted(decoded.items()):
        dst = reg_root / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(data)
        saved_manifest[rel] = sha(data)
    if "regional_ocr_receipt.json" not in saved_manifest:
        rcpt_bytes = (json.dumps(receipt, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        (reg_root / "regional_ocr_receipt.json").write_bytes(rcpt_bytes)
        saved_manifest["regional_ocr_receipt.json"] = sha(rcpt_bytes)

    return {
        "receipt": receipt,
        "artifact_count": len(saved_manifest),
        "artifact_total_bytes": total_bytes,
        "artifact_hashes": saved_manifest,
    }


REGIONAL_CONTAINER_SCRIPT = "\n".join([
    "import base64, json, subprocess, sys",
    "from pathlib import Path",
    "sys.path.insert(0, '/r17src')",
    "from deploy import bounded_regional_ocr as bro",
    "req = json.loads(Path('/input/regional_request.json').read_text(encoding='utf-8'))",
    "meta_map = {int(k): v for k, v in req['page_meta_by_no'].items()}",
    "out_dir = Path('/tmp/regional_out')",
    "receipt, working, _ = bro.recover_regions_bounded(",
    "    Path('/input/document.pdf'), req['pages'], meta_map, req['pdf_sha256'], out_dir,",
    "    tesseract_exe='/usr/local/bin/tesseract',",
    "    tessdata_dir=Path('/usr/share/tesseract-ocr/5/tessdata'),",
    "    max_regional_calls=int(req['max_regional_calls']),",
    ")",
    "tv = subprocess.run(['/usr/local/bin/tesseract', '--version'], check=True, capture_output=True, text=True).stdout.splitlines()[0]",
    "arts = {",
    "    fp.relative_to(out_dir).as_posix(): base64.b64encode(fp.read_bytes()).decode('ascii')",
    "    for fp in sorted(out_dir.rglob('*')) if fp.is_file()",
    "}",
    "print(json.dumps({'tesseract_version': tv, 'receipt': receipt, 'working_pages': working, 'artifacts': arts}, ensure_ascii=False))",
])


def run_container_regional_ocr(
    image_id: str,
    inputs: Path,
    pdf_sha: str,
    validated_pages: list[dict[str, Any]],
    max_regional_calls: int,
    stderr_path: Path,
) -> dict[str, Any]:
    """Execute R17.1 bounded_regional_ocr.recover_regions_bounded() inside the SAME hardened R05 Wolfi container."""
    check(1 <= max_regional_calls <= MAX_REGIONAL_CALLS, "REGIONAL_BUDGET_OVER_CAP")
    pages_payload = []
    meta_by_no: dict[str, dict[str, Any]] = {}
    for p in sorted(validated_pages, key=lambda x: x["page"]):
        meta = p["metadata"]
        pages_payload.append({
            "page": p["page"],
            "words": p["words"],
            "rotation": meta.get("binder_coordinate_rotation_deg", 0),
            "page_size": meta["render_dimensions"],
            "source_document_sha256": pdf_sha,
        })
        meta_by_no[str(p["page"])] = meta

    req_p = inputs / "regional_request.json"
    if req_p.exists():
        os.chmod(req_p, 0o644)
    write_json(req_p, {
        "pdf_sha256": pdf_sha,
        "max_regional_calls": max_regional_calls,
        "pages": pages_payload,
        "page_meta_by_no": meta_by_no,
    })
    os.chmod(req_p, 0o444)

    name = "r05-reg-" + uuid.uuid4().hex[:12]
    cmd = [
        "docker", "run", "--rm", "--name", name, "--pull", "never",
        "--network", "none", "--read-only", "--cap-drop", "ALL",
        "--security-opt", "no-new-privileges:true", "--user", "10001:10001",
        "--tmpfs", "/tmp:rw,noexec,nosuid,nodev,size=128m",
        "--memory", "512m", "--memory-swap", "512m", "--cpus", "1", "--pids-limit", "64",
        "--mount", f"type=bind,source={inputs},target=/input,readonly",
        "--mount", f"type=bind,source={SRC_DIR},target=/r17src,readonly",
        "--entrypoint", "/opt/venv/bin/python", image_id,
        "-I", "-B", "-c", REGIONAL_CONTAINER_SCRIPT,
    ]
    try:
        proc = subprocess.run(cmd, check=True, capture_output=True, text=True, timeout=DOCKER_SECONDS)
    except subprocess.TimeoutExpired:
        subprocess.run(["docker", "rm", "-f", name], timeout=15, check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        raise
    stderr_path.write_text(proc.stderr, encoding="utf-8")
    lines = [ln for ln in proc.stdout.splitlines() if ln.strip()]
    check(len(lines) == 1, "REGIONAL_OCR_INVALID_STDOUT")
    obj = json.loads(lines[0])
    check(str(obj.get("tesseract_version", "")).startswith("tesseract 5.5.5"), "REGIONAL_TESSERACT_VERSION_MISMATCH")
    return obj


def write_json(path: Path, value: Any) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def inspect_image(image_id: str) -> dict[str, Any]:
    inspected = subprocess.run(
        ["docker", "image", "inspect", image_id],
        check=True, capture_output=True, text=True, timeout=15,
    )
    images = json.loads(inspected.stdout)
    check(len(images) == 1, "R05_IMAGE_IDENTITY_MISMATCH")
    image = images[0]
    check(
        image["Id"] == image_id
        and image["Os"] == "linux"
        and image["Architecture"] == "amd64"
        and image["Config"]["User"].split(":")[0] == "10001",
        "R05_IMAGE_IDENTITY_MISMATCH",
    )
    return {
        "image_id": image["Id"],
        "os": image["Os"],
        "architecture": image["Architecture"],
        "user": image["Config"]["User"],
        "created": image.get("Created"),
        "size_bytes": image.get("Size"),
    }


def _docker_base_cmd(name: str, image_id: str, inputs: Path, runtime: Path) -> list[str]:
    return [
        "docker", "run", "--rm", "--name", name, "--pull", "never",
        "--network", "none", "--read-only", "--cap-drop", "ALL",
        "--security-opt", "no-new-privileges:true", "--user", "10001:10001",
        "--tmpfs", "/tmp:rw,noexec,nosuid,nodev,size=128m",
        "--memory", "512m", "--memory-swap", "512m", "--cpus", "1", "--pids-limit", "64",
        "--mount", f"type=bind,source={inputs},target=/input,readonly",
        "--mount", f"type=bind,source={runtime},target=/bridge,readonly",
        "--entrypoint", "/opt/venv/bin/python", image_id,
        "-I", "-B", "/bridge/collect_ocr.py",
    ]


def run_container_preflight(image_id: str, inputs: Path, runtime: Path, pdf_sha: str, pdf_bytes: int) -> dict[str, Any]:
    req_p = inputs / "preflight_request.json"
    write_json(req_p, {"pdf_sha256": pdf_sha, "pdf_bytes": pdf_bytes})
    os.chmod(req_p, 0o444)
    name = "r05-preflight-" + uuid.uuid4().hex[:12]
    cmd = _docker_base_cmd(name, image_id, inputs, runtime) + [
        "--preflight-only", "/input/document.pdf", "/input/preflight_request.json"
    ]
    proc = subprocess.run(cmd, check=True, capture_output=True, text=True, timeout=60)
    lines = [ln for ln in proc.stdout.splitlines() if ln.strip()]
    check(len(lines) == 1, "PREFLIGHT_INVALID_STDOUT")
    obj = json.loads(lines[0])
    check(obj.get("kind") == "preflight" and obj.get("status") == "OK", "PREFLIGHT_FAILED")
    return obj


def run_container_ocr_batch(
    image_id: str,
    inputs: Path,
    runtime: Path,
    request: dict[str, Any],
    stdout_path: Path,
    stderr_path: Path,
) -> None:
    req_p = inputs / "request.json"
    if req_p.exists():
        os.chmod(req_p, 0o644)
    write_json(req_p, request)
    os.chmod(req_p, 0o444)
    name = "r05-ocr-" + uuid.uuid4().hex[:12]
    cmd = _docker_base_cmd(name, image_id, inputs, runtime) + [
        "/input/document.pdf", "/input/request.json"
    ]
    try:
        with stdout_path.open("wb") as out, stderr_path.open("wb") as err:
            subprocess.run(cmd, check=True, stdout=out, stderr=err, timeout=DOCKER_SECONDS)
    except subprocess.TimeoutExpired:
        subprocess.run(["docker", "rm", "-f", name], timeout=15, check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        raise


def parse_and_validate_ndjson(
    stdout_path: Path,
    request: dict[str, Any],
    preflight: dict[str, Any],
    runtime_policy: dict[str, Any],
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Validate NDJSON stream from R05 collect_ocr.py via R03 ocr_evidence.validate_page (QUOTE_NONE)."""
    by_page = {p["page_number"]: p for p in preflight["pages"]}
    header = None
    complete = None
    pages_out: list[dict[str, Any]] = []
    seen: list[int] = []

    with stdout_path.open("rb") as stream:
        for raw_line in stream:
            check(len(raw_line) <= MAX_LINE, "OCR_LINE_EXCEEDS_LIMIT")
            record = json.loads(raw_line.decode("utf-8"))
            kind = record.get("kind")
            if kind == "header":
                check(header is None, "DUPLICATE_OCR_HEADER")
                header = record
                rt = header.get("runtime") or {}
                check(
                    header.get("schema") == "b-r05-raw-ocr-v1"
                    and header.get("request") == request
                    and rt.get("packages") == runtime_policy["packages"]
                    and rt.get("python") == [3, 13]
                    and rt.get("platform") == "linux"
                    and rt.get("uid") == runtime_policy["uid"]
                    and rt.get("source_sha256") == request["source_sha256"],
                    "R05_RUNTIME_PROVENANCE_MISMATCH",
                )
            elif kind == "page":
                check(header is not None and complete is None, "OCR_PAGE_OUT_OF_ORDER")
                meta = record["metadata"]
                pno = meta["page"]
                check(pno in request["pages"] and pno not in seen, "UNEXPECTED_OR_DUPLICATE_OCR_PAGE")
                tsv_bytes = base64.b64decode(record["tsv_base64"].encode("ascii"), validate=True)
                render_bytes = base64.b64decode(record["render_base64"].encode("ascii"), validate=True)
                validate_page(
                    meta, tsv_bytes, render_bytes, by_page[pno],
                    request["pdf_sha256"], request["page_count"], runtime_policy,
                    historical=False,
                )
                seen.append(pno)
                pages_out.append({
                    "page": pno,
                    "metadata": meta,
                    "tsv_bytes": tsv_bytes,
                    "words": parse_tsv_words(tsv_bytes.decode("utf-8")),
                })
            elif kind == "complete":
                check(header is not None and complete is None, "DUPLICATE_OCR_COMPLETE")
                complete = record
            else:
                raise ValueError(f"UNKNOWN_NDJSON_KIND:{kind}")

    check(
        header is not None
        and complete is not None
        and seen == request["pages"]
        and complete.get("pages") == request["pages"]
        and complete.get("ocr_calls") == len(request["pages"]),
        "INCOMPLETE_OCR_STREAM",
    )
    return {"header": header, "complete": complete}, pages_out


def run_r16_pipeline_on_pages(
    validated_pages: list[dict[str, Any]],
    pdf_sha256: str,
    *,
    issuer: str,
    source_url: str | None,
    requested_period_end: str | None = None,
    requested_scope: str | None = None,
    ocr_mode: str = "NEW_OCR_EXECUTION",
    new_ocr_calls: int = 0,
    runtime_provenance: dict[str, Any] | None = None,
    toc_plan: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Pure deterministic host pipeline: R16 coordinate_binder + generalized_table fallback + merge + CFO audit.

    NEVER defaults runner parameters (`requested_period_end`, `requested_scope`) as source evidence!
    They are applied ONLY as post-extraction consistency checks (mismatch -> NEEDS_REVIEW).
    """
    records = []
    for p in sorted(validated_pages, key=lambda x: x["page"]):
        meta = p["metadata"]
        records.append({
            "page": p["page"],
            "words": p["words"],
            "rotation": meta.get("binder_coordinate_rotation_deg", 0),
            "page_size": meta["render_dimensions"],
            "source_document_sha256": pdf_sha256,
        })

    # 1) Primary R16 Coordinate Binder (with Notes accounting regime + fiscal year evidence)
    doc = binder.bind_document(records, document_sha256=pdf_sha256)

    # 2) Generalized Table Engine fallback (bordered + borderless pure-TSV, 0 extra OCR calls, NO runner defaults!)
    with tempfile.TemporaryDirectory(prefix="r16-gt-") as gtd:
        o = gt.OCR(Path(gtd), None, 0, prior=None)
        fallback = gt.evaluate(
            records,
            None,
            None,   # period derived ONLY from source OCR headers/titles!
            None,   # scope derived ONLY from source OCR titles!
            o,
            None,   # flow_start derived ONLY from source OCR headers!
            document_sha256=pdf_sha256,
            notes_accounting_evidence=doc.get("notes_accounting_evidence"),
        )
    for f in fallback["six_indicators"].values():
        f.update(issuer=issuer, source_url=source_url, source_sha256=pdf_sha256)
    fallback.update(
        pdf_sha256=pdf_sha256,
        verification="NOT_PERFORMED",
        runtime_scope="HOST_R03_R16_PURE_TSV_FALLBACK",
        new_ocr_calls=0,
    )

    # 3) Fail-closed merge seam (preserves all primary PENDING & protected conflicts!)
    merged = mx.merge(
        doc,
        fallback,
        sha=pdf_sha256,
        issuer=issuer,
        url=source_url,
        period=None,
        flow_start=None,
        scope=None,
    )

    # 4) Cash-flow source conflict diagnostic
    diag = cfo.audit(merged, records, pdf_sha256)
    merged["six_indicators"] = cfo.attach_diagnostic(merged["six_indicators"], diag)

    # 5) Post-extraction consistency check against caller's requested scope/period (never creates source evidence!)
    for ind in merged["six_indicators"].values():
        if ind.get("status") == "PENDING":
            if requested_scope is not None and ind.get("scope") != requested_scope:
                ind["reasons"].append("REQUESTED_SCOPE_MISMATCH")
            if requested_period_end is not None and ind.get("period_date") != requested_period_end:
                ind["reasons"].append("REQUESTED_PERIOD_MISMATCH")
            if ind["reasons"]:
                ind["status"] = "NEEDS_REVIEW"
                ind["provenance_tier"] = "UNVERIFIED"
                ind["normalized_value_vnd"] = None
        ind.update(issuer=issuer, source_sha256=pdf_sha256, source_url=source_url)

    assert_no_verified(merged)
    pending_keys = [k for k, v in merged["six_indicators"].items() if v.get("status") == "PENDING"]
    return {
        "schema": SCHEMA,
        "verification": "NOT_PERFORMED",
        "verified_count": 0,
        "ocr_mode": ocr_mode,
        "new_ocr_calls": new_ocr_calls,
        "issuer": issuer,
        "source_url": source_url,
        "pdf_sha256": pdf_sha256,
        "requested_scope_check_only": requested_scope,
        "requested_period_end_check_only": requested_period_end,
        "toc_plan": toc_plan,
        "r05_runtime_provenance": runtime_provenance,
        "notes_accounting_evidence": merged.get("notes_accounting_evidence"),
        "document_structure": doc.get("document_structure"),
        "period_link_receipt": merged.get("period_link_receipt"),
        "generalized_fallback_decisions": merged.get("generalized_fallback_decisions"),
        "generalized_table_scans": [
            {"page": s.get("page"), "geometry_mode": (s.get("geometry") or {}).get("mode"), "reason": s.get("reason")}
            for s in fallback.get("scans", [])
        ],
        "source_conflict_diagnostic": diag,
        "pending_count": len(pending_keys),
        "pending_indicators": pending_keys,
        "six_indicators": merged["six_indicators"],
        "binder_pages_summary": [
            {
                "page": p.get("page"),
                "status": p.get("status"),
                "continuation": p.get("continuation", False),
                "reason": p.get("reason"),
                "statement_type": (p.get("effective_context") or p.get("metadata") or {}).get("statement_type"),
                "is_notes_page": (p.get("metadata") or {}).get("is_notes_page", False),
                "column_geometry_mode": ((p.get("header") or {}).get("column_geometry") or {}).get("mode"),
            }
            for p in merged.get("pages", [])
        ],
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--pdf", type=Path, required=True)
    ap.add_argument("--sha256", required=True)
    ap.add_argument("--expected-bytes", type=int, required=True)
    ap.add_argument("--image-id", required=True, help="Locked newly built R05 Wolfi ImageID (sha256:...)")
    ap.add_argument("--issuer", required=True)
    ap.add_argument("--source-url", required=True)
    ap.add_argument("--expected-scope", choices=("SEPARATE", "CONSOLIDATED"), default=None)
    ap.add_argument("--expected-period-end", default=None)
    ap.add_argument("--max-pages", type=int, default=9)
    ap.add_argument("--pages", default=None, help="Optional comma-separated bounded page list (<= max-pages <= 9)")
    ap.add_argument("--max-regional-calls", type=int, default=MAX_REGIONAL_CALLS)
    ap.add_argument("--out-dir", type=Path, required=True)
    args = ap.parse_args()

    t0 = time.monotonic()
    check(1 <= args.expected_bytes <= MAX_PDF_BYTES, "PDF_SIZE_OVER_BUDGET")
    check(1 <= args.max_pages <= MAX_PAGES, "PAGE_BUDGET_OVER_LIMIT")
    check(0 <= args.max_regional_calls <= MAX_REGIONAL_CALLS, "REGIONAL_BUDGET_OVER_LIMIT")
    raw_pdf = args.pdf.read_bytes()
    check(len(raw_pdf) == args.expected_bytes and sha(raw_pdf) == args.sha256.lower(), "PDF_HASH_OR_SIZE_MISMATCH")

    # Lock rebuilt R05 Wolfi image identity
    img_info = inspect_image(args.image_id)
    rt_policy = policy()
    rt_policy["image_id"] = args.image_id

    args.out_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="r05-acc-r01-") as td:
        root = Path(td)
        os.chmod(root, 0o755)
        inputs, runtime, logs = root / "input", root / "runtime", root / "logs"
        for d in (inputs, runtime, logs):
            d.mkdir()
            os.chmod(d, 0o755)
        staged_pdf = inputs / "document.pdf"
        staged_pdf.write_bytes(raw_pdf)
        os.chmod(staged_pdf, 0o444)
        del raw_pdf

        source_hashes: dict[str, str] = {}
        for name in RUNTIME_FILES:
            if name == "r05_policy.json":
                code = (json.dumps(rt_policy, indent=2) + "\n").encode("utf-8")
            else:
                code = (RUNTIME_DIR / name).read_bytes()
            dst_rt = runtime / name
            dst_rt.write_bytes(code)
            os.chmod(dst_rt, 0o444)
            source_hashes[name] = sha(code)

        # Preflight via R05 container's built-in PDFium (zero host pypdf dependency!)
        preflight = run_container_preflight(args.image_id, inputs, runtime, args.sha256.lower(), args.expected_bytes)
        page_count = preflight["file_info"]["page_count"]

        explicit_pages = parse_pages_arg(args.pages, page_count, args.max_pages)
        all_pages: list[dict[str, Any]] = []
        batch_provenance: list[dict[str, Any]] = []
        discovery_report: dict[str, Any] | None = None

        def _exec_r05_batch(phase_label: str, page_nums: list[int]) -> list[dict[str, Any]]:
            req = {
                "pdf_sha256": args.sha256.lower(),
                "pdf_bytes": args.expected_bytes,
                "page_count": page_count,
                "pages": page_nums,
                "max_pages": args.max_pages,
                "source_sha256": source_hashes,
                "image_id": args.image_id,
            }
            out_p = logs / f"batch_{phase_label}_stdout.ndjson"
            err_p = logs / f"batch_{phase_label}_stderr.log"
            run_container_ocr_batch(args.image_id, inputs, runtime, req, out_p, err_p)
            prov, pages_batch = parse_and_validate_ndjson(out_p, req, preflight, rt_policy)
            batch_provenance.append({
                "phase": phase_label,
                "pages": page_nums,
                "stdout_sha256": sha(out_p.read_bytes()),
                **prov,
            })
            return pages_batch

        if explicit_pages is not None:
            toc_plan = {
                "strategy": "BOUNDED_DISCOVERY_GUIDED_PAGES",
                "probe_pages": [],
                "next_pages": explicit_pages,
                "total_planned_pages": len(explicit_pages),
            }
            all_pages.extend(_exec_r05_batch("targeted_1", explicit_pages))
        else:
            # Phase 1: TOC probe pages [1, 2] (capped by page_count & max_pages)
            probe_nums = [p for p in (1, 2) if p <= min(page_count, args.max_pages)]
            p1_pages = _exec_r05_batch("1", probe_nums)
            all_pages.extend(p1_pages)

            toc_plan = parse_toc_page_plan(p1_pages, page_count, max_total_pages=args.max_pages)
            if toc_plan["strategy"] == "TOC_GUIDED":
                next_nums = toc_plan["next_pages"]
                check(len(probe_nums) + len(next_nums) <= args.max_pages, "TOTAL_PAGES_EXCEEDS_MAX")
                if next_nums:
                    all_pages.extend(_exec_r05_batch("2", next_nums))
            else:
                # Dynamic R17.1 boundary discovery strictly within remaining <= 9 full-page budget
                remaining = args.max_pages - len(all_pages)
                by_pno = {p["page"]: p for p in all_pages}
                step_counter = [0]

                def _discover_ocr_page(pno: int) -> dict[str, Any]:
                    check(len(by_pno) < args.max_pages, "DISCOVERY_PAGE_BUDGET_EXCEEDED")
                    step_counter[0] += 1
                    got = _exec_r05_batch(f"disc_{step_counter[0]:02d}_p{pno:02d}", [pno])
                    p_obj = got[0]
                    by_pno[pno] = p_obj
                    return {
                        "page": p_obj["page"],
                        "words": p_obj["words"],
                        "rotation": p_obj["metadata"].get("binder_coordinate_rotation_deg", 0),
                        "page_size": p_obj["metadata"]["render_dimensions"],
                        "source_document_sha256": args.sha256.lower(),
                    }

                seed_records = {
                    p["page"]: {
                        "page": p["page"],
                        "words": p["words"],
                        "rotation": p["metadata"].get("binder_coordinate_rotation_deg", 0),
                        "page_size": p["metadata"]["render_dimensions"],
                        "source_document_sha256": args.sha256.lower(),
                    }
                    for p in all_pages
                }
                _, discovery_report = page_discovery.discover_document_pages(
                    seed_records,
                    page_count,
                    _discover_ocr_page,
                    document_sha256=args.sha256.lower(),
                    max_new_full_pages=remaining,
                )
                all_pages = [by_pno[k] for k in sorted(by_pno)]
                toc_plan = {
                    "strategy": "DYNAMIC_BOUNDARY_DISCOVERY",
                    "probe_pages": probe_nums,
                    "next_pages": [p["page"] for p in all_pages if p["page"] not in probe_nums],
                    "total_planned_pages": len(all_pages),
                }

        check(len(all_pages) <= args.max_pages, "FINAL_FULL_PAGE_BUDGET_EXCEEDED")

        runtime_prov = {
            "locked_image": img_info,
            "policy_packages_count": len(rt_policy["packages"]),
            "ocr_policy": rt_policy["ocr"],
            "batches": batch_provenance,
            "total_wall_seconds": round(time.monotonic() - t0, 3),
        }

        # Pass A: Pure raw full-page R05 Wolfi Tesseract 5.5.5 extraction (fixed before any regional OCR!)
        raw_result = run_r16_pipeline_on_pages(
            all_pages,
            args.sha256.lower(),
            issuer=args.issuer,
            source_url=args.source_url,
            requested_period_end=args.expected_period_end,
            requested_scope=args.expected_scope,
            ocr_mode="NEW_OCR_EXECUTION",
            new_ocr_calls=len(all_pages),
            runtime_provenance=runtime_prov,
            toc_plan=toc_plan,
        )

        # Pass B: Bounded regional OCR inside SAME locked hardened R05 Wolfi container (only if < 6 PENDING)
        final_result = raw_result
        regional_summary: dict[str, Any] = {
            "executed": False,
            "reason": "ALL_6_PENDING_ON_RAW_FULLPAGE" if raw_result["pending_count"] == 6 else "DISABLED_BY_BUDGET",
            "regional_ocr_calls_used": 0,
        }
        if args.max_regional_calls > 0 and raw_result["pending_count"] < 6:
            reg_payload = run_container_regional_ocr(
                args.image_id,
                inputs,
                args.sha256.lower(),
                all_pages,
                args.max_regional_calls,
                logs / "regional_ocr_stderr.log",
            )
            saved_reg = verify_and_save_regional_artifacts(reg_payload, args.out_dir)
            working_by_page = {int(p["page"]): p["words"] for p in reg_payload["working_pages"]}
            updated_pages = []
            for p in sorted(all_pages, key=lambda x: x["page"]):
                updated_pages.append({
                    **p,
                    "words": working_by_page.get(p["page"], p["words"]),
                })
            runtime_prov["regional_ocr_tesseract_version"] = reg_payload["tesseract_version"]
            runtime_prov["regional_ocr_calls_used"] = saved_reg["receipt"]["regional_ocr_calls_used"]
            runtime_prov["total_wall_seconds"] = round(time.monotonic() - t0, 3)

            candidate_result = run_r16_pipeline_on_pages(
                updated_pages,
                args.sha256.lower(),
                issuer=args.issuer,
                source_url=args.source_url,
                requested_period_end=args.expected_period_end,
                requested_scope=args.expected_scope,
                ocr_mode="NEW_OCR_EXECUTION",
                new_ocr_calls=len(all_pages),
                runtime_provenance=runtime_prov,
                toc_plan=toc_plan,
            )
            # Fail-closed non-regression guard: regional OCR must NEVER regress a raw full-page PENDING indicator!
            for k_raw, v_raw in raw_result["six_indicators"].items():
                if v_raw.get("status") == "PENDING":
                    v_new = candidate_result["six_indicators"][k_raw]
                    check(
                        v_new.get("status") == "PENDING"
                        and v_new.get("normalized_value_vnd") == v_raw.get("normalized_value_vnd"),
                        f"REGIONAL_OCR_REGRESSED_RAW_PENDING:{k_raw}",
                    )
            # Attach regional OCR provenance receipts to recovered indicators
            for rec in saved_reg["receipt"].get("records", []):
                if rec.get("status") == "RECOVERED":
                    ind_k = rec.get("indicator")
                    if ind_k in candidate_result["six_indicators"]:
                        candidate_result["six_indicators"][ind_k].setdefault("regional_ocr_receipts", []).append({
                            "region_id": rec.get("region_id"),
                            "kind": rec.get("kind"),
                            "page": rec.get("page"),
                            "crop_bbox": rec.get("crop_bbox"),
                            "crop_sha256": rec.get("crop_sha256"),
                            "consensus_rule": rec.get("consensus_rule"),
                        })
            final_result = candidate_result
            regional_summary = {
                "executed": True,
                "tesseract_version": reg_payload["tesseract_version"],
                "regional_ocr_calls_used": saved_reg["receipt"]["regional_ocr_calls_used"],
                "regions_attempted": saved_reg["receipt"]["regions_attempted"],
                "before_pending_count": raw_result["pending_count"],
                "after_pending_count": final_result["pending_count"],
                "artifact_count": saved_reg["artifact_count"],
                "artifact_total_bytes": saved_reg["artifact_total_bytes"],
            }

        final_result["discovery_report"] = discovery_report
        final_result["raw_fullpage_pending_count"] = raw_result["pending_count"]
        final_result["raw_fullpage_pending_indicators"] = raw_result["pending_indicators"]
        final_result["regional_ocr_summary"] = regional_summary
        assert_no_verified(final_result)

        # Save compact, verifiable evidence (raw TSVs + per-page metadata + JSON reports; NO PDF, NO full-page PNGs!)
        manifest_pages = []
        for p in sorted(all_pages, key=lambda x: x["page"]):
            pno = p["page"]
            tsv_name = f"page_{pno:02d}_raw.tsv"
            meta_name = f"page_{pno:02d}_meta.json"
            (args.out_dir / tsv_name).write_bytes(p["tsv_bytes"])
            write_json(args.out_dir / meta_name, p["metadata"])
            manifest_pages.append({
                "page": pno,
                "tsv_file": tsv_name,
                "tsv_sha256": p["metadata"]["tsv_sha256"],
                "render_sha256": p["metadata"]["render_sha256"],
                "render_dimensions": p["metadata"]["render_dimensions"],
            })

        write_json(args.out_dir / "ocr_manifest.json", {
            "schema": "b-r05-r03-ocr-manifest-v1",
            "pdf_sha256": args.sha256.lower(),
            "pdf_bytes": args.expected_bytes,
            "page_count": page_count,
            "ocr_mode": "NEW_OCR_EXECUTION",
            "new_ocr_calls": len(all_pages),
            "regional_ocr_calls_used": regional_summary.get("regional_ocr_calls_used", 0),
            "locked_image_id": args.image_id,
            "pages": manifest_pages,
        })
        write_json(args.out_dir / "toc_selection_plan.json", toc_plan)
        write_json(args.out_dir / "raw_fullpage_six_indicators_report.json", raw_result["six_indicators"])
        write_json(args.out_dir / "integrated_acceptance_r01_result.json", final_result)
        write_json(args.out_dir / "six_indicators_report.json", final_result["six_indicators"])
        print(json.dumps({
            "issuer": args.issuer,
            "ocr_mode": final_result["ocr_mode"],
            "new_ocr_calls": final_result["new_ocr_calls"],
            "regional_ocr_calls_used": regional_summary.get("regional_ocr_calls_used", 0),
            "locked_image_id": args.image_id,
            "toc_strategy": toc_plan["strategy"],
            "pages_ocred": [p["page"] for p in sorted(all_pages, key=lambda x: x["page"])],
            "raw_fullpage_pending_count": raw_result["pending_count"],
            "pending_count": final_result["pending_count"],
            "verified_count": final_result["verified_count"],
            "indicators": {k: [v["status"], v.get("normalized_value_vnd"), v.get("reasons")] for k, v in final_result["six_indicators"].items()},
        }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
