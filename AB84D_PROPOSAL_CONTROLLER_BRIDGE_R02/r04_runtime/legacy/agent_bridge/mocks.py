"""Offline mocks/fixtures: fake GitHub transport, fake agentapi runner, mock agent.

Used by tests and by the AB1-PING-001 offline scenario. Nothing here touches the
network or spawns processes.
"""
import datetime as dt
import json
import re
import tempfile
import urllib.parse
from pathlib import Path

from .agentapi_adapter import AgentapiAdapter, RunOutput
from .approval import ApprovalStore
from .audit import AuditLog
from .bridge import Bridge
from .config import Config, ROOT
from .github_client import EnvTokenProvider, GitHubClient
from .redact import Redactor
from .routing import RoutingPolicy
from .state import StateStore
from .util import FixedClock, to_iso

REPO = "owner/bridge-private"
SUPERVISOR_LOGIN = "owner-supervisor"
BRIDGE_LOGIN = "bridge-bot"
FAKE_TOKEN = "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8"  # fake, test-only
T0 = dt.datetime(2026, 11, 29, 10, 0, 0, tzinfo=dt.timezone.utc)


def make_task(now=T0, **over):
    t = {
        "protocol_version": "1.0", "project_id": "ai-agent-bridge",
        "task_id": "AB1-PING-001", "sender": "chatgpt-master-supervisor",
        "receiver": "antigravity-orchestrator", "nonce": "N7f3kQ9xLm2PaZ84",
        "task_type": "echo_ping",
        "instructions": "Echo the nonce back in result.echo_nonce. Do nothing else.",
        "allowed_scope": ["echo", "write:bridge_outbox"], "model_preference": None,
        "expected_output": "JSON result whose echo_nonce equals the task nonce.",
        "approval_required": False, "max_attempts": 2,
        "expires_at": to_iso(now + dt.timedelta(hours=1)), "status": "queued",
        "checkpoint": {"step": 0, "note": "initial"},
    }
    t.update(over)
    return t


def task_body(task):
    return "Task from supervisor.\n\n```agent-bridge-task\n%s\n```\n" % json.dumps(task, indent=2)


class FakeGitHub:
    """Transport double implementing the few Issues/comments/labels routes used."""

    def __init__(self, repo=REPO):
        self.repo = repo
        self.issues = {}
        self.comments = {}
        self.requests = []
        self.next_comment_id = 1
        self.fail_comment_posts = 0
        self.error_body_echoes_token = False

    def add_issue(self, number, body, author=SUPERVISOR_LOGIN, labels=("bridge:queued",),
                  title="task", pull_request=False):
        self.issues[number] = {"number": number, "title": title, "body": body,
                               "user": {"login": author}, "state": "open",
                               "labels": [{"name": l} for l in labels],
                               **({"pull_request": {}} if pull_request else {})}
        self.comments.setdefault(number, [])

    def label_names(self, number):
        return sorted(l["name"] for l in self.issues[number]["labels"])

    def bridge_comments(self, number):
        return [c for c in self.comments[number] if "agent-bridge:result" in c["body"]]

    def request(self, method, url, headers, body):
        p = urllib.parse.urlsplit(url)
        assert p.scheme == "https" and p.hostname == "api.github.com", url
        self.requests.append((method, p.path, "Authorization" in headers))
        q = dict(urllib.parse.parse_qsl(p.query))
        base = "/repos/%s/" % self.repo
        if not p.path.startswith(base):
            return 404, {}, b'{"message":"Not Found"}'
        rest = p.path[len(base):].split("/")
        payload = json.loads(body) if body else None
        if rest == ["issues"] and method == "GET":
            want = [x for x in q.get("labels", "").split(",") if x]
            items = [i for i in self.issues.values() if i["state"] == "open"
                     and all(w in [l["name"] for l in i["labels"]] for w in want)]
            items.sort(key=lambda i: i["number"])
            per, page = int(q.get("per_page", 30)), int(q.get("page", 1))
            return 200, {}, json.dumps(items[(page - 1) * per: page * per]).encode()
        if len(rest) >= 2 and rest[0] == "issues":
            n = int(rest[1])
            if n not in self.issues:
                return 404, {}, b'{"message":"Not Found"}'
            if rest[2:] == ["comments"] and method == "GET":
                per, page = int(q.get("per_page", 30)), int(q.get("page", 1))
                return 200, {}, json.dumps(self.comments[n][(page - 1) * per: page * per]).encode()
            if rest[2:] == ["comments"] and method == "POST":
                if self.fail_comment_posts > 0:
                    self.fail_comment_posts -= 1
                    msg = {"message": "boom " + (headers["Authorization"] if self.error_body_echoes_token else "")}
                    return 502, {}, json.dumps(msg).encode()
                c = {"id": self.next_comment_id, "body": payload["body"],
                     "user": {"login": BRIDGE_LOGIN}}
                self.next_comment_id += 1
                self.comments[n].append(c)
                return 201, {}, json.dumps(c).encode()
            if rest[2:] == ["labels"] and method == "POST":
                have = {l["name"] for l in self.issues[n]["labels"]}
                for l in payload["labels"]:
                    if l not in have:
                        self.issues[n]["labels"].append({"name": l})
                return 200, {}, json.dumps(self.issues[n]["labels"]).encode()
            if len(rest) == 4 and rest[2] == "labels" and method == "DELETE":
                name = urllib.parse.unquote(rest[3])
                before = len(self.issues[n]["labels"])
                self.issues[n]["labels"] = [l for l in self.issues[n]["labels"] if l["name"] != name]
                if before == len(self.issues[n]["labels"]):
                    return 404, {}, b'{"message":"Label does not exist"}'
                return 200, {}, b"[]"
        return 404, {}, b'{"message":"Not Found"}'


class FakeRunner:
    """Replaces agentapi. Optionally invokes a mock agent that writes the outbox."""

    def __init__(self, agent=None, returncode=0):
        self.calls = []
        self.agent = agent
        self.returncode = returncode

    def run(self, argv, timeout):
        self.calls.append(list(argv))
        if self.returncode != 0:
            return RunOutput(self.returncode, "", "simulated failure")
        if self.agent:
            self.agent.on_dispatch(argv)
        return RunOutput(0, "Started conversation 11111111-2222-3333-4444-555555555555\n", "")


class MockAgent:
    """Behaviours: ok | wrong_nonce | never | blocked | echo_with_secret."""

    def __init__(self, workspace, behavior="ok"):
        self.ws = Path(workspace)
        self.behavior = behavior

    def on_dispatch(self, argv):
        m = re.search(r"task_id=(\S+) nonce=(\S+)", argv[-1])
        tid, nonce = m.group(1), m.group(2)
        staged = json.loads((self.ws / "inbox" / (tid + ".task.json")).read_text("utf-8"))
        assert staged["task"]["nonce"] == nonce
        if self.behavior == "never":
            return
        status, body, blocker = "completed", {"echo_nonce": nonce}, None
        if self.behavior == "wrong_nonce":
            body = {"echo_nonce": "WRONG0000"}
        if self.behavior == "blocked":
            status, body, blocker = "blocked", None, "needs_owner_decision"
        evidence = ["staged task file read", "echo performed"]
        if self.behavior == "echo_with_secret":
            evidence.append("debug Authorization: Bearer " + FAKE_TOKEN)
            body = {"echo_nonce": nonce, "note": "token=" + FAKE_TOKEN}
        res = {
            "protocol_version": "1.0", "project_id": staged["task"]["project_id"],
            "task_id": tid, "nonce": nonce, "sender": staged["task"]["receiver"],
            "receiver": staged["task"]["sender"], "status": status,
            "completed_at": "2026-11-29T10:05:00Z", "model_actual": None,
            "result": body, "evidence": evidence, "blocker": blocker,
        }
        out = self.ws / "outbox"
        out.mkdir(exist_ok=True)
        (out / (tid + ".result.json")).write_text(json.dumps(res), encoding="utf-8")


class Env:
    pass


def base_config_dict():
    with open(ROOT / "config" / "bridge.config.example.json", "r", encoding="utf-8") as fh:
        d = json.load(fh)
    d["allowed_issue_authors"] = [SUPERVISOR_LOGIN]
    d["bridge_github_login"] = BRIDGE_LOGIN
    d["repository"]["allowed"] = REPO
    return d


def make_env(workdir=None, agent_behavior="ok", cfg_mutator=None, runner_returncode=0):
    e = Env()
    e.dir = Path(workdir or tempfile.mkdtemp(prefix="agentbridge_"))
    d = base_config_dict()
    if cfg_mutator:
        cfg_mutator(d)
    e.cfg = Config(d, e.dir)
    e.clock = FixedClock(T0)
    e.redactor = Redactor()
    e.gh = FakeGitHub()
    tokens = EnvTokenProvider(e.cfg.token_env_var, environ={e.cfg.token_env_var: FAKE_TOKEN})
    e.client = GitHubClient(e.gh, tokens, e.cfg.repo_allowed, e.cfg.api_base, e.redactor)
    e.audit = AuditLog(e.cfg.paths["audit_log"], e.redactor, e.clock)
    e.agent = MockAgent(e.dir, agent_behavior)
    e.runner = FakeRunner(e.agent, runner_returncode)
    e.adapter = AgentapiAdapter(e.runner, None, e.cfg.paths["inbox_dir"], e.cfg.paths["outbox_dir"])
    e.router = RoutingPolicy.load(e.cfg.routing_policy_path)
    e.approvals = ApprovalStore(e.cfg.paths["approvals_file"], e.clock)
    e.rebuild()
    return e


def _rebuild(self):
    self.state = StateStore(self.cfg.paths["state_dir"], self.clock)
    self.bridge = Bridge(self.cfg, self.client, self.state, self.audit, self.adapter,
                         self.router, self.approvals, self.clock, self.redactor)


Env.rebuild = _rebuild
