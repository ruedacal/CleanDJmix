"""
Módulo de Infraestructura: Adaptador de Autenticación con diagnóstico detallado de errores
y control estricto de cuentas desactivadas.
"""

import os
import json
import logging
import traceback
from typing import Optional, Dict, Any
from dotenv import load_dotenv

load_dotenv()

SESSION_CACHE_FILE = os.path.expanduser("~/.cleandjmix_session.json")

_KEYRING_SERVICE = "cleandjmix-pro"
_KEYRING_USUARIO = "session"


def _keyring_disponible():
    """Devuelve el módulo ``keyring`` si está instalado, o None."""
    try:
        import keyring
        return keyring
    except Exception:
        return None


_PERFIL_NO_DISPONIBLE = {"role": None, "is_active": False}


class AuthAdapter:
    _client = None

    @classmethod
    def get_client(cls):
        if cls._client is None:
            # Sin fallback hardcodeado: la configuración debe venir del entorno (.env / variables).
            url = os.environ.get("SUPABASE_URL", "")
            key = os.environ.get("SUPABASE_KEY", "")
            if not url or not key:
                logging.error("[AuthAdapter] Faltan SUPABASE_URL o SUPABASE_KEY en el entorno.")
                return None
            try:
                from supabase import create_client
                cls._client = create_client(url, key)
            except Exception as e:
                print(f"[AuthAdapter Init Error] {traceback.format_exc()}")
                cls._client = None
        return cls._client

    @classmethod
    def login_con_email(cls, email: str, password: str) -> Dict[str, Any]:
        client = cls.get_client()
        if not client:
            return {"success": False, "error": "No se pudo conectar con Supabase."}

        try:
            auth_module = client.auth
            res = None

            if hasattr(auth_module, "sign_in_with_password"):
                try:
                    res = auth_module.sign_in_with_password(credentials={"email": email, "password": password})
                except TypeError:
                    res = auth_module.sign_in_with_password({"email": email, "password": password})
            elif hasattr(auth_module, "sign_in"):
                try:
                    res = auth_module.sign_in(email=email, password=password)
                except TypeError:
                    res = auth_module.sign_in({"email": email, "password": password})
            else:
                return {"success": False, "error": "Método de login no disponible en esta versión del SDK."}

            user = getattr(res, "user", None) or (res.get("user") if isinstance(res, dict) else None)
            session = getattr(res, "session", None) or (res.get("session") if isinstance(res, dict) else None)

            user_id = getattr(user, "id", None) or (user.get("id") if isinstance(user, dict) else None)
            user_email = getattr(user, "email", email) or (user.get("email") if isinstance(user, dict) else email)

            if user_id:
                perfil = cls.obtener_perfil(user_id)
                # Verificación estricta de estado de cuenta
                if not perfil.get("is_active", True):
                    return {"success": False, "error": "Cuenta desactivada o perfil no disponible."}

                access_token = getattr(session, "access_token", "") if session else ""
                cls.guardar_sesion_local(access_token, user_id, user_email)
                return {"success": True, "user": user, "profile": perfil}

            err_msg = getattr(res, "error_message", None) or getattr(res, "message", None) or "Credenciales incorrectas o correo no confirmado."
            return {"success": False, "error": str(err_msg)}

        except Exception as e:
            detalles = traceback.format_exc()
            msg = str(e) or repr(e)
            return {"success": False, "error": msg}

    @classmethod
    def registro_con_email(cls, email: str, password: str, full_name: str = "") -> Dict[str, Any]:
        client = cls.get_client()
        if not client:
            return {"success": False, "error": "Servicio no disponible."}

        try:
            auth_module = client.auth
            res = None
            try:
                res = auth_module.sign_up(email=email, password=password)
            except TypeError:
                res = auth_module.sign_up({"email": email, "password": password})

            user = getattr(res, "user", None) or (res.get("user") if isinstance(res, dict) else None)
            if user:
                return {"success": True, "user": user, "message": "Usuario registrado."}
            return {"success": False, "error": "No se pudo registrar la cuenta."}
        except Exception as e:
            return {"success": False, "error": repr(e)}

    @classmethod
    def obtener_perfil(cls, user_id: str) -> Dict[str, Any]:
        client = cls.get_client()
        if not client:
            return dict(_PERFIL_NO_DISPONIBLE)

        try:
            res = client.table("profiles").select("*").eq("id", user_id).execute()
            data = getattr(res, "data", None) or (res.get("data") if isinstance(res, dict) else None)
            if data and len(data) > 0:
                return data[0]
            logging.error("[AuthAdapter] Perfil inexistente para user_id=%s", user_id)
        except Exception as e:
            logging.error("[AuthAdapter] No se pudo obtener el perfil: %s", e)
        # Fail-closed: un error de BD nunca concede privilegios.
        return dict(_PERFIL_NO_DISPONIBLE)

    @classmethod
    def guardar_sesion_local(cls, access_token: str, user_id: str, email: str):
        """Persiste la sesión en el llavero del SO; si no hay, fichero con permisos 0600."""
        payload = json.dumps(
            {"access_token": access_token, "user_id": user_id, "email": email}
        )
        llavero = _keyring_disponible()
        if llavero is not None:
            try:
                llavero.set_password(_KEYRING_SERVICE, _KEYRING_USUARIO, payload)
                cls._borrar_fichero_sesion()
                return
            except Exception as e:
                logging.warning(
                    "[AuthAdapter] Llavero no disponible (%s); usando fichero 0600.", e
                )
        cls._escribir_fichero_sesion(payload)

    @staticmethod
    def _escribir_fichero_sesion(payload: str):
        try:
            fd = os.open(SESSION_CACHE_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(payload)
            try:
                os.chmod(SESSION_CACHE_FILE, 0o600)
            except OSError:
                pass
        except Exception as e:
            logging.error("[AuthAdapter] No se pudo escribir la sesión local: %s", e)

    @staticmethod
    def _leer_fichero_sesion() -> Optional[Dict[str, Any]]:
        if not os.path.exists(SESSION_CACHE_FILE):
            return None
        try:
            with open(SESSION_CACHE_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return None

    @staticmethod
    def _borrar_fichero_sesion():
        try:
            os.remove(SESSION_CACHE_FILE)
        except FileNotFoundError:
            pass
        except Exception:
            pass

    @classmethod
    def cargar_sesion_local(cls) -> Optional[Dict[str, Any]]:
        datos = None
        llavero = _keyring_disponible()
        if llavero is not None:
            try:
                raw = llavero.get_password(_KEYRING_SERVICE, _KEYRING_USUARIO)
                if raw:
                    datos = json.loads(raw)
            except Exception as e:
                logging.warning("[AuthAdapter] Llavero no disponible (%s).", e)

        if datos is None:
            datos = cls._leer_fichero_sesion()
            if datos is not None and llavero is not None:
                # Migración transparente del fichero heredado en claro.
                try:
                    migrable = {
                        k: datos[k]
                        for k in ("access_token", "user_id", "email")
                        if k in datos
                    }
                    llavero.set_password(
                        _KEYRING_SERVICE, _KEYRING_USUARIO, json.dumps(migrable)
                    )
                    cls._borrar_fichero_sesion()
                except Exception:
                    pass

        if not datos or "user_id" not in datos:
            return None
        try:
            perfil = cls.obtener_perfil(datos["user_id"])
            if not perfil.get("is_active", True):
                cls.cerrar_sesion()
                return None
            datos["profile"] = perfil
            return datos
        except Exception:
            return None

    @classmethod
    def cerrar_sesion(cls):
        llavero = _keyring_disponible()
        if llavero is not None:
            try:
                llavero.delete_password(_KEYRING_SERVICE, _KEYRING_USUARIO)
            except Exception:
                pass
        cls._borrar_fichero_sesion()
