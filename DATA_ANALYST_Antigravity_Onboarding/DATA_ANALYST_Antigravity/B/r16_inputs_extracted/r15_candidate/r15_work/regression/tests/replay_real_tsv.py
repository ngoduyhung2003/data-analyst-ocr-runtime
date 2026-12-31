"""Replay R07 and R08 on the identical frozen OCR input after verifying pinned inputs."""
import argparse
import copy
import importlib.util
import json
from pathlib import Path
import tempfile
from zipfile import ZipFile
import sys
import real_fixture as f

BASE_SHA="adf3a63a9b576ec69c60f3f65800d032e1168b5da332808c7596e018176f0685"

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--evidence",required=True)
    p.add_argument("--pdf",required=True)
    p.add_argument("--r07",required=True)
    p.add_argument("--output-dir",required=True)
    a=p.parse_args()
    pages=f.load_verified_pages(a.evidence,a.pdf)
    f.require(f.sha(Path(a.r07).read_bytes())==BASE_SHA,"R07 candidate mismatch")
    with ZipFile(a.r07) as z, tempfile.TemporaryDirectory() as tmp:
        f.require(z.testzip() is None,"R07 CRC error")
        raw=z.read("deploy/coordinate_binder.py")
        path=Path(tmp)/"coordinate_binder_r07.py"
        path.write_bytes(raw)
        spec=importlib.util.spec_from_file_location("coordinate_binder_r07",path)
        baseline=importlib.util.module_from_spec(spec)
        sys.modules[spec.name]=baseline
        spec.loader.exec_module(baseline)
        original=baseline.bind_document(copy.deepcopy(pages))
    candidate=f.binder.bind_document(copy.deepcopy(pages),document_sha256=f.PDF_SHA)
    default=f.binder.bind_document(copy.deepcopy(pages))
    f.require(default["six_indicators"]==original["six_indicators"],"default API changes prior financial output")
    before=original["six_indicators"]; after=candidate["six_indicators"]
    changes={}
    for k,x in before.items():
        y=after[k]
        changes[k]={"before_status":x["status"],"after_status":y["status"],
                    "before_value_vnd":x["normalized_value_vnd"],"after_value_vnd":y["normalized_value_vnd"],
                    "before_reasons":x["reasons"],"after_reasons":y["reasons"],
                    "period_start":y["period_start"],"period_date":y["period_date"]}
        f.require(y["verification_status"]=="NOT_PERFORMED","unexpected verification")
        if x["status"]=="PENDING":
            f.require(x==y,"changed existing PENDING fact")
    summary={"input_pdf_sha256":f.PDF_SHA,"input_evidence_zip_sha256":f.ZIP_SHA,"r07_zip_sha256":BASE_SHA,
             "candidate_binder_sha256":f.sha(Path(f.binder.__file__).read_bytes()),
             "source_pages":9,"ocr_rerun":False,"default_api_financial_output_unchanged":True,
             "r07_pending":sum(x["status"]=="PENDING" for x in before.values()),
             "r08_pending":sum(x["status"]=="PENDING" for x in after.values()),
             "verified":0,"changes":changes}
    dest=Path(a.output_dir);dest.mkdir(parents=True,exist_ok=True)
    for name,value in [("before_r07_six_indicators",before),("after_r08_six_indicators",after),
                       ("period_link_receipt",candidate["period_link_receipt"]),("before_after_comparison",summary)]:
        (dest/(name+".json")).write_text(json.dumps(value,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    print(json.dumps(summary,ensure_ascii=False,indent=2))

if __name__=="__main__":
    main()
