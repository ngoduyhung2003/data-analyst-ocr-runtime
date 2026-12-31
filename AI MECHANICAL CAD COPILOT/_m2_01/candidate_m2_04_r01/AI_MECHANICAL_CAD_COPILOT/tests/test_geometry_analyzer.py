import hashlib
import json
import math
import tempfile
import unittest
from pathlib import Path

import mechcad.cad_parser as parser
import mechcad.geometry_analyzer as ga

ROOT = Path(__file__).resolve().parents[1]
SAMPLE_DXF = ROOT / "examples" / "MAU_KIEM_TRA.dxf"


class TestGeometryAnalyzer(unittest.TestCase):
    def test_01_known_3d_line_circle_and_bbox_summary(self):
        report = {
            "source": {"path": "sample.dxf", "units_header": 4},
            "layers": [{"name": "0", "lineweight": 25}],
            "entities": [
                {
                    "handle": "A1",
                    "layout": "Model",
                    "type": "LINE",
                    "layer": "0",
                    "lineweight": 50,
                    "bbox": {"min": [0.0, 0.0, 0.0], "max": [3.0, 4.0, 12.0]},
                    "geometry": {"start": [0.0, 0.0, 0.0], "end": [3.0, 4.0, 12.0]},
                },
                {
                    "handle": "A2",
                    "layout": "Model",
                    "type": "CIRCLE",
                    "layer": "0",
                    "lineweight": 25,
                    "bbox": {"min": [-5.0, -5.0, 0.0], "max": [5.0, 5.0, 0.0]},
                    "geometry": {
                        "center": [0.0, 0.0, 0.0],
                        "center_wcs": [0.0, 0.0, 0.0],
                        "extrusion": [0.0, 0.0, 1.0],
                        "radius": 5.0,
                    },
                },
            ],
        }
        res = ga.analyze_report(report)
        self.assertEqual(res["schema_version"], ga.SCHEMA_VERSION)
        self.assertEqual(res["source"]["units_name"], "millimeters")
        self.assertTrue(res["source"]["units_specified"])
        model = res["summary"]["layouts"]["Model"]
        self.assertEqual(model["entity_count"], 2)
        self.assertEqual(model["bbox_counts"], {"valid": 2, "missing": 0, "invalid": 0})
        self.assertEqual(model["overall_bbox"], {"min": [-5.0, -5.0, 0.0], "max": [5.0, 5.0, 12.0]})
        self.assertEqual(model["extent"], {"dx": 10.0, "dy": 10.0, "dz": 12.0})
        self.assertEqual(res["metrics"]["lines"][0]["length_3d"], 13.0)
        self.assertEqual(res["metrics"]["circles"][0]["diameter"], 10.0)
        self.assertEqual(res["metrics"]["lineweight_stats"]["by_layout"]["Model"]["max_to_min_explicit_ratio"], 2.0)

    def test_02_empty_missing_invalid_bbox_multi_layout_and_unspecified_units(self):
        # Empty report
        empty_res = ga.analyze_report({"source": {"units_header": 0}, "entities": []})
        self.assertEqual(empty_res["summary"]["total_entities"], 0)
        self.assertEqual(empty_res["source"]["units_name"], "unitless_unspecified")
        self.assertFalse(empty_res["source"]["units_specified"])

        # Multi-layout separation + missing/invalid bbox
        report = {
            "source": {"units_header": 0},
            "entities": [
                {"handle": "M1", "layout": "Model", "type": "LINE", "layer": "0", "lineweight": -1, "bbox": None, "geometry": {"start": [0, 0, 0], "end": [10, 0, 0]}},
                {"handle": "M2", "layout": "Model", "type": "LINE", "layer": "0", "lineweight": -1, "bbox": {"min": [10, 0, 0], "max": [5, 0, 0]}, "geometry": {"start": [0, 0, 0], "end": [math.nan, 0, 0]}},
                {"handle": "P1", "layout": "Layout1", "type": "LINE", "layer": "0", "lineweight": -3, "bbox": {"min": [0, 0, 0], "max": [297, 210, 0]}, "geometry": {"start": [0, 0, 0], "end": [297, 0, 0]}},
            ],
        }
        res = ga.analyze_report(report)
        self.assertEqual(res["summary"]["layout_count"], 2)
        self.assertEqual(res["summary"]["layouts"]["Model"]["bbox_counts"], {"valid": 0, "missing": 1, "invalid": 1})
        self.assertIsNone(res["summary"]["layouts"]["Model"]["overall_bbox"])
        self.assertEqual(res["summary"]["layouts"]["Layout1"]["extent"], {"dx": 297.0, "dy": 210.0, "dz": 0.0})
        self.assertEqual(res["metrics"]["invalid_line_count"], 1)

    def test_03_concentric_eccentric_different_plane_and_missing_wcs(self):
        report = {
            "source": {"units_header": 4},
            "entities": [
                # C1 & C2: concentric on z=0 plane
                {"handle": "C1", "layout": "Model", "type": "CIRCLE", "layer": "0", "lineweight": 25, "bbox": None,
                 "geometry": {"center": [10, 20, 0], "center_wcs": [10, 20, 0], "extrusion": [0, 0, 1], "radius": 5}},
                {"handle": "C2", "layout": "Model", "type": "CIRCLE", "layer": "0", "lineweight": 25, "bbox": None,
                 "geometry": {"center": [10, 20, 0], "center_wcs": [10.00001, 20, 0], "extrusion": [0, 0, -1], "radius": 10}},
                # C3: eccentric
                {"handle": "C3", "layout": "Model", "type": "CIRCLE", "layer": "0", "lineweight": 25, "bbox": None,
                 "geometry": {"center": [15, 20, 0], "center_wcs": [15, 20, 0], "extrusion": [0, 0, 1], "radius": 5}},
                # C4: different plane orientation (normal along X)
                {"handle": "C4", "layout": "Model", "type": "CIRCLE", "layer": "0", "lineweight": 25, "bbox": None,
                 "geometry": {"center": [10, 20, 0], "center_wcs": [10, 20, 0], "extrusion": [1, 0, 0], "radius": 8}},
                # C5: parallel offset plane (z=5)
                {"handle": "C5", "layout": "Model", "type": "CIRCLE", "layer": "0", "lineweight": 25, "bbox": None,
                 "geometry": {"center": [10, 20, 5], "center_wcs": [10, 20, 5], "extrusion": [0, 0, 1], "radius": 6}},
                # C6: missing center_wcs / extrusion -> skipped, never concluded concentric
                {"handle": "C6", "layout": "Model", "type": "CIRCLE", "layer": "0", "lineweight": 25, "bbox": None,
                 "geometry": {"center": [10, 20, 0], "radius": 7}},
                # C7: same center but Paper Space -> never paired with Model
                {"handle": "C7", "layout": "Layout1", "type": "CIRCLE", "layer": "0", "lineweight": 25, "bbox": None,
                 "geometry": {"center": [10, 20, 0], "center_wcs": [10, 20, 0], "extrusion": [0, 0, 1], "radius": 12}},
            ],
        }
        res = ga.analyze_report(report)
        pairs = res["metrics"]["concentric_circle_pairs"]
        self.assertEqual(len(pairs), 1)
        self.assertEqual(pairs[0]["handles"], ["C1", "C2"])
        self.assertEqual(pairs[0]["diameters"], [10.0, 20.0])
        self.assertEqual(res["metrics"]["concentric_skipped_missing_plane_count"], 1)
        rules = [f["rule"] for f in res["findings"]]
        self.assertIn("CONCENTRIC_CIRCLE_PAIR", rules)
        self.assertIn("CIRCLE_MISSING_WCS_OR_EXTRUSION", rules)

    def test_04_lineweight_special_and_explicit_statistics(self):
        report = {
            "source": {"units_header": 4},
            "layers": [{"name": "L1", "lineweight": -3}, {"name": "L2", "lineweight": 35}],
            "entities": [
                {"handle": "E1", "layout": "Model", "type": "LINE", "layer": "L1", "lineweight": -1, "bbox": None, "geometry": {"start": [0, 0, 0], "end": [1, 0, 0]}},
                {"handle": "E2", "layout": "Model", "type": "LINE", "layer": "L1", "lineweight": -2, "bbox": None, "geometry": {"start": [0, 0, 0], "end": [1, 0, 0]}},
                {"handle": "E3", "layout": "Model", "type": "LINE", "layer": "L1", "lineweight": -3, "bbox": None, "geometry": {"start": [0, 0, 0], "end": [1, 0, 0]}},
                {"handle": "E4", "layout": "Model", "type": "LINE", "layer": "L1", "lineweight": -9, "bbox": None, "geometry": {"start": [0, 0, 0], "end": [1, 0, 0]}},
                {"handle": "E5", "layout": "Model", "type": "LINE", "layer": "L2", "lineweight": 25, "bbox": None, "geometry": {"start": [0, 0, 0], "end": [1, 0, 0]}},
                {"handle": "E6", "layout": "Model", "type": "LINE", "layer": "L2", "lineweight": 70, "bbox": None, "geometry": {"start": [0, 0, 0], "end": [1, 0, 0]}},
            ],
        }
        res = ga.analyze_report(report)
        lw_m = res["metrics"]["lineweight_stats"]["by_layout"]["Model"]
        self.assertEqual(lw_m["by_layer"]["L1"]["special_counts"], {"BYLAYER": 1, "BYBLOCK": 1, "DEFAULT": 1})
        self.assertEqual(lw_m["by_layer"]["L1"]["invalid_count"], 1)
        self.assertEqual(lw_m["explicit_positive_values_hundredths_mm"], [25, 70])
        self.assertEqual(lw_m["max_to_min_explicit_ratio"], 2.8)
        self.assertEqual(res["metrics"]["lineweight_stats"]["layer_table_lineweights"], {"L1": "DEFAULT", "L2": 35})

    def test_05_real_dxf_pipeline_cli_and_source_integrity(self):
        self.assertTrue(SAMPLE_DXF.exists(), f"Missing sample DXF: {SAMPLE_DXF}")
        sha_before = hashlib.sha256(SAMPLE_DXF.read_bytes()).hexdigest()
        with tempfile.TemporaryDirectory() as td:
            out_dir = Path(td)
            parsed = parser.analyze(SAMPLE_DXF)
            json_in, _, _ = parser.write_outputs(parsed, out_dir)
            # Refuses to overwrite input file, source DXF, non-.json, or existing output file
            self.assertEqual(ga.main([str(json_in), "--out", str(json_in)]), 2)
            self.assertEqual(ga.main([str(json_in), "--out", str(SAMPLE_DXF)]), 2)
            self.assertEqual(ga.main([str(json_in), "--out", str(out_dir / "bad.txt")]), 2)
            # Runs CLI cleanly
            geom_out = out_dir / "geometry_report.json"
            rc = ga.main([str(json_in), "--out", str(geom_out)])
            self.assertEqual(rc, 0)
            # Refuses to overwrite already-created geometry_report.json
            self.assertEqual(ga.main([str(json_in), "--out", str(geom_out)]), 2)
            self.assertTrue(geom_out.exists())
            data = json.loads(geom_out.read_text(encoding="utf-8"))
            self.assertEqual(data["schema_version"], ga.SCHEMA_VERSION)
            self.assertEqual(data["source"]["sha256_before"], sha_before)
            self.assertGreater(data["summary"]["total_entities"], 0)
            for k in ("schema_version", "summary", "metrics", "findings", "limitations"):
                self.assertIn(k, data)
        sha_after = hashlib.sha256(SAMPLE_DXF.read_bytes()).hexdigest()
        self.assertEqual(sha_before, sha_after)

    def test_06_line_relationships_and_3d_skew_and_degenerate(self):
        report = {
            "source": {"units_header": 4},
            "entities": [
                # L1: (0,0,0)->(10,0,0)
                {"handle": "L1", "layout": "Model", "type": "LINE", "layer": "0", "lineweight": 25, "bbox": None,
                 "geometry": {"start": [0, 0, 0], "end": [10, 0, 0]}},
                # L2: parallel to L1 at y=5
                {"handle": "L2", "layout": "Model", "type": "LINE", "layer": "0", "lineweight": 25, "bbox": None,
                 "geometry": {"start": [0, 5, 0], "end": [10, 5, 0]}},
                # L3: collinear with L1 at x=12..20
                {"handle": "L3", "layout": "Model", "type": "LINE", "layer": "0", "lineweight": 25, "bbox": None,
                 "geometry": {"start": [12, 0, 0], "end": [20, 0, 0]}},
                # L4: perpendicular to L1 sharing endpoint (0,0,0)
                {"handle": "L4", "layout": "Model", "type": "LINE", "layer": "0", "lineweight": 25, "bbox": None,
                 "geometry": {"start": [0, 0, 0], "end": [0, 5, 0]}},
                # L5: crosses L1 at (5,0,0)
                {"handle": "L5", "layout": "Model", "type": "LINE", "layer": "0", "lineweight": 25, "bbox": None,
                 "geometry": {"start": [5, -2, 0], "end": [5, 2, 0]}},
                # L6: 3D skew to L1 at z=3 (perpendicular in direction, MUST NOT be INTERSECTING_SEGMENTS)
                {"handle": "L6", "layout": "Model", "type": "LINE", "layer": "0", "lineweight": 25, "bbox": None,
                 "geometry": {"start": [5, -2, 3], "end": [5, 2, 3]}},
                # L7: degenerate zero-length line
                {"handle": "L7", "layout": "Model", "type": "LINE", "layer": "0", "lineweight": 25, "bbox": None,
                 "geometry": {"start": [1, 1, 1], "end": [1, 1, 1]}},
                # L8: Paper Space (must never be compared with Model)
                {"handle": "L8", "layout": "Layout1", "type": "LINE", "layer": "0", "lineweight": 25, "bbox": None,
                 "geometry": {"start": [0, 0, 0], "end": [10, 0, 0]}},
            ],
        }
        res = ga.analyze_report(report)
        rels = res["geometric_relationships"]
        lrels = rels["line_relationships"]
        by_pair = {}
        for r in lrels:
            by_pair.setdefault(tuple(r["handles"]), {})[r["type"]] = r

        self.assertIn("PARALLEL", by_pair[("L1", "L2")])
        self.assertEqual(by_pair[("L1", "L2")]["PARALLEL"]["evidence"]["segment_distance"], 5.0)
        self.assertIn("COLLINEAR", by_pair[("L1", "L3")])
        self.assertEqual(by_pair[("L1", "L3")]["COLLINEAR"]["evidence"]["segment_distance"], 2.0)
        self.assertIn("PERPENDICULAR", by_pair[("L1", "L4")])
        self.assertIn("SHARED_ENDPOINT", by_pair[("L1", "L4")])
        self.assertIn("INTERSECTING_SEGMENTS", by_pair[("L1", "L5")])
        self.assertEqual(by_pair[("L1", "L5")]["INTERSECTING_SEGMENTS"]["evidence"]["intersection_point"], [5.0, 0.0, 0.0])
        # 3D skew check: PERPENDICULAR direction with distance=3.0, NO intersection!
        self.assertIn("PERPENDICULAR", by_pair[("L1", "L6")])
        self.assertEqual(by_pair[("L1", "L6")]["PERPENDICULAR"]["evidence"]["segment_distance"], 3.0)
        self.assertNotIn("INTERSECTING_SEGMENTS", by_pair[("L1", "L6")])
        self.assertEqual(rels["skipped"]["degenerate_lines"], 1)
        # No cross-layout pairs involving L8
        self.assertTrue(all("L8" not in r["handles"] for r in lrels))

    def test_07_circle_relationships_and_non_coplanar_and_missing_plane(self):
        def mk_c(h, c, r, n=(0, 0, 1), layout="Model"):
            g = {"center": c, "radius": r}
            if n is not None:
                g["center_wcs"] = c
                g["extrusion"] = list(n)
            return {"handle": h, "layout": layout, "type": "CIRCLE", "layer": "0", "lineweight": 25, "bbox": None, "geometry": g}

        report = {
            "source": {"units_header": 4},
            "entities": [
                mk_c("C0", [0, 0, 0], 10),
                mk_c("C_EXT", [15, 0, 0], 5),       # d=15 == 10+5 -> TANGENT_EXTERNAL with C0
                mk_c("C_INT", [5, 0, 0], 5),        # d=5 == 10-5  -> TANGENT_INTERNAL with C0
                mk_c("C_X", [8, 0, 0], 5),          # 5 < d=8 < 15 -> INTERSECTING_CIRCLES with C0
                mk_c("C_IN", [2, 0, 0], 3),         # d=2 < 10-3=7 -> CONTAINED in C0
                mk_c("C_CON", [0, 0, 0], 4),        # d=0          -> CONCENTRIC + CONTAINED with C0
                mk_c("C_OFF", [0, 0, 5], 10),       # offset plane -> NO relationship with C0
                mk_c("C_ROT", [0, 0, 0], 10, (1, 0, 0)),  # different normal -> NO relationship with C0
                mk_c("C_MISS", [0, 0, 0], 5, None), # missing plane -> skipped
            ],
        }
        res = ga.analyze_report(report)
        rels = res["geometric_relationships"]
        by_pair = {}
        for r in rels["circle_relationships"]:
            by_pair.setdefault(tuple(r["handles"]), {})[r["type"]] = r

        self.assertIn("TANGENT_EXTERNAL", by_pair[("C0", "C_EXT")])
        self.assertIn("TANGENT_INTERNAL", by_pair[("C0", "C_INT")])
        self.assertIn("INTERSECTING_CIRCLES", by_pair[("C0", "C_X")])
        self.assertIn("CONTAINED", by_pair[("C0", "C_IN")])
        self.assertEqual(by_pair[("C0", "C_IN")]["CONTAINED"]["evidence"]["outer_handle"], "C0")
        self.assertIn("CONCENTRIC", by_pair[("C0", "C_CON")])
        self.assertIn("CONTAINED", by_pair[("C0", "C_CON")])
        self.assertNotIn(("C0", "C_OFF"), by_pair)
        self.assertNotIn(("C0", "C_ROT"), by_pair)
        self.assertEqual(rels["skipped"]["circles_missing_plane"], 1)

    def test_08_real_dxf_geometric_relationships_present(self):
        parsed = parser.analyze(SAMPLE_DXF)
        res = ga.analyze_report(parsed)
        rels = res["geometric_relationships"]
        self.assertIn("line_relationships", rels)
        self.assertIn("circle_relationships", rels)
        self.assertGreater(len(rels["line_relationships"]), 0)
        for r in rels["line_relationships"]:
            for key in ("type", "handles", "layout", "evidence", "tolerances", "status"):
                self.assertIn(key, r)

    def test_09_m2_err_02_and_m2_err_03(self):
        from mechcad.geometric_relationships import segment_closest_distance_3d
        # M2-ERR-02: small-scale intersecting segments (0.001 length)
        d, _, _ = segment_closest_distance_3d(
            (0.0, 0.0, 0.0), (0.001, 0.0, 0.0),
            (0.0005, -0.0005, 0.0), (0.0005, 0.0005, 0.0),
        )
        self.assertAlmostEqual(d, 0.0, places=9)

        # M2-ERR-03: near-parallel segments sharing (0,0,0) with 0.1 offset at x=100 MUST NOT be COLLINEAR
        report = {
            "source": {"units_header": 4},
            "entities": [
                {"handle": "A", "layout": "Model", "type": "LINE", "layer": "0", "lineweight": 25, "bbox": None,
                 "geometry": {"start": [0, 0, 0], "end": [100, 0, 0]}},
                {"handle": "B", "layout": "Model", "type": "LINE", "layer": "0", "lineweight": 25, "bbox": None,
                 "geometry": {"start": [0, 0, 0], "end": [100, 0.1, 0]}},
            ],
        }
        res = ga.analyze_report(report, center_tol=0.0001)
        types = [r["type"] for r in res["geometric_relationships"]["line_relationships"]]
        self.assertNotIn("COLLINEAR", types)
        self.assertIn("SHARED_ENDPOINT", types)

    def test_10_effective_cad_attributes_bylayer_byblock_default_and_missing(self):
        report = {
            "source": {"units_header": 4},
            "layers": [
                {"name": "L_THICK", "lineweight": 50, "linetype": "Continuous"},
                {"name": "L_THIN", "lineweight": 25, "linetype": "HIDDEN"},
                {"name": "L_DEF", "lineweight": -3, "linetype": "Continuous"},
            ],
            "entities": [
                {"handle": "H1", "layout": "Model", "type": "LINE", "layer": "L_THICK", "lineweight": -1, "linetype": "BYLAYER", "bbox": None, "geometry": {"start": [0, 0, 0], "end": [10, 0, 0]}},
                {"handle": "H2", "layout": "Model", "type": "LINE", "layer": "L_THIN", "lineweight": -1, "linetype": "BYLAYER", "bbox": None, "geometry": {"start": [0, 5, 0], "end": [10, 5, 0]}},
                {"handle": "H3", "layout": "Model", "type": "LINE", "layer": "L_DEF", "lineweight": -1, "linetype": "BYBLOCK", "bbox": None, "geometry": {"start": [0, 10, 0], "end": [10, 10, 0]}},
                {"handle": "H4", "layout": "Model", "type": "LINE", "layer": "NO_SUCH_LAYER", "lineweight": -1, "linetype": "BYLAYER", "bbox": None, "geometry": {"start": [0, 15, 0], "end": [10, 15, 0]}},
                {"handle": "H5", "layout": "Model", "type": "LINE", "layer": "L_THICK", "lineweight": -2, "linetype": "CENTER", "bbox": None, "geometry": {"start": [0, 20, 0], "end": [10, 20, 0]}},
            ],
        }
        res = ga.analyze_report(report)
        eff = res["metrics"]["effective_attributes"]
        by_h = {e["handle"]: e for e in eff["by_entity"]}

        self.assertEqual(by_h["H1"]["lineweight"], {"raw": -1, "effective": 50, "source": "LAYER_EXPLICIT", "status": "RESOLVED"})
        self.assertEqual(by_h["H1"]["linetype"], {"raw": "BYLAYER", "effective": "Continuous", "source": "LAYER_EXPLICIT", "status": "RESOLVED"})
        self.assertEqual(by_h["H2"]["lineweight"], {"raw": -1, "effective": 25, "source": "LAYER_EXPLICIT", "status": "RESOLVED"})
        self.assertEqual(by_h["H2"]["linetype"], {"raw": "BYLAYER", "effective": "HIDDEN", "source": "LAYER_EXPLICIT", "status": "RESOLVED"})
        self.assertEqual(by_h["H3"]["lineweight"]["status"], "UNRESOLVED_DEFAULT")
        self.assertEqual(by_h["H3"]["linetype"]["status"], "UNRESOLVED_BYBLOCK")
        self.assertEqual(by_h["H4"]["lineweight"]["status"], "UNRESOLVED_MISSING_CONTEXT")
        self.assertEqual(by_h["H5"]["lineweight"]["status"], "UNRESOLVED_BYBLOCK")
        self.assertEqual(by_h["H5"]["linetype"], {"raw": "CENTER", "effective": "CENTER", "source": "ENTITY_EXPLICIT", "status": "RESOLVED"})

        m_eff = eff["by_layout"]["Model"]
        self.assertEqual(m_eff["resolved_positive_lineweights_hundredths_mm"], [25, 50])
        self.assertEqual(m_eff["effective_max_to_min_ratio"], 2.0)


if __name__ == "__main__":
    unittest.main()
