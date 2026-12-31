"""Host-side transport validation for R05 OCR evidence and Unified R02."""
import base64
import csv
import hashlib
import io
import json
import math
from pathlib import Path
import re
import struct
import zlib

MAX_PDF_BYTES = 12_000_000
MAX_PAGES = 9
MAX_LINE = 19_000_000
MAX_RENDER = 12_000_000
MAX_TSV = 2_000_000
TSV_COLUMNS = ("level", "page_num", "block_num", "par_num", "line_num", "word_num",
               "left", "top", "width", "height", "conf", "text")
RUNTIME_DIR = Path(__file__).resolve().parents[1] / "bridge_runtime"
RUNTIME_FILES = ("collect_ocr.py", "page_ocr.py", "requirements-linux-x86_64-cp313.lock",
                 "r05_policy.json")


def sha(data):
    return hashlib.sha256(data).hexdigest()


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def policy():
    return json.loads((RUNTIME_DIR / "r05_policy.json").read_text("utf-8"))


def png_dimensions(data):
    check(data[:8] == b"\x89PNG\r\n\x1a\n", "INVALID_RENDER_PNG")
    offset = 8
    dimensions = None
    has_image_data = False
    while offset + 12 <= len(data):
        size, kind = struct.unpack_from(">I4s", data, offset)
        end = offset + 8 + size
        check(end + 4 <= len(data), "INVALID_RENDER_PNG")
        chunk = data[offset + 4:end]
        check(zlib.crc32(chunk) == struct.unpack_from(">I", data, end)[0],
              "INVALID_RENDER_PNG_CRC")
        if dimensions is None:
            check(kind == b"IHDR" and size == 13, "INVALID_RENDER_PNG_HEADER")
            dimensions = list(struct.unpack_from(">II", data, offset + 8))
        elif kind == b"IDAT":
            has_image_data = True
        elif kind == b"IEND":
            check(size == 0 and has_image_data and end + 4 == len(data), "INVALID_RENDER_PNG_END")
            return dimensions
        offset = end + 4
    raise ValueError("INCOMPLETE_RENDER_PNG")


def validate_tsv(data, width, height):
    rows = csv.DictReader(io.StringIO(data.decode("utf-8"), newline=""), delimiter="\t", quoting=csv.QUOTE_NONE)
    check(tuple(rows.fieldnames or ()) == TSV_COLUMNS, "INVALID_TSV_COLUMNS")
    bounds = []
    for row in rows:
        check(row["page_num"] == "1", "INVALID_TSV_SINGLE_PAGE")
        if row["level"] == "1":
            bounds.append([int(row[key]) for key in ("left", "top", "width", "height")])
        elif row["level"] == "5":
            x, y, w, h = (int(row[key]) for key in ("left", "top", "width", "height"))
            conf = float(row["conf"])
            check(0 <= x <= x + w <= width and 0 <= y <= y + h <= height
                  and math.isfinite(conf) and 0 <= conf <= 100, "INVALID_TSV_WORD_GEOMETRY")
    check(bounds == [[0, 0, width, height]], "TSV_RENDER_DIMENSIONS_MISMATCH")


def rect_dimensions(rect):
    check(isinstance(rect, list) and len(rect) == 4 and
          all(type(v) in (int, float) and math.isfinite(v) for v in rect),
          "MISSING_OR_INVALID_PAGE_RECT")
    dims = [rect[2] - rect[0], rect[3] - rect[1]]
    check(min(dims) > 0, "INVALID_PAGE_RECT")
    return dims


def validate_page(meta, tsv, render, source_page, pdf_hash, page_count, runtime_policy, *,
                  historical=False):
    check(meta.get("page") == source_page["page_number"] and type(meta["page"]) is int,
          "OCR_PAGE_IDENTITY_MISMATCH")
    if not historical:
        check(meta.get("pdf_sha256") == pdf_hash and meta.get("page_count") == page_count,
              "OCR_PDF_IDENTITY_MISMATCH")
        check(meta.get("status") == "RAW_OCR_COMPLETE" and
              meta.get("verification") == "NOT_PERFORMED" and
              not ({"candidates", "binder_sha256"} & meta.keys()), "OCR_RAW_ONLY_CONTRACT_VIOLATION")
    for field, expected in runtime_policy["ocr"].items():
        if historical and field in {"dpi", "renderer", "ocr_args"}:
            continue
        check(meta.get(field) == expected, f"R05_PAGE_RUNTIME_MISMATCH:{field}")
    rotation = meta.get("pdf_rotate_deg")
    pixel_rotation = meta.get("pixel_orientation_correction_ccw_deg")
    binder_rotation = meta.get("binder_coordinate_rotation_deg")
    check(type(rotation) is int and rotation in (0, 90, 180, 270)
          and type(source_page.get("rotation")) is int
          and source_page["rotation"] % 360 == rotation
          and type(pixel_rotation) is int and pixel_rotation in (0, 90, 180, 270)
          and (historical or pixel_rotation == 0)
          and meta.get("pdfium_applied_pdf_rotate") is True
          and type(binder_rotation) is int and binder_rotation == 0,
          "OCR_ROTATION_MISMATCH")
    expected_rect = rect_dimensions(source_page["page_rect_pt"])
    if rotation in (90, 270):
        expected_rect.reverse()
    actual_rect = rect_dimensions(meta.get("page_rect_pt"))
    check(all(abs(a - b) <= 0.05 for a, b in zip(actual_rect, expected_rect)),
          "PDFIUM_PREFLIGHT_PAGE_RECT_MISMATCH")
    render_rect = actual_rect[::-1] if pixel_rotation in (90, 270) else actual_rect
    size = meta.get("render_dimensions")
    check(isinstance(size, list) and len(size) == 2 and
          all(type(i) is int and i > 0 for i in size) and size[0] * size[1] <= 12_000_000
          and all(abs(i - v * 300 / 72) <= 2 for i, v in zip(size, render_rect)),
          "INVALID_RENDER_DIMENSIONS")
    check(0 < len(tsv) <= MAX_TSV and sha(tsv) == meta.get("tsv_sha256"), "TSV_HASH_MISMATCH")
    validate_tsv(tsv, *size)
    check(re.fullmatch(r"[0-9a-f]{64}", meta.get("render_sha256") or ""),
          "MISSING_RENDER_HASH")
    if historical:
        check(render is None, "HISTORICAL_RENDER_ASSERTION_INVALID")
    else:
        check(render is not None and 0 < len(render) <= MAX_RENDER
              and sha(render) == meta["render_sha256"], "RENDER_HASH_MISMATCH")
        check(png_dimensions(render) == size, "PNG_RENDER_DIMENSIONS_MISMATCH")


def frame(stream):
    line = stream.readline(MAX_LINE + 1)
    check(0 < len(line) <= MAX_LINE and line.endswith(b"\n"), "MISSING_OR_OVERSIZE_OCR_FRAME")
    record = json.loads(line)
    check(isinstance(record, dict), "INVALID_OCR_FRAME")
    return record


def unpack(stream, request, preflight, runtime_policy, target, *, mode):
    # Mode comes from the caller's control path. A stdout bundle cannot assign it.
    check(mode in {"STORED_TSV_REPLAY", "NEW_OCR_EXECUTION"}, "INVALID_OCR_MODE")
    header = frame(stream)
    check(header.get("kind") == "header" and header.get("schema") == "b-r05-raw-ocr-v1"
          and header.get("request") == request, "OCR_HEADER_IDENTITY_MISMATCH")
    runtime = header.get("runtime") or {}
    check(runtime.get("packages") == runtime_policy["packages"] and runtime.get("python") == [3, 13]
          and runtime.get("platform") == "linux" and runtime.get("uid") == runtime_policy["uid"]
          and runtime.get("source_sha256") == request["source_sha256"],
          "R05_RUNTIME_PROVENANCE_MISMATCH")
    expected_pages = request["pages"]
    check(all(type(n) is int for n in expected_pages) and
          len(expected_pages) == len(set(expected_pages)), "DUPLICATE_REQUEST_PAGE")
    source_pages = {int(p["page_number"]): p for p in preflight["pages"]}
    entries, seen = [], set()
    for number in expected_pages:
        record = frame(stream)
        check(record.get("kind") == "page", "MISSING_OCR_PAGE_FRAME")
        meta = record.get("metadata") or {}
        check(type(meta.get("page")) is int, "MISSING_OCR_PAGE_IDENTITY")
        check(meta["page"] not in seen, "DUPLICATE_OCR_PAGE")
        check(meta["page"] == number, "UNEXPECTED_OCR_PAGE")
        seen.add(number)
        tsv = base64.b64decode(record["tsv_base64"], validate=True)
        render = base64.b64decode(record["render_base64"], validate=True)
        validate_page(meta, tsv, render, source_pages[number], request["pdf_sha256"],
                      request["page_count"], runtime_policy)
        stem = f"page_{number:03d}"
        tsv_name, render_name = stem + ".tsv", stem + ".png"
        (target / tsv_name).write_bytes(tsv)
        (target / render_name).write_bytes(render)
        entries.append({**meta, "tsv_file": tsv_name, "render_file": render_name,
                        "render_validation": "SHA256_AND_PNG_DIMENSIONS_MATCH"})
    footer = frame(stream)
    elapsed = footer.get("elapsed_seconds")
    check(footer.get("kind") == "complete" and footer.get("pages") == expected_pages
          and type(footer.get("ocr_calls")) is int and footer["ocr_calls"] == len(entries)
          and type(elapsed) in (int, float) and math.isfinite(elapsed) and elapsed >= 0
          and not stream.read(1), "OCR_INCOMPLETE_OR_EXTRA_OUTPUT")
    manifest = {"schema": "b-r05-raw-ocr-manifest-r03-v1",
                "pdf_sha256": request["pdf_sha256"], "pdf_bytes": request["pdf_bytes"],
                "page_count": request["page_count"], "pages": entries,
                "ocr_mode": mode,
                "new_ocr_calls": len(entries) if mode == "NEW_OCR_EXECUTION" else 0,
                "recorded_ocr_calls": footer["ocr_calls"], "recorded_elapsed_seconds": elapsed,
                "runtime": {**runtime, "image_id": request["image_id"],
                            "image_identity_source": ("LOCAL_DOCKER_INSPECT"
                                if mode == "NEW_OCR_EXECUTION" else "STORED_BUNDLE_HEADER")}}
    payload = (json.dumps(manifest, ensure_ascii=True, indent=2) + "\n").encode("utf-8")
    (target / "manifest.json").write_bytes(payload)
    return manifest, sha(payload)
