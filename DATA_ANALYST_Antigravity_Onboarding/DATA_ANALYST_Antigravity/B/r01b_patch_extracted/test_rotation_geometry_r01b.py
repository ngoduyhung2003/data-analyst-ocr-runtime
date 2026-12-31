"""Isolated source/validator geometry contract test for R01b.
Runs without PDFium; tests exactly the conditional mapping proposed in the patch.
Not a substitute for running the full repository test suite or CI.
"""
import unittest


def source_box_from_pdfium(width, height, rotation):
    # Mirrors the two modified lines in collect_ocr.preflight_pdfium.
    source_w, source_h = (height, width) if rotation in (90, 270) else (width, height)
    return [0.0, 0.0, float(source_w), float(source_h)]


def validator_actual_from_source(source_rect, rotation):
    # Mirrors existing ocr_evidence.validate_page lines 112-115.
    dims = [source_rect[2] - source_rect[0], source_rect[3] - source_rect[1]]
    if rotation in (90, 270):
        dims.reverse()
    return dims


class RotationContract(unittest.TestCase):
    def test_all_pdf_rotations(self):
        unrotated = [842.04, 595.44]
        for rotation in (0, 90, 180, 270):
            with self.subTest(rotation=rotation):
                pdfium_size = unrotated[::-1] if rotation in (90, 270) else unrotated
                source = source_box_from_pdfium(*pdfium_size, rotation)
                expected = validator_actual_from_source(source, rotation)
                self.assertEqual(expected, pdfium_size)
                self.assertEqual(source[2:], unrotated)

    def test_old_code_fails_for_270(self):
        rotation, pdfium_size = 270, [595.44, 842.04]
        old_source = [0, 0, *pdfium_size]
        self.assertNotEqual(validator_actual_from_source(old_source, rotation), pdfium_size)


if __name__ == '__main__':
    unittest.main(verbosity=2)
