# Install Python, Tesseract OCR, and Poppler for the PDF-to-OCR converter.
# Does not download patient files. Run from an elevated PowerShell if winget asks.
$ErrorActionPreference = "Stop"

function Has-Command([string]$Name) {
  return [bool](Get-Command $Name -ErrorAction SilentlyContinue)
}

if (-not (Has-Command "winget")) {
  Write-Host "winget was not found. Install Python, Tesseract OCR, and Poppler manually, then re-run this script."
} else {
  if (-not (Has-Command "python") -and -not (Has-Command "py")) {
    Write-Host "Installing Python..."
    winget install --id Python.Python.3.12 -e --accept-source-agreements --accept-package-agreements
  } else {
    Write-Host "Python is already installed."
  }

  if (-not (Has-Command "tesseract")) {
    Write-Host "Installing Tesseract OCR..."
    winget install --id UB-Mannheim.TesseractOCR -e --accept-source-agreements --accept-package-agreements
  } else {
    Write-Host "Tesseract is already installed."
  }

  if (-not (Has-Command "pdftotext")) {
    Write-Host "Installing Poppler..."
    winget install --id oschwartz10612.Poppler -e --accept-source-agreements --accept-package-agreements
  } else {
    Write-Host "Poppler is already installed."
  }
}

$python = $null
foreach ($name in @("py", "python", "python3")) {
  $cmd = Get-Command $name -ErrorAction SilentlyContinue
  if ($cmd) { $python = $cmd.Source; break }
}
if ($python) {
  $req = Join-Path (Split-Path -Parent $MyInvocation.MyCommand.Path) "requirements.txt"
  Write-Host "Installing optional Python packages..."
  & $python -m pip install -r $req
}

Write-Host "Done. Check tools with: python pdf_to_ocr.py --check-deps"
