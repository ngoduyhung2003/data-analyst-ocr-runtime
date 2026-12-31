"""Config loading. Config files may hold NO secrets, only env var *names*."""
import json
import re
from pathlib import Path

from .redact import looks_like_secret

ROOT = Path(__file__).resolve().parent.parent
SCOPE_VOCAB = ("echo", "read:bridge_inbox", "write:bridge_outbox", "read:bridge_workspace")
_SECRET_KEY = re.compile(r"(?i)(token|secret|passw|api_?key|cookie|csrf|authorization|private_?key)")
_ENV_NAME = re.compile(r"^[A-Z][A-Z0-9_]{2,63}$")
_REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
_PATH_KEYS = ("state_dir", "inbox_dir", "outbox_dir", "audit_log", "approvals_file")


class ConfigError(Exception):
    pass


def _scan_for_secrets(node, trail=""):
    if isinstance(node, dict):
        for k, v in node.items():
            if _SECRET_KEY.search(str(k)) and not str(k).endswith("_env_var"):
                if v not in (None, "", False):
                    raise ConfigError("secret-like key with a value in config: " + trail + str(k))
            _scan_for_secrets(v, trail + str(k) + ".")
    elif isinstance(node, list):
        for i, v in enumerate(node):
            _scan_for_secrets(v, trail + str(i) + ".")
    elif isinstance(node, str) and looks_like_secret(node):
        raise ConfigError("secret-like string value in config at " + trail)


class Config:
    def __init__(self, d, base_dir, project_root=ROOT):
        try:
            _scan_for_secrets(d)
            self.mode = d["mode"]
            if self.mode not in ("offline", "live"):
                raise ConfigError("mode must be offline|live")
            self.project_id = d["project_id"]
            self.receiver_id = d["receiver_id"]
            self.allowed_senders = tuple(d["allowed_senders"])
            self.allowed_issue_authors = tuple(d["allowed_issue_authors"])
            self.bridge_login = d.get("bridge_github_login")
            self.repo_allowed = d["repository"]["allowed"]
            if self.repo_allowed is not None and not _REPO_RE.match(self.repo_allowed):
                raise ConfigError("repository.allowed must be owner/name or null")
            self.api_base = d["repository"]["api_base"]
            if self.api_base != "https://api.github.com":
                raise ConfigError("api_base must be https://api.github.com")
            self.token_env_var = d["auth"]["token_env_var"]
            if not _ENV_NAME.match(self.token_env_var) or looks_like_secret(self.token_env_var):
                raise ConfigError("auth.token_env_var must be an ENV VAR NAME")
            self.labels = dict(d["labels"])
            self.limits = dict(d["limits"])
            self.task_types = {}
            for name, spec in d["task_types"].items():
                scope = tuple(spec["max_scope"])
                if not set(scope) <= set(SCOPE_VOCAB):
                    raise ConfigError("unknown scope in task_types." + name)
                self.task_types[name] = {
                    "max_scope": scope,
                    "requires_approval": bool(spec["requires_approval"]),
                }
            self.agentapi = dict(d["agentapi"])
            self.base_dir = Path(base_dir).resolve()
            self.paths = {}
            for k in _PATH_KEYS:
                p = (self.base_dir / d["paths"][k]).resolve()
                if not p.is_relative_to(self.base_dir):
                    raise ConfigError("path escapes workspace: " + k)
                self.paths[k] = p
            rp = Path(d["routing_policy"])
            self.routing_policy_path = rp if rp.is_absolute() else (Path(project_root) / rp)
        except KeyError as e:
            raise ConfigError("missing config key: " + str(e))

    @classmethod
    def load(cls, path, base_dir=None, project_root=ROOT):
        path = Path(path)
        with open(path, "r", encoding="utf-8") as fh:
            d = json.load(fh)
        return cls(d, base_dir or path.resolve().parent.parent, project_root)


def live_gate(cfg, environ):
    """Return list of unmet gates. Empty list == live mode permitted."""
    unmet = []
    if cfg.mode != "live":
        unmet.append("config.mode is not 'live'")
    if environ.get("BRIDGE_ALLOW_LIVE") != "1":
        unmet.append("env BRIDGE_ALLOW_LIVE != 1")
    if not cfg.repo_allowed:
        unmet.append("repository.allowed not set by Owner")
    if not environ.get(cfg.token_env_var):
        unmet.append("token env var not present (Owner must configure)")
    if not cfg.agentapi.get("enabled"):
        unmet.append("agentapi.enabled is false")
    if not cfg.allowed_issue_authors:
        unmet.append("allowed_issue_authors empty")
    if not isinstance(cfg.bridge_login, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}", cfg.bridge_login):
        unmet.append("bridge_github_login missing or invalid")
    return unmet
