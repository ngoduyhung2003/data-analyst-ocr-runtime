"""Small shared helpers: clocks, ISO timestamps, hashing, atomic file writes."""
import datetime as dt
import hashlib
import json
import os
import re
from pathlib import Path

UTC = dt.timezone.utc
_ISO_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")


class SystemClock:
    def now(self):
        return dt.datetime.now(UTC)


class FixedClock:
    """Deterministic clock for tests."""

    def __init__(self, start):
        self._t = start

    def now(self):
        return self._t

    def advance(self, **kwargs):
        self._t += dt.timedelta(**kwargs)


def to_iso(t):
    return t.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso(s):
    """Strict UTC ``YYYY-MM-DDTHH:MM:SSZ`` only."""
    if not isinstance(s, str) or not _ISO_RE.match(s):
        raise ValueError("timestamp must be YYYY-MM-DDTHH:MM:SSZ")
    return dt.datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)


def sha256_hex(data):
    if isinstance(data, str):
        data = data.encode("utf-8")
    return hashlib.sha256(data).hexdigest()


def atomic_write_text(path, text, keep_backup=False):
    """Write via temp file + fsync + os.replace (crash safe)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
        fh.flush()
        os.fsync(fh.fileno())
    if keep_backup and path.exists():
        bak = path.with_name(path.name + ".bak")
        bak.write_bytes(path.read_bytes())
    os.replace(tmp, path)


def dumps(obj):
    return json.dumps(obj, sort_keys=True, indent=2, ensure_ascii=True)
