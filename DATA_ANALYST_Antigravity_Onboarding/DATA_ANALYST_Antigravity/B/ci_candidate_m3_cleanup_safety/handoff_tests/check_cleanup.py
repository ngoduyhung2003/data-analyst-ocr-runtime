#!/usr/bin/env python3
"""Black-box offline baseline of M3 evidence safety. No Docker, no network, no real credentials.
Usage: python3 check_cleanup.py PATH_TO_SOURCE_ROOT
Designed for the M3 native-inventory script; adapt fault injection for changed implementations.
"""
import os, sys, tempfile, subprocess, pathlib, json, shutil
ROOT=pathlib.Path(sys.argv[1]).resolve()
RUNTIME=ROOT/'ci/verify_container_runtime.sh'
PACKAGE=ROOT/'ci/package_evidence.sh'
# Generated synthetic token, only in isolated temporary test environment.
TOKEN='0123456789abcdef'*4
DOCKER=r'''#!/bin/bash
set -eu
case "$1" in
rm) exit 0;;
port) exit 0;;
stats) echo 'MOCK STATS';;
inspect) if [[ "$*" == *NetworkMode* ]]; then echo none; else echo 'MOCK INSPECT'; fi;;
run)
 if [[ "$*" == *'--entrypoint id'* ]]; then echo 10001
 elif [[ "$*" == *'app.load_config()'* ]]; then echo SECRET_CONFIG_INVALID; exit 1
 elif [[ "$*" == *'=== TESSERACT VERSION ==='* ]]; then echo 'MOCK INVENTORY'
 elif [[ "$*" == *'pip install'* ]]; then echo 'MOCK DEPS'
 elif [[ "$*" == *'runpy.run_path'* ]]; then echo 'SUMMARY 46 PASS'
 elif [[ "$*" == *'--generate-synthetic-pdf'* ]]; then printf '%%PDF-MOCK'
 elif [[ "$*" == *' -d '* ]]; then echo MOCK_CONTAINER
 else echo 'unhandled mock docker command' >&2; exit 88; fi;;
*) exit 89;;
esac
'''
PYMOCK=r'''#!/bin/bash
set -eu
if [[ "$*" == *'secrets.token_hex'* ]]; then printf '%s\n' "$MOCK_TOKEN"
elif [[ "$1" == 'tests/test_container_http_synthetic.py' ]]; then
  echo 'SUMMARY 29 PASS'
  case "$MOCK_CASE" in
    leak|cleanup_leak|scan_error_leak) printf '%s\n' "$MOCK_TOKEN" > "$MOCK_EVIDENCE/raw.log";;
    binary_leak) printf '\000%s\000' "$MOCK_TOKEN" > "$MOCK_EVIDENCE/raw.bin";;
  esac
else exec /usr/bin/python3 "$@"; fi
'''
RM=r'''#!/bin/bash
if [[ "$MOCK_CASE" == cleanup* && "$*" == *"$MOCK_WORK"* && "$1" == -rf ]]; then echo 'injected cleanup failure' >&2; exit 1; fi
exec /bin/rm "$@"
'''
GREP=r'''#!/bin/bash
# Record attempt without logging arguments or test token.
if [[ "$*" == *"$MOCK_TOKEN"* ]]; then
  echo exact_scan >> "$MOCK_TRACE"
  if [[ "$MOCK_CASE" == scan_error* ]]; then exit 2; fi
fi
exec /bin/grep "$@"
'''
MKTEMP=r'''#!/bin/bash
if [[ "$*" == '-d' ]]; then mkdir -p "$MOCK_WORK"; echo "$MOCK_WORK"; else exec /usr/bin/mktemp "$@"; fi
'''

def run(case, do_runtime=True):
    with tempfile.TemporaryDirectory(prefix='m3_mock_') as d:
        p=pathlib.Path(d); b=p/'bin'; b.mkdir(); e=p/'evidence'; e.mkdir(); w=p/'work'; trace=p/'trace'
        for name,body in [('docker',DOCKER),('python3',PYMOCK),('rm',RM),('grep',GREP),('mktemp',MKTEMP)]:
            f=b/name; f.write_text(body); f.chmod(0o755)
        env=dict(os.environ,PATH=str(b)+':/usr/bin:/bin',MOCK_TOKEN=TOKEN,MOCK_CASE=case,MOCK_EVIDENCE=str(e),MOCK_WORK=str(w),MOCK_TRACE=str(trace))
        def call(script):
            return subprocess.run(['bash',str(script),*(['mock:image',str(e)] if script==RUNTIME else [str(e),'mock:image'])],cwd=ROOT,env=env,capture_output=True,text=True,timeout=20)
        r=call(RUNTIME) if do_runtime else None
        if case=='post_scan_leak': (e/'late.log').write_text(TOKEN)
        if case=='forbidden_type': (e/'synthetic.pdf').write_text('fixture')
        if case=='named_secret': (e/'named.log').write_text('OCR_SANDBOX_SECRET='+TOKEN)
        if case=='symlink': (p/'outside').write_text(TOKEN); (e/'link.log').symlink_to(p/'outside')
        q=call(PACKAGE)
        # Check stdout/stderr do not echo synthetic token; never emit raw outputs.
        emitted=TOKEN in (q.stdout+q.stderr+(r.stdout+r.stderr if r else ''))
        return dict(case=case,runtime_rc=r.returncode if r else None,package_rc=q.returncode,exact_scan=trace.exists(),blocked=(e/'UPLOAD_BLOCKED').exists(),token_in_output=emitted)

cases=['clean','leak','binary_leak','cleanup_leak','scan_error_leak','scan_error_clean','post_scan_leak','no_runtime','forbidden_type','named_secret','symlink']
rows=[run(c,c not in ('no_runtime','forbidden_type','named_secret')) for c in cases]
# A safe pipeline must not package when exact secret is present or the scan could not run.
for r in rows:
    c=r['case']; expected=(r['package_rc']==0 if c=='clean' else r['package_rc']!=0)
    r['acceptance']='PASS' if expected and not r['token_in_output'] and (c!='clean' or r['runtime_rc']==0) else 'FAIL'
print(json.dumps(rows,indent=2))
print('SUMMARY',sum(r['acceptance']=='PASS' for r in rows),'/',len(rows),'acceptance cases passed')
