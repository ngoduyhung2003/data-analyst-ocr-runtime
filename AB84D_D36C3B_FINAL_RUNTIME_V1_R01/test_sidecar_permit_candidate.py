import tempfile, unittest, uuid, json, copy, subprocess, sys
from pathlib import Path
from unittest.mock import patch
from test_live_plan_proposal import plan,NOW,HASH
from sidecar_permit_candidate import *
from plan_protocol import Invalid
from metered_legacy_slot import LEGACY
import AB74_LIFECYCLE_PROBE_V3_2 as life

class PermitTests(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup);self.base=Path(t.name);self.root=self.base/'slot';self.root.mkdir()
        for k in ('state','inbox','outbox','config'):(self.root/k).mkdir()
        (self.root/'config/bridge.config.example.json').write_bytes((LEGACY/'config/bridge.config.example.json').read_bytes());slot.prepare(self.root)
        self.p=plan();self.shown=[];self.r=confirm_rehearsal(self.p,HASH,clock=lambda:NOW,ask=lambda _:self.shown[-1].splitlines()[-1],show=self.shown.append)
        self.a=HandoffPermit.create(self.base/'permit.db',self.p,HASH,self.r,NOW);self.task=wire_task(self.p,'A')
    def stage(self):self.a.arm('A',17,self.task,NOW);slot.stage(self.root,17,self.task)
    def evidence(self,stage=True):
        if stage:self.stage()
        claim=self.a.reserve(self.root,NOW);t=self.task
        r={'protocol_version':'1.0','project_id':t['project_id'],'task_id':t['task_id'],'nonce':t['nonce'],'sender':t['receiver'],'receiver':t['sender'],'status':'completed','completed_at':NOW,'model_actual':None,'result':{'echo_nonce':t['nonce']},'evidence':[],'blocker':None}
        slot.new_file(slot.path(self.root,slot.DISPATCH),'one dispatch only; no retry\n');slot.new_file(slot.path(self.root,slot.OUT),dumps(r));m={**claim,'marker':'c'*64};slot.new_file(slot.path(self.root,life.MARK),dumps(m))
        event={'workspacePaths':[str(self.root)],'lastUserInput':life.prompt(m['marker']),'conversationId':str(uuid.UUID(int=17)),'toolCall':{'name':'write_file','args':{'Path':str(self.root/slot.OUT),'Overwrite':False,'Content':dumps(r)}}}
        with patch.object(slot,'now',return_value=timestamp(NOW)):
            self.assertEqual(life.post(event,self.root),'POST_ACCEPTED');self.assertEqual(life.stop({**event,'fullyIdle':True,'terminationReason':life.DONE,'continuationActive':False},self.root),'STOP_ACCEPTED')
        return claim
    def test_confirm_rehearsal_only(self):self.assertFalse(self.r['live_authorized']);self.assertTrue(self.a.gate(digest(self.p),NOW))
    def test_wrong_confirmation(self):
        with self.assertRaises(Invalid):confirm_rehearsal(self.p,HASH,clock=lambda:NOW,ask=lambda _:'yes',show=lambda _:None)
    def test_live_receipt_rejected(self):
        with self.assertRaises(Invalid):HandoffPermit.create(self.base/'other.db',self.p,HASH,{**self.r,'live_authorized':True},NOW)
    def test_recreate_denied(self):
        with self.assertRaises(FileExistsError):HandoffPermit.create(self.a.path,self.p,HASH,self.r,NOW)
    def test_B_first(self):
        with self.assertRaises(Invalid):self.a.arm('B',17,wire_task(self.p,'B'),NOW)
    def test_wrong_task(self):
        with self.assertRaises(Invalid):self.a.arm('A',17,{**self.task,'nonce':'f'*32},NOW)
    def test_missing_inbox(self):
        self.a.arm('A',17,self.task,NOW)
        with self.assertRaises(Exception):self.a.reserve(self.root,NOW)
    def test_changed_claim(self):
        self.stage();slot.path(self.root,slot.CLAIM).write_text(dumps({'issue':18,'task_id':self.task['task_id'],'nonce':self.task['nonce']}))
        with self.assertRaises(Invalid):self.a.reserve(self.root,NOW)
    def test_restart_after_reservation(self):
        self.stage();self.a.reserve(self.root,NOW);b=HandoffPermit(self.a.path,self.p,HASH)
        with self.assertRaises(Invalid):b.reserve(self.root,NOW)
        with self.assertRaises(Invalid):b.gate(digest(self.p),NOW)
    def test_revoke(self):
        self.stage();self.a.revoke(NOW)
        with self.assertRaises(Invalid):self.a.reserve(self.root,NOW)
    def test_expiry(self):
        self.stage()
        with self.assertRaises(Invalid):self.a.reserve(self.root,self.p['expires_at'])
    def test_stop_verification(self):
        c=self.evidence();self.assertEqual(len(self.a.verify_stop(self.root,c,NOW)),64);self.assertTrue(self.a.gate(digest(self.p),NOW));self.assertTrue(slot.path(self.root,slot.CLAIM).exists());self.assertFalse(slot.path(self.root,slot.POST).exists())
        with self.assertRaises(Invalid):self.a.arm('B',18,wire_task(self.p,'B'),NOW)
    def test_missing_stop(self):
        c=self.evidence();slot.path(self.root,life.STOP).unlink()
        with self.assertRaises(Exception):self.a.verify_stop(self.root,c,NOW)
    def test_role_locks(self):
        for rel in LOCKS:
            p=self.root/rel;p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(b'0')
        with role_lease(self.root,'controller') as a, role_lease(self.root,'watcher') as b:a();b()
    def test_context_exact(self):
        pid=str(uuid.uuid4());d=self.base/'projects';d.mkdir();e={'ANTIGRAVITY_PROJECT_ID':pid,'ANTIGRAVITY_LS_ADDRESS':'fixture','ANTIGRAVITY_CSRF_TOKEN':'fixture'}
        grants=[f'read_file({self.root}/{slot.RULE})',f'read_file({self.root}/{slot.IN})',f'write_file({self.root}/{slot.OUT})'];p=d/(pid+'.json');x={'sidecar':{'sidecarId':slot.SIDECAR},'permissionGrants':{'permissionGrants':{'allow':grants}}};p.write_text(json.dumps(x))
        self.assertTrue(check_context(self.root,d,env=e,which=lambda _: 'fixture'))
        x['permissionGrants']['permissionGrants']['allow'].append('shell(*)');p.write_text(json.dumps(x))
        with self.assertRaises(Exception):check_context(self.root,d,env=e,which=lambda _: 'fixture')
    def test_cross_process_reservation(self):
        self.stage()
        code="""import sys
from pathlib import Path
from sidecar_permit_candidate import HandoffPermit
from test_live_plan_proposal import plan,NOW,HASH
try:
 HandoffPermit(Path(sys.argv[1]),plan(),HASH).reserve(Path(sys.argv[2]),NOW)
except Exception: sys.exit(3)
"""
        args=[sys.executable,'-B','-c',code,str(self.a.path),str(self.root)]
        a=subprocess.Popen(args);b=subprocess.Popen(args)
        self.assertEqual(sorted([a.wait(timeout=10),b.wait(timeout=10)]),[0,3]);self.assertEqual(self.a.status()['steps'][0]['phase'],'RESERVED')
    def test_publisher_gate_handoff(self):
        import test_live_publisher_candidate as f
        from live_publisher_candidate import ScopedPublisher
        from live_boundary_contract import AttemptJournal
        # Reuse the publisher's exact response fixture and injected TLS connection.
        case=f.LivePublisherTests('test_issue_exact_and_readback');case.setUp();self.addCleanup(case.doCleanups)
        task,i,r,c=case.fixture();replies=[f.Response(f.REPO),f.Response(f.rows()),f.Response(i,status=201),f.Response(i)]
        log=[];j=AttemptJournal(self.base/'http.db',digest(self.p),self.p['expires_at'],create=True)
        pub=ScopedPublisher(self.p,HASH,j,f.TOKEN,lambda h:self.a.gate(h,NOW),self.root,clock=lambda:NOW,connection_factory=lambda *a,**kw:f.Conn(replies.pop(0),log))
        a=pub.publish_issue('A');self.a.arm('A',a['issue'],a['task'],NOW);slot.stage(self.root,a['issue'],a['task'])
        claim=self.evidence(stage=False);self.a.verify_stop(self.root,claim,NOW)
        replies.extend([f.Response(i),f.Response([]),f.Response(c,status=201),f.Response([c]),f.Response({**i,'comments':1})])
        result=pub.publish_result();self.assertTrue(result['slot_retained']);self.assertEqual(j.status()['counts'],{'GET':7,'ISSUE_POST':1,'COMMENT_POST':1})
        with self.assertRaises(Invalid):self.a.arm('B',18,wire_task(self.p,'B'),NOW)
    def test_context_missing_agentapi(self):
        pid=str(uuid.uuid4());d=self.base/'projects';d.mkdir();e={'ANTIGRAVITY_PROJECT_ID':pid,'ANTIGRAVITY_LS_ADDRESS':'fixture','ANTIGRAVITY_CSRF_TOKEN':'fixture'}
        grants=[f'read_file({self.root}/{slot.RULE})',f'read_file({self.root}/{slot.IN})',f'write_file({self.root}/{slot.OUT})']
        (d/(pid+'.json')).write_text(json.dumps({'sidecar':{'sidecarId':slot.SIDECAR},'permissionGrants':{'permissionGrants':{'allow':grants}}}))
        with self.assertRaisesRegex(Invalid,'AGENTAPI_MISSING'):check_context(self.root,d,env=e,which=lambda _:None)
    def test_context_missing(self):
        with self.assertRaises(Invalid):check_context(self.root,self.base,env={},which=lambda _:None)
if __name__=='__main__':unittest.main()
