# Start the LAN-only eMAR server. Binds private RFC1918 addresses and loopback only.
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$script = Join-Path $root "serve-lan.py"
$python = $null
foreach ($name in @("py", "python", "python3")) {
  $cmd = Get-Command $name -ErrorAction SilentlyContinue
  if ($cmd) { $python = $cmd.Source; break }
}
if (-not $python) {
  Write-Host "Python was not found. Run ocr\Install-Dependencies.ps1 first."
  exit 1
}
& $python $script @args
exit $LASTEXITCODE
