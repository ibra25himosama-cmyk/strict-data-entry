$ErrorActionPreference = "Stop"

$SkillName = "strict-data-entry"
$DestDir = Join-Path $HOME ".gemini\config\skills\$SkillName"
$RepoUrl = "https://github.com/ibra25himosama-cmyk/strict-data-entry.git"

Write-Host "==> Installing $SkillName to $DestDir"
$ParentDir = Split-Path -Parent $DestDir
if (-not (Test-Path $ParentDir)) {
    New-Item -ItemType Directory -Path $ParentDir -Force | Out-Null
}

if (Test-Path (Join-Path $DestDir ".git")) {
    git -C $DestDir pull --ff-only
} else {
    if (Test-Path $DestDir) {
        Remove-Item -Recurse -Force $DestDir
    }
    git clone --depth 1 $RepoUrl $DestDir
}

Write-Host "==> Installing Python dependencies"
python -m pip install --upgrade pip -q
$ReqFile = Join-Path $DestDir "requirements.txt"
if (Test-Path $ReqFile) {
    python -m pip install -q -r $ReqFile
}
python -m pip install -q pdfplumber openpyxl python-docx python-pptx xlrd defusedxml pypdf reportlab arabic-reshaper python-bidi pymupdf Pillow

Write-Host "==> Running health check"
python -B (Join-Path $DestDir "scripts\strict_entry.py") doctor
Write-Host "==> Done! Skill installed at $DestDir"
