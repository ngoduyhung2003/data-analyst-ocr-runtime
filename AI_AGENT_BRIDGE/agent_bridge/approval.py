"""Approval Gate. Approvals are created ONLY locally by the Owner (CLI), never by
message content, and are bound to sha256(nonce) so a re-issued task needs a
fresh approval."""
import json
from pathlib import Path

from .util import atomic_write_text, dumps, sha256_hex, to_iso


class ApprovalStore:
    def __init__(self, path, clock):
        self.path = Path(path)
        self.clock = clock

    def _read(self):
        if not self.path.exists():
            return {"approvals": []}
        with open(self.path, "r", encoding="utf-8") as fh:
            d = json.load(fh)
        if not isinstance(d.get("approvals"), list):
            raise ValueError("bad approvals file")
        return d

    def is_approved(self, task_id, nonce):
        try:
            d = self._read()
        except (ValueError, OSError):
            return False  # fail closed
        h = sha256_hex(nonce)
        return any(a.get("task_id") == task_id and a.get("nonce_sha256") == h
                   for a in d["approvals"])

    def approve(self, task_id, nonce, approved_by):
        d = self._read()
        d["approvals"].append({
            "task_id": task_id, "nonce_sha256": sha256_hex(nonce),
            "approved_by": approved_by, "approved_at": to_iso(self.clock.now()),
        })
        atomic_write_text(self.path, dumps(d))

    def revoke(self, task_id):
        d = self._read()
        d["approvals"] = [a for a in d["approvals"] if a.get("task_id") != task_id]
        atomic_write_text(self.path, dumps(d))
