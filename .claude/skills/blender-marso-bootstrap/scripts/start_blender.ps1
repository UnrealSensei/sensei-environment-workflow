<#
Opens Blender for this project, ready for agent work, and reports the result as SessionStart hook JSON.

  * Blender MCP already answering on localhost:9876  -> nothing to do.
  * An environment is set (-Environment, else "active_environment" in the config):
      .blend files in environments/<id>/blend/        -> opens one (config "blend_file", else the only one,
                                                        else the newest that is not a checkpoint copy).
      no .blend yet                                   -> starts Blender, runs "new_file_setup" and saves
                                                        environments/<id>/blend/<id>_v001.blend.
  * No environment set                                -> opens "blend_file" or a .blend in the project root;
                                                        otherwise starts Blender with an unsaved scene.
  * The file is already open in a Blender without MCP -> does not open a second copy; reports it instead.

The in-Blender part (blender_bootstrap.py) enables the MCP and Marso extensions, starts the MCP server,
saves Marso's cache/downloads folders and, when "marso_relay" is true, connects Marso Agents.

Settings live in .claude/blender-bootstrap.json (all optional):
  { "active_environment": "<env-id>", "new_file_setup": "sensei/scripts/blender/setup_scene.py",
    "blend_file": "<path relative to project>", "blender_exe": "<path to blender.exe>",
    "marso_relay": true, "wait_seconds": 45 }

Usage: start_blender.ps1 [-ProjectDir <path>] [-Environment <env-id>] [-DryRun] [-StatusOnly]
  -Environment  the environments/<env-id> folder to open; overrides "active_environment" for this run (use it when
                the user names the environment to work on)
  -StatusOnly   report whether Blender/MCP is running and which file is open, never launch (the SessionStart hook
                uses this: Blender is not opened when a session starts)
#>
param(
    [string]$ProjectDir = $env:CLAUDE_PROJECT_DIR,
    [string]$Environment = '',
    [int]$Port = 9876,
    [switch]$DryRun,
    [switch]$StatusOnly
)

$ErrorActionPreference = 'Stop'
$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
if (-not $ProjectDir) { $ProjectDir = (Resolve-Path (Join-Path $scriptDir '..\..\..\..')).Path }

function Out-Hook([string]$message) {
    # SessionStart: systemMessage is shown to the user, additionalContext goes to Claude.
    $obj = @{ systemMessage = $message
              hookSpecificOutput = @{ hookEventName = 'SessionStart'; additionalContext = "Blender bootstrap: $message" } }
    $obj | ConvertTo-Json -Compress -Depth 4
    exit 0
}

function Test-McpPort {
    $client = New-Object System.Net.Sockets.TcpClient
    try {
        $async = $client.BeginConnect('127.0.0.1', $Port, $null, $null)
        if ($async.AsyncWaitHandle.WaitOne(400) -and $client.Connected) { $client.EndConnect($async); return $true }
        return $false
    } catch { return $false } finally { $client.Close() }
}

# ---- settings ----
$cfg = @{}
$cfgPath = Join-Path $ProjectDir '.claude\blender-bootstrap.json'
if (Test-Path $cfgPath) {
    (Get-Content $cfgPath -Raw | ConvertFrom-Json).PSObject.Properties | ForEach-Object { $cfg[$_.Name] = $_.Value }
}
$relay = if ($cfg.ContainsKey('marso_relay')) { [bool]$cfg['marso_relay'] } else { $true }
$waitSeconds = if ($cfg.ContainsKey('wait_seconds')) { [int]$cfg['wait_seconds'] } else { 45 }

# ---- which .blend ----
# Project layout: with an environment set (-Environment, else "active_environment"), files live in
# environments/<id>/blend/ and a missing file is created as <id>_v001.blend. Without one, only an explicit
# "blend_file" or a .blend in the project root is opened; otherwise Blender starts with an unsaved scene
# (no file is created).
$envId = if ($Environment) { $Environment } else { $cfg['active_environment'] }
$searchDir = $ProjectDir
if ($envId) { $searchDir = Join-Path $ProjectDir "environments\$envId\blend" }

$blend = $null
if ($cfg['blend_file']) {
    $candidate = Join-Path $ProjectDir $cfg['blend_file']
    if (Test-Path $candidate) { $blend = (Resolve-Path $candidate).Path }
}
if (-not $blend -and (Test-Path -LiteralPath $searchDir)) {
    $files = @(Get-ChildItem -LiteralPath $searchDir -File | Where-Object { $_.Extension -eq '.blend' })
    if ($files.Count -eq 1) {
        $blend = $files[0].FullName
    } elseif ($files.Count -gt 1) {
        $main = @($files | Where-Object { $_.BaseName -notmatch '(?i)(untextured|prepatch|checkpoint|backup|_bak|_old)' })
        if ($main.Count -eq 0) { $main = $files }
        $blend = ($main | Sort-Object LastWriteTime -Descending | Select-Object -First 1).FullName
    }
}
$create = $null
if (-not $blend -and $envId) {
    if (-not $DryRun) { New-Item -ItemType Directory -Force -Path $searchDir | Out-Null }
    $create = Join-Path $searchDir "${envId}_v001.blend"
}
$setupScript = $null
if ($create -and $cfg['new_file_setup']) {
    $candidate = Join-Path $ProjectDir $cfg['new_file_setup']
    if (Test-Path $candidate) { $setupScript = (Resolve-Path $candidate).Path }
}
$target = if ($blend) { $blend } elseif ($create) { $create } else { $null }

# ---- already running? ----
if (Test-McpPort) {
    $open = Get-Process blender -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowTitle } |
            Select-Object -First 1 -ExpandProperty MainWindowTitle
    Out-Hook "Blender MCP already running on port $Port ($open)."
}
$leaf = if ($target) { Split-Path -Leaf $target } else { $null }
$sameFile = if ($leaf) { Get-Process blender -ErrorAction SilentlyContinue |
            Where-Object { $_.MainWindowTitle -like "*$leaf*" } | Select-Object -First 1 } else { $null }
if ($sameFile) {
    Out-Hook "$leaf is already open in Blender (pid $($sameFile.Id)) but the MCP server is not answering on port $Port. Start it there: Edit > Preferences > Add-ons > MCP > Start MCP Bridge Server."
}
if ($StatusOnly) {
    $would = if ($leaf) { "it would open $leaf" } else { 'no environment set: name one or set active_environment in .claude/blender-bootstrap.json' }
    Out-Hook "Blender is not running (not opened at session start, by design). When a task needs Blender, run the blender-marso-bootstrap skill ($would)."
}

# ---- which Blender ----
$exe = $cfg['blender_exe']
if (-not $exe -or -not (Test-Path $exe)) {
    $exe = Get-ChildItem 'C:\Program Files\Blender Foundation' -Directory -ErrorAction SilentlyContinue |
           Where-Object { $_.Name -match 'Blender (\d+)\.(\d+)' -and (Test-Path (Join-Path $_.FullName 'blender.exe')) } |
           Sort-Object { [version]($_.Name -replace '^Blender\s+', '') } -Descending |
           Select-Object -First 1 | ForEach-Object { Join-Path $_.FullName 'blender.exe' }
}
if (-not $exe) { Out-Hook 'No Blender install found under C:\Program Files\Blender Foundation; set "blender_exe" in .claude\blender-bootstrap.json.' }

# ---- launch ----
$bootstrap = Join-Path $scriptDir 'blender_bootstrap.py'
$status = Join-Path $env:TEMP ("blender_bootstrap_{0}.json" -f ([guid]::NewGuid().ToString('N').Substring(0, 8)))
$argList = @()
if ($blend) { $argList += "`"$blend`"" }
$argList += @('--python', "`"$bootstrap`"", '--', '--status', "`"$status`"")
if ($create) { $argList += @('--create', "`"$create`"") }
if ($setupScript) { $argList += @('--setup', "`"$setupScript`"") }
if ($relay) { $argList += '--relay' }

if ($DryRun) {
    Out-Hook ("DRY RUN: would start `"$exe`" " + ($argList -join ' '))
}

Start-Process -FilePath $exe -ArgumentList $argList -WorkingDirectory $ProjectDir | Out-Null

$deadline = (Get-Date).AddSeconds($waitSeconds)
while ((Get-Date) -lt $deadline) {
    if ((Test-Path $status) -and (Test-McpPort)) { break }
    Start-Sleep -Milliseconds 750
}
$report = $null
if (Test-Path $status) { $report = Get-Content $status -Raw | ConvertFrom-Json; Remove-Item $status -Force }
$action = if ($create) { "created and opened $leaf" } elseif ($leaf) { "opened $leaf" } else { 'started with an unsaved scene (no active_environment set)' }
if (-not (Test-McpPort)) {
    Out-Hook "Started Blender ($action) but the MCP server is not answering on port $Port yet; check Blender's MCP add-on."
}
$errs = if ($report -and $report.errors) { ' Problems: ' + ($report.errors -join '; ') } else { '' }
Out-Hook "Blender ready: $action, MCP on port $Port, Marso enabled$(if ($relay) { ' and connecting to Marso Agents' }).$errs"
