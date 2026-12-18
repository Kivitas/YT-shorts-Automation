#!/usr/bin/env bash
# =============================================================================
# AutoShorts Studio - One-Click Installer for macOS / Linux
#
# Runs `start.sh --install` to prepare Python, Kinetic, Kokoro and Remotion.
# The launcher installs FFmpeg if needed and attempts the optional Raea setup.
# =============================================================================
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

echo "========================================================================"
echo " AutoShorts Studio - Complete Installation & Dependency Setup"
echo "========================================================================"
echo ""
exec "$SCRIPT_DIR/start.sh" --install "$@"
