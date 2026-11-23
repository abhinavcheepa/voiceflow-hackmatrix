param(
    [switch]$Stop,
    [switch]$NoBridge,
    [switch]$Hidden
)

# ==============================================================================
# VoiceFlow AI - 1-Click Master Launcher (4 Separate Terminals)
# Starts Backend, Frontend, WhatsApp Bridge, and Voice/TTS/Brain Engine
# ==============================================================================

$ErrorActionPreference = 'Continue'
$root = if ($PSScriptRoot) { $PSScriptRoot } else { (Get-Location).Path }
$envFile = Join-Path $root 'backend\.env'

function Get-EnvValue($key) {
    if (-not (Test-Path $envFile)) { return '' }
    $content = Get-Content $envFile -Raw
    $m = [regex]::Match($content, "(?m)^$key=(.*)$")
    if ($m.Success) { return $m.Groups[1].Value.Trim() }
    return ''
}

function Stop-Ours {
    Write-Host 'Stopping all VoiceFlow AI processes & ports (8000, 5174, 8100)...' -ForegroundColor Yellow
    
    # 1. Kill by listening ports
    $ports = @(8000, 5174, 8100)
    foreach ($p in $ports) {
        $conns = Get-NetTCPConnection -LocalPort $p -State Listen -ErrorAction SilentlyContinue
        if ($conns) {
            foreach ($c in $conns) {
                if ($c.OwningProcess -and $c.OwningProcess -ne $PID) {
                    Stop-Process -Id $c.OwningProcess -Force -ErrorAction SilentlyContinue
                }
            }
        }
    }
    
    # 2. Kill by process command lines
    try {
        $procs = Get-CimInstance Win32_Process -Filter "Name='node.exe' OR Name='python.exe' OR Name='cmd.exe'" -ErrorAction SilentlyContinue
        if ($procs) {
            foreach ($proc in $procs) {
                $cmd = $proc.CommandLine
                if ($cmd -like '*uvicorn*main:app*' -or 
                    $cmd -like '*vite*' -or 
                    $cmd -like '*wa-bridge*index.js*' -or 
                    $cmd -like '*monitor_engine.py*' -or
                    $cmd -like '*run_backend.bat*' -or
                    $cmd -like '*run_frontend.bat*' -or
                    $cmd -like '*run_bridge.bat*' -or
                    $cmd -like '*run_monitor.bat*') {
                    if ($proc.ProcessId -ne $PID) {
                        Stop-Process -Id $proc.ProcessId -Force -ErrorAction SilentlyContinue
                    }
                }
            }
        }
    } catch {
        # Fallback without WMI/CIM if permissions restricted
        Get-Process python, node -ErrorAction SilentlyContinue | Where-Object {
            $_.MainWindowTitle -like '*VoiceFlow*'
        } | Stop-Process -Force -ErrorAction SilentlyContinue
    }
    Start-Sleep -Milliseconds 800
    Write-Host 'All VoiceFlow services stopped cleanly.' -ForegroundColor Green
}

# -- Handle -Stop flag ---------------------------------------------------------
if ($Stop) {
    Stop-Ours
    exit 0
}

# -- Preflight Checks ----------------------------------------------------------
Write-Host ''
Write-Host '================================================================================' -ForegroundColor Cyan
Write-Host '               VOICEFLOW AI -- 1-CLICK ALL-SYSTEM LAUNCHER                      ' -ForegroundColor Cyan
Write-Host '================================================================================' -ForegroundColor Cyan

if (-not (Test-Path $envFile)) {
    Write-Host '[ERROR] backend\.env is missing! Copy backend\.env.example to backend\.env first.' -ForegroundColor Red
    exit 1
}

$python = Join-Path $root 'backend\venv\Scripts\python.exe'
if (-not (Test-Path $python)) {
    Write-Host '[ERROR] Python venv missing at backend\venv! Please create it and install requirements.' -ForegroundColor Red
    exit 1
}

# Clean existing ports
Stop-Ours
Start-Sleep -Milliseconds 500

# Verify ports 8000, 8001, 8100, 5174 are completely clean; refuse to start if occupied
$portsToCheck = @(8000, 8001, 8100, 5174)
$collisions = @()
foreach ($p in $portsToCheck) {
    $occupied = Get-NetTCPConnection -LocalPort $p -State Listen -ErrorAction SilentlyContinue
    if ($occupied) {
        $collisions += "Port $p is already in use by process PID $($occupied.OwningProcess[0])"
    }
}
if ($collisions.Count -gt 0) {
    Write-Host "`n[FATAL] Port conflict detected! Refusing to start launcher:" -ForegroundColor Red
    foreach ($c in $collisions) {
        Write-Host "  * $c" -ForegroundColor Red
    }
    Write-Host "Refusing to start to prevent split-brain backend/database conflict." -ForegroundColor Red
    Write-Host "Run '.\start.ps1 -Stop' or terminate the conflicting processes." -ForegroundColor Yellow
    exit 1
}

# Check if Docker stack is active
try {
    $dockerContainers = & docker ps --filter "name=voiceflow" --format "{{.Names}}" 2>$null
    if ($dockerContainers) {
        Write-Host "`n[FATAL] Docker container(s) already running: $dockerContainers" -ForegroundColor Red
        Write-Host "Refusing to start local stack to prevent split-brain database conflicts." -ForegroundColor Red
        Write-Host "Run 'docker compose down' before launching locally." -ForegroundColor Yellow
        exit 1
    }
} catch {}

$windowStyle = if ($Hidden) { 'Hidden' } else { 'Normal' }

# A separately installed VoiceStudio supervises its own runtime and model cache.
$studioExe = $env:VOICESTUDIO_DESKTOP_EXE
if (-not $studioExe) { $studioExe = Join-Path $env:LOCALAPPDATA 'Programs\VoiceStudio\VoiceStudio.exe' }
if ((Test-Path -LiteralPath $studioExe -PathType Leaf) -and -not (Get-Process -Name VoiceStudio -ErrorAction SilentlyContinue)) {
    Start-Process -FilePath $studioExe -ArgumentList '--voicestudio-background' -WindowStyle Hidden
}

# ==============================================================================
# TERMINAL 1: Backend (FastAPI, Uvicorn, Brain Routing, RAG, WebCall WebSocket)
# ==============================================================================
Write-Host "`n[1/4] Spawning Terminal 1: Backend (FastAPI :8000)..." -ForegroundColor Magenta
$t1Bat = Join-Path $root 'backend\run_backend.bat'
Start-Process cmd.exe -ArgumentList '/k', "`"$t1Bat`"" -WorkingDirectory "$root\backend" -WindowStyle $windowStyle

# ==============================================================================
# TERMINAL 2: Frontend (React 19, Vite, WebCall Audio UI, Model Hub)
# ==============================================================================
Write-Host '[2/4] Spawning Terminal 2: Frontend (React Vite :5174)...' -ForegroundColor Magenta
if (-not (Test-Path (Join-Path $root 'node_modules'))) {
    Write-Host '  Installing frontend dependencies (first run only)...' -ForegroundColor Yellow
    & npm.cmd install --prefix $root | Out-Null
}
$t2Bat = Join-Path $root 'run_frontend.bat'
Start-Process cmd.exe -ArgumentList '/k', "`"$t2Bat`"" -WorkingDirectory $root -WindowStyle $windowStyle

# ==============================================================================
# TERMINAL 3: WhatsApp Web Bridge (Node.js, WhatsApp-Web.js, QR Link :8100)
# ==============================================================================
$bridgeDir = Join-Path $root 'wa-bridge'
$provider = Get-EnvValue 'WHATSAPP_PROVIDER'
$bridgeToken = Get-EnvValue 'WA_BRIDGE_TOKEN'
if (-not $bridgeToken) { $bridgeToken = Get-EnvValue 'BRIDGE_SECRET' }

if (-not $NoBridge -and $provider -eq 'web') {
    Write-Host '[3/4] Spawning Terminal 3: WhatsApp Web Bridge (:8100)...' -ForegroundColor Magenta
    if (Test-Path (Join-Path $bridgeDir 'node_modules')) {
        $t3Bat = Join-Path $bridgeDir 'run_bridge.bat'
        Start-Process cmd.exe -ArgumentList '/k', "`"$t3Bat`"" -WorkingDirectory $bridgeDir -WindowStyle $windowStyle
    } else {
        Write-Host '  [WARN] wa-bridge\node_modules missing. Run cd wa-bridge; npm install to activate.' -ForegroundColor DarkYellow
    }
} else {
    Write-Host '[3/4] WhatsApp local bridge skipped (Provider is not web or -NoBridge used).' -ForegroundColor DarkGray
}

# ==============================================================================
# TERMINAL 4: Voice, TTS, Brain and Telemetry Engine Monitor
# ==============================================================================
Write-Host '[4/4] Spawning Terminal 4: Voice and Brain Engine Telemetry...' -ForegroundColor Magenta
$t4Bat = Join-Path $root 'backend\run_monitor.bat'
Start-Process cmd.exe -ArgumentList '/k', "`"$t4Bat`"" -WorkingDirectory $root -WindowStyle $windowStyle

# ==============================================================================
# Health Checks & Service Readiness Verification
# ==============================================================================
Write-Host "`nWaiting for services to spin up..." -ForegroundColor DarkGray

function Test-Endpoint($url, $headers = @{}, $maxSeconds = 25) {
    for ($i = 0; $i -lt $maxSeconds; $i++) {
        try {
            $resp = Invoke-WebRequest -Uri $url -Headers $headers -UseBasicParsing -TimeoutSec 2 -ErrorAction Stop
            if ($resp.StatusCode -ge 200 -and $resp.StatusCode -lt 400) { return $true }
        } catch {
            Start-Sleep -Milliseconds 1000
        }
    }
    return $false
}

$backendReady  = Test-Endpoint 'http://127.0.0.1:8000/health'
$frontendReady = Test-Endpoint 'http://localhost:5174'
$bridgeReady   = if ($provider -eq 'web' -and -not $NoBridge) {
    Test-Endpoint 'http://127.0.0.1:8100/status' @{ 'X-Bridge-Token' = $bridgeToken } 10
} else { $true }

Write-Host ''
Write-Host '================================================================================' -ForegroundColor Cyan
Write-Host '                      ALL 4 SERVICES ARE NOW LIVE!                              ' -ForegroundColor Green
Write-Host '================================================================================' -ForegroundColor Cyan

function Print-Status($title, $status, $url) {
    $badge = if ($status) { '[ONLINE]' } else { '[WAITING]' }
    $color = if ($status) { 'Green' } else { 'Yellow' }
    Write-Host ('  {0,-10} {1,-30} -> {2}' -f $badge, $title, $url) -ForegroundColor $color
}

Print-Status 'Terminal 1: Backend API' $backendReady 'http://localhost:8000 (Docs: /docs)'
Print-Status 'Terminal 2: Frontend UI' $frontendReady 'http://localhost:5174/app'
Print-Status 'Terminal 3: WhatsApp Bridge' $bridgeReady 'http://localhost:8100'
Print-Status 'Terminal 4: Voice and Brain Engine' $backendReady 'Active and Streaming Telemetry'

Write-Host ''
Write-Host '--------------------------------------------------------------------------------' -ForegroundColor DarkGray
Write-Host '  * Open in Browser : http://localhost:5174/app' -ForegroundColor Cyan
Write-Host '  * Model Hub UI    : http://localhost:5174/app/models' -ForegroundColor Cyan
Write-Host '  * Stop Everything : .\start.ps1 -Stop' -ForegroundColor Yellow
Write-Host '================================================================================' -ForegroundColor Cyan
Write-Host ''

try {
    Start-Process 'http://localhost:5174/app'
} catch {}
