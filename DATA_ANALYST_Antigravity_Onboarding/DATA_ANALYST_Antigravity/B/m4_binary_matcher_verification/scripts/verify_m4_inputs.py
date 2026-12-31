import hashlib
import pathlib
import shutil
import zipfile

up = pathlib.Path(r"C:\Users\Asus-FPT\.gemini\antigravity\brain\4fa9c3f1-49c1-4443-ba0e-dcfefa9f7f8f\.user_uploaded")
scratch = pathlib.Path(r"C:\Users\Asus-FPT\.gemini\antigravity\brain\4fa9c3f1-49c1-4443-ba0e-dcfefa9f7f8f\scratch\m4_inputs")
if scratch.exists():
    shutil.rmtree(scratch)
scratch.mkdir(parents=True)

zips = [
    ("m4_r1_ci_artifact", up / "media_1796132520111_cdd2eb69.zip"),
    ("m4_audit_scope_r2", up / "media_1796132567920_4905568a.zip"),
    ("m4_applicability_r1", up / "media_1796132612869_3d0e699f.zip"),
]

for tag, zp in zips:
    raw_zip = zp.read_bytes()
    sha = hashlib.sha256(raw_zip).hexdigest()
    out = scratch / tag
    out.mkdir()
    with zipfile.ZipFile(zp, "r") as z:
        bad_crc = z.testzip()
        infos = [i for i in z.infolist() if not i.is_dir()]
        crc_state = "OK" if bad_crc is None else f"BAD:{bad_crc}"
        print(f"=== {tag} ({zp.name}) ===")
        print(f"  size={len(raw_zip)}, sha256={sha}, crc_check={crc_state}, file_count={len(infos)}")
        file_hashes = {}
        for i in infos:
            data = z.read(i.filename)
            dst = out / i.filename
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(data)
            fh = hashlib.sha256(data).hexdigest()
            file_hashes[i.filename] = fh
            print(f"    {i.filename:<55} {len(data):>9} B  crc={i.CRC:08x}  sha256={fh}")
        # Verify internal SHA256SUMS files if present
        for name in file_hashes:
            if "SHA256SUMS" in name:
                lines = (out / name).read_text("utf-8").splitlines()
                ok = 0
                total = 0
                for ln in lines:
                    if not ln.strip():
                        continue
                    total += 1
                    eh, ep = ln.split(None, 1)
                    ep = ep.lstrip("*")
                    actual_h = file_hashes.get(ep)
                    if actual_h == eh:
                        ok += 1
                    else:
                        print(f"      MISMATCH in {name}: {ep} expected {eh}, got {actual_h}")
                print(f"    MANIFEST {name}: {ok}/{total} verified")
