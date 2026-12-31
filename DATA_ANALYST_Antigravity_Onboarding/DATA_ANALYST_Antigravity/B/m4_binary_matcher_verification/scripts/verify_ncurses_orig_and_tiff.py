import gzip
import hashlib
import io
import json
import pathlib
import tarfile
import urllib.request

scratch = pathlib.Path(r"C:\Users\Asus-FPT\.gemini\antigravity\brain\4fa9c3f1-49c1-4443-ba0e-dcfefa9f7f8f\scratch")
work = scratch / "m4_work"
UA = {"User-Agent": "DataAnalyst-M4-Verifier/1.0"}

# 1. Fetch official ncurses_6.5+20250216.orig.tar.gz from deb.debian.org verified against Sources.xz
src_matches = json.loads((work / "debian_source_matches.json").read_text("utf-8"))
nc_meta = src_matches["ncurses"]
orig_entry = [
    ln.split() for ln in nc_meta["Checksums-Sha256"].splitlines() if ln.strip().endswith(".orig.tar.gz")
][0]
exp_sha, exp_sz, orig_fname = orig_entry[0], int(orig_entry[1]), orig_entry[2]
orig_path = work / "debian_sources" / orig_fname
if not orig_path.exists():
    req = urllib.request.Request(f"https://deb.debian.org/debian/{nc_meta['Directory']}/{orig_fname}", headers=UA)
    with urllib.request.urlopen(req, timeout=60) as r:
        orig_path.write_bytes(r.read())
raw = orig_path.read_bytes()
assert hashlib.sha256(raw).hexdigest() == exp_sha and len(raw) == exp_sz
print(f"Verified {orig_fname}: sha256={exp_sha}")

with tarfile.open(fileobj=io.BytesIO(gzip.decompress(raw)), mode="r:") as tf:
    for m in tf.getmembers():
        if m.name.endswith(("progs/Makefile.in", "progs/infocmp.c", "ncurses/modules")):
            txt = tf.extractfile(m).read().decode("utf-8", errors="replace")
            print(f"=== {m.name} ===")
            if m.name.endswith("progs/Makefile.in"):
                for ln in txt.splitlines():
                    if any(k in ln for k in ("DEPS_INFOCMP", "infocmp$x", "infocmp.o")):
                        print(" ", ln.strip())
            elif m.name.endswith("progs/infocmp.c"):
                for i, ln in enumerate(txt.splitlines(), 1):
                    if "analyze_string" in ln:
                        print(f"  L{i}: {ln.strip()}")
            elif m.name.endswith("ncurses/modules"):
                tic_lines = [ln.strip() for ln in txt.splitlines() if "libtic" in ln or "infocmp" in ln or "\ttic\t" in ln]
                print("  modules tic/infocmp:", tic_lines[:15])

# 2. Check libtiff b04e935cb libtiff/* hunks
req2 = urllib.request.Request(
    "https://gitlab.com/api/v4/projects/libtiff%2Flibtiff/repository/commits/b04e935cb6242f22cc8b63c99a372cf3ea825e4e/diff?per_page=100",
    headers=UA,
)
with urllib.request.urlopen(req2, timeout=30) as r2:
    diffs = json.loads(r2.read().decode("utf-8"))
print("\n=== LIBTIFF b04e935cb libtiff/* HUNKS ===")
for d in diffs:
    if d["new_path"].startswith("libtiff/"):
        print(f"  {d['new_path']}: (+{d['diff'].count(chr(10)+'+')}/-{d['diff'].count(chr(10)+'-')}) first_hunk={d['diff'].splitlines()[0] if d['diff'] else ''}")
