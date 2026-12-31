$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Windows.Forms

$dashboard = 'http://localhost:3000'
$node = Join-Path $PSScriptRoot '../DATA_ANALYST_Antigravity/TOOLS/node-v24.24.0-win-x64/node.exe'
$server = Join-Path $PSScriptRoot 'server.mjs'
$configDir = Join-Path $env:LOCALAPPDATA 'DataAnalystDashboard'
$secretFile = Join-Path $configDir 'gmail-password.dpapi'

function Test-Dashboard {
    try {
        $result = Invoke-WebRequest -UseBasicParsing -Uri "$dashboard/healthz" -TimeoutSec 1
        return ($result.Content -eq 'data-analyst-local')
    } catch {
        return $false
    }
}

try {
    if (Test-Dashboard) {
        Start-Process $dashboard
        exit
    }

    if (-not (Test-Path -LiteralPath $secretFile)) {
        $form = [Windows.Forms.Form]::new()
        $form.Text = 'Data Analyst - Gmail'
        $form.ClientSize = [Drawing.Size]::new(440, 135)
        $form.StartPosition = 'CenterScreen'
        $form.FormBorderStyle = 'FixedDialog'
        $form.MaximizeBox = $false
        $form.MinimizeBox = $false

        $label = [Windows.Forms.Label]::new()
        $label.Text = 'Gmail App Password (dangngoquanghungcuc@gmail.com)'
        $label.SetBounds(16, 14, 400, 24)
        $inputBox = [Windows.Forms.TextBox]::new()
        $inputBox.UseSystemPasswordChar = $true
        $inputBox.SetBounds(16, 46, 400, 24)
        $ok = [Windows.Forms.Button]::new()
        $ok.Text = 'Save and open'
        $ok.DialogResult = 'OK'
        $ok.SetBounds(306, 86, 110, 30)
        $form.AcceptButton = $ok
        $form.Controls.AddRange(@($label, $inputBox, $ok))
        try {
            if ($form.ShowDialog() -ne 'OK') { exit }
            $value = $inputBox.Text.Replace(' ', '')
            if ($value -notmatch '^[a-zA-Z0-9]{16}$') {
                throw 'Enter the 16-character Google App Password.'
            }
            [void][IO.Directory]::CreateDirectory($configDir)
            $secure = ConvertTo-SecureString -String $value -AsPlainText -Force
            try {
                [IO.File]::WriteAllText($secretFile, (ConvertFrom-SecureString -SecureString $secure))
            } finally {
                $secure.Dispose()
                $value = $null
            }
        } finally {
            $form.Dispose()
        }
    }

    $secure = ConvertTo-SecureString -String ([IO.File]::ReadAllText($secretFile))
    try {
        $env:DATA_ANALYST_GMAIL_APP_PASSWORD = [Net.NetworkCredential]::new('', $secure).Password
        $process = Start-Process -FilePath $node -ArgumentList ('"' + $server + '"') -WindowStyle Hidden -PassThru
    } finally {
        Remove-Item Env:DATA_ANALYST_GMAIL_APP_PASSWORD -ErrorAction SilentlyContinue
        $secure.Dispose()
    }

    for ($attempt = 0; $attempt -lt 20; $attempt++) {
        if (Test-Dashboard) {
            Start-Process $dashboard
            exit
        }
        if ($process.HasExited) { break }
        Start-Sleep -Milliseconds 150
    }
    throw 'Could not start Data Analyst on localhost:3000. Close any older server using port 3000 and open Data Analyst again.'
} catch {
    [void][Windows.Forms.MessageBox]::Show($_.Exception.Message, 'Data Analyst')
    exit 1
}
