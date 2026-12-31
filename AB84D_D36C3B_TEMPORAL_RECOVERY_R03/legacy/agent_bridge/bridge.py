"""Bridge orchestration: one idempotent ``run_once`` pass.

Order: recover interrupted -> flush unpublished -> collect results -> intake
queue -> dispatch ready. agentapi is only ever called from the dispatch step
and only for tasks that are ready/retry (never when there is nothing to do).
"""
import json
import re
from collections import Counter

from .collector import ResultCollector
from .github_client import GitHubError
from .protocol import (ID_RE, NONCE_RE, ProtocolError, build_result, parse_block,
                       validate_result_schema)
from .queue_publisher import QueueReader, ResultPublisher
from .state import StateError
from .util import sha256_hex, to_iso
from .validator import validate_task

# Rejections for which we stay silent (no comment, no label): the issue may be
# someone else's / another project's / an untrusted author's.
def build_result_from(obj):
    return validate_result_schema(obj)


SILENT_CODES = {"project_mismatch", "sender_not_allowed", "author_not_allowed",
                "receiver_mismatch", "task_id_conflict"}


class Bridge:
    def __init__(self, cfg, github, state, audit, adapter, router, approvals, clock, redactor):
        self.cfg = cfg
        self.github = github
        self.state = state
        self.audit = audit
        self.adapter = adapter
        self.router = router
        self.approvals = approvals
        self.clock = clock
        self.redactor = redactor
        self.reader = QueueReader(github, cfg.labels["queued"], cfg.limits["max_issues_per_poll"])
        self.publisher = ResultPublisher(github, redactor, cfg.labels, cfg.bridge_login)
        self.collector = ResultCollector(cfg.paths["outbox_dir"], cfg.project_id, cfg.receiver_id)

    # ------------------------------------------------------------------
    def run_once(self):
        s = Counter()
        with self.state.lock():
            self.audit.refresh()
            self._recover_interrupted(s)
            self._flush_unpublished(s)
            self._collect_running(s)
            self._intake(s)
            self._dispatch_ready(s)
            self.audit.write("run_complete", **dict(s))
        return dict(s)

    # ---- helpers ------------------------------------------------------
    def _now(self):
        return self.clock.now()

    def _result(self, task_id, nonce, receiver, status, blocker=None, **kw):
        return build_result(project_id=self.cfg.project_id, sender=self.cfg.receiver_id,
                            receiver=receiver, task_id=task_id, nonce=nonce, status=status,
                            completed_at=to_iso(self._now()), blocker=blocker, **kw)

    def _finalize(self, rec, term_status, result):
        # Agent-supplied content is untrusted: redact BEFORE it is persisted anywhere.
        result = build_result_from(self.redactor.redact(result))
        self.state.transition(rec["task_id"], term_status, result=result,
                              result_status=result["status"])
        self.audit.write("task_finalized", task_id=rec["task_id"], status=term_status,
                         result_status=result["status"], blocker=result["blocker"])
        self._publish_task(rec["task_id"])

    def _publish_task(self, task_id):
        rec = self.state.get(task_id)
        if rec["published"]:
            return
        try:
            outcome = self.publisher.publish(rec["issue_number"], rec["result"])
        except GitHubError as e:
            self.audit.write("publish_failed", task_id=task_id, code=e.code)
            return
        self.state.mark_published(task_id, outcome)
        self.audit.write("result_published", task_id=task_id, outcome=outcome)

    # ---- recovery -----------------------------------------------------
    def _recover_interrupted(self, s):
        for rec in self.state.by_status("new"):
            # Intake persisted the task before choosing its initial state.
            self.state.transition(rec["task_id"],
                                  "awaiting_approval" if rec["requires_approval"] else "ready")
            self.audit.write("recovered_new_task", task_id=rec["task_id"])
            s["recovered_new"] += 1
        for rec in self.state.by_status("dispatching"):
            # Outcome of the previous dispatch is unknown (crash). The attempt was
            # already counted before the call, so max_attempts still bounds retries.
            self.state.transition(rec["task_id"], "retry", last_error="interrupted_dispatch")
            self.audit.write("recovered_interrupted_dispatch", task_id=rec["task_id"],
                             attempts=rec["attempts"])
            s["recovered"] += 1

    def _flush_unpublished(self, s):
        for rec in self.state.unpublished_terminal():
            self._publish_task(rec["task_id"])
            s["flush_attempted"] += 1
        for key, v in self.state.pending_rejection_publishes():
            try:
                self.publisher.publish(v["issue_number"], v["result"])
                self.state.clear_rejection_pending(key)
                s["rejection_flushed"] += 1
            except GitHubError as e:
                self.audit.write("publish_failed", key=key[:40], code=e.code)

    # ---- collect ------------------------------------------------------
    def _collect_running(self, s):
        for rec in self.state.by_status("running"):
            task = rec["task"]
            if self._now() >= self._exp(rec):
                self._finalize(rec, "expired", self._result(
                    task["task_id"], task["nonce"], task["sender"], "expired",
                    blocker="task_expired_before_result"))
                self.collector.archive(task["task_id"], "expired", {"discarded": "expired"})
                s["expired"] += 1
                continue
            try:
                r = self.collector.read(task)
            except ProtocolError as e:
                self.collector.archive(task["task_id"], "rejected", {"rejected": e.detail})
                self.audit.write("result_rejected", task_id=task["task_id"], detail=e.detail)
                s["result_rejected"] += 1
                self._fail_attempt(rec, "invalid_result:" + e.detail)
                continue
            if r is None:
                continue
            # Persist terminal result before removing outbox evidence.
            term = "completed" if r["status"] == "completed" else "failed"
            self._finalize(rec, term, r)
            self.collector.archive(task["task_id"], "processed", self.redactor.redact(r))
            s["collected"] += 1

    def _exp(self, rec):
        from .util import parse_iso
        return parse_iso(rec["expires_at"])

    def _fail_attempt(self, rec, code):
        rec = self.state.get(rec["task_id"])
        if rec["attempts"] >= rec["max_attempts"]:
            task = rec["task"]
            self._finalize(rec, "failed", self._result(
                task["task_id"], task["nonce"], task["sender"], "failed",
                blocker="max_attempts_exceeded:" + code[:80]))
        else:
            self.state.transition(rec["task_id"], "retry", last_error=code[:120])

    # ---- intake -------------------------------------------------------
    def _intake(self, s):
        try:
            candidates = self.reader.fetch()
        except GitHubError as e:
            self.audit.write("queue_read_failed", code=e.code)
            s["queue_read_failed"] += 1
            return
        if not candidates:
            self.audit.write("queue_empty")
            s["queue_empty"] += 1
            return
        for c in candidates:
            self._process_candidate(c, s)

    def _process_candidate(self, c, s):
        key = "issue:%d:%s" % (c.number, c.body_sha[:16])
        if self.state.has_rejection(key):
            s["skipped_known_rejection"] += 1
            return
        obj = None
        try:
            obj = parse_block(c.body)
            tid, nonce = obj.get("task_id"), obj.get("nonce")
            if isinstance(tid, str) and ID_RE.match(tid) and tid in self.state.data["tasks"]:
                rec = self.state.get(tid)
                if isinstance(nonce, str) and rec["nonce"] == nonce:
                    s["duplicate_ignored"] += 1
                    self.audit.write("duplicate_task_ignored", task_id=tid, issue=c.number)
                    return
                raise ProtocolError("task_id_conflict")
            task, needs_approval = validate_task(
                obj, author_login=c.author, cfg=self.cfg, now=self._now())
            owner = self.state.nonce_owner(task["nonce"])
            if owner and owner != task["task_id"]:
                raise ProtocolError("nonce_reuse")
        except ProtocolError as e:
            self._reject(key, c, e.code, obj)
            s["rejected"] += 1
            return
        thash = sha256_hex(json.dumps(task, sort_keys=True))
        rec = self.state.create(task, c.number, needs_approval, thash)
        self.audit.write("task_accepted", task_id=task["task_id"], issue=c.number,
                         task_type=task["task_type"], needs_approval=needs_approval,
                         instructions_sha256=sha256_hex(task["instructions"]),
                         instructions_len=len(task["instructions"]))
        self.state.transition(task["task_id"], "awaiting_approval" if needs_approval else "ready")
        s["accepted"] += 1

    def _reject(self, key, c, code, obj):
        self.audit.write("task_rejected", code=code, issue=c.number, author_sha=sha256_hex(c.author)[:12])
        if code in SILENT_CODES:
            self.state.record_rejection(key, code, c.number)
            return
        tid = obj.get("task_id") if isinstance(obj, dict) else None
        nonce = obj.get("nonce") if isinstance(obj, dict) else None
        tid = tid if isinstance(tid, str) and ID_RE.match(tid) else "UNKNOWN-TASK"
        nonce = nonce if isinstance(nonce, str) and NONCE_RE.match(nonce) else "00000000"
        if c.author not in self.cfg.allowed_issue_authors:
            self.state.record_rejection(key, "author_not_allowed", c.number)
            return
        result = self._result(tid, nonce, self.cfg.allowed_senders[0], "rejected",
                              blocker=code)
        self.state.record_rejection(key, code, c.number, result=result, publish_pending=True)
        try:
            self.publisher.publish(c.number, result)
            self.state.clear_rejection_pending(key)
        except GitHubError as e:
            self.audit.write("publish_failed", key=key[:40], code=e.code)

    # ---- dispatch -----------------------------------------------------
    def _dispatch_ready(self, s):
        for rec in self.state.by_status("awaiting_approval", "ready", "retry"):
            tid, task = rec["task_id"], rec["task"]
            if self._now() >= self._exp(rec):
                self._finalize(rec, "expired", self._result(
                    tid, task["nonce"], task["sender"], "expired", blocker="task_expired"))
                s["expired"] += 1
                continue
            if rec["status"] == "awaiting_approval":
                if not self.approvals.is_approved(tid, rec["nonce"]):
                    s["awaiting_approval"] += 1
                    continue
                self.state.transition(tid, "ready")
                self.audit.write("approval_found", task_id=tid)
                rec = self.state.get(tid)
            if rec["attempts"] >= rec["max_attempts"]:
                self._finalize(rec, "failed", self._result(
                    tid, task["nonce"], task["sender"], "failed",
                    blocker="max_attempts_exceeded"))
                s["max_attempts_stop"] += 1
                continue
            try:
                decision = self.router.decide(task["task_type"], task["model_preference"])
            except ProtocolError as e:
                self._finalize(rec, "failed", self._result(
                    tid, task["nonce"], task["sender"], "failed", blocker=e.code))
                continue
            # Persist the attempt BEFORE calling agentapi (crash-safe accounting).
            self.state.transition(tid, "dispatching", attempts=rec["attempts"] + 1,
                                  model_logical=decision.logical_model)
            self.audit.write("dispatch_attempt", task_id=tid, attempt=rec["attempts"] + 1,
                             logical_model=decision.logical_model,
                             mapping_verified=decision.verified, reason=decision.reason)
            res = self.adapter.dispatch(task, decision)
            s["dispatched"] += 1
            if res.ok:
                self.state.transition(tid, "running", conversation_id=res.conversation_id,
                                      last_error=None)
                self.publisher.mark_running(rec["issue_number"])
            else:
                self.audit.write("dispatch_failed", task_id=tid, error=res.error)
                self._fail_attempt(self.state.get(tid), res.error or "dispatch_failed")
