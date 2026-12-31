#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""AI CAD Copilot M0: read-only DXF inventory and evidence-backed preflight.

Runs OFFLINE. It does not call an LLM and NEVER writes the source DXF.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

try:
    import ezdxf
    from ezdxf import bbox
    from ezdxf.math import bulge_to_arc
except ImportError:
    print("Chưa cài ezdxf. Chạy: python -m pip install -r requirements.txt", file=sys.stderr)
    sys.exit(3)

DIMENSION_TYPE_MAP = {
    0: ("linear", "linear_model_units"),
    1: ("aligned", "linear_model_units"),
    2: ("angular_2line", "angular_degrees"),
    3: ("diameter", "linear_model_units"),
    4: ("radius", "linear_model_units"),
    5: ("angular_3point", "angular_degrees"),
    6: ("ordinate", "ordinate_coordinate"),
}
_NUMERIC_OVERRIDE_RE = re.compile(r"^[+-]?(?:\d+(?:\.\d+)?|\.\d+)$")

VERSION = "0.1.0"
SUPPORTED_BBOX = {
    "LINE", "ARC", "CIRCLE", "LWPOLYLINE", "POLYLINE", "POINT",
    "ELLIPSE", "SPLINE", "SOLID", "TRACE", "3DFACE", "INSERT",
    "TEXT", "MTEXT", "HATCH", "DIMENSION",
}


def sha256(path: Path) -> str:
    value = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            value.update(block)
    return value.hexdigest()


def vec(value):
    try:
        return [float(value[0]), float(value[1]), float(value[2]) if len(value) > 2 else 0.0]
    except (TypeError, ValueError, IndexError, KeyError):
        return None


def entity_bbox(ent):
    if ent.dxftype() not in SUPPORTED_BBOX:
        return None
    try:
        b = bbox.extents([ent], fast=True)
        if b.has_data:
            return {"min": vec(b.extmin), "max": vec(b.extmax)}
    except (ValueError, TypeError, KeyError, ArithmeticError, AttributeError):
        pass
    return None


def _classify_dim_text(raw_text: str) -> str:
    if raw_text in ("", "<>"):
        return "AUTOMATIC"
    if raw_text.strip() == "":
        return "SUPPRESSED"
    if _NUMERIC_OVERRIDE_RE.fullmatch(raw_text.strip()):
        return "NUMERIC_LITERAL_OVERRIDE"
    return "LITERAL_OVERRIDE"


def _extract_dimension_data(ent, result: dict) -> None:
    dxf = ent.dxf
    raw_dimtype = int(dxf.get("dimtype", 0))
    dimtype_norm = raw_dimtype & 7
    type_name, meas_sem = DIMENSION_TYPE_MAP.get(dimtype_norm, ("unknown", "unknown"))
    raw_text = str(dxf.get("text", ""))
    text_status = _classify_dim_text(raw_text)

    # Keep legacy M0 fields intact
    result["dimtype"] = dimtype_norm
    result["dimstyle"] = str(dxf.get("dimstyle", ""))
    result["text_preview"] = raw_text[:250]

    # Additive M2-04 native dimension metadata
    defpoints = {}
    for dp_key in ("defpoint", "defpoint2", "defpoint3", "defpoint4", "defpoint5"):
        if dxf.hasattr(dp_key):
            pt = vec(dxf.get(dp_key))
            if pt is not None and all(math.isfinite(c) for c in pt):
                defpoints[dp_key] = pt

    native_measurement = None
    measurement_error = None
    try:
        m = ent.get_measurement()
        if isinstance(m, (int, float)) and not isinstance(m, bool) and math.isfinite(float(m)):
            native_measurement = float(m)
        else:
            measurement_error = "non_finite_or_unsupported_measurement"
    except (ValueError, TypeError, KeyError, AttributeError, ArithmeticError, ezdxf.DXFError) as exc:
        measurement_error = f"{type(exc).__name__}: {exc}"

    effective_style = {}
    style_resolved = False
    try:
        style_ov = ent.override()
        for sk in ("dimlfac", "dimpost", "dimlunit", "dimalt", "dimrnd", "dimtol", "dimlim"):
            val = style_ov.get(sk, style_ov.dimstyle.dxf.get_default(sk) if style_ov.dimstyle is not None else None)
            if isinstance(val, (int, float, str, bool)) or val is None:
                effective_style[sk] = val
        style_resolved = True
    except (ValueError, TypeError, KeyError, AttributeError, ezdxf.DXFError):
        effective_style = {}

    angle_deg = None
    if dxf.hasattr("angle"):
        try:
            ang = float(dxf.get("angle"))
            if math.isfinite(ang):
                angle_deg = ang
        except (TypeError, ValueError):
            pass

    result["dimension_data"] = {
        "raw_dimtype": raw_dimtype,
        "dimension_type_name": type_name,
        "raw_text": raw_text,
        "text_override_status": text_status,
        "definition_points": defpoints,
        "angle_deg": angle_deg,
        "extrusion": vec(dxf.get("extrusion", (0.0, 0.0, 1.0))),
        "native_measurement": native_measurement,
        "measurement_semantics": meas_sem,
        "measurement_error": measurement_error,
        "effective_style": effective_style if style_resolved else None,
        "displayed_value_verified": False,
        "independent_expected_verified": False,
        "explicit_object_references": [],
    }


def _extract_lwpolyline_geometry(ent, result: dict) -> None:
    dxf = ent.dxf
    try:
        raw_pts = list(ent.get_points("xyseb"))
    except (TypeError, AttributeError, ValueError):
        return
    result["vertices_count"] = len(raw_pts)
    closed = bool(getattr(ent, "closed", False))
    elevation = float(dxf.get("elevation", 0.0))
    extrusion = vec(dxf.get("extrusion", (0.0, 0.0, 1.0)))
    ocs = ent.ocs()

    vertices = []
    vertices_wcs = []
    for pt in raw_pts:
        x, y, sw, ew, bulge = float(pt[0]), float(pt[1]), float(pt[2]), float(pt[3]), float(pt[4])
        vertices.append([x, y, sw, ew, bulge])
        try:
            vertices_wcs.append(vec(ocs.to_wcs((x, y, elevation))))
        except (ValueError, TypeError, AttributeError):
            vertices_wcs.append(None)

    segments = []
    n_v = len(vertices)
    pair_count = n_v if (closed and n_v >= 2) else max(0, n_v - 1)
    for i in range(pair_count):
        j = (i + 1) % n_v
        x0, y0, _, _, bulge = vertices[i]
        x1, y1, _, _, _ = vertices[j]
        p0_wcs = vertices_wcs[i]
        p1_wcs = vertices_wcs[j]
        chord = math.hypot(x1 - x0, y1 - y0)
        if chord <= 1e-12:
            segments.append({
                "index": i,
                "type": "degenerate",
                "start_wcs": p0_wcs,
                "end_wcs": p1_wcs,
                "bulge": bulge,
                "length": 0.0,
                "degenerate": True,
            })
            continue
        if abs(bulge) <= 1e-12:
            segments.append({
                "index": i,
                "type": "straight",
                "start_wcs": p0_wcs,
                "end_wcs": p1_wcs,
                "bulge": 0.0,
                "length": round(chord, 8),
                "degenerate": False,
            })
        else:
            try:
                center_2d, start_ang_rad, end_ang_rad, radius = bulge_to_arc((x0, y0), (x1, y1), bulge)
                center_wcs = vec(ocs.to_wcs((float(center_2d[0]), float(center_2d[1]), elevation)))
                # Sweep angle magnitude from bulge: theta = 4 * atan(|bulge|)
                sweep_deg = math.degrees(4.0 * math.atan(abs(bulge)))
                arc_len = abs(float(radius)) * math.radians(sweep_deg)
                segments.append({
                    "index": i,
                    "type": "bulge_arc",
                    "start_wcs": p0_wcs,
                    "end_wcs": p1_wcs,
                    "bulge": bulge,
                    "center_wcs": center_wcs,
                    "radius": round(abs(float(radius)), 8),
                    "start_angle_deg": round(math.degrees(float(start_ang_rad)) % 360.0, 6),
                    "end_angle_deg": round(math.degrees(float(end_ang_rad)) % 360.0, 6),
                    "sweep_angle_deg": round(sweep_deg, 6),
                    "arc_length": round(arc_len, 8),
                    "degenerate": False,
                })
            except (ValueError, TypeError, ZeroDivisionError, ArithmeticError):
                segments.append({
                    "index": i,
                    "type": "bulge_arc_invalid",
                    "start_wcs": p0_wcs,
                    "end_wcs": p1_wcs,
                    "bulge": bulge,
                    "degenerate": True,
                })

    result["geometry"] = {
        "closed": closed,
        "elevation": elevation,
        "extrusion": extrusion,
        "coordinate_system": "WCS_FROM_OCS",
        "vertices": vertices,
        "vertices_wcs": vertices_wcs,
        "segments": segments,
    }


def add_geometry(ent, result):
    typ = ent.dxftype()
    dxf = ent.dxf
    if typ == "LINE":
        result["geometry"] = {"start": vec(dxf.start), "end": vec(dxf.end)}
    elif typ in {"CIRCLE", "ARC"}:
        geom = {"center": vec(dxf.center), "radius": float(dxf.radius)}
        try:
            geom["center_wcs"] = vec(ent.ocs().to_wcs(dxf.center))
        except (ValueError, TypeError, AttributeError):
            geom["center_wcs"] = None
        geom["extrusion"] = vec(dxf.get("extrusion", (0.0, 0.0, 1.0)))
        result["geometry"] = geom
        if typ == "ARC":
            s_ang = float(dxf.start_angle)
            e_ang = float(dxf.end_angle)
            sweep_deg = (e_ang - s_ang) % 360.0
            if sweep_deg == 0.0 and s_ang != e_ang:
                sweep_deg = 360.0
            rad = float(dxf.radius)
            arc_len = abs(rad) * math.radians(sweep_deg) if math.isfinite(rad) and rad > 0 else None
            try:
                sp_wcs = vec(ent.start_point)
                ep_wcs = vec(ent.end_point)
            except (ValueError, TypeError, AttributeError):
                sp_wcs = ep_wcs = None
            result["geometry"].update({
                "start_angle_deg": s_ang,
                "end_angle_deg": e_ang,
                "sweep_angle_deg": round(sweep_deg, 6),
                "arc_length": round(arc_len, 8) if arc_len is not None else None,
                "start_point_wcs": sp_wcs,
                "end_point_wcs": ep_wcs,
                "coordinate_system": "WCS_FROM_OCS",
            })
    elif typ in {"TEXT", "MTEXT"}:
        raw = dxf.get("text", "") if typ == "TEXT" else ent.text
        result["text_preview"] = str(raw)[:250]
        result["insert"] = vec(dxf.get("insert", (0, 0, 0)))
    elif typ == "INSERT":
        result["block_name"] = dxf.get("name", "")
        result["insert"] = vec(dxf.get("insert", (0, 0, 0)))
    elif typ == "DIMENSION":
        _extract_dimension_data(ent, result)
    elif typ == "LWPOLYLINE":
        _extract_lwpolyline_geometry(ent, result)
    elif typ == "POLYLINE":
        try:
            result["vertices_count"] = len(ent.vertices)
        except (TypeError, AttributeError):
            pass


def entity_data(ent, layout_name):
    d = ent.dxf
    data = {
        "handle": str(d.get("handle", "")),
        "layout": layout_name,
        "type": ent.dxftype(),
        "layer": str(d.get("layer", "0")),
        "linetype": str(d.get("linetype", "BYLAYER")),
        "lineweight": int(d.get("lineweight", -1)),
        "color_index": int(d.get("color", 256)),
        "bbox": entity_bbox(ent),
    }
    add_geometry(ent, data)
    return data


def key_point(point, decimals=6):
    return tuple(round(float(value), decimals) for value in point)


def find_issues(entities, block_names):
    """Only flag testable anomalies/candidates, never infer visible/hidden semantics."""
    issues = []
    lines_by_key = defaultdict(list)
    for ent in entities:
        if ent["type"] == "LINE":
            g = ent.get("geometry", {})
            if g.get("start") is not None and g.get("end") is not None:
                # Same segment, including reversed endpoints, same drawing layout.
                endpoints = sorted((key_point(g["start"]), key_point(g["end"])))
                key = (ent["layout"], tuple(endpoints))
                lines_by_key[key].append(ent)
        if ent["type"] == "INSERT" and ent.get("block_name") not in block_names:
            issues.append({
                "rule": "MISSING_BLOCK_DEFINITION",
                "status": "CẦN XÁC MINH",
                "severity": "warning",
                "handles": [ent["handle"]],
                "layout": ent["layout"],
                "evidence": f"INSERT tham chiếu block '{ent.get('block_name', '')}' không thấy trong bảng block.",
                "recommendation": "Xem lại định nghĩa block và nguồn DXF; không chỉnh sửa tự động.",
            })

    for group in lines_by_key.values():
        if len(group) < 2:
            continue
        # A coincidence is factual; calling it a CAD error needs drawing context.
        issues.append({
            "rule": "COINCIDENT_LINES_CANDIDATE",
            "status": "CẦN XÁC MINH",
            "severity": "info",
            "handles": [g["handle"] for g in group],
            "layout": group[0]["layout"],
            "evidence": "Các LINE có tọa độ đầu/cuối trùng trong dung sai so sánh 1e-6 đơn vị DXF.",
            "layers": sorted({g["layer"] for g in group}),
            "recommendation": "Kiểm tra bản vẽ và chức năng đường; không tự xóa hoặc gộp đối tượng.",
        })
    return sorted(issues, key=lambda a: (a["rule"], a["layout"], a["handles"][0]))


def report_markdown(report):
    s = report["source"]
    counts = report["statistics"]
    lines = [
        "# AI CAD Copilot — Báo cáo kiểm kê DXF M0",
        "",
        f"- Tệp nguồn: `{s['path']}`",
        f"- SHA-256 nguồn: `{s['sha256_before']}`",
        f"- Phiên bản DXF: `{s['dxf_version']}`",
        f"- Đã phân tích: {counts['total_entities']} đối tượng; {counts['total_layers']} layer; {len(report['issues'])} cảnh báo cần xác minh.",
        "- Chế độ: **chỉ đọc — không sửa DXF — không sử dụng AI để đoán chức năng nét**.",
        "",
        "## Số lượng theo kiểu đối tượng",
        "",
        "| Kiểu | Số lượng |",
        "|---|---:|",
    ]
    lines.extend(f"| {key} | {value} |" for key, value in counts["by_type"].items())
    lines += ["", "## Số lượng theo layer", "", "| Layer | Số lượng |", "|---|---:|"]
    lines.extend(f"| {key.replace('|', ' / ')} | {value} |" for key, value in counts["by_layer"].items())
    lines += ["", "## Cảnh báo (chưa kết luận lỗi)", ""]
    if not report["issues"]:
        lines.append("Không phát hiện bất thường theo hai quy tắc kiểm tra sơ bộ M0. Điều này **không** chứng minh bản vẽ đúng kỹ thuật.")
    for i, issue in enumerate(report["issues"], start=1):
        lines += [
            f"### {i}. {issue['rule']}",
            f"- Mức: {issue['status']} · Handles: `{', '.join(issue['handles'])}`",
            f"- Căn cứ dữ liệu: {issue['evidence']}",
            f"- Bước tiếp theo: {issue['recommendation']}",
            "",
        ]
    lines += [
        "", "## Giới hạn",
        "",
        "- Chưa xác định đường thấy/khuất dựa trên layer hoặc linetype.",
        "- Chưa kiểm tra dung sai, độ nhám, ký hiệu mặt cắt hay tính đúng của bản vẽ lắp.",
        "- Chưa đọc DWG trực tiếp; cần xuất DXF bằng phần mềm CAD trước.",
        "- BBox cho một số kiểu đối tượng có thể không khả dụng hoặc chỉ gần đúng; không dùng làm kích thước gia công.",
        "- Các dòng trùng có thể là chủ ý của người vẽ và chỉ được gắn nhãn cần xác minh.",
        "",
    ]
    return "\n".join(lines)


def analyze(path: Path, include_paperspace=False):
    if path.suffix.lower() != ".dxf":
        raise ValueError("M0 chỉ hỗ trợ file .dxf (không mở DWG trực tiếp).")
    if not path.exists() or not path.is_file():
        raise FileNotFoundError(f"Không tìm thấy tệp: {path}")
    original_hash = sha256(path)
    doc = ezdxf.readfile(path)
    layouts = [("Model", doc.modelspace())]
    if include_paperspace:
        layouts.extend((layout.name, layout) for layout in doc.layouts if layout.name.lower() != "model")
    entities = []
    for name, layout in layouts:
        for ent in layout:
            entities.append(entity_data(ent, name))
    blocks = {block.name for block in doc.blocks}
    by_type = Counter(e["type"] for e in entities)
    by_layer = Counter(e["layer"] for e in entities)
    output = {
        "app": "AI CAD Copilot M0",
        "version": VERSION,
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "source": {
            "path": str(path.resolve()),
            "sha256_before": original_hash,
            "dxf_version": doc.dxfversion,
            "units_header": doc.header.get("$INSUNITS", 0),
            "mode": "read_only",
        },
        "statistics": {
            "total_entities": len(entities),
            "total_layers": len(doc.layers),
            "by_type": dict(sorted(by_type.items())),
            "by_layer": dict(sorted(by_layer.items())),
        },
        "layers": [
            {"name": layer.dxf.name, "color": layer.dxf.color,
             "linetype": layer.dxf.linetype, "lineweight": layer.dxf.get("lineweight", -3)}
            for layer in doc.layers
        ],
        "entities": entities,
        "issues": find_issues(entities, blocks),
    }
    if original_hash != sha256(path):
        raise RuntimeError("Tệp nguồn đã thay đổi trong lúc phân tích; hủy kết quả.")
    return output


def write_outputs(report, output_directory: Path):
    output_directory.mkdir(parents=True, exist_ok=True)
    json_file = output_directory / "cad_entities.json"
    csv_file = output_directory / "cad_entities.csv"
    md_file = output_directory / "cad_report.md"
    with json_file.open("w", encoding="utf-8") as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2)
    with csv_file.open("w", newline="", encoding="utf-8-sig") as stream:
        writer = csv.writer(stream)
        writer.writerow(["handle", "layout", "type", "layer", "linetype", "lineweight", "color_index", "bbox_min", "bbox_max"])
        for ent in report["entities"]:
            bounds = ent.get("bbox") or {}
            writer.writerow([
                ent["handle"], ent["layout"], ent["type"], ent["layer"],
                ent["linetype"], ent["lineweight"], ent["color_index"],
                json.dumps(bounds.get("min"), ensure_ascii=False),
                json.dumps(bounds.get("max"), ensure_ascii=False),
            ])
    md_file.write_text(report_markdown(report), encoding="utf-8")
    return json_file, csv_file, md_file


def main(argv=None):
    parser = argparse.ArgumentParser(description="Đọc DXF, thống kê đối tượng và xuất bằng chứng; không sửa file nguồn.")
    parser.add_argument("dxf", type=Path, help="Đường dẫn tới file .dxf")
    parser.add_argument("--out", type=Path, default=None, help="Thư mục chứa kết quả; mặc định: <tenfile>_BAO_CAO")
    parser.add_argument("--all-layouts", action="store_true", help="Đọc cả Model và các layout giấy (mặc định: chỉ Model)")
    args = parser.parse_args(argv)
    output_directory = args.out or (args.dxf.parent / (args.dxf.stem + "_BAO_CAO"))
    try:
        report = analyze(args.dxf, include_paperspace=args.all_layouts)
        outputs = write_outputs(report, output_directory)
    except (ValueError, FileNotFoundError, OSError, ezdxf.DXFError, RuntimeError) as exc:
        print(f"LỖI: {exc}", file=sys.stderr)
        return 1
    print(f"THÀNH CÔNG — {report['statistics']['total_entities']} đối tượng, "
          f"{len(report['issues'])} cảnh báo cần xác minh.")
    print("Nguồn DXF không thay đổi. Tệp kết quả:")
    for file in outputs:
        print(" -", file)
    return 0


if __name__ == "__main__":
    sys.exit(main())
