#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""AI CAD Copilot M2-03B: Read-Only PDF Vector Parser.

Extracts multi-page PDF dimensions, rotation, vector geometry (lines, rects,
curves), stroke/fill attributes, selectable text with bounding boxes, and
embedded raster image metadata into a reusable, evidence-indexed JSON structure.

Strictly read-only, deterministic, offline; no OCR; distinguishes PDF paper
coordinates from CAD model coordinates and never infers manufacturing dimensions
without verified scale and context.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from collections import Counter
from pathlib import Path
from typing import Any

SCHEMA_VERSION = "1.0.0"
REPRESENTATION_VERSION = "drawing_pdf_v1"
PT_TO_MM = 25.4 / 72.0


def _r4(value: float | int | None) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    f = float(value)
    if not math.isfinite(f):
        return None
    return round(f, 4)


def _pt_to_mm(value: float | int | None) -> float | None:
    v = _r4(value)
    if v is None:
        return None
    return round(v * PT_TO_MM, 4)


def _normalize_color(color: Any) -> list[float] | None:
    if color is None:
        return None
    if isinstance(color, (int, float)) and not isinstance(color, bool):
        return [_r4(color)]
    if isinstance(color, (list, tuple)):
        out = []
        for c in color:
            if isinstance(c, (int, float)) and not isinstance(c, bool) and math.isfinite(float(c)):
                out.append(round(float(c), 4))
        return out if out else None
    return None


def _normalize_dash(dash: Any) -> dict[str, Any] | None:
    if dash is None:
        return None
    if isinstance(dash, (list, tuple)) and len(dash) == 2 and isinstance(dash[0], (list, tuple)):
        pattern = [_r4(x) for x in dash[0] if isinstance(x, (int, float)) and not isinstance(x, bool)]
        phase = _r4(dash[1]) if isinstance(dash[1], (int, float)) and not isinstance(dash[1], bool) else 0.0
        if not pattern:
            return None
        return {"pattern_pt": pattern, "phase_pt": phase}
    if isinstance(dash, (list, tuple)):
        pattern = [_r4(x) for x in dash if isinstance(x, (int, float)) and not isinstance(x, bool)]
        return {"pattern_pt": pattern, "phase_pt": 0.0} if pattern else None
    return None


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _make_bbox(x0: float, top: float, x1: float, bottom: float) -> tuple[dict[str, list[float]], dict[str, list[float]], list[float]]:
    mn_x = min(float(x0), float(x1))
    mx_x = max(float(x0), float(x1))
    mn_y = min(float(top), float(bottom))
    mx_y = max(float(top), float(bottom))
    bbox_pt_list = [_r4(mn_x), _r4(mn_y), _r4(mx_x), _r4(mx_y)]
    bbox_pt = {"min": [bbox_pt_list[0], bbox_pt_list[1]], "max": [bbox_pt_list[2], bbox_pt_list[3]]}
    bbox_mm = {
        "min": [_pt_to_mm(mn_x), _pt_to_mm(mn_y)],
        "max": [_pt_to_mm(mx_x), _pt_to_mm(mx_y)],
    }
    return bbox_pt, bbox_mm, bbox_pt_list


def _classify_page(vector_count: int, text_count: int, raster_count: int) -> str:
    has_vector_or_text = (vector_count > 0) or (text_count > 0)
    has_raster = raster_count > 0
    if has_vector_or_text and has_raster:
        return "mixed"
    if has_vector_or_text:
        return "vector"
    if has_raster:
        return "raster"
    return "empty"


def _classify_document(page_kinds: list[str]) -> str:
    non_empty = {k for k in page_kinds if k != "empty"}
    if not non_empty:
        return "empty"
    if len(non_empty) == 1:
        return next(iter(non_empty))
    return "mixed"


def _extract_vector_attributes(item: dict[str, Any]) -> dict[str, Any]:
    lw_pt = _r4(item.get("linewidth"))
    return {
        "stroke": bool(item.get("stroke", False)),
        "fill": bool(item.get("fill", False)),
        "linewidth_pt": lw_pt,
        "linewidth_mm_paper": _pt_to_mm(lw_pt),
        "stroking_color": _normalize_color(item.get("stroking_color")),
        "non_stroking_color": _normalize_color(item.get("non_stroking_color")),
        "dash": _normalize_dash(item.get("dash")),
    }


def parse_pdf(pdf_path: str | Path) -> dict[str, Any]:
    """Parse a PDF file read-only into a structured drawing representation."""
    path = Path(pdf_path)
    if not path.exists() or not path.is_file():
        raise FileNotFoundError(f"PDF file not found: {path}")
    if path.suffix.lower() != ".pdf":
        raise ValueError(f"Expected a .pdf file, got: {path.name}")

    try:
        import pdfplumber  # type: ignore
    except ImportError as exc:
        raise RuntimeError(
            "PDF backend 'pdfplumber' is not installed in the active Python environment."
        ) from exc

    file_size = path.stat().st_size
    file_sha256 = _sha256_file(path)

    pages_summary: list[dict[str, Any]] = []
    all_objects: list[dict[str, Any]] = []

    with pdfplumber.open(str(path)) as pdf:
        page_count = len(pdf.pages)
        for page_index, page in enumerate(pdf.pages, start=1):
            page_ref = f"page:{page_index}"
            rotation_deg = int(getattr(page, "rotation", 0) or 0) % 360
            width_pt = _r4(page.width)
            height_pt = _r4(page.height)

            mediabox = [_r4(v) for v in page.mediabox] if getattr(page, "mediabox", None) else None
            cropbox = [_r4(v) for v in page.cropbox] if getattr(page, "cropbox", None) else None

            vec_idx = 0
            txt_idx = 0
            img_idx = 0

            # 1. Vector lines
            for line in page.lines or []:
                vec_idx += 1
                obj_id = f"p{page_index:03d}_v{vec_idx:05d}"
                x0, top, x1, bottom = float(line["x0"]), float(line["top"]), float(line["x1"]), float(line["bottom"])
                pts = line.get("pts")
                if isinstance(pts, (list, tuple)) and len(pts) >= 2:
                    sx, sy = float(pts[0][0]), float(pts[0][1])
                    ex, ey = float(pts[-1][0]), float(pts[-1][1])
                else:
                    sx, sy, ex, ey = x0, top, x1, bottom
                length_pt = math.hypot(ex - sx, ey - sy)
                bbox_pt, bbox_mm, bbox_pt_list = _make_bbox(x0, top, x1, bottom)
                all_objects.append({
                    "object_id": obj_id,
                    "page_number": page_index,
                    "page_ref": page_ref,
                    "kind": "vector_line",
                    "bbox_pt": bbox_pt,
                    "bbox_mm_paper": bbox_mm,
                    "geometry": {
                        "start_pt": [_r4(sx), _r4(sy)],
                        "end_pt": [_r4(ex), _r4(ey)],
                        "length_pt": _r4(length_pt),
                        "length_mm_paper": _pt_to_mm(length_pt),
                    },
                    "attributes": _extract_vector_attributes(line),
                    "evidence": {
                        "source_type": "pdf",
                        "page_number": page_index,
                        "page_ref": page_ref,
                        "object_id": obj_id,
                        "bbox_pt": bbox_pt_list,
                        "rotation_deg": rotation_deg,
                    },
                })

            # 2. Vector rectangles
            for rect in page.rects or []:
                vec_idx += 1
                obj_id = f"p{page_index:03d}_v{vec_idx:05d}"
                x0, top, x1, bottom = float(rect["x0"]), float(rect["top"]), float(rect["x1"]), float(rect["bottom"])
                rw = abs(x1 - x0)
                rh = abs(bottom - top)
                bbox_pt, bbox_mm, bbox_pt_list = _make_bbox(x0, top, x1, bottom)
                all_objects.append({
                    "object_id": obj_id,
                    "page_number": page_index,
                    "page_ref": page_ref,
                    "kind": "vector_rect",
                    "bbox_pt": bbox_pt,
                    "bbox_mm_paper": bbox_mm,
                    "geometry": {
                        "width_pt": _r4(rw),
                        "height_pt": _r4(rh),
                        "width_mm_paper": _pt_to_mm(rw),
                        "height_mm_paper": _pt_to_mm(rh),
                    },
                    "attributes": _extract_vector_attributes(rect),
                    "evidence": {
                        "source_type": "pdf",
                        "page_number": page_index,
                        "page_ref": page_ref,
                        "object_id": obj_id,
                        "bbox_pt": bbox_pt_list,
                        "rotation_deg": rotation_deg,
                    },
                })

            # 3. Vector curves / polylines
            for curve in page.curves or []:
                vec_idx += 1
                obj_id = f"p{page_index:03d}_v{vec_idx:05d}"
                x0, top, x1, bottom = float(curve["x0"]), float(curve["top"]), float(curve["x1"]), float(curve["bottom"])
                raw_pts = curve.get("pts") or []
                norm_pts = [[_r4(p[0]), _r4(p[1])] for p in raw_pts if isinstance(p, (list, tuple)) and len(p) >= 2]
                is_closed = len(norm_pts) >= 3 and norm_pts[0] == norm_pts[-1]
                bbox_pt, bbox_mm, bbox_pt_list = _make_bbox(x0, top, x1, bottom)
                all_objects.append({
                    "object_id": obj_id,
                    "page_number": page_index,
                    "page_ref": page_ref,
                    "kind": "vector_curve",
                    "bbox_pt": bbox_pt,
                    "bbox_mm_paper": bbox_mm,
                    "geometry": {
                        "point_count": len(norm_pts),
                        "pts_pt": norm_pts,
                        "is_closed": is_closed,
                    },
                    "attributes": _extract_vector_attributes(curve),
                    "evidence": {
                        "source_type": "pdf",
                        "page_number": page_index,
                        "page_ref": page_ref,
                        "object_id": obj_id,
                        "bbox_pt": bbox_pt_list,
                        "rotation_deg": rotation_deg,
                    },
                })

            # 4. Selectable text with bounding boxes
            words = page.extract_words(
                keep_blank_chars=False,
                use_text_flow=False,
                extra_attrs=["fontname", "size"],
            ) or []
            for word in words:
                text_val = str(word.get("text", "")).strip()
                if not text_val:
                    continue
                txt_idx += 1
                obj_id = f"p{page_index:03d}_t{txt_idx:05d}"
                x0, top, x1, bottom = float(word["x0"]), float(word["top"]), float(word["x1"]), float(word["bottom"])
                bbox_pt, bbox_mm, bbox_pt_list = _make_bbox(x0, top, x1, bottom)
                all_objects.append({
                    "object_id": obj_id,
                    "page_number": page_index,
                    "page_ref": page_ref,
                    "kind": "text",
                    "bbox_pt": bbox_pt,
                    "bbox_mm_paper": bbox_mm,
                    "geometry": {
                        "text": text_val,
                        "upright": bool(word.get("upright", True)),
                    },
                    "attributes": {
                        "fontname": word.get("fontname"),
                        "size_pt": _r4(word.get("size")),
                    },
                    "evidence": {
                        "source_type": "pdf",
                        "page_number": page_index,
                        "page_ref": page_ref,
                        "object_id": obj_id,
                        "bbox_pt": bbox_pt_list,
                        "rotation_deg": rotation_deg,
                    },
                })

            # 5. Embedded raster images
            for img in page.images or []:
                img_idx += 1
                obj_id = f"p{page_index:03d}_i{img_idx:05d}"
                x0, top, x1, bottom = float(img["x0"]), float(img["top"]), float(img["x1"]), float(img["bottom"])
                bbox_pt, bbox_mm, bbox_pt_list = _make_bbox(x0, top, x1, bottom)
                srcsize = img.get("srcsize")
                w_px = int(srcsize[0]) if isinstance(srcsize, (list, tuple)) and len(srcsize) >= 2 and srcsize[0] else None
                h_px = int(srcsize[1]) if isinstance(srcsize, (list, tuple)) and len(srcsize) >= 2 and srcsize[1] else None
                all_objects.append({
                    "object_id": obj_id,
                    "page_number": page_index,
                    "page_ref": page_ref,
                    "kind": "raster_image",
                    "bbox_pt": bbox_pt,
                    "bbox_mm_paper": bbox_mm,
                    "geometry": {
                        "width_pt": _r4(abs(x1 - x0)),
                        "height_pt": _r4(abs(bottom - top)),
                        "width_px": w_px,
                        "height_px": h_px,
                    },
                    "attributes": {
                        "colorspace": str(img.get("colorspace")) if img.get("colorspace") is not None else None,
                        "bits": img.get("bits"),
                    },
                    "evidence": {
                        "source_type": "pdf",
                        "page_number": page_index,
                        "page_ref": page_ref,
                        "object_id": obj_id,
                        "bbox_pt": bbox_pt_list,
                        "rotation_deg": rotation_deg,
                    },
                })

            page_kind = _classify_page(vec_idx, txt_idx, img_idx)
            pages_summary.append({
                "page_number": page_index,
                "page_ref": page_ref,
                "rotation_deg": rotation_deg,
                "width_pt": width_pt,
                "height_pt": height_pt,
                "width_mm_paper": _pt_to_mm(width_pt),
                "height_mm_paper": _pt_to_mm(height_pt),
                "mediabox_pt": mediabox,
                "cropbox_pt": cropbox,
                "classification": page_kind,
                "observable_flags": {
                    "has_vector_geometry": vec_idx > 0,
                    "has_selectable_text": txt_idx > 0,
                    "has_raster_images": img_idx > 0,
                },
                "counts": {
                    "vector_objects": vec_idx,
                    "text_objects": txt_idx,
                    "raster_images": img_idx,
                    "total_objects": vec_idx + txt_idx + img_idx,
                },
            })

    page_kinds = [p["classification"] for p in pages_summary]
    doc_kind = _classify_document(page_kinds)
    kind_counts = dict(sorted(Counter(o["kind"] for o in all_objects).items()))

    return {
        "schema_version": SCHEMA_VERSION,
        "representation": REPRESENTATION_VERSION,
        "source": {
            "file_name": path.name,
            "file_size_bytes": file_size,
            "sha256": file_sha256,
            "format": "PDF",
            "page_count": page_count,
            "parser_backend": "pdfplumber",
            "parser_backend_version": getattr(pdfplumber, "__version__", "unknown"),
        },
        "coordinate_system": {
            "space": "pdf_paper_space",
            "origin": "top_left_upright_page",
            "x_axis": "right",
            "y_axis": "down",
            "rotation_normalized": True,
            "raw_unit": "pt",
            "normalized_unit": "mm_paper",
            "pt_to_mm_factor": round(PT_TO_MM, 8),
            "scale_to_cad_model_known": False,
            "note": (
                "Coordinates are normalized to upright PDF paper space (pt and paper mm). "
                "They are NOT CAD model coordinates and must NOT be converted into manufacturing "
                "dimensions without verified drawing scale and engineering context."
            ),
        },
        "document_classification": {
            "kind": doc_kind,
            "page_counts_by_kind": dict(sorted(Counter(page_kinds).items())),
            "object_counts_by_kind": kind_counts,
            "total_objects": len(all_objects),
        },
        "pages": pages_summary,
        "objects": all_objects,
        "limitations": [
            "PDF paper coordinates are distinct from CAD model coordinates; distances are paper measurements, NOT manufacturing dimensions.",
            "No OCR is performed; raster-only pages report raster_image metadata without text recognition.",
            "Vector/raster/mixed classification reflects observable PDF stream objects only.",
            "Stroke width, color, and dash attributes are raw PDF drawing properties and do not imply engineering function.",
        ],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="AI CAD Copilot M2-03B: Read-Only PDF Vector Parser."
    )
    parser.add_argument("input_pdf", type=Path, help="Path to source .pdf drawing")
    parser.add_argument("--out", type=Path, default=None, help="Output path for .json report (must not exist)")
    args = parser.parse_args(argv)

    in_path = args.input_pdf
    out_path = args.out or (in_path.parent / f"{in_path.stem}_pdf_report.json")
    if out_path.suffix.lower() != ".json":
        print("LỖI: Tệp đầu ra bắt buộc phải có phần mở rộng .json.", file=sys.stderr)
        return 2
    if in_path.resolve() == out_path.resolve() or out_path.exists():
        print("LỖI: Không được ghi đè tệp đầu vào hoặc tệp đã tồn tại.", file=sys.stderr)
        return 2
    try:
        report = parse_pdf(in_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        with out_path.open("x", encoding="utf-8") as stream:
            stream.write(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    except FileExistsError:
        print("LỖI: Tệp đầu ra đã tồn tại (từ chối ghi đè).", file=sys.stderr)
        return 2
    except (FileNotFoundError, OSError, ValueError, RuntimeError) as exc:
        print(f"LỖI: {exc}", file=sys.stderr)
        return 1

    cls = report["document_classification"]
    print(
        f"THÀNH CÔNG — {report['source']['page_count']} trang, "
        f"{cls['total_objects']} đối tượng, phân loại={cls['kind']}."
    )
    print(f"Kết quả: {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
