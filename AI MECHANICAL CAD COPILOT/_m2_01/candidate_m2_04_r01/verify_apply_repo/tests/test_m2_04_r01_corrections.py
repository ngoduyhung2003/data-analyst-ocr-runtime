#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Targeted correctness regression tests for CAD-M2-04-R01 (BUG-01..04 & INT-01)."""
from __future__ import annotations

import json
import math
import tempfile
import unittest
from pathlib import Path

import ezdxf

from mechcad import cad_parser, drawing_structure, geometric_relationships, geometry_analyzer


class TestM204R01Corrections(unittest.TestCase):
    # ------------------------------------------------------------------
    # BUG-01: Invalid orientation lower bound counterexample
    # ------------------------------------------------------------------
    def test_01_bug01_near_parallel_counterexample_not_claimed_as_lower_bound(self):
        u1 = (-0.8106456496869405, 0.21547449433188823, -0.5444486871469664)
        u2 = (-0.811449440061095, 0.21462139119100498, -0.5435875869331206)
        entities = [
            {"handle": "L1", "layout": "Model", "type": "LINE", "geometry": {"start": [0.0, 0.0, 0.0], "end": list(u1)}},
            {"handle": "L2", "layout": "Model", "type": "LINE", "geometry": {"start": [100.0, 0.0, 0.0], "end": [100.0 + u2[0], u2[1], u2[2]]}},
        ]
        exact = geometric_relationships.analyze_layout_relationships("Model", entities, angle_tol=1e-6, mode="exact")
        bounded = geometric_relationships.analyze_layout_relationships("Model", entities, angle_tol=1e-6, mode="bounded")

        self.assertEqual(exact["line_relationships"], [])
        self.assertNotIn("directional_summary", bounded)
        dcs = bounded["directional_candidate_statistics"]
        self.assertFalse(dcs["is_verified_lower_bound"])
        self.assertEqual(dcs["verified_directional_relations_count"], 0)
        self.assertTrue(dcs["unexamined_directional_pairs_possible"])
        self.assertEqual(bounded["analysis_completeness"], "BOUNDED_CONTACT_COMPLETE_DIRECTIONAL_UNEXAMINED")

    # ------------------------------------------------------------------
    # BUG-02: Global bounded workload budget (6 concentric circles + mixed)
    # ------------------------------------------------------------------
    def test_02_bug02_six_concentric_circles_global_budget_1_1(self):
        circles = [
            {
                "handle": f"C{r}",
                "layout": "Model",
                "type": "CIRCLE",
                "geometry": {"center_wcs": [0.0, 0.0, 0.0], "radius": float(r), "extrusion": [0.0, 0.0, 1.0]},
            }
            for r in range(1, 7)
        ]
        res = geometric_relationships.analyze_layout_relationships(
            "Model", circles, mode="bounded", max_candidate_pairs=1, max_output_relations=1
        )
        wa = res["workload_accounting"]
        self.assertEqual(wa["eligible_circle_pairs"], 15)
        self.assertEqual(wa["examined_circle_pairs"], 1)
        self.assertEqual(wa["examined_total_pairs"], 1)
        self.assertEqual(wa["skipped_circle_pairs"], 14)
        self.assertEqual(wa["generated_relations"], 2)  # 1 pair -> CONCENTRIC + CONTAINED
        self.assertEqual(wa["returned_relations"], 1)
        self.assertEqual(len(res["circle_relationships"]), 1)
        self.assertTrue(wa["output_budget_exhausted"])
        self.assertTrue(wa["truncated"])
        self.assertEqual(res["analysis_completeness"], "BOUNDED_TRUNCATED")

    def test_03_bug02_mixed_line_circle_global_budget_enforcement(self):
        entities = [
            {"handle": "L1", "layout": "Model", "type": "LINE", "geometry": {"start": [0, 0, 0], "end": [10, 0, 0]}},
            {"handle": "L2", "layout": "Model", "type": "LINE", "geometry": {"start": [10, 0, 0], "end": [10, 10, 0]}},
            {"handle": "C1", "layout": "Model", "type": "CIRCLE", "geometry": {"center_wcs": [0, 0, 0], "radius": 5.0, "extrusion": [0, 0, 1]}},
            {"handle": "C2", "layout": "Model", "type": "CIRCLE", "geometry": {"center_wcs": [0, 0, 0], "radius": 10.0, "extrusion": [0, 0, 1]}},
            {"handle": "C3", "layout": "Model", "type": "CIRCLE", "geometry": {"center_wcs": [0, 0, 0], "radius": 15.0, "extrusion": [0, 0, 1]}},
        ]
        # Global candidate budget = 2 -> 1 LINE pair + 1 CIRCLE pair = 2 total examined
        res = geometric_relationships.analyze_layout_relationships(
            "Model", entities, mode="bounded", max_candidate_pairs=2, max_output_relations=10
        )
        wa = res["workload_accounting"]
        self.assertLessEqual(wa["examined_total_pairs"], 2)
        self.assertEqual(wa["examined_line_pairs"], 1)
        self.assertEqual(wa["examined_circle_pairs"], 1)
        self.assertEqual(wa["skipped_circle_pairs"], 2)
        self.assertTrue(wa["candidate_budget_exhausted"])
        self.assertEqual(res["analysis_completeness"], "BOUNDED_TRUNCATED")

        # Invalid budgets rejected
        with self.assertRaises(ValueError):
            geometric_relationships.analyze_layout_relationships("Model", entities, mode="bounded", max_candidate_pairs=0)
        with self.assertRaises(ValueError):
            geometric_relationships.analyze_layout_relationships("Model", entities, mode="bounded", max_output_relations=-1)

    # ------------------------------------------------------------------
    # BUG-03: Curved geometry bounding box (bulge=+1, bulge=-1, arc crossing 0)
    # ------------------------------------------------------------------
    def test_04_bug03_lwpolyline_bulge_and_arc_extrema_bboxes(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "bulge_bbox.dxf"
            doc = ezdxf.new("R2010")
            msp = doc.modelspace()
            # Independent counterexample: (0,0) -> (10,0), bulge = +1 -> exact bbox [0, -5, 10, 0]
            msp.add_lwpolyline([(0, 0, 0, 0, 1.0), (10, 0, 0, 0, 0.0)], close=False)
            # Negative bulge: (0,20) -> (10,20), bulge = -1 -> exact bbox [0, 20, 10, 25]
            msp.add_lwpolyline([(0, 20, 0, 0, -1.0), (10, 20, 0, 0, 0.0)], close=False)
            # Arc crossing 0 deg: center (50,0), r=10, 315..45 -> rightmost extremum at (60, 0)
            msp.add_arc(center=(50, 0), radius=10, start_angle=315, end_angle=45)
            doc.saveas(p)
            rep = cad_parser.analyze(p)
            struct = drawing_structure.analyze_drawing_structure(rep)

        chains = struct["topology"]["chains"]
        bboxes = [c["bbox_2d"] for c in chains]
        # Counterexample bulge=+1 chain bbox must be [0.0, -5.0, 10.0, 0.0]
        self.assertTrue(
            any(
                abs(b[0] - 0.0) < 1e-3 and abs(b[1] - (-5.0)) < 1e-3
                and abs(b[2] - 10.0) < 1e-3 and abs(b[3] - 0.0) < 1e-3
                for b in bboxes
            ),
            f"Expected [0, -5, 10, 0] in {bboxes}",
        )
        # Negative bulge=-1 chain bbox must be [0.0, 20.0, 10.0, 25.0]
        self.assertTrue(
            any(
                abs(b[0] - 0.0) < 1e-3 and abs(b[1] - 20.0) < 1e-3
                and abs(b[2] - 10.0) < 1e-3 and abs(b[3] - 25.0) < 1e-3
                for b in bboxes
            ),
            f"Expected [0, 20, 10, 25] in {bboxes}",
        )
        # Arc crossing 0 deg must reach x=60.0 (beyond chord x=50+10*cos(45)=57.071)
        self.assertTrue(any(abs(b[2] - 60.0) < 1e-3 for b in bboxes), f"Expected xmax=60.0 in {bboxes}")

    # ------------------------------------------------------------------
    # BUG-04: Two-curve closed loop positive & negative fixtures
    # ------------------------------------------------------------------
    def test_05_bug04_two_curve_closed_loop_positive_and_negative_fixtures(self):
        with tempfile.TemporaryDirectory() as td:
            # Positive 1: Two complementary semicircular ARCs -> closed_loop_candidate
            p_pos = Path(td) / "two_arcs.dxf"
            doc = ezdxf.new("R2010")
            msp = doc.modelspace()
            msp.add_arc(center=(0, 0), radius=10, start_angle=0, end_angle=180)
            msp.add_arc(center=(0, 0), radius=10, start_angle=180, end_angle=360)
            doc.saveas(p_pos)
            st_pos = drawing_structure.analyze_drawing_structure(cad_parser.analyze(p_pos))
            self.assertEqual(st_pos["topology"]["chains"][0]["classification"], "closed_loop_candidate")

            # Negative 1: Two reversed coincident LINEs -> coincident_or_overlapping_pair (NOT closed_loop)
            p_neg_line = Path(td) / "dup_lines.dxf"
            doc2 = ezdxf.new("R2010")
            msp2 = doc2.modelspace()
            msp2.add_line((0, 0), (10, 0))
            msp2.add_line((10, 0), (0, 0))
            doc2.saveas(p_neg_line)
            st_neg_l = drawing_structure.analyze_drawing_structure(cad_parser.analyze(p_neg_line))
            self.assertEqual(st_neg_l["topology"]["chains"][0]["classification"], "coincident_or_overlapping_pair")

            # Negative 2: Two identical overlapping ARCs (0..180 and 0..180) -> coincident_or_overlapping_pair
            p_neg_arc = Path(td) / "dup_arcs.dxf"
            doc3 = ezdxf.new("R2010")
            msp3 = doc3.modelspace()
            msp3.add_arc(center=(0, 0), radius=10, start_angle=0, end_angle=180)
            msp3.add_arc(center=(0, 0), radius=10, start_angle=0, end_angle=180)
            doc3.saveas(p_neg_arc)
            st_neg_a = drawing_structure.analyze_drawing_structure(cad_parser.analyze(p_neg_arc))
            self.assertEqual(st_neg_a["topology"]["chains"][0]["classification"], "coincident_or_overlapping_pair")

    # ------------------------------------------------------------------
    # INT-01: CLI bounded mode & budget propagation + invalid rejection
    # ------------------------------------------------------------------
    def test_06_int01_cli_bounded_mode_and_budget_propagation(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            dxf_p = tmp / "circles.dxf"
            doc = ezdxf.new("R2010")
            msp = doc.modelspace()
            for r in range(1, 7):
                msp.add_circle((0, 0), r)
            doc.saveas(dxf_p)
            in_json = tmp / "cad_entities.json"
            in_json.write_text(json.dumps(cad_parser.analyze(dxf_p)), encoding="utf-8")

            # 1. geometry_analyzer default (exact)
            ga_exact = tmp / "ga_exact.json"
            self.assertEqual(geometry_analyzer.main([str(in_json), "--out", str(ga_exact)]), 0)
            d_ex = json.loads(ga_exact.read_text(encoding="utf-8"))
            self.assertEqual(d_ex["geometric_relationships"]["mode"], "exact")
            self.assertEqual(len(d_ex["geometric_relationships"]["circle_relationships"]), 30)

            # 2. geometry_analyzer bounded with budget 1/1
            ga_bnd = tmp / "ga_bnd.json"
            rc = geometry_analyzer.main([
                str(in_json), "--out", str(ga_bnd),
                "--analysis-mode", "bounded", "--max-candidate-pairs", "1", "--max-output-relations", "1",
            ])
            self.assertEqual(rc, 0)
            d_bd = json.loads(ga_bnd.read_text(encoding="utf-8"))
            self.assertEqual(d_bd["geometric_relationships"]["mode"], "bounded")
            self.assertTrue(d_bd["geometric_relationships"]["truncated"])
            self.assertEqual(len(d_bd["geometric_relationships"]["circle_relationships"]), 1)

            # 3. drawing_structure bounded with budget 1/1
            ds_bnd = tmp / "ds_bnd.json"
            rc_ds = drawing_structure.main([
                str(in_json), "--out", str(ds_bnd),
                "--analysis-mode", "bounded", "--max-candidate-pairs", "1", "--max-output-relations", "1",
            ])
            self.assertEqual(rc_ds, 0)
            d_ds = json.loads(ds_bnd.read_text(encoding="utf-8"))
            self.assertEqual(d_ds["reused_dxf_relationships"]["Model"]["mode"], "bounded")
            self.assertTrue(d_ds["reused_dxf_relationships"]["Model"]["truncated"])

            # 4. Invalid budget rejected with exit code 2
            self.assertEqual(
                geometry_analyzer.main([str(in_json), "--out", str(tmp / "bad1.json"), "--max-candidate-pairs", "0"]), 2
            )
            self.assertEqual(
                drawing_structure.main([str(in_json), "--out", str(tmp / "bad2.json"), "--max-output-relations", "-5"]), 2
            )


if __name__ == "__main__":
    unittest.main()
