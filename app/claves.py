"""Claves e IDs que antes vivían fijos en el servidor (.env) y ahora se capturan en Admin › Configuración.

Si en el admin no se ha guardado nada, se usa el valor del servidor (config), para no romper lo que ya
funcionaba. Un valor vacío guardado a propósito apaga la función (p. ej. Analytics).
Se leen desde partes sin sesión de base de datos (IA, marketing), por eso cada función abre la suya
y guarda el resultado 30 s en memoria.
"""
import time

from . import config

_cache: dict = {}
OPENAI_SERVIDOR = config.OPENAI_API_KEY  # la del .env, como respaldo (config.OPENAI_API_KEY se sobrescribe abajo)


def _leer(clave: str, defecto: str) -> str:
    ahora = time.time()
    c = _cache.get(clave)
    if c and ahora - c[0] < 30:
        return c[1]
    try:
        from .db import Ajuste, SessionLocal
        with SessionLocal() as db:
            a = db.get(Ajuste, clave)
            valor = a.valor if a is not None and a.valor is not None else defecto
    except Exception:  # base aún sin tabla: lo del servidor
        valor = defecto
    valor = (valor or "").strip()
    _cache[clave] = (ahora, valor)
    return valor


def limpiar() -> None:
    _cache.clear()


def openai() -> str:
    """Clave de OpenAI: ChatGPT en Menciones en IA, Marketing y las fichas de producto con IA."""
    return _leer("openai_clave", OPENAI_SERVIDOR)


def aplicar_openai() -> None:
    """Pone la clave vigente en config.OPENAI_API_KEY, que es donde la leen app/ia.py y lo demás que no
    pasa por aquí. Se llama al arrancar y cada vez que se guarda Configuración."""
    limpiar()
    config.OPENAI_API_KEY = openai()


def ga_id() -> str:
    """ID de medición de Google Analytics 4 de Rey Basar (G-...). Vacío = sin Analytics."""
    return _leer("ga_id", config.GA_ID)


def gtm_id() -> str:
    """Contenedor de Google Tag Manager de Rey Basar; solo se carga si está encendido."""
    return _leer("gtm_id", config.GTM_ID) if _leer("gtm_activo", "") == "1" else ""
