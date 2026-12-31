"""In-container raw OCR collector derived from the Real Document Sandbox adapter."""
import base64
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

MAX_BYTES = 12_000_000
MAX_PAGES = 9
MAX_TSV = 2_000_000
MAX_RENDER = 12_000_000
ROOT = Path(__file__).resolve().parent
WORKER = ROOT / "page_ocr.py"


def digest(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def emit(record):
    print(json.dumps(record, ensure_ascii=True, separators=(",", ":")), flush=True)


def collect(pdf, request):
    started = time.monotonic()
    size = pdf.stat().st_size
    if not 1 <= size <= MAX_BYTES or size != request["pdf_bytes"] or digest(pdf) != request["pdf_sha256"]:
        raise ValueError("PDF_IDENTITY_MISMATCH")
    pages = request["pages"]
    if (not 1 <= len(pages) <= request["max_pages"] <= MAX_PAGES
            or any(type(n) is not int or not 1 <= n <= 300 for n in pages)
            or pages != sorted(set(pages))):
        raise ValueError("PAGE_BUDGET_OR_IDENTITY_INVALID")

    policy = json.loads((ROOT / "r05_policy.json").read_text("utf-8"))
    packages = sorted((d.metadata["Name"].lower().replace("-", "_"), d.version)
                      for d in importlib.metadata.distributions())
    sources = {name: digest(ROOT / name) for name in
               ("collect_ocr.py", "page_ocr.py", "requirements-linux-x86_64-cp313.lock", "r05_policy.json")}
    runtime = {"packages": dict(packages), "python": list(sys.version_info[:2]),
               "platform": sys.platform, "uid": os.getuid(), "source_sha256": sources}
    if (runtime["packages"] != policy["packages"] or runtime["python"] != [3, 13]
            or len(packages) != len(policy["packages"]) or sys.platform != "linux"
            or runtime["uid"] != 10001 or os.geteuid() != 10001
            or sources != request["source_sha256"]):
        raise ValueError("R05_RUNTIME_IDENTITY_MISMATCH")
    emit({"kind": "header", "schema": "b-r05-raw-ocr-v1", "request": request, "runtime": runtime})

    with tempfile.TemporaryDirectory(prefix="raw-ocr-", dir="/tmp") as temporary:
        for number in pages:
            with tempfile.TemporaryDirectory(dir=temporary) as page_dir:
                destination = Path(page_dir)
                proc = subprocess.run(
                    [sys.executable, "-I", "-B", str(WORKER), str(pdf), str(number),
                     page_dir, "--raw-only"],
                    cwd="/tmp", stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                    timeout=260, check=False,
                )
                if proc.returncode:
                    raise RuntimeError(f"R05_PAGE_PROCESS_FAILED:{number}:rc={proc.returncode}")
                meta = json.loads((destination / "result.json").read_text("utf-8"))
                if meta.get("status") != "RAW_OCR_COMPLETE":
                    raise RuntimeError(f"R05_PAGE_REJECTED:{number}:{meta.get('reason', 'unknown')}")
                if (meta["page"] != number or meta["pdf_sha256"] != request["pdf_sha256"]
                        or meta["page_count"] != request["page_count"]):
                    raise ValueError("OCR_PAGE_OR_DOCUMENT_IDENTITY_MISMATCH")
                tsv, render = destination / "ocr.tsv", destination / "render.png"
                for file, limit, key in ((tsv, MAX_TSV, "tsv_sha256"),
                                         (render, MAX_RENDER, "render_sha256")):
                    if not 1 <= file.stat().st_size <= limit or digest(file) != meta[key]:
                        raise ValueError(f"R05_PAGE_ARTIFACT_MISMATCH:{key}")
                rendered = render.read_bytes()
                tsv_bytes = tsv.read_bytes()
                if meta.pop("tsv").encode("utf-8") != tsv_bytes:
                    raise ValueError("R05_TSV_PAYLOAD_MISMATCH")
                meta.update(pdf_rotate_deg=meta.pop("rotation"), pdfium_applied_pdf_rotate=True,
                            pixel_orientation_correction_ccw_deg=0, binder_coordinate_rotation_deg=0)
                emit({"kind": "page", "metadata": meta,
                      "render_base64": base64.b64encode(rendered).decode("ascii"),
                      "tsv_base64": base64.b64encode(tsv_bytes).decode("ascii")})
    if pdf.stat().st_size != size or digest(pdf) != request["pdf_sha256"]:
        raise ValueError("PDF_CHANGED_DURING_OCR")
    emit({"kind": "complete", "pages": pages, "ocr_calls": len(pages),
          "elapsed_seconds": round(time.monotonic() - started, 3)})


def preflight_pdfium(pdf, request):
    """Lightweight read-only PDFium page geometry preflight inside hardened R05 container."""
    import pypdfium2 as pdfium
    size = pdf.stat().st_size
    if not 1 <= size <= MAX_BYTES or size != request["pdf_bytes"] or digest(pdf) != request["pdf_sha256"]:
        raise ValueError("PDF_IDENTITY_MISMATCH")
    pages = []
    with pdfium.PdfDocument(str(pdf)) as doc:
        page_count = len(doc)
        if not 1 <= page_count <= 300:
            raise ValueError("PAGE_COUNT_OVER_BUDGET")
        for idx in range(page_count):
            pg = doc[idx]
            try:
                w, h = pg.get_size()
                rot = int(pg.get_rotation()) % 360
                source_w, source_h = (h, w) if rot in (90, 270) else (w, h)
                pages.append({
                    "page_number": idx + 1,
                    "page_rect_pt": [0.0, 0.0, float(source_w), float(source_h)],
                    "rotation": rot,
                    "classification": "IMAGE_SCAN",
                })
            finally:
                pg.close()
    emit({
        "kind": "preflight",
        "schema": "b-r05-pdfium-preflight-v1",
        "status": "OK",
        "file_info": {"sha256": request["pdf_sha256"], "size_bytes": size, "page_count": page_count},
        "pages": pages,
    })


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "--preflight-only":
        pdf_path, request_path = map(Path, sys.argv[2:4])
        preflight_pdfium(pdf_path, json.loads(request_path.read_text("utf-8")))
    else:
        pdf_path, request_path = map(Path, sys.argv[1:3])
        collect(pdf_path, json.loads(request_path.read_text("utf-8")))
