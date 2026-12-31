import os, subprocess, hashlib, pathlib, json

git = r'C:\Program Files\Git\cmd\git.exe'
gh = r'C:\Program Files\GitHub CLI\gh.exe'
zip_path = pathlib.Path(r'D:\AI-SYSTEM\AI MECHANICAL CAD COPILOT\AI_MECHANICAL_CAD_COPILOT_REPO.zip')
repo_dir = r'D:\AI-SYSTEM\AI MECHANICAL CAD COPILOT\_audit_sync_01a\extracted\AI_MECHANICAL_CAD_COPILOT'
sd = 'safe.directory=D:/AI-SYSTEM/AI MECHANICAL CAD COPILOT/_audit_sync_01a/extracted/AI_MECHANICAL_CAD_COPILOT'
remote_url = 'https://github.com/ngoduyhung2003/ai-mechanical-cad-copilot.git'

env = os.environ.copy()
for k in ['GIT_ASKPASS', 'SSH_ASKPASS', 'GIT_TRACE', 'GIT_CURL_VERBOSE', 'GIT_TRACE_PACKET']:
    env.pop(k, None)
env['GIT_CONFIG_COUNT'] = '2'
env['GIT_CONFIG_KEY_0'] = 'credential.helper'
env['GIT_CONFIG_VALUE_0'] = ''
env['GIT_CONFIG_KEY_1'] = 'credential.https://github.com.helper'
env['GIT_CONFIG_VALUE_1'] = "!'C:/Program Files/GitHub CLI/gh.exe' auth git-credential"
env['GIT_TERMINAL_PROMPT'] = '0'
env['GH_PROMPT_DISABLED'] = '1'

def run_git(*args, use_cwd=True, timeout=30):
    cmd = [git, '-c', sd]
    if use_cwd:
        cmd += ['-C', repo_dir]
    cmd += list(args)
    return subprocess.run(cmd, env=env, capture_output=True, text=True, shell=False, timeout=timeout)

def run_gh(*args, timeout=30):
    return subprocess.run([gh, *args], capture_output=True, text=True, shell=False, timeout=timeout)

# 1. Final Preflight
zip_bytes = zip_path.read_bytes()
zip_sha_before = hashlib.sha256(zip_bytes).hexdigest()
head_res = run_git('rev-parse', 'HEAD')
branch_res = run_git('symbolic-ref', '--short', 'HEAD')
log_res = run_git('log', '--format=%H', '-n', '5')
status_res = run_git('status', '--porcelain')
gh_user = run_gh('api', '--hostname', 'github.com', 'user', '--jq', '.login')
gh_repo = run_gh('api', '--hostname', 'github.com', 'repos/ngoduyhung2003/ai-mechanical-cad-copilot', '--jq', '{id, node_id, private, full_name}')
ls_pre = run_git('ls-remote', '--refs', remote_url, use_cwd=False)

preflight_ok = (
    len(zip_bytes) == 353789
    and zip_sha_before == 'e4ac85de73c5dc19499f53bcf864187b8f6005735e5b891619310caacb546483'
    and head_res.stdout.strip() == '9cabdfa44c9f49f6f0fc5a1e57a3c5d4af7ea557'
    and branch_res.stdout.strip() == 'master'
    and log_res.stdout.strip().splitlines() == ['9cabdfa44c9f49f6f0fc5a1e57a3c5d4af7ea557', 'b044c5b7d59f9b7f0d9099aa12ae8a76902e5d32']
    and status_res.stdout.strip() == ''
    and 'GH_TOKEN' not in os.environ
    and 'GITHUB_TOKEN' not in os.environ
    and gh_user.stdout.strip() == 'ngoduyhung2003'
    and ls_pre.returncode == 0
    and ls_pre.stdout.strip() == ''
)

result = {
    'preflight_ok': preflight_ok,
    'zip_size_before': len(zip_bytes),
    'zip_sha_before': zip_sha_before,
    'local_head': head_res.stdout.strip(),
    'local_branch': branch_res.stdout.strip(),
    'local_commits': log_res.stdout.strip().splitlines(),
    'local_status': status_res.stdout.strip(),
    'gh_user': gh_user.stdout.strip(),
    'gh_repo_pre': gh_repo.stdout.strip(),
    'ls_pre_rc': ls_pre.returncode,
    'ls_pre_out': ls_pre.stdout.strip(),
}

if not preflight_ok:
    print(json.dumps(result, indent=2))
    raise SystemExit(1)

# 2. Controlled Push (exactly once)
push_res = run_git(
    'push', '--porcelain', '--no-follow-tags', '--recurse-submodules=no',
    remote_url, 'refs/heads/master:refs/heads/master',
    timeout=60
)
result['push_rc'] = push_res.returncode
result['push_stdout'] = push_res.stdout.strip()
result['push_stderr'] = push_res.stderr.strip()

# 3. Post-Push Readback
ls_post = run_git('ls-remote', '--refs', remote_url, use_cwd=False)
gh_repo_post = run_gh('api', '--hostname', 'github.com', 'repos/ngoduyhung2003/ai-mechanical-cad-copilot', '--jq', '{id, node_id, private, default_branch, full_name}')
gh_commits_post = run_gh('api', '--hostname', 'github.com', 'repos/ngoduyhung2003/ai-mechanical-cad-copilot/commits', '--jq', '[.[] | {sha: .sha, message: .commit.message}]')
zip_sha_after = hashlib.sha256(zip_path.read_bytes()).hexdigest()

result['ls_post_rc'] = ls_post.returncode
result['ls_post_out'] = ls_post.stdout.strip()
result['gh_repo_post'] = gh_repo_post.stdout.strip()
result['gh_commits_post'] = gh_commits_post.stdout.strip()
result['zip_sha_after'] = zip_sha_after

print(json.dumps(result, indent=2))
