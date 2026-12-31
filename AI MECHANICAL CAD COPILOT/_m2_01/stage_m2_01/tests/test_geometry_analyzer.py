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


if __name__ == "__main__":
    unittest.main()
