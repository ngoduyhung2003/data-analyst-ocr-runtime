"""Message Protocol v1.0: strict parsing and schema validation (no policy here)."""
import json
import re

from . import PROTOCOL_VERSION
from .util import parse_iso

TASK_BLOCK_TAG = "agent-bridge-task"
RESULT_BLOCK_TAG = "agent-bridge-result"
MAX_BLOCK_BYTES = 16 * 1024
MAX_RESULT_BYTES = 64 * 1024

ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{2,63}$")
NONCE_RE = re.compile(r"^[A-Za-z0-9]{8,64}$")
SCOPE_RE = re.compile(r"^(echo|(read|write):[a-z_]+)$")
MODEL_PREF_RE = re.compile(r"^[A-Za-z0-9 _.-]{1,64}$")

TASK_FIELDS = {
    "protocol_version": str,
    "project_id": str,
    "task_id": str,
    "sender": str,
    "receiver": str,
    "nonce": str,
    "task_type": str,
    "instructions": str,
    "allowed_scope": list,
    "model_preference": (str, type(None)),
    "expected_output": str,
    "approval_required": bool,
    "max_attempts": int,
    "expires_at": str,
    "status": str,
    "checkpoint": dict,
}

RESULT_FIELDS = {
    "protocol_version": str,
    "project_id": str,
    "task_id": str,
    "nonce": str,
    "sender": str,
    "receiver": str,
    "status": str,
    "completed_at": str,
    "model_actual": (str, type(None)),
    "result": (dict, str, type(None)),
    "evidence": list,
    "blocker": (str, type(None)),
}
RESULT_STATUSES = ("completed", "failed", "blocked", "rejected", "expired")
AGENT_RESULT_STATUSES = ("completed", "failed", "blocked")


class ProtocolError(Exception):
    """Carries a stable machine-readable ``code`` (never attacker text)."""

    def __init__(self, code, detail=""):
        super().__init__(code)
        self.code = code
        self.detail = detail


def _type_ok(value, expected):
    types = expected if isinstance(expected, tuple) else (expected,)
    for t in types:
        if t is int:
            if isinstance(value, int) and not isinstance(value, bool):
                return True
        elif t is bool:
            if isinstance(value, bool):
                return True
        elif isinstance(value, t):
            return True
    return False


def _no_dupes(pairs):
    out = {}
    for k, v in pairs:
        if k in out:
            raise ProtocolError("schema_invalid", "duplicate_key")
        out[k] = v
    return out


def _no_constants(name):
    raise ProtocolError("schema_invalid", "non_finite_number")


def load_json_strict(text):
    try:
        obj = json.loads(text, object_pairs_hook=_no_dupes, parse_constant=_no_constants)
    except ProtocolError:
        raise
    except ValueError:
        raise ProtocolError("schema_invalid", "bad_json")
    if not isinstance(obj, dict):
        raise ProtocolError("schema_invalid", "not_an_object")
    return obj


def parse_block(text, tag=TASK_BLOCK_TAG):
    """Extract exactly one fenced ```<tag>``` JSON block from untrusted text."""
    if not isinstance(text, str):
        raise ProtocolError("schema_invalid", "body_not_text")
    if len(text.encode("utf-8", "replace")) > 256 * 1024:
        raise ProtocolError("schema_invalid", "body_too_large")
    blocks = re.findall(r"```" + re.escape(tag) + r"[ \t]*\r?\n(.*?)\r?\n```", text, re.DOTALL)
    if len(blocks) != 1:
        raise ProtocolError("schema_invalid", "expected_exactly_one_block")
    if len(blocks[0].encode("utf-8", "replace")) > MAX_BLOCK_BYTES:
        raise ProtocolError("schema_invalid", "block_too_large")
    return load_json_strict(blocks[0])


def _check_fields(obj, spec):
    missing = set(spec) - set(obj)
    extra = set(obj) - set(spec)
    if missing:
        raise ProtocolError("schema_invalid", "missing_fields")
    if extra:
        raise ProtocolError("schema_invalid", "unknown_fields")
    for k, t in spec.items():
        if not _type_ok(obj[k], t):
            raise ProtocolError("schema_invalid", "bad_type:" + k)


def validate_task_schema(obj):
    """Structure/type/format check only. Returns a normalized copy."""
    if not isinstance(obj, dict):
        raise ProtocolError("schema_invalid", "not_an_object")
    _check_fields(obj, TASK_FIELDS)
    t = dict(obj)
    for k in ("project_id", "task_id", "sender", "receiver"):
        if not ID_RE.match(t[k]):
            raise ProtocolError("schema_invalid", "bad_format:" + k)
    if not NONCE_RE.match(t["nonce"]):
        raise ProtocolError("schema_invalid", "bad_format:nonce")
    if not re.match(r"^[a-z_]{2,32}$", t["task_type"]):
        raise ProtocolError("schema_invalid", "bad_format:task_type")
    if not (1 <= len(t["instructions"]) <= 4000):
        raise ProtocolError("schema_invalid", "instructions_length")
    if not (1 <= len(t["expected_output"]) <= 2000):
        raise ProtocolError("schema_invalid", "expected_output_length")
    scope = t["allowed_scope"]
    if not (1 <= len(scope) <= 16) or len(set(map(str, scope))) != len(scope):
        raise ProtocolError("schema_invalid", "scope_shape")
    for s in scope:
        if not isinstance(s, str) or not SCOPE_RE.match(s):
            raise ProtocolError("scope_violation", "scope_token_unknown")
    mp = t["model_preference"]
    if mp is not None and not MODEL_PREF_RE.match(mp):
        raise ProtocolError("schema_invalid", "bad_format:model_preference")
    if not (1 <= t["max_attempts"] <= 10):
        raise ProtocolError("schema_invalid", "max_attempts_range")
    try:
        parse_iso(t["expires_at"])
    except ValueError:
        raise ProtocolError("schema_invalid", "bad_format:expires_at")
    cp = t["checkpoint"]
    if set(cp) - {"step", "note"}:
        raise ProtocolError("schema_invalid", "checkpoint_keys")
    if "step" in cp and (not _type_ok(cp["step"], int) or not 0 <= cp["step"] <= 1000):
        raise ProtocolError("schema_invalid", "checkpoint_step")
    if "note" in cp and (not isinstance(cp["note"], str) or len(cp["note"]) > 500):
        raise ProtocolError("schema_invalid", "checkpoint_note")
    return t


def validate_result_schema(obj):
    if not isinstance(obj, dict):
        raise ProtocolError("schema_invalid", "not_an_object")
    _check_fields(obj, RESULT_FIELDS)
    r = dict(obj)
    if r["protocol_version"] != PROTOCOL_VERSION:
        raise ProtocolError("version_unsupported")
    for k in ("project_id", "task_id", "sender", "receiver"):
        if not ID_RE.match(r[k]):
            raise ProtocolError("schema_invalid", "bad_format:" + k)
    if not NONCE_RE.match(r["nonce"]):
        raise ProtocolError("schema_invalid", "bad_format:nonce")
    if r["status"] not in RESULT_STATUSES:
        raise ProtocolError("schema_invalid", "bad_result_status")
    try:
        parse_iso(r["completed_at"])
    except ValueError:
        raise ProtocolError("schema_invalid", "bad_format:completed_at")
    if r["model_actual"] is not None and not MODEL_PREF_RE.match(r["model_actual"]):
        raise ProtocolError("schema_invalid", "bad_format:model_actual")
    ev = r["evidence"]
    if len(ev) > 20 or not all(isinstance(e, str) and len(e) <= 500 for e in ev):
        raise ProtocolError("schema_invalid", "evidence_shape")
    if r["blocker"] is not None and len(r["blocker"]) > 500:
        raise ProtocolError("schema_invalid", "blocker_length")
    if len(json.dumps(r["result"])) > 20000:
        raise ProtocolError("schema_invalid", "result_too_large")
    return r


def build_result(*, project_id, sender, receiver, task_id, nonce, status, completed_at,
                 model_actual=None, result=None, evidence=None, blocker=None):
    r = {
        "protocol_version": PROTOCOL_VERSION,
        "project_id": project_id,
        "task_id": task_id,
        "nonce": nonce,
        "sender": sender,
        "receiver": receiver,
        "status": status,
        "completed_at": completed_at,
        "model_actual": model_actual,
        "result": result,
        "evidence": list(evidence or []),
        "blocker": blocker,
    }
    return validate_result_schema(r)
