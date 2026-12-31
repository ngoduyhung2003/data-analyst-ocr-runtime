$ErrorActionPreference = 'Stop'
$node = Join-Path $PSScriptRoot '../DATA_ANALYST_Antigravity/TOOLS/node-v24.24.0-win-x64/node.exe'
$password = Read-Host 'Gmail App Password (dangngoquanghungcuc@gmail.com)' -AsSecureString
if ($password.Length -eq 0) { throw 'An app password is required.' }
try {
    $credential = [System.Net.NetworkCredential]::new('', $password)
    $env:DATA_ANALYST_GMAIL_APP_PASSWORD = $credential.Password
    & $node (Join-Path $PSScriptRoot 'server.mjs')
} finally {
    Remove-Item Env:DATA_ANALYST_GMAIL_APP_PASSWORD -ErrorAction SilentlyContinue
    $password.Dispose()
}
