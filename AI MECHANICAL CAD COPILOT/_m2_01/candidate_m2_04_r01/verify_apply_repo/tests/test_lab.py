import sys,unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import mechcad.ollama_lab as lab
class TestLab(unittest.TestCase):
 def test_25_questions(self):
  qs=lab.parse_questions((lab.DATA/'01_BO_DE_CHO_AI.md').read_text(encoding='utf-8'))
  self.assertEqual(len(qs),25)
  self.assertEqual(len(set(q for q,_ in qs)),25)
  self.assertEqual(qs[0][0],'NET-01')
  self.assertEqual(qs[-1][0],'DG-25')
 def test_evidence(self):
  self.assertIsInstance(lab.evidence('Lực kẹp W không phải bậc tự do định vị'),str)
 def test_retry(self):
  with patch.object(lab,'request',side_effect=[RuntimeError('500'),{'message':{'content':'ok'}}]) as f,patch.object(lab.time,'sleep'):
   answer=lab.chat('test')
   self.assertEqual(answer['answer'],'ok');self.assertEqual(f.call_count,2)
 def test_failure_handling(self):
  with patch.object(lab,'request',side_effect=RuntimeError('HTTP 500')),patch.object(lab.time,'sleep'):
   self.assertIn('HTTP 500',lab.chat('test')['error'])
 def test_no_answer_file_usage(self):
  self.assertNotIn('02_DAP_AN_DANH_GIA',Path(lab.__file__).read_text(encoding='utf-8'))
if __name__=='__main__':unittest.main()
