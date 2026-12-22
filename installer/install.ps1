<#
  IMM Tools installer
  Copies IMM.extension into pyRevit's user folder and registers that folder
  in pyRevit's extension paths, so pyRevit finds it on the next load.
  Needs no internet. Run via "Install IMM.cmd".
#>
param([switch]$Silent, [switch]$WaitForRevit)

$ErrorActionPreference = 'Stop'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$src  = Join-Path $here 'IMM.extension'

function Say($t, $c = 'Gray') { Write-Host $t -ForegroundColor $c }
function Fail($t) {
    Say ""; Say "INSTALL FAILED: $t" Red
    if (-not $Silent) { Read-Host "Press Enter to close" | Out-Null }
    exit 1
}

Say ""
Say "IMM Tools installer" Yellow
if (-not (Test-Path (Join-Path $src 'IMM.tab'))) { Fail "IMM.extension was not found next to this installer. Extract the whole zip first." }
$version = (Get-Content (Join-Path $src 'VERSION') -ErrorAction SilentlyContinue | Select-Object -First 1)
if (-not $version) { $version = 'unknown' }
Say "Version to install: $version"

# 1. pyRevit must exist ------------------------------------------------------
$appdata = $env:APPDATA
$config  = Join-Path $appdata 'pyRevit\pyRevit_config.ini'
$found = @()
if (Test-Path $config) { $found += "config: $config" }
foreach ($d in @("$appdata\pyRevit-Master", "$appdata\pyRevit", "$env:ProgramData\pyRevit", "$env:ProgramFiles\pyRevit-Master")) {
    if (Test-Path (Join-Path $d 'pyrevitlib')) { $found += "install: $d" }
}
foreach ($root in @("$appdata\Autodesk\Revit\Addins", "$env:ProgramData\Autodesk\Revit\Addins")) {
    if (Test-Path $root) {
        $m = Get-ChildItem $root -Recurse -Filter 'pyRevit*.addin' -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($m) { $found += "Revit add-in: $($m.FullName)" }
    }
}
if (Get-Command pyrevit -ErrorAction SilentlyContinue) { $found += "pyrevit CLI on PATH" }
if (-not $found) {
    Fail "pyRevit was not found on this PC. Install pyRevit first (https://github.com/pyrevitlabs/pyRevit/releases), open Revit once, then run this installer again."
}
Say "pyRevit found:" Green; $found | ForEach-Object { Say "  $_" }

# 2. Revit should be closed (files in the install folder get locked) ---------
if ($WaitForRevit -and (Get-Process -Name Revit -ErrorAction SilentlyContinue)) {
    Say ""; Say "Waiting for Revit to close. The update installs by itself right after." Yellow
    while (Get-Process -Name Revit -ErrorAction SilentlyContinue) { Start-Sleep -Seconds 2 }
    Start-Sleep -Seconds 2
}
while (Get-Process -Name Revit -ErrorAction SilentlyContinue) {
    if ($Silent) { Fail "Revit is running. Close it and run again." }
    Say ""; Say "Revit is running. Close Revit, then press Enter to continue." Yellow
    Read-Host | Out-Null
}

# 3. Copy the extension ------------------------------------------------------
$userDir = Join-Path $appdata 'pyRevit\IMM'
$target  = Join-Path $userDir 'IMM.extension'
$stamp   = Get-Date -Format 'yyyyMMdd-HHmmss'
$backup  = Join-Path $userDir "_backup\IMM.extension-$stamp"
New-Item -ItemType Directory -Force -Path $userDir | Out-Null

$hadOld = Test-Path $target
if ($hadOld) {
    $oldVer = (Get-Content (Join-Path $target 'VERSION') -ErrorAction SilentlyContinue | Select-Object -First 1)
    if (-not $oldVer) { $oldVer = 'unversioned' }
    Say "Existing install found ($oldVer). Backing it up first."
    New-Item -ItemType Directory -Force -Path (Split-Path $backup) | Out-Null
    try { Move-Item -LiteralPath $target -Destination $backup }
    catch { Fail "Could not move the old install (files are locked). Close Revit and try again. Details: $($_.Exception.Message)" }
}
try {
    & robocopy $src $target /E /NFL /NDL /NJH /NJS /NP | Out-Null
    if ($LASTEXITCODE -ge 8) { throw "robocopy failed with code $LASTEXITCODE" }
    # keep the user's saved data (settings, history) from the previous install
    if ($hadOld -and (Test-Path (Join-Path $backup 'data'))) {
        & robocopy (Join-Path $backup 'data') (Join-Path $target 'data') /E /NFL /NDL /NJH /NJS /NP | Out-Null
        if ($LASTEXITCODE -ge 8) { throw "restoring data failed with code $LASTEXITCODE" }
    }
    Get-ChildItem $target -Recurse -File -Force | Unblock-File -ErrorAction SilentlyContinue
} catch {
    if (Test-Path $target) { Remove-Item $target -Recurse -Force -ErrorAction SilentlyContinue }
    if ($hadOld) { Move-Item -LiteralPath $backup -Destination $target -ErrorAction SilentlyContinue }
    Fail "Copy failed, the old install was put back. Details: $($_.Exception.Message)"
}
Say "Copied to $target" Green

# keep only the 3 newest backups
$bk = Join-Path $userDir '_backup'
if (Test-Path $bk) {
    Get-ChildItem $bk -Directory | Sort-Object Name -Descending | Select-Object -Skip 3 |
        ForEach-Object { Remove-Item $_.FullName -Recurse -Force -ErrorAction SilentlyContinue }
}

# 4. Register the folder in pyRevit's config (core / userextensions) ---------
try {
    New-Item -ItemType Directory -Force -Path (Split-Path $config) | Out-Null
    $utf8 = New-Object System.Text.UTF8Encoding($false)
    $lines = @()
    if (Test-Path $config) {
        Copy-Item $config "$config.imm-backup" -Force
        $lines = @([System.IO.File]::ReadAllLines($config))
    }
    $norm = { param($p) $p.TrimEnd('\','/').ToLowerInvariant() }
    $want = & $norm $userDir

    $coreIdx = -1; $keyIdx = -1; $inCore = $false
    for ($i = 0; $i -lt $lines.Count; $i++) {
        if ($lines[$i] -match '^\s*\[(.+?)\]\s*$') { $inCore = ($Matches[1] -eq 'core'); if ($inCore) { $coreIdx = $i } }
        elseif ($inCore -and $lines[$i] -match '^\s*userextensions\s*=') { $keyIdx = $i; break }
    }
    $list = @()
    if ($keyIdx -ge 0) {
        $raw = ($lines[$keyIdx] -split '=', 2)[1].Trim()
        # assign first: in PowerShell 5.1, @(ConvertFrom-Json ...) nests the array
        if ($raw) { $parsed = ConvertFrom-Json -InputObject $raw; $list = @($parsed) }
    }
    $already = $false
    foreach ($p in $list) { if ((& $norm $p) -eq $want) { $already = $true } }
    if (-not $already) {
        $list = @($list) + $userDir
        $newLine = 'userextensions = ' + (ConvertTo-Json -InputObject @($list) -Compress)
        if ($keyIdx -ge 0)      { $lines[$keyIdx] = $newLine }
        elseif ($coreIdx -ge 0) { $tmp = New-Object System.Collections.Generic.List[string]; $tmp.AddRange([string[]]$lines); $tmp.Insert($coreIdx + 1, $newLine); $lines = $tmp.ToArray() }
        else                    { $lines = @($lines) + '[core]' + $newLine }
        [System.IO.File]::WriteAllLines($config, [string[]]$lines, $utf8)
        Say "Registered $userDir in pyRevit's extension paths." Green
    } else {
        Say "pyRevit already looks in $userDir." Green
    }
} catch {
    Fail "Files are installed but pyRevit's config could not be updated: $($_.Exception.Message). In pyRevit settings > Custom Extension Directories, add: $userDir"
}

# 5. Verify ------------------------------------------------------------------
$ok = (Test-Path (Join-Path $target 'IMM.tab')) -and ((Get-Content $config -Raw) -match [regex]::Escape(($userDir -replace '\\','\\')))
if (-not $ok) { Fail "Verification failed: IMM.tab or the pyRevit path entry is missing." }

Say ""
Say "IMM Tools $version installed." Green
Say "Next: open Revit. The IMM tab will appear." Yellow
if (-not $Silent) { Read-Host "Press Enter to close" | Out-Null }
