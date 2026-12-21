#!/usr/bin/env bash
set -euo pipefail

SKILL_NAME="strict-data-entry"
DEST_DIR="${HOME}/.gemini/config/skills/${SKILL_NAME}"
REPO_URL="https://github.com/ibra25himosama-cmyk/strict-data-entry.git"

echo "==> Installing ${SKILL_NAME} to ${DEST_DIR}"
mkdir -p "$(dirname "${DEST_DIR}")"

if [ -d "${DEST_DIR}/.git" ]; then
  git -C "${DEST_DIR}" pull --ff-only
else
  rm -rf "${DEST_DIR}"
  git clone --depth 1 "${REPO_URL}" "${DEST_DIR}"
fi

echo "==> Installing Python dependencies"
python3 -m pip install --upgrade pip -q
if [ -f "${DEST_DIR}/requirements.txt" ]; then
  python3 -m pip install -q -r "${DEST_DIR}/requirements.txt" || true
fi
python3 -m pip install -q pdfplumber openpyxl python-docx python-pptx xlrd defusedxml pypdf reportlab arabic-reshaper python-bidi pymupdf Pillow

echo "==> Running health check"
python3 -B "${DEST_DIR}/scripts/strict_entry.py" doctor
echo "==> Done! Skill installed at ${DEST_DIR}"
