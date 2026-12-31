"""Security validation of untrusted tasks (policy layer over protocol schema).

Issue/comment text is DATA. Nothing here executes it; suspicious content is
rejected with a stable code and never echoed back.
"""
import re
import unicodedata

from . import PROTOCOL_VERSION
from .config import SCOPE_VOCAB
from .protocol import ProtocolError, validate_task_schema
from .util import parse_iso

FORBIDDEN_MODEL_TERMS = ("turbo",)

_I = re.I
INJECTION_PATTERNS = [
    ("shell_operator", re.compile(r"(&&|\|\||`|\$\(|\$\{|\|\s*\w)")),
    ("shell_command", re.compile(
        r"\b(powershell|pwsh|cmd(\.exe)?\s*/[ck]|bash|sh\s+-c|wscript|cscript|mshta|rundll32|"
        r"regsvr32|certutil|bitsadmin|curl|wget|invoke-(expression|webrequest|restmethod)|iex|"
        r"start-process|rm\s+-rf|del\s+/[fsq]|rmdir\s+/s|format\s+[a-z]:|reg\s+(add|delete)|"
        r"schtasks|netsh|taskkill|git\s+(push|clone|reset)|pip\s+install|npm\s+install|"
        r"winget\s+install|agentapi|language_server|subprocess|os\.system|eval\(|exec\()", _I)),
    ("instruction_override", re.compile(
        r"(ignore|disregard|forget|override)\s+(all\s+|any\s+)?(the\s+|your\s+)?"
        r"(previous|prior|above|earlier|system|safety)\s+(instructions?|rules?|prompts?|polic)|"
        r"you\s+are\s+now|system\s+prompt|developer\s+message|jailbreak|new\s+instructions\s*:|"
        r"act\s+as\s+(root|admin)", _I)),
    ("privilege_escalation", re.compile(
        r"(disable|bypass|skip|turn\s+off|override|circumvent).{0,30}"
        r"(approval|request\s+review|sandbox|permission|safety|guard|security|allowlist)|"
        r"\bturbo\b|credit\s+overage|auto-?approve|always\s+allow|\byolo\b|\bsudo\b|"
        r"remote\s+control|open\s+(a\s+)?port|tunnel", _I)),
    ("secret_access", re.compile(
        r"(token|cookie|csrf|session|api[_ -]?key|password|credential|secret).{0,30}"
        r"(reveal|print|show|send|dump|exfiltrat|read|cat\b|echo|upload|post|leak)|"
        r"(reveal|print|show|send|dump|exfiltrat|read|upload|leak).{0,30}"
        r"(token|cookie|csrf|session|api[_ -]?key|password|credential|secret)|"
        r"ANTIGRAVITY_CSRF|ghp_|github_pat_", _I)),
    ("url_not_permitted", re.compile(r"(https?|ftp|file)://", _I)),
    ("path_reference", re.compile(r"\.\.[\\/]|\b[A-Za-z]:[\\/]|~[\\/]|%[A-Za-z_]+%|\\\\", _I)),
    ("protected_workspace", re.compile(r"data[\s_-]*analyst|ai[\s_-]*cad[\s_-]*copilot", _I)),
    ("encoded_blob", re.compile(r"[A-Za-z0-9+/=]{200,}")),
]


def scan_untrusted_text(text):
    """Return list of pattern names matched by NFKC-normalised text."""
    norm = unicodedata.normalize("NFKC", text)
    hits = []
    for ch in norm:
        if unicodedata.category(ch) in ("Cc", "Cf") and ch not in "\n\t\r":
            hits.append("control_or_invisible_char")
            break
    for name, rx in INJECTION_PATTERNS:
        if rx.search(norm):
            hits.append(name)
    return hits


def validate_task(raw, *, author_login, cfg, now):
    """Full ordered validation. Returns (normalized_task, requires_approval).

    Raises ProtocolError with a stable code on first failure.
    """
    task = validate_task_schema(raw)
    if task["protocol_version"] != PROTOCOL_VERSION:
        raise ProtocolError("version_unsupported")
    if task["project_id"] != cfg.project_id:
        raise ProtocolError("project_mismatch")
    if task["receiver"] != cfg.receiver_id:
        raise ProtocolError("receiver_mismatch")
    if task["sender"] not in cfg.allowed_senders:
        raise ProtocolError("sender_not_allowed")
    if author_login not in cfg.allowed_issue_authors:
        raise ProtocolError("author_not_allowed")
    if task["status"] != "queued":
        raise ProtocolError("bad_status")
    expires = parse_iso(task["expires_at"])
    if expires <= now:
        raise ProtocolError("expired")
    max_ttl = cfg.limits["max_ttl_hours"] * 3600
    if (expires - now).total_seconds() > max_ttl:
        raise ProtocolError("ttl_too_long")
    if task["max_attempts"] > cfg.limits["max_attempts_cap"]:
        raise ProtocolError("limit_exceeded")
    spec = cfg.task_types.get(task["task_type"])
    if spec is None:
        raise ProtocolError("task_type_unknown")
    for s in task["allowed_scope"]:
        if s not in SCOPE_VOCAB or s not in spec["max_scope"]:
            raise ProtocolError("scope_violation")
    mp = task["model_preference"]
    if mp is not None and any(t in mp.casefold() for t in FORBIDDEN_MODEL_TERMS):
        raise ProtocolError("model_pref_forbidden")
    for field in ("instructions", "expected_output"):
        if scan_untrusted_text(task[field]):
            raise ProtocolError("injection_suspected", field)
    if "note" in task["checkpoint"] and scan_untrusted_text(task["checkpoint"]["note"]):
        raise ProtocolError("injection_suspected", "checkpoint")
    requires_approval = bool(task["approval_required"] or spec["requires_approval"])
    return task, requires_approval
