$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$htmlPath = Join-Path $root "local-emar.html"
$dataPath = Join-Path $root "emar-data.json"
$backupPath = Join-Path $root "emar-data-backup.json"
$snapshotDir = Join-Path $root "backups"
if (-not (Test-Path -LiteralPath $htmlPath)) {
  Write-Host "local-emar.html was not found next to this launcher."
  exit 1
}

function Write-Atomic([string]$path, [string]$text) {
  $tmp = $path + ".tmp"
  $utf8 = New-Object System.Text.UTF8Encoding $false
  [System.IO.File]::WriteAllText($tmp, $text, $utf8)
  if (Test-Path -LiteralPath $path) {
    [System.IO.File]::Replace($tmp, $path, $null)
  } else {
    [System.IO.File]::Move($tmp, $path)
  }
}

function Read-ValidJson([string]$path) {
  if (-not (Test-Path -LiteralPath $path)) { return $null }
  try {
    $text = [System.IO.File]::ReadAllText($path)
  } catch {
    return $null
  }
  if ([string]::IsNullOrWhiteSpace($text)) { return $null }
  try {
    $null = $text | ConvertFrom-Json
    return $text
  } catch {
    return $null
  }
}

function Save-Redundant([string]$body) {
  Write-Atomic $dataPath $body
  Write-Atomic $backupPath $body
  if (-not (Test-Path -LiteralPath $snapshotDir)) {
    New-Item -ItemType Directory -Path $snapshotDir | Out-Null
  }
  $now = Get-Date
  $stamp = $now.ToString("yyyy-MM-dd-HH-mm-ss")
  $snap = Join-Path $snapshotDir ("emar-backup-" + $stamp + ".json")
  $n = 0
  while (Test-Path -LiteralPath $snap) {
    $n++
    $snap = Join-Path $snapshotDir ("emar-backup-" + $stamp + "-" + $now.ToString("fff") + "-" + $n + ".json")
  }
  Write-Atomic $snap $body
  $cutoff = (Get-Date).AddDays(-7)
  $pattern = '^emar-backup-(\d{4})-(\d{2})-(\d{2})-(\d{2})-(\d{2})-(\d{2})(?:.*)?\.json$'
  $newName = [System.IO.Path]::GetFileName($snap)
  Get-ChildItem -LiteralPath $snapshotDir -File | ForEach-Object {
    if ($_.Name -eq $newName) { return }
    $match = [regex]::Match($_.Name, $pattern)
    if (-not $match.Success) { return }
    $parsed = $null
    try {
      $parsed = Get-Date -Year ([int]$match.Groups[1].Value) -Month ([int]$match.Groups[2].Value) -Day ([int]$match.Groups[3].Value) -Hour ([int]$match.Groups[4].Value) -Minute ([int]$match.Groups[5].Value) -Second ([int]$match.Groups[6].Value)
    } catch {
      $parsed = $_.LastWriteTime
    }
    if ($null -eq $parsed) { $parsed = $_.LastWriteTime }
    if ($parsed -lt $cutoff) {
      Remove-Item -LiteralPath $_.FullName -Force
    }
  }
}

function Read-NewestSnapshot() {
  if (-not (Test-Path -LiteralPath $snapshotDir)) { return $null }
  $snaps = @(Get-ChildItem -LiteralPath $snapshotDir -Filter "emar-backup-*.json" | Sort-Object LastWriteTime -Descending)
  foreach ($item in $snaps) {
    $text = Read-ValidJson $item.FullName
    if ($null -ne $text) { return $text }
  }
  return $null
}

$listener = $null
$port = 17831
for ($i = 0; $i -lt 20; $i++) {
  $tryPort = $port + $i
  $candidate = New-Object System.Net.HttpListener
  $candidate.Prefixes.Add("http://127.0.0.1:$tryPort/")
  try {
    $candidate.Start()
    $listener = $candidate
    $port = $tryPort
    break
  } catch {
    $candidate.Close()
  }
}
if (-not $listener) {
  Write-Host "Could not start the local eMAR server on 127.0.0.1."
  exit 1
}

$url = "http://127.0.0.1:$port/"
Write-Host "Local eMAR is running at $url"
Write-Host "Data file: $dataPath"
Write-Host "Duplicate backup: $backupPath"
Write-Host "Timestamped snapshots: $snapshotDir"
Write-Host "Close this window to stop the local server."
Start-Process $url

while ($listener.IsListening) {
  $ctx = $listener.GetContext()
  $req = $ctx.Request
  $res = $ctx.Response
  try {
    $path = $req.Url.AbsolutePath
    if ($req.HttpMethod -eq "GET" -and ($path -eq "/" -or $path -eq "/local-emar.html")) {
      $bytes = [System.IO.File]::ReadAllBytes($htmlPath)
      $res.ContentType = "text/html; charset=utf-8"
      $res.StatusCode = 200
      $res.OutputStream.Write($bytes, 0, $bytes.Length)
    } elseif ($req.HttpMethod -eq "GET" -and $path -eq "/api/load") {
      $text = Read-ValidJson $dataPath
      if ($null -eq $text) {
        $text = Read-ValidJson $backupPath
      }
      if ($null -eq $text) {
        $text = Read-NewestSnapshot
      }
      if ($null -eq $text) { $text = "" }
      $bytes = [System.Text.Encoding]::UTF8.GetBytes($text)
      $res.ContentType = "application/json; charset=utf-8"
      $res.StatusCode = 200
      $res.OutputStream.Write($bytes, 0, $bytes.Length)
    } elseif ($req.HttpMethod -eq "POST" -and $path -eq "/api/save") {
      $reader = New-Object System.IO.StreamReader($req.InputStream, [System.Text.Encoding]::UTF8)
      $body = $reader.ReadToEnd()
      $reader.Close()
      $null = $body | ConvertFrom-Json
      Save-Redundant $body
      $bytes = [System.Text.Encoding]::UTF8.GetBytes('{"ok":true}')
      $res.ContentType = "application/json; charset=utf-8"
      $res.StatusCode = 200
      $res.OutputStream.Write($bytes, 0, $bytes.Length)
    } else {
      $res.StatusCode = 404
    }
  } catch {
    $res.StatusCode = 500
  } finally {
    $res.OutputStream.Close()
  }
}
