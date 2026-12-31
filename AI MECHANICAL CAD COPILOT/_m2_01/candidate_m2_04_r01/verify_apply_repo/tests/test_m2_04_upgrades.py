#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Unit & generalization tests for CAD-M2-04 (P0 Performance, P1 Dimension, P1 ARC/LWPOLYLINE)."""
from __future__ import annotations

import hashlib
import math
import tempfile
import unittest
from pathlib import Path

import ezdxf

from mechcad import cad_parser, drawing_structure, geometric_relationships, geometry_analyzer


class TestM204PerformanceAndScaling(unittest.TestCase):
    def test_01_exact_vs_bounded_distant_parallel_and_perpendicular(self):
        entities = [
            {"handle": "L1", "layout": "Model", "type": "LINE", "geometry": {"start": [0, 0, 0], "end": [10, 0, 0]}},
            {"handle": "L2", "layout": "Model", "type": "LINE", "geometry": {"start": [10000, 5000, 0], "end": [10010, 5000, 0]}},
            {"handle": "L3", "layout": "Model", "type": "LINE", "geometry": {"start": [-5000, -2000, 0], "end": [-5000, -1990, 0]}},
            {"handle": "L4", "layout": "Model", "type": "LINE", "geometry": {"start": [10, 0, 0], "end": [10, 10, 0]}},
        ]
        exact = geometric_relationships.analyze_layout_relationships("Model", entities, mode="exact")
        bounded = geometric_relationships.analyze_layout_relationships("Model", entities, mode="bounded")

        self.assertEqual(exact["analysis_completeness"], "EXACT_COMPLETE")
        exact_types = {(r["type"], tuple(r["handles"])) for r in exact["line_relationships"]}
        self.assertIn(("PARALLEL", ("L1", "L2")), exact_types)
        self.assertIn(("PERPENDICULAR", ("L1", "L3")), exact_types)
        self.assertIn(("SHARED_ENDPOINT", ("L1", "L4")), exact_types)

        # Bounded mode preserves contact relations and reports unverified directional candidate statistics (BUG-01 contract)
        bounded_types = {(r["type"], tuple(r["handles"])) for r in bounded["line_relationships"]}
        self.assertIn(("SHARED_ENDPOINT", ("L1", "L4")), bounded_types)
        self.assertEqual(bounded["analysis_completeness"], "BOUNDED_CONTACT_COMPLETE_DIRECTIONAL_UNEXAMINED")
        dcs = bounded["directional_candidate_statistics"]
        self.assertFalse(dcs["is_verified_lower_bound"])
        self.assertGreaterEqual(dcs["same_bucket_candidate_pairs"], 2)

    def test_02_bounded_output_limit_and_negative_cell_boundary(self):
        # Overlapping segments near negative cell boundary
        entities = [
            {"handle": f"H{i}", "layout": "Model", "type": "LINE", "geometry": {"start": [-1.00005, 0, 0], "end": [1.0, float(i) * 1e-6, 0]}}
            for i in range(10)
        ]
        res = geometric_relationships.analyze_layout_relationships(
            "Model", entities, mode="bounded", max_candidate_pairs=5, max_output_relations=3
        )
        self.assertTrue(res["contact_pairs_truncated"] or res["output_relations_truncated"])
        self.assertEqual(res["analysis_completeness"], "BOUNDED_TRUNCATED")
        self.assertLessEqual(len(res["line_relationships"]), 3)


class TestM204NativeDimensionExtraction(unittest.TestCase):
    def test_03_linear_aligned_radius_diameter_angular_and_overrides(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "dims.dxf"
            doc = ezdxf.new("R2010")
            doc.header["$INSUNITS"] = 4
            msp = doc.modelspace()

            # 1. Linear automatic
            d_lin = msp.add_linear_dim(base=(50, 20), p1=(0, 0), p2=(100, 0), angle=0)
            d_lin.render()
            # 2. Aligned with numeric override (ezdxf add_aligned_dim uses dimtype 0 unless explicitly set to 1)
            d_ali = msp.add_aligned_dim(p1=(0, 0), p2=(30, 40), distance=10, text="55.0")
            d_ali.dimension.dxf.dimtype = (d_ali.dimension.dxf.dimtype & ~15) | 1
            d_ali.render()
            # 3. Radius with literal override & dimlfac=2.0
            d_rad = msp.add_radius_dim(center=(200, 0), radius=25, angle=45, text="R25 TYP", override={"dimlfac": 2.0})
            d_rad.render()
            # 4. Diameter automatic
            d_dia = msp.add_diameter_dim(center=(300, 0), radius=15, angle=30)
            d_dia.render()
            # 5. Angular 3-point (must NOT be labeled linear_model_units)
            d_ang = msp.add_angular_dim_3p(base=(420, 20), center=(400, 0), p1=(450, 0), p2=(400, 50))
            d_ang.render()

            doc.saveas(p)
            rep = cad_parser.analyze(p)

        dims = [e for e in rep["entities"] if e["type"] == "DIMENSION"]
        self.assertEqual(len(dims), 5)
        by_type_name = {d["dimension_data"]["dimension_type_name"]: d["dimension_data"] for d in dims}

        self.assertAlmostEqual(by_type_name["linear"]["native_measurement"], 100.0, places=3)
        self.assertEqual(by_type_name["linear"]["text_override_status"], "AUTOMATIC")
        self.assertEqual(by_type_name["linear"]["measurement_semantics"], "linear_model_units")
        self.assertFalse(by_type_name["linear"]["displayed_value_verified"])
        self.assertIn("defpoint2", by_type_name["linear"]["definition_points"])

        self.assertAlmostEqual(by_type_name["aligned"]["native_measurement"], 50.0, places=3)
        self.assertEqual(by_type_name["aligned"]["text_override_status"], "NUMERIC_LITERAL_OVERRIDE")

        self.assertAlmostEqual(by_type_name["radius"]["native_measurement"], 25.0, places=3)
        self.assertEqual(by_type_name["radius"]["text_override_status"], "LITERAL_OVERRIDE")
        self.assertEqual(by_type_name["radius"]["effective_style"]["dimlfac"], 2.0)

        self.assertAlmostEqual(by_type_name["diameter"]["native_measurement"], 30.0, places=3)
        self.assertEqual(by_type_name["angular_3point"]["measurement_semantics"], "angular_degrees")
        self.assertAlmostEqual(by_type_name["angular_3point"]["native_measurement"], 90.0, places=2)


class TestM204ArcAndLwpolylineGeometry(unittest.TestCase):
    def test_04_arc_crossing_zero_extrusion_and_lwpolyline_bulge(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "curved.dxf"
            doc = ezdxf.new("R2010")
            doc.header["$INSUNITS"] = 4
            msp = doc.modelspace()

            # Arc crossing 0 deg: 315 -> 45 deg (sweep = 90 deg, radius = 10)
            msp.add_arc(center=(0, 0), radius=10, start_angle=315, end_angle=45)
            # Non-planar arc with extrusion (1, 0, 0)
            msp.add_arc(center=(0, 0, 0), radius=5, start_angle=0, end_angle=90, dxfattribs={"extrusion": (1, 0, 0)})
            # Open LWPOLYLINE with straight + positive bulge + negative bulge + degenerate zero-length segment
            msp.add_lwpolyline([(0, 0, 0, 0, 0), (10, 0, 0, 0, 1.0), (10, 10, 0, 0, -0.5), (0, 10, 0, 0, 0), (0, 10, 0, 0, 0)], close=False)
            # Closed LWPOLYLINE rectangle
            msp.add_lwpolyline([(50, 0), (60, 0), (60, 10), (50, 10)], close=True)

            doc.saveas(p)
            rep = cad_parser.analyze(p)

        arcs = [e for e in rep["entities"] if e["type"] == "ARC"]
        self.assertEqual(len(arcs), 2)
        arc0 = arcs[0]["geometry"]
        self.assertAlmostEqual(arc0["sweep_angle_deg"], 90.0, places=4)
        self.assertAlmostEqual(arc0["arc_length"], 10.0 * math.pi / 2.0, places=4)
        self.assertAlmostEqual(arc0["start_point_wcs"][0], 10.0 * math.cos(math.radians(315)), places=4)
        self.assertAlmostEqual(arc0["end_point_wcs"][1], 10.0 * math.sin(math.radians(45)), places=4)

        lwps = [e for e in rep["entities"] if e["type"] == "LWPOLYLINE"]
        self.assertEqual(len(lwps), 2)
        open_segs = lwps[0]["geometry"]["segments"]
        seg_types = [s["type"] for s in open_segs]
        self.assertEqual(seg_types, ["straight", "bulge_arc", "bulge_arc", "degenerate"])
        # Semicircle bulge=1.0 over chord=10 has radius=5, arc_length=5*pi
        self.assertAlmostEqual(open_segs[1]["radius"], 5.0, places=4)
        self.assertAlmostEqual(open_segs[1]["arc_length"], 5.0 * math.pi, places=4)

        struct = drawing_structure.analyze_drawing_structure(rep)
        # Non-planar arc and degenerate segment must be flagged in insufficient_geometry_objects
        reasons = {x["reason"] for x in struct["topology"]["insufficient_geometry_objects"]}
        self.assertIn("non_planar_extrusion_unsupported_in_2d_topology", reasons)
        self.assertIn("degenerate_lwpolyline_segment", reasons)
        # Closed LWPOLYLINE forms a closed_loop_candidate
        self.assertGreaterEqual(struct["summary"]["topology_counts_by_classification"].get("closed_loop_candidate", 0), 1)

    def test_05_mixed_line_arc_lwpolyline_closed_chain(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "mixed_chain.dxf"
            doc = ezdxf.new("R2010")
            msp = doc.modelspace()
            # Closed D-shape: LINE (0,0)->(0,20) + ARC center (0,10) r=10 from -90 to 90 (start (0,0) -> end (0,20))
            msp.add_line((0, 0), (0, 20))
            msp.add_arc(center=(0, 10), radius=10, start_angle=270, end_angle=90)
            doc.saveas(p)
            rep = cad_parser.analyze(p)
            struct = drawing_structure.analyze_drawing_structure(rep)

        self.assertEqual(struct["summary"]["total_topology_chains"], 1)
        ch = struct["topology"]["chains"][0]
        self.assertEqual(ch["edge_count"], 2)
        self.assertEqual(ch["vertex_count"], 2)
        self.assertEqual(ch["cycle_rank"], 1)

    def test_06_all_24_benchmark_fixtures_regression_and_sha_preserved(self):
        bench_dir = Path(__file__).resolve().parent.parent / "benchmark" / "dxf_synthetic"
        dxfs = sorted(bench_dir.glob("*.dxf"))
        self.assertEqual(len(dxfs), 24)
        for dxf_path in dxfs:
            sha_before = hashlib.sha256(dxf_path.read_bytes()).hexdigest()
            parsed = cad_parser.analyze(dxf_path)
            ga_rep = geometry_analyzer.analyze_report(parsed, relationship_mode="exact")
            st_rep = drawing_structure.analyze_drawing_structure(parsed, relationship_mode="exact")
            self.assertEqual(hashlib.sha256(dxf_path.read_bytes()).hexdigest(), sha_before)
            self.assertGreater(ga_rep["summary"]["total_entities"], 0)
            self.assertGreaterEqual(st_rep["summary"]["total_region_candidates"], 1)


if __name__ == "__main__":
    unittest.main()
