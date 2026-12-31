#!/usr/bin/env python3
"""Controlled GitHub sync for CAD-M1.3-GW-SEC-01-R05 (Phases 2-5)."""
import base64
import hashlib
import json
import os
import pathlib
import re
import shutil
import subprocess
import time
import zipfile
from datetime import datetime, timezone

GIT = r"C:\Program Files\Git\cmd\git.exe"
REPO_SLUG = "ngoduyhung2003/ai-mechanical-cad-copilot"
REPO_URL = f"https://github.com/{REPO_SLUG}.git"
EXPECTED_PARENT_HEAD = "9cabdfa44c9f49f6f0fc5a1e57a3c5d4af7ea557"
EXPECTED_BASE_SHA = "e4ac85de73c5dc19499f53bcf864187b8f6005735e5b891619310caacb546483"
EXPECTED_CAND_SHA = "6a3b65484081f4017a573e322c223b6e3b8921c9251add8d3f5bdf658ae4c70e"
EXPECTED_EV_SHA = "2be42b328a85536d33cd8b6c0375eb9dad7b057fc21119bab7187c97153cae5f"

ALLOWLIST = [
    "mechcad/local_gateway.py",
    "mechcad/ollama_lab.py",
    "tests/test_gateway.py",
    "tests/test_ollama_resilience.py",
    "tests/test_gateway_security.py",
    "docs/SECURITY.md",
]
COMMIT_MSG = "CAD-M1.3-GW-SEC-01-R05: Harden local gateway completion contract"

ROOT_WS = pathlib.Path(r"D:\AI-SYSTEM\AI MECHANICAL CAD COPILOT")
BASE_ZIP = ROOT_WS / "AI_MECHANICAL_CAD_COPILOT_REPO.zip"
CAND_ZIP = ROOT_WS / "_gw_sec_01_r05" / "CAD_M1.3_GW_SEC_01_R05_CANDIDATE.zip"
EV_ZIP = ROOT_WS / "_gw_sec_01_r05" / "CAD_M1.3_GW_SEC_01_R05_EVIDENCE.zip"

SYNC_DIR = ROOT_WS / "_gw_sec_01_r05_sync"
EV_DIR = SYNC_DIR / "evidence"
if SYNC_DIR.exists():
    def _rm_ro(func, path, _exc):
        os.chmod(path, 0o700)
        func(path)
    shutil.rmtree(SYNC_DIR, onexc=_rm_ro)
EV_DIR.mkdir(parents=True, exist_ok=True)

git_env = os.environ.copy()
git_env["GIT_CONFIG_NOSYSTEM"] = "1"
git_env["GIT_CONFIG_GLOBAL"] = "NUL"
git_env["GIT_TERMINAL_PROMPT"] = "0"

cmd_records = []


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def sha256_file(p: pathlib.Path) -> str:
    return sha256_bytes(p.read_bytes())


def run_cmd(step: str, args: list[str], cwd: pathlib.Path | None = None, *, redact: bool = False):
    start_utc = datetime.now(timezone.utc).isoformat()
    t0 = time.monotonic()
    p = subprocess.run(args, cwd=str(cwd) if cwd else None, env=git_env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
    dur = round(time.monotonic() - t0, 3)
    end_utc = datetime.now(timezone.utc).isoformat()
    safe_args = [a if not a.startswith("https://") else REPO_URL for a in args]
    cmd_records.append({
        "step": step,
        "args": safe_args,
        "start_utc": start_utc,
        "end_utc": end_utc,
        "duration_s": dur,
        "exit_code": p.returncode,
    })
    return p


def run_git(repo: pathlib.Path, step: str, *git_args, scoped_auth: bool = False):
    base = [GIT, "-c", f"safe.directory={repo.as_posix()}", "-c", "core.autocrlf=false"]
    if scoped_auth:
        base += ["-c", "credential.helper=", "-c", "credential.helper=!gh auth git-credential"]
    base += ["-C", str(repo), *git_args]
    return run_cmd(step, base)


def main():
    # Phase 2: Verify source ZIPs & extract isolated baseline
    base_sha = sha256_file(BASE_ZIP)
    cand_sha = sha256_file(CAND_ZIP)
    ev_sha = sha256_file(EV_ZIP)
    assert base_sha == EXPECTED_BASE_SHA, f"Baseline SHA mismatch: {base_sha}"
    assert cand_sha == EXPECTED_CAND_SHA, f"Candidate SHA mismatch: {cand_sha}"
    assert ev_sha == EXPECTED_EV_SHA, f"Evidence SHA mismatch: {ev_sha}"

    repo_parent = SYNC_DIR / "repo"
    repo_parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(BASE_ZIP) as zb:
        zb.extractall(repo_parent)
    repo = repo_parent / "AI_MECHANICAL_CAD_COPILOT"

    head_r = run_git(repo, "verify_baseline_head", "rev-parse", "HEAD")
    branch_r = run_git(repo, "verify_baseline_branch", "branch", "--show-current")
    status_r = run_git(repo, "verify_baseline_status", "status", "--short")
    assert head_r.returncode == 0 and head_r.stdout.strip() == EXPECTED_PARENT_HEAD
    assert branch_r.returncode == 0 and branch_r.stdout.strip() == "master"
    assert status_r.returncode == 0 and status_r.stdout.strip() == ""

    # Apply SECURITY_PATCH.diff from R05 Evidence
    with zipfile.ZipFile(CAND_ZIP) as zc, zipfile.ZipFile(EV_ZIP) as ze:
        manifest = json.loads(zc.read("CANDIDATE_MANIFEST.json").decode("utf-8"))
        diff_bytes = ze.read("SECURITY_PATCH.diff")
        diff_path = SYNC_DIR / "SECURITY_PATCH.diff"
        diff_path.write_bytes(diff_bytes)

        ap = run_git(repo, "apply_patch", "apply", "--whitespace=nowarn", str(diff_path))
        assert ap.returncode == 0, f"git apply failed: {ap.stderr}"

        # Verify 6/6 byte-for-byte match with Candidate ZIP
        for rel in ALLOWLIST:
            assert sha256_bytes(zc.read(rel)) == sha256_file(repo / rel), f"Applied mismatch: {rel}"

        # Verify git status only has the 6 allowlist files
        st_after = run_git(repo, "status_after_apply", "status", "--porcelain")
        changed_paths = sorted(line[3:] for line in st_after.stdout.splitlines() if line.strip())
        assert changed_paths == sorted(ALLOWLIST), f"Unexpected status: {changed_paths}"

        # Secret scan
        pats = [
            ("github_pat", re.compile(r"gh[pousr]_[A-Za-z0-9_]{20,}")),
            ("aws_key", re.compile(r"AKIA[0-9A-Z]{16}")),
            ("private_key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
        ]
        secret_hits = []
        for rel in ALLOWLIST:
            txt = (repo / rel).read_text(encoding="utf-8", errors="replace")
            for pname, pat in pats:
                if pat.search(txt):
                    secret_hits.append({"path": rel, "pattern": pname})
        assert len(secret_hits) == 0, f"Secret hits found: {secret_hits}"

        # Phase 3: Controlled single commit
        add_r = run_git(repo, "stage_allowlist", "add", "--", *ALLOWLIST)
        assert add_r.returncode == 0, add_r.stderr

        # Verify staged blobs match Candidate ZIP 6/6
        staged_hashes = {}
        for rel in ALLOWLIST:
            blob_r = subprocess.run(
                [GIT, "-c", f"safe.directory={repo.as_posix()}", "-C", str(repo), "show", f":{rel}"],
                env=git_env, capture_output=True, timeout=15
            )
            assert blob_r.returncode == 0
            b_sha = sha256_bytes(blob_r.stdout)
            c_sha = sha256_bytes(zc.read(rel))
            assert b_sha == c_sha, f"Staged blob mismatch for {rel}: {b_sha} != {c_sha}"
            staged_hashes[rel] = b_sha

        cm_r = run_git(
            repo,
            "create_commit",
            "-c", "user.name=ngoduyhung2003",
            "-c", "user.email=ngoduyhung2003@users.noreply.github.com",
            "commit", "-m", COMMIT_MSG,
        )
        assert cm_r.returncode == 0, cm_r.stderr

        local_sha = run_git(repo, "get_commit_sha", "rev-parse", "HEAD").stdout.strip()
        parent_sha = run_git(repo, "get_parent_sha", "rev-parse", "HEAD^").stdout.strip()
        tree_sha = run_git(repo, "get_tree_sha", "rev-parse", "HEAD^{tree}").stdout.strip()
        assert parent_sha == EXPECTED_PARENT_HEAD
        clean_r = run_git(repo, "verify_clean_after_commit", "status", "--short")
        assert clean_r.stdout.strip() == ""

        # Phase 4: Pre-push remote verification & single push
        pre_ref = run_cmd("pre_push_remote_head", ["gh", "api", f"repos/{REPO_SLUG}/git/ref/heads/master", "--jq", ".object.sha"])
        assert pre_ref.returncode == 0 and pre_ref.stdout.strip() == EXPECTED_PARENT_HEAD, f"Remote HEAD changed: {pre_ref.stdout}"
        pre_vis = run_cmd("pre_push_visibility", ["gh", "repo", "view", REPO_SLUG, "--json", "isPrivate,name,defaultBranchRef"])
        assert pre_vis.returncode == 0
        vis_obj = json.loads(pre_vis.stdout)
        assert vis_obj["isPrivate"] is True

        # Add remote in isolated repo only and push once
        run_git(repo, "add_origin", "remote", "add", "origin", REPO_URL)
        push_r = run_git(repo, "push_master", "push", "origin", "master:master", scoped_auth=True)
        push_out = (push_r.stdout + "\n" + push_r.stderr).strip()
        assert push_r.returncode == 0, f"Push failed (rc={push_r.returncode}): {push_out}"

        # Phase 5: Independent remote readback via gh api
        post_ref = run_cmd("post_push_remote_head", ["gh", "api", f"repos/{REPO_SLUG}/git/ref/heads/master", "--jq", ".object.sha"])
        assert post_ref.returncode == 0
        remote_head = post_ref.stdout.strip()
        assert remote_head == local_sha, f"Remote HEAD {remote_head} != local {local_sha}"

        commit_api = run_cmd("post_push_commit_api", ["gh", "api", f"repos/{REPO_SLUG}/commits/{remote_head}"])
        assert commit_api.returncode == 0
        commit_json = json.loads(commit_api.stdout)
        remote_parents = [p["sha"] for p in commit_json["parents"]]
        remote_files = sorted(f["filename"] for f in commit_json["files"])
        assert remote_parents == [EXPECTED_PARENT_HEAD], f"Remote parents mismatch: {remote_parents}"
        assert remote_files == sorted(ALLOWLIST), f"Remote files mismatch: {remote_files}"

        remote_file_checks = []
        for rel in ALLOWLIST:
            raw_api = run_cmd(f"readback_{rel}", ["gh", "api", f"repos/{REPO_SLUG}/contents/{rel}?ref={remote_head}"])
            assert raw_api.returncode == 0
            content_b64 = json.loads(raw_api.stdout)["content"]
            remote_bytes = base64.b64decode(content_b64)
            r_sha = sha256_bytes(remote_bytes)
            c_sha = sha256_bytes(zc.read(rel))
            assert r_sha == c_sha, f"Remote byte mismatch for {rel}: {r_sha} != {c_sha}"
            remote_file_checks.append({
                "path": rel,
                "candidate_sha256": c_sha,
                "remote_sha256": r_sha,
                "exact_match": r_sha == c_sha,
            })

    # Write evidence files
    (EV_DIR / "SYNC_SUMMARY.json").write_text(json.dumps({
        "task_id": "CAD-M1.3-GW-SEC-01-CONTROLLED-SYNC",
        "repository": REPO_SLUG,
        "repository_id": 1479030574,
        "visibility": "Private",
        "branch": "master",
        "source_zip_sha256": {"baseline": base_sha, "candidate": cand_sha, "evidence": ev_sha},
        "local_commit_sha": local_sha,
        "parent_sha": parent_sha,
        "tree_sha": tree_sha,
        "push_exit_code": push_r.returncode,
        "push_output_sanitized": push_out,
        "remote_head_readback": remote_head,
        "remote_files": remote_files,
        "remote_file_checks": remote_file_checks,
        "staged_hashes": staged_hashes,
        "secret_scan_hits": len(secret_hits),
        "workflows_present": False,
        "commands": cmd_records,
        "final_gate": "PASS_CONTROLLED_SYNC",
    }, indent=2, ensure_ascii=False), encoding="utf-8", newline="\n")

    sums = []
    for p in sorted(EV_DIR.iterdir()):
        if p.is_file() and p.name != "SHA256SUMS.txt":
            sums.append(f"{sha256_file(p)}  {p.name}")
    (EV_DIR / "SHA256SUMS.txt").write_text("\n".join(sums) + "\n", encoding="utf-8", newline="\n")

    ev_zip_out = SYNC_DIR / "CAD_M1.3_GW_SEC_01_R05_SYNC_EVIDENCE.zip"
    with zipfile.ZipFile(ev_zip_out, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for p in sorted(EV_DIR.iterdir()):
            if p.is_file():
                zf.write(p, arcname=p.name)

    print(json.dumps({
        "local_commit_sha": local_sha,
        "parent_sha": parent_sha,
        "tree_sha": tree_sha,
        "remote_head": remote_head,
        "remote_readback_match": f"{sum(1 for c in remote_file_checks if c['exact_match'])}/{len(remote_file_checks)}",
        "sync_evidence_zip": str(ev_zip_out),
        "sync_evidence_size": ev_zip_out.stat().st_size,
        "sync_evidence_sha256": sha256_file(ev_zip_out),
        "final_gate": "PASS_CONTROLLED_SYNC",
    }, indent=2))


if __name__ == "__main__":
    main()
