"""R16 Authenticated region evidence overlay (no new OCR, no promotion, QUOTE_NONE TSV safe)."""
from __future__ import annotations

import copy
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

try:
    from . import coordinate_binder as b
except ImportError:
    import coordinate_binder as b


def sha(p: str | Path) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def overlay(
    pages: list[dict[str, Any]],
    receipt: dict[str, Any],
    evidence: Path,
    digest: str,
) -> list[dict[str, Any]]:
    if receipt["pdf_sha256"] != digest:
        raise ValueError("PDF identity")
    out = copy.deepcopy(pages)
    by = {p["page"]: p for p in out}
    seen: set[tuple[int, int, int, int, int]] = set()
    for i, r in enumerate(receipt["receipts"]):
        n = r["page"]
        x, y, x1, y1 = r["bbox"]
        key = (n, x, y, x1, y1)
        if key in seen:
            raise ValueError("duplicate region")
        seen.add(key)
        p = by[n]
        stem = f"p{n}_{i}"
        t = evidence / (stem + ".tsv")
        im = evidence / (stem + ".png")
        if sha(t) != r["tsv_sha256"] or sha(im) != r["crop_sha256"]:
            raise ValueError("region hash")
        w = b.load(t)
        if len(w) != 1 or w[0]["conf"] < 70 or w[0]["text"] != r["tokens"][0][0]:
            raise ValueError("region token")
        a = w[0]
        s = a["text"]
        reason = r["reason"]
        if reason == "FORMULA_CODE_DISAGREEMENT":
            if s != r["formula_code"] or not s.isdigit():
                raise ValueError("formula mismatch")
        elif reason == "INVALID_NUMERIC_TOKEN":
            if b.parse(s) is None:
                raise ValueError("numeric syntax")
        else:
            raise ValueError("unknown reason")
        if not (0 <= x < x1 <= p["page_size"][0] and 0 <= y < y1 <= p["page_size"][1]):
            raise ValueError("bounds")
        old = [z for z in p["words"] if x <= b.cx(z) < x1 and y <= b.cy(z) < y1]
        if len(old) > 1:
            raise ValueError("ambiguous old tokens")
        if reason == "INVALID_NUMERIC_TOKEN" and (len(old) != 1 or b.parse(old[0]["text"]) is not None):
            raise ValueError("not invalid token")
        p["words"] = [z for z in p["words"] if z not in old]
        a.update(id=max(z["id"] for z in p["words"]) + 1, x=a["x"] + x, y=a["y"] + y, region_evidence=r)
        p["words"].append(a)
    return out


def main(run: Path, evidence: Path, pdf: Path, out: Path) -> None:
    digest = sha(pdf)
    pages = []
    for d in sorted(run.glob("page_*")):
        m = json.loads((d / "metadata.json").read_text(encoding="utf-8"))
        t = d / "ocr.tsv"
        if m["pdf_sha256"] != digest or sha(t) != m["tsv_sha256"]:
            raise ValueError("raw identity")
        pages.append(
            dict(
                page=m["page"],
                words=b.load(t),
                rotation=m["binder_coordinate_rotation_deg"],
                page_size=m["render_dimensions"],
            )
        )
    r = json.loads((evidence / "receipt.json").read_text(encoding="utf-8"))
    after = overlay(pages, r, evidence, digest)
    result = b.bind_document(after, document_sha256=digest)
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print([(p["page"], p.get("reason"), p["metadata"]["unit"]["reason"]) for p in result["pages"]])
    print({k: v["status"] for k, v in result["six_indicators"].items()})


if __name__ == "__main__":
    main(*map(Path, sys.argv[1:]))
