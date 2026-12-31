"""AB7.1: local Windows credential enrollment and read-only health check.
No AI, no subprocess, no token in argv/env/files/logs. Fixed private repo only.
Run as the Owner, in a normal interactive Windows console, not from an AI agent.
"""
import argparse
import ctypes as C
from ctypes import wintypes as W
import getpass
import json
import os
import re
import sys
import urllib.error
import urllib.request
import warnings

TARGET = 'AI_AGENT_BRIDGE_LOCAL/github/ngoduyhung2003/ai-agent-bridge-queue'
REPO = 'ngoduyhung2003/ai-agent-bridge-queue'
URL = 'https://api.github.com/repos/' + REPO
CRED_TYPE_GENERIC = 1
CRED_PERSIST_LOCAL_MACHINE = 2
ERROR_NOT_FOUND = 1168
MAX_BLOB = 2560
MAX_RESPONSE = 262144

class Blocked(Exception):
    pass

class Credential(C.Structure):
    _fields_ = [('Flags', W.DWORD), ('Type', W.DWORD),
                ('TargetName', W.LPWSTR), ('Comment', W.LPWSTR),
                ('LastWritten', W.FILETIME), ('CredentialBlobSize', W.DWORD),
                ('CredentialBlob', C.POINTER(C.c_ubyte)), ('Persist', W.DWORD),
                ('AttributeCount', W.DWORD), ('Attributes', C.c_void_p),
                ('TargetAlias', W.LPWSTR), ('UserName', W.LPWSTR)]


def validate_token(token):
    if not isinstance(token, str) or not re.fullmatch(r'github_pat_[A-Za-z0-9_]{20,500}', token):
        raise Blocked('INVALID_PAT_FORMAT')
    return token


class WindowsVault:
    def __init__(self):
        if os.name != 'nt':
            raise Blocked('WINDOWS_ONLY')
        self.api = C.WinDLL('Advapi32.dll', use_last_error=True)
        self.api.CredReadW.argtypes = [W.LPCWSTR, W.DWORD, W.DWORD, C.POINTER(C.POINTER(Credential))]
        self.api.CredReadW.restype = W.BOOL
        self.api.CredWriteW.argtypes = [C.POINTER(Credential), W.DWORD]
        self.api.CredWriteW.restype = W.BOOL
        self.api.CredDeleteW.argtypes = [W.LPCWSTR, W.DWORD, W.DWORD]
        self.api.CredDeleteW.restype = W.BOOL
        self.api.CredFree.argtypes = [C.c_void_p]
        self.api.CredFree.restype = None

    def read(self):
        ptr = C.POINTER(Credential)()
        if not self.api.CredReadW(TARGET, CRED_TYPE_GENERIC, 0, C.byref(ptr)):
            if C.get_last_error() == ERROR_NOT_FOUND:
                return None
            raise Blocked('VAULT_READ_FAILED')
        try:
            item = ptr.contents
            if item.Type != CRED_TYPE_GENERIC or item.TargetName != TARGET or not item.CredentialBlob or not 0 < item.CredentialBlobSize <= MAX_BLOB:
                raise Blocked('VAULT_INVALID_ENTRY')
            try:
                return validate_token(C.string_at(item.CredentialBlob, item.CredentialBlobSize).decode('ascii'))
            except UnicodeError:
                raise Blocked('VAULT_INVALID_ENTRY') from None
        finally:
            self.api.CredFree(C.cast(ptr, C.c_void_p))

    def write(self, token):
        raw = validate_token(token).encode('ascii')
        buf = (C.c_ubyte * len(raw)).from_buffer_copy(raw)
        try:
            item = Credential()
            item.Type = CRED_TYPE_GENERIC
            item.TargetName = TARGET
            item.Comment = 'Agent Bridge GitHub PAT; owner-approved private queue only'
            item.CredentialBlobSize = len(raw)
            item.CredentialBlob = C.cast(buf, C.POINTER(C.c_ubyte))
            item.Persist = CRED_PERSIST_LOCAL_MACHINE
            item.UserName = 'ngoduyhung2003'
            if not self.api.CredWriteW(C.byref(item), 0):
                raise Blocked('VAULT_WRITE_FAILED')
        finally:
            C.memset(buf, 0, len(raw))

    def delete(self):
        if self.api.CredDeleteW(TARGET, CRED_TYPE_GENERIC, 0):
            return True
        if C.get_last_error() == ERROR_NOT_FOUND:
            return False
        raise Blocked('VAULT_DELETE_FAILED')


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def verify_repo(token, opener=None):
    token = validate_token(token)
    # Fixed HTTPS URL, no redirect or inherited proxy settings, read-only request.
    opener = opener or urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    req = urllib.request.Request(URL, method='GET', headers={
        'Accept': 'application/vnd.github+json',
        'X-GitHub-Api-Version': '2022-11-28',
        'User-Agent': 'agent-bridge-ab7-credential/1.0',
        'Authorization': 'Bearer ' + token})
    try:
        with opener.open(req, timeout=15) as response:
            if response.status != 200:
                raise Blocked('GITHUB_UNEXPECTED_STATUS')
            body = response.read(MAX_RESPONSE + 1)
        if len(body) > MAX_RESPONSE:
            raise Blocked('GITHUB_RESPONSE_TOO_LARGE')
        data = json.loads(body)
    except urllib.error.HTTPError as exc:
        # Do not print response, request, headers, or error reason.
        code = exc.code
        exc.close()
        raise Blocked('GITHUB_HTTP_' + str(int(code))) from None
    except (urllib.error.URLError, OSError, TimeoutError):
        raise Blocked('GITHUB_CONNECTION_FAILED') from None
    except (ValueError, UnicodeError):
        raise Blocked('GITHUB_INVALID_RESPONSE') from None
    if (not isinstance(data, dict) or data.get('full_name') != REPO
            or data.get('private') is not True or data.get('id') != 1476547815):
        raise Blocked('GITHUB_WRONG_REPOSITORY')


def hidden_input():
    # getpass fallback can echo on unsupported consoles; abort instead.
    if not sys.stdin.isatty():
        raise Blocked('INTERACTIVE_CONSOLE_REQUIRED')
    with warnings.catch_warnings():
        warnings.simplefilter('error', getpass.GetPassWarning)
        return validate_token(getpass.getpass('GitHub PAT (hidden): '))


def enroll(vault, prompt=hidden_input, verify=verify_repo):
    if vault.read() is not None:
        raise Blocked('ENTRY_ALREADY_EXISTS_USE_CHECK')
    token = prompt()
    verify(token)  # no storage of invalid/unauthorized PAT
    vault.write(token)
    if vault.read() != token:
        raise Blocked('VAULT_ROUNDTRIP_FAILED')


def check(vault, verify=verify_repo):
    token = vault.read()
    if token is None:
        raise Blocked('VAULT_ENTRY_MISSING')
    verify(token)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('action', choices=['enroll', 'check', 'forget'])
    args = p.parse_args(argv)
    try:
        vault = WindowsVault()
        if args.action == 'enroll':
            enroll(vault)
            print('GITHUB_READ: PASS\nCREDENTIAL_STORED: PASS\nVAULT_ROUNDTRIP: PASS', flush=True)
        elif args.action == 'check':
            check(vault)
            print('CREDENTIAL_READ: PASS\nGITHUB_READ: PASS\nNO_PROMPT: PASS', flush=True)
        else:
            print('CREDENTIAL_REMOVED' if vault.delete() else 'CREDENTIAL_NOT_FOUND', flush=True)
        return 0
    except Blocked as exc:
        print('BLOCKED:', exc.args[0], flush=True)
        return 3
    except (KeyboardInterrupt, EOFError, getpass.GetPassWarning):
        print('BLOCKED: INPUT_CANCELLED_OR_UNSAFE_CONSOLE', flush=True)
        return 3
    except Exception:
        print('BLOCKED: UNEXPECTED_LOCAL_ERROR', flush=True)
        return 3

if __name__ == '__main__':
    sys.exit(main())
