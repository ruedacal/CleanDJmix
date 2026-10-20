import os
import re
import time
import json
import urllib.parse
import subprocess
import requests
import spotipy
from spotipy.oauth2 import SpotifyClientCredentials
from infrastructure.audio_processor import AudioProcessorService

CONFIG_PATH = os.path.join(os.path.dirname(os.path.dirname(__file__)), "config_ingest.json")


class SpotifyFlacIngestService:
    """
    Motor nativo para:
    1. Extracción de metadatos oficiales, ISRC, BPM y Key Camelot.
    2. Negociación directa con SuperFLAC (CSRF/XSRF + HTMX) usando Apple Music URLs.
    3. Gestión resiliente de códigos 403/409/429, volcado por chunks, conversión multi-formato y etiquetado Pro.
    """

    def __init__(self):
        self.config = self._cargar_config()
        self.sp = self._inicializar_spotipy()
        self.session = requests.Session()
        self._csrf_token = "H23AezPwrrB3Eh1rQzNwaL4o0hqBEvCpmnIosJFu"
        self._inicializar_sesion_superflac()

    def _cargar_config(self) -> dict:
        default_cfg = {
            "spotify_client_id": os.getenv("SPOTIPY_CLIENT_ID", ""),
            "spotify_client_secret": os.getenv("SPOTIPY_CLIENT_SECRET", ""),
            "superflac_cookie": os.getenv(
                "SUPERFLAC_COOKIE",
                "XSRF-TOKEN=eyJpdiI6IkxCYmVwYW10cHczSDkzZG5RMGdTT3c9PSIsInZhbHVlIjoiSTVWSit6TWI5MlR2S1hzak1JbklnZVBZbEh2Z205aGowVUVmOUZEV09ZaEZkYmxHMmNsWkFYL2M0LzhFRzV2T05wcllreEVPWm9CS3Y4TTBCWE5LMGVGY29reUpvY3BjaUt2U2tTUHN5OFFYZGM0eXRVd2VUY1BYaElwSVd2c0QiLCJtYWMiOiJlNWI2YTcwZDc4MTFlNDJjOTkxOTM2OTRiNGE1OGIyZmU4OTRhNjQ3ODkxYmM1MmIxMGQ1OTdlOGYwNGQxM2IyIiwidGFnIjoiIn0%3D; superflac-session=eyJpdiI6Imt5M1RRUy8rWFhGd0FBUHZCcWttOXc9PSIsInZhbHVlIjoiU3FiVHJOZjNzUDFjZGdBWkFqN1d1aFdzNUhEZ1Y3YmNUZmpyemVQVEM4SkJ0S01GZWo4THJNWFRHMndRNGdjdzB2OEdSVEc4Z2NUU2RYNjNZOExDeGZzdjMwNnZqSTVsVVBuQ0xrRlBwUElNeFkreDR1bHJRWFRTOFVsNExEV3giLCJtYWMiOiI4YTFhNGM3MzQ1ZTY4ZTc2ZGJkYTExZjE3ZTI5MWE0YTMyMTdlZTA1N2ZiOWVlNTAyM2I5Mjc5YjQ3ZjVlZWVkIiwidGFnIjoiIn0%3D"
            ),
            "superflac_token": os.getenv("SUPERFLAC_TOKEN", "H23AezPwrrB3Eh1rQzNwaL4o0hqBEvCpmnIosJFu"),
            "download_dir": os.path.expanduser("~/Music/mi musica")
        }
        if os.path.exists(CONFIG_PATH):
            try:
                with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                    saved = json.load(f)
                    default_cfg.update({k: v for k, v in saved.items() if v})
            except Exception:
                pass
        return default_cfg

    def _inicializar_sesion_superflac(self, force_refresh=False):
        """Configura cabeceras base y refresca dinámicamente el token CSRF y cookies si es necesario."""
        self.session.headers.update({
            "accept": "*/*",
            "accept-language": "es-ES,es;q=0.9,en-ES;q=0.8,en;q=0.7",
            "origin": "https://superflac.com",
            "referer": "https://superflac.com/search?source=all&type=all&query=https%3A%2F%2Fsuperflac.com%2F",
            "sec-ch-ua": '"Google Chrome";v="155", "Chromium";v="155", "Not(A:Brand";v="24"',
            "sec-ch-ua-mobile": "?0",
            "sec-ch-ua-platform": '"macOS"',
            "sec-fetch-dest": "empty",
            "sec-fetch-mode": "cors",
            "sec-fetch-site": "same-origin",
            "user-agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/155.0.0.0 Safari/537.36"
        })

        cookie_raw = self.config.get("superflac_cookie", "")
        if cookie_raw and not force_refresh:
            for item in cookie_raw.split(";"):
                if "=" in item:
                    k, v = item.strip().split("=", 1)
                    self.session.cookies.set(k, v, domain="superflac.com")
            self._csrf_token = self.config.get("superflac_token", self._csrf_token)

        if force_refresh:
            try:
                print("[SUPERFLAC] Refrescando sesión y token CSRF desde superflac.com...")
                r = self.session.get("https://superflac.com/", timeout=12)
                if r.status_code == 200:
                    m = re.search(r'name="_token"\s+value="([^"]+)"', r.text) or re.search(r'csrf-token"\s+content="([^"]+)"', r.text)
                    if m:
                        self._csrf_token = m.group(1)
                        print(f"[SUPERFLAC] Nuevo _token sincronizado: {self._csrf_token[:12]}...")
            except Exception as e:
                print(f"[SUPERFLAC WARN] No se pudo refrescar sesión automáticamente: {e}")

    def _inicializar_spotipy(self):
        cid = self.config.get("spotify_client_id", "").strip()
        secret = self.config.get("spotify_client_secret", "").strip()
        if not cid or not secret:
            return None
        try:
            auth_manager = SpotifyClientCredentials(client_id=cid, client_secret=secret)
            return spotipy.Spotify(auth_manager=auth_manager, requests_timeout=15)
        except Exception as e:
            print(f"[SpotifyFlacIngest] Error iniciando Spotipy: {e}")
            return None

    def _resolver_apple_music_url(self, artist: str, title: str, music_url_actual: str = "") -> str:
        """Obtiene la URL exacta de Apple Music (trackViewUrl) necesaria para el parámetro music_url."""
        if music_url_actual and "music.apple.com" in music_url_actual:
            return music_url_actual.split("&uo=")[0]
        try:
            q = urllib.parse.quote(f"{artist} {title}")
            url = f"https://itunes.apple.com/search?term={q}&country=es&entity=song&limit=5"
            r = requests.get(url, timeout=8)
            if r.status_code == 200:
                results = r.json().get("results", [])
                if results:
                    track_view = results[0].get("trackViewUrl", "")
                    return track_view.split("&uo=")[0]
        except Exception as e:
            print(f"[SUPERFLAC WARN] Error resolviendo Apple Music URL: {e}")
        return ""

    def _resolver_stream_final(self, url_candidata: str, max_polls: int = 8) -> tuple:
        """
        Sigue la URL /downloads/<uuid>. Si devuelve JSON o HTML intermedio (polling o página puente),
        extrae la URL real del binario o espera a que el servidor termine de empaquetar el FLAC.
        Retorna (response_stream, error_msg)
        """
        url_actual = url_candidata
        for intento in range(max_polls):
            r_dl = self.session.get(url_actual, stream=True, timeout=60, allow_redirects=True)
            status = r_dl.status_code

            if status in (403, 409, 429):
                r_dl.close()
                return None, f"HTTP {status} al consultar {url_actual}"

            ctype = r_dl.headers.get("content-type", "").lower()
            cdisp = r_dl.headers.get("content-disposition", "").lower()

            # 1. ¿Es ya el binario de audio real?
            if any(x in ctype for x in ["audio", "flac", "octet-stream"]) or "attachment" in cdisp:
                return r_dl, "OK"

            # Si no es audio, leemos el cuerpo (JSON o HTML de 0.11 MB) para inspeccionarlo
            body = r_dl.text
            r_dl.close()

            print(f"[SUPERFLAC DEBUG] Intento {intento+1}/{max_polls} | Content-Type: {ctype} | Tamaño: {len(body)} bytes")

            # 2. ¿Es un JSON?
            if "json" in ctype or body.strip().startswith("{"):
                try:
                    data = json.loads(body)
                    print(f"[SUPERFLAC JSON] Keys recibidas: {list(data.keys())} -> {str(data)[:220]}")
                    # Buscar posibles claves con la URL final del archivo
                    for key in ("download_url", "url", "file", "link", "stream_url", "href"):
                        if data.get(key) and isinstance(data.get(key), str):
                            url_actual = data[key]
                            if not url_actual.startswith("http"):
                                url_actual = f"https://superflac.com{url_actual}"
                            break
                    else:
                        # Si está procesando en cola ("status": "processing" / "pending")
                        estado_job = str(data.get("status", data.get("state", ""))).lower()
                        if estado_job in ("processing", "pending", "queued", "waiting", "working"):
                            time.sleep(2.5)
                            continue
                        return None, f"JSON sin URL directa: {str(data)[:150]}"
                    continue
                except Exception as e_json:
                    print(f"[SUPERFLAC WARN] Error parseando JSON: {e_json}")

            # 3. ¿Es HTML (como los 0.11 MB)? Buscamos si tiene polling HTMX o un enlace directo al CDN/archivo
            # Ver si el botón aún está en estado "polling" de HTMX (hx-get="/downloads/..." hx-trigger="every 2s")
            m_poll = re.search(r'hx-get=["\']([^"\']+)["\']', body, re.IGNORECASE)
            if m_poll and ("every" in body or "load" in body or "spinner" in body.lower() or "processing" in body.lower()):
                poll_path = m_poll.group(1).replace("&amp;", "&")
                url_actual = poll_path if poll_path.startswith("http") else f"https://superflac.com{poll_path}"
                print(f"[SUPERFLAC POLL] El servidor sigue empaquetando el FLAC. Esperando 2.5s -> {url_actual}")
                time.sleep(2.5)
                continue

            # Buscar un enlace de descarga final distinto al url_actual
            pat_final = [
                r'href=["\'](https?://[^"\s>]+(?:\.flac|\.wav|\.mp3|/file/|/stream/|/dl/|token=|signature=)[^"\s>]*)["\']',
                r'window\.location(?:\.href)?\s*=\s*["\']([^"\']+)["\']',
                r'data-download-url=["\']([^"\']+)["\']'
            ]
            encontrado_nuevo = False
            for pat in pat_final:
                m = re.search(pat, body, re.IGNORECASE)
                if m:
                    cand = m.group(1).replace("&amp;", "&")
                    cand_full = cand if cand.startswith("http") else f"https://superflac.com{cand}"
                    if cand_full != url_actual:
                        url_actual = cand_full
                        encontrado_nuevo = True
                        break
            if encontrado_nuevo:
                continue

            # Mostrar los primeros caracteres del HTML/texto para ver qué devolvió exactamente
            snippet = re.sub(r'\s+', ' ', body[:350])
            return None, f"Respuesta no binaria ({ctype}, {len(body)} bytes). Inicio: {snippet}"

        return None, "Tiempo de espera agotado esperando el binario final en SuperFLAC"

    def _solicitar_descarga_superflac(self, music_url: str, quality: str = "FLAC_HIRES") -> tuple:
            """
            Ejecuta el POST contra https://superflac.com/downloads?inline=1
            Retorna (binary_data_or_stream_url, status_code, error_msg)
            """
            endpoint = "https://superflac.com/downloads?inline=1"
            headers = {
                "content-type": "application/x-www-form-urlencoded",
                "hx-current-url": "https://superflac.com/search?source=all&type=all&query=https%3A%2F%2Fsuperflac.com%2F",
                "hx-request": "true",
                "hx-target": "dl-btn-0",
                "priority": "u=1, i"
            }
    
            payload = {
                "_token": self._csrf_token,
                "music_url": music_url,
                "resource_kind": "track",
                "quality": quality
            }
            # Dentro del bucle de escritura del binario:
            
    
            r = self.session.post(endpoint, headers=headers, data=payload, stream=True, timeout=60)
            status = r.status_code
    
            if status in (403, 409, 419, 429):
                return None, status, f"HTTP {status} devuelto por SuperFLAC"
    
            if status != 200:
                return None, status, f"Error HTTP inesperado: {status}"
    
            ctype = r.headers.get("content-type", "").lower()
    
            # Caso 1: El endpoint devuelve directamente el binario de audio en el response
            if "audio" in ctype or "octet-stream" in ctype or "flac" in ctype:
                return r, 200, "STREAM_DIRECTO"

            body_text = r.text

            # Caso 2: El endpoint HTMX devuelve HTML o JSON con el enlace/redirección al binario

            hx_redirect = r.headers.get("HX-Redirect") or r.headers.get("hx-redirect") or r.headers.get("Location")
            if hx_redirect:
                dl_url = hx_redirect if hx_redirect.startswith("http") else f"https://superflac.com{hx_redirect}"
                return dl_url, 200, "URL_EXTRAIDA"
    
    
           # Sustituye la lista pat_urls por esta versión corregida y limpia:
            pat_urls = [
                r'href=["\'](https?://[^"\s>]+(?:download|flac|\.flac|\.m4a|\.mp3|\.wav)[^"\s>]*)["\']',
                r'href=["\'](/downloads/[^"\s>]+)["\']',
                r'url["\']?\s*:\s*["\'](https?://[^"\s>]+)["\']',
                r'(https?://[^\s<>"]+(?:\.flac|/download[^\s<>"]*))'
            ]
            
            for pat in pat_urls:
                m = re.search(pat, body_text, re.IGNORECASE)
                if m:
                    found = m.group(1).replace("&amp;", "&")
                    dl_url = found if found.startswith("http") else f"https://superflac.com{found}"
                    return dl_url, 200, "URL_EXTRAIDA"
    
            # Si el primer chunk del body empieza por fLaC aunque el content-type sea genérico
            if body_text.startswith("fLaC"):
                return r, 200, "STREAM_DIRECTO"

            

            return None, 200, f"No se encontró enlace de descarga en la respuesta HTMX ({len(body_text)} bytes)"

    def descargar_e_inyectar_flac(self, meta_track: dict, directorio_destino: str = None, progress_cb=None) -> dict:
        dest_folder = directorio_destino or self.config.get("download_dir", os.path.expanduser("~/Music/mi musica"))
        os.makedirs(dest_folder, exist_ok=True)

        safe_artist = re.sub(r'[\\/*?:"<>|]', "", meta_track.get("artist", "Artist")).strip()
        safe_title = re.sub(r'[\\/*?:"<>|]', "", meta_track.get("title", "Track")).strip()
        fmt = meta_track.get("format", "flac").lower()

        # Mapeo de calidad para SuperFLAC y extensión final
        quality_map = {
            "flac_hires": ("FLAC_HIRES", "flac"),
            "flac": ("FLAC_HIRES", "flac"),
            "wav": ("FLAC_HIRES", "wav"),
            "aiff": ("FLAC_HIRES", "aiff"),
            "mp3": ("MP3_320", "mp3")
        }
        sf_quality, ext_final = quality_map.get(fmt, ("FLAC_HIRES", "flac"))

        ruta_temp_flac = os.path.join(dest_folder, f"{safe_artist} - {safe_title}.flac")
        ruta_final = os.path.join(dest_folder, f"{safe_artist} - {safe_title}.{ext_final}")
        
        music_url = self._resolver_apple_music_url(
            safe_artist,
            safe_title,
            meta_track.get("apple_url", "")
        )
        if not music_url:
            return {"status": "error", "msg": "No se pudo resolver el music_url de Apple Music para SuperFLAC", "path": ""}

        def _solicitar_descarga_superflac(self, music_url: str, quality: str = "FLAC_HIRES") -> tuple:
            """
            # Ejecuta el POST contra https://superflac.com/downloads?inline=1
            Retorna (binary_data_or_stream_url, status_code, error_msg)
            """
            endpoint = "https://superflac.com/downloads?inline=1"
            headers = {
                "content-type": "application/x-www-form-urlencoded",
                "hx-current-url": "https://superflac.com/search?source=all&type=all&query=https%3A%2F%2Fsuperflac.com%2F",
                "hx-request": "true",
                "hx-target": "dl-btn-0",
                "priority": "u=1, i"
            }

            payload = {
                "_token": self._csrf_token,
                "music_url": music_url,
                "resource_kind": "track",
                "quality": quality
            }

            r = self.session.post(endpoint, headers=headers, data=payload, stream=True, timeout=60)
            status = r.status_code

            if status in (403, 409, 419, 429):
                return None, status, f"HTTP {status} devuelto por SuperFLAC"

            if status != 200:
                return None, status, f"Error HTTP inesperado: {status}"

            ctype = r.headers.get("content-type", "").lower()

            # Caso 1: El endpoint devuelve directamente el binario de audio en el response
            if any(x in ctype for x in ["audio", "octet-stream", "flac"]):
                return r, 200, "STREAM_DIRECTO"

            # Caso 2: El endpoint HTMX devuelve HTML o JSON con el enlace/redirección al binario
            body_text = r.text
            hx_redirect = r.headers.get("HX-Redirect") or r.headers.get("hx-redirect") or r.headers.get("Location")
            if hx_redirect:
                dl_url = hx_redirect if hx_redirect.startswith("http") else f"https://superflac.com{hx_redirect}"
                return dl_url, 200, "URL_EXTRAIDA"

            # Buscar URL de descarga dentro del fragmento HTML o JSON de respuesta
            pat_urls = [
                r'href=["\'](https?://[^"\s>]+(?:download|flac|\.flac|\.m4a|\.mp3|\.wav)[^"\s>]*)["\']',
                r'href=["\'](/downloads/[^"\s>]+)["\']',
                r'url["\']?\s*:\s*["\'](https?://[^"\s>]+)["\']',
                r'(https?://[^\s<>"]+(?:\.flac|/download[^\s<>"]*))'
            ]
            for pat in pat_urls:
                m = re.search(pat, body_text, re.IGNORECASE)
                if m:
                    found = m.group(1).replace("&amp;", "&")
                    dl_url = found if found.startswith("http") else f"https://superflac.com{found}"
                    return dl_url, 200, "URL_EXTRAIDA"

            if body_text.startswith("fLaC"):
                return r, 200, "STREAM_DIRECTO"

        return None, 200, f"No se encontró enlace de descarga en la respuesta HTMX ({len(body_text)} bytes)"

    def _resolver_stream_final(self, url_candidata: str, max_polls: int = 8) -> tuple:
        """
        Sigue la URL /downloads/<uuid>. Si devuelve JSON o HTML intermedio,
        extrae la URL real del binario o espera a que el servidor termine de empaquetar el FLAC.
        Retorna (response_stream, error_msg)
        """
        url_actual = url_candidata
        for intento in range(max_polls):
            r_dl = self.session.get(url_actual, stream=True, timeout=60, allow_redirects=True)
            status = r_dl.status_code

            if status in (403, 409, 429):
                r_dl.close()
                return None, f"HTTP {status} al consultar {url_actual}"

            ctype = r_dl.headers.get("content-type", "").lower()
            cdisp = r_dl.headers.get("content-disposition", "").lower()

            # Comprobar si ya es un stream de audio real
            if any(x in ctype for x in ["audio", "flac", "octet-stream"]) or "attachment" in cdisp:
                return r_dl, "OK"

            body = r_dl.text
            r_dl.close()

            print(f"[SUPERFLAC DEBUG] Intento {intento+1}/{max_polls} | Content-Type: {ctype} | Tamaño: {len(body)} bytes")

            # Procesar JSON de estado
            if "json" in ctype or body.strip().startswith("{"):
                try:
                    data = json.loads(body)
                    for key in ("download_url", "url", "file", "link", "stream_url", "href"):
                        if data.get(key) and isinstance(data.get(key), str):
                            url_actual = data[key]
                            if not url_actual.startswith("http"):
                                url_actual = f"https://superflac.com{url_actual}"
                            break
                    else:
                        estado_job = str(data.get("status", data.get("state", ""))).lower()
                        if estado_job in ("processing", "pending", "queued", "waiting", "working"):
                            time.sleep(2.5)
                            continue
                        return None, f"JSON sin URL directa: {str(data)[:150]}"
                    continue
                except Exception as e_json:
                    print(f"[SUPERFLAC WARN] Error parseando JSON: {e_json}")

            # Procesar HTML con polling HTMX
            m_poll = re.search(r'hx-get=["\']([^"\']+)["\']', body, re.IGNORECASE)
            if m_poll and any(k in body.lower() for k in ["every", "load", "spinner", "processing"]):
                poll_path = m_poll.group(1).replace("&amp;", "&")
                url_actual = poll_path if poll_path.startswith("http") else f"https://superflac.com{poll_path}"
                print(f"[SUPERFLAC POLL] Esperando a que el servidor complete el empaquetado -> {url_actual}")
                time.sleep(2.5)
                continue

            # Buscar enlaces directos alternativos
            pat_final = [
                r'href=["\'](https?://[^"\s>]+(?:\.flac|\.wav|\.mp3|/file/|/stream/|/dl/|token=|signature=)[^"\s>]*)["\']',
                r'window\.location(?:\.href)?\s*=\s*["\']([^"\']+)["\']',
                r'data-download-url=["\']([^"\']+)["\']'
            ]
            encontrado_nuevo = False
            for pat in pat_final:
                m = re.search(pat, body, re.IGNORECASE)
                if m:
                    cand = m.group(1).replace("&amp;", "&")
                    cand_full = cand if cand.startswith("http") else f"https://superflac.com{cand}"
                    if cand_full != url_actual:
                        url_actual = cand_full
                        encontrado_nuevo = True
                        break
            if encontrado_nuevo:
                continue

            snippet = re.sub(r'\s+', ' ', body[:250])
            return None, f"Respuesta no binaria ({ctype}, {len(body)} bytes): {snippet}"

        return None, "Tiempo de espera agotado esperando el binario final"

        print(f"[SUPERFLAC] Solicitando {sf_quality} para URL: {music_url}")

        

        # Intentar petición; si da 403/419 refrescamos sesión y reintentamos
        res_obj, status_code, info_msg = self._solicitar_descarga_superflac(music_url, quality=sf_quality)
        if status_code in (403, 419):
            self._inicializar_sesion_superflac(force_refresh=True)
            res_obj, status_code, info_msg = self._solicitar_descarga_superflac(music_url, quality=sf_quality)

        if status_code in (403, 409, 429):
            return {"status": "error", "msg": f"HTTP {status_code}: Conflicto o límite en pasarela SuperFLAC", "path": ""}

        if not res_obj:
            return {"status": "error", "msg": info_msg, "path": ""}

        try:
            # Volcado de chunks a disco verificando que sea el stream binario real
            if info_msg == "URL_EXTRAIDA" and isinstance(res_obj, str):
                print(f"[SUPERFLAC] Resolviendo stream binario desde: {res_obj}...")
                r_stream, err_stream = self._resolver_stream_final(res_obj)
                if not r_stream:
                    return {"status": "error", "msg": err_stream, "path": ""}
                with r_stream:
                    with open(ruta_temp_flac, "wb") as f:
                        for chunk in r_stream.iter_content(chunk_size=65536):
                            if chunk:
                                f.write(chunk)
            else:
                with open(ruta_temp_flac, "wb") as f:
                    for chunk in res_obj.iter_content(chunk_size=65536):
                        if chunk:
                            f.write(chunk)

            # Verificación de cabecera Magic Bytes (fLaC = 66 4C 61 43)
            if os.path.exists(ruta_temp_flac):
                with open(ruta_temp_flac, "rb") as check_f:
                    header_snippet = check_f.read(128)
                    if not header_snippet.startswith(b"fLaC") and not header_snippet.startswith(b"ID3"):
                        os.remove(ruta_temp_flac)
                        return {
                            "status": "error",
                            "msg": f"Cabecera inválida (no es fLaC/ID3): {header_snippet[:60]}",
                            "path": ""
                        }


            # 3. Y a partir de aquí continúa la comprobación de tamaño existente:
            if not os.path.exists(ruta_temp_flac) or os.path.getsize(ruta_temp_flac) < 2048:
                if os.path.exists(ruta_temp_flac):
                    os.remove(ruta_temp_flac)
                return {"status": "error", "msg": "El archivo devuelto está vacío o incompleto (409/Queue).", "path": ""}

            if not os.path.exists(ruta_temp_flac) or os.path.getsize(ruta_temp_flac) < 2048:
                if os.path.exists(ruta_temp_flac):
                    os.remove(ruta_temp_flac)
                return {"status": "error", "msg": "El archivo devuelto está vacío o incompleto (409/Queue).", "path": ""}

            # Conversión si el usuario eligió WAV, AIFF o MP3 en el selector
            # Control estricto anti-HTML (evita ficheros corruptos de 0.11 MB)
            if os.path.exists(ruta_temp_flac):
                with open(ruta_temp_flac, "rb") as check_f:
                    header_snippet = check_f.read(100)
                    if b"<!DOCTYPE" in header_snippet or b"<html" in header_snippet or b"{" in header_snippet:
                        os.remove(ruta_temp_flac)
                        return {
                            "status": "error", 
                            "msg": "El servidor devolvió una página HTML o JSON en lugar del audio binario.", 
                            "path": ""
                        }

            if ext_final != "flac":
                print(f"[CONVERSOR] Convirtiendo contenedor Lossless a .{ext_final.upper()}...")
                cmd_ff = ["ffmpeg", "-y", "-i", ruta_temp_flac]
                if ext_final == "mp3":
                    cmd_ff += ["-ab", "320k", "-map_metadata", "0", "-id3v2_version", "3", ruta_final]
                elif ext_final == "aiff":
                    cmd_ff += ["-c:a", "pcm_s16be", "-write_id3v2", "1", ruta_final]
                else:
                    cmd_ff += [ruta_final]
                subprocess.run(cmd_ff, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                if os.path.exists(ruta_final) and os.path.getsize(ruta_final) > 2048:
                    os.remove(ruta_temp_flac)
                else:
                    ruta_final = ruta_temp_flac
            else:
                ruta_final = ruta_temp_flac


            # Inyección de metadatos DJ (BPM, Key Camelot, Portada HD)
            try:
                if hasattr(AudioProcessorService, 'escribir_metadatos_pro'):
                    AudioProcessorService.escribir_metadatos_pro(
                        ruta_final,
                        meta_track,
                        cover_url=meta_track.get("cover_url")
                    )
                elif hasattr(AudioProcessorService, 'inyectar_metadatos'):
                    AudioProcessorService.inyectar_metadatos(ruta_final, meta_track)
                else:
                    print("[META INFO] AudioProcessorService no expone método de escritura de tags.")
            except Exception as e_meta:
                print(f"[META WARN] {e_meta}")

            return {
                "status": "ok",
                "msg": f"Descarga {sf_quality} completada",
                "path": ruta_final
            }

        except Exception as e:
            if os.path.exists(ruta_temp_flac):
                os.remove(ruta_temp_flac)
            return {"status": "error", "msg": str(e), "path": ""}