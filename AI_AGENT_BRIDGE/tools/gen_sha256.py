"""Generate or verify SHA256SUMS.txt (excludes runtime dirs, caches and itself)."""
import hashlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKIP_DIRS = {"__pycache__", "state", "logs", "inbox", "outbox", ".git"}
SKIP_FILES = {"SHA256SUMS.txt"}


def files():
    for p in sorted(ROOT.rglob("*")):
        rel = p.relative_to(ROOT)
        if p.is_file() and not (set(rel.parts[:-1]) & SKIP_DIRS) and p.name not in SKIP_FILES \
                and not p.name.endswith((".pyc", ".tmp", ".bak")):
            yield rel


def digest(p):
    return hashlib.sha256((ROOT / p).read_bytes()).hexdigest()


def main():
    out = ROOT / "SHA256SUMS.txt"
    if "--verify" in sys.argv:
        bad = 0
        listed = {}
        for line in out.read_text("utf-8").splitlines():
            h, _, name = line.partition("  ")
            listed[name] = h
        for name, h in listed.items():
            f = ROOT / name
            if not f.exists() or digest(name) != h:
                print("MISMATCH", name); bad += 1
        for rel in files():
            if rel.as_posix() not in listed:
                print("UNLISTED", rel.as_posix()); bad += 1
        print("VERIFY OK (%d files)" % len(listed) if not bad else "VERIFY FAILED")
        return 1 if bad else 0
    lines = ["%s  %s" % (digest(r), r.as_posix()) for r in files()]
    out.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    print("wrote %d entries" % len(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
