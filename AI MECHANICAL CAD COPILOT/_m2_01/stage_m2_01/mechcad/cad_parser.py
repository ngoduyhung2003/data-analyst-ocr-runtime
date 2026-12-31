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
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

try:
    import ezdxf
    from ezdxf import bbox
except ImportError:
    print("Chưa cài ezdxf. Chạy: python -m pip install -r requirements.txt", file=sys.stderr)
    sys.exit(3)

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
            result["geometry"].update({
                "start_angle_deg": float(dxf.start_angle),
                "end_angle_deg": float(dxf.end_angle),
            })
    elif typ in {"TEXT", "MTEXT"}:
        raw = dxf.get("text", "") if typ == "TEXT" else ent.text
        result["text_preview"] = str(raw)[:250]
        result["insert"] = vec(dxf.get("insert", (0, 0, 0)))
    elif typ == "INSERT":
        result["block_name"] = dxf.get("name", "")
        result["insert"] = vec(dxf.get("insert", (0, 0, 0)))
    elif typ == "DIMENSION":
        result["dimtype"] = int(dxf.get("dimtype", 0)) & 7
        result["dimstyle"] = str(dxf.get("dimstyle", ""))
        result["text_preview"] = str(dxf.get("text", ""))[:250]
    elif typ in {"LWPOLYLINE", "POLYLINE"}:
        try:
            result["vertices_count"] = len(ent) if typ == "LWPOLYLINE" else len(ent.vertices)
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
