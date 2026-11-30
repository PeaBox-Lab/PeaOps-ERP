#!/usr/bin/env bash
# Removes the PeaOps desktop entries created by install-desktop-launcher.sh.
# Repository files, logs and Docker data are retained.
set -euo pipefail
APPS="$HOME/.local/share/applications"
DESKTOP="$HOME/Desktop"

for target in "$APPS/peaops.desktop" "$APPS/peaops-stop.desktop" \
              "$DESKTOP/peaops.desktop" "$DESKTOP/peaops-stop.desktop"; do
  if [ -f "$target" ]; then
    rm -f "$target"
    echo "Removed: $target"
  fi
done
update-desktop-database "$APPS" 2>/dev/null || true
echo "PeaOps desktop entries uninstalled. Docker data and the repository were not touched."
