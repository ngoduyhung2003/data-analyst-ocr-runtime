import gzip
import hashlib
import io
import json
import pathlib
import tarfile

scratch = pathlib.Path(r"C:\Users\Asus-FPT\.gemini\antigravity\brain\4fa9c3f1-49c1-4443-ba0e-dcfefa9f7f8f\scratch")
ev = scratch / "m4_inputs/m4_r1_ci_artifact/ci_evidence"
work = scratch / "m4_work/trivy_tests"
work.mkdir(parents=True, exist_ok=True)

# Reconstruct exact /var/lib/dpkg/status and /etc/os-release + /etc/debian_version from M4 trivy_image.json & Debian index
trivy_m4 = json.loads((ev / "trivy_image.json").read_text("utf-8"))
deb_idx = json.loads((scratch / "m4_work/debian_index_matches.json").read_text("utf-8"))["matched_exact"]
spdx = json.loads((ev / "sbom.spdx.json").read_text("utf-8"))

# Collect all Debian packages present in M4 SPDX
dpkg_stanzas = []
for pkg in spdx["packages"]:
    refs = pkg.get("externalRefs", [])
    purls = [r["referenceLocator"] for r in refs if r.get("referenceType") == "purl"]
    if not purls or not purls[0].startswith("pkg:deb/debian/"):
        continue
    pname = pkg["name"]
    pver = pkg["versionInfo"]
    purl_str = purls[0]
    arch = "amd64"
    if "arch=all" in purl_str:
        arch = "all"
    src_line = ""
    if pname in deb_idx:
        src_val = deb_idx[pname]["Source"]
        if src_val and src_val != pname:
            src_line = f"Source: {src_val}\n"
    elif "&upstream=" in purl_str:
        from urllib.parse import unquote
        up = unquote(purl_str.split("&upstream=", 1)[1].split("&", 1)[0])
        if "@" in up:
            sn, sv = up.split("@", 1)
            src_line = f"Source: {sn} ({sv})\n"
        else:
            src_line = f"Source: {up}\n"
    stanza = (
        f"Package: {pname}\n"
        f"Status: install ok installed\n"
        f"Architecture: {arch}\n"
        f"{src_line}"
        f"Version: {pver}\n"
        f"Description: synthetic M4 dpkg fixture entry for {pname}\n"
    )
    dpkg_stanzas.append(stanza)

dpkg_status_bytes = ("\n".join(dpkg_stanzas) + "\n").encode("utf-8")
os_release_bytes = (
    b'PRETTY_NAME="Debian GNU/Linux 13 (trixie)"\n'
    b'NAME="Debian GNU/Linux"\n'
    b'VERSION_ID="13"\n'
    b'VERSION="13 (trixie)"\n'
    b'VERSION_CODENAME=trixie\n'
    b'ID=debian\n'
)
debian_version_bytes = b"13.8\n"

# Build rootfs layer tar
layer_buf = io.BytesIO()
with tarfile.open(fileobj=layer_buf, mode="w") as lt:
    for path, content in [
        ("etc/os-release", os_release_bytes),
        ("etc/debian_version", debian_version_bytes),
        ("var/lib/dpkg/status", dpkg_status_bytes),
    ]:
        ti = tarfile.TarInfo(path)
        ti.size = len(content)
        ti.mode = 0o644
        lt.addfile(ti, io.BytesIO(content))

layer_raw = layer_buf.getvalue()
diff_id = "sha256:" + hashlib.sha256(layer_raw).hexdigest()

config_obj = {
    "architecture": "amd64",
    "os": "linux",
    "config": {"User": "10001"},
    "rootfs": {"type": "layers", "diff_ids": [diff_id]},
    "history": [{"created": "2026-12-01T13:18:07Z", "created_by": "synthetic-m4-fixture"}],
}
config_bytes = json.dumps(config_obj, separators=(",", ":")).encode("utf-8")
config_sha = hashlib.sha256(config_bytes).hexdigest()

# 1. Docker-archive tar (unpushed local image, RepoDigests=[], exact analog of M4 `docker build -t ocr-sandbox:ci-candidate`)
docker_tar_path = work / "synthetic_local_image.tar"
docker_manifest = [
    {
        "Config": f"{config_sha}.json",
        "RepoTags": ["ocr-sandbox:ci-candidate"],
        "Layers": ["layer.tar"],
    }
]
docker_manifest_bytes = json.dumps(docker_manifest).encode("utf-8")
with tarfile.open(docker_tar_path, mode="w") as dt:
    for name, payload in [
        (f"{config_sha}.json", config_bytes),
        ("layer.tar", layer_raw),
        ("manifest.json", docker_manifest_bytes),
    ]:
        ti = tarfile.TarInfo(name)
        ti.size = len(payload)
        ti.mode = 0o644
        dt.addfile(ti, io.BytesIO(payload))

# 2. OCI image layout tar WITH explicit OCI Manifest Digest + RepoDigests annotation
layer_gz = gzip.compress(layer_raw, mtime=0)
layer_gz_sha = hashlib.sha256(layer_gz).hexdigest()
oci_manifest = {
    "schemaVersion": 2,
    "mediaType": "application/vnd.oci.image.manifest.v1+json",
    "config": {
        "mediaType": "application/vnd.oci.image.config.v1+json",
        "digest": f"sha256:{config_sha}",
        "size": len(config_bytes),
    },
    "layers": [
        {
            "mediaType": "application/vnd.oci.image.layer.v1.tar+gzip",
            "digest": f"sha256:{layer_gz_sha}",
            "size": len(layer_gz),
        }
    ],
}
oci_manifest_bytes = json.dumps(oci_manifest, separators=(",", ":")).encode("utf-8")
oci_manifest_sha = hashlib.sha256(oci_manifest_bytes).hexdigest()

oci_index = {
    "schemaVersion": 2,
    "mediaType": "application/vnd.oci.image.index.v1+json",
    "manifests": [
        {
            "mediaType": "application/vnd.oci.image.manifest.v1+json",
            "digest": f"sha256:{oci_manifest_sha}",
            "size": len(oci_manifest_bytes),
            "annotations": {
                "org.opencontainers.image.ref.name": "ghcr.io/example/ocr-sandbox:ci-candidate",
                "io.containerd.image.name": f"ghcr.io/example/ocr-sandbox@sha256:{oci_manifest_sha}",
            },
        }
    ],
}
oci_index_bytes = json.dumps(oci_index, separators=(",", ":")).encode("utf-8")
oci_layout_bytes = b'{"imageLayoutVersion":"1.0.0"}'

oci_tar_path = work / "synthetic_oci_digest_image.tar"
with tarfile.open(oci_tar_path, mode="w") as ot:
    for name, payload in [
        ("oci-layout", oci_layout_bytes),
        ("index.json", oci_index_bytes),
        (f"blobs/sha256/{config_sha}", config_bytes),
        (f"blobs/sha256/{layer_gz_sha}", layer_gz),
        (f"blobs/sha256/{oci_manifest_sha}", oci_manifest_bytes),
    ]:
        ti = tarfile.TarInfo(name)
        ti.size = len(payload)
        ti.mode = 0o644
        ot.addfile(ti, io.BytesIO(payload))

meta = {
    "synthetic_config_id": f"sha256:{config_sha}",
    "synthetic_oci_manifest_digest": f"sha256:{oci_manifest_sha}",
    "dpkg_package_count": len(dpkg_stanzas),
    "docker_tar": str(docker_tar_path),
    "oci_tar": str(oci_tar_path),
}
(work / "synthetic_fixtures_meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
print(json.dumps(meta, indent=2))
