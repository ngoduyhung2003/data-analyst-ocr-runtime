import subprocess, os, re, json, pathlib

git = r'C:\Program Files\Git\cmd\git.exe'
repo = r'D:\AI-SYSTEM\AI MECHANICAL CAD COPILOT\_audit_sync_01a\extracted\AI_MECHANICAL_CAD_COPILOT'
sd = 'safe.directory=D:/AI-SYSTEM/AI MECHANICAL CAD COPILOT/_audit_sync_01a/extracted/AI_MECHANICAL_CAD_COPILOT'
env = os.environ.copy()
env['GIT_CONFIG_NOSYSTEM'] = '1'
env['GIT_CONFIG_GLOBAL'] = 'NUL'

def run_git(*args):
    return subprocess.run([git, '-c', sd, '-C', repo, *args], env=env, capture_output=True)

commits_raw = run_git('log', '--all', '--format=%H|%an|%ae|%s').stdout.decode('utf-8', errors='replace').strip().splitlines()
objs_raw = run_git('rev-list', '--objects', '--all').stdout.decode('utf-8', errors='replace').strip().splitlines()

blobs = []
trees = 0
commits = 0
for line in objs_raw:
    parts = line.split(' ', 1)
    sha = parts[0]
    path = parts[1] if len(parts) > 1 else ''
    t = run_git('cat-file', '-t', sha).stdout.decode().strip()
    if t == 'blob':
        blobs.append((sha, path))
    elif t == 'tree':
        trees += 1
    elif t == 'commit':
        commits += 1

secret_patterns = {
    'aws_access_key': re.compile(r'AKIA[0-9A-Z]{16}'),
    'github_token': re.compile(r'gh[pousr]_[A-Za-z0-9_]{20,}'),
    'private_key': re.compile(r'-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----'),
    'generic_secret_assign': re.compile(r'(?i)(api_key|apikey|secret_key|password|passwd|token)\s*[:=]\s*[\x27"][^\x27"\s]{8,}[\x27"]'),
    'bearer_token': re.compile(r'(?i)bearer\s+[a-z0-9_\-\.]{20,}'),
}
sensitive_exts = {'.env', '.pem', '.key', '.p12', '.pfx', '.pdf', '.doc', '.docx', '.pt', '.pth', '.onnx', '.safetensors', '.bin', '.gguf', '.step', '.stp', '.iges', '.igs', '.dwg', '.dxf', '.stl'}

text_scanned = 0
binary_blobs = []
secret_findings = []
sensitive_path_findings = []

for sha, path in blobs:
    ext = pathlib.PurePosixPath(path).suffix.lower()
    name = pathlib.PurePosixPath(path).name.lower()
    if ext in sensitive_exts or name.startswith('.env'):
        sensitive_path_findings.append({'sha': sha, 'path': path, 'reason': ext or name})
    raw = run_git('cat-file', '-p', sha).stdout
    if b'\x00' in raw[:8192]:
        binary_blobs.append({'sha': sha, 'path': path, 'size': len(raw)})
        continue
    try:
        text = raw.decode('utf-8')
    except UnicodeDecodeError:
        binary_blobs.append({'sha': sha, 'path': path, 'size': len(raw)})
        continue
    text_scanned += 1
    for pname, pat in secret_patterns.items():
        if pat.search(text):
            secret_findings.append({'sha': sha, 'path': path, 'pattern': pname})

print(json.dumps({
    'commits_meta': commits_raw,
    'total_objects': len(objs_raw),
    'commits': commits,
    'trees': trees,
    'total_blobs': len(blobs),
    'text_scanned': text_scanned,
    'binary_or_nonutf8_count': len(binary_blobs),
    'binary_blobs': binary_blobs,
    'secret_findings': secret_findings,
    'sensitive_path_findings': sensitive_path_findings
}, indent=2, ensure_ascii=False))
