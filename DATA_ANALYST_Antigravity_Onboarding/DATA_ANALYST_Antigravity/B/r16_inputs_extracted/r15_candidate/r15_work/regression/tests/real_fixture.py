"""Load the frozen real-document evidence only after independent hash verification.

No network, no OCR. The original PDF is not copied to test output.
"""
import hashlib
import json
import tempfile
from pathlib import Path
from zipfile import ZipFile
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "deploy"))
import coordinate_binder as binder

PDF_SHA = "d1ad7df8fcee42331e9c0381ea568ad729e1d35dd503ebf53cb7f25f64c6a601"
ZIP_SHA = "893e34c11664415fdf50beef6d68cc947265a847e7de2858ecf45a3cb8678e93"
PREFIX = "ci_evidence/real_doc_sandbox_r01/"

def sha(data):
    return hashlib.sha256(data).hexdigest()

def require(ok, reason):
    if not ok:
        raise ValueError(reason)

def load_verified_pages(evidence_zip, pdf):
    require(Path(pdf).stat().st_size == 7868701 and sha(Path(pdf).read_bytes()) == PDF_SHA, "PDF identity mismatch")
    require(sha(Path(evidence_zip).read_bytes()) == ZIP_SHA, "evidence ZIP identity mismatch")
    pages = []
    with ZipFile(evidence_zip) as z, tempfile.TemporaryDirectory() as tmp:
        require(z.testzip() is None, "ZIP CRC error")
        manifest = z.read("SHA256SUMS.txt").decode("utf-8").splitlines()
        entries = {}
        for line in manifest:
            if line.strip():
                h, n = line.split(maxsplit=1)
                n = n.removeprefix("*")
                require(n not in entries, "duplicate manifest entry")
                entries[n] = h
        names = z.namelist()
        require(len(names) == len(set(names)), "duplicate member")
        require(len(entries) == 57 and set(entries) == set(names)-{"SHA256SUMS.txt"}, "manifest coverage error")
        for n, h in entries.items():
            require(sha(z.read(n)) == h, "manifest mismatch: " + n)
        meta = json.loads(z.read(PREFIX+"sandbox_metrics_summary.json"))
        require(meta["1_DOCUMENT_ACCESS"]["sha256"] == PDF_SHA, "CI PDF identity mismatch")
        for n in range(1, 10):
            raw = z.read(PREFIX+f"page_{n:02d}_raw.tsv")
            m = json.loads(z.read(PREFIX+f"page_{n:02d}_meta.json"))
            require(sha(raw) == m["tsv_sha256"], f"TSV hash mismatch: {n}")
            path = Path(tmp)/f"page_{n:02d}.tsv"
            path.write_bytes(raw)
            pages.append(dict(page=n, words=binder.load(path), page_size=m["render_dimensions"],
                              rotation=m["binder_coordinate_rotation_deg"],
                              source_document_sha256=PDF_SHA))
    return pages
