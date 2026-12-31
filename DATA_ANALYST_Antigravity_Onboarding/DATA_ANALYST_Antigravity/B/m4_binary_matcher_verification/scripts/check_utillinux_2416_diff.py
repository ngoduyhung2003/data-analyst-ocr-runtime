import json
import pathlib
import urllib.request

work = pathlib.Path(r"C:\Users\Asus-FPT\.gemini\antigravity\brain\4fa9c3f1-49c1-4443-ba0e-dcfefa9f7f8f\scratch\m4_work")
UA = {"User-Agent": "DataAnalyst-M4-Verifier/1.0"}


def fetch_json(url: str):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode("utf-8", errors="replace"))


def fetch_text(url: str):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read().decode("utf-8", errors="replace")


cmp_data = fetch_json("https://api.github.com/repos/util-linux/util-linux/compare/v2.41.5...v2.41.6")
print("=== UTIL-LINUX v2.41.5...v2.41.6 COMMITS ===")
for c in cmp_data.get("commits", []):
    sha = c["sha"]
    msg = c["commit"]["message"].splitlines()[0]
    detail = fetch_json(f"https://api.github.com/repos/util-linux/util-linux/commits/{sha}")
    files = [f["filename"] for f in detail.get("files", [])]
    print(f"  {sha[:12]}  {msg}")
    print(f"    files={files}")

(work / "utillinux_v2415_to_v2416.json").write_text(json.dumps(cmp_data, indent=2), encoding="utf-8")

# Also check disk-utils/Makemodule.am for fsck and sys-utils/Makemodule.am for mountpoint
for mf in ["disk-utils/Makemodule.am", "Makefile.am"]:
    txt = fetch_text(f"https://raw.githubusercontent.com/util-linux/util-linux/v2.41.5/{mf}")
    (work / mf.replace("/", "_")).write_text(txt, encoding="utf-8")
    lines = [ln.strip() for ln in txt.splitlines() if "fsck" in ln or "libmount" in ln]
    print(f"=== {mf} ===", lines[:12])
