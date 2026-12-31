import tempfile
import subprocess
import sys
import unittest
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from live_boundary_contract import *

NOW='2020-01-01T00:00:00Z'; END='2020-01-01T01:00:00Z'; H='a'*64
BODY={'title':'[HTTP CONTRACT FIXTURE] A','body':'NON-EXECUTABLE HTTP CONTRACT FIXTURE\nA'}
class BoundaryTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.p=Path(self.tmp.name)/'attempts.db';self.j=AttemptJournal(self.p,H,END,create=True)
    def reply(self,kind,issue=None,page=None,raw=b'{}',status=None):
        m,u=route(kind,issue,page);return (status if status is not None else (200 if m=='GET' else 201),u,raw,'')
    def test_routes(self):
        for k in ROUTES:
            with self.subTest(k=k):
                s=ROUTES[k][1];m,u=route(k,17 if '{issue}' in s else None,1 if '{page}' in s else None);self.assertTrue(u.startswith(BASE))
    def test_reject_arbitrary_route(self):
        with self.assertRaises(Invalid): route('https://example.org')
    def test_reject_old_issue(self):
        with self.assertRaises(Invalid): route('result',16)
    def test_reject_page(self):
        with self.assertRaises(Invalid): route('inventory',page=5)
    def test_get_body(self):
        with self.assertRaises(Invalid): make_request('repo',body={})
    def test_reject_live_wire(self):
        with self.assertRaises(Invalid): make_request('create',body={'title':'[TASK] A','body':'```agent-bridge-task\n{}\n```'})
    def test_no_credentials(self):
        r=make_request('create',body=BODY);self.assertNotIn('Authorization',dict(r.header_items()));self.assertEqual(r.get_method(),'POST')
    def test_reject_actual_opener(self):
        with self.assertRaises(Invalid): Boundary(self.j,object())
    def test_live_disabled(self):
        with self.assertRaises(Invalid): live_entrypoint()
    def test_confirm_get(self):
        b=Boundary(self.j,ScriptedWire([self.reply('repo')]));self.assertEqual(b.request('R','repo',NOW),({},''));self.assertEqual(self.j.status()['counts']['GET'],1)
    def test_count_each_page(self):
        b=Boundary(self.j,ScriptedWire([self.reply('inventory',page=i,raw=b'[]') for i in (1,2,3)]))
        for i in (1,2,3): b.request('P'+str(i),'inventory',NOW,page=i)
        self.assertEqual(self.j.status()['counts']['GET'],3)
    def test_posts_separate(self):
        b=Boundary(self.j,ScriptedWire([self.reply('create'),self.reply('result',17)]));b.request('A','create',NOW,body=BODY);b.request('C','result',NOW,issue=17,body={'body':BODY['body']});self.assertEqual(self.j.status()['counts'],{'GET':0,'ISSUE_POST':1,'COMMENT_POST':1})
    def test_post_budget(self):
        w=ScriptedWire([self.reply('create')]*3);b=Boundary(self.j,w)
        for k in ('A','B'): b.request(k,'create',NOW,body=BODY)
        with self.assertRaises(Invalid): b.request('C','create',NOW,body=BODY)
        self.assertEqual(len(w.calls),2)
    def test_get_budget(self):
        w=ScriptedWire([self.reply('repo')]*33);b=Boundary(self.j,w)
        for i in range(32): b.request('R'+str(i),'repo',NOW)
        with self.assertRaises(Invalid): b.request('OVER','repo',NOW)
        self.assertEqual(len(w.calls),32)
    def test_duplicate(self):
        b=Boundary(self.j,ScriptedWire([self.reply('repo')]*2));b.request('R','repo',NOW)
        with self.assertRaises(Invalid): b.request('R','repo',NOW)
    def test_uncertain(self):
        w=ScriptedWire([TimeoutError()]);b=Boundary(self.j,w)
        with self.assertRaises(Invalid): b.request('A','create',NOW,body=BODY)
        self.assertEqual(self.j.status()['counts']['ISSUE_POST'],1);self.assertTrue(self.j.status()['halted'])
        with self.assertRaises(Invalid): b.request('B','create',NOW,body=BODY)
        self.assertEqual(len(w.calls),1)
    def test_empty_post(self):
        b=Boundary(self.j,ScriptedWire([self.reply('create',raw=b'')]));
        with self.assertRaises(Invalid): b.request('A','create',NOW,body=BODY)
        self.assertTrue(self.j.status()['halted'])
    def test_bad_status(self):
        b=Boundary(self.j,ScriptedWire([self.reply('create',status=403)]));
        with self.assertRaises(Invalid): b.request('A','create',NOW,body=BODY)
        self.assertTrue(self.j.status()['halted'])
    def test_duplicate_json(self):
        b=Boundary(self.j,ScriptedWire([self.reply('repo',raw=b'{"x":1,"x":2}')]));
        with self.assertRaises(Invalid): b.request('R','repo',NOW)
    def test_redirect(self):
        b=Boundary(self.j,ScriptedWire([(200,'https://example.org',b'{}','')]));
        with self.assertRaises(Invalid): b.request('R','repo',NOW)
    def test_pending_reopen(self):
        self.j.reserve('A','create',make_request('create',body=BODY),NOW)
        j=AttemptJournal(self.p,H,END);self.assertEqual(j.status()['unsettled'],1)
        with self.assertRaises(Invalid): j.reserve('B','create',make_request('create',body=BODY),NOW)
    def test_no_reset(self):
        with self.assertRaises(FileExistsError): AttemptJournal(self.p,H,END,create=True)
    def test_wrong_plan(self):
        with self.assertRaises(Invalid): AttemptJournal(self.p,'b'*64,END)
    def test_expiry(self):
        with self.assertRaises(Invalid): self.j.reserve('R','repo',make_request('repo'),'2020-01-01T00:59:30Z')
    def test_clock_rollback(self):
        b=Boundary(self.j,ScriptedWire([self.reply('repo')]));b.request('R','repo','2020-01-01T00:01:00Z')
        with self.assertRaises(Invalid): b.request('S','repo',NOW)
    def test_concurrent_reservation(self):
        def f(i):
            try: self.j.reserve('R'+str(i),'repo',make_request('repo'),NOW);return True
            except Invalid: return False
        with ThreadPoolExecutor(max_workers=2) as e: self.assertEqual(sum(e.map(f,(1,2))),1)
        self.assertEqual(self.j.status()['counts']['GET'],1)
    def test_child_exit_after_reservation(self):
        code="from live_boundary_contract import *; import os,sys; j=AttemptJournal(sys.argv[1],'a'*64,'2020-01-01T01:00:00Z'); j.reserve('R','repo',make_request('repo'),'2020-01-01T00:00:00Z'); os._exit(17)"
        child=subprocess.run([sys.executable,'-B','-c',code,str(self.p)],check=False,timeout=10)
        self.assertEqual(child.returncode,17)
        self.assertEqual(self.j.status()['unsettled'],1)
        with self.assertRaises(Invalid): self.j.reserve('S','repo',make_request('repo'),NOW)
    def test_response_size(self):
        b=Boundary(self.j,ScriptedWire([self.reply('repo',raw=b' '* (MAX_BYTES+1))]))
        with self.assertRaises(Invalid): b.request('R','repo',NOW)
        self.assertTrue(self.j.status()['halted'])
if __name__=='__main__': unittest.main()
