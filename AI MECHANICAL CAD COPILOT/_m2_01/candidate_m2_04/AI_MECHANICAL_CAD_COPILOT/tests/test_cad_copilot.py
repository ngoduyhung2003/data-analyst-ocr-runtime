"""Run: python -m unittest discover -s tests -v"""
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
import sys
import ezdxf

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from mechcad.cad_parser import analyze, find_issues, write_outputs


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


class TestReader(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.path = self.dir / "test.dxf"
        d = ezdxf.new("R2013")
        m = d.modelspace()
        m.add_line((0, 0), (10, 0), dxfattribs={"layer": "0"})
        m.add_line((10, 0), (0, 0), dxfattribs={"layer": "0"})
        m.add_circle((2, 2), 1)
        d.saveas(self.path)

    def tearDown(self):
        self.tmp.cleanup()

    def test_count_and_handle(self):
        result = analyze(self.path)
        self.assertEqual(result["statistics"]["total_entities"], 3)
        self.assertEqual(result["statistics"]["by_type"], {"CIRCLE": 1, "LINE": 2})
        self.assertTrue(all(ent["handle"] for ent in result["entities"]))

    def test_no_source_modification(self):
        before = digest(self.path)
        analyze(self.path)
        self.assertEqual(before, digest(self.path))

    def test_duplicate_candidate_not_error(self):
        issues = analyze(self.path)["issues"]
        self.assertEqual(len(issues), 1)
        self.assertEqual(issues[0]["rule"], "COINCIDENT_LINES_CANDIDATE")
        self.assertEqual(issues[0]["status"], "CẦN XÁC MINH")
        self.assertEqual(len(issues[0]["handles"]), 2)

    def test_output_files(self):
        result = analyze(self.path)
        files = write_outputs(result, self.dir / "out")
        self.assertEqual(len(files), 3)
        self.assertTrue(all(p.exists() for p in files))
        self.assertEqual(json.loads(files[0].read_text(encoding="utf-8"))["statistics"]["total_entities"], 3)

    def test_unsupported_dwg(self):
        with self.assertRaisesRegex(ValueError, "DXF|dxf"):
            analyze(self.dir / "file.dwg")

    def test_bbox_and_coords(self):
        obj = next(e for e in analyze(self.path)["entities"] if e["type"] == "CIRCLE")
        self.assertEqual(obj["bbox"]["min"], [1.0, 1.0, 0.0])
        self.assertEqual(obj["bbox"]["max"], [3.0, 3.0, 0.0])


if __name__ == "__main__":
    unittest.main()
