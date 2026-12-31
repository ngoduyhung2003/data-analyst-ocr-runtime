#!/usr/bin/env bash
set -euo pipefail
python3 - <<'PYVERIFY'
import hashlib, re
from pathlib import Path
root=Path('.')
allow=root/'UPLOAD_ALLOWLIST.txt'; manifest=root/'SHA256SUMS.txt'
paths=allow.read_text().splitlines()
assert len(paths)==45 and len(set(paths))==45, 'allowlist count or duplicate'
assert {'UPLOAD_ALLOWLIST.txt','SHA256SUMS.txt'} <= set(paths)
for f in paths:
    assert re.fullmatch(r'[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*',f) and not any(x in ('.','..','.git') for x in f.split('/')),f
    assert not re.search(r'(?i)(?:\.pdf|\.env(?:\..*)?|\.pem|\.key)$|secret',f),f
actual=set()
for p in root.rglob('*'):
    if p.parts[0]=='.git': continue
    assert not p.is_symlink(),f'symlink: {p}'
    if p.is_file(): actual.add(p.as_posix())
assert actual==set(paths), f'Unexpected={sorted(actual-set(paths))}; missing={sorted(set(paths)-actual)}'
entries={}
for line in manifest.read_text().splitlines():
    m=re.fullmatch(r'([0-9a-f]{64})  (.+)',line)
    assert m,line
    digest,f=m.groups();assert f not in entries,f'duplicate hash: {f}';entries[f]=digest
assert set(entries)==set(paths)-{'SHA256SUMS.txt'},'manifest scope mismatch'
for f,digest in entries.items():
    assert hashlib.sha256((root/f).read_bytes()).hexdigest()==digest,f'hash mismatch: {f}'
out=root/'ci_evidence';out.mkdir()
(out/'checked_source_hashes.txt').write_bytes(manifest.read_bytes())
(out/'source_integrity.log').write_text('SOURCE_INTEGRITY: PASS (45 allowlisted files; 44 file hashes; manifest self excluded)\n')
print((out/'source_integrity.log').read_text(),end='')
PYVERIFY
