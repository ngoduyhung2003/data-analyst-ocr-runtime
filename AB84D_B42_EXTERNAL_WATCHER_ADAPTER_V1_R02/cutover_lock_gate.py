"""Exclusive cooperative cutover lease on the TWO existing AB84 locks.
No task/process/config modification, no credential or network access. No CLI.
Not a LIVE permit. Use only after Owner-approved stop of the old processes.
Do not use this module while the existing service is running. No fallback lock.
"""
import os
from contextlib import contextmanager, ExitStack
from pathlib import Path
from plan_protocol import need, Invalid
from owner_review import local_sources, local_slot
from https_rehearsal import utc_text

LOCKS=('state/AB7_slot_recycle.lock','state/AB74_runtime_service/watch.lock')

@contextmanager
def existing_lock(path):
    p=Path(path)
    need(p.is_file() and not p.is_symlink() and p.resolve()==p.absolute(),'LOCK_MISSING_OR_ALIAS')
    with p.open('r+b') as f:
        before=os.fstat(f.fileno())
        need(os.path.samestat(before,p.stat()),'LOCK_REPLACED')
        if os.name=='nt':
            import msvcrt
            need(before.st_size>=1,'WINDOWS_LOCK_BYTE_MISSING')
            f.seek(0)
            try:msvcrt.locking(f.fileno(),msvcrt.LK_NBLCK,1)
            except OSError:raise Invalid('LEGACY_LOCK_BUSY') from None
        else:
            import fcntl
            try:fcntl.flock(f.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
            except OSError:raise Invalid('LEGACY_LOCK_BUSY') from None
        try:
            need(os.path.samestat(before,p.stat()),'LOCK_REPLACED')
            def check():
                need(not p.is_symlink() and os.path.samestat(before,p.stat()),'LOCK_REPLACED')
            yield check
        finally:
            if os.name=='nt':
                f.seek(0);msvcrt.locking(f.fileno(),msvcrt.LK_UNLCK,1)
            else:fcntl.flock(f.fileno(),fcntl.LOCK_UN)

@contextmanager
def dual_lease(workspace,check_checkpoint):
    """Hold both locks in the old prepare() order. Callback must be read-only.
    A failed second acquisition releases the first; no lock file is created.
    Yield a check callable for the caller to recheck identities and checkpoint.
    Does not stop Scheduler/Watcher, verify process state, or grant permission.
    """
    root=Path(workspace).absolute()
    need(root.is_dir() and root.resolve()==root and not root.is_symlink(),'WORKSPACE_ALIAS')
    with ExitStack() as stack:
        checks=[stack.enter_context(existing_lock(root/rel)) for rel in LOCKS]
        def recheck():
            for f in checks:f()
            check_checkpoint()
        recheck();yield recheck

@contextmanager
def windows_cutover_lease(root,*,verify_quiescence):
    """Production-intended integration primitive; no standalone execution.
    A future trusted local controller must verify stopped Scheduler, old Python
    and Watcher processes, no in-flight conversation, rollback readiness, and
    Owner approval. Caller-supplied check is not proof of identity or consent.
    Existing local checkpoint rules are intentionally strict (#16).
    """
    need(os.name=='nt','WINDOWS_ONLY')
    root=Path(root).absolute()
    need(root==Path('D:/AI-SYSTEM').absolute(),'ROOT_SCOPE')
    def check():
        verify_quiescence();local_sources(root);local_slot(root,utc_text())
    with dual_lease(root/'AI_AGENT_BRIDGE_AB1_1A',check) as lease:
        yield lease
