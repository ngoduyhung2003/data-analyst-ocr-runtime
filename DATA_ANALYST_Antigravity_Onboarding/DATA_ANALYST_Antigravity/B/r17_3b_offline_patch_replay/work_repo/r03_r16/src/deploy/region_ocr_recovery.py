"""Bounded numeric-region recovery on attested PDF/OCR pages; R08 binder unchanged.

The caller must verify the PDF, frozen page hashes, render metadata and their
association before use. This module does not create source verification or
financial VERIFIED status. Only one existing low-confidence numeric token can
be superseded per cell; no numeric correction or answer-directed recognition.
"""
from __future__ import annotations

import copy
import csv
import hashlib
import io
import json
import math
import os
import shutil
import subprocess
import time
from contextlib import closing
from pathlib import Path

from . import coordinate_binder as binder

DPI = 300
MAX_PIXELS = 12_000_000
MAX_PAGES = 300
MIN_CONF = 70.0
MAX_CELLS = 2
MAX_REGION_PIXELS = 1_000_000
TIMEOUT = 8
RECIPES = ("up2", "auto3", "binary2")
ELIGIBLE_REASONS = {"CELL_STATUS_TOKEN_AMBIGUOUS_OR_LOW_CONF", "VALUE_OR_UNIT_INVALID"}
IDENTITY_FIELDS = ("page", "row_code", "row_label", "statement_type", "scope",
                   "column_role", "column_header_text", "period_date", "period_start",
                   "period_basis", "unit_code", "unit_multiplier", "unit_raw", "scope_source",
                   "period_evidence", "row_label_tokens", "header_normalizations")

class Reject(ValueError):
    pass

def need(ok, reason):
    if not ok:
        raise Reject(reason)

def sha(path):
    with Path(path).open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()

def words_sha(words):
    return hashlib.sha256(json.dumps(words,sort_keys=True,separators=(",",":"),
                                     ensure_ascii=False).encode()).hexdigest()

def box(token):
    return [token[k] for k in ("x","y","w","h")]

def intersection(a,b):
    x,y,w,h=a
    X,Y,W,H=b
    return max(0,min(x+w,X+W)-max(x,X))*max(0,min(y+h,Y+H)-max(y,Y))

def iou(a,b):
    inter=intersection(a,b)
    return inter/(a[2]*a[3]+b[2]*b[3]-inter) if inter else 0.0

def crop_for(fact, page):
    need(fact["status"]=="NEEDS_REVIEW" and
         set(fact["reasons"])==ELIGIBLE_REASONS, "NOT_SOLE_NUMERIC_CONFIDENCE_BLOCKER")
    need(fact.get("unit_code")=="VND" and fact.get("period_date") and
         fact.get("scope") and fact.get("row_code") and
         fact.get("column_role"), "FACT_CONTEXT_MISSING")
    d=fact.get("rejected_cell_diagnostic") or {}
    b=d.get("bbox_raw"); raw=d.get("raw_text"); conf=d.get("confidence")
    need(isinstance(b,list) and len(b)==4 and all(type(i) is int for i in b)
         and b[2]>=8 and b[3]>=8 and b[2]<=1000 and b[3]<=100, "REGION_UNSUPPORTED")
    need(isinstance(conf,(int,float)) and math.isfinite(conf) and 0<=conf<MIN_CONF
         and binder.parse(raw) is not None, "RAW_TOKEN_UNSUPPORTED")
    need(page.get("rotation")==0, "BINDER_ROTATION_UNSUPPORTED")
    matched=[t for t in page["words"] if box(t)==b and t["text"]==raw and t["conf"]==conf]
    need(len(matched)==1, "SINGLE_SOURCE_TOKEN_REQUIRED")
    original=matched[0]
    need(sum(t["id"]==original["id"] for t in page["words"])==1, "DUPLICATE_TOKEN_ID")
    x,y,w,h=b
    # Fixed modest padding; reject rather than risk reading neighboring cells.
    crop=[x-10,y-8,w+20,h+16]
    W,H=page["page_size"]
    need(crop[0]>=0 and crop[1]>=0 and crop[0]+crop[2]<=W and
         crop[1]+crop[3]<=H and crop[2]*crop[3]*9<=MAX_REGION_PIXELS, "CROP_OUT_OF_BOUNDS")
    need(not any(intersection(crop,box(t)) for t in page["words"] if t is not original),
         "CROP_TOUCHES_OTHER_WORD")
    return copy.deepcopy(original), crop

def render_page(pdf, page, meta):
    import pypdfium2 as pdfium

    need(meta.get("page")==page["page"] and
         meta.get("pdfium_applied_pdf_rotate") is True and
         meta.get("binder_coordinate_rotation_deg")==0 and
         meta.get("render_dimensions")==page["page_size"], "PAGE_METADATA_MISMATCH")
    ccw=meta.get("pixel_orientation_correction_ccw_deg")
    need(ccw in (0,90,180,270), "ORIENTATION_UNSUPPORTED")
    with closing(pdfium.PdfDocument(str(pdf))) as d:
        need(1<=page["page"]<=len(d)<=MAX_PAGES, "PDF_PAGE_LIMIT")
        with closing(d[page["page"]-1]) as p:
            need(p.get_rotation()==meta.get("pdf_rotate_deg"), "PDF_ROTATION_MISMATCH")
            w,h=p.get_size()
            rect=meta.get("page_rect_pt")
            need(isinstance(rect,list) and len(rect)==4 and
                 abs(w-rect[2])<0.01 and abs(h-rect[3])<0.01, "PAGE_RECT_MISMATCH")
            need(0<math.ceil(w*DPI/72)*math.ceil(h*DPI/72)<=MAX_PIXELS, "PIXEL_LIMIT")
            with closing(p.render(scale=DPI/72,may_draw_forms=False)) as bitmap:
                im=bitmap.to_pil().convert("RGB")
    if ccw:
        im=im.rotate(ccw,expand=True)
    need(list(im.size)==page["page_size"], "RENDER_DIMENSIONS_MISMATCH")
    return im

def preprocess(crop,name):
    from PIL import Image, ImageOps

    im=crop.convert("L")
    if name=="up2":
        scale=2
        im=im.resize((im.width*2,im.height*2),Image.Resampling.LANCZOS)
    elif name=="auto3":
        scale=3
        im=ImageOps.autocontrast(im,cutoff=1)
        im=im.resize((im.width*3,im.height*3),Image.Resampling.LANCZOS)
    elif name=="binary2":
        scale=2
        im=ImageOps.autocontrast(im,cutoff=1)
        im=im.resize((im.width*2,im.height*2),Image.Resampling.LANCZOS)
        im=im.point(lambda x:255 if x>=180 else 0)
    else:
        raise Reject("UNKNOWN_RECIPE")
    need(im.width*im.height<=MAX_REGION_PIXELS, "REGION_PIXEL_LIMIT")
    return im,scale

def extract_attempt(tsv,scale,crop,original):
    rows=[r for r in csv.DictReader(io.StringIO(tsv),delimiter="\t")
          if r["level"]=="5" and r["text"].strip()]
    need(len(rows)==1,"OCR_NOT_SINGLE_TOKEN")
    r=rows[0]
    txt=r["text"].strip()
    need(binder.parse(txt) is not None and txt==original["text"], "OCR_TEXT_DISAGREEMENT")
    conf=float(r["conf"])
    need(math.isfinite(conf) and MIN_CONF<=conf<=100, "OCR_CONFIDENCE_INSUFFICIENT")
    x,y,w,h=[int(r[k]) for k in ("left","top","width","height")]
    need(0<=x<x+w<=crop[2]*scale and 0<=y<y+h<=crop[3]*scale, "OCR_BOX_OUTSIDE_CROP")
    left=crop[0]+math.floor(x/scale); top=crop[1]+math.floor(y/scale)
    right=crop[0]+math.ceil((x+w)/scale); bottom=crop[1]+math.ceil((y+h)/scale)
    mapped=[left,top,right-left,bottom-top]
    need(iou(mapped,box(original))>=0.85, "OCR_GEOMETRY_MISMATCH")
    return {"text":txt,"conf":conf,"bbox_in_variant":[x,y,w,h],"bbox_original_page":mapped,
            "source_bbox_iou":iou(mapped,box(original))}

def check_consensus(attempts,original):
    need([a.get("recipe") for a in attempts]==list(RECIPES), "RECIPE_SET_INCOMPLETE")
    for a in attempts:
        need(a.get("text")==original["text"] and binder.parse(a["text"]) is not None,
             "CONSENSUS_TEXT_DISAGREEMENT")
        need(math.isfinite(a.get("conf",-1)) and MIN_CONF<=a["conf"]<=100,"CONSENSUS_LOW_CONFIDENCE")
        need(iou(a["bbox_original_page"],box(original))>=0.85, "CONSENSUS_GEOMETRY_MISMATCH")
    # Fixed primary recipe, not maximum confidence across attempts.
    return attempts[0]

def verify_rebind(before,after,target,primary):
    need(set(before)==set(after), "INDICATOR_SET_CHANGED")
    need(all(before[k]==after[k] for k in before if k!=target), "OTHER_FACT_CHANGED")
    a,b=before[target],after[target]
    need(all(a.get(k)==b.get(k) for k in IDENTITY_FIELDS),"FACT_BINDING_CHANGED")
    need(b["status"]=="PENDING" and b["verification_status"]=="NOT_PERFORMED"
         and b["provenance_tier"]=="REPORTED" and not b["reasons"], "REBIND_NOT_PENDING")
    need(b["raw_value"]==primary["text"] and
         b["normalized_value_vnd"]==binder.parse(primary["text"])*b["unit_multiplier"] and
         b["confidence"]==primary["conf"] and
         b["bbox_raw"]==primary["bbox_original_page"], "REBIND_VALUE_OR_CONFIDENCE_MISMATCH")

def recover_document(pdf, pages, page_meta, expected_pdf_sha256, out_dir, *,
                     tessdata_dir="/usr/share/tesseract-ocr/5/tessdata", max_cells=MAX_CELLS):
    # New independent PDF readback and explicit attestation. The caller owns the
    # integrity of the source words/metadata, checked by real_fixture in this run.
    need(1<=max_cells<=MAX_CELLS,"CELL_BUDGET")
    need(len(pages)<=MAX_PAGES and len({p["page"] for p in pages})==len(pages),"PAGE_SET_INVALID")
    need(sha(pdf)==expected_pdf_sha256 and all(p.get("source_document_sha256")==expected_pdf_sha256 for p in pages),
         "PDF_SOURCE_MISMATCH")
    need(all(p["page"] in page_meta for p in pages),"PAGE_META_MISSING")
    tess=shutil.which("tesseract")
    data=Path(tessdata_dir)/"eng.traineddata"
    need(tess and data.is_file(),"ENGLISH_NUMERIC_OCR_UNAVAILABLE")
    import pypdfium2 as pdfium
    from PIL import __version__ as pillow_version

    out=Path(out_dir); out.mkdir(parents=True,exist_ok=False)
    env={"PATH":os.environ.get("PATH",""),"LANG":"C.UTF-8","OMP_THREAD_LIMIT":"1"}
    version=subprocess.check_output([tess,"--version"],env=env,text=True,timeout=3).splitlines()[0]
    start=time.monotonic()
    original_words={p["page"]:words_sha(p["words"]) for p in pages}
    working=copy.deepcopy(pages)
    baseline=binder.bind_document(working,document_sha256=expected_pdf_sha256)["six_indicators"]
    current=baseline
    receipts=[]
    targets=[k for k,v in baseline.items() if v["status"]=="NEEDS_REVIEW"
             and set(v["reasons"])==ELIGIBLE_REASONS][:max_cells]
    for idx,key in enumerate(targets,1):
        rec={"indicator":key,"status":"NOT_RECOVERED","pdf_sha256":expected_pdf_sha256,
             "attempts":[]}
        receipts.append(rec)
        directory=out/f"cell_{idx:02d}"; directory.mkdir()
        try:
            fact=current[key]
            page=next(p for p in working if p["page"]==fact["page"])
            original,crop_box=crop_for(fact,page)
            rec.update(page=page["page"],row_code=fact["row_code"],column_role=fact["column_role"],
                       original_token=original,crop_bbox=crop_box,
                       input_page_words_sha256=words_sha(page["words"]),
                       input_page_tsv_sha256=page_meta[page["page"]].get("tsv_sha256"),
                       original_render_sha256=page_meta[page["page"]].get("render_sha256"))
            im=render_page(pdf,page,page_meta[page["page"]])
            # Render bytes differ across PDFium releases. Do not claim byte parity;
            # check page identity & geometry and retain the actual new crop bytes.
            x,y,w,h=crop_box
            crop=im.crop((x,y,x+w,y+h))
            im.close()
            crop_path=directory/"crop.png"; crop.save(crop_path)
            rec["crop_sha256"]=sha(crop_path)
            # Context kept as evidence in the source TSV/row tokens, not used to OCR.
            for recipe in RECIPES:
                variant,scale=preprocess(crop,recipe)
                image_path=directory/(recipe+".png")
                variant.save(image_path)
                tsv_path=directory/(recipe+".tsv")
                args=[tess,str(image_path),"stdout","--tessdata-dir",str(data.parent),
                      "-l","eng","--psm","7","tsv"]
                t=time.monotonic()
                result=subprocess.run(args,env=env,capture_output=True,timeout=TIMEOUT)
                tsv_path.write_bytes(result.stdout)
                attempt={"recipe":recipe,"scale":scale,"image_sha256":sha(image_path),
                         "tsv_sha256":sha(tsv_path),"returncode":result.returncode,
                         "seconds":round(time.monotonic()-t,3)}
                rec["attempts"].append(attempt)
                need(result.returncode==0 and len(result.stdout)<=65536,"OCR_EXECUTION_FAILED")
                attempt.update(extract_attempt(result.stdout.decode(),scale,crop_box,original))
            primary=check_consensus(rec["attempts"],original)
            trial=copy.deepcopy(working)
            tp=next(p for p in trial if p["page"]==page["page"])
            # An OCR-derived replacement with a new token ID. Original token and
            # raw TSV remain intact; the actual coordinates and confidence come
            # from the fixed primary Tesseract pass, not from a modified old token.
            replacement=dict(zip(("x","y","w","h"),primary["bbox_original_page"]))
            replacement.update(id=max(t["id"] for t in tp["words"])+1,
                               text=primary["text"],conf=primary["conf"])
            need(not any(intersection(box(replacement),box(t)) for t in tp["words"] if t["id"]!=original["id"]),
                 "REPLACEMENT_OVERLAPS_OTHER_WORD")
            tp["words"]=[replacement if t["id"]==original["id"] else t for t in tp["words"]]
            after=binder.bind_document(trial,document_sha256=expected_pdf_sha256)["six_indicators"]
            verify_rebind(current,after,key,primary)
            working,current=trial,after
            rec.update(status="RECOVERED_PENDING",replacement_token=replacement,
                       output_page_words_sha256=words_sha(tp["words"]))
        except (Reject,subprocess.SubprocessError,ValueError,OSError) as e:
            rec["reason"]=str(e)
    need(sha(pdf)==expected_pdf_sha256,"PDF_CHANGED_DURING_RECOVERY")
    need(all(words_sha(p["words"])==original_words[p["page"]] for p in pages),"INPUT_WORDS_MUTATED")
    need(all(v["verification_status"]=="NOT_PERFORMED" for v in current.values()),"UNEXPECTED_VERIFICATION")
    for rec in receipts:
        if rec["status"]=="RECOVERED_PENDING":
            current[rec["indicator"]]["region_ocr_receipt"]={"page":rec["page"],"crop_sha256":rec["crop_sha256"],
                "original_token":rec["original_token"],"replacement_token":rec["replacement_token"],
                "attempts":rec["attempts"],"rule":"SINGLE_TOKEN_3_RECIPE_EXACT_CONSENSUS_V1"}
    receipt={"schema":"b-region-ocr-recovery-r01","pdf_sha256":expected_pdf_sha256,
             "binder_sha256":sha(Path(binder.__file__)),"tesseract":version,
             "eng_traineddata_sha256":sha(data),"pypdfium2":str(pdfium.PYPDFIUM_INFO),
             "pdfium":str(pdfium.PDFIUM_INFO),"pillow":pillow_version,
             "recipe_set":list(RECIPES),"min_conf":MIN_CONF,"max_cells":max_cells,
             "elapsed_seconds":round(time.monotonic()-start,3),"targets":receipts,
             "before_pending":sum(v["status"]=="PENDING" for v in baseline.values()),
             "after_pending":sum(v["status"]=="PENDING" for v in current.values()),
             "verified":0}
    for filename,value in (("recovery_receipt.json",receipt),("before_six_indicators.json",baseline),
                           ("after_six_indicators.json",current)):
        (out/filename).write_text(json.dumps(value,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    return receipt,current
