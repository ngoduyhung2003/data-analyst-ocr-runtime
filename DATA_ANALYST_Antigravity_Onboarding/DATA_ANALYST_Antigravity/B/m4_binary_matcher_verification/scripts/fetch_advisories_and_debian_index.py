import hashlib
import json
import lzma
import pathlib
import re
import urllib.request

scratch = pathlib.Path(r"C:\Users\Asus-FPT\.gemini\antigravity\brain\4fa9c3f1-49c1-4443-ba0e-dcfefa9f7f8f\scratch\m4_work")
scratch.mkdir(parents=True, exist_ok=True)

UA = {"User-Agent": "DataAnalyst-M4-Verifier/1.0"}


def fetch_bytes(url: str, timeout: int = 45) -> bytes:
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


# 1. Fetch Debian Trixie & Trixie-Security InRelease + Packages.xz and verify SHA256
repos = [
    ("trixie", "https://deb.debian.org/debian", "dists/trixie"),
    ("trixie-updates", "https://deb.debian.org/debian", "dists/trixie-updates"),
    ("trixie-security", "https://deb.debian.org/debian-security", "dists/trixie-security"),
]

target_pkgs = {
    # 17 candidate binary packages
    "libtiff6": "4.7.0-3+deb13u3",
    "perl-base": "5.40.1-6+deb13u1",
    "libsystemd0": "257.13-1~deb13u1",
    "libudev1": "257.13-1~deb13u1",
    "libncursesw6": "6.5+20250216-2",
    "libtinfo6": "6.5+20250216-2",
    "ncurses-base": "6.5+20250216-2",
    "openssl-provider-legacy": "3.5.9-1~deb13u1",
    "bsdutils": "1:2.41.5-0+deb13u1",
    "libblkid1": "2.41.5-0+deb13u1",
    "liblastlog2-2": "2.41.5-0+deb13u1",
    "libmount1": "2.41.5-0+deb13u1",
    "libsmartcols1": "2.41.5-0+deb13u1",
    "libuuid1": "2.41.5-0+deb13u1",
    "login": "1:4.16.0-2+really2.41.5-0+deb13u1",
    "mount": "2.41.5-0+deb13u1",
    "util-linux": "2.41.5-0+deb13u1",
    # Sibling packages for positive vulnerable-component localization
    "libtiff-tools": "4.7.0-3+deb13u3",
    "perl-modules-5.40": "5.40.1-6+deb13u1",
    "systemd-homed": "257.13-1~deb13u1",
    "ncurses-bin": "6.5+20250216-2",
    "libssl3t64": "3.5.9-1~deb13u1",
    "openssl": "3.5.9-1~deb13u1",
}

found_index = {}
repo_provenance = []

for label, mirror, dist_path in repos:
    try:
        inrel_url = f"{mirror}/{dist_path}/InRelease"
        inrel_raw = fetch_bytes(inrel_url)
        inrel_txt = inrel_raw.decode("utf-8", errors="replace")
        # Extract SHA256 section for main/binary-amd64/Packages.xz
        m_sha = re.search(
            r"SHA256:\n((?: [0-9a-f]{64}\s+\d+\s+\S+\n)+)",
            inrel_txt,
        )
        expected_pkg_xz_sha = None
        if m_sha:
            for ln in m_sha.group(1).splitlines():
                parts = ln.split()
                if len(parts) == 3 and parts[2] == "main/binary-amd64/Packages.xz":
                    expected_pkg_xz_sha = parts[0]
                    break
        if not expected_pkg_xz_sha:
            print(f"[{label}] main/binary-amd64/Packages.xz not in InRelease")
            continue
        pkg_url = f"{mirror}/{dist_path}/main/binary-amd64/Packages.xz"
        pkg_xz = fetch_bytes(pkg_url, timeout=90)
        actual_pkg_xz_sha = hashlib.sha256(pkg_xz).hexdigest()
        assert actual_pkg_xz_sha == expected_pkg_xz_sha, f"SHA256 mismatch on {pkg_url}"
        repo_provenance.append({
            "suite": label,
            "inrelease_url": inrel_url,
            "inrelease_sha256": hashlib.sha256(inrel_raw).hexdigest(),
            "packages_xz_url": pkg_url,
            "packages_xz_sha256": actual_pkg_xz_sha,
            "packages_xz_bytes": len(pkg_xz),
        })
        print(f"[{label}] Verified Packages.xz ({len(pkg_xz)} B, sha256={actual_pkg_xz_sha})")
        pkg_txt = lzma.decompress(pkg_xz).decode("utf-8", errors="replace")
        for stanza in pkg_txt.split("\n\n"):
            if not stanza.strip():
                continue
            fields = {}
            cur_k = None
            for line in stanza.splitlines():
                if line.startswith((" ", "\t")) and cur_k:
                    fields[cur_k] += "\n" + line
                elif ":" in line:
                    k, v = line.split(":", 1)
                    cur_k = k.strip()
                    fields[cur_k] = v.strip()
            pname = fields.get("Package")
            pver = fields.get("Version")
            if pname in target_pkgs:
                found_index.setdefault(pname, []).append({
                    "suite": label,
                    "mirror": mirror,
                    "Package": pname,
                    "Source": fields.get("Source", pname),
                    "Version": pver,
                    "Architecture": fields.get("Architecture"),
                    "Depends": fields.get("Depends", ""),
                    "Pre-Depends": fields.get("Pre-Depends", ""),
                    "Filename": fields.get("Filename"),
                    "Size": int(fields.get("Size", "0")),
                    "SHA256": fields.get("SHA256"),
                })
    except Exception as exc:
        print(f"[{label}] {type(exc).__name__}: {exc}")

matched_exact = {}
missing_exact = {}
for pname, req_ver in sorted(target_pkgs.items()):
    candidates = found_index.get(pname, [])
    exact = [c for c in candidates if c["Version"] == req_ver]
    if exact:
        matched_exact[pname] = exact[0]
        print(f"  EXACT MATCH: {pname:<25} {req_ver:<34} [{exact[0]['suite']}] sha256={exact[0]['SHA256']}")
    else:
        missing_exact[pname] = [c["Version"] for c in candidates]
        print(f"  MISSING EXACT: {pname:<25} wanted={req_ver} available={[c['Version'] for c in candidates]}")

(scratch / "debian_index_matches.json").write_text(
    json.dumps({"repos": repo_provenance, "matched_exact": matched_exact, "missing_exact": missing_exact}, indent=2),
    encoding="utf-8",
)
