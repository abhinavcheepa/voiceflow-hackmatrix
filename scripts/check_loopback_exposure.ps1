$ErrorActionPreference = "Stop"
$ports = @(5174, 8000, 8100, 8200, 5432, 5433, 6379, 6380, 9000, 9001, 9002, 9003)
$listeners = Get-NetTCPConnection -State Listen -ErrorAction SilentlyContinue |
    Where-Object { $_.LocalPort -in $ports } |
    Select-Object LocalAddress, LocalPort, OwningProcess |
    Sort-Object LocalPort, LocalAddress

if (-not $listeners) {
    Write-Host "No VoiceFlow listeners active."
    exit 0
}

$listeners | Format-Table -AutoSize
$bad = $listeners | Where-Object { $_.LocalAddress -notin @("127.0.0.1", "::1") }
if ($bad) {
    Write-Host "[FAIL] Non-loopback listener(s) detected:" -ForegroundColor Red
    $bad | Format-Table -AutoSize
    exit 1
}
Write-Host "[PASS] All active VoiceFlow listeners are strictly loopback." -ForegroundColor Green
exit 0

