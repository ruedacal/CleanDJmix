#!/usr/bin/env bash
# ==============================================================================
# BeatWave Pro - Launcher oficial (servidor local FastAPI en 127.0.0.1)
# Usa --remote para exponer el servidor en la red local con token de sesión.
# ==============================================================================

DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )" >/dev/null 2>&1 && pwd )"
cd "$DIR" || exit 1

if command -v python3.12 >/dev/null 2>&1; then
    exec python3.12 server_api.py "$@"
elif [ -f "/Library/Frameworks/Python.framework/Versions/3.14/bin/python3" ]; then
    exec /Library/Frameworks/Python.framework/Versions/3.14/bin/python3 server_api.py "$@"
else
    exec python3 server_api.py "$@"
fi
