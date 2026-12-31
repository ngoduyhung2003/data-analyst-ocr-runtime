<#
.SYNOPSIS
  Continuous foreground orchestration script R02.2 for AB84D R05.1 Integrated Bounded LIVE Pilot.
  Fixes missing Watcher launch by binding Antigravity sidecar `ab84d-ready-probe-once`
  (`language_server.exe` host) to `launch_operational_watcher.py <SessionDir> --allow-live-dispatch`
  with guaranteed `watcher.stop` signaling, byte-verified `sidecar.json` restoration, and PAT cleanup
  in `finally`. Preserves terminal historical sessions (e.g. `live_r05_1_pilot_01`) immutable.
  DO NOT RETRY CONSUMED SESSIONS. Requires fresh Proposal Issue, TASK_ID, SessionName, and PermitId.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [switch]$OwnerAuthorizedLiveExecution,

    [Parameter(Mandatory = $true)]
    [string]$TaskId,

    [Parameter(Mandatory = $true)]
    [int]$IssueNumber,

    [Parameter(Mandatory = $true)]
    [long]$IssueId,

    [Parameter(Mandatory = $true)]
    [string]$ExpectedBodyJson,

    [Parameter(Mandatory = $true)]
    [string]$SessionName,

    [Parameter(Mandatory = $true)]
    [string]$PermitId,

    [Parameter(Mandatory = $false)]
    [string]$OwnerAccount = 'Asus-FPT',

    [Parameter(Mandatory = $false)]
    [int]$ProposalTtlMinutes = 30,

    [Parameter(Mandatory = $true)]
    [string]$OutboxDir,

    [Parameter(Mandatory = $false)]
    [switch]$AllowOneDriveOutbox
)

$ErrorActionPreference = 'Stop'
$env:PYTHONDONTWRITEBYTECODE = '1'

if (-not $OwnerAuthorizedLiveExecution) {
    throw 'BLOCKED: Explicit -OwnerAuthorizedLiveExecution switch is required.'
}
if ($PermitId -notmatch '^PRM-[A-Z0-9]{12,32}$') {
    throw "BLOCKED: PERMIT_ID_REGEX_INVALID:$PermitId"
}

$PythonExe      = 'C:\Users\Asus-FPT\AppData\Local\Python\pythoncore-3.15-64\python.exe'
$R05Dir         = 'D:\AI-SYSTEM\AB84D_D36C3B_PROVENANCE_LAUNCH_GATE_R05_1'
$PrepAdapter    = 'D:\AI-SYSTEM\AB84D_R05_1_SESSION_PREP_R01\prepare_proposal_bound_r05_session.py'
$CutoverGen     = 'D:\AI-SYSTEM\AB84D_R05_1_CUTOVER_CLOSURE_R02_1\generate_cutover_evidence.py'
$PostCtrl       = 'D:\AI-SYSTEM\AB84D_R05_1_CUTOVER_CLOSURE_R02\run_post_controller_completion.py'
$OrchHelper     = 'D:\AI-SYSTEM\AB84D_R05_1_FOREGROUND_ORCHESTRATION_R02_2\sidecar_session_binding.py'
$WatcherScript  = Join-Path $R05Dir 'launch_operational_watcher.py'
$SidecarPath    = 'C:\Users\Asus-FPT\.gemini\config\sidecars\ab84d-ready-probe-once\sidecar.json'
$TrustedRoot    = 'D:\AI-SYSTEM\AB84D_OPERATIONAL_SESSIONS'
$SessionDir     = Join-Path $TrustedRoot $SessionName
$SidecarBackup  = Join-Path $SessionDir 'sidecar.baseline.bak.json'
$CutoverPath    = Join-Path $SessionDir 'cutover_evidence.json'
$CallbackDbPath = Join-Path $SessionDir 'callback.db'
$ManifestSha    = 'bf46c4342760d984e79b43eac2f560cce5d7074be1f2bbf095a64598724db3da'
$ExpectedPinSha = 'f0693c7a10b3e424d27231a26200a3a9ec4590ec6a11f2c76fbda9f491b3ef9e'
$ExpectedAncSha = '4cbbcf36656f8d102611214a41a2cff93b45fbc4cbadb7acc74afc9c81018cd0'

Write-Host '=== STEP 1 & 2: VOLATILE PREFLIGHT, HISTORICAL ISOLATION & PRE-REG CUTOVER GATE ==='
$pyProcs = Get-Process python* -ErrorAction SilentlyContinue
if ($pyProcs) {
    throw "BLOCKED: COMPETING_PYTHON_PROCESSES_DETECTED:$($pyProcs.Count)"
}

# Verify trusted root preserves terminal historical sessions & target session does not exist
$rootOut = & $PythonExe -B $OrchHelper verify-root `
    --trusted-root $TrustedRoot `
    --target-session-name $SessionName
if ($LASTEXITCODE -ne 0) { throw "STEP1_TRUSTED_ROOT_CHECK_FAILED:$LASTEXITCODE" }
$rootJson = ($rootOut -join "`n") | ConvertFrom-Json
if ($rootJson.target_absent -ne $true) { throw 'STEP1_TARGET_SESSION_EXISTS' }

# Verify canonical DB/Anchor/Pin & uniqueness of TaskId, IssueId, IssueNumber, PermitId
$preflightCode = @'
import hashlib, sqlite3, sys
from pathlib import Path
task_id, issue_id, issue_num, permit_id, exp_pin, exp_anc = sys.argv[1:7]
canon = Path(r'D:\AI-SYSTEM\AB84D_PROVENANCE_CANONICAL')
if hashlib.sha256((canon / 'TRUSTED_ANCHOR_PIN.json').read_bytes()).hexdigest() != exp_pin:
    raise SystemExit('TRUSTED_PIN_SHA256_MISMATCH')
if hashlib.sha256((canon / 'PROVENANCE_ANCHOR.json').read_bytes()).hexdigest() != exp_anc:
    raise SystemExit('PROVENANCE_ANCHOR_SHA256_MISMATCH')
conn = sqlite3.connect(f'file:{(canon / "provenance.db").as_posix()}?mode=ro', uri=True)
try:
    conn.execute('PRAGMA query_only = ON;')
    if str(conn.execute('PRAGMA journal_mode;').fetchone()[0]).lower() != 'wal':
        raise SystemExit('PROVENANCE_DB_NOT_WAL')
    dup_p = conn.execute('SELECT COUNT(*) FROM proposals WHERE task_id=? OR issue_id=? OR issue_number=?;', (task_id, int(issue_id), int(issue_num))).fetchone()[0]
    dup_a = conn.execute('SELECT COUNT(*) FROM admissions WHERE permit_id=?;', (permit_id,)).fetchone()[0]
    if dup_p != 0 or dup_a != 0:
        raise SystemExit('DUPLICATE_PROPOSAL_OR_PERMIT')
finally:
    conn.close()
print('{"preflight":"PASS"}')
'@
$pfOut = $preflightCode | & $PythonExe -B - $TaskId $IssueId $IssueNumber $PermitId $ExpectedPinSha $ExpectedAncSha
if ($LASTEXITCODE -ne 0) { throw "STEP1_CANONICAL_PREFLIGHT_FAILED:$LASTEXITCODE" }

# Pre-registration cutover gate (must PASS BEFORE canonical registration)
$preCutOut = & $PythonExe -B $CutoverGen `
    --pre-registration-check `
    --expected-candidate-manifest-sha256 $ManifestSha `
    --confirm-owner-cutover-approved
if ($LASTEXITCODE -ne 0) { throw "STEP2_PRE_REGISTRATION_CUTOVER_GATE_FAILED:$LASTEXITCODE" }
$preCutJson = ($preCutOut -join "`n") | ConvertFrom-Json
if ($preCutJson.status -ne 'PRE_REGISTRATION_CUTOVER_PREREQUISITES_PASS' -or $preCutJson.workspace.dual_locks_verified_free -ne $true) {
    throw 'STEP2_PRE_REGISTRATION_CUTOVER_SEMANTIC_FAILED'
}

Write-Host '=== STEP 3: CANONICAL RESERVED REGISTRATION ==='
$regCode = @'
import datetime as dt, hashlib, json, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from provenance_store_v3 import ProvenanceStoreV3
from proposal_registry import PROPOSAL_REPO_ID, canonical_digest

task_id, issue_id, issue_num, body_str, ttl_min = sys.argv[2], int(sys.argv[3]), int(sys.argv[4]), sys.argv[5], int(sys.argv[6])
body = body_str.encode('utf-8')
obj = json.loads(body_str)
if obj.get('task_id') != task_id:
    raise SystemExit('BODY_TASK_ID_MISMATCH')
pin = json.loads(Path(r'D:\AI-SYSTEM\AB84D_PROVENANCE_CANONICAL\TRUSTED_ANCHOR_PIN.json').read_text(encoding='utf-8'))
store = ProvenanceStoreV3(pin['canonical_anchor_path'], expected_anchor_sha256=pin['accepted_anchor_sha256'])
exp_utc = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=ttl_min)).strftime('%Y-%m-%dT%H:%M:%SZ')
res = store.register_proposal(
    task_id=task_id,
    repository_id=PROPOSAL_REPO_ID,
    issue_id=issue_id,
    issue_number=issue_num,
    payload_sha256=hashlib.sha256(body).hexdigest(),
    canonical_digest=canonical_digest(obj),
    expires_at=exp_utc,
)
print(json.dumps(res, sort_keys=True))
'@
$regOut = $regCode | & $PythonExe -B - $R05Dir $TaskId $IssueId $IssueNumber $ExpectedBodyJson $ProposalTtlMinutes
if ($LASTEXITCODE -ne 0) { throw "STEP3_REGISTRATION_FAILED:$LASTEXITCODE" }
$regJson = $regOut | ConvertFrom-Json
if ($regJson.state -ne 'RESERVED' -or $regJson.task_id -ne $TaskId) { throw 'STEP3_REGISTRATION_SEMANTIC_FAILED' }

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

Write-Host '=== STEP 7 & 8: SIDECAR BINDING, HIDDEN PAT & DUAL-PROCESS CONTROLLER-WATCHER LAUNCH ==='
$bindOut = & $PythonExe -B $OrchHelper bind-sidecar `
    --sidecar-path $SidecarPath `
    --backup-path $SidecarBackup `
    --python-exe $PythonExe `
    --watcher-script $WatcherScript `
    --session-dir $SessionDir
if ($LASTEXITCODE -ne 0) { throw "STEP7_SIDECAR_BIND_FAILED:$LASTEXITCODE" }
$bindJson = ($bindOut -join "`n") | ConvertFrom-Json
$baselineSidecarSha = $bindJson.baseline_sha256

$sec = Read-Host -Prompt 'Enter operational GitHub PAT (hidden)' -AsSecureString
$bstr = [IntPtr]::Zero
$launchExit = 1
try {
    $bstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($sec)
    $plain = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($bstr)
    if ([string]::IsNullOrWhiteSpace($plain)) { throw 'BLOCKED: EMPTY_OPERATIONAL_PAT' }
    $env:AB84D_GITHUB_TOKEN = $plain
    $plain = $null

    Write-Host ''
    Write-Host '[OWNER ACTION REQUIRED WITHIN 15 SECONDS OF CONTROLLER_WAITING_FOR_READY_15S]'
    Write-Host '  1. As soon as CONTROLLER_WAITING_FOR_READY_15S appears below, start sidecar'
    Write-Host '     "ab84d-ready-probe-once" in the Antigravity Dashboard.'
    Write-Host '  2. Then click back into this console window to complete interactive Owner consent.'
    Write-Host ''

    & $PythonExe -B (Join-Path $R05Dir 'launch_operational_controller.py') `
        $SessionDir $CutoverPath $OwnerAccount $PermitId $TaskId $ManifestSha
    $launchExit = $LASTEXITCODE
} finally {
    # 1. Always clear operational PAT and zero BSTR
    Remove-Item Env:\AB84D_GITHUB_TOKEN -ErrorAction SilentlyContinue
    if ($bstr -ne [IntPtr]::Zero) { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr) }
    if ($sec) { $sec.Dispose() }
    [GC]::Collect()

    # 2. Signal Watcher clean STOP via watcher.stop (never kill unrelated processes)
    if (Test-Path -LiteralPath $SessionDir) {
        & $PythonExe -B $OrchHelper signal-stop --session-dir $SessionDir | Out-Null
    }

    # 3. Always restore sidecar.json byte-for-byte from backup
    if (Test-Path -LiteralPath $SidecarBackup) {
        & $PythonExe -B $OrchHelper restore-sidecar `
            --sidecar-path $SidecarPath `
            --backup-path $SidecarBackup `
            --expected-baseline-sha256 $baselineSidecarSha | Out-Null
    }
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
