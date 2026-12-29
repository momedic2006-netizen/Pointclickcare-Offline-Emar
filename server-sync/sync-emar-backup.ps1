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

# Re-read and merge under the same lock the LAN server uses. A browser save that
# landed while OCR was running is kept, and an existing slot sign-off wins.
$mergeScript = Join-Path $root "emar_merge.py"
if (-not (Test-Path -LiteralPath $mergeScript)) {
  Write-Host "Merge helper was not found: $mergeScript"
  exit 1
}
$importArgs = @($mergeScript, "import", "--data", $outputJson, "--backup-dir", $backupDir) + @($parsedFiles | ForEach-Object { $_.FullName })
& $python @importArgs
if ($LASTEXITCODE -ne 0) {
  Write-Host "Merge into $outputJson failed."
  exit $LASTEXITCODE
}

$cutoff = (Get-Date).AddDays(-1 * $retentionDays)
Get-ChildItem -LiteralPath $backupDir -File -Filter "emar-backup-*.json" | Where-Object { $_.LastWriteTime -lt $cutoff } | ForEach-Object {
  Remove-Item -LiteralPath $_.FullName -Force
}

Write-Host "Synced $($files.Count) file(s) into $outputJson"
