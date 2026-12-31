#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""AI CAD Copilot M2-02 / M2-04-R01: Deterministic 3D geometric relationship detection.

Computes LINE-LINE and CIRCLE-CIRCLE relationships within the same layout.
M2-04-R01 corrective patch:
  - BUG-01: Orientation bucket counts are reported strictly as unverified directional
    candidate statistics (never as a verified lower bound).
  - BUG-02: Global bounded workload budget (`max_candidate_pairs`, `max_output_relations`)
    is enforced across the combined LINE + CIRCLE workload before materialization, with
    lazy CIRCLE iteration and explicit workload accounting.

Offline, deterministic, read-only; never calls an LLM and never infers engineering function.
"""
from __future__ import annotations

import math
import statistics
from collections import Counter, defaultdict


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


def _canonical_unit(u: tuple[float, float, float]) -> tuple[float, float, float]:
    """Canonicalize direction vector sign so u and -u map to the same hemisphere."""
    for c in u:
        if abs(c) > 1e-12:
            return u if c > 0.0 else (-u[0], -u[1], -u[2])
    return u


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


def _aabb_overlap_3d(a, b, tol: float) -> bool:
    return (
        a[0] - tol <= b[3] and b[0] - tol <= a[3]
        and a[1] - tol <= b[4] and b[1] - tol <= a[4]
        and a[2] - tol <= b[5] and b[2] - tol <= a[5]
    )


def _contact_candidate_pairs_3d(
    aabbs: list[tuple[float, float, float, float, float, float]],
    tol: float,
    max_pairs: int | None = None,
) -> tuple[list[tuple[int, int]], bool]:
    """Find pairs (i, j) whose 3D AABBs overlap within `tol` using a uniform 2D grid + large-item list.

    Enforces `max_pairs` before materializing beyond budget; guaranteed zero false negatives when not truncated.
    """
    n = len(aabbs)
    if n < 2 or (max_pairs is not None and max_pairs <= 0):
        return [], (n >= 2 and max_pairs is not None and max_pairs <= 0)

    spans = [max(b[3] - b[0], b[4] - b[1]) for b in aabbs]
    positive_spans = [s for s in spans if s > 1e-9]
    cell = float(statistics.median(positive_spans)) if positive_spans else 1.0
    cell = max(cell, tol * 10.0, 1e-3)
    inv_cell = 1.0 / cell

    grid: dict[tuple[int, int], list[int]] = defaultdict(list)
    large: list[int] = []
    max_cells_per_item = 64

    for idx, b in enumerate(aabbs):
        ix0 = math.floor((b[0] - tol) * inv_cell)
        ix1 = math.floor((b[3] + tol) * inv_cell)
        iy0 = math.floor((b[1] - tol) * inv_cell)
        iy1 = math.floor((b[4] + tol) * inv_cell)
        if (ix1 - ix0 + 1) * (iy1 - iy0 + 1) > max_cells_per_item:
            large.append(idx)
        else:
            for ix in range(ix0, ix1 + 1):
                for iy in range(iy0, iy1 + 1):
                    grid[(ix, iy)].append(idx)

    seen: set[tuple[int, int]] = set()
    candidates: list[tuple[int, int]] = []

    def try_add(i: int, j: int) -> bool:
        pair = (i, j) if i < j else (j, i)
        if pair in seen:
            return True
        if not _aabb_overlap_3d(aabbs[pair[0]], aabbs[pair[1]], tol):
            return True
        seen.add(pair)
        if max_pairs is not None and len(candidates) >= max_pairs:
            return False
        candidates.append(pair)
        return True

    for bucket in grid.values():
        blen = len(bucket)
        if blen < 2:
            continue
        for a_i in range(blen):
            i = bucket[a_i]
            for b_i in range(a_i + 1, blen):
                if not try_add(i, bucket[b_i]):
                    candidates.sort()
                    return candidates, True

    for li in large:
        for other in range(n):
            if other == li:
                continue
            if not try_add(li, other):
                candidates.sort()
                return candidates, True

    candidates.sort()
    return candidates, False


def _evaluate_line_pair(
    layout_name: str,
    l1: tuple,
    l2: tuple,
    dist_tol: float,
    angle_tol: float,
    tol_meta: dict,
    *,
    include_directional: bool = True,
    include_contact: bool = True,
) -> list[dict]:
    """Exact evaluation of one LINE-LINE pair (shared by exact and bounded modes)."""
    h1, p1, p2, u1 = l1
    h2, q1, q2, u2 = l2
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

    out: list[dict] = []
    if include_directional:
        if is_collinear:
            out.append({
                "type": "COLLINEAR",
                "handles": handles,
                "layout": layout_name,
                "evidence": {"dot_abs": round(dot_abs, 8), "segment_distance": round(seg_dist, 8)},
                "tolerances": tol_meta,
                "status": "OBSERVED",
            })
        elif is_parallel:
            out.append({
                "type": "PARALLEL",
                "handles": handles,
                "layout": layout_name,
                "evidence": {"dot_abs": round(dot_abs, 8), "segment_distance": round(seg_dist, 8)},
                "tolerances": tol_meta,
                "status": "OBSERVED",
            })
        elif is_perp:
            out.append({
                "type": "PERPENDICULAR",
                "handles": handles,
                "layout": layout_name,
                "evidence": {"dot_abs": round(dot_abs, 8), "segment_distance": round(seg_dist, 8)},
                "tolerances": tol_meta,
                "status": "OBSERVED",
            })

    if include_contact:
        shared_pts = []
        for a_pt in (p1, p2):
            for b_pt in (q1, q2):
                if _dist(a_pt, b_pt) <= dist_tol:
                    shared_pts.append([round((a_pt[k] + b_pt[k]) * 0.5, 6) for k in range(3)])
        if shared_pts:
            out.append({
                "type": "SHARED_ENDPOINT",
                "handles": handles,
                "layout": layout_name,
                "evidence": {"shared_points": shared_pts, "segment_distance": round(seg_dist, 8)},
                "tolerances": tol_meta,
                "status": "OBSERVED",
            })
        elif not is_collinear and seg_dist <= dist_tol:
            mid = [round((cp1[k] + cp2[k]) * 0.5, 6) for k in range(3)]
            out.append({
                "type": "INTERSECTING_SEGMENTS",
                "handles": handles,
                "layout": layout_name,
                "evidence": {"intersection_point": mid, "segment_distance": round(seg_dist, 8)},
                "tolerances": tol_meta,
                "status": "OBSERVED",
            })
    return out


def _evaluate_circle_pair(
    layout_name: str,
    c_item1: tuple,
    c_item2: tuple,
    dist_tol: float,
    angle_tol: float,
    tol_meta: dict,
) -> list[dict]:
    """Exact evaluation of one CIRCLE-CIRCLE pair."""
    h1, c1, r1, n1 = c_item1
    h2, c2, r2, n2 = c_item2
    if abs(_dot(n1, n2)) < 1.0 - angle_tol:
        return []
    plane_offset = abs(_dot(_sub(c2, c1), n1))
    if plane_offset > dist_tol:
        return []

    handles = sorted([h1, h2])
    d = _dist(c1, c2)
    r_sum = r1 + r2
    r_diff = abs(r1 - r2)
    base_ev = {
        "center_distance": round(d, 8),
        "plane_offset": round(plane_offset, 8),
        "radii": sorted([round(r1, 6), round(r2, 6)]),
    }
    out: list[dict] = []
    if d <= dist_tol:
        out.append({
            "type": "CONCENTRIC",
            "handles": handles,
            "layout": layout_name,
            "evidence": base_ev,
            "tolerances": tol_meta,
            "status": "OBSERVED",
        })
        if r_diff > dist_tol:
            outer_h, inner_h = (h1, h2) if r1 > r2 else (h2, h1)
            out.append({
                "type": "CONTAINED",
                "handles": handles,
                "layout": layout_name,
                "evidence": {**base_ev, "outer_handle": outer_h, "inner_handle": inner_h},
                "tolerances": tol_meta,
                "status": "OBSERVED",
            })
    elif abs(d - r_sum) <= dist_tol:
        out.append({
            "type": "TANGENT_EXTERNAL",
            "handles": handles,
            "layout": layout_name,
            "evidence": base_ev,
            "tolerances": tol_meta,
            "status": "OBSERVED",
        })
    elif r_diff > dist_tol and abs(d - r_diff) <= dist_tol:
        outer_h, inner_h = (h1, h2) if r1 > r2 else (h2, h1)
        out.append({
            "type": "TANGENT_INTERNAL",
            "handles": handles,
            "layout": layout_name,
            "evidence": {**base_ev, "outer_handle": outer_h, "inner_handle": inner_h},
            "tolerances": tol_meta,
            "status": "OBSERVED",
        })
    elif d < r_diff - dist_tol:
        outer_h, inner_h = (h1, h2) if r1 > r2 else (h2, h1)
        out.append({
            "type": "CONTAINED",
            "handles": handles,
            "layout": layout_name,
            "evidence": {**base_ev, "outer_handle": outer_h, "inner_handle": inner_h},
            "tolerances": tol_meta,
            "status": "OBSERVED",
        })
    elif r_diff + dist_tol < d < r_sum - dist_tol:
        out.append({
            "type": "INTERSECTING_CIRCLES",
            "handles": handles,
            "layout": layout_name,
            "evidence": base_ev,
            "tolerances": tol_meta,
            "status": "OBSERVED",
        })
    return out


def analyze_layout_relationships(
    layout_name: str,
    entities: list[dict],
    *,
    dist_tol: float = 1e-4,
    angle_tol: float = 1e-6,
    mode: str = "exact",
    max_candidate_pairs: int = 50000,
    max_output_relations: int = 10000,
) -> dict:
    """Compute LINE-LINE and CIRCLE-CIRCLE geometric relationships within one layout.

    Modes:
      - "exact" (default): Full exact pairwise semantics preserved for all directional & contact relations.
      - "bounded": Global candidate-pair and output-relation budgets enforced across the combined
        LINE + CIRCLE workload (allocation: sequential LINE contact candidates then lazy CIRCLE pairs),
        with unverified directional candidate statistics (never claimed as a verified lower bound).
    """
    if mode not in ("exact", "bounded"):
        raise ValueError(f"Unsupported mode: {mode!r}; expected 'exact' or 'bounded'.")
    if not isinstance(max_candidate_pairs, int) or isinstance(max_candidate_pairs, bool) or max_candidate_pairs <= 0:
        raise ValueError(f"max_candidate_pairs must be a positive integer, got {max_candidate_pairs!r}.")
    if not isinstance(max_output_relations, int) or isinstance(max_output_relations, bool) or max_output_relations <= 0:
        raise ValueError(f"max_output_relations must be a positive integer, got {max_output_relations!r}.")

    tol_meta = {"dist_tol": dist_tol, "angle_tol": angle_tol}
    lines = []
    line_aabbs = []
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
            p1t = (float(p1[0]), float(p1[1]), float(p1[2]))
            p2t = (float(p2[0]), float(p2[1]), float(p2[2]))
            u = _unit(_sub(p2t, p1t))
            lines.append((handle, p1t, p2t, u))
            line_aabbs.append((
                min(p1t[0], p2t[0]), min(p1t[1], p2t[1]), min(p1t[2], p2t[2]),
                max(p1t[0], p2t[0]), max(p1t[1], p2t[1]), max(p1t[2], p2t[2]),
            ))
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

    n_l = len(lines)
    n_c = len(circles)
    total_possible_line_pairs = n_l * (n_l - 1) // 2
    total_possible_circle_pairs = n_c * (n_c - 1) // 2
    total_eligible_pairs = total_possible_line_pairs + total_possible_circle_pairs

    line_rels: list[dict] = []
    circle_rels: list[dict] = []
    examined_line_pairs = 0
    examined_circle_pairs = 0
    generated_relations = 0
    candidate_budget_exhausted = False
    output_budget_exhausted = False
    directional_candidate_statistics: dict | None = None

    if mode == "exact":
        for i in range(n_l):
            for j in range(i + 1, n_l):
                examined_line_pairs += 1
                rels = _evaluate_line_pair(layout_name, lines[i], lines[j], dist_tol, angle_tol, tol_meta)
                generated_relations += len(rels)
                line_rels.extend(rels)
        for i in range(n_c):
            for j in range(i + 1, n_c):
                examined_circle_pairs += 1
                rels = _evaluate_circle_pair(layout_name, circles[i], circles[j], dist_tol, angle_tol, tol_meta)
                generated_relations += len(rels)
                circle_rels.extend(rels)
        analysis_completeness = "EXACT_COMPLETE"
    else:
        # Bounded mode: enforce global budgets sequentially (LINE contact candidates, then lazy CIRCLE pairs)
        contact_cands, line_cands_truncated = _contact_candidate_pairs_3d(
            line_aabbs, dist_tol, max_pairs=max_candidate_pairs
        )
        if line_cands_truncated:
            candidate_budget_exhausted = True

        for i, j in contact_cands:
            if examined_line_pairs >= max_candidate_pairs:
                candidate_budget_exhausted = True
                break
            if len(line_rels) >= max_output_relations:
                output_budget_exhausted = True
                break
            examined_line_pairs += 1
            rels = _evaluate_line_pair(
                layout_name, lines[i], lines[j], dist_tol, angle_tol, tol_meta,
                include_directional=True, include_contact=True,
            )
            generated_relations += len(rels)
            rem_out = max_output_relations - len(line_rels)
            if len(rels) > rem_out:
                line_rels.extend(rels[:rem_out])
                output_budget_exhausted = True
                break
            line_rels.extend(rels)

        # Lazy CIRCLE iteration sharing the remaining global candidate & output budgets
        stop_circles = False
        for i in range(n_c):
            if stop_circles:
                break
            for j in range(i + 1, n_c):
                if examined_line_pairs + examined_circle_pairs >= max_candidate_pairs:
                    candidate_budget_exhausted = True
                    stop_circles = True
                    break
                if len(line_rels) + len(circle_rels) >= max_output_relations:
                    output_budget_exhausted = True
                    stop_circles = True
                    break
                examined_circle_pairs += 1
                rels = _evaluate_circle_pair(layout_name, circles[i], circles[j], dist_tol, angle_tol, tol_meta)
                generated_relations += len(rels)
                rem_out = max_output_relations - (len(line_rels) + len(circle_rels))
                if len(rels) > rem_out:
                    circle_rels.extend(rels[:rem_out])
                    output_budget_exhausted = True
                    stop_circles = True
                    break
                circle_rels.extend(rels)

        # BUG-01 fix: Honest directional candidate statistics (never presented as verified lower bound)
        orient_buckets: Counter[tuple[int, int, int]] = Counter()
        for _, _, _, u in lines:
            cu = _canonical_unit(u)
            key = (round(cu[0] * 1000), round(cu[1] * 1000), round(cu[2] * 1000))
            orient_buckets[key] += 1
        same_bucket_candidates = sum(c * (c - 1) // 2 for c in orient_buckets.values() if c >= 2)
        verified_dir_cnt = sum(1 for r in line_rels if r["type"] in ("PARALLEL", "COLLINEAR", "PERPENDICULAR"))
        directional_candidate_statistics = {
            "orientation_bucket_count": len(orient_buckets),
            "same_bucket_candidate_pairs": same_bucket_candidates,
            "verified_directional_relations_count": verified_dir_cnt,
            "unexamined_directional_pairs_possible": (total_possible_line_pairs > examined_line_pairs),
            "non_overlapping_directional_pairs_materialized": False,
            "is_verified_lower_bound": False,
            "note": (
                "Orientation bucket pair counts are UNVERIFIED directional candidates only; "
                "they are NOT verified parallel/collinear relations and NOT a mathematical lower bound."
            ),
        }

        truncated = candidate_budget_exhausted or output_budget_exhausted
        if truncated:
            analysis_completeness = "BOUNDED_TRUNCATED"
        elif total_possible_line_pairs > examined_line_pairs:
            analysis_completeness = "BOUNDED_CONTACT_COMPLETE_DIRECTIONAL_UNEXAMINED"
        else:
            analysis_completeness = "BOUNDED_COMPLETE_WITHIN_BUDGET"

    line_rels.sort(key=lambda r: (r["type"], r["handles"][0], r["handles"][1]))
    circle_rels.sort(key=lambda r: (r["type"], r["handles"][0], r["handles"][1]))
    counts = Counter(r["type"] for r in line_rels + circle_rels)

    global_examined_pairs = examined_line_pairs + examined_circle_pairs
    global_returned_relations = len(line_rels) + len(circle_rels)
    truncated_flag = candidate_budget_exhausted or output_budget_exhausted

    workload_accounting = {
        "mode": mode,
        "budget_allocation": "sequential_line_then_circle" if mode == "bounded" else "unbounded_exact",
        "max_candidate_pairs": max_candidate_pairs if mode == "bounded" else None,
        "max_output_relations": max_output_relations if mode == "bounded" else None,
        "eligible_line_pairs": total_possible_line_pairs,
        "eligible_circle_pairs": total_possible_circle_pairs,
        "eligible_total_pairs": total_eligible_pairs,
        "examined_line_pairs": examined_line_pairs,
        "examined_circle_pairs": examined_circle_pairs,
        "examined_total_pairs": global_examined_pairs,
        "skipped_line_pairs": total_possible_line_pairs - examined_line_pairs,
        "skipped_circle_pairs": total_possible_circle_pairs - examined_circle_pairs,
        "skipped_total_pairs": total_eligible_pairs - global_examined_pairs,
        "generated_relations": generated_relations,
        "returned_relations": global_returned_relations,
        "candidate_budget_exhausted": candidate_budget_exhausted,
        "output_budget_exhausted": output_budget_exhausted,
        "truncated": truncated_flag,
        "analysis_completeness": analysis_completeness,
    }

    return {
        "layout": layout_name,
        "mode": mode,
        "analysis_completeness": analysis_completeness,
        "line_relationships": line_rels,
        "circle_relationships": circle_rels,
        "summary_counts": dict(sorted(counts.items())),
        "eligible_line_count": n_l,
        "eligible_circle_count": n_c,
        "total_possible_line_pairs": total_possible_line_pairs,
        "total_possible_circle_pairs": total_possible_circle_pairs,
        "checked_line_candidate_pairs": examined_line_pairs,
        "checked_circle_pairs": examined_circle_pairs,
        "contact_pairs_truncated": candidate_budget_exhausted,
        "output_relations_truncated": output_budget_exhausted,
        "truncated": truncated_flag,
        "workload_accounting": workload_accounting,
        "directional_candidate_statistics": directional_candidate_statistics,
        "skipped": {
            "degenerate_lines": degenerate_lines,
            "circles_missing_plane": missing_plane_circles,
        },
        "degenerate_lines_skipped": degenerate_lines,
        "missing_plane_circles_skipped": missing_plane_circles,
    }
