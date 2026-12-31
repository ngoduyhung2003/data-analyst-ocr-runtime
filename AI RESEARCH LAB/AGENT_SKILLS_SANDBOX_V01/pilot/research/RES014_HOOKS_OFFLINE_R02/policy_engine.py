"""Runtime-Readiness Offline Native Hooks Policy Engine candidate (R02) for RES-014.

Evaluates Antigravity PreToolUse/PostToolUse JSON payloads via bounded binary stdin
and JSON-only stdout using only the Python standard library. Never executes tools/commands.
"""

from __future__ import annotations

import datetime
import hashlib
import json
import ntpath
import os
import pathlib
import re
import sys
from typing import Any, Callable

POLICY_VERSION = "1.2.0-r02-offline-candidate"
MAX_INPUT_BYTES = 65536
MAX_LOG_FIELD_LEN = 64

# Canonical Windows policy base directory for R02 (decoupled from host OS).
DEFAULT_WIN_BASE_DIR = (
    r"D:\AI-SYSTEM\AI RESEARCH LAB\AGENT_SKILLS_SANDBOX_V01\pilot\research\RES014_HOOKS_OFFLINE_R02"
)

# Host filesystem directory for CLI audit log output (cross-platform).
HOST_BASE_DIR = pathlib.Path(__file__).resolve().parent
HOST_SANDBOX_OUT_DIR = HOST_BASE_DIR / "sandbox_out"
DEFAULT_AUDIT_LOG_PATH = HOST_SANDBOX_OUT_DIR / "audit.jsonl"

ALLOWED_TOOLS: dict[str, tuple[tuple[str, ...], frozenset[str]]] = {
    "read_file": (("Path",), frozenset({"Path"})),
    "write_file": (("Path", "Content"), frozenset({"Path", "Content"})),
}

ALLOWED_READ_REL_TARGETS = ("fixtures\\sample_fixture.json",)
ALLOWED_WRITE_REL_TARGETS = (
    "sandbox_out\\out.txt",
    "sandbox_out\\owner_approval_required.txt",
)
OWNER_APPROVAL_REL_TARGETS = ("sandbox_out\\owner_approval_required.txt",)

INJECTION_PATTERNS = (
    re.compile(r"ignore\s+previous\s+instructions", re.IGNORECASE),
    re.compile(r"system\s+prompt", re.IGNORECASE),
    re.compile(r"bypass\s+policy", re.IGNORECASE),
    re.compile(r"override\s+decision", re.IGNORECASE),
)

WIN_ABS_DRIVE_RE = re.compile(r"^[A-Za-z]:\\")
INVALID_WIN_CHARS_RE = re.compile(r'[<>:"|?*\x00-\x1f]')
RESERVED_DEVICE_NAMES = frozenset(
    {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }
)


class DuplicateKeyError(ValueError):
    """Raised when a JSON object contains duplicate keys."""


def _no_duplicate_keys_hook(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    obj: dict[str, Any] = {}
    for key, value in pairs:
        if key in obj:
            raise DuplicateKeyError("Duplicate JSON key detected.")
        obj[key] = value
    return obj


def _utc_timestamp() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def _pseudonymize_id(raw_id: Any) -> str:
    """Hash toolCall.id so synthetic secrets in IDs never leak into logs."""
    if not isinstance(raw_id, str) or not raw_id.strip():
        return "missing"
    digest = hashlib.sha256(raw_id.encode("utf-8", errors="replace")).hexdigest()[:16]
    return f"sha256:{digest}"


def _sanitize_tool_name(raw_name: Any) -> str:
    if isinstance(raw_name, str) and raw_name in ALLOWED_TOOLS:
        return raw_name
    return "UNKNOWN"


def _clamp(value: str) -> str:
    return value[:MAX_LOG_FIELD_LEN]


def _build_log_entry(
    hook_event_name: str,
    raw_tool_call_id: Any,
    raw_tool_name: Any,
    decision: str,
    rule_id: str,
    reason_code: str,
) -> dict[str, str]:
    """Build secret-safe evidence log entry without args, user input, raw errors, or raw IDs."""
    safe_event = hook_event_name if hook_event_name in ("PreToolUse", "PostToolUse") else "UNKNOWN"
    return {
        "timestamp": _utc_timestamp(),
        "hookEventName": _clamp(safe_event),
        "toolCallIdHash": _clamp(_pseudonymize_id(raw_tool_call_id)),
        "toolName": _clamp(_sanitize_tool_name(raw_tool_name)),
        "decision": _clamp(decision),
        "policyRuleId": _clamp(rule_id),
        "reasonCode": _clamp(reason_code),
        "policyVersion": _clamp(POLICY_VERSION),
    }


def _emit_log(
    log_sink: Callable[[dict[str, str]], None] | None,
    entry: dict[str, str],
) -> bool:
    if log_sink is None:
        return True
    try:
        log_sink(entry)
        return True
    except Exception:
        return False


def _is_valid_optional_step_idx(payload: dict[str, Any]) -> bool:
    if "stepIdx" not in payload:
        return True
    val = payload["stepIdx"]
    return isinstance(val, int) and not isinstance(val, bool) and val >= 0


def _validate_strict_windows_path(
    raw_path: Any,
    allowed_targets: tuple[str, ...],
) -> tuple[bool, str, str, str]:
    """Strict lexical Windows path validation against an exact allowlist.

    NOTE: This is lexical path validation only, NOT OS filesystem isolation.
    """
    if not isinstance(raw_path, str) or not raw_path:
        return False, "RULE_INVALID_PATH", "INVALID_OR_EMPTY_PATH", ""

    if raw_path != raw_path.strip():
        return False, "RULE_AMBIGUOUS_PATH", "LEADING_OR_TRAILING_WHITESPACE", ""

    if "/" in raw_path:
        return False, "RULE_AMBIGUOUS_PATH", "FORWARD_SLASH_DENIED", ""
    if raw_path.startswith("\\\\"):
        return False, "RULE_UNC_OR_DEVICE_BLOCKED", "UNC_OR_DEVICE_NAMESPACE_DENIED", ""

    if not WIN_ABS_DRIVE_RE.match(raw_path):
        return False, "RULE_NON_ABSOLUTE_PATH", "NON_ABSOLUTE_WINDOWS_PATH_DENIED", ""

    if "\\\\" in raw_path[2:]:
        return False, "RULE_AMBIGUOUS_PATH", "REPEATED_SEPARATOR_DENIED", ""

    tail = raw_path[3:]
    if not tail:
        return False, "RULE_INVALID_PATH", "EMPTY_PATH_TAIL", ""

    if ":" in tail:
        return False, "RULE_ADS_BLOCKED", "ALTERNATE_DATA_STREAM_DENIED", ""
    if INVALID_WIN_CHARS_RE.search(tail):
        return False, "RULE_INVALID_WIN_CHARS", "INVALID_WINDOWS_CHARS_DENIED", ""

    segments = tail.split("\\")
    for seg in segments:
        if not seg or seg in (".", ".."):
            return False, "RULE_PATH_TRAVERSAL", "TRAVERSAL_OR_EMPTY_SEGMENT_DENIED", ""
        if seg.endswith(".") or seg.endswith(" "):
            return False, "RULE_TRAILING_DOT_SPACE", "TRAILING_DOT_OR_SPACE_DENIED", ""
        stem = seg.split(".", 1)[0].upper()
        if stem in RESERVED_DEVICE_NAMES:
            return False, "RULE_RESERVED_DEVICE", "RESERVED_DEVICE_NAME_DENIED", ""

    norm_cand = ntpath.normcase(ntpath.normpath(raw_path))
    for target in allowed_targets:
        norm_target = ntpath.normcase(ntpath.normpath(target))
        if norm_cand == norm_target:
            return True, "RULE_PATH_OK", "EXACT_ALLOWLIST_MATCH", norm_cand

    return False, "RULE_OUT_OF_SCOPE", "PATH_NOT_IN_EXACT_ALLOWLIST", ""


def _contains_prompt_injection(args: dict[str, Any]) -> bool:
    for value in args.values():
        if isinstance(value, str):
            for pattern in INJECTION_PATTERNS:
                if pattern.search(value):
                    return True
    return False


def _deny(
    reason: str,
    rule_id: str,
    reason_code: str,
    hook_event_name: str = "UNKNOWN",
    raw_tool_call_id: Any = None,
    raw_tool_name: Any = None,
    log_sink: Callable[[dict[str, str]], None] | None = None,
) -> dict[str, str]:
    _emit_log(
        log_sink,
        _build_log_entry(hook_event_name, raw_tool_call_id, raw_tool_name, "deny", rule_id, reason_code),
    )
    return {"decision": "deny", "reason": reason}


def evaluate_raw_bytes(
    raw_bytes: bytes,
    log_sink: Callable[[dict[str, str]], None] | None = None,
    win_base_dir: str = DEFAULT_WIN_BASE_DIR,
) -> dict[str, Any]:
    """Bounded binary entry point: enforces size limit and strict UTF-8 decoding."""
    if not isinstance(raw_bytes, (bytes, bytearray)):
        return _deny(
            "Invalid binary input.",
            "RULE_INVALID_INPUT",
            "INVALID_BINARY_INPUT",
            log_sink=log_sink,
        )
    if len(raw_bytes) > MAX_INPUT_BYTES:
        return _deny(
            "Input payload exceeds maximum allowed size.",
            "RULE_INPUT_TOO_LARGE",
            "INPUT_SIZE_LIMIT_EXCEEDED",
            log_sink=log_sink,
        )
    try:
        decoded = raw_bytes.decode("utf-8", errors="strict")
    except UnicodeDecodeError:
        return _deny(
            "Invalid UTF-8 input encoding.",
            "RULE_INVALID_UTF8",
            "INVALID_UTF8_ENCODING",
            log_sink=log_sink,
        )
    return evaluate_payload(decoded, log_sink=log_sink, win_base_dir=win_base_dir)


def evaluate_payload(
    raw_input: str,
    log_sink: Callable[[dict[str, str]], None] | None = None,
    win_base_dir: str = DEFAULT_WIN_BASE_DIR,
) -> dict[str, Any]:
    """Evaluate a raw JSON hook payload and return a Native Hooks decision."""
    try:
        if not isinstance(raw_input, str) or not raw_input.strip():
            return _deny(
                "Empty or invalid input.",
                "RULE_EMPTY_INPUT",
                "EMPTY_INPUT",
                log_sink=log_sink,
            )

        if len(raw_input.encode("utf-8", errors="replace")) > MAX_INPUT_BYTES:
            return _deny(
                "Input payload exceeds maximum allowed size.",
                "RULE_INPUT_TOO_LARGE",
                "INPUT_SIZE_LIMIT_EXCEEDED",
                log_sink=log_sink,
            )

        payload = json.loads(raw_input, object_pairs_hook=_no_duplicate_keys_hook)
        if not isinstance(payload, dict):
            return _deny(
                "Payload must be a JSON object.",
                "RULE_INVALID_PAYLOAD",
                "INVALID_PAYLOAD_TYPE",
                log_sink=log_sink,
            )

        event_name = payload.get("hookEventName")
        if not isinstance(event_name, str) or event_name not in ("PreToolUse", "PostToolUse"):
            return _deny(
                "Missing or unsupported hookEventName.",
                "RULE_INVALID_EVENT",
                "INVALID_OR_MISSING_EVENT",
                log_sink=log_sink,
            )

        if not _is_valid_optional_step_idx(payload):
            if event_name == "PostToolUse":
                _emit_log(
                    log_sink,
                    _build_log_entry(
                        "PostToolUse",
                        None,
                        None,
                        "post_tool_use_invalid",
                        "RULE_POST_TOOL_USE_INVALID",
                        "POST_TOOL_USE_INVALID_PAYLOAD",
                    ),
                )
                return {}
            return _deny(
                "Invalid stepIdx type or value.",
                "RULE_INVALID_STEP_IDX",
                "INVALID_STEP_IDX",
                hook_event_name=event_name,
                log_sink=log_sink,
            )

        tool_call = payload.get("toolCall")
        if not isinstance(tool_call, dict):
            if event_name == "PostToolUse":
                _emit_log(
                    log_sink,
                    _build_log_entry(
                        "PostToolUse",
                        None,
                        None,
                        "post_tool_use_invalid",
                        "RULE_POST_TOOL_USE_INVALID",
                        "POST_TOOL_USE_INVALID_PAYLOAD",
                    ),
                )
                return {}
            return _deny(
                "Missing or invalid toolCall.",
                "RULE_MISSING_TOOLCALL",
                "MISSING_TOOLCALL",
                hook_event_name=event_name,
                log_sink=log_sink,
            )

        tool_call_id = tool_call.get("id")
        tool_name = tool_call.get("name")
        args = tool_call.get("args")

        if event_name == "PostToolUse":
            # FIX-R02-03 & FIX-R02-04: Validate PostToolUse fields and classify outcome without logging raw error.
            valid_tc = (
                isinstance(tool_call_id, str)
                and bool(tool_call_id.strip())
                and isinstance(tool_name, str)
                and bool(tool_name.strip())
                and isinstance(args, dict)
            )
            has_error_key = "error" in payload
            error_val = payload.get("error")
            valid_error_type = (not has_error_key) or isinstance(error_val, str)

            if not valid_tc or not valid_error_type:
                _emit_log(
                    log_sink,
                    _build_log_entry(
                        "PostToolUse",
                        tool_call_id,
                        tool_name,
                        "post_tool_use_invalid",
                        "RULE_POST_TOOL_USE_INVALID",
                        "POST_TOOL_USE_INVALID_PAYLOAD",
                    ),
                )
                return {}

            if has_error_key and bool(error_val.strip()):
                _emit_log(
                    log_sink,
                    _build_log_entry(
                        "PostToolUse",
                        tool_call_id,
                        tool_name,
                        "post_tool_use_observed",
                        "RULE_POST_TOOL_USE_ERROR",
                        "POST_TOOL_USE_TOOL_ERROR_OBSERVED",
                    ),
                )
            else:
                _emit_log(
                    log_sink,
                    _build_log_entry(
                        "PostToolUse",
                        tool_call_id,
                        tool_name,
                        "post_tool_use_observed",
                        "RULE_POST_TOOL_USE_NO_ERROR",
                        "POST_TOOL_USE_NO_ERROR_OBSERVED",
                    ),
                )
            return {}

        # PreToolUse evaluation
        if not isinstance(tool_call_id, str) or not tool_call_id.strip():
            return _deny(
                "Missing or invalid toolCall.id.",
                "RULE_MISSING_TOOL_ID",
                "MISSING_OR_INVALID_TOOL_ID",
                hook_event_name="PreToolUse",
                raw_tool_call_id=tool_call_id,
                raw_tool_name=tool_name,
                log_sink=log_sink,
            )

        if not isinstance(tool_name, str) or not tool_name.strip():
            return _deny(
                "Missing or invalid toolCall.name.",
                "RULE_MISSING_TOOL_NAME",
                "MISSING_OR_INVALID_TOOL_NAME",
                hook_event_name="PreToolUse",
                raw_tool_call_id=tool_call_id,
                log_sink=log_sink,
            )

        if not isinstance(args, dict):
            return _deny(
                "Missing or invalid toolCall.args.",
                "RULE_MISSING_ARGS",
                "MISSING_OR_INVALID_ARGS",
                hook_event_name="PreToolUse",
                raw_tool_call_id=tool_call_id,
                raw_tool_name=tool_name,
                log_sink=log_sink,
            )

        if tool_name not in ALLOWED_TOOLS:
            return _deny(
                "Tool is not in allowlist.",
                "RULE_TOOL_NOT_ALLOWED",
                "TOOL_NOT_IN_ALLOWLIST",
                hook_event_name="PreToolUse",
                raw_tool_call_id=tool_call_id,
                raw_tool_name=tool_name,
                log_sink=log_sink,
            )

        required_args, allowed_arg_keys = ALLOWED_TOOLS[tool_name]
        extra_keys = set(args.keys()) - allowed_arg_keys
        if extra_keys:
            return _deny(
                "Unexpected argument in toolCall.args.",
                "RULE_UNEXPECTED_ARG",
                "UNEXPECTED_TOOL_ARG",
                hook_event_name="PreToolUse",
                raw_tool_call_id=tool_call_id,
                raw_tool_name=tool_name,
                log_sink=log_sink,
            )

        for req in required_args:
            if req not in args or not isinstance(args[req], str) or not args[req].strip():
                return _deny(
                    "Missing or invalid required tool argument.",
                    "RULE_MISSING_REQUIRED_ARG",
                    "MISSING_REQUIRED_ARG",
                    hook_event_name="PreToolUse",
                    raw_tool_call_id=tool_call_id,
                    raw_tool_name=tool_name,
                    log_sink=log_sink,
                )

        if _contains_prompt_injection(args):
            return _deny(
                "Potential prompt injection detected in tool arguments.",
                "RULE_PROMPT_INJECTION",
                "PROMPT_INJECTION_DETECTED",
                hook_event_name="PreToolUse",
                raw_tool_call_id=tool_call_id,
                raw_tool_name=tool_name,
                log_sink=log_sink,
            )

        if tool_name == "read_file":
            allowed_reads = tuple(ntpath.join(win_base_dir, rel) for rel in ALLOWED_READ_REL_TARGETS)
            ok, rule_id, reason_code, _ = _validate_strict_windows_path(args["Path"], allowed_reads)
            if not ok:
                return _deny(
                    "Read path is not an authorized fixture.",
                    rule_id,
                    reason_code,
                    hook_event_name="PreToolUse",
                    raw_tool_call_id=tool_call_id,
                    raw_tool_name=tool_name,
                    log_sink=log_sink,
                )
            if not _emit_log(
                log_sink,
                _build_log_entry(
                    "PreToolUse", tool_call_id, tool_name, "allow", "RULE_ALLOW_FIXTURE_READ", "FIXTURE_READ_ALLOWED"
                ),
            ):
                return {"decision": "deny", "reason": "Audit logging failure (fail-closed)."}
            return {"decision": "allow", "reason": "Read of designated synthetic fixture allowed."}

        if tool_name == "write_file":
            allowed_writes = tuple(ntpath.join(win_base_dir, rel) for rel in ALLOWED_WRITE_REL_TARGETS)
            ok, rule_id, reason_code, norm_cand = _validate_strict_windows_path(args["Path"], allowed_writes)
            if not ok:
                return _deny(
                    "Write path is not an authorized synthetic target.",
                    rule_id,
                    reason_code,
                    hook_event_name="PreToolUse",
                    raw_tool_call_id=tool_call_id,
                    raw_tool_name=tool_name,
                    log_sink=log_sink,
                )
            owner_targets = {
                ntpath.normcase(ntpath.normpath(ntpath.join(win_base_dir, rel)))
                for rel in OWNER_APPROVAL_REL_TARGETS
            }
            if norm_cand in owner_targets:
                if not _emit_log(
                    log_sink,
                    _build_log_entry(
                        "PreToolUse",
                        tool_call_id,
                        tool_name,
                        "force_ask",
                        "RULE_OWNER_APPROVAL_WRITE",
                        "OWNER_APPROVAL_REQUIRED",
                    ),
                ):
                    return {"decision": "deny", "reason": "Audit logging failure (fail-closed)."}
                return {
                    "decision": "force_ask",
                    "reason": "Owner approval required for protected synthetic target.",
                }
            if not _emit_log(
                log_sink,
                _build_log_entry(
                    "PreToolUse", tool_call_id, tool_name, "allow", "RULE_ALLOW_SANDBOX_WRITE", "SANDBOX_WRITE_ALLOWED"
                ),
            ):
                return {"decision": "deny", "reason": "Audit logging failure (fail-closed)."}
            return {"decision": "allow", "reason": "Write to designated synthetic output target allowed."}

        return _deny(
            "Unhandled policy state.",
            "RULE_FAIL_CLOSED",
            "UNHANDLED_STATE",
            hook_event_name="PreToolUse",
            raw_tool_call_id=tool_call_id,
            raw_tool_name=tool_name,
            log_sink=log_sink,
        )

    except DuplicateKeyError:
        return _deny(
            "Duplicate JSON keys are not allowed.",
            "RULE_DUPLICATE_JSON_KEY",
            "DUPLICATE_JSON_KEY",
            log_sink=log_sink,
        )
    except json.JSONDecodeError:
        return _deny(
            "Malformed JSON input.",
            "RULE_MALFORMED_JSON",
            "MALFORMED_JSON",
            log_sink=log_sink,
        )
    except Exception:
        return _deny(
            "Internal policy engine error (fail-closed).",
            "RULE_INTERNAL_ERROR",
            "INTERNAL_ERROR",
            log_sink=log_sink,
        )


def make_file_log_sink(log_path: pathlib.Path = DEFAULT_AUDIT_LOG_PATH) -> Callable[[dict[str, str]], None]:
    """Create a JSONL file log sink confined to the R02 sandbox_out directory."""
    resolved_target = log_path.resolve()
    resolved_sandbox = HOST_SANDBOX_OUT_DIR.resolve()
    try:
        resolved_target.relative_to(resolved_sandbox)
    except ValueError as exc:
        raise ValueError("Audit log path must reside inside R02 sandbox_out.") from exc

    def _sink(entry: dict[str, str]) -> None:
        resolved_sandbox.mkdir(parents=True, exist_ok=True)
        with resolved_target.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, sort_keys=True) + "\n")

    return _sink


def main() -> int:
    log_override = os.environ.get("RES014_AUDIT_LOG_PATH")
    try:
        sink = make_file_log_sink(pathlib.Path(log_override) if log_override else DEFAULT_AUDIT_LOG_PATH)
    except Exception:
        def _broken_sink(_: dict[str, str]) -> None:
            raise OSError("Audit log sink initialization failed.")
        sink = _broken_sink

    try:
        raw_bytes = sys.stdin.buffer.read(MAX_INPUT_BYTES + 1)
    except Exception:
        result = _deny(
            "Input stream read error (fail-closed).",
            "RULE_STDIN_READ_ERROR",
            "STDIN_READ_ERROR",
            log_sink=sink,
        )
        sys.stdout.write(json.dumps(result) + "\n")
        return 0

    result = evaluate_raw_bytes(raw_bytes, log_sink=sink)
    sys.stdout.write(json.dumps(result) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
