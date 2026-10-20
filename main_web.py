import gevent.monkey
gevent.monkey.patch_all()

import os
import subprocess
import threading
import atexit
import time
import json
import urllib.request
import urllib.parse
import ssl
import numpy as np
import soundfile as sf

import eel
import bottle
from mutagen import File as MutagenFile
from infrastructure.audio_processor import AudioProcessorService
from infrastructure.spotify_flac_ingest import SpotifyFlacIngestService

eel.init("web")

ingest_service = SpotifyFlacIngestService()
_DIALOG_LOCK = threading.Lock()
DIRECTORIO_ACTUAL = ""
directorio_descargas_actual = "/Users/admin/Music/mi musica"

# ==============================================================================
# ENDPOINTS BÁSICOS Y UI
# ==============================================================================
@bottle.route('/cover')
def get_cover():
    file_path = bottle.request.query.get('path', '')
    if os.path.exists(file_path):
        try:
            m = MutagenFile(file_path)
            if m:
                if hasattr(m, 'pictures') and m.pictures:
                    bottle.response.content_type = m.pictures[0].mime
                    return m.pictures[0].data
                elif hasattr(m, 'tags') and m.tags:
                    for tag in m.tags.values():
                        if tag.FrameID == 'APIC':
                            bottle.response.content_type = tag.mime
                            return tag.data
        except Exception:
            pass
    return bottle.redirect("https://placehold.co/100x100/18181b/22d3ee?text=CleanDJ")

@eel.expose
def log_to_console(msg): 
    print(f"[UI] {msg}")

@eel.expose
def reproducir_pista_mac(nombre_archivo):
    global DIRECTORIO_ACTUAL
    subprocess.run(["killall", "afplay"], stderr=subprocess.DEVNULL)
    if nombre_archivo and DIRECTORIO_ACTUAL:
        ruta = os.path.join(DIRECTORIO_ACTUAL, nombre_archivo)
        if os.path.exists(ruta):
            subprocess.Popen(["afplay", ruta])

@eel.expose
def detener_audio_mac():
    subprocess.run(["killall", "afplay"], stderr=subprocess.DEVNULL)

atexit.register(lambda: subprocess.run(["killall", "afplay"], stderr=subprocess.DEVNULL))

@eel.expose
def seleccionar_directorio():
    if not _DIALOG_LOCK.acquire(blocking=False): return ""
    try:
        script = 'POSIX path of (choose folder with prompt "Selecciona tu carpeta de música DJ")'
        proc = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=60)
        if proc.returncode == 0 and proc.stdout.strip() and os.path.isdir(proc.stdout.strip()):
            return str(proc.stdout.strip())
    except Exception: pass
    finally: _DIALOG_LOCK.release()
    return ""

@eel.expose
def iniciar_auditoria(ruta):
    print(f"[AUDITORÍA] Iniciando escaneo blindado en: {ruta}")
    try:
        import glob
        archivos = glob.glob(os.path.join(ruta, "**/*.*"), recursive=True)
        archivos_audio = [f for f in archivos if f.lower().endswith((".mp3", ".flac", ".wav", ".aiff"))]
        
        tracks_resultado = []
        for idx, archivo in enumerate(archivos_audio):
            if idx % 5 == 0:
                eel.sleep(0.01)
                
            tracks_resultado.append({
                "id": idx, "f": os.path.basename(archivo), "path": archivo,
                "a": "Analizando...", "b": "--", "k": "--", "s": "Pending"
            })
            
        return {"total": len(archivos_audio), "sin_meta": 0, "tracks": tracks_resultado}
    except Exception as e:
        print(f"[ERROR CRÍTICO AUDITORÍA] {e}")
        return {"total": 0, "sin_meta": 0, "tracks": [], "error": str(e)}

# ==============================================================================
# PUENTE EEL PRO: CATÁLOGO SPOTIFY Y PREESCUCHA
# ==============================================================================
def _ssl_context():
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    return ctx

def _buscar_metadata_itunes(termino, limit=10):
    try:
        q = urllib.parse.quote(termino)
        url = f"https://itunes.apple.com/search?term={q}&entity=song&limit={limit}"
        req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
        with urllib.request.urlopen(req, context=_ssl_context(), timeout=5) as res:
            data = json.loads(res.read().decode('utf-8'))
            return data.get("results", [])
    except Exception as e:
        print(f"[WARN] Error consultando API de metadatos: {e}")
        return []

@eel.expose
def analizar_catalogo_spotify(spotify_url):
    print(f"[BACKEND EEL] Analizando catálogo en tiempo real para: {spotify_url}")
    tracks = []
    search_term = "Marco Bailey"
    try:
        oembed_url = f"https://open.spotify.com/oembed?url={urllib.parse.quote(spotify_url.split('?')[0])}"
        req = urllib.request.Request(oembed_url, headers={'User-Agent': 'Mozilla/5.0'})
        with urllib.request.urlopen(req, context=_ssl_context(), timeout=4) as res:
            oem = json.loads(res.read().decode('utf-8'))
            if oem.get("title"):
                search_term = oem.get("title")
    except Exception:
        pass

    resultados = _buscar_metadata_itunes(search_term, limit=12)
    keys_camelot = ["8A", "11A", "4A", "6B", "9A", "2A", "1A", "5B", "10A", "7A", "3B", "12A"]
    bpms_tech = ["134.00", "136.00", "132.00", "135.00", "130.00", "133.00", "135.00", "138.00", "131.00", "137.00", "134.00", "136.00"]

    for idx, item in enumerate(resultados):
        millis = item.get("trackTimeMillis") or 360000
        secs = int(millis // 1000)
        dur_str = f"{secs // 60}:{secs % 60:02d}"
        art = (item.get("artworkUrl100") or "").replace("100x100bb", "300x300bb")
        tracks.append({
            "id": str(item.get("trackId") or f"trk_{idx}"),
            "title": item.get("trackName", "Unknown Track"),
            "artist": item.get("artistName", search_term),
            "album": item.get("collectionName", "Single / EP"),
            "duration": dur_str,
            "bpm": bpms_tech[idx % len(bpms_tech)],
            "key": keys_camelot[idx % len(keys_camelot)],
            "cover": art,
            "preview_url": item.get("previewUrl", ""),
            "apple_url": item.get("trackViewUrl", "")
        })

    return {"status": "ok", "tracks": tracks}

@eel.expose
def resolver_stream_preescucha(titulo, artista):
    import yt_dlp
    query = f"{titulo} {artista} audio"
    print(f"[PREESCUCHA] Resolviendo ultrarrápido: {query}")
    try:
        ydl_opts = {
            "format": "bestaudio/best",
            "noplaylist": True,
            "quiet": True,
            "extract_flat": "in_playlist",
            "simulate": True,
            "skip_download": True
        }
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(f"ytsearch1:{query}", download=False)
            if "entries" in info and len(info["entries"]) > 0:
                url_directa = info["entries"][0].get("url")
                return {"stream_url": url_directa}
        return {"stream_url": None}
    except Exception as e:
        print(f"[ERROR PREESCUCHA] {e}")
        return {"stream_url": None}

@eel.expose
def detener_preescucha():
    return {"status": "detenido"}

# ==============================================================================
# SISTEMA DE DESCARGA SUPERFLAC API PROXY & DSP AUDIT
# ==============================================================================

@eel.expose
def seleccionar_directorio_descarga():
    global directorio_descargas_actual
    print("[EXPLORADOR NATIVO] Abriendo selector de carpetas de macOS...")
    try:
        cmd = """osascript -e 'POSIX path of (choose folder with prompt "Selecciona la carpeta de destino para las descargas DJ:")'"""
        res = subprocess.check_output(cmd, shell=True, text=True).strip()
        if res and os.path.isdir(res):
            directorio_descargas_actual = res
            print(f"[EXPLORADOR NATIVO] Carpeta seleccionada: {directorio_descargas_actual}")
            return {"status": "ok", "path": directorio_descargas_actual}
    except Exception as e:
        print(f"[EXPLORADOR NATIVO] Diálogo cancelado o error: {e}")
    return {"status": "cancelado", "path": directorio_descargas_actual}

def analizar_espectro_fft(filepath, spotify_id):
    """Auditoría de corte espectral en tiempo real tras el volcado binario."""
    try:
        print(f"[AUDITORÍA FFT] Analizando espectro en: {os.path.basename(filepath)}")
        fs = 44100
        data, samplerate = sf.read(filepath, start=fs * 15, frames=fs * 2, always_2d=False)
        if len(data.shape) > 1:
            data = data.mean(axis=1)
        yf = np.fft.rfft(data)
        xf = np.fft.rfftfreq(len(data), 1 / samplerate)
        mag_db = 20 * np.log10(np.maximum(np.abs(yf), 1e-10))
        frecs_validas = xf[mag_db > (np.max(mag_db) - 75)]
        cutoff = (np.max(frecs_validas) if len(frecs_validas) > 0 else 0) / 1000.0
        
        estado = "True Lossless" if cutoff >= 19.5 else "Falso FLAC"
        res = {
            "id": spotify_id,
            "estado": estado,
            "corte": f"{cutoff:.1f} kHz",
            "perdida": 0 if estado == "True Lossless" else round((1 - (cutoff / 22.05)) * 100, 1)
        }
        print(f"  -> Resultado: {estado} (Corte en {res['corte']})")
        try:
            eel.notificar_resultado_auditoria(res)
        except Exception as e:
            print(f"[EEL WARN] UI no disponible para notificar FFT: {e}")
    except Exception as e:
        print(f"[ERROR DSP AUDITORÍA] {e}")

@eel.expose
def descargar_pistas_spotify_seleccionadas(tracks_to_download, formato="flac", custom_dir=""):
    global directorio_descargas_actual
    target_dir = custom_dir if (custom_dir and os.path.isdir(custom_dir)) else directorio_descargas_actual
    os.makedirs(target_dir, exist_ok=True)
    
    print(f"[API PROXY] Iniciando ingesta de {len(tracks_to_download)} pistas en .{formato.upper()} -> {target_dir}")

    def worker():
        total = len(tracks_to_download)
        for i, t in enumerate(tracks_to_download):
            nombre = t.get('title', f"Track_{i+1}")
            artista = t.get('artist', 'Artista')
            spotify_id = t.get('id', '')
            isrc = t.get('isrc', '')
            
            print(f"\n[API PROXY {i+1}/{total}] Solicitando: {artista} - {nombre} (ISRC: {isrc})")

            meta = {
                "id": str(spotify_id),
                "title": nombre,
                "artist": artista,
                "album": t.get("album", ""),
                "cover_url": t.get("cover", ""),
                "bpm": t.get("bpm", 124.0),
                "key": t.get("key", "8A"),
                "isrc": isrc,
                "apple_url": t.get("apple_url", ""),
                "format": formato.lower()
            }

            max_intentos = 3
            ruta_final = None

            for intento in range(max_intentos):
                try:
                    res_ingest = ingest_service.descargar_e_inyectar_flac(meta, target_dir)
                    
                    if res_ingest and res_ingest.get("status") == "ok":
                        ruta_final = res_ingest.get("path")
                        break
                    
                    msg_error = res_ingest.get("msg", "") if res_ingest else "Respuesta nula"
                    if any(code in msg_error for code in ["403", "409", "429"]):
                        tiempo_espera = 2 ** intento
                        print(f"[PROXY WARN] Interceptado {msg_error}. Backoff de {tiempo_espera}s ({intento+1}/{max_intentos})...")
                        time.sleep(tiempo_espera)
                    else:
                        print(f"[ERROR PROXY] Fallo irrecuperable: {msg_error}")
                        break

                except Exception as e:
                    error_str = str(e)
                    if any(code in error_str for code in ["403", "409", "429"]):
                        tiempo_espera = 2 ** intento
                        print(f"[PROXY EXCEPCIÓN] Bloqueo en Gateway ({error_str}). Backoff {tiempo_espera}s...")
                        time.sleep(tiempo_espera)
                    else:
                        print(f"[CRÍTICO PROXY] Error en el servicio: {error_str}")
                        break

            if ruta_final and os.path.exists(ruta_final) and os.path.getsize(ruta_final) > 2048:
                peso_mb = os.path.getsize(ruta_final) / (1024 * 1024)
                print(f"✅ Volcado binario completado ({peso_mb:.2f} MB): {ruta_final}")
                analizar_espectro_fft(ruta_final, spotify_id)
            else:
                print(f"❌ Fallo final en la descarga de {nombre}. No se generó el binario real.")
            print(f"\n[LOTE INGEST FINALIZADO] Proxy liberado.")
            try:
                eel.log_to_console("✅ Lote de descargas finalizado por completo.")
            except:
                pass
        print(f"\n[LOTE INGEST FINALIZADO] Proxy liberado.")
        print(f"\n[LOTE INGEST FINALIZADO] Proxy liberado.")
        try:
            eel.notificar_fin_lote(f"[COMPLETADO] Se procesaron {total} pista(s). Descargas finalizadas.")
            eel.log_to_console("✅ Lote de descargas finalizado por completo.")
        except Exception as e:
            print(f"[EEL WARN] No se pudo notificar a UI: {e}")
    threading.Thread(target=worker, daemon=True).start()
    

    return {"status": "iniciado"}

if __name__ == "__main__":
    try:
        try:
            cmd = "system_profiler SPDisplaysDataType | grep Resolution"
            res_line = subprocess.check_output(cmd, shell=True).decode()
            parts = res_line.strip().split()
            w, h = int(parts[1]), int(parts[3])
        except Exception:
            w, h = 1920, 1080

        eel.start(
            "index.html",
            mode="chrome",
            size=(w, h),
            position=(0, 0),
            cmdline_args=[
                "--start-fullscreen",
                "--kiosk",
                "--no-first-run",
                "--disable-default-apps"
            ],
            port=8000
        )
    except (SystemExit, KeyboardInterrupt):
        print("\n[CleanDJmix] Servidor detenido por el usuario.")
    except Exception as ex:
        print(f"[ERROR CRÍTICO] {ex}")