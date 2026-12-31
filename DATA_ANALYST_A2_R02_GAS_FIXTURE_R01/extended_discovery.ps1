$ErrorActionPreference = 'Stop'
$root = 'D:\AI-SYSTEM\DATA_ANALYST_A2_R02_GAS_FIXTURE_R01'
$c = Join-Path $root 'candidate'
$log = Join-Path $root 'extended_discovery.log'
"Extended search $(Get-Date -Format o)" | Set-Content -Encoding UTF8 $log
$names = @('Ma.gs',('M'+[char]0xe3+'.gs'),'SangLocThiTruong.gs')
foreach ($r in @('D:\',$env:USERPROFILE)) { Add-Content $log "Search root: $r"; Get-ChildItem -LiteralPath $r -File -Recurse -ErrorAction SilentlyContinue | Where-Object { $_.Name -in $names -and -not $_.FullName.StartsWith($root,[StringComparison]::OrdinalIgnoreCase) } | ForEach-Object { try { Get-FileHash -LiteralPath $_.FullName | Format-List Path,Hash | Out-String | Add-Content $log } catch { Add-Content $log "Hash error: $($_.FullName)" } } }
Add-Content $log 'Candidate manifest comparisons:'
Get-Content (Join-Path $c 'SHA256SUMS.txt') | Where-Object { $_.Trim() } | ForEach-Object { $a = $_ -split '\s+'; $actual = (Get-FileHash -LiteralPath (Join-Path $c $a[1])).Hash; Add-Content $log ($a[1] + ' ' + ($actual -eq $a[0])) }
notepad $log