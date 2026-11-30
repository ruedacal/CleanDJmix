#!/usr/bin/env bash
# ==============================================================================
# BeatWave Pro - Lanzador FastAPI (127.0.0.1 por defecto; --remote para LAN)
# ==============================================================================

DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )" >/dev/null 2>&1 && pwd )"
cd "$DIR" || exit 1

echo "⚡ Arrancando BEATWAVE PRO (FastAPI + ASGI + WebSocket Engine)..."

if command -v python3.12 >/dev/null 2>&1; then
    exec python3.12 server_api.py "$@"
elif [ -f "/Library/Frameworks/Python.framework/Versions/3.14/bin/python3" ]; then
    exec /Library/Frameworks/Python.framework/Versions/3.14/bin/python3 server_api.py "$@"
else
    exec python3 server_api.py "$@"
fi
