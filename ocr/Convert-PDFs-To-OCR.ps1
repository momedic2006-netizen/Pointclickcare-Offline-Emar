# Convert scanned or text MAR / resident profile PDFs to searchable PDFs and eMAR JSON.
# Drag PDF or ZIP files onto Convert-PDFs-To-OCR.bat, or run this script with paths.
param(
  [Parameter(ValueFromRemainingArguments = $true)]
  [string[]]$Inputs
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$script = Join-Path $root "pdf_to_ocr.py"
$outDir = Join-Path $root "ocr-output"

function Find-Python {
  foreach ($name in @("py", "python", "python3")) {
    $cmd = Get-Command $name -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
  }
  return $null
}

$python = Find-Python
if (-not $python) {
  Write-Host "Python was not found. Run Install-Dependencies.ps1 first."
  exit 1
}

if (-not $Inputs -or $Inputs.Count -eq 0) {
  $Inputs = @(Join-Path $root "samples")
  Write-Host "No input given. Converting PDFs in the samples folder."
}

$argsList = @($script) + $Inputs + @("--out-dir", $outDir)
& $python @argsList
exit $LASTEXITCODE
