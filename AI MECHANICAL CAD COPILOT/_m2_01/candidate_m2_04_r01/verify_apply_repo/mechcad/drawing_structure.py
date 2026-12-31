#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""AI CAD Copilot M2-03C: Drawing Structure & Annotation Intelligence.

Consumes DXF CAD Parser M0 JSON (cad_entities.json) or PDF Vector Parser JSON
(pdf_report.json) and builds a deterministic, queryable drawing structure:
  - Task A: Geometric Topology (open chains, closed loop candidates, insufficient geometry)
  - Task B: Drawing Region Candidates (adaptive scale-relative spatial clustering)
  - Task C: Annotation Association (DIMENSION priority + spatial text candidates + ambiguity)
  - Task D: Queryable Index by object_id and region_id for downstream AI reasoning.

Read-only, deterministic, offline; no OCR; no LLM calls; never infers view labels,
material/holes, tolerances, or manufacturing dimensions from paper coordinates.
"""
from __future__ import annotations

import argparse
import json
import math
import statistics
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from .geometric_relationships import analyze_layout_relationships

SCHEMA_VERSION = "1.0.0"
REPRESENTATION_VERSION = "drawing_structure_v1"


def _r4(v: float | int | None) -> float | None:
    if v is None or isinstance(v, bool):
        return None
    f = float(v)
    if not math.isfinite(f):
        return None
    return round(f, 4)


def _is_finite_pt(pt: Any, dims: int = 2) -> bool:
    if not isinstance(pt, (list, tuple)) or len(pt) < dims:
        return False
    return all(isinstance(pt[i], (int, float)) and not isinstance(pt[i], bool) and math.isfinite(float(pt[i])) for i in range(dims))


def _bbox2d_from_dxf(bbox: Any) -> list[float] | None:
    if not isinstance(bbox, dict):
        return None
    mn, mx = bbox.get("min"), bbox.get("max")
    if not (_is_finite_pt(mn, 2) and _is_finite_pt(mx, 2)):
        return None
    return [float(mn[0]), float(mn[1]), float(mx[0]), float(mx[1])]


def _bbox2d_from_pdf(bbox_pt: Any) -> list[float] | None:
    if not isinstance(bbox_pt, dict):
        return None
    mn, mx = bbox_pt.get("min"), bbox_pt.get("max")
    if not (_is_finite_pt(mn, 2) and _is_finite_pt(mx, 2)):
        return None
    return [float(mn[0]), float(mn[1]), float(mx[0]), float(mx[1])]


def _bbox_gap_2d(a: list[float], b: list[float]) -> float:
    dx = max(0.0, max(a[0] - b[2], b[0] - a[2]))
    dy = max(0.0, max(a[1] - b[3], b[1] - a[3]))
    return math.hypot(dx, dy)


def _merge_bboxes(bboxes: list[list[float]]) -> list[float] | None:
    if not bboxes:
        return None
    return [
        _r4(min(b[0] for b in bboxes)),
        _r4(min(b[1] for b in bboxes)),
        _r4(max(b[2] for b in bboxes)),
        _r4(max(b[3] for b in bboxes)),
    ]


def _compute_characteristic_scale(bboxes: list[list[float]]) -> float:
    """Compute an adaptive scale metric from observable geometric bounding boxes."""
    sizes = []
    for b in bboxes:
        span = max(abs(b[2] - b[0]), abs(b[3] - b[1]))
        if span > 1e-9 and math.isfinite(span):
            sizes.append(span)
    if sizes:
        return float(statistics.median(sizes))
    merged = _merge_bboxes(bboxes)
    if merged:
        overall = max(abs(merged[2] - merged[0]), abs(merged[3] - merged[1]))
        if overall > 1e-9:
            return overall * 0.05
    return 1.0


def _detect_input_format(report: dict[str, Any]) -> str:
    if report.get("representation") == "drawing_pdf_v1" or (
        isinstance(report.get("objects"), list) and report.get("source", {}).get("format") == "PDF"
    ):
        return "pdf"
    if isinstance(report.get("entities"), list):
        return "dxf"
    raise ValueError("Unsupported input JSON: expected CAD Parser M0 (DXF) or PDF Vector Parser report.")


def _is_planar_wcs_extrusion(extrusion: Any) -> bool:
    if extrusion is None:
        return True
    if not _is_finite_pt(extrusion, 3):
        return False
    ex, ey, ez = float(extrusion[0]), float(extrusion[1]), float(extrusion[2])
    return abs(ex) <= 1e-6 and abs(ey) <= 1e-6 and abs(abs(ez) - 1.0) <= 1e-6


def _angle_in_ccw_arc(angle_deg: float, start_deg: float, sweep_deg: float) -> bool:
    rel = (angle_deg - start_deg) % 360.0
    return rel <= sweep_deg + 1e-9


def _planar_arc_bbox_and_midpoint(
    center_wcs: Any,
    radius: Any,
    start_angle_deg: Any,
    end_angle_deg: Any,
    extrusion: Any,
    p0: tuple[float, float, float],
    p1: tuple[float, float, float],
) -> tuple[list[float], tuple[float, float, float], str]:
    """Compute exact 2D WCS bounding box (including cardinal extrema) and arc midpoint for planar WCS arcs."""
    if (
        _is_finite_pt(center_wcs, 3)
        and isinstance(radius, (int, float))
        and not isinstance(radius, bool)
        and math.isfinite(float(radius))
        and float(radius) > 0.0
        and isinstance(start_angle_deg, (int, float))
        and isinstance(end_angle_deg, (int, float))
        and math.isfinite(float(start_angle_deg))
        and math.isfinite(float(end_angle_deg))
        and _is_planar_wcs_extrusion(extrusion)
    ):
        cx, cy, cz = float(center_wcs[0]), float(center_wcs[1]), float(center_wcs[2])
        r = float(radius)
        s_ang = float(start_angle_deg) % 360.0
        e_ang = float(end_angle_deg) % 360.0
        sweep = (e_ang - s_ang) % 360.0
        if sweep <= 1e-9 and abs(float(end_angle_deg) - float(start_angle_deg)) > 1e-9:
            sweep = 360.0
        ez = float(extrusion[2]) if _is_finite_pt(extrusion, 3) else 1.0
        sx_sign = -1.0 if ez < 0.0 else 1.0

        xs = [p0[0], p1[0]]
        ys = [p0[1], p1[1]]
        for card in (0.0, 90.0, 180.0, 270.0):
            if _angle_in_ccw_arc(card, s_ang, sweep):
                rad = math.radians(card)
                xs.append(cx + sx_sign * r * math.cos(rad))
                ys.append(cy + r * math.sin(rad))

        mid_rad = math.radians((s_ang + sweep * 0.5) % 360.0)
        mid_pt = (cx + sx_sign * r * math.cos(mid_rad), cy + r * math.sin(mid_rad), cz)
        return [min(xs), min(ys), max(xs), max(ys)], mid_pt, "EXACT_PLANAR_WCS"

    # Fallback conservative chord bbox when arc parameters are incomplete
    mid_pt = ((p0[0] + p1[0]) * 0.5, (p0[1] + p1[1]) * 0.5, (p0[2] + p1[2]) * 0.5)
    return [min(p0[0], p1[0]), min(p0[1], p1[1]), max(p0[0], p1[0]), max(p0[1], p1[1])], mid_pt, "UNVERIFIED_CHORD_FALLBACK"


def _extract_scope_records(report: dict[str, Any], fmt: str) -> dict[str, dict[str, Any]]:
    """Normalize DXF or PDF objects per isolated scope (layout or page_ref)."""
    scopes: dict[str, dict[str, Any]] = {}

    def get_scope(scope_id: str) -> dict[str, Any]:
        if scope_id not in scopes:
            scopes[scope_id] = {
                "scope_id": scope_id,
                "edges": [],
                "geom_objects": [],
                "annotations": [],
                "insufficient_topology": [],
                "raw_dxf_entities": [],
            }
        return scopes[scope_id]

    if fmt == "dxf":
        for idx, ent in enumerate(report.get("entities", [])):
            layout = str(ent.get("layout") or "Model")
            sc = get_scope(layout)
            sc["raw_dxf_entities"].append(ent)
            handle = str(ent.get("handle") or f"ent_{idx:05d}")
            obj_id = f"dxf:{layout}:{handle}"
            etype = str(ent.get("type") or "UNKNOWN")
            bbox = _bbox2d_from_dxf(ent.get("bbox"))
            geom = ent.get("geometry") or {}

            if etype in {"TEXT", "MTEXT", "DIMENSION"}:
                ins = ent.get("insert")
                if bbox is None and _is_finite_pt(ins, 2):
                    bbox = [float(ins[0]), float(ins[1]), float(ins[0]), float(ins[1])]
                sc["annotations"].append({
                    "object_id": obj_id,
                    "handle": handle,
                    "scope_id": layout,
                    "kind": etype,
                    "text": str(ent.get("text_preview") or ""),
                    "dimtype": ent.get("dimtype") if etype == "DIMENSION" else None,
                    "dimstyle": ent.get("dimstyle") if etype == "DIMENSION" else None,
                    "associated_handles": ent.get("associated_handles") if isinstance(ent.get("associated_handles"), list) else [],
                    "bbox": bbox,
                    "evidence": {"source_type": "dxf", "layout": layout, "handle": handle, "type": etype},
                })
                continue

            # Geometric entity
            if bbox is not None:
                sc["geom_objects"].append({
                    "object_id": obj_id,
                    "handle": handle,
                    "scope_id": layout,
                    "kind": etype,
                    "bbox": bbox,
                    "evidence": {"source_type": "dxf", "layout": layout, "handle": handle, "type": etype},
                })

            if etype == "LINE":
                s, e = geom.get("start"), geom.get("end")
                if _is_finite_pt(s, 3) and _is_finite_pt(e, 3):
                    seg_len = math.sqrt(sum((float(e[i]) - float(s[i])) ** 2 for i in range(3)))
                    if seg_len > 1e-9:
                        sc["edges"].append({
                            "edge_id": obj_id,
                            "object_id": obj_id,
                            "handle": handle,
                            "kind": "LINE",
                            "p0": (float(s[0]), float(s[1]), float(s[2])),
                            "p1": (float(e[0]), float(e[1]), float(e[2])),
                            "bbox": bbox or [min(s[0], e[0]), min(s[1], e[1]), max(s[0], e[0]), max(s[1], e[1])],
                            "evidence": {"source_type": "dxf", "layout": layout, "handle": handle},
                        })
                    else:
                        sc["insufficient_topology"].append({
                            "object_id": obj_id, "handle": handle, "kind": etype,
                            "reason": "degenerate_zero_length_line",
                        })
                else:
                    sc["insufficient_topology"].append({
                        "object_id": obj_id, "handle": handle, "kind": etype,
                        "reason": "missing_line_endpoints",
                    })
            elif etype == "ARC":
                sp, ep = geom.get("start_point_wcs"), geom.get("end_point_wcs")
                if not (_is_finite_pt(sp, 3) and _is_finite_pt(ep, 3)):
                    sc["insufficient_topology"].append({
                        "object_id": obj_id, "handle": handle, "kind": etype,
                        "reason": "vertex_or_arc_endpoint_geometry_not_in_parser_m0_report",
                    })
                elif not _is_planar_wcs_extrusion(geom.get("extrusion")):
                    sc["insufficient_topology"].append({
                        "object_id": obj_id, "handle": handle, "kind": etype,
                        "reason": "non_planar_extrusion_unsupported_in_2d_topology",
                    })
                else:
                    p0 = (float(sp[0]), float(sp[1]), float(sp[2]))
                    p1 = (float(ep[0]), float(ep[1]), float(ep[2]))
                    arc_len = geom.get("arc_length")
                    if arc_len is not None and float(arc_len) <= 1e-9:
                        sc["insufficient_topology"].append({
                            "object_id": obj_id, "handle": handle, "kind": etype,
                            "reason": "degenerate_zero_length_arc",
                        })
                    else:
                        arc_bbox, arc_mid, bbox_acc = _planar_arc_bbox_and_midpoint(
                            geom.get("center_wcs"),
                            geom.get("radius"),
                            geom.get("start_angle_deg"),
                            geom.get("end_angle_deg"),
                            geom.get("extrusion"),
                            p0,
                            p1,
                        )
                        sc["edges"].append({
                            "edge_id": obj_id,
                            "object_id": obj_id,
                            "handle": handle,
                            "kind": "ARC",
                            "is_curved": True,
                            "p0": p0,
                            "p1": p1,
                            "midpoint": arc_mid,
                            "bbox": arc_bbox,
                            "bbox_accuracy": bbox_acc,
                            "evidence": {"source_type": "dxf", "layout": layout, "handle": handle, "type": "ARC"},
                        })
            elif etype == "LWPOLYLINE":
                segs = geom.get("segments")
                if not isinstance(segs, list) or not segs:
                    sc["insufficient_topology"].append({
                        "object_id": obj_id, "handle": handle, "kind": etype,
                        "reason": "vertex_or_arc_endpoint_geometry_not_in_parser_m0_report",
                    })
                elif not _is_planar_wcs_extrusion(geom.get("extrusion")):
                    sc["insufficient_topology"].append({
                        "object_id": obj_id, "handle": handle, "kind": etype,
                        "reason": "non_planar_extrusion_unsupported_in_2d_topology",
                    })
                else:
                    added_seg = 0
                    for s_idx, seg in enumerate(segs):
                        if seg.get("degenerate"):
                            sc["insufficient_topology"].append({
                                "object_id": f"{obj_id}:s{s_idx}", "handle": handle, "kind": "LWPOLYLINE_SEGMENT",
                                "reason": "degenerate_lwpolyline_segment",
                            })
                            continue
                        s_pt, e_pt = seg.get("start_wcs"), seg.get("end_wcs")
                        if _is_finite_pt(s_pt, 3) and _is_finite_pt(e_pt, 3):
                            p0 = (float(s_pt[0]), float(s_pt[1]), float(s_pt[2]))
                            p1 = (float(e_pt[0]), float(e_pt[1]), float(e_pt[2]))
                            is_bulge = seg.get("type") == "bulge_arc"
                            if is_bulge:
                                seg_bbox, seg_mid, seg_acc = _planar_arc_bbox_and_midpoint(
                                    seg.get("center_wcs"),
                                    seg.get("radius"),
                                    seg.get("start_angle_deg"),
                                    seg.get("end_angle_deg"),
                                    geom.get("extrusion"),
                                    p0,
                                    p1,
                                )
                            else:
                                seg_bbox = [min(p0[0], p1[0]), min(p0[1], p1[1]), max(p0[0], p1[0]), max(p0[1], p1[1])]
                                seg_mid = ((p0[0] + p1[0]) * 0.5, (p0[1] + p1[1]) * 0.5, (p0[2] + p1[2]) * 0.5)
                                seg_acc = "EXACT_SEGMENT"
                            sc["edges"].append({
                                "edge_id": f"{obj_id}:s{s_idx}",
                                "object_id": obj_id,
                                "handle": handle,
                                "kind": "LWPOLYLINE_BULGE_ARC" if is_bulge else "LWPOLYLINE_STRAIGHT",
                                "is_curved": is_bulge,
                                "p0": p0,
                                "p1": p1,
                                "midpoint": seg_mid,
                                "bbox": seg_bbox,
                                "bbox_accuracy": seg_acc,
                                "evidence": {"source_type": "dxf", "layout": layout, "handle": handle, "segment_index": s_idx},
                            })
                            added_seg += 1
                    if added_seg == 0:
                        sc["insufficient_topology"].append({
                            "object_id": obj_id, "handle": handle, "kind": etype,
                            "reason": "no_valid_lwpolyline_segments",
                        })
            elif etype in {"POLYLINE", "SPLINE", "ELLIPSE"}:
                sc["insufficient_topology"].append({
                    "object_id": obj_id, "handle": handle, "kind": etype,
                    "reason": "vertex_or_arc_endpoint_geometry_not_in_parser_m0_report",
                })
    else:
        for obj in report.get("objects", []):
            page_ref = str(obj.get("page_ref") or f"page:{obj.get('page_number', 1)}")
            sc = get_scope(page_ref)
            obj_id = str(obj.get("object_id") or "")
            kind = str(obj.get("kind") or "unknown")
            bbox = _bbox2d_from_pdf(obj.get("bbox_pt"))
            geom = obj.get("geometry") or {}
            ev = obj.get("evidence") or {"source_type": "pdf", "page_ref": page_ref, "object_id": obj_id}

            if kind == "text":
                sc["annotations"].append({
                    "object_id": obj_id,
                    "handle": None,
                    "scope_id": page_ref,
                    "kind": "pdf_text",
                    "text": str(geom.get("text") or ""),
                    "dimtype": None,
                    "dimstyle": None,
                    "associated_handles": [],
                    "bbox": bbox,
                    "evidence": ev,
                })
                continue

            if bbox is not None:
                sc["geom_objects"].append({
                    "object_id": obj_id,
                    "handle": None,
                    "scope_id": page_ref,
                    "kind": kind,
                    "bbox": bbox,
                    "evidence": ev,
                })

            if kind == "vector_line":
                s, e = geom.get("start_pt"), geom.get("end_pt")
                if _is_finite_pt(s, 2) and _is_finite_pt(e, 2):
                    if math.hypot(float(e[0]) - float(s[0]), float(e[1]) - float(s[1])) > 1e-9:
                        sc["edges"].append({
                            "edge_id": obj_id,
                            "object_id": obj_id,
                            "handle": None,
                            "kind": "vector_line",
                            "p0": (float(s[0]), float(s[1]), 0.0),
                            "p1": (float(e[0]), float(e[1]), 0.0),
                            "bbox": bbox,
                            "evidence": ev,
                        })
                    else:
                        sc["insufficient_topology"].append({
                            "object_id": obj_id, "handle": None, "kind": kind,
                            "reason": "degenerate_zero_length_vector_line",
                        })
            elif kind == "vector_rect" and bbox is not None:
                x0, y0, x1, y1 = bbox
                if abs(x1 - x0) > 1e-9 and abs(y1 - y0) > 1e-9:
                    corners = [(x0, y0, 0.0), (x1, y0, 0.0), (x1, y1, 0.0), (x0, y1, 0.0)]
                    for ci in range(4):
                        sc["edges"].append({
                            "edge_id": f"{obj_id}:e{ci}",
                            "object_id": obj_id,
                            "handle": None,
                            "kind": "vector_rect_edge",
                            "p0": corners[ci],
                            "p1": corners[(ci + 1) % 4],
                            "bbox": bbox,
                            "evidence": ev,
                        })
                else:
                    sc["insufficient_topology"].append({
                        "object_id": obj_id, "handle": None, "kind": kind,
                        "reason": "degenerate_vector_rect",
                    })
            elif kind == "vector_curve":
                pts = geom.get("pts_pt") or []
                valid_pts = [(float(p[0]), float(p[1]), 0.0) for p in pts if _is_finite_pt(p, 2)]
                if len(valid_pts) >= 2:
                    added = 0
                    for pi in range(len(valid_pts) - 1):
                        p0, p1 = valid_pts[pi], valid_pts[pi + 1]
                        if math.hypot(p1[0] - p0[0], p1[1] - p0[1]) > 1e-9:
                            sc["edges"].append({
                                "edge_id": f"{obj_id}:s{pi}",
                                "object_id": obj_id,
                                "handle": None,
                                "kind": "vector_curve_segment",
                                "p0": p0,
                                "p1": p1,
                                "bbox": bbox,
                                "evidence": ev,
                            })
                            added += 1
                    if added == 0:
                        sc["insufficient_topology"].append({
                            "object_id": obj_id, "handle": None, "kind": kind,
                            "reason": "degenerate_vector_curve",
                        })
                else:
                    sc["insufficient_topology"].append({
                        "object_id": obj_id, "handle": None, "kind": kind,
                        "reason": "insufficient_curve_points",
                    })

    return scopes


def _build_topology_for_scope(scope_id: str, edges: list[dict[str, Any]], endpoint_tol: float) -> list[dict[str, Any]]:
    """Task A: Group connected edges into open chains or closed loop candidates."""
    if not edges:
        return []

    # Cluster 3D endpoints within endpoint_tol deterministically using a 3D spatial hash (27-neighbor lookup)
    nodes: list[tuple[float, float, float]] = []
    cell = max(endpoint_tol, 1e-6)
    inv_cell = 1.0 / cell
    node_grid: dict[tuple[int, int, int], list[int]] = defaultdict(list)

    def get_node(pt: tuple[float, float, float]) -> int:
        cx = math.floor(pt[0] * inv_cell)
        cy = math.floor(pt[1] * inv_cell)
        cz = math.floor(pt[2] * inv_cell)
        best_idx = None
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for dz in (-1, 0, 1):
                    for idx in node_grid.get((cx + dx, cy + dy, cz + dz), ()):
                        existing = nodes[idx]
                        if math.sqrt(
                            (pt[0] - existing[0]) ** 2
                            + (pt[1] - existing[1]) ** 2
                            + (pt[2] - existing[2]) ** 2
                        ) <= endpoint_tol:
                            if best_idx is None or idx < best_idx:
                                best_idx = idx
        if best_idx is not None:
            return best_idx
        new_idx = len(nodes)
        nodes.append(pt)
        node_grid[(cx, cy, cz)].append(new_idx)
        return new_idx

    edge_nodes: list[tuple[int, int]] = []
    adj_edges: dict[int, list[int]] = defaultdict(list)
    for e_idx, ed in enumerate(edges):
        u = get_node(ed["p0"])
        v = get_node(ed["p1"])
        edge_nodes.append((u, v))
        adj_edges[u].append(e_idx)
        adj_edges[v].append(e_idx)

    visited_edges = [False] * len(edges)
    chains: list[dict[str, Any]] = []
    chain_counter = 0

    for start_e in range(len(edges)):
        if visited_edges[start_e]:
            continue
        comp_edges: list[int] = []
        comp_nodes: set[int] = set()
        stack = [start_e]
        visited_edges[start_e] = True
        while stack:
            cur = stack.pop()
            comp_edges.append(cur)
            u, v = edge_nodes[cur]
            comp_nodes.add(u)
            comp_nodes.add(v)
            for node in (u, v):
                for nxt in adj_edges[node]:
                    if not visited_edges[nxt]:
                        visited_edges[nxt] = True
                        stack.append(nxt)

        # Degree per vertex within this component
        deg: Counter[int] = Counter()
        for e_idx in comp_edges:
            u, v = edge_nodes[e_idx]
            deg[u] += 1
            deg[v] += 1

        e_cnt = len(comp_edges)
        v_cnt = len(comp_nodes)
        cyclomatic = e_cnt - v_cnt + 1

        if e_cnt == 1 and v_cnt == 2:
            topo_kind = "single_segment"
        elif cyclomatic > 0 and all(deg[n] == 2 for n in comp_nodes) and e_cnt >= 3:
            topo_kind = "closed_loop_candidate"
        elif cyclomatic == 1 and e_cnt == 2 and v_cnt == 2 and all(deg[n] == 2 for n in comp_nodes):
            # BUG-04 fix: Validate 2-edge cycles geometrically (must include >=1 curve and distinct paths)
            ed0, ed1 = edges[comp_edges[0]], edges[comp_edges[1]]
            has_curve = bool(ed0.get("is_curved")) or bool(ed1.get("is_curved"))
            if not has_curve:
                topo_kind = "coincident_or_overlapping_pair"
            else:
                m0 = ed0.get("midpoint") or (
                    (ed0["p0"][0] + ed0["p1"][0]) * 0.5,
                    (ed0["p0"][1] + ed0["p1"][1]) * 0.5,
                    (ed0["p0"][2] + ed0["p1"][2]) * 0.5,
                )
                m1 = ed1.get("midpoint") or (
                    (ed1["p0"][0] + ed1["p1"][0]) * 0.5,
                    (ed1["p0"][1] + ed1["p1"][1]) * 0.5,
                    (ed1["p0"][2] + ed1["p1"][2]) * 0.5,
                )
                mid_dist = math.sqrt(sum((m0[k] - m1[k]) ** 2 for k in range(3)))
                if mid_dist > endpoint_tol:
                    topo_kind = "closed_loop_candidate"
                else:
                    topo_kind = "coincident_or_overlapping_pair"
        elif cyclomatic > 0:
            topo_kind = "branched_with_cycles_candidate"
        else:
            topo_kind = "open_chain"

        chain_counter += 1
        chain_id = f"{scope_id}:topo:{chain_counter:04d}"
        member_obj_ids = sorted({edges[i]["object_id"] for i in comp_edges})
        member_handles = sorted({edges[i]["handle"] for i in comp_edges if edges[i]["handle"]})
        comp_bboxes = [edges[i]["bbox"] for i in comp_edges if edges[i].get("bbox") is not None]

        chains.append({
            "chain_id": chain_id,
            "scope_id": scope_id,
            "classification": topo_kind,
            "edge_count": e_cnt,
            "vertex_count": v_cnt,
            "cycle_rank": cyclomatic,
            "member_object_ids": member_obj_ids,
            "member_handles": member_handles,
            "bbox_2d": _merge_bboxes(comp_bboxes),
            "evidence": {
                "scope_id": scope_id,
                "endpoint_tol": endpoint_tol,
                "sample_object_ids": member_obj_ids[:10],
            },
        })

    return chains


def _build_regions_for_scope(
    scope_id: str,
    geom_objects: list[dict[str, Any]],
    topo_chains: list[dict[str, Any]],
    region_margin_factor: float,
    absolute_margin: float | None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Task B: Spatial clustering of geometric objects into unlabeled region candidates."""
    if not geom_objects:
        return [], {"characteristic_scale": None, "margin_factor": region_margin_factor, "merge_margin": None}

    bboxes = [g["bbox"] for g in geom_objects]
    char_scale = _compute_characteristic_scale(bboxes)
    merge_margin = float(absolute_margin) if absolute_margin is not None else round(char_scale * region_margin_factor, 4)

    n = len(geom_objects)
    parent = list(range(n))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    # Uniform 2D spatial grid + large-bbox overflow list (exact same connected components, avoids O(N^2) blowup)
    cell = max(merge_margin, char_scale, 1e-6)
    inv_cell = 1.0 / cell
    half_m = merge_margin * 0.5
    grid: dict[tuple[int, int], list[int]] = defaultdict(list)
    large: list[int] = []
    max_cells = 64

    for i in range(n):
        bi = geom_objects[i]["bbox"]
        ix0 = math.floor((bi[0] - half_m) * inv_cell)
        ix1 = math.floor((bi[2] + half_m) * inv_cell)
        iy0 = math.floor((bi[1] - half_m) * inv_cell)
        iy1 = math.floor((bi[3] + half_m) * inv_cell)
        if (ix1 - ix0 + 1) * (iy1 - iy0 + 1) > max_cells:
            large.append(i)
        else:
            for ix in range(ix0, ix1 + 1):
                for iy in range(iy0, iy1 + 1):
                    grid[(ix, iy)].append(i)

    for bucket in grid.values():
        blen = len(bucket)
        if blen < 2:
            continue
        for a_i in range(blen):
            i = bucket[a_i]
            bi = geom_objects[i]["bbox"]
            for b_i in range(a_i + 1, blen):
                j = bucket[b_i]
                if find(i) != find(j) and _bbox_gap_2d(bi, geom_objects[j]["bbox"]) <= merge_margin:
                    union(i, j)

    for li in large:
        bi = geom_objects[li]["bbox"]
        for other in range(n):
            if other != li and find(li) != find(other) and _bbox_gap_2d(bi, geom_objects[other]["bbox"]) <= merge_margin:
                union(li, other)

    groups: dict[int, list[int]] = defaultdict(list)
    for i in range(n):
        groups[find(i)].append(i)

    # Map object_id -> chain_ids
    obj_to_chains: dict[str, list[str]] = defaultdict(list)
    for ch in topo_chains:
        for oid in ch["member_object_ids"]:
            obj_to_chains[oid].append(ch["chain_id"])

    regions: list[dict[str, Any]] = []
    # Sort deterministically by min object_id
    sorted_groups = sorted(groups.values(), key=lambda idxs: min(geom_objects[i]["object_id"] for i in idxs))
    for r_idx, idxs in enumerate(sorted_groups, start=1):
        region_id = f"{scope_id}:region:{r_idx:04d}"
        m_ids = sorted({geom_objects[i]["object_id"] for i in idxs})
        m_handles = sorted({geom_objects[i]["handle"] for i in idxs if geom_objects[i]["handle"]})
        r_chains = sorted({cid for oid in m_ids for cid in obj_to_chains.get(oid, [])})
        r_bbox = _merge_bboxes([geom_objects[i]["bbox"] for i in idxs])
        regions.append({
            "region_id": region_id,
            "scope_id": scope_id,
            "label": "UNLABELED_REGION_CANDIDATE",
            "member_count": len(m_ids),
            "member_object_ids": m_ids,
            "member_handles": m_handles,
            "topology_chain_ids": r_chains,
            "bbox_2d": r_bbox,
            "evidence": {
                "scope_id": scope_id,
                "merge_margin_used": merge_margin,
                "characteristic_scale": _r4(char_scale),
            },
        })

    return regions, {
        "characteristic_scale": _r4(char_scale),
        "margin_factor": region_margin_factor,
        "merge_margin": _r4(merge_margin),
    }


def _associate_annotations_for_scope(
    scope_id: str,
    fmt: str,
    annotations: list[dict[str, Any]],
    geom_objects: list[dict[str, Any]],
    regions: list[dict[str, Any]],
    char_scale: float | None,
    annotation_margin_factor: float,
    ambiguity_ratio: float,
) -> list[dict[str, Any]]:
    """Task C: Associate DIMENSION/TEXT/MTEXT/PDF text with geometry & regions, flagging ambiguity."""
    if not annotations:
        return []

    margin = (char_scale if char_scale is not None else 1.0) * annotation_margin_factor
    handle_to_obj = {g["handle"]: g for g in geom_objects if g.get("handle")}
    obj_to_region = {oid: r["region_id"] for r in regions for oid in r["member_object_ids"]}

    # Build 2D spatial grid over geometric objects for fast exact annotation proximity queries
    ann_cell = max(margin, char_scale if char_scale is not None else 1.0, 1e-6)
    ann_inv = 1.0 / ann_cell
    geom_grid: dict[tuple[int, int], list[int]] = defaultdict(list)
    geom_large: list[int] = []
    for gi, g in enumerate(geom_objects):
        gb = g["bbox"]
        gx0 = math.floor(gb[0] * ann_inv)
        gx1 = math.floor(gb[2] * ann_inv)
        gy0 = math.floor(gb[1] * ann_inv)
        gy1 = math.floor(gb[3] * ann_inv)
        if (gx1 - gx0 + 1) * (gy1 - gy0 + 1) > 64:
            geom_large.append(gi)
        else:
            for gx in range(gx0, gx1 + 1):
                for gy in range(gy0, gy1 + 1):
                    geom_grid[(gx, gy)].append(gi)

    results: list[dict[str, Any]] = []
    for ann in annotations:
        aid = ann["object_id"]
        kind = ann["kind"]
        abbox = ann.get("bbox")
        base_entry = {
            "annotation_id": aid,
            "handle": ann.get("handle"),
            "scope_id": scope_id,
            "kind": kind,
            "text": ann.get("text", ""),
            "paper_space_only": (fmt == "pdf"),
            "bbox_2d": [_r4(v) for v in abbox] if abbox else None,
            "evidence": ann.get("evidence"),
        }

        # Priority 1: Native DIMENSION with explicit associative handles
        if kind == "DIMENSION":
            base_entry["dimtype"] = ann.get("dimtype")
            base_entry["dimstyle"] = ann.get("dimstyle")
            explicit = [handle_to_obj[h]["object_id"] for h in ann.get("associated_handles", []) if h in handle_to_obj]
            if explicit:
                linked_regions = sorted({obj_to_region[oid] for oid in explicit if oid in obj_to_region})
                base_entry.update({
                    "status": "ASSOCIATED_NATIVE_DIMENSION",
                    "candidate_object_ids": sorted(explicit),
                    "candidate_region_ids": linked_regions,
                    "nearest_distance": 0.0,
                    "ambiguity_note": None,
                })
                results.append(base_entry)
                continue

        if abbox is None or not geom_objects:
            base_entry.update({
                "status": "UNASSOCIATED_INSUFFICIENT_GEOMETRY",
                "candidate_object_ids": [],
                "candidate_region_ids": [],
                "nearest_distance": None,
                "ambiguity_note": "Missing annotation bounding box or no geometric targets in scope.",
            })
            results.append(base_entry)
            continue

        cand_indices: set[int] = set(geom_large)
        ax0 = math.floor((abbox[0] - margin) * ann_inv)
        ax1 = math.floor((abbox[2] + margin) * ann_inv)
        ay0 = math.floor((abbox[1] - margin) * ann_inv)
        ay1 = math.floor((abbox[3] + margin) * ann_inv)
        if (ax1 - ax0 + 1) * (ay1 - ay0 + 1) > 256:
            cand_indices = set(range(len(geom_objects)))
        else:
            for gx in range(ax0, ax1 + 1):
                for gy in range(ay0, ay1 + 1):
                    cand_indices.update(geom_grid.get((gx, gy), ()))

        scored: list[tuple[float, dict[str, Any]]] = []
        for gi in cand_indices:
            g = geom_objects[gi]
            d = _bbox_gap_2d(abbox, g["bbox"])
            if d <= margin:
                scored.append((d, g))
        scored.sort(key=lambda item: (item[0], item[1]["object_id"]))

        if not scored:
            base_entry.update({
                "status": "UNASSOCIATED",
                "candidate_object_ids": [],
                "candidate_region_ids": [],
                "nearest_distance": None,
                "ambiguity_note": f"No geometric object within adaptive margin {_r4(margin)}.",
            })
            results.append(base_entry)
            continue

        d1 = scored[0][0]
        # Check ambiguity against competing objects (or competing regions)
        near_competing = [
            item for item in scored[1:]
            if (d1 == 0.0 and item[0] <= 1e-6) or (item[0] > 0.0 and (d1 / item[0]) > ambiguity_ratio)
        ]

        if kind == "DIMENSION":
            status = "NATIVE_DIMENSION_NEEDS_VERIFICATION"
            top_items = [scored[0]] + near_competing[:4]
            note = "Native DIMENSION lacks explicit entity references in parser output; spatial candidates require verification."
        elif near_competing:
            status = "AMBIGUOUS_CANDIDATE_NEEDS_VERIFICATION"
            top_items = [scored[0]] + near_competing[:4]
            note = (
                f"Multiple geometric targets at comparable distance (nearest={_r4(d1)}, "
                f"competing={_r4(near_competing[0][0])}); manual verification required."
            )
        else:
            status = "CANDIDATE_LINK_NEEDS_VERIFICATION"
            top_items = [scored[0]]
            note = "Spatial proximity candidate only; not a verified engineering binding."

        cand_oids = [item[1]["object_id"] for item in top_items]
        cand_regions = sorted({obj_to_region[oid] for oid in cand_oids if oid in obj_to_region})
        base_entry.update({
            "status": status,
            "candidate_object_ids": cand_oids,
            "candidate_region_ids": cand_regions,
            "nearest_distance": _r4(d1),
            "adaptive_margin_used": _r4(margin),
            "ambiguity_note": note,
        })
        results.append(base_entry)

    return results


def analyze_drawing_structure(
    parser_report: dict[str, Any],
    *,
    endpoint_tol: float = 1e-3,
    region_margin_factor: float = 0.5,
    absolute_region_margin: float | None = None,
    annotation_margin_factor: float = 1.0,
    ambiguity_ratio: float = 0.5,
    relationship_mode: str = "exact",
    max_candidate_pairs: int = 50000,
    max_output_relations: int = 10000,
) -> dict[str, Any]:
    """Analyze DXF or PDF parser JSON into topology, region candidates, and annotation associations."""
    fmt = _detect_input_format(parser_report)
    scopes = _extract_scope_records(parser_report, fmt)

    all_chains: list[dict[str, Any]] = []
    all_regions: list[dict[str, Any]] = []
    all_annotations: list[dict[str, Any]] = []
    all_insufficient: list[dict[str, Any]] = []
    scope_summaries: dict[str, Any] = {}
    reused_dxf_relationships: dict[str, Any] = {}

    for scope_id in sorted(scopes.keys()):
        sc = scopes[scope_id]

        # Reuse M2-02 / M2-04 geometric relationships for DXF layouts
        if fmt == "dxf" and sc["raw_dxf_entities"]:
            rel = analyze_layout_relationships(
                scope_id,
                sc["raw_dxf_entities"],
                mode=relationship_mode,
                max_candidate_pairs=max_candidate_pairs,
                max_output_relations=max_output_relations,
            )
            reused_dxf_relationships[scope_id] = {
                "mode": rel.get("mode"),
                "analysis_completeness": rel.get("analysis_completeness"),
                "line_relationships_count": len(rel.get("line_relationships", [])),
                "circle_relationships_count": len(rel.get("circle_relationships", [])),
                "checked_line_candidate_pairs": rel.get("checked_line_candidate_pairs"),
                "checked_circle_pairs": rel.get("checked_circle_pairs"),
                "total_possible_line_pairs": rel.get("total_possible_line_pairs"),
                "total_possible_circle_pairs": rel.get("total_possible_circle_pairs"),
                "truncated": rel.get("truncated"),
                "workload_accounting": rel.get("workload_accounting"),
                "directional_candidate_statistics": rel.get("directional_candidate_statistics"),
            }

        chains = _build_topology_for_scope(scope_id, sc["edges"], endpoint_tol=endpoint_tol)
        regions, reg_meta = _build_regions_for_scope(
            scope_id,
            sc["geom_objects"],
            chains,
            region_margin_factor=region_margin_factor,
            absolute_margin=absolute_region_margin,
        )
        anns = _associate_annotations_for_scope(
            scope_id,
            fmt,
            sc["annotations"],
            sc["geom_objects"],
            regions,
            char_scale=reg_meta["characteristic_scale"],
            annotation_margin_factor=annotation_margin_factor,
            ambiguity_ratio=ambiguity_ratio,
        )

        all_chains.extend(chains)
        all_regions.extend(regions)
        all_annotations.extend(anns)
        all_insufficient.extend(sc["insufficient_topology"])

        scope_summaries[scope_id] = {
            "geometric_objects_count": len(sc["geom_objects"]),
            "topology_edges_count": len(sc["edges"]),
            "insufficient_topology_count": len(sc["insufficient_topology"]),
            "topology_chains_count": len(chains),
            "topology_counts_by_classification": dict(sorted(Counter(c["classification"] for c in chains).items())),
            "region_candidates_count": len(regions),
            "region_clustering_config": reg_meta,
            "annotations_count": len(anns),
            "annotation_counts_by_status": dict(sorted(Counter(a["status"] for a in anns).items())),
        }

    # Task D: Build queryable index by object_id and region_id
    by_object_id: dict[str, dict[str, Any]] = {}
    for scope_id, sc in scopes.items():
        for g in sc["geom_objects"]:
            by_object_id[g["object_id"]] = {
                "scope_id": scope_id,
                "handle": g.get("handle"),
                "kind": g["kind"],
                "topology_chain_ids": [],
                "region_id": None,
                "linked_annotation_ids": [],
            }
    for ch in all_chains:
        for oid in ch["member_object_ids"]:
            if oid in by_object_id:
                by_object_id[oid]["topology_chain_ids"].append(ch["chain_id"])
    for reg in all_regions:
        for oid in reg["member_object_ids"]:
            if oid in by_object_id:
                by_object_id[oid]["region_id"] = reg["region_id"]
    for ann in all_annotations:
        for oid in ann.get("candidate_object_ids", []):
            if oid in by_object_id:
                by_object_id[oid]["linked_annotation_ids"].append(ann["annotation_id"])

    by_region_id: dict[str, dict[str, Any]] = {}
    for reg in all_regions:
        rid = reg["region_id"]
        linked_anns = sorted({
            ann["annotation_id"]
            for ann in all_annotations
            if rid in ann.get("candidate_region_ids", [])
        })
        by_region_id[rid] = {
            "scope_id": reg["scope_id"],
            "member_object_ids": reg["member_object_ids"],
            "topology_chain_ids": reg["topology_chain_ids"],
            "linked_annotation_ids": linked_anns,
        }

    return {
        "schema_version": SCHEMA_VERSION,
        "representation": REPRESENTATION_VERSION,
        "source_format": fmt,
        "source": parser_report.get("source", {}),
        "summary": {
            "scopes_count": len(scopes),
            "total_topology_chains": len(all_chains),
            "topology_counts_by_classification": dict(sorted(Counter(c["classification"] for c in all_chains).items())),
            "total_insufficient_topology_objects": len(all_insufficient),
            "total_region_candidates": len(all_regions),
            "total_annotations": len(all_annotations),
            "annotation_counts_by_status": dict(sorted(Counter(a["status"] for a in all_annotations).items())),
        },
        "scopes": scope_summaries,
        "reused_dxf_relationships": reused_dxf_relationships if fmt == "dxf" else None,
        "topology": {
            "chains": all_chains,
            "insufficient_geometry_objects": all_insufficient,
        },
        "regions": all_regions,
        "annotations": all_annotations,
        "query_index": {
            "by_object_id": by_object_id,
            "by_region_id": by_region_id,
        },
        "limitations": [
            "Closed loop candidates are geometric cycles only; never inferred as solid material, holes, or pockets.",
            "Region candidates are unlabeled spatial clusters; never inferred as Front/Top/Side/Section views without verified evidence.",
            "DXF ARC, LWPOLYLINE, POLYLINE, and SPLINE vertex geometry are not exported by CAD Parser M0 and are flagged in insufficient_geometry_objects.",
            "Spatial text associations are unverified candidates; ambiguous associations are explicitly flagged.",
            "Missing dimension values are never fabricated; tolerances and engineering functions are never inferred from standalone text.",
            "PDF paper distances are NOT manufacturing dimensions.",
        ],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="AI CAD Copilot M2-03C: Drawing Structure & Annotation Analyzer (read-only)."
    )
    parser.add_argument("input_json", type=Path, help="Path to cad_entities.json (DXF) or pdf_report.json (PDF)")
    parser.add_argument("--out", type=Path, default=None, help="Output path for structure_report.json (must not exist)")
    parser.add_argument("--endpoint-tol", type=float, default=1e-3, help="Endpoint connection tolerance")
    parser.add_argument("--region-margin-factor", type=float, default=0.5, help="Adaptive region clustering margin factor")
    parser.add_argument("--annotation-margin-factor", type=float, default=1.0, help="Adaptive annotation search margin factor")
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
    out_path = args.out or (in_path.parent / f"{in_path.stem}_structure.json")
    if out_path.suffix.lower() != ".json":
        print("LỖI: Tệp đầu ra bắt buộc phải có phần mở rộng .json.", file=sys.stderr)
        return 2
    if in_path.resolve() == out_path.resolve() or out_path.exists():
        print("LỖI: Không được ghi đè tệp đầu vào hoặc tệp đã tồn tại.", file=sys.stderr)
        return 2
    try:
        raw = json.loads(in_path.read_text(encoding="utf-8"))
        report = analyze_drawing_structure(
            raw,
            endpoint_tol=args.endpoint_tol,
            region_margin_factor=args.region_margin_factor,
            annotation_margin_factor=args.annotation_margin_factor,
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

    s = report["summary"]
    print(
        f"THÀNH CÔNG — {s['total_topology_chains']} chuỗi hình học, "
        f"{s['total_region_candidates']} ứng viên vùng, {s['total_annotations']} ghi chú."
    )
    print(f"Kết quả: {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
