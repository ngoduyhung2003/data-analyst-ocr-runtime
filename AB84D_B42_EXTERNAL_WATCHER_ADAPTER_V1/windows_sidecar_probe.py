"""Read-only Windows diagnostic for the newly identified Sidecar integration gap.
No credential read, network, agentapi invocation, changes, or process stop.
Reports only booleans/counts; never prints Sidecar metadata or secret values.
"""
import json, os, shutil, sys
from pathlib import Path
from owner_review import local_sources, local_slot, windows_context
from https_rehearsal import utc_text
from plan_protocol import need
from metered_legacy_slot import slot
from cutover_lock_gate import LOCKS
import AB21_WATCH_ONCE_V3 as verifier

def read_small(p):
    need(p.is_file() and not p.is_symlink() and p.stat().st_size<=262144,'CONFIG_MISSING_OR_OVERSIZE')
    return json.loads(p.read_text(encoding='utf-8-sig'))

def sidecar_summary(cfg):
    need(type(cfg) is dict,'SIDECAR_SCHEMA')
    args=cfg.get('args')
    need(type(args) is list and all(type(x) is str for x in args),'SIDECAR_ARGS')
    return {'LEGACY_RUNTIME_ARG':any('ab84_loop_service.py' in x.casefold() for x in args),
            'WATCH_MODE_ARG':any(x.casefold()=='watch' for x in args),
            'COMMAND_FIELD_PRESENT':'command' in cfg,'ARG_COUNT':len(args)}

def project_summary(project_dir,root):
    need(project_dir.is_dir(),'PROJECT_METADATA_DIR')
    verifier.SIDECAR=slot.SIDECAR
    verifier.GRANTS={f'read_file({root}/{slot.RULE})',f'read_file({root}/{slot.IN})',f'write_file({root}/{slot.OUT})'}
    items=list(project_dir.glob('*.json'));need(len(items)<=1000,'METADATA_SCAN_LIMIT')
    matched=verified=unreadable=0
    for p in items:
        try:data=read_small(p)
        except Exception:unreadable+=1;continue
        if type(data) is not dict or type(data.get('sidecar')) is not dict or data['sidecar'].get('sidecarId')!=slot.SIDECAR:continue
        matched+=1
        try:verifier.verify_runtime_project(p.stem,project_dir);verified+=1
        except Exception:pass
    return {'SIDECAR_PROJECT_COUNT':matched,'EXACT_GRANTS_COUNT':verified,'UNREADABLE_METADATA_COUNT':unreadable}

def main():
    try:
        need(os.name=='nt' and len(sys.argv)==1,'WINDOWS_ONLY')
        windows_context();root=Path('D:/AI-SYSTEM');ws=root/'AI_AGENT_BRIDGE_AB1_1A';local_sources(root);local_slot(root,utc_text());slot.rules_ok(ws)
        home=Path.home()/'.gemini'/'config'
        for k,v in sidecar_summary(read_small(home/'sidecars'/slot.SIDECAR/'sidecar.json')).items():print(k+':',v)
        for k,v in project_summary(home/'projects',ws).items():print(k+':',v)
        print('EXISTING_LOCK_FILES:',sum((ws/r).is_file() and not (ws/r).is_symlink() and (ws/r).stat().st_size>=1 for r in LOCKS))
        print('AGENTAPI_ON_CONSOLE_PATH:',shutil.which('agentapi') is not None)
        print('CONSOLE_HAS_SIDECAR_CONTEXT:',all(bool(os.environ.get(k)) for k in ('ANTIGRAVITY_PROJECT_ID','ANTIGRAVITY_LS_ADDRESS','ANTIGRAVITY_CSRF_TOKEN')))
        print('SOURCE_AND_OLD_CHECKPOINT: PASS\nSIDECAR_PROBE: COMPLETE (not a dispatch test)');return 0
    except Exception as e:
        print('SIDECAR_PROBE: BLOCKED;',type(e).__name__);return 3
    finally:print('GITHUB_REQUESTS: 0\nAI_DISPATCH: 0\nLIVE_AUTHORIZATION: DISABLED')

if __name__=='__main__':sys.exit(main())
