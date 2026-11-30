#!/usr/bin/env bash
# Installs Linux desktop entries that start/stop PeaOps without a terminal window.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
DESKTOP_DIR="$ROOT/deployment/desktop"
APPS="$HOME/.local/share/applications"
DESKTOP="$HOME/Desktop"

if [ -n "${PEAOPS_URL:-}" ]; then
  URL="$PEAOPS_URL"
elif [ "${PEAOPS_DEMO:-0}" = "1" ]; then
  URL="http://127.0.0.1:8090/"
else
  # Linux install.sh exposes production HTTPS on 443; Windows uses 8080/8443.
  URL="https://127.0.0.1/"
fi

mkdir -p "$APPS"
install_entry() {
  template="$1"; exec_path="$2"; target="$3"
  sed -e "s|__EXEC__|$exec_path|" \
      -e "s|__ICON__|$DESKTOP_DIR/peaops.svg|" \
      -e "s|__URL__|$URL|" "$template" > "$target"
  chmod +x "$target"
}
chmod +x "$DESKTOP_DIR/peaops-launch.sh" "$DESKTOP_DIR/peaops-stop.sh"
install_entry "$DESKTOP_DIR/peaops.desktop" "$DESKTOP_DIR/peaops-launch.sh" "$APPS/peaops.desktop"
install_entry "$DESKTOP_DIR/peaops-stop.desktop" "$DESKTOP_DIR/peaops-stop.sh" "$APPS/peaops-stop.desktop"
if [ -d "$DESKTOP" ]; then
  cp "$APPS/peaops.desktop" "$DESKTOP/peaops.desktop" 2>/dev/null || true
  cp "$APPS/peaops-stop.desktop" "$DESKTOP/peaops-stop.desktop" 2>/dev/null || true
fi
update-desktop-database "$APPS" 2>/dev/null || true
echo "Installed: $APPS/peaops.desktop and $APPS/peaops-stop.desktop"
echo "PeaOps UI: $URL"
