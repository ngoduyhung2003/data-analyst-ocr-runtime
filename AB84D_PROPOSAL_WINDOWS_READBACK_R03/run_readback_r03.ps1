param(
    [Parameter(Mandatory = $false)]
    [string]$PythonExe = "C:\Users\Asus-FPT\AppData\Local\Python\pythoncore-3.15-64\python.exe"
)
$ErrorActionPreference = "Stop"
$ScriptPath = Join-Path $PSScriptRoot "readback_proposal_r03.py"
if (-not (Test-Path -LiteralPath $ScriptPath)) {
    Write-Error "MISSING_SCRIPT: $ScriptPath"
    exit 2
}

$sec = Read-Host -Prompt "Enter dedicated read-only GitHub PAT (hidden)" -AsSecureString
$bstr = [IntPtr]::Zero
$plain = $null
$proc = $null
try {
    $bstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($sec)
    $plain = [Runtime.InteropServices.Marshal]::PtrToStringAuto($bstr)
    if ([string]::IsNullOrWhiteSpace($plain)) {
        Write-Output "BLOCKED: EMPTY_PAT"
        exit 2
    }

    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = $PythonExe
    $psi.Arguments = "-B `"$ScriptPath`""
    $psi.UseShellExecute = $false
    $psi.RedirectStandardInput = $true
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    $psi.CreateNoWindow = $true

    $proc = [System.Diagnostics.Process]::Start($psi)
    $proc.StandardInput.WriteLine($plain)
    $proc.StandardInput.Close()

    $stdout = $proc.StandardOutput.ReadToEnd()
    $stderr = $proc.StandardError.ReadToEnd()
    $proc.WaitForExit()
    if ($stdout) { Write-Output $stdout.TrimEnd() }
    if ($stderr) { Write-Error $stderr.TrimEnd() }
    exit $proc.ExitCode
} finally {
    if ($bstr -ne [IntPtr]::Zero) {
        [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr)
    }
    $plain = $null
    if ($sec) { $sec.Dispose() }
    if ($proc) { $proc.Dispose() }
    [GC]::Collect()
}
