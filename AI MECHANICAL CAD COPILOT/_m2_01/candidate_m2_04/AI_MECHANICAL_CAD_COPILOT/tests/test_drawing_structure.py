#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Unit tests for M2-03C Drawing Structure & Annotation Intelligence."""
from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from mechcad import cad_parser, drawing_structure


def _dxf_line(handle: str, p0: list[float], p1: list[float], layout: str = "Model") -> dict:
    return {
        "handle": handle,
        "layout": layout,
        "type": "LINE",
        "layer": "0",
        "geometry": {"start": p0, "end": p1},
        "bbox": {
            "min": [min(p0[0], p1[0]), min(p0[1], p1[1]), min(p0[2], p1[2])],
            "max": [max(p0[0], p1[0]), max(p0[1], p1[1]), max(p0[2], p1[2])],
        },
    }


class TestDrawingStructure(unittest.TestCase):
    def test_01_open_chain_closed_loop_and_insufficient_geometry(self):
        # Closed square (4 LINEs) + Open 2-segment L-chain + ARC + LWPOLYLINE
        entities = [
            _dxf_line("S1", [0, 0, 0], [10, 0, 0]),
            _dxf_line("S2", [10, 0, 0], [10, 10, 0]),
            _dxf_line("S3", [10, 10, 0], [0, 10, 0]),
            _dxf_line("S4", [0, 10, 0], [0, 0, 0]),
            _dxf_line("O1", [100, 0, 0], [110, 0, 0]),
            _dxf_line("O2", [110, 0, 0], [110, 10, 0]),
            {
                "handle": "A1", "layout": "Model", "type": "ARC", "layer": "0",
                "bbox": {"min": [200, 0, 0], "max": [210, 10, 0]},
                "geometry": {"center": [205, 5, 0], "radius": 5.0},
            },
            {
                "handle": "P1", "layout": "Model", "type": "LWPOLYLINE", "layer": "0",
                "bbox": {"min": [250, 0, 0], "max": [260, 10, 0]},
                "vertices_count": 4,
            },
        ]
        rep = drawing_structure.analyze_drawing_structure({"source": {"file_name": "synth.dxf"}, "entities": entities})

        counts = rep["summary"]["topology_counts_by_classification"]
        self.assertEqual(counts.get("closed_loop_candidate"), 1)
        self.assertEqual(counts.get("open_chain"), 1)
        self.assertEqual(rep["summary"]["total_insufficient_topology_objects"], 2)

        closed = [c for c in rep["topology"]["chains"] if c["classification"] == "closed_loop_candidate"][0]
        self.assertEqual(closed["edge_count"], 4)
        self.assertEqual(closed["cycle_rank"], 1)
        self.assertEqual(closed["member_handles"], ["S1", "S2", "S3", "S4"])

    def test_02_independent_regions_are_scale_adaptive(self):
        def make_two_groups(scale: float) -> dict:
            s = scale
            entities = [
                # Group 1 around (0..10*s)
                _dxf_line("G1A", [0, 0, 0], [10 * s, 0, 0]),
                _dxf_line("G1B", [10 * s, 0, 0], [10 * s, 10 * s, 0]),
                # Group 2 far away around (50*s..60*s)
                _dxf_line("G2A", [50 * s, 0, 0], [60 * s, 0, 0]),
                _dxf_line("G2B", [60 * s, 0, 0], [60 * s, 10 * s, 0]),
            ]
            return drawing_structure.analyze_drawing_structure({"source": {}, "entities": entities})

        rep_1x = make_two_groups(1.0)
        rep_10x = make_two_groups(10.0)

        self.assertEqual(rep_1x["summary"]["total_region_candidates"], 2)
        self.assertEqual(rep_10x["summary"]["total_region_candidates"], 2)
        self.assertTrue(all(r["label"] == "UNLABELED_REGION_CANDIDATE" for r in rep_1x["regions"]))
        # Verify margin scaled proportionally (10x)
        m1 = rep_1x["scopes"]["Model"]["region_clustering_config"]["merge_margin"]
        m10 = rep_10x["scopes"]["Model"]["region_clustering_config"]["merge_margin"]
        self.assertAlmostEqual(m10, m1 * 10.0, places=3)

    def test_03_annotation_association_native_spatial_and_ambiguous(self):
        entities = [
            _dxf_line("L1", [0, 0, 0], [10, 0, 0]),
            _dxf_line("L2", [20, 0, 0], [30, 0, 0]),
            # Native DIMENSION with explicit handle
            {
                "handle": "D1", "layout": "Model", "type": "DIMENSION", "layer": "DIM",
                "dimtype": 0, "dimstyle": "ISO-25", "text_preview": "10",
                "associated_handles": ["L1"],
                "bbox": {"min": [2, 2, 0], "max": [8, 4, 0]},
            },
            # Native DIMENSION without explicit handle
            {
                "handle": "D2", "layout": "Model", "type": "DIMENSION", "layer": "DIM",
                "dimtype": 0, "dimstyle": "ISO-25", "text_preview": "",
                "bbox": {"min": [22, 2, 0], "max": [28, 4, 0]},
            },
            # Clear spatial TEXT near L1
            {
                "handle": "T1", "layout": "Model", "type": "TEXT", "layer": "TXT",
                "text_preview": "NOTE-A",
                "bbox": {"min": [4, 1, 0], "max": [6, 2, 0]},
            },
            # Ambiguous TEXT equidistant between L1 (x=10) and L2 (x=20) at x=15
            {
                "handle": "T2", "layout": "Model", "type": "TEXT", "layer": "TXT",
                "text_preview": "AMBIG",
                "bbox": {"min": [15, 0, 0], "max": [15, 0, 0]},
            },
            # Far away TEXT
            {
                "handle": "T3", "layout": "Model", "type": "TEXT", "layer": "TXT",
                "text_preview": "FAR",
                "bbox": {"min": [500, 500, 0], "max": [510, 505, 0]},
            },
        ]
        rep = drawing_structure.analyze_drawing_structure({"source": {}, "entities": entities})
        by_h = {a["handle"]: a for a in rep["annotations"]}

        self.assertEqual(by_h["D1"]["status"], "ASSOCIATED_NATIVE_DIMENSION")
        self.assertEqual(by_h["D1"]["candidate_object_ids"], ["dxf:Model:L1"])

        self.assertEqual(by_h["D2"]["status"], "NATIVE_DIMENSION_NEEDS_VERIFICATION")
        self.assertIn("dxf:Model:L2", by_h["D2"]["candidate_object_ids"])

        self.assertEqual(by_h["T1"]["status"], "CANDIDATE_LINK_NEEDS_VERIFICATION")
        self.assertEqual(by_h["T1"]["candidate_object_ids"], ["dxf:Model:L1"])

        self.assertEqual(by_h["T2"]["status"], "AMBIGUOUS_CANDIDATE_NEEDS_VERIFICATION")
        self.assertEqual(set(by_h["T2"]["candidate_object_ids"]), {"dxf:Model:L1", "dxf:Model:L2"})

        self.assertEqual(by_h["T3"]["status"], "UNASSOCIATED")

    def test_04_pdf_report_structure_and_query_index(self):
        pdf_rep = {
            "representation": "drawing_pdf_v1",
            "source": {"file_name": "sample.pdf", "format": "PDF"},
            "objects": [
                {
                    "object_id": "p001_v00001", "page_number": 1, "page_ref": "page:1",
                    "kind": "vector_rect",
                    "bbox_pt": {"min": [100.0, 100.0], "max": [200.0, 180.0]},
                    "geometry": {"width_pt": 100.0, "height_pt": 80.0},
                    "evidence": {"source_type": "pdf", "page_ref": "page:1", "object_id": "p001_v00001"},
                },
                {
                    "object_id": "p001_t00001", "page_number": 1, "page_ref": "page:1",
                    "kind": "text",
                    "bbox_pt": {"min": [120.0, 85.0], "max": [180.0, 95.0]},
                    "geometry": {"text": "MECH-01"},
                    "evidence": {"source_type": "pdf", "page_ref": "page:1", "object_id": "p001_t00001"},
                },
            ],
        }
        rep = drawing_structure.analyze_drawing_structure(pdf_rep)
        self.assertEqual(rep["source_format"], "pdf")
        self.assertEqual(rep["summary"]["topology_counts_by_classification"].get("closed_loop_candidate"), 1)
        self.assertEqual(rep["summary"]["total_region_candidates"], 1)
        self.assertTrue(rep["annotations"][0]["paper_space_only"])

        q_obj = rep["query_index"]["by_object_id"]["p001_v00001"]
        self.assertEqual(len(q_obj["topology_chain_ids"]), 1)
        self.assertIsNotNone(q_obj["region_id"])
        self.assertIn("p001_t00001", q_obj["linked_annotation_ids"])

    def test_05_real_dxf_sample_and_cli_safety(self):
        repo_root = Path(__file__).resolve().parent.parent
        dxf_path = repo_root / "examples" / "MAU_KIEM_TRA.dxf"
        sha_before = hashlib.sha256(dxf_path.read_bytes()).hexdigest()

        parsed = cad_parser.analyze(dxf_path)
        rep = drawing_structure.analyze_drawing_structure(parsed)
        sha_after = hashlib.sha256(dxf_path.read_bytes()).hexdigest()

        self.assertEqual(sha_before, sha_after)
        self.assertIn("Model", rep["scopes"])
        self.assertGreaterEqual(rep["summary"]["total_topology_chains"], 1)
        self.assertGreaterEqual(rep["summary"]["total_region_candidates"], 1)
        self.assertIsNotNone(rep["reused_dxf_relationships"])

        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            in_json = tmp / "cad_entities.json"
            out_json = tmp / "structure.json"
            in_json.write_text(json.dumps(parsed), encoding="utf-8")

            self.assertEqual(drawing_structure.main([str(in_json), "--out", str(tmp / "bad.txt")]), 2)
            self.assertEqual(drawing_structure.main([str(in_json), "--out", str(in_json)]), 2)
            self.assertEqual(drawing_structure.main([str(in_json), "--out", str(out_json)]), 0)
            self.assertTrue(out_json.exists())
            # Reject overwrite
            self.assertEqual(drawing_structure.main([str(in_json), "--out", str(out_json)]), 2)


if __name__ == "__main__":
    unittest.main()
