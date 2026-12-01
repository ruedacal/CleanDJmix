# Handoff para Gemini: DJ_MetaTagger (BeatWave Pro)

## Rol y contexto

Trabajas en el repositorio local `/Users/admin/Desktop/DJ_MetaTagger` (macOS). Responde siempre en español.
El proyecto es un motor de audio local con servidor FastAPI que sirve el frontend y expone RPC y WebSockets. La arquitectura y la limpieza recientes son estables y no deben romperse.

## Guardarraíles

1. **Eel está eliminado.** No reintroduzcas `eel`. El RPC pasa por FastAPI. No traigas ramas antiguas que lo usen.
2. **Sin librerías no multiplataforma.** Todo debe funcionar en macOS y en otros sistemas.
3. **Continuidad arquitectónica.** Mantén la separación por capas:
   - `routers/`: endpoints HTTP y WebSocket.
   - `services/`: lógica de negocio.
   - `infrastructure/`: adaptadores e integraciones (`ui_bridge.py`, `spotify_bridge.py`, `auth_adapter.py`, `audio_processor.py`, etc.).
   - `server/`: CORS (`cors.py`) y modo remoto (`remote.py`).
   - `domain/`, `application/`, `api/`, `config/`: estructura existente. No la reorganices sin pedirlo.
4. **Arranque por lifespan.** `server_api.py` usa `lifespan` (`@asynccontextmanager`). No vuelvas a `@app.on_event("startup")`.
5. **Entorno Python.** Usa `.venv` con Python 3.12. `numba==0.61.2` no soporta Python 3.14. No instales con pip global (PEP 668). Usa `.venv/bin/pip` y `requirements.txt`. No cambies las versiones fijadas de `fastapi`, `numba` y `uvicorn` sin motivo.
6. **Lanzamiento.** `bash ./run.sh` prefiere `.venv`, luego `python3.12`, luego el framework 3.14 y por último `python3`. `--remote` expone el servidor en la LAN con token de sesión. Por defecto escucha en `127.0.0.1:8000`.
7. **Frontend servido por FastAPI.** `server_api.py` monta `StaticFiles(directory=WEB_DIR, html=True)` en `/`. Endpoints clave:
   - `/js/app.bundle.js`
   - `/ws/telemetry` y `/ws/copilot` (WebSocket)
   - `/api/rpc/{method_name}` (RPC)
   - `/stream_audio`, `/cover`, `/api/health`, `/docs`
8. **Panel de administración.** `web/admin.html` (con `web/css/admin*.css`, `web/js/admin.bundle.js`, `web/js/admin/*`) está en `main` como panel solo de frontend. No tiene backend conectado. Conectarlo es trabajo pendiente, no un bug.
9. **Ramas.**
   - `main` es la fuente de verdad.
   - **No mergees ramas `v0/*`.** Solo se trajo `admin.html` y sus assets.
   - No hagas force-push. Si un push es rechazado, investiga y pregunta.
   - Las ramas `backup/stash-*` están en `origin` como copias de seguridad. No las borres.
10. **Git.** Mensajes de commit claros. Cuando una funcionalidad esté validada, haz commit.
11. **Secretos.** No pongas claves ni tokens en el código ni en commits. `.venv/` está en `.gitignore`.

## Estado de la limpieza

- `2c33d4e`: `run.sh` usa `.venv` y el arranque pasa a `lifespan`.
- `b1f1541`: se añade el panel `admin.html` desde `v0/admin-panel`. Sin probar en navegador.
- Stashes: se guardaron como ramas `backup/stash-0..5-*` en `origin`, verificadas por hash, y se borraron localmente. Hay 0 stashes locales.
- Ramas de feature sin fusionar en `main` (no tocar sin decisión explícita): `feature/beatwave-brand-export`, `feature/animated-branding-pro`, `refactor/perf-architecture`, `release/cleandjmix-pro-restored`, `feature/audio-dsp-engine`, `feature/rediseño-responsive`, `feat/hot-cues-optimization`, `redesign/ui-ux-pro-experience`, `feature/audit-inspector-waveform`.

## Pendiente

- Probar en navegador `admin.html` y la UI principal: reproducción, `/stream_audio`, `/api/rpc/reproducir_pista_mac`, `/ws/telemetry`.
- Conectar el backend al panel de administración.
- Decidir qué hacer con las ramas de feature sin fusionar.
- Revisar `from functools import lru_cache`, que está antes del docstring en la línea 1 de `server_api.py`.

## Verificación antes de dar algo por hecho

```bash
git status
git log --oneline -3
bash ./run.sh                                  # en otra terminal
curl -s http://127.0.0.1:8000/api/health
```

Si un cambio toca `routers/`, `services/` o `infrastructure/`, ejecuta `tests/` con el Python de `.venv`.
