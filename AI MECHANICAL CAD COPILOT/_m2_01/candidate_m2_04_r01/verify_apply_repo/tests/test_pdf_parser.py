#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Unit tests for M2-03B Read-Only PDF Vector Parser."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

from mechcad import pdf_parser

_HAS_PDFPLUMBER = importlib.util.find_spec("pdfplumber") is not None


def _build_pdf(pages_spec: list[dict]) -> bytes:
    """Build a minimal deterministic PDF 1.4 document with optional vector, text, rotation, and raster XObjects.

    Each item in pages_spec supports:
      - width (float, default 595)
      - height (float, default 842)
      - rotate (int, default 0)
      - content (str, PDF content stream operators)
      - has_font (bool, default False)
      - has_image (bool, default False)  # embeds a 2x2 RGB raster image as /Im0
    """
    objects: list[bytes] = []

    def add_obj(data: bytes) -> int:
        objects.append(data)
        return len(objects)

    # Reserve object 1 (Catalog) and object 2 (Pages)
    add_obj(b"")
    add_obj(b"")

    font_id = add_obj(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    # 2x2 RGB raw image (12 bytes)
    img_bytes = bytes([255, 0, 0, 0, 255, 0, 0, 0, 255, 255, 255, 0])
    img_id = add_obj(
        b"<< /Type /XObject /Subtype /Image /Width 2 /Height 2 "
        b"/ColorSpace /DeviceRGB /BitsPerComponent 8 /Length "
        + str(len(img_bytes)).encode("ascii")
        + b" >>\nstream\n"
        + img_bytes
        + b"\nendstream"
    )

    page_ids: list[int] = []
    for spec in pages_spec:
        w = spec.get("width", 595)
        h = spec.get("height", 842)
        rot = int(spec.get("rotate", 0))
        stream_bytes = spec.get("content", "").encode("latin-1")
        content_id = add_obj(
            b"<< /Length " + str(len(stream_bytes)).encode("ascii") + b" >>\nstream\n"
            + stream_bytes
            + b"\nendstream"
        )
        res_parts = []
        if spec.get("has_font", False):
            res_parts.append(f"/Font << /F1 {font_id} 0 R >>")
        if spec.get("has_image", False):
            res_parts.append(f"/XObject << /Im0 {img_id} 0 R >>")
        res_str = "<< " + " ".join(res_parts) + " >>"
        rot_str = f" /Rotate {rot}" if rot else ""
        page_dict = (
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {w} {h}]{rot_str} "
            f"/Resources {res_str} /Contents {content_id} 0 R >>"
        ).encode("ascii")
        page_ids.append(add_obj(page_dict))

    kids = " ".join(f"{pid} 0 R" for pid in page_ids)
    objects[0] = b"<< /Type /Catalog /Pages 2 0 R >>"
    objects[1] = f"<< /Type /Pages /Kids [{kids}] /Count {len(page_ids)} >>".encode("ascii")

    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for idx, obj in enumerate(objects, start=1):
        offsets.append(len(out))
        out.extend(f"{idx} 0 obj\n".encode("ascii"))
        out.extend(obj)
        out.extend(b"\nendobj\n")

    xref_pos = len(out)
    out.extend(f"xref\n0 {len(objects) + 1}\n".encode("ascii"))
    out.extend(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    out.extend(
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("ascii")
    )
    return bytes(out)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class TestPdfParserHelpers(unittest.TestCase):
    def test_01_classification_helpers(self):
        self.assertEqual(pdf_parser._classify_page(3, 1, 0), "vector")
        self.assertEqual(pdf_parser._classify_page(0, 0, 2), "raster")
        self.assertEqual(pdf_parser._classify_page(2, 0, 1), "mixed")
        self.assertEqual(pdf_parser._classify_page(0, 0, 0), "empty")
        self.assertEqual(pdf_parser._classify_document(["vector", "raster"]), "mixed")
        self.assertEqual(pdf_parser._classify_document(["vector", "empty"]), "vector")
        self.assertEqual(pdf_parser._classify_document(["empty"]), "empty")

    def test_02_cli_rejects_invalid_and_existing_outputs(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            src = tmp / "sample.pdf"
            src.write_bytes(b"%PDF-1.4\n%%EOF\n")
            existing = tmp / "already.json"
            existing.write_text("{}", encoding="utf-8")

            self.assertEqual(pdf_parser.main([str(src), "--out", str(tmp / "out.txt")]), 2)
            self.assertEqual(pdf_parser.main([str(src), "--out", str(src)]), 2)
            self.assertEqual(pdf_parser.main([str(src), "--out", str(existing)]), 2)
            self.assertEqual(existing.read_text(encoding="utf-8"), "{}")


@unittest.skipUnless(_HAS_PDFPLUMBER, "pdfplumber not installed in active environment")
class TestPdfVectorParser(unittest.TestCase):
    def test_03_vector_pdf_geometry_text_and_evidence(self):
        content = "\n".join([
            "2 w 0 0 0 RG 100 700 m 300 700 l S",
            "0.5 w [6 3] 0 d 100 660 m 300 660 l S",
            "[] 0 d 1 w 100 500 120 80 re S",
            "BT /F1 12 Tf 100 740 Td (SHAFT-D40) Tj ET",
        ])
        pdf_bytes = _build_pdf([{"width": 595, "height": 842, "content": content, "has_font": True}])

        with tempfile.TemporaryDirectory() as td:
            pdf_path = Path(td) / "vector_sample.pdf"
            pdf_path.write_bytes(pdf_bytes)
            sha_before = _sha256(pdf_path)

            report = pdf_parser.parse_pdf(pdf_path)
            sha_after = _sha256(pdf_path)

            self.assertEqual(sha_before, sha_after)
            self.assertEqual(report["source"]["sha256"], sha_before)
            self.assertEqual(report["source"]["page_count"], 1)
            self.assertEqual(report["document_classification"]["kind"], "vector")
            self.assertEqual(report["coordinate_system"]["space"], "pdf_paper_space")
            self.assertFalse(report["coordinate_system"]["scale_to_cad_model_known"])

            lines = [o for o in report["objects"] if o["kind"] == "vector_line"]
            rects = [o for o in report["objects"] if o["kind"] == "vector_rect"]
            texts = [o for o in report["objects"] if o["kind"] == "text"]
            self.assertEqual(len(lines), 2)
            self.assertEqual(len(rects), 1)
            self.assertTrue(any(t["geometry"]["text"] == "SHAFT-D40" for t in texts))

            # Verify known 200 pt horizontal line length and linewidth 2.0 pt
            thick_lines = [ln for ln in lines if ln["attributes"]["linewidth_pt"] == 2.0]
            self.assertEqual(len(thick_lines), 1)
            self.assertAlmostEqual(thick_lines[0]["geometry"]["length_pt"], 200.0, places=2)
            self.assertEqual(thick_lines[0]["evidence"]["page_number"], 1)
            self.assertEqual(thick_lines[0]["evidence"]["page_ref"], "page:1")
            self.assertEqual(len(thick_lines[0]["evidence"]["bbox_pt"]), 4)

    def test_04_multipage_and_rotated_page_normalization(self):
        p1 = "1 w 50 50 m 250 50 l S\nBT /F1 10 Tf 50 70 Td (PAGE1) Tj ET"
        p2 = "1 w 100 100 m 100 300 l S\nBT /F1 10 Tf 120 120 Td (ROT90) Tj ET"
        pdf_bytes = _build_pdf([
            {"width": 595, "height": 842, "rotate": 0, "content": p1, "has_font": True},
            {"width": 595, "height": 842, "rotate": 90, "content": p2, "has_font": True},
        ])

        with tempfile.TemporaryDirectory() as td:
            pdf_path = Path(td) / "multipage_rotated.pdf"
            pdf_path.write_bytes(pdf_bytes)
            report = pdf_parser.parse_pdf(pdf_path)

            self.assertEqual(report["source"]["page_count"], 2)
            self.assertEqual(report["pages"][0]["rotation_deg"], 0)
            self.assertAlmostEqual(report["pages"][0]["width_pt"], 595.0, places=1)
            self.assertAlmostEqual(report["pages"][0]["height_pt"], 842.0, places=1)

            self.assertEqual(report["pages"][1]["rotation_deg"], 90)
            # After 90-degree rotation, upright visual width/height swap (842 x 595)
            self.assertAlmostEqual(report["pages"][1]["width_pt"], 842.0, places=1)
            self.assertAlmostEqual(report["pages"][1]["height_pt"], 595.0, places=1)

            p2_objs = [o for o in report["objects"] if o["page_number"] == 2]
            self.assertTrue(len(p2_objs) >= 2)
            self.assertTrue(all(o["evidence"]["rotation_deg"] == 90 for o in p2_objs))
            self.assertTrue(all(o["page_ref"] == "page:2" for o in p2_objs))

    def test_05_raster_and_mixed_classification(self):
        raster_pdf = _build_pdf([
            {"width": 400, "height": 300, "content": "q 200 0 0 150 50 50 cm /Im0 Do Q", "has_image": True}
        ])
        mixed_pdf = _build_pdf([
            {
                "width": 400,
                "height": 300,
                "content": "q 200 0 0 150 50 50 cm /Im0 Do Q\n1 w 10 10 m 390 10 l S",
                "has_image": True,
            }
        ])

        with tempfile.TemporaryDirectory() as td:
            r_path = Path(td) / "raster_only.pdf"
            m_path = Path(td) / "mixed.pdf"
            r_path.write_bytes(raster_pdf)
            m_path.write_bytes(mixed_pdf)

            r_rep = pdf_parser.parse_pdf(r_path)
            self.assertEqual(r_rep["document_classification"]["kind"], "raster")
            self.assertEqual(r_rep["pages"][0]["observable_flags"], {
                "has_vector_geometry": False,
                "has_selectable_text": False,
                "has_raster_images": True,
            })

            m_rep = pdf_parser.parse_pdf(m_path)
            self.assertEqual(m_rep["document_classification"]["kind"], "mixed")
            self.assertTrue(m_rep["pages"][0]["observable_flags"]["has_vector_geometry"])
            self.assertTrue(m_rep["pages"][0]["observable_flags"]["has_raster_images"])

    def test_06_cli_end_to_end_and_sha256_preserved(self):
        pdf_bytes = _build_pdf([
            {"width": 595, "height": 842, "content": "1 w 10 10 m 110 10 l S", "has_font": False}
        ])
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            src = tmp / "cli_sample.pdf"
            out = tmp / "cli_report.json"
            src.write_bytes(pdf_bytes)
            sha_before = _sha256(src)

            rc = pdf_parser.main([str(src), "--out", str(out)])
            self.assertEqual(rc, 0)
            self.assertTrue(out.exists())
            self.assertEqual(_sha256(src), sha_before)

            data = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(data["source"]["sha256"], sha_before)
            self.assertEqual(data["document_classification"]["kind"], "vector")
            # Second run targeting same output must be rejected
            self.assertEqual(pdf_parser.main([str(src), "--out", str(out)]), 2)


if __name__ == "__main__":
    unittest.main()
