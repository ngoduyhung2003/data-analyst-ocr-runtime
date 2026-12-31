"""Generic geometry diagnostic; does not emit financial facts or change binder."""
import argparse, csv, json, hashlib
from pathlib import Path
import numpy as np
from scipy.ndimage import binary_opening
import pypdfium2 as pdfium

def grid(page):
    a=np.asarray(page.render(scale=2).to_pil().convert('L'))<100
    l=max(35,a.shape[0]//18)
    score=binary_opening(a,structure=np.ones((l,1),bool)).sum(axis=0)
    ids=np.flatnonzero(score>a.shape[0]*.25)
    # Nearby scan lines (double border or skew) form one separator.
    groups=[g for g in np.split(ids,np.where(np.diff(ids)>5)[0]+1) if len(g)]
    xs=[float((g[0]+g[-1])/2) for g in groups]
    return {'raster_width':a.shape[1], 'raster_height':a.shape[0], 'vertical_separators_px':xs, 'columns':len(xs)-1 if len(xs)>1 else 0,'candidate_only':True}

def main():
    p=argparse.ArgumentParser();p.add_argument('pdf',type=Path);p.add_argument('--pages',nargs='+',type=int,required=True);p.add_argument('--out',type=Path,required=True); args=p.parse_args()
    pdf=pdfium.PdfDocument(args.pdf); out={'pdf_sha256':hashlib.sha256(args.pdf.read_bytes()).hexdigest(),'verification':'NOT_PERFORMED','pages':{str(n):grid(pdf[n-1]) for n in args.pages}}
    args.out.write_text(json.dumps(out,indent=2)+'\n'); print(json.dumps(out,indent=2))
if __name__=='__main__':main()
