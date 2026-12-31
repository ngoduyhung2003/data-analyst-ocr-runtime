"""Local State Store: atomic JSON, backup fallback, lock, dedupe, transitions."""
import json
import os
from contextlib import contextmanager
from pathlib import Path

from .util import atomic_write_text, dumps, to_iso

TERMINAL = {"completed", "failed", "rejected", "expired"}
TRANSITIONS = {
    "new": {"awaiting_approval", "ready", "rejected", "failed", "expired"},
    "awaiting_approval": {"ready", "rejected", "expired", "failed"},
    "ready": {"dispatching", "failed", "expired"},
    "dispatching": {"running", "retry", "failed", "expired"},
    "running": {"completed", "failed", "retry", "expired"},
    "retry": {"dispatching", "failed", "expired"},
}


class StateCorrupt(Exception):
    pass


class StateLocked(Exception):
    pass


class StateError(Exception):
    pass


class StateStore:
    def __init__(self, state_dir, clock):
        self.dir = Path(state_dir)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.file = self.dir / "tasks.json"
        self.clock = clock
        self.data = self._load()

    # ---- persistence -------------------------------------------------
    def _blank(self):
        return {"version": 1, "tasks": {}, "nonces": {}, "rejections": {}}

    def _read(self, p):
        with open(p, "r", encoding="utf-8") as fh:
            d = json.load(fh)
        if not isinstance(d, dict) or d.get("version") != 1:
            raise ValueError("bad state shape")
        for k in ("tasks", "nonces", "rejections"):
            if not isinstance(d.get(k), dict):
                raise ValueError("bad state shape")
        return d

    def _load(self):
        bak = self.file.with_name(self.file.name + ".bak")
        if not self.file.exists() and not bak.exists():
            return self._blank()
        for p in (self.file, bak):
            if p.exists():
                try:
                    return self._read(p)
                except (ValueError, OSError):
                    continue
        raise StateCorrupt("state and backup unreadable; refusing to start (fail closed)")

    def _save(self):
        atomic_write_text(self.file, dumps(self.data), keep_backup=True)

    def _now(self):
        return to_iso(self.clock.now())

    # ---- lock --------------------------------------------------------
    @contextmanager
    def lock(self, stale_seconds=300):
        # stale_seconds retained for source compatibility; never steal a live lock.
        # Dedicated persistent file avoids unlink/recreate races. The OS releases
        # the lock on process exit, including a crash.
        lp = self.dir / ".run.lock"
        with open(lp, "a+b") as fh:
            if os.name == "nt":
                import msvcrt
                if fh.seek(0, os.SEEK_END) == 0:
                    fh.write(b"0")
                    fh.flush()
                fh.seek(0)
                try:
                    msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
                except OSError as e:
                    raise StateLocked("another bridge run holds the lock") from e
            else:
                import fcntl
                try:
                    fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError as e:
                    raise StateLocked("another bridge run holds the lock") from e
            try:
                self.data = self._load()
                yield
            finally:
                if os.name == "nt":
                    fh.seek(0)
                    msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    fcntl.flock(fh.fileno(), fcntl.LOCK_UN)

    # ---- tasks -------------------------------------------------------
    def get(self, task_id):
        return self.data["tasks"].get(task_id)

    def nonce_owner(self, nonce):
        return self.data["nonces"].get(nonce)

    def create(self, task, issue_number, requires_approval, task_hash):
        tid = task["task_id"]
        if tid in self.data["tasks"]:
            raise StateError("task exists")
        now = self._now()
        self.data["tasks"][tid] = {
            "task_id": tid, "nonce": task["nonce"], "project_id": task["project_id"],
            "issue_number": issue_number, "task_type": task["task_type"],
            "status": "new", "attempts": 0, "max_attempts": task["max_attempts"],
            "conversation_id": None, "model_logical": None,
            "requires_approval": requires_approval, "expires_at": task["expires_at"],
            "sender": task["sender"], "result": None, "result_status": None,
            "published": False, "last_error": None, "task_hash": task_hash,
            "task": task, "created_at": now, "updated_at": now,
        }
        self.data["nonces"][task["nonce"]] = tid
        self._save()
        return self.data["tasks"][tid]

    def transition(self, task_id, new, **updates):
        rec = self.data["tasks"][task_id]
        if new not in TRANSITIONS.get(rec["status"], set()):
            raise StateError("illegal transition %s -> %s" % (rec["status"], new))
        rec["status"] = new
        rec.update(updates)
        rec["updated_at"] = self._now()
        self._save()
        return rec

    def update(self, task_id, **fields):
        rec = self.data["tasks"][task_id]
        rec.update(fields)
        rec["updated_at"] = self._now()
        self._save()

    def mark_published(self, task_id, outcome):
        self.update(task_id, published=True, publish_outcome=outcome)

    def by_status(self, *statuses):
        return [r for r in self.data["tasks"].values() if r["status"] in statuses]

    def unpublished_terminal(self):
        return [r for r in self.data["tasks"].values()
                if r["status"] in TERMINAL and not r["published"] and r["result"]]

    # ---- rejections (non-task records, keyed by issue + body hash) -----
    def has_rejection(self, key):
        return key in self.data["rejections"]

    def record_rejection(self, key, code, issue_number, result=None, publish_pending=False):
        self.data["rejections"][key] = {
            "code": code, "issue_number": issue_number, "at": self._now(),
            "result": result, "publish_pending": publish_pending,
        }
        self._save()

    def pending_rejection_publishes(self):
        return [(k, v) for k, v in self.data["rejections"].items() if v.get("publish_pending")]

    def clear_rejection_pending(self, key):
        self.data["rejections"][key]["publish_pending"] = False
        self._save()
