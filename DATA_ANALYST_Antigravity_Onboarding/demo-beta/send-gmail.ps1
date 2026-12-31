$ErrorActionPreference = 'Stop'
$address = 'dangngoquanghungcuc@gmail.com'
$message = [System.Net.Mail.MailMessage]::new($address, $address)
$smtp = [System.Net.Mail.SmtpClient]::new('smtp.gmail.com', 587)
try {
    if ([string]::IsNullOrWhiteSpace($env:DATA_ANALYST_GMAIL_MESSAGE)) {
        $lines = Get-Content -LiteralPath (Join-Path $PSScriptRoot 'ban-tin-mau.txt') -Encoding UTF8
        $message.Subject = ($lines[0] -split ': ', 2)[1]
        $message.Body = ($lines | Select-Object -Skip 2) -join [Environment]::NewLine
    } else {
        $message.Subject = '[DATA ANALYST] Tin nhan tu bang dieu khien'
        $message.Body = $env:DATA_ANALYST_GMAIL_MESSAGE
    }
    $message.SubjectEncoding = [Text.Encoding]::UTF8
    $message.BodyEncoding = [Text.Encoding]::UTF8
    $smtp.EnableSsl = $true
    $smtp.UseDefaultCredentials = $false
    $smtp.Credentials = [System.Net.NetworkCredential]::new($address, $env:DATA_ANALYST_GMAIL_APP_PASSWORD)
    $smtp.Timeout = 15000
    $smtp.Send($message)
} finally {
    $message.Dispose()
    $smtp.Dispose()
}
