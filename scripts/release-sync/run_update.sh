#!/usr/bin/env bash
# Use the operator's existing .env.local. Never put credentials in this repository.
set -euo pipefail
if [[ $# -lt 1 || $# -gt 3 || ( $# == 3 && "${3:-}" != "--no-clear" ) ]]; then
    echo "用法: $0 v2.6.2 auto_updater --no-clear 或 $0 v2.6.3 no_one_auto_updater --no-clear" >&2
    exit 2
fi
VERSION=$1
FOLDER=${2:-auto_updater}
if [[ "$FOLDER" == "--no-clear" ]]; then FOLDER=auto_updater; fi
SCRIPT_DIR="$(cd -- "$(dirname -- "$0")" && pwd -P)"
if [[ -f "$SCRIPT_DIR/.env.local" ]]; then
    set -a
    source "$SCRIPT_DIR/.env.local"
    set +a
fi

PYTHON=python3
if ! "$PYTHON" -c 'import requests, qcloud_cos, yaml; from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey' 2>/dev/null; then
    PYTHON="$SCRIPT_DIR/.venv/bin/python"
    if [[ ! -x "$PYTHON" ]]; then python3 -m venv "$SCRIPT_DIR/.venv"; fi
    "$PYTHON" -m pip install -r "$SCRIPT_DIR/requirements.txt"
fi
exec "$PYTHON" "$SCRIPT_DIR/update_from_github.py" "$VERSION" --folder "$FOLDER" --no-clear
