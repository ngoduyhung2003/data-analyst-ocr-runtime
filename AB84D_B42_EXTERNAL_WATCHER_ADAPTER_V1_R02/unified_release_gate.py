"""C3b safety patch, historical-only. Settle verified result before slot deletion.
Original modules retained. No live POST, credential access, or real Watcher.
"""
import copy
from bounded_session import Session
from metered_legacy_slot import HistoricalSlotController, slot, rec, release
from plan_protocol import need, digest, timestamp, REPO
from safety_guard import clock_text
from decision_engine import result_for, LOGIN
from dynamic_runtime_protocol import wire_preview
from runtime_adapter import expected_wire
from handoff_candidate import marker
from agent_bridge.util import dumps
from agent_bridge.queue_publisher import ResultPublisher
from agent_bridge.redact import Redactor
from live_read_preflight import BASE


class GatedController(HistoricalSlotController):
    def finish(self, settle_before_release):
        try:
            self.guard(); need(self.active is not None, 'NO_ACTIVE_SLOT')
            task, ack, expected = self.active; n = ack['number']; root = self.root
            with rec.lock(root):
                claim = {'issue':n,'task_id':task['task_id'],'nonce':task['nonce']}
                files = {k:rec.text_file(slot.path(root,k)) for k in rec.FILES if k != slot.POST}
                files[slot.POST] = dumps(claim)
                evidence = {k:slot.read_json(slot.path(root,k)) for k in release.LIFE_FILES}
                c,t,r = release.validate_evidence(root, {'files':files}, evidence, self.now)
                need(c==claim and t==task,'SLOT_IDENTITY')
                body = ResultPublisher(None,Redactor(),{},LOGIN).render(r)
                rows = [x for x in self.t.get() if x['number']==n]
                need(rows == [ack], 'ISSUE_CHANGED')
                need(self.t.get(n)==[], 'EXISTING_RESULT')
                slot.new_file(slot.path(root,slot.POST),dumps(claim))
                def verify(c):
                    need(type(c.get('id')) is int and c['id']>0 and c.get('issue_url')==BASE+'/issues/'+str(n) and c.get('user',{}).get('login')==LOGIN and c.get('body')==body,'COMMENT_ACK')
                    need(c.get('created_at')==c.get('updated_at') and timestamp(r['completed_at'])<=timestamp(c['created_at'])<=self.now,'COMMENT_TIME_OR_EDIT')
                comment=self.t.request('result',issue=n,body={'body':body},validate=verify)
                # Enforce complete fixture identity on EVERY post-write readback,
                # including the last read in the original release routine.
                def confirmed_get(issue=None):
                    rows=self.t.get(issue)
                    if issue is None:
                        need([x for x in rows if x['number']==n]==[{**ack,'comments':1}], 'ISSUE_RECEIPT_CHANGED')
                    else:
                        need(issue==n and rows==[comment], 'COMMENT_READBACK')
                    return rows
                record=rec.reconcile(root,confirmed_get,self.now,release=False)
                need(record is not None and record['comment_id']==comment['id'],'ARCHIVE_COMMENT_MISMATCH')
                need(record['files']==files,'ARCHIVE_SNAPSHOT_CHANGED')
                need(all(slot.read_json(slot.path(root,k))==v for k,v in evidence.items()), 'LIFECYCLE_CHANGED')
                # The callback must commit logical RESULT_CONFIRMED before release.
                settle_before_release(record,evidence,comment,r)
                need(all(rec.text_file(slot.path(root,k))==v for k,v in files.items()),'SLOT_CHANGED_AFTER_SETTLE')
                need(all(slot.read_json(slot.path(root,k))==v for k,v in evidence.items()),'LIFECYCLE_CHANGED_AFTER_SETTLE')
                stored=release.release(root,confirmed_get,self.now,n,comment['id'])
                need(stored['evidence']==evidence,'LIFECYCLE_ARCHIVE_CHANGED')
                need(not any(slot.path(root,k).exists() for k in (*rec.FILES,*release.LIFE_FILES)),'SLOT_NOT_EMPTY')
            self.done.append({'issue':n,'comment_id':comment['id'],'task_id':task['task_id']});self.active=None
            if len(self.done)==2:self.t.halt()
            return self.done[-1]
        except BaseException:
            self.t.halt();raise


class UnifiedSession(Session):
    def start(self,step):
        def work():
            need(self.slot_empty(),'SLOT_BUSY');self.observe(True)
            t=self.g.reserve(step,'issue',self.clock)
            if self.c is None:
                self.c=GatedController(self.root/'slot',self.p,self.r,self.j,self.w,clock_text(self.clock))
                request=self.c.t.request
                def observed(kind,**kw):
                    result=request(kind,**kw)
                    if kind=='inventory':
                        for old in self.released_issues:
                            need([i for i in result if i['number']==old['number']]==[old],'RELEASED_ISSUE_CHANGED')
                    self.observed.append((kind,copy.deepcopy(result)));return result
                self.c.t.request=observed
            n=self.c.begin(step);task,ack,_=self.c.active
            claim={'issue':n,'issue_id':ack['id'],'task_id':task['task_id'],'nonce':task['nonce']}
            need(self.g.settle(t,self.clock,'CONFIRMED',claim),'ISSUE_SETTLE')
            env={'mode':'HISTORICAL_FILE_HANDOFF_ONLY','plan_sha256':digest(self.p),'step':step,'claim':claim,'preview':wire_preview(self.p,self.r,step,self.clock),'live_authorized':False}
            self.put(step,'issue',marker(env,'issue'));self.env=env
        self.tick('ISSUE',work)

    def finish_step(self,step):
        def work():
            env=self.env;need(env['step']==step,'RESULT_STEP');self.observe(False)
            ticket=self.g.reserve(step,'result',self.clock);task,ack,_=self.c.active;n=ack['number'];root=self.root/'slot'
            s=self.p['steps']['AB'.index(step)]
            ap=slot.path(root,f'{rec.ARCHIVE}/issue-{n}.json');lp=slot.path(root,f'{rec.ARCHIVE}/lifecycle-{n}.json')
            confirmed={}
            def settle(record,evidence,comment,result):
                need(not self.slot_empty(),'PREMATURE_RELEASE')
                claim,t,r=release.validate_evidence(root,record,evidence,self.clock)
                need(r==result==expected_wire(s,result['completed_at']) and t==task,'WIRE_RESULT')
                need(record['comment_id']==comment['id'] and rec.load_archive(root,ap,self.clock)==record,'RECEIPT_BINDING')
                q={'repository':REPO,'issue':n,'issue_id':ack['id'],'task_id':claim['task_id'],'nonce':claim['nonce'],'author':LOGIN,'comment_id':comment['id'],'comment_count':1,'issue_created_at':ack['created_at'],'comment_created_at':comment['created_at'],'result':result_for(s,result['completed_at']),'release':None}
                need(self.g.settle(ticket,self.clock,'CONFIRMED',q),'RESULT_SETTLE')
                row=self.g.inspect()['snapshot']['steps']['AB'.index(step)]
                need(row['phase']=='RESULT_CONFIRMED' and row['proof']==q,'PRE_RELEASE_CHECKPOINT')
                confirmed.update(q=q,result=result,comment=comment,evidence=evidence)
                self.seal(ap)
                self.put(step,'result',marker(env,'result',wire=result,comment_id=comment['id']))
            done=self.c.finish(settle)
            need(self.slot_empty() and bool(confirmed),'SLOT_NOT_EMPTY_OR_UNCONFIRMED')
            q=confirmed['q'];result=confirmed['result'];comment=confirmed['comment'];l=slot.read_json(lp)
            need(l['evidence']==confirmed['evidence'] and l['comment_id']==done['comment_id']==comment['id'],'RELEASE_RECEIPT_BINDING')
            for path,h in self.sealed:
                need(path.is_file() and not path.is_symlink() and digest(path.read_bytes().hex())==h,'EVIDENCE_CHANGED_AFTER_RELEASE')
            proof={**{k:q[k] for k in ('issue','issue_id','comment_id','task_id','nonce')},'result_sha256':digest(q['result']),'stop_confirmed':True,'slot_released':True,'released_at':clock_text(self.clock)}
            need(self.g.release(step,self.clock,proof),'RELEASE_SETTLE');self.seal(lp)
            self.put(step,'release',marker(env,'release',proof=proof));self.released_issues.append({**ack,'comments':1})
        self.tick('RELEASED',work)
