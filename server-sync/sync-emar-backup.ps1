# Hourly pull of MAR / resident-profile ZIP or PDF exports.
# Calls ..\ocr\pdf_to_ocr.py, writes eMAR JSON atomically, and keeps 7 days of backups.
param(
  [string]$ConfigPath = ""
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
if (-not $ConfigPath) { $ConfigPath = Join-Path $root "config.json" }
if (-not (Test-Path -LiteralPath $ConfigPath)) {
  $ConfigPath = Join-Path $root "config.example.json"
}
$config = Get-Content -LiteralPath $ConfigPath -Raw | ConvertFrom-Json

function Resolve-ConfigPath([string]$value) {
  if ([string]::IsNullOrWhiteSpace($value)) { return $value }
  if ([System.IO.Path]::IsPathRooted($value) -or $value.StartsWith("\\")) { return $value }
  return [System.IO.Path]::GetFullPath((Join-Path $root $value))
}

$sourcePath = Resolve-ConfigPath ([string]$config.sourcePath)
$outputJson = Resolve-ConfigPath ([string]$config.outputJson)
$backupDir = Resolve-ConfigPath ([string]$config.backupDir)
$workDir = Resolve-ConfigPath ([string]$config.workDir)
$ocrScript = Resolve-ConfigPath ([string]$config.ocrScript)
$python = [string]$config.python
if (-not $python) { $python = "python" }
$retentionDays = 7
if ($config.retentionDays) { $retentionDays = [int]$config.retentionDays }

if (-not (Test-Path -LiteralPath $sourcePath)) {
  Write-Host "Source folder was not found: $sourcePath"
  exit 1
}
if (-not (Test-Path -LiteralPath $ocrScript)) {
  Write-Host "OCR script was not found: $ocrScript"
  exit 1
}

New-Item -ItemType Directory -Force -Path $workDir | Out-Null
New-Item -ItemType Directory -Force -Path $backupDir | Out-Null
$ocrOut = Join-Path $workDir "ocr-output"
New-Item -ItemType Directory -Force -Path $ocrOut | Out-Null

$files = @(Get-ChildItem -LiteralPath $sourcePath -File | Where-Object { $_.Extension -match '^\.(pdf|zip)$' } | Sort-Object LastWriteTime)
if (-not $files.Count) {
  Write-Host "No PDF or ZIP files found in $sourcePath"
  exit 0
}

foreach ($file in $files) {
  & $python $ocrScript $file.FullName --out-dir $ocrOut
  if ($LASTEXITCODE -ne 0) {
    Write-Host "OCR/parse failed for $($file.Name)"
    exit $LASTEXITCODE
  }
}

$parsedFiles = @(Get-ChildItem -LiteralPath $ocrOut -Filter "*-emar.json" -File | Sort-Object LastWriteTime)
if (-not $parsedFiles.Count) {
  Write-Host "OCR finished but no parsed JSON was produced."
  exit 1
}

function Read-Json([string]$path) {
  if (-not (Test-Path -LiteralPath $path)) { return $null }
  try { return (Get-Content -LiteralPath $path -Raw | ConvertFrom-Json) } catch { return $null }
}

$merged = Read-Json $outputJson
if (-not $merged) {
  $merged = [pscustomobject]@{
    app = "local-emar"
    version = 1
    settings = @{ dueBeforeMinutes = 60; lateAfterMinutes = 60; audioEnabled = $false }
    activeNurse = @{ name = ""; initials = "" }
    residents = @()
    administrations = @()
    vitalsLogs = @()
  }
}
if (-not $merged.residents) { $merged | Add-Member -NotePropertyName residents -NotePropertyValue @() -Force }
if (-not $merged.administrations) { $merged | Add-Member -NotePropertyName administrations -NotePropertyValue @() -Force }

foreach ($parsedFile in $parsedFiles) {
  $incoming = Read-Json $parsedFile.FullName
  if (-not $incoming -or -not $incoming.residents) { continue }
  foreach ($res in @($incoming.residents)) {
    $match = @($merged.residents) | Where-Object {
      ($res.sourceId -and $_.sourceId -eq $res.sourceId) -or ($_.name -eq $res.name -and $_.room -eq $res.room)
    } | Select-Object -First 1
    if (-not $match) {
      $merged.residents = @($merged.residents) + @($res)
      continue
    }
    if ($res.allergies) { $match.allergies = $res.allergies }
    if ($res.dob) { $match.dob = $res.dob }
    if ($res.codeStatus) { $match.codeStatus = $res.codeStatus }
    if ($res.unit) { $match.unit = $res.unit }
    if ($res.profile) { $match.profile = $res.profile }
    foreach ($med in @($res.meds)) {
      $exists = @($match.meds) | Where-Object { $_.name -eq $med.name -and $_.type -eq $med.type } | Select-Object -First 1
      if (-not $exists) { $match.meds = @($match.meds) + @($med) }
    }
  }
  foreach ($adm in @($incoming.administrations)) {
    $same = @($merged.administrations) | Where-Object {
      $_.residentId -eq $adm.residentId -and $_.medId -eq $adm.medId -and $_.scheduledDate -eq $adm.scheduledDate -and $_.scheduledTime -eq $adm.scheduledTime
    } | Select-Object -First 1
    if ($same) {
      # Keep an existing local downtime sign-off for the same slot.
      continue
    }
    $merged.administrations = @($merged.administrations) + @($adm)
  }
}

function Write-Atomic([string]$path, [string]$text) {
  $dir = Split-Path -Parent $path
  if ($dir -and -not (Test-Path -LiteralPath $dir)) { New-Item -ItemType Directory -Force -Path $dir | Out-Null }
  $tmp = $path + ".tmp"
  $utf8 = New-Object System.Text.UTF8Encoding $false
  [System.IO.File]::WriteAllText($tmp, $text, $utf8)
  if (Test-Path -LiteralPath $path) {
    [System.IO.File]::Replace($tmp, $path, $null)
  } else {
    [System.IO.File]::Move($tmp, $path)
  }
}

$json = $merged | ConvertTo-Json -Depth 20
Write-Atomic $outputJson $json
$stamp = Get-Date -Format "yyyy-MM-dd-HH-mm-ss"
$snap = Join-Path $backupDir ("emar-backup-" + $stamp + ".json")
Write-Atomic $snap $json

$cutoff = (Get-Date).AddDays(-1 * $retentionDays)
Get-ChildItem -LiteralPath $backupDir -File -Filter "emar-backup-*.json" | Where-Object { $_.LastWriteTime -lt $cutoff } | ForEach-Object {
  Remove-Item -LiteralPath $_.FullName -Force
}

Write-Host "Synced $($files.Count) file(s) into $outputJson"
