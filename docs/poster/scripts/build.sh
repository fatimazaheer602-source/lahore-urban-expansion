#!/bin/bash
# usage: docs/poster/scripts/build.sh
# Renders poster.src.html -> poster.html -> poster.pdf + poster-preview.png (local only).
# Needs: node, google-chrome, poppler-utils (pdfinfo, pdftoppm) and the KaTeX npm package, installed once with
#   (cd docs/poster && npm install --no-save katex)
# The KaTeX css and fonts the poster loads are already in docs/poster/katex/.
set -e
P="$(cd "$(dirname "$0")/.." && pwd)"
if [ ! -d "$P/node_modules/katex" ]; then
  echo "KaTeX is not installed. Run once:  (cd docs/poster && npm install --no-save katex)" >&2
  exit 1
fi
node "$P/scripts/build_poster.js" "$P" "$P/node_modules/katex"
(cd "$P" && timeout 180 google-chrome --headless=new --no-sandbox --disable-gpu --no-pdf-header-footer \
  --print-to-pdf="$P/poster.pdf" "file://$P/poster.html" 2>/dev/null)
pdfinfo "$P/poster.pdf" | grep -E "Pages|Page size|File size"
pdftoppm -r 24 -png -singlefile "$P/poster.pdf" "$P/poster-preview"
