"""M4 CI-only synthetic probe, not production instrumentation or VEX evidence by itself.
No secrets, network or real PDFs. Never print raw /proc maps, cmdline, or env.
A missing observation is inconclusive, not a claim of absence.
"""
import ctypes
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import tokenize
from importlib.metadata import distribution
from pathlib import Path

SQLITE_RE = re.compile(r'(?:libsqlite3[^/\s]*\.so(?:\.[^/\s]+)?|_sqlite3[^/\s]*\.so(?:\.[^/\s]+)?)', re.I)


def status_fields(text):
    fields = dict(line.split(':', 1) for line in text.splitlines() if ':' in line)
    uid = [int(x) for x in fields['Uid'].split()]
    nnp = int(fields['NoNewPrivs'].strip())
    if len(uid) != 4 or nnp not in (0, 1):
        raise ValueError('invalid status')
    return {'uid': uid, 'nnp': nnp}


def proc_status(pid='self'):
    return status_fields(Path(f'/proc/{pid}/status').read_text())


def sqlite_maps(text):
    # Only inspect path fields; never retain addresses or unrelated paths.
    paths = [line.split(None, 5)[5] for line in text.splitlines() if len(line.split(None, 5)) == 6]
    return sorted({Path(p.removesuffix(' (deleted)')).name for p in paths if SQLITE_RE.search(p)})


def prctl_get(option):
    libc = ctypes.CDLL(None, use_errno=True)
    fn = libc.prctl
    fn.argtypes = [ctypes.c_int] + [ctypes.c_ulong] * 4
    fn.restype = ctypes.c_int
    value = fn(option, 0, 0, 0, 0)
    if value < 0:
        raise OSError(ctypes.get_errno(), 'prctl get failed')
    return value


def fstab_review(text):
    risky, malformed = 0, 0
    for line in text.splitlines():
        line = line.split('#', 1)[0].strip()
        if not line:
            continue
        cols = line.split()
        if len(cols) < 4:
            malformed += 1
            continue
        if any(o.lower() in {'user', 'users', 'owner', 'group'} or o.lower().startswith('x-mount.') for o in cols[3].split(',')):
            risky += 1
    return {'risky_entries': risky, 'malformed_entries': malformed}


def file_hash(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def inventory(root):
    if not root.is_dir() or root.is_symlink():
        raise ValueError('inventory root absent or symlink')
    result = []
    for p in sorted(root.rglob('*')):
        mode = p.lstat().st_mode
        if stat.S_ISDIR(mode):
            continue
        if not stat.S_ISREG(mode):
            raise ValueError('nonregular inventory member')
        result.append({'name': p.relative_to(root).as_posix(), 'bytes': p.stat().st_size, 'sha256': file_hash(p)})
    if not result:
        raise ValueError('empty inventory')
    return result


def static_review(root):
    # Broad lexical triage, not a proof of all indirect/native call paths.
    pattern = re.compile(r'sqlite3|libsqlite|\bapsw\b', re.I)
    files, hits = 0, []
    for p in sorted(root.rglob('*.py')):
        if p.is_symlink():
            raise ValueError('unexpected source symlink')
        with tokenize.open(p) as source_file:
            source = source_file.read()
        files += 1
        lines = [i for i, line in enumerate(source.splitlines(), 1) if pattern.search(line)]
        if lines:
            hits.append({'name': p.relative_to(root).as_posix(), 'lines': lines})
    return {'files_read': files, 'matches': hits}


def record_sample(pid, entry, role):
    # Processes can exit between reads. Only successful samples count.
    try:
        before = proc_status(pid)
        maps = Path(f'/proc/{pid}/maps').read_text()
        after = proc_status(pid)
        if before != after or not maps.strip() or role_of(pid) != role:
            return
    except (OSError, ValueError, KeyError):
        return
    entry['samples'] += 1
    entry['uid_nnp_ok'] &= before == {'uid': [10001]*4, 'nnp': 1}
    entry['sqlite_mapped'] = sorted(set(entry['sqlite_mapped']) | set(sqlite_maps(maps)))


def role_of(pid):
    try:
        args = Path(f'/proc/{pid}/cmdline').read_bytes().split(b'\0')
        exe = Path(os.readlink(f'/proc/{pid}/exe')).name
    except OSError:
        return None
    if exe.startswith('python') and len(args) > 1 and args[1] == b'/app/page_ocr.py':
        return 'page_ocr'
    if exe == 'tesseract' and b'tsv' in args and any(x.endswith(b'/render.png') for x in args):
        return 'tesseract_ocr'
    return None


def observe_page(app, fixture, out):
    entries = {n: {'samples': 0, 'uid_nnp_ok': True, 'sqlite_mapped': []} for n in ('page_ocr', 'tesseract_ocr')}
    proc = subprocess.Popen([sys.executable, '/app/page_ocr.py', str(fixture), '1', str(out)],
                            env=app.CHILD_ENV, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            start_new_session=True, cwd=fixture.parent)
    deadline = time.monotonic() + 90
    try:
        while proc.poll() is None:
            if time.monotonic() >= deadline:
                raise TimeoutError('synthetic page probe deadline')
            candidates = [proc.pid]
            try:
                candidates += [int(p) for p in Path(f'/proc/{proc.pid}/task/{proc.pid}/children').read_text().split()]
            except (OSError, ValueError):
                pass
            for pid in candidates:
                role = role_of(pid)
                if role:
                    record_sample(pid, entries[role], role)
            time.sleep(0.01)
        if proc.returncode:
            raise RuntimeError('synthetic page failed')
        result = json.loads((out/'result.json').read_text())
        if result.get('pdf_sha256') != file_hash(fixture) or result.get('page') != 1 or not result.get('tsv_sha256'):
            raise RuntimeError('synthetic OCR evidence mismatch')
        if result.get('verification') != 'NOT_PERFORMED':
            raise RuntimeError('unexpected verification')
        for entry in entries.values():
            entry['status'] = 'OBSERVED' if entry['samples'] else 'NOT_OBSERVED'
            if not entry['samples']:
                entry['uid_nnp_ok'] = None
        return entries
    finally:
        # Own private session; never kill a reused process group after successful exit.
        if proc.poll() is None:
            import signal
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            proc.wait(timeout=10)


def sqlite_compile_probe():
    # Separate exec so intentionally loading libsqlite3 cannot contaminate app/page observations.
    code = '''import ctypes,json
lib=ctypes.CDLL('libsqlite3.so.0')
lib.sqlite3_compileoption_used.argtypes=[ctypes.c_char_p]
lib.sqlite3_compileoption_used.restype=ctypes.c_int
lib.sqlite3_libversion.restype=ctypes.c_char_p
print(json.dumps({'version':lib.sqlite3_libversion().decode('ascii'),**{k:bool(lib.sqlite3_compileoption_used(k.encode())) for k in ('ENABLE_FTS5','ENABLE_SESSION')}}))'''
    return json.loads(subprocess.check_output([sys.executable, '-c', code], timeout=10, text=True))


def main():
    report = {'scope': 'CI_SYNTHETIC_APP_FUNCTION_AND_REAL_PAGE_EXEC_NOT_RENDER', 'status': 'PARTIAL', 'stage': 'admission'}
    try:
        # The probe starts with no app secret, no real job, and no Docker NNP flag.
        if os.getuid() != 10001 or 'OCR_SANDBOX_SECRET' in os.environ:
            raise RuntimeError('invalid probe environment')
        sys.path.insert(0, '/app')
        import app
        from test_container_http_synthetic import generate_synthetic_pdf
        report['before'] = proc_status()
        report['dumpable_before'] = prctl_get(3)
        if report['before'] != {'uid': [10001]*4, 'nnp': 0} or prctl_get(39) != 0:
            raise RuntimeError('NNP baseline confounded or invalid UID')
        report['stage'] = 'app_prctl_transition'
        app.protect_parent()
        report['after'] = proc_status()
        report['dumpable_after'] = prctl_get(3)
        if report['after'] != {'uid': [10001]*4, 'nnp': 1} or prctl_get(39) != 1 or report['dumpable_after'] != 0:
            raise RuntimeError('app protection check failed')
        report['app_function_sqlite_mapped'] = sqlite_maps(Path('/proc/self/maps').read_text())
        # This is a build-time check of regular files in the final rootfs, not a full live mount scan.
        report['stage'] = 'rootfs_record_fstab'
        report['setid_build_record'] = Path('/usr/share/licenses/m4-setid-check.txt').read_text().strip()
        if report['setid_build_record'] != 'BUILD_ROOTFS_SETID_REGULAR_FILES=0':
            raise RuntimeError('missing build rootfs check')
        report['fstab'] = fstab_review(Path('/etc/fstab').read_text())
        report['ghostscript_present'] = shutil.which('gs') is not None
        report['stage'] = 'native_inventory'
        site = Path(distribution('Pillow').locate_file('')).resolve()
        report['pillow_libs'] = inventory(site/'pillow.libs')
        # Record actual wheel SBOM files when present; absence is explicit, not silently skipped.
        sbom_roots = sorted(site.glob('pillow-*.dist-info/sboms'))
        report['pillow_sboms'] = [{'root': p.parent.name, 'files': inventory(p)} for p in sbom_roots]
        pdfium = site/'pypdfium2_raw'
        report['pdfium_binary'] = {'sha256': file_hash(pdfium/'libpdfium.so'), 'bytes': (pdfium/'libpdfium.so').stat().st_size}
        report['pdfium_version_metadata'] = json.loads((pdfium/'version.json').read_text())
        report['stage'] = 'static_review'
        report['static_app'] = static_review(Path('/app'))
        report['static_site_packages'] = static_review(site)
        report['stage'] = 'synthetic_page_observation'
        with tempfile.TemporaryDirectory(prefix='m4-synthetic-') as d:
            root = Path(d)
            fixture = root/'synthetic.pdf'
            generate_synthetic_pdf(fixture)
            report['page_processes'] = observe_page(app, fixture, root/'out')
        report['stage'] = 'sqlite_compile_options'
        report['sqlite_compile_options_separate_process'] = sqlite_compile_probe()
        report['stage'] = 'adjudication'
        if report['ghostscript_present'] or any(report['fstab'].values()):
            raise RuntimeError('unexpected fstab or Ghostscript')
        if report['app_function_sqlite_mapped'] or any(e['status'] != 'OBSERVED' or not e['uid_nnp_ok'] or e['sqlite_mapped'] for e in report['page_processes'].values()):
            raise RuntimeError('missing process observation or SQLite mapping needs review')
        report['status'] = 'PASS_PROBE_SCOPE_ONLY'
        report['stage'] = 'complete'
    except Exception as exc:
        # Do not print arbitrary exception values, environment or file contents.
        report['error_type'] = type(exc).__name__
    print(json.dumps(report, sort_keys=True, indent=2))
    return 0 if report['status'] == 'PASS_PROBE_SCOPE_ONLY' else 1


if __name__ == '__main__':
    sys.exit(main())
