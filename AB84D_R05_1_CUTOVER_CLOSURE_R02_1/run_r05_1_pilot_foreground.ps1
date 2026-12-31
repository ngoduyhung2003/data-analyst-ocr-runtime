<#
.SYNOPSIS
  Continuous foreground execution script R02.1 for AB84D R05.1 Integrated Bounded LIVE Pilot.
  Task: AB84D-R05-1-INTEGRATED-PILOT-R01 | Session: live_r05_1_pilot_01 | Permit: PRM-R051PILOT001
  Enforces ALL cutover prerequisites (dual locks + protective HALT contract + candidate manifest)
  BEFORE canonical RESERVED registration so prerequisite failures never consume a proposal/session.
  Zero automatic retry, zero TTL extension, fail-closed exit-code & semantic gates on every step.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [switch]$OwnerAuthorizedLiveExecution,

    [Parameter(Mandatory = $false)]
    [string]$SessionName = 'live_r05_1_pilot_01',

    [Parameter(Mandatory = $false)]
    [string]$OwnerAccount = 'Asus-FPT',

    [Parameter(Mandatory = $false)]
    [string]$PermitId = 'PRM-R051PILOT001',

    [Parameter(Mandatory = $false)]
    [int]$ProposalTtlMinutes = 30,

    [Parameter(Mandatory = $false)]
    [string]$OutboxDir = 'D:\AI-SYSTEM\AB84D_OPERATIONAL_SESSIONS\live_r05_1_pilot_01\callback_outbox',

    [Parameter(Mandatory = $false)]
    [switch]$AllowOneDriveOutbox
)

$ErrorActionPreference = 'Stop'
$env:PYTHONDONTWRITEBYTECODE = '1'

if (-not $OwnerAuthorizedLiveExecution) {
    throw 'BLOCKED: Explicit -OwnerAuthorizedLiveExecution switch is required.'
}

$PythonExe      = 'C:\Users\Asus-FPT\AppData\Local\Python\pythoncore-3.15-64\python.exe'
$R05Dir         = 'D:\AI-SYSTEM\AB84D_D36C3B_PROVENANCE_LAUNCH_GATE_R05_1'
$PrepAdapter    = 'D:\AI-SYSTEM\AB84D_R05_1_SESSION_PREP_R01\prepare_proposal_bound_r05_session.py'
$CutoverGen     = 'D:\AI-SYSTEM\AB84D_R05_1_CUTOVER_CLOSURE_R02_1\generate_cutover_evidence.py'
$PostCtrl       = 'D:\AI-SYSTEM\AB84D_R05_1_CUTOVER_CLOSURE_R02\run_post_controller_completion.py'
$TrustedRoot    = 'D:\AI-SYSTEM\AB84D_OPERATIONAL_SESSIONS'
$SessionDir     = Join-Path $TrustedRoot $SessionName
$CutoverPath    = Join-Path $SessionDir 'cutover_evidence.json'
$CallbackDbPath = Join-Path $SessionDir 'callback.db'
$TaskId         = 'AB84D-R05-1-INTEGRATED-PILOT-R01'
$ManifestSha    = 'bf46c4342760d984e79b43eac2f560cce5d7074be1f2bbf095a64598724db3da'
$ExpectedPinSha = 'f0693c7a10b3e424d27231a26200a3a9ec4590ec6a11f2c76fbda9f491b3ef9e'
$ExpectedAncSha = '4cbbcf36656f8d102611214a41a2cff93b45fbc4cbadb7acc74afc9c81018cd0'

if ($PermitId -notmatch '^PRM-[A-Z0-9]{12,32}$') {
    throw "BLOCKED: PERMIT_ID_REGEX_INVALID:$PermitId"
}

Write-Host '=== STEP 1 & 2: VOLATILE PREFLIGHT, UNIQUENESS & PRE-REGISTRATION CUTOVER GATE ==='
$pyProcs = Get-Process python* -ErrorAction SilentlyContinue
if ($pyProcs) {
    throw "BLOCKED: COMPETING_PYTHON_PROCESSES_DETECTED:$($pyProcs.Count)"
}
if (-not (Test-Path -LiteralPath $TrustedRoot -PathType Container)) {
    throw "BLOCKED: TRUSTED_ROOT_MISSING:$TrustedRoot"
}
if (Test-Path -LiteralPath $SessionDir) {
    throw "BLOCKED: SESSION_ALREADY_EXISTS_NO_RETRY:$SessionDir"
}

$preflightCode = @'
import hashlib, json, os, sqlite3, sys
from pathlib import Path
root = Path(sys.argv[1])
task_id = sys.argv[2]
exp_pin = sys.argv[3]
exp_anc = sys.argv[4]
canon = Path(r'D:\AI-SYSTEM\AB84D_PROVENANCE_CANONICAL')
st = os.lstat(root)
if root.is_symlink() or bool(getattr(st, 'st_file_attributes', 0) & 0x400):
    raise SystemExit('TRUSTED_ROOT_REPARSE_FORBIDDEN')
if list(root.iterdir()):
    raise SystemExit('TRUSTED_ROOT_NOT_EMPTY')
if hashlib.sha256((canon / 'TRUSTED_ANCHOR_PIN.json').read_bytes()).hexdigest() != exp_pin:
    raise SystemExit('TRUSTED_PIN_SHA256_MISMATCH')
if hashlib.sha256((canon / 'PROVENANCE_ANCHOR.json').read_bytes()).hexdigest() != exp_anc:
    raise SystemExit('PROVENANCE_ANCHOR_SHA256_MISMATCH')
conn = sqlite3.connect(f'file:{(canon / "provenance.db").as_posix()}?mode=ro', uri=True)
try:
    conn.execute('PRAGMA query_only = ON;')
    if str(conn.execute('PRAGMA journal_mode;').fetchone()[0]).lower() != 'wal':
        raise SystemExit('PROVENANCE_DB_NOT_WAL')
    dup = conn.execute('SELECT COUNT(*) FROM proposals WHERE task_id=? OR issue_id=7262661076 OR issue_number=2;', (task_id,)).fetchone()[0]
    if dup != 0:
        raise SystemExit('DUPLICATE_PROPOSAL_OR_ISSUE')
finally:
    conn.close()
print('{"preflight":"PASS","duplicate_check":"PASS"}')
'@
$pfOut = $preflightCode | & $PythonExe -B - $TrustedRoot $TaskId $ExpectedPinSha $ExpectedAncSha
if ($LASTEXITCODE -ne 0) { throw "STEP1_PREFLIGHT_FAILED:$LASTEXITCODE" }
$pfJson = $pfOut | ConvertFrom-Json
if ($pfJson.preflight -ne 'PASS' -or $pfJson.duplicate_check -ne 'PASS') { throw 'STEP1_PREFLIGHT_SEMANTIC_FAILED' }

# R02.1 Pre-registration cutover gate (must PASS BEFORE canonical RESERVED registration)
$preCutOut = & $PythonExe -B $CutoverGen `
    --pre-registration-check `
    --expected-candidate-manifest-sha256 $ManifestSha `
    --confirm-owner-cutover-approved
if ($LASTEXITCODE -ne 0) { throw "STEP2_PRE_REGISTRATION_CUTOVER_GATE_FAILED:$LASTEXITCODE" }
$preCutJson = ($preCutOut -join "`n") | ConvertFrom-Json
if ($preCutJson.status -ne 'PRE_REGISTRATION_CUTOVER_PREREQUISITES_PASS' -or $preCutJson.workspace.dual_locks_verified_free -ne $true) {
    throw 'STEP2_PRE_REGISTRATION_CUTOVER_SEMANTIC_FAILED'
}
Write-Host "PRE_REG_GATE_PASS: halt_status=$($preCutJson.workspace.halt_status)"

Write-Host '=== STEP 3: CANONICAL RESERVED REGISTRATION (TTL 30m) ==='
$regCode = @'
import datetime as dt, hashlib, json, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from provenance_store_v3 import ProvenanceStoreV3
from proposal_registry import PROPOSAL_REPO_ID, canonical_digest

task_id = sys.argv[2]
ttl_min = int(sys.argv[3])
body = b'{"task_id":"AB84D-R05-1-INTEGRATED-PILOT-R01","operation":"echo_ping","synthetic":true,"live_authorized":false,"dispatch_authorized":false}'
obj = json.loads(body.decode('utf-8'))
pin = json.loads(Path(r'D:\AI-SYSTEM\AB84D_PROVENANCE_CANONICAL\TRUSTED_ANCHOR_PIN.json').read_text(encoding='utf-8'))
store = ProvenanceStoreV3(pin['canonical_anchor_path'], expected_anchor_sha256=pin['accepted_anchor_sha256'])
exp_utc = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=ttl_min)).strftime('%Y-%m-%dT%H:%M:%SZ')
res = store.register_proposal(
    task_id=task_id,
    repository_id=PROPOSAL_REPO_ID,
    issue_id=7262661076,
    issue_number=2,
    payload_sha256=hashlib.sha256(body).hexdigest(),
    canonical_digest=canonical_digest(obj),
    expires_at=exp_utc,
)
print(json.dumps(res, sort_keys=True))
'@
$regOut = $regCode | & $PythonExe -B - $R05Dir $TaskId $ProposalTtlMinutes
if ($LASTEXITCODE -ne 0) { throw "STEP3_REGISTRATION_FAILED:$LASTEXITCODE" }
$regJson = $regOut | ConvertFrom-Json
if ($regJson.state -ne 'RESERVED' -or $regJson.task_id -ne $TaskId) { throw 'STEP3_REGISTRATION_SEMANTIC_FAILED' }
Write-Host "REGISTERED: proposal_id=$($regJson.proposal_id) state=$($regJson.state)"

Write-Host '=== STEP 4 & 5: PROPOSAL-BOUND SESSION PREP (10m PLAN TTL STARTS NOW) ==='
$prepOut = & $PythonExe -B $PrepAdapter `
    --session-dir $SessionDir `
    --proposal-task-id $TaskId `
    --expected-candidate-manifest-sha256 $ManifestSha
if ($LASTEXITCODE -ne 0) { throw "STEP4_SESSION_PREP_FAILED:$LASTEXITCODE" }
$prepJson = ($prepOut -join "`n") | ConvertFrom-Json
if ($prepJson.status -ne 'READY_NO_DISPATCH' -or $null -ne $prepJson.permit -or $prepJson.live_authorized -ne $false -or $prepJson.binding_256.Length -ne 64) {
    throw 'STEP5_READY_NO_DISPATCH_VERIFICATION_FAILED'
}
Write-Host "SESSION_READY: session_id=$($prepJson.session_id) expires_at=$($prepJson.expires_at)"

Write-Host '=== STEP 6: FRESH CUTOVER EVIDENCE GENERATION ==='
$cutOut = & $PythonExe -B $CutoverGen `
    --session-dir $SessionDir `
    --expected-candidate-manifest-sha256 $ManifestSha `
    --confirm-owner-cutover-approved
if ($LASTEXITCODE -ne 0) { throw "STEP6_CUTOVER_GEN_FAILED:$LASTEXITCODE" }
$cutJson = ($cutOut -join "`n") | ConvertFrom-Json
if ($cutJson.status -ne 'CUTOVER_EVIDENCE_GENERATED' -or $cutJson.cutover_evidence.session_id -ne $prepJson.session_id) {
    throw 'STEP6_CUTOVER_SEMANTIC_FAILED'
}
Write-Host "CUTOVER_READY: sha256=$($cutJson.output_sha256)"

Write-Host '=== STEP 7 & 8: FOREGROUND HIDDEN PAT & R05.1 INTERACTIVE LAUNCH ==='
$sec = Read-Host -Prompt 'Enter operational GitHub PAT (hidden)' -AsSecureString
$bstr = [IntPtr]::Zero
$launchExit = 1
try {
    $bstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($sec)
    $plain = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($bstr)
    if ([string]::IsNullOrWhiteSpace($plain)) { throw 'BLOCKED: EMPTY_OPERATIONAL_PAT' }
    $env:AB84D_GITHUB_TOKEN = $plain
    $plain = $null

    & $PythonExe -B (Join-Path $R05Dir 'launch_operational_controller.py') `
        $SessionDir $CutoverPath $OwnerAccount $PermitId $TaskId $ManifestSha
    $launchExit = $LASTEXITCODE
} finally {
    Remove-Item Env:\AB84D_GITHUB_TOKEN -ErrorAction SilentlyContinue
    if ($bstr -ne [IntPtr]::Zero) { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr) }
    if ($sec) { $sec.Dispose() }
    [GC]::Collect()
}
if ($launchExit -ne 0) { throw "STEP8_LAUNCH_FAILED:$launchExit" }

Write-Host '=== STEP 9: POST-CONTROLLER RECONCILIATION & CALLBACK PUBLICATION ==='
$postArgs = @(
    '-B', $PostCtrl,
    '--session-dir', $SessionDir,
    '--proposal-task-id', $TaskId,
    '--callback-db-path', $CallbackDbPath,
    '--outbox-dir', $OutboxDir
)
if ($AllowOneDriveOutbox) { $postArgs += '--allow-onedrive-outbox' }
$postOut = & $PythonExe @postArgs
if ($LASTEXITCODE -ne 0) { throw "STEP9_POST_CONTROLLER_FAILED:$LASTEXITCODE" }
$postJson = ($postOut -join "`n") | ConvertFrom-Json
if ($postJson.status -ne 'POST_CONTROLLER_COMPLETE_VERIFIED' -or $postJson.publication.sidecar_ends_with_lf -ne $true) {
    throw 'STEP9_POST_CONTROLLER_SEMANTIC_FAILED'
}

Write-Host '=== STEP 10: FINAL QUIESCENCE CHECK ==='
if (Test-Path Env:\AB84D_GITHUB_TOKEN) { throw 'STEP10_PAT_ENV_NOT_CLEARED' }
$lingering = Get-Process python* -ErrorAction SilentlyContinue
if ($lingering) { throw "STEP10_LINGERING_PYTHON_PROCESSES:$($lingering.Count)" }

Write-Host "PILOT_COMPLETE_VERIFIED: session_id=$($postJson.session_id) ack_id=$($postJson.publication.ack_id) envelope_sha256=$($postJson.publication.envelope_sha256)"
exit 0
