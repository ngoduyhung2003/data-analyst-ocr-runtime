import sys
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from mechcad.knowledge import load_data, retrieve, run_benchmark, evidence_text


class TestKnowledge(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cards, cls.sources = load_data()

    def test_cards_unique_and_source_grounded(self):
        self.assertGreaterEqual(len(self.cards), 12)
        self.assertEqual(len(self.cards), len(set(x['id'] for x in self.cards)))
        for x in self.cards:
            self.assertGreater(x['pdf_page'], 0)
            self.assertTrue(x['review'])

    def test_benchmark_retrieval(self):
        results = run_benchmark(self.cards, self.sources)
        self.assertEqual(len(results), 16)
        failed = [it['question'] for it, _got, ok in results if not ok]
        self.assertFalse(failed, f"Missing relevant cards: {failed}")

    def test_no_hallucinate_cad_data(self):
        result = evidence_text('Lực xi lanh khí nén 421,38N và tải trọng cắt chính xác?', self.cards, self.sources)
        self.assertNotIn('ĐẠT kỹ thuật', result)
        self.assertNotIn('Sửa CAD', result)

if __name__ == '__main__':
    unittest.main()
