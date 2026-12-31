import compression.zstd as zstd
import gzip
import hashlib
import io
import json
import lzma
import pathlib
import struct
import tarfile
import urllib.request

scratch_root = pathlib.Path(r"C:\Users\Asus-FPT\.gemini\antigravity\brain\4fa9c3f1-49c1-4443-ba0e-dcfefa9f7f8f\scratch")
work = scratch_root / "m4_work"
debs_dir = work / "debs"
debs_dir.mkdir(parents=True, exist_ok=True)
r1 = scratch_root / "m4_inputs/m4_applicability_r1"
ev = scratch_root / "m4_inputs/m4_r1_ci_artifact/ci_evidence"

UA = {"User-Agent": "DataAnalyst-M4-Verifier/1.0"}


def parse_ar(data: bytes) -> dict[str, bytes]:
    assert data[:8] == b"!<arch>\n", "Not a valid Debian ar archive"
    pos = 8
    members = {}
    while pos < len(data):
        if pos % 2 == 1:
            pos += 1
        if pos + 60 > len(data):
            break
        hdr = data[pos : pos + 60]
        name = hdr[:16].decode("ascii", errors="replace").strip().rstrip("/")
        size = int(hdr[48:58].decode("ascii").strip())
        pos += 60
        members[name] = data[pos : pos + size]
        pos += size
    return members


def open_tar_member(members: dict[str, bytes], prefix: str) -> tarfile.TarFile:
    for k, raw in members.items():
        if k.startswith(prefix):
            if k.endswith(".xz"):
                dec = lzma.decompress(raw)
            elif k.endswith(".zst"):
                dec = zstd.decompress(raw)
            elif k.endswith(".gz"):
                dec = gzip.decompress(raw)
            elif k.endswith(".tar"):
                dec = raw
            else:
                raise ValueError(f"Unsupported compression: {k}")
            return tarfile.open(fileobj=io.BytesIO(dec), mode="r:")
    raise KeyError(f"Missing {prefix} in .deb")


def parse_elf64_metadata(raw: bytes) -> dict | None:
    if len(raw) < 64 or raw[:4] != b"\x7fELF":
        return None
    ei_class = raw[4]
    ei_data = raw[5]
    if ei_class != 2 or ei_data != 1:
        return {"elf": True, "note": f"class={ei_class},data={ei_data}"}
    (
        e_type,
        e_machine,
        _e_version,
        _e_entry,
        _e_phoff,
        e_shoff,
        _e_flags,
        _e_ehsize,
        _e_phentsize,
        _e_phnum,
        e_shentsize,
        e_shnum,
        e_shstrndx,
    ) = struct.unpack_from("<HHIQQQIHHHHHH", raw, 16)

    if e_shoff == 0 or e_shnum == 0:
        return {"elf64": True, "e_type": e_type, "dt_needed": [], "defined_syms": 0, "undef_syms": []}

    sections = []
    for i in range(e_shnum):
        off = e_shoff + i * e_shentsize
        sh_name, sh_type, sh_flags, sh_addr, sh_offset, sh_size, sh_link, sh_info, sh_addralign, sh_entsize = (
            struct.unpack_from("<IIQQQQIIQQ", raw, off)
        )
        sections.append((sh_name, sh_type, sh_offset, sh_size, sh_link, sh_entsize))

    shstr_off, shstr_sz = sections[e_shstrndx][2], sections[e_shstrndx][3]
    shstr = raw[shstr_off : shstr_off + shstr_sz]

    def get_cstr(buf: bytes, idx: int) -> str:
        if idx >= len(buf):
            return ""
        end = buf.find(b"\x00", idx)
        return buf[idx : (end if end != -1 else len(buf))].decode("utf-8", errors="replace")

    dt_needed = []
    defined_syms = []
    undef_syms = []

    for sh_name, sh_type, sh_offset, sh_size, sh_link, sh_entsize in sections:
        # SHT_DYNAMIC == 6
        if sh_type == 6 and sh_entsize >= 16 and sh_link < len(sections):
            dynstr = raw[sections[sh_link][2] : sections[sh_link][2] + sections[sh_link][3]]
            for p in range(sh_offset, sh_offset + sh_size, sh_entsize):
                d_tag, d_val = struct.unpack_from("<qQ", raw, p)
                if d_tag == 0:
                    break
                if d_tag == 1:  # DT_NEEDED
                    dt_needed.append(get_cstr(dynstr, d_val))
        # SHT_DYNSYM == 11 or SHT_SYMTAB == 2
        elif sh_type in (2, 11) and sh_entsize >= 24 and sh_link < len(sections):
            strtab = raw[sections[sh_link][2] : sections[sh_link][2] + sections[sh_link][3]]
            for p in range(sh_offset, sh_offset + sh_size, sh_entsize):
                st_name, st_info, _st_other, st_shndx, _st_value, _st_size = struct.unpack_from("<IBBHQQ", raw, p)
                sname = get_cstr(strtab, st_name)
                if not sname:
                    continue
                if st_shndx == 0:
                    undef_syms.append(sname)
                else:
                    defined_syms.append(sname)

    return {
        "elf64": True,
        "e_type": e_type,
        "e_machine": e_machine,
        "dt_needed": sorted(set(dt_needed)),
        "defined_syms_count": len(set(defined_syms)),
        "defined_syms_sample": sorted(set(defined_syms)),
        "undef_syms_sample": sorted(set(undef_syms)),
    }


def main():
    idx_data = json.loads((work / "debian_index_matches.json").read_text("utf-8"))
    matched_exact = idx_data["matched_exact"]
    attr = json.loads((r1 / "package_file_attribution.json").read_text("utf-8"))
    spdx = json.loads((ev / "sbom.spdx.json").read_text("utf-8"))

    # Map all SPDX file paths -> sha256 (note Debian UsrMerge: /bin -> /usr/bin, /lib -> /usr/lib, /sbin -> /usr/sbin)
    spdx_all_files = {}
    for f in spdx["files"]:
        sha = next((c["checksumValue"] for c in f.get("checksums", []) if c["algorithm"] == "SHA256"), None)
        spdx_all_files[f["fileName"]] = sha

    pkg_reports = {}

    for pname, meta in sorted(matched_exact.items()):
        deb_url = f"{meta['mirror']}/{meta['Filename']}"
        deb_file = debs_dir / f"{pname}_{meta['Version'].replace(':', '_')}_{meta['Architecture']}.deb"
        if not deb_file.exists():
            req = urllib.request.Request(deb_url, headers=UA)
            with urllib.request.urlopen(req, timeout=60) as resp:
                raw_deb = resp.read()
            deb_file.write_bytes(raw_deb)
        else:
            raw_deb = deb_file.read_bytes()

        actual_deb_sha = hashlib.sha256(raw_deb).hexdigest()
        assert actual_deb_sha == meta["SHA256"], f"DEB SHA256 mismatch for {pname}"
        assert len(raw_deb) == meta["Size"], f"DEB size mismatch for {pname}"

        ar_members = parse_ar(raw_deb)
        ctrl_tar = open_tar_member(ar_members, "control.tar")
        data_tar = open_tar_member(ar_members, "data.tar")

        control_text = ""
        md5sums_text = ""
        for m in ctrl_tar.getmembers():
            mn = m.name.lstrip("./")
            if mn == "control":
                control_text = ctrl_tar.extractfile(m).read().decode("utf-8", errors="replace")
            elif mn == "md5sums":
                md5sums_text = ctrl_tar.extractfile(m).read().decode("utf-8", errors="replace")

        deb_reg_files = {}
        deb_symlinks = {}
        elf_binaries = {}

        for m in data_tar.getmembers():
            norm_path = "/" + m.name.lstrip("./")
            if norm_path == "/":
                continue
            if m.issym():
                deb_symlinks[norm_path] = m.linkname
            elif m.isfile():
                fbytes = data_tar.extractfile(m).read()
                fsha = hashlib.sha256(fbytes).hexdigest()
                deb_reg_files[norm_path] = {"size": len(fbytes), "sha256": fsha}
                elf_info = parse_elf64_metadata(fbytes)
                if elf_info:
                    # Keep compact ELF summary + symbol search helpers
                    elf_binaries[norm_path] = {
                        "sha256": fsha,
                        "size": len(fbytes),
                        "dt_needed": elf_info.get("dt_needed", []),
                        "defined_syms_count": elf_info.get("defined_syms_count", 0),
                        "undef_syms_count": len(elf_info.get("undef_syms_sample", [])),
                        "mount_or_ns_or_quic_or_tiff_or_tar_or_homed_syms": [
                            s
                            for s in (elf_info.get("defined_syms_sample", []) + elf_info.get("undef_syms_sample", []))
                            if any(
                                kw in s.lower()
                                for kw in (
                                    "mnt_",
                                    "mount",
                                    "open_tree",
                                    "cgroup",
                                    "nsenter",
                                    "tiffcrop",
                                    "process_command_opts",
                                    "homed",
                                    "ossl_quic",
                                    "quic",
                                    "analyze_string",
                                    "infocmp",
                                )
                            )
                        ][:80],
                    }

        # Compare against M4 SPDX attribution if package is installed in image
        in_image = pname in attr
        spdx_comparison = None
        if in_image:
            owned = {x["path"]: x["sha256"] for x in attr[pname]["owned_files"]}
            exact_sha_matches = 0
            usrmerge_sha_matches = 0
            missing_in_deb = []
            hash_mismatches = []
            # Debian slim container dpkg excludes /usr/share/doc, /usr/share/man, /usr/share/locale via path-exclude!
            deb_only_paths = []
            matched_deb_paths = set()
            for sp_path, sp_sha in sorted(owned.items()):
                if sp_path in deb_reg_files:
                    matched_deb_paths.add(sp_path)
                    if deb_reg_files[sp_path]["sha256"] == sp_sha:
                        exact_sha_matches += 1
                    else:
                        hash_mismatches.append({"path": sp_path, "spdx": sp_sha, "deb": deb_reg_files[sp_path]["sha256"]})
                else:
                    # Check UsrMerge (/lib -> /usr/lib, /bin -> /usr/bin, /sbin -> /usr/sbin) or symlink target in deb
                    alt = "/usr" + sp_path if sp_path.startswith(("/bin/", "/sbin/", "/lib/", "/lib64/")) else sp_path.removeprefix("/usr")
                    if alt in deb_reg_files and deb_reg_files[alt]["sha256"] == sp_sha:
                        matched_deb_paths.add(alt)
                        usrmerge_sha_matches += 1
                    elif sp_path in deb_symlinks:
                        # Symlink recorded in SPDX (Wait: check how Syft hashes symlinks or target)
                        missing_in_deb.append({"path": sp_path, "note": f"deb_symlink->{deb_symlinks[sp_path]}"})
                    else:
                        missing_in_deb.append({"path": sp_path, "spdx": sp_sha})

            for dp in sorted(deb_reg_files):
                if dp not in matched_deb_paths:
                    deb_only_paths.append(dp)

            spdx_comparison = {
                "spdx_owned_count": len(owned),
                "deb_regular_file_count": len(deb_reg_files),
                "deb_symlink_count": len(deb_symlinks),
                "exact_sha256_matches": exact_sha_matches,
                "usrmerge_sha256_matches": usrmerge_sha_matches,
                "hash_mismatches": hash_mismatches,
                "spdx_not_regular_in_deb": missing_in_deb,
                "deb_files_excluded_in_slim_image_count": len(deb_only_paths),
                "deb_non_doc_excluded_files": [
                    p
                    for p in deb_only_paths
                    if not p.startswith(("/usr/share/doc/", "/usr/share/man/", "/usr/share/locale/", "/usr/share/info/", "/usr/share/lintian/"))
                ],
            }
            print(
                f"[IN IMAGE] {pname:<24} spdx={len(owned):>3} exact_match={exact_sha_matches:>3} "
                f"usrmerge={usrmerge_sha_matches:>2} mismatch={len(hash_mismatches)} "
                f"non_reg={len(missing_in_deb)} elf_count={len(elf_binaries)}"
            )
        else:
            print(f"[SIBLING ] {pname:<24} deb_files={len(deb_reg_files):>3} elf_count={len(elf_binaries)}")

        pkg_reports[pname] = {
            "package": pname,
            "version": meta["Version"],
            "architecture": meta["Architecture"],
            "source_field": meta["Source"],
            "suite": meta["suite"],
            "deb_url": deb_url,
            "deb_size": meta["Size"],
            "deb_sha256": actual_deb_sha,
            "depends": meta["Depends"],
            "pre_depends": meta["Pre-Depends"],
            "installed_in_m4_image": in_image,
            "deb_regular_files": deb_reg_files,
            "deb_symlinks": deb_symlinks,
            "elf_binaries": elf_binaries,
            "spdx_comparison": spdx_comparison,
        }

    (work / "deb_spdx_elf_verification.json").write_text(json.dumps(pkg_reports, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
