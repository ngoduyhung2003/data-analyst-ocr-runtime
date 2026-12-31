import io
import json
import lzma
import pathlib
import re
import tarfile
import urllib.request

scratch = pathlib.Path(r"C:\Users\Asus-FPT\.gemini\antigravity\brain\4fa9c3f1-49c1-4443-ba0e-dcfefa9f7f8f\scratch")
work = scratch / "m4_work"
UA = {"User-Agent": "DataAnalyst-M4-Verifier/1.0"}


def fetch_text(url: str) -> str:
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read().decode("utf-8", errors="replace")


def fetch_json(url: str):
    return json.loads(fetch_text(url))


# 1. Paginate ALL diffs in libtiff commit b04e935cb6242f22cc8b63c99a372cf3ea825e4e
all_tiff_diffs = []
for page in range(1, 6):
    arr = fetch_json(
        f"https://gitlab.com/api/v4/projects/libtiff%2Flibtiff/repository/commits/b04e935cb6242f22cc8b63c99a372cf3ea825e4e/diff?per_page=100&page={page}"
    )
    if not arr:
        break
    all_tiff_diffs.extend(arr)
print("=== LIBTIFF COMMIT b04e935cb ALL TOUCHED FILES ===")
print("Total files:", len(all_tiff_diffs), [d["new_path"] for d in all_tiff_diffs])
for d in all_tiff_diffs:
    if "tiffcrop" in d["new_path"]:
        print("TIFFCROP DIFF:\n", d["diff"][:1500])

# Also check CVE-2026-36849 on Debian tracker to see if b04e935cb was ALSO linked to CVE-2026-36849 or another CVE!
tracker_36849 = fetch_text("https://security-tracker.debian.org/tracker/CVE-2026-36849")
clean_36849 = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", tracker_36849))
print("\n=== CVE-2026-36849 DEBIAN TRACKER ===")
print(clean_36849[:1000])

# 2. Check util-linux debian/patches/series in util-linux_2.41.5-0+deb13u1.debian.tar.xz
ul_deb_tar = tarfile.open(
    fileobj=io.BytesIO(lzma.decompress((work / "debian_sources/util-linux_2.41.5-0+deb13u1.debian.tar.xz").read_bytes())),
    mode="r:",
)
ul_members = [m.name for m in ul_deb_tar.getmembers()]
print("\n=== UTIL-LINUX DEBIAN TAR MEMBERS ===")
print([m for m in ul_members if "patch" in m or m.endswith(".install") or m == "debian/rules"])
if "debian/patches/series" in ul_members:
    print("debian/patches/series:\n", ul_deb_tar.extractfile("debian/patches/series").read().decode("utf-8", errors="replace"))

# 3. Fetch util-linux v2.41.5 Makemodule.am files & hook_subdir.c from official upstream tag v2.41.5
ul_files = [
    "libmount/Makemodule.am",
    "libmount/src/hook_subdir.c",
    "sys-utils/Makemodule.am",
    "login-utils/Makemodule.am",
    "term-utils/Makemodule.am",
    "misc-utils/Makemodule.am",
    "libblkid/Makemodule.am",
    "libuuid/Makemodule.am",
    "libsmartcols/Makemodule.am",
    "liblastlog2/src/Makemodule.am",
]
ul_upstream = {}
print("\n=== UTIL-LINUX v2.41.5 UPSTREAM BUILD GRAPH ===")
for uf in ul_files:
    url = f"https://raw.githubusercontent.com/util-linux/util-linux/v2.41.5/{uf}"
    txt = fetch_text(url)
    ul_upstream[uf] = txt
    # Check if libmount_la or mount.c or nsenter.c or hook_subdir.c static objects are referenced
    refs_mount_static = [ln.strip() for ln in txt.splitlines() if "libmount" in ln or "nsenter" in ln or "open_tree" in ln or "hook_" in ln]
    print(f"  {uf}: len={len(txt)} key_lines={refs_mount_static[:8]}")

# 4. Fetch OpenSSL 3.5.9 providers/build.info & ssl/quic/build.info
print("\n=== OPENSSL openssl-3.5.9 BUILD GRAPH ===")
for of in ["providers/build.info", "ssl/quic/build.info"]:
    url = f"https://raw.githubusercontent.com/openssl/openssl/openssl-3.5.9/{of}"
    txt = fetch_text(url)
    ul_upstream["openssl:" + of] = txt
    print(f"  {of}:\n{txt[:900]}")

# 5. Fetch systemd v257 src/home/meson.build, src/libsystemd/meson.build, src/libudev/meson.build
print("\n=== SYSTEMD v257 MESON BUILD GRAPH ===")
for sf in ["src/home/meson.build", "src/libsystemd/meson.build", "src/libudev/meson.build"]:
    url = f"https://raw.githubusercontent.com/systemd/systemd/v257/{sf}"
    txt = fetch_text(url)
    ul_upstream["systemd:" + sf] = txt
    homed_refs = [ln.strip() for ln in txt.splitlines() if "homed" in ln or "libsystemd" in ln or "libudev" in ln]
    print(f"  {sf}: len={len(txt)} key_lines={homed_refs[:10]}")

# 6. Check perl-base full module list & verify zero Archive/Tar anywhere in perl-base or M4 SPDX
perl_deb_tar = tarfile.open(
    fileobj=io.BytesIO(lzma.decompress((work / "debian_sources/perl_5.40.1-6+deb13u1.debian.tar.xz").read_bytes())),
    mode="r:",
)
pb_install = perl_deb_tar.extractfile("debian/perl-base.install").read().decode("utf-8")
print("\n=== PERL-BASE.INSTALL ARCHIVE/TAR CHECK ===")
print("Archive or Tar in perl-base.install:", [ln for ln in pb_install.splitlines() if "archive" in ln.lower() or "tar" in ln.lower()])

spdx = json.loads((scratch / "m4_inputs/m4_r1_ci_artifact/ci_evidence/sbom.spdx.json").read_text("utf-8"))
spdx_paths = [f["fileName"] for f in spdx["files"]]
print("Any Archive/Tar or ptar or tiffcrop or homed in all 2834 SPDX files:", [
    p for p in spdx_paths if any(k in p.lower() for k in ("archive/tar", "ptar", "tiffcrop", "homed", "infocmp"))
])

(work / "upstream_build_graphs.json").write_text(json.dumps(ul_upstream, indent=2), encoding="utf-8")
