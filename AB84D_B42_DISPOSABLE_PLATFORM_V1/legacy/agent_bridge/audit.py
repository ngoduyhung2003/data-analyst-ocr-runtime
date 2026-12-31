"""Append-only, redacted, hash-chained JSONL audit log.

Never logs instruction text, only hashes and lengths (callers' responsibility,
and every value is additionally passed through the Redactor).
"""
import json
from pathlib import Path

from .util import sha256_hex, to_iso

GENESIS = "0" * 64
MAX_FIELD = 500


class AuditLog:
    def __init__(self, path, redactor, clock):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.redactor = redactor
        self.clock = clock
        self._prev = self._last_hash()

    def _last_hash(self):
        if not self.path.exists():
            return GENESIS
        last = None
        with open(self.path, "r", encoding="utf-8") as fh:
            for line in fh:
                if line.strip():
                    last = line.rstrip("\n")
        return sha256_hex(last) if last else GENESIS

    def refresh(self):
        """Refresh chain tip under the Bridge state lock before each poll."""
        self._prev = self._last_hash()

    @staticmethod
    def _trim(v):
        if isinstance(v, str):
            return v[:MAX_FIELD]
        if isinstance(v, dict):
            return {str(k): AuditLog._trim(x) for k, x in v.items()}
        if isinstance(v, (list, tuple)):
            return [AuditLog._trim(x) for x in v][:50]
        return v

    def write(self, event, **fields):
        record = {
            "ts": to_iso(self.clock.now()),
            "event": event,
            "fields": self.redactor.redact(self._trim(fields)),
            "prev": self._prev,
        }
        line = json.dumps(record, sort_keys=True, ensure_ascii=True)
        with open(self.path, "a", encoding="utf-8", newline="\n") as fh:
            fh.write(line + "\n")
            fh.flush()
        self._prev = sha256_hex(line)

    def read_all(self):
        if not self.path.exists():
            return []
        with open(self.path, "r", encoding="utf-8") as fh:
            return [json.loads(l) for l in fh if l.strip()]

    def verify_chain(self):
        """Return (ok, index_of_first_bad_line_or_None)."""
        prev = GENESIS
        if not self.path.exists():
            return True, None
        with open(self.path, "r", encoding="utf-8") as fh:
            for i, line in enumerate(fh):
                line = line.rstrip("\n")
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except ValueError:
                    return False, i
                if rec.get("prev") != prev:
                    return False, i
                prev = sha256_hex(line)
        return True, None
