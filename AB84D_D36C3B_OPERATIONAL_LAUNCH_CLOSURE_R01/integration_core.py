"""D3.1 deterministic offline integration. No real transport or LIVE authority.
Only the built-in in-memory fixture backend is supported. Not a service.
"""
import copy
import threading
from plan_protocol import Invalid, need, digest, canonical, timestamp, check_fixture_receipt
from decision_engine import decision, result_for, LOGIN
from safety_guard import Guard, clean_snapshot, clock_text, MARGIN

class MockBackend:
    def __init__(self, plan):
        self.plan = copy.deepcopy(plan)
        self.rows = clean_snapshot(plan)['steps']
        self.issue_ids = [None, None]
        self.created = [None, None]
        self.calls = []
        self.busy = False  # external fixture-only slot occupancy
        self.complete_inventory = True
        self.fault = None  # (step, action, fault kind), injected once
        self.ready = True  # fixture result readiness

    def slot_empty(self):
        return not self.busy and not any(r['attempts']['dispatch'] and r['phase'] != 'RELEASED' for r in self.rows)

    def matches(self, state):
        return (canonical(self.plan) == canonical(state['plan']) and
                canonical(self.rows) == canonical(state['snapshot']['steps']) and
                self.issue_ids == state['issue_ids'])

    def effect(self, step, action, now):
        i = 'AB'.index(step); r = self.rows[i]; a = r['attempts']; t = clock_text(now)
        need(i == 0 or self.rows[0]['phase'] == 'RELEASED', 'MOCK_ORDER')
        self.calls.append((step, action))
        kind = None
        if self.fault and self.fault[:2] == (step, action):
            kind = self.fault[2]; self.fault = None
        if kind == 'before': raise RuntimeError('MOCK_LOST_BEFORE_EFFECT')
        if action == 'issue':
            need(r['phase'] == 'NEW' and self.slot_empty(), 'MOCK_ISSUE_GATE')
            a[action] = 1; r.update(phase='IN_FLIGHT', issue=101+i)
            self.issue_ids[i] = 501+i; self.created[i] = t
            q = {'issue':r['issue'], 'issue_id':self.issue_ids[i], 'task_id':r['task_id'], 'nonce':r['nonce']}
        elif action == 'dispatch':
            need(r['phase'] == 'IN_FLIGHT' and a['issue'] == 1 and a['dispatch'] == 0 and self.slot_empty(), 'MOCK_DISPATCH_GATE')
            a[action] = 1
            q = {'mode':'MOCK_DISPATCH_ACK', 'task_id':r['task_id'], 'nonce':r['nonce']}
        elif action == 'result':
            need(r['phase'] == 'IN_FLIGHT' and a['dispatch'] == 1 and a['result'] == 0 and self.ready, 'MOCK_RESULT_GATE')
            a[action] = 1; r['phase'] = 'RESULT_CONFIRMED'
            q = {'repository':self.plan['repository'], 'issue':r['issue'], 'issue_id':self.issue_ids[i],
                 'task_id':r['task_id'], 'nonce':r['nonce'], 'author':LOGIN, 'comment_id':601+i,
                 'comment_count':1, 'issue_created_at':self.created[i], 'comment_created_at':t,
                 'result':result_for(self.plan['steps'][i],t), 'release':None}
            r['proof'] = copy.deepcopy(q)
        elif action == 'release':
            need(r['phase'] == 'RESULT_CONFIRMED' and not self.busy, 'MOCK_RELEASE_GATE')
            p = r['proof']; q = {**{k:p[k] for k in ('issue','issue_id','comment_id','task_id','nonce')},
                'result_sha256':digest(p['result']), 'stop_confirmed':True, 'slot_released':True, 'released_at':t}
            p['release'] = copy.deepcopy(q); r['phase'] = 'RELEASED'
        else: raise Invalid('MOCK_UNKNOWN_ACTION')
        if kind == 'after': raise RuntimeError('MOCK_LOST_AFTER_EFFECT')
        if kind == 'bad_ack': return {}
        return copy.deepcopy(q)

class IntegrationCore:
    def __init__(self, guard, backend):
        need(type(guard) is Guard and type(backend) is MockBackend, 'FIXTURE_TYPES_ONLY')
        self.guard = guard; self.backend = backend; self._lock = threading.Lock()

    @staticmethod
    def out(action, reason, step=None):
        return {'mode':'FIXTURE_INTEGRATION_ONLY','action':action,'reason':reason,'step':step,'live_authorized':False}

    def _halt(self, now, reason):
        # Internal fixture journal transition; no real permit or external side effect.
        try:
            self.guard._change('INTEGRATION_HALT',now,lambda s,_: self.guard._halt(s,reason),False)
        except Exception:
            return self.out('HALT','JOURNAL_UNAVAILABLE:'+reason)
        return self.out('HALT',reason)

    def tick(self, now):
        # Only same-instance serialization. Cross-process coordination is a later gate.
        with self._lock:
            try:
                clock_text(now); s=self.guard.inspect()
                if s['halt_reason'] or s['revoked']: return self.out('HALT',s['halt_reason'] or 'REVOKED')
                if s['pending'] is not None:
                    self.guard.recover(now); return self.out('HALT','UNSETTLED_RESERVATION_NO_RETRY')
                need(now >= timestamp(s['clock']), 'CLOCK_ROLLBACK')
                check_fixture_receipt(s['plan'],s['receipt'],now)
                if not self.backend.matches(s): return self._halt(now,'MOCK_STATE_MISMATCH')
                if all(r['phase']=='RELEASED' for r in s['snapshot']['steps']):
                    need(self.backend.slot_empty(),'FINAL_SLOT_NOT_EMPTY')
                    d=decision(s['plan'],s['receipt'],s['snapshot'],now)
                    need(d['action']=='COMPLETE','FINAL_DECISION')
                    return self.out('COMPLETE',d['reason'])
                need(now+MARGIN<min(timestamp(s['plan']['expires_at']),timestamp(s['receipt']['expires_at'])),'TIME_MARGIN')
                if not self.guard.observe_inventory(now,self.backend.complete_inventory,self.backend.slot_empty()):
                    return self.out('HALT',self.guard.inspect()['halt_reason'])
                s=self.guard.inspect(); d=decision(s['plan'],s['receipt'],s['snapshot'],now)
                if d['action']=='HALT': return self._halt(now,d['reason'])
                if d['action']=='COMPLETE': return self.out('COMPLETE',d['reason'])
                step=d['step']; r=s['snapshot']['steps']['AB'.index(step)]
                if d['action']=='PROPOSE_NEXT': action='issue'
                elif r['phase']=='NEW': return self.out('WAIT','SLOT_BUSY',step)
                elif r['phase']=='IN_FLIGHT' and not r['attempts']['dispatch']:
                    if not s['snapshot']['slot_empty']: return self.out('WAIT','SLOT_BUSY',step)
                    action='dispatch'
                elif r['phase']=='IN_FLIGHT':
                    if not self.backend.ready: return self.out('WAIT','RESULT_NOT_READY',step)
                    action='result'
                elif r['phase']=='RESULT_CONFIRMED':
                    if self.backend.busy: return self.out('WAIT','EXTERNAL_SLOT_BUSY',step)
                    # Release is a fixture-only observation, NOT a real release command.
                    q=self.backend.effect(step,'release',now)
                    if not self.guard.release(step,now,q): return self.out('HALT','INVALID_RELEASE')
                    return self.out('RELEASED','MOCK_RELEASE_CONFIRMED',step)
                else: return self._halt(now,'UNKNOWN_PHASE')
                ticket=self.guard.reserve(step,action,now)
                try: q=self.backend.effect(step,action,now)
                except Exception:
                    self.guard.settle(ticket,now,'UNCERTAIN'); return self.out('HALT','UNCERTAIN_NO_RETRY',step)
                if not self.guard.settle(ticket,now,'CONFIRMED',q): return self.out('HALT','INVALID_EVIDENCE_NO_RETRY',step)
                return self.out(action.upper(),'MOCK_CONFIRMED',step)
            except Exception as e:
                # Unexpected failure is fail-closed; a pending reservation is retained.
                return self._halt(now,str(e) if isinstance(e,Invalid) else 'INTEGRATION_ERROR:'+type(e).__name__)
