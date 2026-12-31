"""Mock-only subprocess entrypoint. Trusted launcher owns directory and journal."""
import os, sys, json, sqlite3, pathlib, hashlib, stat
from unittest.mock import patch
from cas_binding import MockAdmission, SyntheticWire, admitted_mock_binding
import registry_schema_v2 as r

def consume(path):
    # One fixed permit per pre-provisioned journal; never create on recovery.
    if not path.is_file() or path.is_symlink(): raise ValueError('JOURNAL_MISSING')
    with sqlite3.connect(path.as_uri()+'?mode=rw',uri=True,timeout=5) as db:
        db.execute('PRAGMA synchronous=FULL')
        db.execute('BEGIN IMMEDIATE')
        cur=db.execute("UPDATE permit SET consumed=1 WHERE id=1 AND consumed=0")
        if cur.rowcount!=1: raise ValueError('CONSUMED')
        db.commit()

def main():
    path=pathlib.Path(sys.argv[1]).absolute()
    mode=sys.argv[2]
    if mode not in ('success','lost_ack','crash'): raise ValueError('MODE')
    if sys.stdin.read(128)!='MOCK_REGISTRY_ONLY': raise ValueError('DENIED')
    consume(path)
    if mode=='crash': os._exit(77)
    wire=SyntheticWire(r.canonical_json(r.empty_registry_v2())+'\n')
    wire.mode='' if mode=='success' else mode
    a=MockAdmission(authorized=True,credential='MOCK_REGISTRY_ONLY')
    b=admitted_mock_binding(wire,a)
    core=r.PersistentRegistryV2(b,r.RegistryLocation('fixture/registry','sandbox','recovery/registry.json'))
    try:
        receipt=core.append_once(r.make_v2_synthetic_record(synthetic_test_id='process',observed_at='2026-12-30T00:00:00Z'))
        b.verify_readback(receipt)
        print('MOCK_READBACK_OK')
    except r.RegistryUncertain:
        print('UNCERTAIN_HOLD'); return 3
    finally: a.close()
    return 0
if __name__=='__main__':
    try:
        with patch('socket.socket',side_effect=AssertionError('NETWORK_DENIED')),patch('urllib.request.build_opener',side_effect=AssertionError('NETWORK_DENIED')):
            sys.exit(main())
    except Exception:
        print('DENIED'); sys.exit(2)
