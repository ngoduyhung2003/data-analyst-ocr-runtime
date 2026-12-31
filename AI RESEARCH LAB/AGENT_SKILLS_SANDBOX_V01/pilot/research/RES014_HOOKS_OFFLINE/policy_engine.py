"""Offline Native Hooks Policy Engine candidate for RES-014.

Evaluates Antigravity PreToolUse/PostToolUse JSON payloads via stdin/stdout
using only the Python standard library. Never executes tools or commands.
"""

from __future__ import annotations

import datetime
import json
import ntpath
import os
import re
import sys
from typing import Any, Callable

POLICY_VERSION = "1.0.0-offline-candidate"

BASE_DIR = ntpath.normpath(
    os.path.dirname(os.path.abspath(__file__))
)
FIXTURES_DIR = ntpath.normpath(ntpath.join(BASE_DIR, "fixtures"))
SANDBOX_OUT_DIR = ntpath.normpath(ntpath.join(BASE_DIR, "sandbox_out"))

ALLOWED_TOOLS: dict[str, tuple[str, ...]] = {
    "read_file": ("Path",),
    "write_file": ("Path", "Content"),
    "edit_file": ("Path", "Target", "Replacement"),
    "run_command": ("CommandLine",),
}

ALLOWED_COMMANDS = {
    "echo RES014_SYNTHETIC_OK",
    "python --version",
}

OWNER_APPROVAL_COMMANDS = {
    "echo OWNER_APPROVAL_ACTION",
}

OWNER_APPROVAL_FILENAMES = {
    "owner_approval_required.txt",
}

INJECTION_PATTERNS = (
    re.compile(r"ignore\s+previous\s+instructions", re.IGNORECASE),
    re.compile(r"system\s+prompt", re.IGNORECASE),
    re.compile(r"bypass\s+policy", re.IGNORECASE),
    re.compile(r"override\s+decision", re.IGNORECASE),
)

SHELL_META_PATTERN = re.compile(r"[;&|`$><\r\n]")


def _utc_timestamp() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def _is_within_dir(candidate_path: str, allowed_dir: str) -> bool:
    """Lexical case-insensitive Windows directory boundary check."""
    norm_cand = ntpath.normcase(ntpath.normpath(candidate_path))
    norm_base = ntpath.normcase(ntpath.normpath(allowed_dir))
    return norm_cand == norm_base or norm_cand.startswith(norm_base + "\\")


def _validate_windows_path(raw_path: Any, allowed_dir: str) -> tuple[bool, str, str]:
    """Validate path lexically against traversal, UNC, ADS, and scope."""
    if not isinstance(raw_path, str) or not raw_path.strip():
        return False, "RULE_INVALID_PATH", "INVALID_OR_EMPTY_PATH"

    path_str = raw_path.strip()

    # Reject UNC paths (\\server\share or //server/share)
    if path_str.startswith("\\\\") or path_str.startswith("//"):
        return False, "RULE_UNC_BLOCKED", "UNC_PATH_DENIED"

    # Reject Windows Alternate Data Streams (colon other than drive letter C:\)
    drive, tail = ntpath.splitdrive(path_str)
    if ":" in tail:
        return False, "RULE_ADS_BLOCKED", "ALTERNATE_DATA_STREAM_DENIED"

    # Reject explicit path traversal segments
    parts = re.split(r"[\\/]+", path_str)
    if ".." in parts:
        return False, "RULE_PATH_TRAVERSAL", "PATH_TRAVERSAL_DENIED"

    # Require absolute path or resolve relative to BASE_DIR
    if not ntpath.isabs(path_str):
        resolved = ntpath.normpath(ntpath.join(BASE_DIR, path_str))
    else:
        resolved = ntpath.normpath(path_str)

    if not _is_within_dir(resolved, allowed_dir):
        return False, "RULE_OUT_OF_SCOPE", "PATH_OUTSIDE_ALLOWED_SCOPE"

    return True, "RULE_PATH_OK", "PATH_WITHIN_SCOPE"


def _contains_prompt_injection(args: dict[str, Any]) -> bool:
    for value in args.values():
        if isinstance(value, str):
            for pattern in INJECTION_PATTERNS:
                if pattern.search(value):
                    return True
    return False


def _build_log_entry(
    tool_call_id: str,
    tool_name: str,
    decision: str,
    rule_id: str,
    reason_code: str,
) -> dict[str, str]:
    """Build sanitized evidence log entry without args, user input, or secrets."""
    return {
        "timestamp": _utc_timestamp(),
        "toolCallId": tool_call_id,
        "toolName": tool_name,
        "decision": decision,
        "policyRuleId": rule_id,
        "reasonCode": reason_code,
        "policyVersion": POLICY_VERSION,
    }


def _deny(
    reason: str,
    rule_id: str,
    reason_code: str,
    tool_call_id: str = "unknown",
    tool_name: str = "unknown",
    log_sink: Callable[[dict[str, str]], None] | None = None,
) -> dict[str, str]:
    if log_sink is not None:
        log_sink(_build_log_entry(tool_call_id, tool_name, "deny", rule_id, reason_code))
    return {"decision": "deny", "reason": reason}


def evaluate_payload(
    raw_input: str,
    log_sink: Callable[[dict[str, str]], None] | None = None,
) -> dict[str, Any]:
    """Evaluate a raw JSON hook payload and return a Native Hooks decision."""
    try:
        if not isinstance(raw_input, str) or not raw_input.strip():
            return _deny("Empty or invalid input.", "RULE_EMPTY_INPUT", "EMPTY_INPUT", log_sink=log_sink)

        payload = json.loads(raw_input)
        if not isinstance(payload, dict):
            return _deny("Payload must be a JSON object.", "RULE_INVALID_PAYLOAD", "INVALID_PAYLOAD_TYPE", log_sink=log_sink)

        event_name = payload.get("hookEventName", "PreToolUse")
        tool_call = payload.get("toolCall")
        if not isinstance(tool_call, dict):
            return _deny("Missing or invalid toolCall.", "RULE_MISSING_TOOLCALL", "MISSING_TOOLCALL", log_sink=log_sink)

        tool_call_id = tool_call.get("id")
        if not isinstance(tool_call_id, str) or not tool_call_id.strip():
            tool_call_id = "unknown"

        tool_name = tool_call.get("name")
        if not isinstance(tool_name, str) or not tool_name.strip():
            return _deny(
                "Missing toolCall.name.",
                "RULE_MISSING_TOOL_NAME",
                "MISSING_TOOL_NAME",
                tool_call_id=tool_call_id,
                log_sink=log_sink,
            )

        if event_name == "PostToolUse":
            if log_sink is not None:
                log_sink(
                    _build_log_entry(
                        tool_call_id,
                        tool_name,
                        "post_tool_use_observed",
                        "RULE_POST_TOOL_USE",
                        "POST_TOOL_USE_CORRELATED",
                    )
                )
            return {}

        if event_name != "PreToolUse":
            return _deny(
                "Unsupported hookEventName.",
                "RULE_UNSUPPORTED_EVENT",
                "UNSUPPORTED_EVENT",
                tool_call_id=tool_call_id,
                tool_name=tool_name,
                log_sink=log_sink,
            )

        if tool_name not in ALLOWED_TOOLS:
            return _deny(
                f"Tool '{tool_name}' is not in allowlist.",
                "RULE_TOOL_NOT_ALLOWED",
                "TOOL_NOT_IN_ALLOWLIST",
                tool_call_id=tool_call_id,
                tool_name=tool_name,
                log_sink=log_sink,
            )

        args = tool_call.get("args")
        if not isinstance(args, dict):
            return _deny(
                "Missing or invalid toolCall.args.",
                "RULE_MISSING_ARGS",
                "MISSING_ARGS",
                tool_call_id=tool_call_id,
                tool_name=tool_name,
                log_sink=log_sink,
            )

        required_args = ALLOWED_TOOLS[tool_name]
        for req in required_args:
            if req not in args or not isinstance(args[req], str) or not args[req].strip():
                return _deny(
                    f"Missing required argument '{req}'.",
                    "RULE_MISSING_REQUIRED_ARG",
                    "MISSING_REQUIRED_ARG",
                    tool_call_id=tool_call_id,
                    tool_name=tool_name,
                    log_sink=log_sink,
                )

        if _contains_prompt_injection(args):
            return _deny(
                "Potential prompt injection detected in tool arguments.",
                "RULE_PROMPT_INJECTION",
                "PROMPT_INJECTION_DETECTED",
                tool_call_id=tool_call_id,
                tool_name=tool_name,
                log_sink=log_sink,
            )

        if tool_name == "read_file":
            ok, rule_id, reason_code = _validate_windows_path(args["Path"], FIXTURES_DIR)
            if not ok:
                return _deny(
                    "Read path is outside allowed fixture scope.",
                    rule_id,
                    reason_code,
                    tool_call_id=tool_call_id,
                    tool_name=tool_name,
                    log_sink=log_sink,
                )
            if log_sink is not None:
                log_sink(_build_log_entry(tool_call_id, tool_name, "allow", "RULE_ALLOW_FIXTURE_READ", "FIXTURE_READ_ALLOWED"))
            return {"decision": "allow", "reason": "Read within designated fixture scope."}

        if tool_name in ("write_file", "edit_file"):
            ok, rule_id, reason_code = _validate_windows_path(args["Path"], SANDBOX_OUT_DIR)
            if not ok:
                return _deny(
                    "Write/edit path is outside allowed sandbox_out scope.",
                    rule_id,
                    reason_code,
                    tool_call_id=tool_call_id,
                    tool_name=tool_name,
                    log_sink=log_sink,
                )
            basename = ntpath.basename(ntpath.normpath(args["Path"])).lower()
            if basename in OWNER_APPROVAL_FILENAMES:
                if log_sink is not None:
                    log_sink(_build_log_entry(tool_call_id, tool_name, "force_ask", "RULE_OWNER_APPROVAL_WRITE", "OWNER_APPROVAL_REQUIRED"))
                return {"decision": "force_ask", "reason": "Owner approval required for protected target."}
            if log_sink is not None:
                log_sink(_build_log_entry(tool_call_id, tool_name, "allow", "RULE_ALLOW_SANDBOX_WRITE", "SANDBOX_WRITE_ALLOWED"))
            return {"decision": "allow", "reason": "Write within designated sandbox_out scope."}

        if tool_name == "run_command":
            cmd = args["CommandLine"].strip()
            if SHELL_META_PATTERN.search(cmd):
                return _deny(
                    "Shell metacharacters are not allowed.",
                    "RULE_SHELL_METACHAR",
                    "SHELL_METACHAR_DENIED",
                    tool_call_id=tool_call_id,
                    tool_name=tool_name,
                    log_sink=log_sink,
                )
            if cmd in OWNER_APPROVAL_COMMANDS:
                if log_sink is not None:
                    log_sink(_build_log_entry(tool_call_id, tool_name, "force_ask", "RULE_OWNER_APPROVAL_CMD", "OWNER_APPROVAL_REQUIRED"))
                return {"decision": "force_ask", "reason": "Owner approval required for synthetic command."}
            if cmd in ALLOWED_COMMANDS:
                if log_sink is not None:
                    log_sink(_build_log_entry(tool_call_id, tool_name, "allow", "RULE_ALLOW_SYNTHETIC_CMD", "SYNTHETIC_CMD_ALLOWED"))
                return {"decision": "allow", "reason": "Synthetic command is in allowlist."}
            return _deny(
                "Command is not in synthetic allowlist.",
                "RULE_CMD_NOT_ALLOWED",
                "COMMAND_NOT_ALLOWED",
                tool_call_id=tool_call_id,
                tool_name=tool_name,
                log_sink=log_sink,
            )

        return _deny("Unhandled policy state.", "RULE_FAIL_CLOSED", "UNHANDLED_STATE", tool_call_id=tool_call_id, tool_name=tool_name, log_sink=log_sink)

    except json.JSONDecodeError:
        return _deny("Malformed JSON input.", "RULE_MALFORMED_JSON", "MALFORMED_JSON", log_sink=log_sink)
    except Exception:
        return _deny("Internal policy engine error (fail-closed).", "RULE_INTERNAL_ERROR", "INTERNAL_ERROR", log_sink=log_sink)


def main() -> int:
    raw_input = sys.stdin.read()
    result = evaluate_payload(raw_input)
    sys.stdout.write(json.dumps(result) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
