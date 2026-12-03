#!/usr/bin/env bash
# =============================================================================
# AutoShorts Studio - One-Click Installer for macOS / Linux
#
# Runs `start.sh --install`: creates .venv, installs the core Python dependencies
# from pyproject.toml, adds OpenCV, installs the Remotion packages and builds the
# longform sprites when Node.js is available. FFmpeg is installed via Homebrew when missing.
# =============================================================================
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

echo "========================================================================"
echo " AutoShorts Studio - Complete Installation & Dependency Setup"
echo "========================================================================"
echo ""
exec "$SCRIPT_DIR/start.sh" --install "$@"
