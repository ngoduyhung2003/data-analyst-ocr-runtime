import unittest

import mechcad.ollama_lab as lab


class TestKnowledgeRetrieval(unittest.TestCase):
    def test_01_pilot_question_retrieves_lineweight_ratio_and_visible_hidden_cards(self):
        pilot_q = (
            "Dữ liệu DXF MAU_KIEM_TRA (layout Model, đơn vị mm): 9 đối tượng "
            "(LINE 4: handles 8C=100, 8D=100, 8E=40, 8F=100; CIRCLE 1; ARC 1; LWPOLYLINE 1; INSERT 1; TEXT 1). "
            "Quan hệ LINE: PARALLEL=2, PERPENDICULAR=3, SHARED_ENDPOINT=4, COLLINEAR=1. "
            "Nét vẽ: layer NET_THAY và NET_KHUAT đều dùng lineweight BYLAYER (-1). "
            "Hãy đánh giá ngắn gọn: có đủ dữ liệu để kết luận tỷ lệ nét đậm/nét mảnh và chức năng cơ khí của các nét không?"
        )
        ids = [c["id"] for c in lab.cards_for(pilot_q, limit=3)]
        self.assertIn("VKT1-NET-02", ids)
        self.assertIn("VKT1-NET-01", ids)
        self.assertNotIn("ATLAS-DG-01", ids)

    def test_02_vietnamese_diacritic_and_iy_variants(self):
        # Accent-free + i/y variant
        ids_no_acc = [c["id"] for c in lab.cards_for("ti so chieu rong net dam va net manh", limit=3)]
        self.assertEqual(ids_no_acc[0], "VKT1-NET-02")

        ids_fit = [c["id"] for c in lab.cards_for("kieu lap H7 giua lo va truc", limit=3)]
        self.assertIn("DS-LAP-02", ids_fit)

        ids_clamp = [c["id"] for c in lab.cards_for("luc kep W co phai bac tu do dinh vi khong", limit=3)]
        self.assertIn("DGA-W-01", ids_clamp)

    def test_03_source_and_scope_preserved(self):
        cards = lab.cards_for("tỷ số nét đậm và nét mảnh 0,35 và 0,25", limit=3)
        self.assertTrue(len(cards) >= 1)
        for c in cards:
            self.assertTrue(c.get("source_id"))
            self.assertTrue(c.get("scope"))


if __name__ == "__main__":
    unittest.main()
