"""Standalone non-operational result transport. No runtime or worker imports."""
import argparse
from contextlib import closing
import datetime as dt
import getpass
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import sqlite3
import ssl
import sys
import warnings
from dataclasses import dataclass

REPO = "ngoduyhung2003/ai-agent-bridge-proposals"
REPO_ID = 1507366094
AUTHOR_ID = 151661549
TASK = "AB84D-R053-MANIFEST-INTEGRITY-R01"
MANIFEST = "962bad0970d849060c568c8fd4a375877345b308a643e758e901d9de3f4ae745"
TITLE = "[NON-OPERATIONAL RESULT] " + TASK
ROOT = "/repos/" + REPO
MAX_BYTES = 2 * 1024 * 1024

class Stop(Exception):
    pass

def need(ok, code):
    if not ok:
        raise Stop(code)

def canonical(obj):
    return json.dumps(obj, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False)

def hash_body(body):
    return hashlib.sha256(body.encode("utf-8")).hexdigest()

def strict_json(raw):
    def pairs(items):
        out = {}
        for k, v in items:
            need(k not in out, "DUPLICATE_JSON_KEY")
            out[k] = v
        return out
    try:
        return json.loads(raw, object_pairs_hook=pairs,
                          parse_constant=lambda _: (_ for _ in ()).throw(Stop("INVALID_JSON_CONSTANT")))
    except (ValueError, UnicodeError):
        raise Stop("INVALID_JSON") from None

def issue_contract():
    return canonical(dict(schema=1, task_id=TASK, purpose="NON_OPERATIONAL_RESULT_TRANSPORT",
                          executable=False, live_authorized=False, dispatch_authorized=False))

def result_body(report):
    expected = dict(task_id=TASK, status="PASS", manifest_sha256=MANIFEST,
                    total_entries=262, verified_entries=262, missing_files=[],
                    hash_mismatches=[], duplicate_entries=[], unsafe_paths=[],
                    unexpected_files=[], manifest_unchanged=True, exit_code=0)
    need(type(report) is dict and canonical(report) == canonical(expected), "REPORT_CONTRACT_MISMATCH")
    return canonical(dict(schema=1, task_id=TASK, status="completed",
                          origin="ANTIGRAVITY_LOCAL_REPORT", verification="REPORTED_NOT_INDEPENDENTLY_VERIFIED",
                          executable=False, live_authorized=False, dispatch_authorized=False,
                          result=report, result_sha256=hash_body(canonical(report))))

@dataclass(frozen=True)
class Target:
    number: int
    issue_id: int
    def __post_init__(self):
        need(type(self.number) is int and self.number > 5 and type(self.issue_id) is int and self.issue_id > 0,
             "DEDICATED_FRESH_ISSUE_REQUIRED")
    @property
    def path(self):
        return ROOT + "/issues/" + str(self.number)
    @property
    def comments(self):
        return self.path + "/comments"

def validate_time(value):
    need(isinstance(value, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", value), "INVALID_TIMESTAMP")
    try:
        dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise Stop("INVALID_TIMESTAMP") from None

def check_comment(c, target, body):
    need(type(c) is dict and type(c.get("id")) is int and c["id"] > 0, "COMMENT_ID_INVALID")
    ident = c["id"]
    need(c.get("html_url") == f"https://github.com/{REPO}/issues/{target.number}#issuecomment-{ident}"
         and c.get("issue_url") == "https://api.github.com" + target.path, "COMMENT_BINDING_MISMATCH")
    need(type(c.get("user")) is dict and c["user"].get("id") == AUTHOR_ID, "COMMENT_AUTHOR_MISMATCH")
    need(c.get("body") == body, "COMMENT_CONTENT_CONFLICT")
    validate_time(c.get("updated_at"))
    return dict(comment_id=ident, updated_at=c["updated_at"], body_sha256=hash_body(body))

class Ledger:
    """One trusted local host/state directory; reservation is never automatically cleared."""
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self.connect()) as db:
            db.execute("CREATE TABLE IF NOT EXISTS attempts (task TEXT PRIMARY KEY, issue_id INTEGER NOT NULL, body_hash TEXT NOT NULL, state TEXT NOT NULL, comment_id INTEGER)")
    def connect(self):
        db = sqlite3.connect(self.path, timeout=5, isolation_level=None)
        db.execute("PRAGMA synchronous=FULL")
        return db
    def reserve(self, target, body):
        with closing(self.connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                db.execute("INSERT INTO attempts VALUES (?, ?, ?, 'POST_RESERVED', NULL)", (TASK, target.issue_id, hash_body(body)))
                db.commit()
            except sqlite3.IntegrityError:
                db.rollback()
                raise Stop("ATTEMPT_ALREADY_RESERVED_NO_RETRY") from None
    def finish(self, target, body, comment):
        with closing(self.connect()) as db:
            cur = db.execute("UPDATE attempts SET state='READBACK_VERIFIED', comment_id=? WHERE task=? AND issue_id=? AND body_hash=? AND state='POST_RESERVED'",
                             (comment["comment_id"], TASK, target.issue_id, hash_body(body)))
            need(cur.rowcount == 1, "LEDGER_FINISH_MISMATCH")

class GitHubHTTPS:
    """Only invoked by explicitly gated foreground CLI. No redirect/retry."""
    def __init__(self, token, target):
        need(bool(re.fullmatch(r"github_pat_[A-Za-z0-9_]+", token)), "FINE_GRAINED_PAT_REQUIRED")
        self.token, self.target = token, target
    def request(self, method, path, payload=None):
        allowed = {("GET", ROOT), ("GET", self.target.path),
                   ("GET", self.target.comments + "?per_page=100&page=1"),
                   ("POST", self.target.comments)}
        need((method, path) in allowed, "REQUEST_SCOPE_FORBIDDEN")
        headers = {"Authorization": "Bearer " + self.token, "Accept": "application/vnd.github+json",
                   "Accept-Encoding": "identity", "X-GitHub-Api-Version": "2022-11-28",
                   "User-Agent": "AB84D-Standalone-Result-Publisher-R01"}
        if payload is not None:
            headers["Content-Type"] = "application/json"
        conn = http.client.HTTPSConnection("api.github.com", timeout=20, context=ssl.create_default_context())
        try:
            conn.request(method, path, body=payload, headers=headers)
            res = conn.getresponse()
            need(not res.getheader("Link"), "PAGINATION_FORBIDDEN")
            need((res.getheader("Content-Encoding") or "identity").lower() == "identity", "CONTENT_ENCODING_FORBIDDEN")
            need(res.status == (201 if method == "POST" else 200), "HTTP_STATUS_REJECTED")
            raw = res.read(MAX_BYTES + 1)
            need(len(raw) <= MAX_BYTES, "RESPONSE_TOO_LARGE")
            return strict_json(raw.decode("utf-8"))
        finally:
            conn.close()

class Publisher:
    def __init__(self, transport, ledger):
        self.transport, self.ledger = transport, ledger
        self.gets = self.posts = 0
    def call(self, method, path, payload=None):
        if method == "GET":
            self.gets += 1
            need(self.gets <= 4, "GET_BUDGET_EXCEEDED")
        else:
            self.posts += 1
            need(self.posts == 1 and method == "POST", "POST_BUDGET_EXCEEDED")
        return self.transport.request(method, path, payload)
    def publish(self, target, report, *, authorized=False):
        need(authorized is True, "PUBLICATION_NOT_AUTHORIZED")
        body = result_body(report)
        repo = self.call("GET", ROOT)
        need(type(repo) is dict and repo.get("id") == REPO_ID and repo.get("full_name") == REPO
             and repo.get("private") is True, "REPO_IDENTITY_MISMATCH")
        issue = self.call("GET", target.path)
        need(type(issue) is dict and issue.get("id") == target.issue_id and issue.get("number") == target.number
             and issue.get("repository_url") == "https://api.github.com" + ROOT
             and issue.get("state") == "open" and "pull_request" not in issue
             and issue.get("title") == TITLE and issue.get("body") == issue_contract()
             and issue.get("locked") is False and type(issue.get("user")) is dict
             and issue["user"].get("id") == AUTHOR_ID, "ISSUE_CONTRACT_MISMATCH")
        path = target.comments + "?per_page=100&page=1"
        comments = self.call("GET", path)
        need(type(comments) is list and type(issue.get("comments")) is int and issue["comments"] == len(comments)
             and len(comments) <= 1, "COMMENT_INVENTORY_MISMATCH")
        if comments:
            found = check_comment(comments[0], target, body)
            return dict(status="DUPLICATE_CONTENT_MATCH", **found)
        self.ledger.reserve(target, body)
        try:
            posted = check_comment(self.call("POST", target.comments, canonical({"body": body}).encode("utf-8")), target, body)
            rows = self.call("GET", path)
            need(type(rows) is list and len(rows) == 1, "READBACK_COUNT_MISMATCH")
            found = check_comment(rows[0], target, body)
            need(found == posted, "READBACK_MISMATCH")
            self.ledger.finish(target, body, found)
        except Exception:
            raise Stop("POST_OR_READBACK_UNCERTAIN_NO_RETRY") from None
        return dict(status="PUBLISHED_READBACK_VERIFIED", **found)

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("report", type=Path)
    parser.add_argument("--issue-number", type=int)
    parser.add_argument("--issue-id", type=int)
    parser.add_argument("--confirm-result-publication", action="store_true")
    args = parser.parse_args()
    publisher = None
    try:
        report = strict_json(args.report.read_bytes().decode("utf-8"))
        body = result_body(report)
        if not args.confirm_result_publication:
            print(canonical(dict(status="OFFLINE_RENDER_VERIFIED", body_sha256=hash_body(body), github_gets=0, github_posts=0)))
            return 0
        need(os.name == "nt", "WINDOWS_FOREGROUND_REQUIRED")
        need(sys.stdin.isatty() and sys.stdout.isatty(), "FOREGROUND_TERMINAL_REQUIRED")
        target = Target(args.issue_number, args.issue_id)
        # Separate explicit confirmation; never infer authorization from historical report.
        need(input(f"Type PUBLISH {TASK} ISSUE {target.number}: ") == f"PUBLISH {TASK} ISSUE {target.number}",
             "OWNER_CONFIRMATION_MISMATCH")
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            token = getpass.getpass("Fine-grained proposals-only Issues write PAT (hidden): ")
        try:
            local = os.environ.get("LOCALAPPDATA")
            need(bool(local), "LOCAL_STATE_ROOT_MISSING")
            ledger = Ledger(Path(local) / "AB84D" / "standalone-result-publisher-r01" / "attempts.db")
            publisher = Publisher(GitHubHTTPS(token, target), ledger)
            result = publisher.publish(target, report, authorized=True)
        finally:
            del token
        print(canonical(dict(**result, github_gets=publisher.gets, github_posts=publisher.posts)))
        return 0
    except (Exception, KeyboardInterrupt) as exc:
        print(canonical(dict(status="STOPPED_NO_RETRY", reason=str(exc) if isinstance(exc, Stop) else type(exc).__name__,
                             github_gets=publisher.gets if publisher else 0, github_posts=publisher.posts if publisher else 0)))
        return 2

if __name__ == "__main__":
    raise SystemExit(main())
