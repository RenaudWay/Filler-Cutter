#!/bin/bash
# Prints guide.html to "Filler Cutter guide.pdf" in this folder (uses Google Chrome, headless).
cd "$(dirname "$0")"
"/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" --headless=new --disable-gpu --no-pdf-header-footer \
  --allow-file-access-from-files --print-to-pdf="Filler Cutter guide.pdf" "file://$PWD/guide.html" 2>/dev/null
ls -la "Filler Cutter guide.pdf"
