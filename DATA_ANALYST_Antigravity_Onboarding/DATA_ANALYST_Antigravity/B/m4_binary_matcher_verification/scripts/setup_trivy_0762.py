import hashlib
import pathlib
import subprocess
import urllib.request
import zipfile

scratch = pathlib.Path(r"C:\Users\Asus-FPT\.gemini\antigravity\brain\4fa9c3f1-49c1-4443-ba0e-dcfefa9f7f8f\scratch")
tdir = scratch / "tools/trivy_0.76.2"
tdir.mkdir(parents=True, exist_ok=True)
UA = {"User-Agent": "DataAnalyst-M4-Verifier/1.0"}


def fetch_bytes(url: str, timeout: int = 120) -> bytes:
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


# 1. Fetch official checksums.txt for v0.76.2
cs_url = "https://github.com/aquasecurity/trivy/releases/download/v0.76.2/trivy_0.76.2_checksums.txt"
cs_raw = fetch_bytes(cs_url, timeout=30)
(tdir / "trivy_0.76.2_checksums.txt").write_bytes(cs_raw)
cs_map = {}
for ln in cs_raw.decode("utf-8").splitlines():
    if ln.strip():
        h, fn = ln.split(None, 1)
        cs_map[fn.strip()] = h.strip()

assert cs_map["trivy_0.76.2_Linux-64bit.tar.gz"] == "bc0fc726e017b8927a62b2d3531d7a84ee01769daf5c99ed866dced54089fdbf"
exp_win_sha = cs_map["trivy_0.76.2_windows-64bit.zip"]
print("Verified Linux SHA matches CI script; Windows expected SHA:", exp_win_sha)

win_zip = tdir / "trivy_0.76.2_windows-64bit.zip"
if not win_zip.exists():
    win_url = "https://github.com/aquasecurity/trivy/releases/download/v0.76.2/trivy_0.76.2_windows-64bit.zip"
    win_raw = fetch_bytes(win_url, timeout=180)
    win_zip.write_bytes(win_raw)
else:
    win_raw = win_zip.read_bytes()

actual_win_sha = hashlib.sha256(win_raw).hexdigest()
assert actual_win_sha == exp_win_sha, f"Trivy zip hash mismatch: {actual_win_sha} != {exp_win_sha}"

with zipfile.ZipFile(win_zip, "r") as z:
    assert z.testzip() is None
    z.extract("trivy.exe", path=tdir)

trivy_exe = tdir / "trivy.exe"
print("trivy.exe SHA256:", hashlib.sha256(trivy_exe.read_bytes()).hexdigest())
ver_out = subprocess.check_output([str(trivy_exe), "--version"], text=True)
print("trivy --version:\n", ver_out)

# 2. Fetch Trivy v0.76.2 Go source files for PURL & VEX matching
go_src_dir = scratch / "m4_work/trivy_v0762_src"
go_src_dir.mkdir(parents=True, exist_ok=True)
for rel in [
    "pkg/purl/purl.go",
    "pkg/vex/vex.go",
    "pkg/vex/openvex.go",
    "pkg/vex/cyclonedx.go",
    "pkg/vex/csaf.go",
]:
    try:
        u = f"https://raw.githubusercontent.com/aquasecurity/trivy/v0.76.2/{rel}"
        b = fetch_bytes(u, timeout=30)
        out_f = go_src_dir / rel.replace("/", "_")
        out_f.write_bytes(b)
        print(f"Fetched {rel} ({len(b)} B, sha256={hashlib.sha256(b).hexdigest()})")
    except Exception as e:
        print(f"Note {rel}: {e}")
