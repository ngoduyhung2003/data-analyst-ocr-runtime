#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""AI CAD Copilot M2-01: Deterministic Geometry Analyzer.

Consumes CAD Parser M0 JSON reports (cad_entities.json) and produces
structured geometric summaries, metrics, lineweight statistics, and findings.
Offline, read-only, deterministic; never calls an LLM and never modifies source files.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from collections import Counter, defaultdict
from pathlib import Path

from .geometric_relationships import analyze_layout_relationships

SCHEMA_VERSION = "1.0.0"

# DXF $INSUNITS standard header codes (never assume mm when 0 / unspecified).
INSUNITS_MAP = {
    0: "unitless_unspecified",
    1: "inches",
    2: "feet",
    3: "miles",
    4: "millimeters",
    5: "centimeters",
    6: "meters",
    7: "kilometers",
    8: "microinches",
    9: "mils",
    10: "yards",
    11: "angstroms",
    12: "nanometers",
    13: "microns",
    14: "decimeters",
    15: "decameters",
    16: "hectometers",
    17: "gigameters",
    18: "astronomical_units",
    19: "light_years",
    20: "parsecs",
}

SPECIAL_LINEWEIGHTS = {
    -1: "BYLAYER",
    -2: "BYBLOCK",
    -3: "DEFAULT",
}


def _is_finite_vec3(v) -> bool:
    if not isinstance(v, (list, tuple)) or len(v) != 3:
        return False
    return all(isinstance(c, (int, float)) and not isinstance(c, bool) and math.isfinite(c) for c in v)


def _is_valid_bbox(b) -> bool:
    if not isinstance(b, dict):
        return False
    mn, mx = b.get("min"), b.get("max")
    if not (_is_finite_vec3(mn) and _is_finite_vec3(mx)):
        return False
    return all(mn[i] <= mx[i] for i in range(3))


def _unit_vector(v):
    if not _is_finite_vec3(v):
        return None
    mag = math.sqrt(v[0] ** 2 + v[1] ** 2 + v[2] ** 2)
    if mag <= 0.0 or not math.isfinite(mag):
        return None
    return (v[0] / mag, v[1] / mag, v[2] / mag)


def _dist_3d(a, b) -> float:
    return math.sqrt((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2 + (a[2] - b[2]) ** 2)


def _dot_3d(a, b) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _resolve_units(units_header) -> dict:
    if isinstance(units_header, int) and not isinstance(units_header, bool):
        name = INSUNITS_MAP.get(units_header, f"unknown_code_{units_header}")
        specified = units_header in INSUNITS_MAP and units_header != 0
        return {"insunits_code": units_header, "units_name": name, "units_specified": specified}
    return {"insunits_code": None, "units_name": "unspecified_or_invalid", "units_specified": False}


def _resolve_effective_lineweight(raw_lw, layer_name: str, layer_by_name: dict) -> dict:
    """Resolve effective DXF lineweight preserving raw value, effective value, source, and status."""
    if type(raw_lw) is not int:
        return {"raw": raw_lw, "effective": None, "source": "INVALID", "status": "INVALID"}
    if raw_lw >= 0:
        return {"raw": raw_lw, "effective": raw_lw, "source": "ENTITY_EXPLICIT", "status": "RESOLVED"}
    if raw_lw == -1:  # BYLAYER
        lyr = layer_by_name.get(layer_name)
        if lyr is None:
            return {"raw": raw_lw, "effective": None, "source": "BYLAYER_LAYER_NOT_FOUND", "status": "UNRESOLVED_MISSING_CONTEXT"}
        lyr_lw = lyr.get("lineweight")
        if type(lyr_lw) is int and lyr_lw >= 0:
            return {"raw": raw_lw, "effective": lyr_lw, "source": "LAYER_EXPLICIT", "status": "RESOLVED"}
        if lyr_lw == -3:
            return {"raw": raw_lw, "effective": None, "source": "LAYER_DEFAULT", "status": "UNRESOLVED_DEFAULT"}
        return {"raw": raw_lw, "effective": None, "source": "LAYER_INVALID_OR_SPECIAL", "status": "UNRESOLVED_MISSING_CONTEXT"}
    if raw_lw == -2:  # BYBLOCK
        return {"raw": raw_lw, "effective": None, "source": "BYBLOCK_NO_INSERT_CONTEXT", "status": "UNRESOLVED_BYBLOCK"}
    if raw_lw == -3:  # DEFAULT
        return {"raw": raw_lw, "effective": None, "source": "ENTITY_DEFAULT", "status": "UNRESOLVED_DEFAULT"}
    return {"raw": raw_lw, "effective": None, "source": "INVALID", "status": "INVALID"}


def _resolve_effective_linetype(raw_lt, layer_name: str, layer_by_name: dict) -> dict:
    """Resolve effective DXF linetype preserving raw value, effective value, source, and status."""
    if not isinstance(raw_lt, str) or not raw_lt.strip():
        return {"raw": raw_lt, "effective": None, "source": "INVALID", "status": "INVALID"}
    norm = raw_lt.strip().upper()
    if norm == "BYLAYER":
        lyr = layer_by_name.get(layer_name)
        if lyr is None:
            return {"raw": raw_lt, "effective": None, "source": "BYLAYER_LAYER_NOT_FOUND", "status": "UNRESOLVED_MISSING_CONTEXT"}
        lyr_lt = lyr.get("linetype")
        if isinstance(lyr_lt, str) and lyr_lt.strip() and lyr_lt.strip().upper() not in ("BYLAYER", "BYBLOCK"):
            return {"raw": raw_lt, "effective": lyr_lt.strip(), "source": "LAYER_EXPLICIT", "status": "RESOLVED"}
        return {"raw": raw_lt, "effective": None, "source": "LAYER_UNRESOLVED_LINETYPE", "status": "UNRESOLVED_MISSING_CONTEXT"}
    if norm == "BYBLOCK":
        return {"raw": raw_lt, "effective": None, "source": "BYBLOCK_NO_INSERT_CONTEXT", "status": "UNRESOLVED_BYBLOCK"}
    return {"raw": raw_lt, "effective": raw_lt.strip(), "source": "ENTITY_EXPLICIT", "status": "RESOLVED"}


def analyze_report(
    parser_report: dict,
    *,
    center_tol: float = 1e-4,
    normal_tol: float = 1e-6,
    relationship_mode: str = "exact",
    max_candidate_pairs: int = 50000,
    max_output_relations: int = 10000,
) -> dict:
    """Analyze a CAD Parser M0 JSON report deterministically."""
    if not isinstance(parser_report, dict):
        raise ValueError("Parser report must be a JSON object.")
    if center_tol < 0 or normal_tol < 0:
        raise ValueError("Comparison tolerances must be non-negative.")

    source = parser_report.get("source") if isinstance(parser_report.get("source"), dict) else {}
    entities = parser_report.get("entities")
    if not isinstance(entities, list):
        entities = []
    layers_table = parser_report.get("layers")
    if not isinstance(layers_table, list):
        layers_table = []
    layer_by_name = {
        lyr["name"]: lyr
        for lyr in layers_table
        if isinstance(lyr, dict) and isinstance(lyr.get("name"), str)
    }

    units_info = _resolve_units(source.get("units_header", 0))

    # Group entities strictly by layout (never mix Model Space and Paper Space)
    by_layout: dict[str, list[dict]] = defaultdict(list)
    for ent in entities:
        if not isinstance(ent, dict):
            continue
        layout_name = str(ent.get("layout") or "UNKNOWN_LAYOUT")
        by_layout[layout_name].append(ent)

    layouts_summary = {}
    lines_metrics = []
    invalid_line_count = 0
    circles_metrics = []
    invalid_circle_count = 0
    concentric_pairs = []
    concentric_skipped_missing_plane = []
    lineweight_stats = {}
    findings = []
    all_line_rels = []
    all_circle_rels = []
    rel_meta_by_layout = {}
    skipped_degenerate_lines = 0
    skipped_missing_plane_circles = 0
    eff_attr_by_entity = []
    eff_attr_by_layout = {}

    for layout_name in sorted(by_layout.keys()):
        ents = by_layout[layout_name]
        type_counts = Counter()
        bbox_valid = 0
        bbox_missing = 0
        bbox_invalid = 0
        min_pt = [math.inf, math.inf, math.inf]
        max_pt = [-math.inf, -math.inf, -math.inf]

        # Lineweight accumulators per layer within this layout
        lw_by_layer = defaultdict(lambda: {
            "special_counts": {"BYLAYER": 0, "BYBLOCK": 0, "DEFAULT": 0},
            "explicit_counts": Counter(),
            "invalid_count": 0,
        })
        layout_explicit_positive = set()
        layout_effective_positive_lw = set()
        layout_lw_res_counts = Counter()
        layout_lt_res_counts = Counter()
        layout_effective_lts = Counter()

        # Circles with verified WCS center + unit normal for concentricity check
        valid_plane_circles = []

        for ent in ents:
            etype = str(ent.get("type") or "UNKNOWN")
            handle = str(ent.get("handle") or "")
            layer = str(ent.get("layer") or "0")
            type_counts[etype] += 1

            # 1. BBox summary
            raw_bbox = ent.get("bbox")
            if raw_bbox is None:
                bbox_missing += 1
            elif _is_valid_bbox(raw_bbox):
                bbox_valid += 1
                mn, mx = raw_bbox["min"], raw_bbox["max"]
                for i in range(3):
                    if mn[i] < min_pt[i]:
                        min_pt[i] = float(mn[i])
                    if mx[i] > max_pt[i]:
                        max_pt[i] = float(mx[i])
            else:
                bbox_invalid += 1

            # 2. Lineweight statistics (distinguish BYLAYER/BYBLOCK/DEFAULT from explicit values)
            lw = ent.get("lineweight")
            lrec = lw_by_layer[layer]
            if type(lw) is int:
                if lw in SPECIAL_LINEWEIGHTS:
                    lrec["special_counts"][SPECIAL_LINEWEIGHTS[lw]] += 1
                elif lw >= 0:
                    lrec["explicit_counts"][lw] += 1
                    if lw > 0:
                        layout_explicit_positive.add(lw)
                else:
                    lrec["invalid_count"] += 1
            else:
                lrec["invalid_count"] += 1

            # 2b. Effective CAD attributes (raw + effective + resolution source)
            eff_lw = _resolve_effective_lineweight(lw, layer, layer_by_name)
            eff_lt = _resolve_effective_linetype(ent.get("linetype"), layer, layer_by_name)
            layout_lw_res_counts[eff_lw["status"]] += 1
            layout_lt_res_counts[eff_lt["status"]] += 1
            if eff_lw["status"] == "RESOLVED" and eff_lw["effective"] > 0:
                layout_effective_positive_lw.add(eff_lw["effective"])
            if eff_lt["status"] == "RESOLVED":
                layout_effective_lts[eff_lt["effective"]] += 1
            eff_attr_by_entity.append({
                "handle": handle,
                "layout": layout_name,
                "layer": layer,
                "lineweight": eff_lw,
                "linetype": eff_lt,
            })

            # 3. Geometry metrics (LINE & CIRCLE)
            geom = ent.get("geometry") if isinstance(ent.get("geometry"), dict) else {}
            if etype == "LINE":
                st, en = geom.get("start"), geom.get("end")
                if _is_finite_vec3(st) and _is_finite_vec3(en):
                    length_3d = round(_dist_3d(st, en), 6)
                    lines_metrics.append({
                        "handle": handle,
                        "layout": layout_name,
                        "layer": layer,
                        "length_3d": length_3d,
                    })
                else:
                    invalid_line_count += 1
            elif etype == "CIRCLE":
                rad = geom.get("radius")
                if isinstance(rad, (int, float)) and not isinstance(rad, bool) and math.isfinite(rad) and rad > 0:
                    rad_f = float(rad)
                    c_wcs = geom.get("center_wcs")
                    norm = _unit_vector(geom.get("extrusion"))
                    has_plane = _is_finite_vec3(c_wcs) and norm is not None
                    c_entry = {
                        "handle": handle,
                        "layout": layout_name,
                        "layer": layer,
                        "radius": round(rad_f, 6),
                        "diameter": round(2.0 * rad_f, 6),
                        "has_wcs_plane": has_plane,
                    }
                    circles_metrics.append(c_entry)
                    if has_plane:
                        valid_plane_circles.append((handle, layer, rad_f, c_wcs, norm))
                    else:
                        concentric_skipped_missing_plane.append({"handle": handle, "layout": layout_name})
                        findings.append({
                            "rule": "CIRCLE_MISSING_WCS_OR_EXTRUSION",
                            "status": "UNVERIFIED_MISSING_DATA",
                            "handles": [handle],
                            "layout": layout_name,
                            "observed_data": {"radius": round(rad_f, 6), "has_center_wcs": _is_finite_vec3(c_wcs), "has_extrusion": norm is not None},
                        })
                else:
                    invalid_circle_count += 1

        # Concentric circle detection within same layout (same plane & center within geometric tolerance)
        n_c = len(valid_plane_circles)
        for i in range(n_c):
            h1, l1, r1, c1, n1 = valid_plane_circles[i]
            for j in range(i + 1, n_c):
                h2, l2, r2, c2, n2 = valid_plane_circles[j]
                if abs(_dot_3d(n1, n2)) < 1.0 - normal_tol:
                    continue  # Different plane orientation
                diff = (c2[0] - c1[0], c2[1] - c1[1], c2[2] - c1[2])
                plane_offset = abs(_dot_3d(diff, n1))
                if plane_offset > center_tol:
                    continue  # Parallel but offset planes
                center_dist = _dist_3d(c1, c2)
                if center_dist <= center_tol:
                    pair = {
                        "handles": sorted([h1, h2]),
                        "layout": layout_name,
                        "layers": sorted({l1, l2}),
                        "diameters": sorted([round(2.0 * r1, 6), round(2.0 * r2, 6)]),
                        "center_distance": round(center_dist, 8),
                        "plane_offset": round(plane_offset, 8),
                    }
                    concentric_pairs.append(pair)
                    findings.append({
                        "rule": "CONCENTRIC_CIRCLE_PAIR",
                        "status": "OBSERVED",
                        "handles": pair["handles"],
                        "layout": layout_name,
                        "observed_data": {
                            "diameters": pair["diameters"],
                            "center_distance": pair["center_distance"],
                            "plane_offset": pair["plane_offset"],
                            "note": "Geometric concentricity only; does not infer hole/shaft/chamfer function.",
                        },
                    })

        overall_bbox = None
        extent = None
        if bbox_valid > 0:
            overall_bbox = {"min": [round(x, 6) for x in min_pt], "max": [round(x, 6) for x in max_pt]}
            extent = {
                "dx": round(max_pt[0] - min_pt[0], 6),
                "dy": round(max_pt[1] - min_pt[1], 6),
                "dz": round(max_pt[2] - min_pt[2], 6),
            }

        layouts_summary[layout_name] = {
            "entity_count": len(ents),
            "by_type": dict(sorted(type_counts.items())),
            "bbox_counts": {"valid": bbox_valid, "missing": bbox_missing, "invalid": bbox_invalid},
            "overall_bbox": overall_bbox,
            "extent": extent,
            "bbox_note": "Approximate entity extents only; NOT manufacturing dimensions.",
        }

        sorted_pos_lw = sorted(layout_explicit_positive)
        lw_ratio = round(sorted_pos_lw[-1] / sorted_pos_lw[0], 4) if len(sorted_pos_lw) >= 2 else None
        lineweight_stats[layout_name] = {
            "by_layer": {
                lname: {
                    "special_counts": rec["special_counts"],
                    "explicit_counts_hundredths_mm": {str(k): v for k, v in sorted(rec["explicit_counts"].items())},
                    "invalid_count": rec["invalid_count"],
                }
                for lname, rec in sorted(lw_by_layer.items())
            },
            "explicit_positive_values_hundredths_mm": sorted_pos_lw,
            "max_to_min_explicit_ratio": lw_ratio,
        }

        layout_rels = analyze_layout_relationships(
            layout_name,
            ents,
            dist_tol=center_tol,
            angle_tol=normal_tol,
            mode=relationship_mode,
            max_candidate_pairs=max_candidate_pairs,
            max_output_relations=max_output_relations,
        )
        all_line_rels.extend(layout_rels["line_relationships"])
        all_circle_rels.extend(layout_rels["circle_relationships"])
        rel_meta_by_layout[layout_name] = {
            "mode": layout_rels["mode"],
            "analysis_completeness": layout_rels["analysis_completeness"],
            "eligible_line_count": layout_rels["eligible_line_count"],
            "eligible_circle_count": layout_rels["eligible_circle_count"],
            "total_possible_line_pairs": layout_rels["total_possible_line_pairs"],
            "total_possible_circle_pairs": layout_rels["total_possible_circle_pairs"],
            "checked_line_candidate_pairs": layout_rels["checked_line_candidate_pairs"],
            "checked_circle_pairs": layout_rels["checked_circle_pairs"],
            "contact_pairs_truncated": layout_rels["contact_pairs_truncated"],
            "output_relations_truncated": layout_rels["output_relations_truncated"],
            "truncated": layout_rels["truncated"],
            "workload_accounting": layout_rels["workload_accounting"],
            "directional_candidate_statistics": layout_rels["directional_candidate_statistics"],
        }
        skipped_degenerate_lines += layout_rels["skipped"]["degenerate_lines"]
        skipped_missing_plane_circles += layout_rels["skipped"]["circles_missing_plane"]

        sorted_eff_pos_lw = sorted(layout_effective_positive_lw)
        eff_lw_ratio = round(sorted_eff_pos_lw[-1] / sorted_eff_pos_lw[0], 4) if len(sorted_eff_pos_lw) >= 2 else None
        eff_attr_by_layout[layout_name] = {
            "resolved_positive_lineweights_hundredths_mm": sorted_eff_pos_lw,
            "effective_max_to_min_ratio": eff_lw_ratio,
            "lineweight_resolution_counts": dict(sorted(layout_lw_res_counts.items())),
            "linetype_resolution_counts": dict(sorted(layout_lt_res_counts.items())),
            "effective_linetypes_observed": dict(sorted(layout_effective_lts.items())),
        }

    # Layer-table lineweights summary from Parser M0
    layer_table_lw = {}
    for lyr in layers_table:
        if not isinstance(lyr, dict) or not isinstance(lyr.get("name"), str):
            continue
        lw = lyr.get("lineweight")
        if type(lw) is int and lw in SPECIAL_LINEWEIGHTS:
            layer_table_lw[lyr["name"]] = SPECIAL_LINEWEIGHTS[lw]
        elif type(lw) is int and lw >= 0:
            layer_table_lw[lyr["name"]] = lw
        else:
            layer_table_lw[lyr["name"]] = "INVALID"

    return {
        "schema_version": SCHEMA_VERSION,
        "source": {
            "path": source.get("path"),
            "sha256_before": source.get("sha256_before"),
            "dxf_version": source.get("dxf_version"),
            **units_info,
        },
        "comparison_tolerances": {
            "center_tol": center_tol,
            "normal_tol": normal_tol,
            "note": "Geometric comparison tolerances only; NOT manufacturing or ISO/TCVN tolerances.",
        },
        "summary": {
            "total_entities": sum(v["entity_count"] for v in layouts_summary.values()),
            "layout_count": len(layouts_summary),
            "layouts": layouts_summary,
        },
        "metrics": {
            "lines": lines_metrics,
            "invalid_line_count": invalid_line_count,
            "circles": circles_metrics,
            "invalid_circle_count": invalid_circle_count,
            "concentric_circle_pairs": concentric_pairs,
            "concentric_skipped_missing_plane_count": len(concentric_skipped_missing_plane),
            "lineweight_stats": {
                "by_layout": lineweight_stats,
                "layer_table_lineweights": dict(sorted(layer_table_lw.items())),
            },
            "effective_attributes": {
                "by_layout": eff_attr_by_layout,
                "by_entity": eff_attr_by_entity,
                "note": "Effective DXF attributes only; CTB/STB plot styles may override plotted output.",
            },
        },
        "geometric_relationships": {
            "mode": relationship_mode,
            "budgets": {
                "max_candidate_pairs": max_candidate_pairs if relationship_mode == "bounded" else None,
                "max_output_relations": max_output_relations if relationship_mode == "bounded" else None,
            },
            "truncated": any(m.get("truncated", False) for m in rel_meta_by_layout.values()),
            "by_layout_meta": rel_meta_by_layout,
            "line_relationships": all_line_rels,
            "circle_relationships": all_circle_rels,
            "skipped": {
                "degenerate_lines": skipped_degenerate_lines,
                "circles_missing_plane": skipped_missing_plane_circles,
            },
            "summary_counts": dict(sorted(Counter(r["type"] for r in all_line_rels + all_circle_rels).items())),
        },
        "findings": findings,
        "limitations": [
            "overall_bbox and extent are approximate entity bounds, NOT manufacturing dimensions.",
            "Model Space and Paper Space layouts are never merged.",
            "Units are NOT assumed to be millimeters when $INSUNITS is 0 or unspecified.",
            "Concentric circle and circle-circle relationship detection require explicit center_wcs and extrusion; circles lacking plane data are skipped.",
            "Degenerate zero-length LINE entities are skipped from directional/intersection relationship checks.",
            "Geometric comparison tolerances are NOT manufacturing tolerances.",
            "Circles are never inferred to be holes, shafts, or chamfers; layers/colors/linetypes are never used to infer engineering function.",
            "Lineweight statistics do not declare drawing standard violations.",
        ],
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="AI CAD Copilot M2-01: Deterministic Geometry Analyzer (read-only).")
    parser.add_argument("input_json", type=Path, help="Path to cad_entities.json from CAD Parser M0")
    parser.add_argument("--out", type=Path, default=None, help="Output path for geometry_report.json")
    parser.add_argument("--center-tol", type=float, default=1e-4, help="Geometric center comparison tolerance")
    parser.add_argument("--normal-tol", type=float, default=1e-6, help="Geometric normal comparison tolerance")
    parser.add_argument(
        "--analysis-mode",
        choices=["exact", "bounded"],
        default="exact",
        help="Geometric relationship analysis mode (default: exact)",
    )
    parser.add_argument("--max-candidate-pairs", type=int, default=50000, help="Global candidate pair budget for bounded mode")
    parser.add_argument("--max-output-relations", type=int, default=10000, help="Global output relation budget for bounded mode")
    args = parser.parse_args(argv)

    if args.max_candidate_pairs <= 0 or args.max_output_relations <= 0:
        print("LỖI: --max-candidate-pairs và --max-output-relations phải là số nguyên dương (> 0).", file=sys.stderr)
        return 2

    in_path = args.input_json
    out_path = args.out or (in_path.parent / "geometry_report.json")
    if out_path.suffix.lower() != ".json":
        print("LỖI: Tệp đầu ra bắt buộc phải có phần mở rộng .json.", file=sys.stderr)
        return 2
    if in_path.resolve() == out_path.resolve() or out_path.exists():
        print("LỖI: Không được ghi đè tệp đầu vào hoặc tệp đã tồn tại.", file=sys.stderr)
        return 2
    try:
        parser_report = json.loads(in_path.read_text(encoding="utf-8"))
        report = analyze_report(
            parser_report,
            center_tol=args.center_tol,
            normal_tol=args.normal_tol,
            relationship_mode=args.analysis_mode,
            max_candidate_pairs=args.max_candidate_pairs,
            max_output_relations=args.max_output_relations,
        )
        out_path.parent.mkdir(parents=True, exist_ok=True)
        with out_path.open("x", encoding="utf-8") as stream:
            stream.write(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    except FileExistsError:
        print("LỖI: Tệp đầu ra đã tồn tại (từ chối ghi đè).", file=sys.stderr)
        return 2
    except (FileNotFoundError, OSError, ValueError) as exc:
        print(f"LỖI: {exc}", file=sys.stderr)
        return 1
    print(f"THÀNH CÔNG — {report['summary']['total_entities']} đối tượng, {len(report['findings'])} phát hiện hình học.")
    print(f"Kết quả: {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
