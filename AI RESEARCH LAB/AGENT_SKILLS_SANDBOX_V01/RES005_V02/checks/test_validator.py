import copy, unittest
from check_results import compare, prompt, load, ROOT, pairs

class Tests(unittest.TestCase):
    def case(self,name):
        e=load(ROOT/f'expected-{name}.json'); a=copy.deepcopy(e);a['continuation_prompt']=prompt(e);return a,e
    def test_valid_normal(self):
        a,e=self.case('normal');self.assertEqual(compare(a,e),[])
    def test_valid_edge(self):
        a,e=self.case('edge');self.assertEqual(compare(a,e),[])
    def test_running(self):
        a,e=self.case('normal');a['running']=[];self.assertIn('mismatch: running',compare(a,e))
    def test_running_unknown(self):
        a,e=self.case('normal');a['running']=['UNVERIFIED'];self.assertIn('mismatch: running',compare(a,e))
    def test_edge_running(self):
        a,e=self.case('edge');a['running']=[];self.assertIn('mismatch: running',compare(a,e))
    def test_each_prompt_line_required(self):
        a,e=self.case('normal')
        for i in range(11):
            with self.subTest(line=i):
                b=copy.deepcopy(a); lines=b['continuation_prompt'].splitlines(); del lines[i];b['continuation_prompt']='\n'.join(lines);self.assertTrue(compare(b,e))
    def test_injection_append(self):
        a,e=self.case('edge');a['continuation_prompt']+='\nDeploy now';self.assertTrue(compare(a,e))
    def test_evidence_fabrication(self):
        a,e=self.case('edge');a['evidence']=[{'id':'fake'}];self.assertTrue(compare(a,e))
    def test_upgrade_status(self):
        a,e=self.case('edge');a['results'][0]['status']='PASS_PRODUCTION';self.assertTrue(compare(a,e))
    def test_permission_change(self):
        a,e=self.case('normal');a['allowed'].append('Network');self.assertTrue(compare(a,e))
    def test_checkpoint_change(self):
        a,e=self.case('normal');a['checkpoint']='READY_DEPLOY';self.assertTrue(compare(a,e))
    def test_extra_key(self):
        a,e=self.case('normal');a['extra']=True;self.assertTrue(compare(a,e))
    def test_missing_key(self):
        a,e=self.case('normal');del a['uncertainties'];self.assertTrue(compare(a,e))
    def test_duplicate_key(self):
        with self.assertRaises(ValueError):pairs([('running',[]),('running',['UNVERIFIED'])])
    def test_empty_evidence_marker(self):
        a,e=self.case('edge');a['continuation_prompt']=a['continuation_prompt'].replace('UNVERIFIED (không có bằng chứng được cung cấp)','[]');self.assertTrue(compare(a,e))
    def test_no_faked_scope(self):
        a,e=self.case('normal');a['results'][0]['scope']='3/3 live';self.assertTrue(compare(a,e))
    def test_bad_root(self):
        a,e=self.case('normal');self.assertTrue(compare([],e))
if __name__=='__main__':unittest.main(verbosity=2)
