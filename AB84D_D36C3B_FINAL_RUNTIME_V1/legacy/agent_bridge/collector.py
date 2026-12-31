"""Result collector: validates result files the agent writes to the local outbox."""
import json
from pathlib import Path

from .protocol import (AGENT_RESULT_STATUSES, MAX_RESULT_BYTES, ProtocolError,
                       load_json_strict, validate_result_schema)


class ResultCollector:
    def __init__(self, outbox_dir, project_id, bridge_id):
        self.outbox = Path(outbox_dir)
        self.project_id = project_id
        self.bridge_id = bridge_id

    def path_for(self, task_id):
        return self.outbox / (task_id + ".result.json")

    def read(self, task):
        """None if absent. Raises ProtocolError if present but untrustworthy."""
        p = self.path_for(task["task_id"])
        if not p.exists() and not p.is_symlink():
            return None
        if p.is_symlink() or not p.is_file():
            raise ProtocolError("result_invalid", "not_regular_file")
        if p.stat().st_size > MAX_RESULT_BYTES:
            raise ProtocolError("result_invalid", "too_large")
        try:
            obj = load_json_strict(p.read_text(encoding="utf-8"))
            r = validate_result_schema(obj)
        except ProtocolError as e:
            raise ProtocolError("result_invalid", e.code)
        except (OSError, UnicodeDecodeError):
            raise ProtocolError("result_invalid", "unreadable")
        if r["task_id"] != task["task_id"] or r["nonce"] != task["nonce"]:
            raise ProtocolError("result_invalid", "task_or_nonce_mismatch")
        if r["project_id"] != self.project_id:
            raise ProtocolError("result_invalid", "project_mismatch")
        if r["sender"] != self.bridge_id or r["receiver"] != task["sender"]:
            raise ProtocolError("result_invalid", "party_mismatch")
        if r["status"] not in AGENT_RESULT_STATUSES:
            raise ProtocolError("result_invalid", "status_not_agent_settable")
        self._semantics(task, r)
        return r

    @staticmethod
    def _semantics(task, r):
        if task["task_type"] == "echo_ping" and r["status"] == "completed":
            body = r["result"]
            if not isinstance(body, dict) or body.get("echo_nonce") != task["nonce"]:
                raise ProtocolError("result_invalid", "echo_nonce_mismatch")

    def archive(self, task_id, suffix, sanitized):
        """Move the agent's file out of the way, keeping only a REDACTED copy."""
        p = self.path_for(task_id)
        if p.exists() or p.is_symlink():
            target = p.with_name(p.name + "." + suffix)
            if target.exists():
                target.unlink()
            p.unlink()
            target.write_text(json.dumps(sanitized, sort_keys=True, indent=2), encoding="utf-8")
