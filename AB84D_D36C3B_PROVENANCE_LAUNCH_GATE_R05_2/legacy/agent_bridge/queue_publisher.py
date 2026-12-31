"""Task Queue Reader + Result Publisher."""
import re
from dataclasses import dataclass

from .protocol import RESULT_BLOCK_TAG, validate_result_schema
from .util import dumps, sha256_hex

_MARKER_RE = re.compile(r"<!-- agent-bridge:result task_id=(\S+) nonce=(\S+) -->")


@dataclass(frozen=True)
class Candidate:
    number: int
    author: str
    title: str
    body: str
    body_sha: str


class QueueReader:
    def __init__(self, github, queue_label, limit):
        self.github = github
        self.queue_label = queue_label
        self.limit = limit

    def fetch(self):
        out = []
        for it in self.github.list_issues(self.queue_label, self.limit):
            if not isinstance(it, dict) or "pull_request" in it:
                continue
            number = it.get("number")
            if not isinstance(number, int) or isinstance(number, bool):
                continue
            body = it.get("body")
            body = body if isinstance(body, str) else ""
            author = (it.get("user") or {}).get("login")
            author = author if isinstance(author, str) else ""
            title = it.get("title") if isinstance(it.get("title"), str) else ""
            out.append(Candidate(number, author, title[:200], body, sha256_hex(body)))
        return out


class ResultPublisher:
    def __init__(self, github, redactor, labels, bridge_login=None):
        self.github = github
        self.redactor = redactor
        self.labels = labels
        self.bridge_login = bridge_login

    @staticmethod
    def marker(task_id, nonce):
        return "<!-- agent-bridge:result task_id=%s nonce=%s -->" % (task_id, nonce)

    def render(self, result):
        r = self.redactor.redact(validate_result_schema(result))
        body = "**Agent Bridge result** - `%s` for `%s`\n%s\n```%s\n%s\n```\n" % (
            r["status"], r["task_id"], self.marker(r["task_id"], r["nonce"]),
            RESULT_BLOCK_TAG, dumps(r))
        return body

    def _already_posted(self, issue_number, task_id, nonce):
        for c in self.github.list_comments(issue_number):
            if not isinstance(c, dict) or not isinstance(c.get("body"), str):
                continue
            if self.bridge_login and (c.get("user") or {}).get("login") != self.bridge_login:
                continue
            for m in _MARKER_RE.finditer(c["body"]):
                if m.group(1) == task_id and m.group(2) == nonce:
                    return True
        return False

    def publish(self, issue_number, result):
        """Idempotent: posts at most one result comment per (task_id, nonce)."""
        body = self.render(result)
        if self._already_posted(issue_number, result["task_id"], result["nonce"]):
            outcome = "already_published"
        else:
            self.github.create_comment(issue_number, body)
            outcome = "published"
        self._set_labels(issue_number, result["status"])
        return outcome

    def _set_labels(self, issue_number, status):
        target = self.labels["awaiting_supervisor"] if status == "completed" else self.labels["failed"]
        try:
            self.github.add_labels(issue_number, [target])
            for old in (self.labels["queued"], self.labels["running"]):
                self.github.remove_label(issue_number, old)
        except Exception:
            pass  # label drift is non-fatal; comment is the source of truth

    def mark_running(self, issue_number):
        try:
            self.github.add_labels(issue_number, [self.labels["running"]])
            self.github.remove_label(issue_number, self.labels["queued"])
        except Exception:
            pass
