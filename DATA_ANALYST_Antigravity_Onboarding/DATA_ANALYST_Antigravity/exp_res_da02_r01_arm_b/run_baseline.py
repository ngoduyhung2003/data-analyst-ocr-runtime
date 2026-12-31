import argparse,sys
from pathlib import Path
from pilot_core import *
def main():
    p=argparse.ArgumentParser(); p.add_argument('--input',default='input_all.json'); p.add_argument('--corpus',default='corpus'); p.add_argument('--out',required=True); p.add_argument('--residual',required=True); a=p.parse_args()
    try:
        obj=read_json(a.input); validate_input(obj,a.corpus); out=baseline(obj); validate_output(out,obj); rem=residual(obj); validate_input(rem)
        dump(out,a.out); dump(rem,a.residual); print(f'BASELINE cases={len(out["results"])} resolved={len(out["results"])-len(rem["cases"])} residual={len(rem["cases"])}'); return 0
    except (OSError,ValueError,TypeError,RecursionError) as e: print('FAIL_CLOSED:',e,file=sys.stderr); return 2
if __name__=='__main__': sys.exit(main())
