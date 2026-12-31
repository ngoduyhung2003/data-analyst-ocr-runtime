import os, subprocess, json

git = r'C:\Program Files\Git\cmd\git.exe'
repo = 'https://github.com/ngoduyhung2003/ai-mechanical-cad-copilot.git'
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

cfg_check = subprocess.run(
    [git, 'config', '--get-all', 'credential.https://github.com.helper'],
    env=env, capture_output=True, text=True, shell=False, timeout=10
)
ls_res = subprocess.run(
    [git, 'ls-remote', '--refs', repo],
    env=env, capture_output=True, text=True, shell=False, timeout=30
)

print(json.dumps({
    'cfg_rc': cfg_check.returncode,
    'cfg_out': cfg_check.stdout.strip(),
    'ls_rc': ls_res.returncode,
    'ls_stdout': ls_res.stdout.strip(),
    'ls_stderr': ls_res.stderr.strip()
}, indent=2))
