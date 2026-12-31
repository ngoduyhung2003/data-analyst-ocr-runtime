#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""AI CAD Copilot M2-02: Deterministic 3D geometric relationship detection.

Computes LINE-LINE and CIRCLE-CIRCLE relationships within the same layout.
Offline, deterministic, read-only; never calls an LLM and never infers engineering function.
"""
from __future__ import annotations

import math
from collections import Counter


def _is_finite_vec3(v) -> bool:
    if not isinstance(v, (list, tuple)) or len(v) != 3:
        return False
    return all(isinstance(c, (int, float)) and not isinstance(c, bool) and math.isfinite(c) for c in v)


def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _add(a, b):
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def _scale(v, s: float):
    return (v[0] * s, v[1] * s, v[2] * s)


def _dot(a, b) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross(a, b):
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def _norm(v) -> float:
    return math.sqrt(_dot(v, v))


def _dist(a, b) -> float:
    return _norm(_sub(a, b))


def _unit(v):
    if not _is_finite_vec3(v):
        return None
    m = _norm(v)
    if m <= 0.0 or not math.isfinite(m):
        return None
    return (v[0] / m, v[1] / m, v[2] / m)


def _clamp01(x: float) -> float:
    return 0.0 if x < 0.0 else (1.0 if x > 1.0 else x)


def segment_closest_distance_3d(p1, p2, q1, q2):
    """Exact 3D closest distance between finite segments [p1, p2] and [q1, q2].

    Returns (distance, closest_pt_on_p, closest_pt_on_q).
    Properly distinguishes intersecting segments from 3D skew lines.
    """
    d1 = _sub(p2, p1)
    d2 = _sub(q2, q1)
    r = _sub(p1, q1)
    a = _dot(d1, d1)
    e = _dot(d2, d2)
    f = _dot(d2, r)
    eps_sq = 1e-24

    if a <= eps_sq and e <= eps_sq:
        return _dist(p1, q1), p1, q1
    if a <= eps_sq:
        s = 0.0
        t = _clamp01(f / e)
    else:
        c = _dot(d1, r)
        if e <= eps_sq:
            t = 0.0
            s = _clamp01(-c / a)
        else:
            b = _dot(d1, d2)
            denom = a * e - b * b
            if denom > 1e-12 * a * e:
                s = _clamp01((b * f - c * e) / denom)
            else:
                s = 0.0
            t = (b * s + f) / e
            if t < 0.0:
                t = 0.0
                s = _clamp01(-c / a)
            elif t > 1.0:
                t = 1.0
                s = _clamp01((b - c) / a)

    c1 = _add(p1, _scale(d1, s))
    c2 = _add(q1, _scale(d2, t))
    return _dist(c1, c2), c1, c2


def analyze_layout_relationships(
    layout_name: str,
    entities: list[dict],
    *,
    dist_tol: float = 1e-4,
    angle_tol: float = 1e-6,
) -> dict:
    """Compute LINE-LINE and CIRCLE-CIRCLE geometric relationships within one layout."""
    tol_meta = {"dist_tol": dist_tol, "angle_tol": angle_tol}
    lines = []
    degenerate_lines = 0
    circles = []
    missing_plane_circles = 0

    for ent in entities:
        if not isinstance(ent, dict):
            continue
        etype = str(ent.get("type") or "")
        handle = str(ent.get("handle") or "")
        geom = ent.get("geometry") if isinstance(ent.get("geometry"), dict) else {}

        if etype == "LINE":
            p1, p2 = geom.get("start"), geom.get("end")
            if not (_is_finite_vec3(p1) and _is_finite_vec3(p2)):
                degenerate_lines += 1
                continue
            seg_len = _dist(p1, p2)
            if seg_len <= dist_tol:
                degenerate_lines += 1
                continue
            u = _unit(_sub(p2, p1))
            lines.append((handle, tuple(float(x) for x in p1), tuple(float(x) for x in p2), u))
        elif etype == "CIRCLE":
            rad = geom.get("radius")
            if not (isinstance(rad, (int, float)) and not isinstance(rad, bool) and math.isfinite(rad) and rad > 0):
                continue
            c_wcs = geom.get("center_wcs")
            norm = _unit(geom.get("extrusion"))
            if not (_is_finite_vec3(c_wcs) and norm is not None):
                missing_plane_circles += 1
                continue
            circles.append((handle, tuple(float(x) for x in c_wcs), float(rad), norm))

    line_rels = []
    n_l = len(lines)
    for i in range(n_l):
        h1, p1, p2, u1 = lines[i]
        for j in range(i + 1, n_l):
            h2, q1, q2, u2 = lines[j]
            handles = sorted([h1, h2])
            dot_abs = abs(_dot(u1, u2))
            seg_dist, cp1, cp2 = segment_closest_distance_3d(p1, p2, q1, q2)

            is_parallel = dot_abs >= 1.0 - angle_tol
            is_perp = dot_abs <= angle_tol
            is_collinear = False
            if is_parallel:
                is_collinear = (
                    _norm(_cross(_sub(q1, p1), u1)) <= dist_tol
                    and _norm(_cross(_sub(q2, p1), u1)) <= dist_tol
                    and _norm(_cross(_sub(p1, q1), u2)) <= dist_tol
                    and _norm(_cross(_sub(p2, q1), u2)) <= dist_tol
                )

            if is_collinear:
                line_rels.append({
                    "type": "COLLINEAR",
                    "handles": handles,
                    "layout": layout_name,
                    "evidence": {"dot_abs": round(dot_abs, 8), "segment_distance": round(seg_dist, 8)},
                    "tolerances": tol_meta,
                    "status": "OBSERVED",
                })
            elif is_parallel:
                line_rels.append({
                    "type": "PARALLEL",
                    "handles": handles,
                    "layout": layout_name,
                    "evidence": {"dot_abs": round(dot_abs, 8), "segment_distance": round(seg_dist, 8)},
                    "tolerances": tol_meta,
                    "status": "OBSERVED",
                })
            elif is_perp:
                line_rels.append({
                    "type": "PERPENDICULAR",
                    "handles": handles,
                    "layout": layout_name,
                    "evidence": {"dot_abs": round(dot_abs, 8), "segment_distance": round(seg_dist, 8)},
                    "tolerances": tol_meta,
                    "status": "OBSERVED",
                })

            # Endpoint coincidence check
            shared_pts = []
            for a_pt in (p1, p2):
                for b_pt in (q1, q2):
                    if _dist(a_pt, b_pt) <= dist_tol:
                        shared_pts.append([round((a_pt[k] + b_pt[k]) * 0.5, 6) for k in range(3)])
            if shared_pts:
                line_rels.append({
                    "type": "SHARED_ENDPOINT",
                    "handles": handles,
                    "layout": layout_name,
                    "evidence": {"shared_points": shared_pts, "segment_distance": round(seg_dist, 8)},
                    "tolerances": tol_meta,
                    "status": "OBSERVED",
                })
            elif not is_collinear and seg_dist <= dist_tol:
                mid = [round((cp1[k] + cp2[k]) * 0.5, 6) for k in range(3)]
                line_rels.append({
                    "type": "INTERSECTING_SEGMENTS",
                    "handles": handles,
                    "layout": layout_name,
                    "evidence": {"intersection_point": mid, "segment_distance": round(seg_dist, 8)},
                    "tolerances": tol_meta,
                    "status": "OBSERVED",
                })

    circle_rels = []
    n_c = len(circles)
    for i in range(n_c):
        h1, c1, r1, n1 = circles[i]
        for j in range(i + 1, n_c):
            h2, c2, r2, n2 = circles[j]
            if abs(_dot(n1, n2)) < 1.0 - angle_tol:
                continue  # Different plane orientation
            plane_offset = abs(_dot(_sub(c2, c1), n1))
            if plane_offset > dist_tol:
                continue  # Parallel offset planes

            handles = sorted([h1, h2])
            d = _dist(c1, c2)
            r_sum = r1 + r2
            r_diff = abs(r1 - r2)
            base_ev = {
                "center_distance": round(d, 8),
                "plane_offset": round(plane_offset, 8),
                "radii": sorted([round(r1, 6), round(r2, 6)]),
            }

            if d <= dist_tol:
                circle_rels.append({
                    "type": "CONCENTRIC",
                    "handles": handles,
                    "layout": layout_name,
                    "evidence": base_ev,
                    "tolerances": tol_meta,
                    "status": "OBSERVED",
                })
                if r_diff > dist_tol:
                    outer_h, inner_h = (h1, h2) if r1 > r2 else (h2, h1)
                    circle_rels.append({
                        "type": "CONTAINED",
                        "handles": handles,
                        "layout": layout_name,
                        "evidence": {**base_ev, "outer_handle": outer_h, "inner_handle": inner_h},
                        "tolerances": tol_meta,
                        "status": "OBSERVED",
                    })
            elif abs(d - r_sum) <= dist_tol:
                circle_rels.append({
                    "type": "TANGENT_EXTERNAL",
                    "handles": handles,
                    "layout": layout_name,
                    "evidence": base_ev,
                    "tolerances": tol_meta,
                    "status": "OBSERVED",
                })
            elif r_diff > dist_tol and abs(d - r_diff) <= dist_tol:
                outer_h, inner_h = (h1, h2) if r1 > r2 else (h2, h1)
                circle_rels.append({
                    "type": "TANGENT_INTERNAL",
                    "handles": handles,
                    "layout": layout_name,
                    "evidence": {**base_ev, "outer_handle": outer_h, "inner_handle": inner_h},
                    "tolerances": tol_meta,
                    "status": "OBSERVED",
                })
            elif r_diff + dist_tol < d < r_sum - dist_tol:
                circle_rels.append({
                    "type": "INTERSECTING_CIRCLES",
                    "handles": handles,
                    "layout": layout_name,
                    "evidence": base_ev,
                    "tolerances": tol_meta,
                    "status": "OBSERVED",
                })
            elif r_diff > dist_tol and d < r_diff - dist_tol:
                outer_h, inner_h = (h1, h2) if r1 > r2 else (h2, h1)
                circle_rels.append({
                    "type": "CONTAINED",
                    "handles": handles,
                    "layout": layout_name,
                    "evidence": {**base_ev, "outer_handle": outer_h, "inner_handle": inner_h},
                    "tolerances": tol_meta,
                    "status": "OBSERVED",
                })

    counts = Counter(r["type"] for r in line_rels + circle_rels)
    return {
        "line_relationships": line_rels,
        "circle_relationships": circle_rels,
        "skipped": {
            "degenerate_lines": degenerate_lines,
            "circles_missing_plane": missing_plane_circles,
        },
        "summary_counts": dict(sorted(counts.items())),
    }
