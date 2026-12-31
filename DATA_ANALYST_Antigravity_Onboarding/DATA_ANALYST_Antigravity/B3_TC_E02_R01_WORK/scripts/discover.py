import hashlib
import importlib.util
import pathlib
import platform
import shutil
import subprocess
import sys
import zipfile

root = pathlib.Path(".").resolve()
work = root / "B3_TC_E02_R01_WORK"
in1 = work / "inputs" / "range_206"
in2 = work / "inputs" / "trusted_capture"
in1.mkdir(parents=True, exist_ok=True)
in2.mkdir(parents=True, exist_ok=True)

z1 = pathlib.Path(
    r"C:\Users\Asus-FPT\.gemini\antigravity\brain\928995f6-a5c1-43e6-b2a5-20ede7312cbb\.user_uploaded\media_1798548910608_9e2b5308.zip"
)
z2 = pathlib.Path(
    r"C:\Users\Asus-FPT\.gemini\antigravity\brain\928995f6-a5c1-43e6-b2a5-20ede7312cbb\.user_uploaded\media_1798548910608_dc831a96.zip"
)


def sha(p: pathlib.Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


print("=== 1. UPLOADED INPUT ZIPS ===")
for label, zp, dst in [("RANGE_206", z1, in1), ("TRUSTED_CAPTURE", z2, in2)]:
    print(f"{label}: {zp.name} | size={zp.stat().st_size} | sha256={sha(zp)}")
    with zipfile.ZipFile(zp) as zf:
        zf.extractall(dst)
    for f in sorted(dst.rglob("*")):
        if f.is_file():
            print(f"  {f.relative_to(dst)} ({f.stat().st_size} B) sha256={sha(f)}")

print("\n=== 2. WORKSPACE SEARCH (HANDOVER / REGISTRY / AUTHORITY / TRUSTED_CAPTURE) ===")
for p in sorted(root.rglob("*")):
    if p.is_file() and "B3_TC_E02_R01_WORK" not in p.parts:
        n = p.name.upper()
        if any(
            k in n
            for k in [
                "HANDOVER",
                "CAPABILITY_REGISTRY",
                "TC_E02",
                "TRUSTED_CAPTURE",
                "RANGE_206",
                "AUTHORITY",
            ]
        ):
            print(f"  {p.relative_to(root)} ({p.stat().st_size} B)")

print("\n=== 3. PYTHON / NODE / CLI CAPABILITIES ===")
print(f"OS: {platform.platform()} | Arch: {platform.machine()}")
print(f"Python: {sys.version.split()[0]} | exe: {sys.executable}")
for m in ["cryptography", "nacl", "jwt", "ssl", "hmac", "hashlib", "sqlite3", "ctypes", "urllib"]:
    print(f"  py:{m} = {'YES' if importlib.util.find_spec(m) else 'NO'}")

node_exe = root / "TOOLS" / "node-v24.24.0-win-x64" / "node.exe"
if node_exe.exists():
    v = subprocess.check_output([str(node_exe), "-v"], text=True).strip()
    print(f"Node (workspace portable): {v} | {node_exe}")
    js_chk = (
        "const c=require('node:crypto');"
        "const {publicKey,privateKey}=c.generateKeyPairSync('ed25519');"
        "const sig=c.sign(null,Buffer.from('probe'),privateKey);"
        "const ok=c.verify(null,Buffer.from('probe'),publicKey,sig);"
        "console.log(JSON.stringify({ed25519_roundtrip:ok,sha256:true,hmac:typeof c.createHmac==='function',webcrypto:Boolean(c.webcrypto?.subtle)}));"
    )
    nchk = subprocess.check_output([str(node_exe), "-e", js_chk], text=True).strip()
    print(f"  node:crypto: {nchk}")

for tool in [
    "certutil.exe",
    "icacls.exe",
    "whoami.exe",
    "tpmtool.exe",
    "docker.exe",
    "wsl.exe",
    "ssh-keygen.exe",
    "git.exe",
    "gh.exe",
    "openssl.exe",
]:
    print(f"  cli:{tool} = {shutil.which(tool) or 'MISSING'}")
