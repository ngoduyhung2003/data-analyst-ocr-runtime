import hashlib
import io
import json
import lzma
import pathlib
import re
import tarfile
import urllib.request

scratch = pathlib.Path(r"C:\Users\Asus-FPT\.gemini\antigravity\brain\4fa9c3f1-49c1-4443-ba0e-dcfefa9f7f8f\scratch")
work = scratch / "m4_work"
r1 = scratch / "m4_inputs/m4_applicability_r1"
ev = scratch / "m4_inputs/m4_r1_ci_artifact/ci_evidence"
UA = {"User-Agent": "DataAnalyst-M4-Verifier/1.0"}


def fetch_text(url: str, timeout: int = 30) -> str:
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", errors="replace")


# 1. Re-verify exact SPDX <-> Official .deb SHA256 correspondence with normalized leading '/'
attr = json.loads((r1 / "package_file_attribution.json").read_text("utf-8"))
deb_rep = json.loads((work / "deb_spdx_elf_verification.json").read_text("utf-8"))

print("=== 1. EXACT SPDX <-> OFFICIAL DEBIAN .DEB SHA-256 RECONCILIATION ===")
spdx_reconcile = {}
for pname, pdata in sorted(deb_rep.items()):
    if not pdata["installed_in_m4_image"]:
        continue
    owned = attr[pname]["owned_files"]
    deb_files = pdata["deb_regular_files"]
    deb_syms = pdata["deb_symlinks"]
    exact_matches = 0
    symlink_entries = []
    mismatches = []
    missing = []
    matched_deb_paths = set()
    for item in owned:
        p_norm = "/" + item["path"].lstrip("/")
        sha = item["sha256"]
        if p_norm in deb_files:
            matched_deb_paths.add(p_norm)
            if deb_files[p_norm]["sha256"] == sha:
                exact_matches += 1
            else:
                mismatches.append({"path": p_norm, "spdx": sha, "deb": deb_files[p_norm]["sha256"]})
        elif p_norm in deb_syms:
            symlink_entries.append({"path": p_norm, "target": deb_syms[p_norm], "spdx": sha})
        else:
            missing.append({"path": p_norm, "spdx": sha})
    non_doc_deb_only = [
        dp
        for dp in sorted(deb_files)
        if dp not in matched_deb_paths
        and not dp.startswith(("/usr/share/doc/", "/usr/share/man/", "/usr/share/locale/", "/usr/share/info/", "/usr/share/lintian/"))
    ]
    spdx_reconcile[pname] = {
        "spdx_owned": len(owned),
        "exact_sha256_matches": exact_matches,
        "symlink_entries": symlink_entries,
        "mismatches": mismatches,
        "missing": missing,
        "non_doc_deb_only": non_doc_deb_only,
    }
    print(
        f"  {pname:<24} spdx={len(owned):>3} exact_sha256={exact_matches:>3}/{len(owned):<3} "
        f"mismatches={len(mismatches)} missing={len(missing)} non_doc_deb_only={non_doc_deb_only}"
    )

(work / "spdx_deb_reconciliation.json").write_text(json.dumps(spdx_reconcile, indent=2), encoding="utf-8")

# 2. Fetch upstream patches / GHSA advisories for all 10 CVEs
upstream_refs = {
    "CVE-2026-52490_libtiff_commit": "https://gitlab.com/api/v4/projects/libtiff%2Flibtiff/repository/commits/b04e935cb6242f22cc8b63c99a372cf3ea825e4e/diff",
    "CVE-2026-9538_archive_tar_commit": "https://github.com/jib/archive-tar-new/commit/f9af01426038e29d9578825a0cd3626946ab08c7.patch",
    "CVE-2026-16742_systemd_ghsa": "https://api.github.com/repos/systemd/systemd/security-advisories/GHSA-jm29-p7hh-vjhv",
    "CVE-2026-16742_systemd_c1": "https://github.com/systemd/systemd/commit/8735bb63b7902b6824f4d171bca994252eb04a71.patch",
    "CVE-2026-16742_systemd_c2": "https://github.com/systemd/systemd/commit/04cba0a78da9d161c2f6426751d0460fb8193263.patch",
    "CVE-2026-107494_openssl_c": "https://github.com/openssl/openssl/commit/734c6cd7444bdbf589bfec917e47598c1b21ddd3.patch",
    "CVE-2026-124709_openssl_c1": "https://github.com/openssl/openssl/commit/22291a6af12f158fbb13bfbd572a33dbdbf290d2.patch",
    "CVE-2026-124709_openssl_c2": "https://github.com/openssl/openssl/commit/f3acb0a3328046741479482c51cec815839e1b05.patch",
    "CVE-2026-76642_utillinux_ghsa": "https://api.github.com/repos/util-linux/util-linux/security-advisories/GHSA-m25x-3hj9-m26f",
    "CVE-2026-78408_utillinux_ghsa": "https://api.github.com/repos/util-linux/util-linux/security-advisories/GHSA-55fx-f4gg-cfhj",
    "CVE-2026-78408_utillinux_c": "https://github.com/util-linux/util-linux/commit/286dd3ff41526b582ef48830de239dffbaa61f90.patch",
    "CVE-2026-78409_utillinux_ghsa": "https://api.github.com/repos/util-linux/util-linux/security-advisories/GHSA-8f2p-47x3-43mv",
    "CVE-2026-78410_utillinux_ghsa": "https://api.github.com/repos/util-linux/util-linux/security-advisories/GHSA-rh77-686x-2f2m",
}

print("\n=== 2. UPSTREAM PATCHES & ADVISORIES ===")
upstream_fetched = {}
for key, url in upstream_refs.items():
    try:
        txt = fetch_text(url)
        upstream_fetched[key] = {"url": url, "sha256": hashlib.sha256(txt.encode("utf-8")).hexdigest(), "body": txt[:20000]}
        if url.endswith(".patch"):
            touched = re.findall(r"^\+\+\+ b/(.+)$", txt, re.M)
            print(f"  [PATCH] {key}: touched_files={touched}")
        elif "gitlab.com" in url:
            js = json.loads(txt)
            touched = [d.get("new_path") for d in js]
            print(f"  [DIFF ] {key}: touched_files={touched}")
        elif "security-advisories" in url:
            js = json.loads(txt)
            print(f"  [GHSA ] {key}: summary={js.get('summary')} vulns={js.get('vulnerabilities')}")
            desc = (js.get("description") or "").replace("\n", " ")
            print(f"          desc={desc[:320]}")
    except Exception as e:
        upstream_fetched[key] = {"url": url, "error": f"{type(e).__name__}: {e}"}
        print(f"  [ERR  ] {key}: {e}")

(work / "upstream_patches_and_ghsa.json").write_text(json.dumps(upstream_fetched, indent=2, ensure_ascii=False), encoding="utf-8")

# 3. Inspect ELF DT_NEEDED & relevant symbols across ALL candidate & sibling packages
print("\n=== 3. ELF DT_NEEDED & RELEVANT SYMBOLS SUMMARY ===")
for pname in [
    "libtiff6",
    "libtiff-tools",
    "perl-base",
    "libsystemd0",
    "libudev1",
    "systemd-homed",
    "libncursesw6",
    "libtinfo6",
    "ncurses-bin",
    "openssl-provider-legacy",
    "libssl3t64",
    "bsdutils",
    "libblkid1",
    "liblastlog2-2",
    "libmount1",
    "libsmartcols1",
    "libuuid1",
    "login",
    "mount",
    "util-linux",
]:
    eb = deb_rep[pname]["elf_binaries"]
    needed_union = sorted({lib for info in eb.values() for lib in info["dt_needed"]})
    links_libmount = sorted([path for path, info in eb.items() if "libmount.so.1" in info["dt_needed"]])
    print(f"  {pname:<24} elfs={len(eb):>2} links_libmount={len(links_libmount):>2} {links_libmount[:6]} needed_union={needed_union}")
