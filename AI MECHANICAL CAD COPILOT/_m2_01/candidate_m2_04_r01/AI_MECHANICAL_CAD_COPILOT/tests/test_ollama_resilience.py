import io
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import mechcad.knowledge as mod

class MockHTTP:
    def __init__(self, body):
        self.data = io.BytesIO(json.dumps(body).encode('utf-8'))
    def __enter__(self): return self.data
    def __exit__(self,*args): return False


def fail500(detail):
    return HTTPError(mod.OLLAMA_API, 500, 'Internal Server Error', {},
                     io.BytesIO(json.dumps({'error': detail}).encode('utf-8')))

class TestOllamaResilience(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cards, cls.sources = mod.load_data()
    def test_retry_then_success(self):
        err = fail500('llama runner exited unexpectedly')
        self.addCleanup(err.close)
        with patch.object(mod, 'time') as clock, patch.object(mod, 'urlopen', side_effect=[
                err,
                MockHTTP({'message': {'content': 'Dẫn thẻ [VKT1-NET-02].'}})]) as urlopen:
            ans = mod.ask_ollama('Nét đậm 0,35 mm và nét mảnh 0,25 mm có đúng tỷ lệ trong giáo trình không?', self.cards, self.sources)
        self.assertIn('tự phục hồi', ans)
        self.assertIn('[VKT1-NET-02]', ans)
        self.assertEqual(urlopen.call_count, 2)
        self.assertTrue(clock.sleep.called)
    def test_retry_failure_keeps_message(self):
        err1 = fail500('out of memory')
        err2 = fail500('still out of memory')
        self.addCleanup(err1.close)
        self.addCleanup(err2.close)
        with patch.object(mod, 'time'), patch.object(mod, 'urlopen', side_effect=[err1, err2]):
            ans = mod.ask_ollama('Nét đậm 0,35 mm và nét mảnh 0,25 mm có đúng tỷ lệ trong giáo trình không?', self.cards, self.sources)
        self.assertIn('HTTP 500', ans)
        self.assertIn('out of memory', ans)
        self.assertIn('Chỉ dùng bằng chứng', ans)
    def test_deterministic_ratio(self):
        calc = mod.independent_calculation('Nét đậm 0,35 mm và nét mảnh 0,25 mm có đúng tỷ lệ trong giáo trình không?')
        self.assertIn('1,4', calc)
        self.assertIn('KHÔNG ĐẠT', calc)
    def test_retrieve_preserved(self):
        ids = [c['id'] for c in mod.retrieve('Nét đậm 0,35 mm và nét mảnh 0,25 mm có đúng tỷ lệ trong giáo trình không?', self.cards)]
        self.assertIn('VKT1-NET-02', ids)

if __name__=='__main__': unittest.main()
