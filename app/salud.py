"""Admin › Métricas: ¿estamos midiendo bien? Revisa cada servicio externo y dice qué falta configurar o corregir.

Copiado de Eterlabs (app/salud.py) y adaptado a Rey Basar: el Pixel y el catálogo salen de Catálogo de Facebook,
Clarity de su propio ajuste y la página que se revisa es siempre config.SITIO_URL (reybasar.mx, no sylene.mx).
No basta con que un campo esté lleno: se comprueba que la etiqueta esté en la página, que el G- sea de la propiedad
que se lee, que Tag Manager esté publicado y que Meta reconozca el Pixel. Que en un rato no haya visitas NO es error.
Cada revisión da: ok | falta | corregir, con el enlace para arreglarla.
"""
from __future__ import annotations

import time

import httpx

from . import claves, clarity, config, ga4

_cache: dict = {}
CACHE_SEG = 600
CONFIG = "/admin/configuracion/"


def limpiar_cache() -> None:
    _cache.clear()


def _guardado(clave, fn):
    if clave in _cache and _cache[clave][0] > time.time():
        return _cache[clave][1]
    try:
        v = fn()
    except Exception as e:  # noqa: BLE001  la revisión nunca tumba la página
        v = ("error", f"{type(e).__name__}: {e}"[:300])
    _cache[clave] = (time.time() + CACHE_SEG, v)
    return v


def _item(nombre: str, estado: str, detalle: str, seccion: str = "") -> dict:
    return {"nombre": nombre, "estado": estado, "detalle": detalle, "enlace": CONFIG + seccion if seccion else ""}


def _aviso(r: dict, prefijo: str) -> str:
    return next((a for a in r.get("avisos", []) if a.startswith(prefijo)), "")


# ---------------------------------------------------------------- comprobaciones con Google
def _flujos_ga(cred: dict, prop: str) -> tuple[str, list[str] | str]:
    """IDs de medición (G-...) de la propiedad, con la Analytics Admin API."""
    r = httpx.get(f"https://analyticsadmin.googleapis.com/v1beta/properties/{prop}/dataStreams", timeout=20,
                  headers={"Authorization": f"Bearer {ga4._token(cred)}"})
    d = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
    if r.status_code >= 400:
        msg = (d.get("error") or {}).get("message", f"Error {r.status_code}")
        if "has not been used" in msg or "disabled" in msg.lower():
            return "api", msg
        return "error", msg
    return "ok", [s["webStreamData"]["measurementId"] for s in d.get("dataStreams", []) if s.get("webStreamData")]


def _tiempo_real(cred: dict, prop: str) -> float:
    """Usuarios activos en los últimos 30 minutos (aparece al instante; los reportes normales tardan horas)."""
    r = httpx.post(f"https://analyticsdata.googleapis.com/v1beta/properties/{prop}:runRealtimeReport", timeout=20,
                   json={"metrics": [{"name": "activeUsers"}]}, headers={"Authorization": f"Bearer {ga4._token(cred)}"})
    filas = (r.json() if r.status_code < 400 else {}).get("rows", [])
    return sum(float(f["metricValues"][0]["value"]) for f in filas)


def _visitas_recientes(cred: dict, prop: str) -> float:
    filas = ga4.reporte(cred, prop, "2daysAgo", "today", ["activeUsers"])
    total = sum(f.get("activeUsers", 0) for f in filas)
    return float(total or _tiempo_real(cred, prop))


def _html_sitio() -> str:
    """La portada de reybasar.mx como la ve un visitante (sin sesión del admin), para comprobar qué etiquetas carga."""
    r = httpx.get(config.SITIO_URL.rstrip("/") + "/", timeout=15, follow_redirects=True,
                  headers={"User-Agent": "Mozilla/5.0 (ReyBasarDiagnostico)"})
    return r.text if r.status_code == 200 else ""


def _en_sitio(valor: str) -> bool | None:
    """True/False si la etiqueta aparece en la página; None si no se pudo revisar (no se marca como error)."""
    html = _guardado("html", _html_sitio)
    if not isinstance(html, str) or not html:
        return None
    return valor in html


def _gtm_publicado(gtm: str) -> bool:
    """El contenedor existe y tiene una versión publicada (si no, Google responde 404)."""
    return httpx.get("https://www.googletagmanager.com/gtm.js", params={"id": gtm}, timeout=15).status_code == 200


# ---------------------------------------------------------------- revisión completa
def revisar(db, r: dict) -> list[dict]:
    from .facebook_catalogo import catalogo_id, pixel_id, token  # evita import circular
    from .metricas import conexion_ga
    out = []
    meta = r.get("meta") or {}

    # Google Analytics: etiqueta en la página + lectura de reportes + que coincidan + que lleguen datos
    ga = claves.ga_id()
    cred, prop = conexion_ga(db)
    if not ga:
        out.append(_item("Google Analytics", "falta", "Te falta configurar el ID de medición (G-…): sin él la tienda no cuenta visitas.",
                         "google-analytics"))
    elif not cred:
        out.append(_item("Google Analytics", "falta", "La etiqueta ya está en la tienda, pero te falta la cuenta de servicio (JSON) "
                         "o el número de la propiedad para leer los reportes.", "google-analytics"))
    elif not r.get("google_analytics"):
        out.append(_item("Google Analytics", "corregir", _aviso(r, "Google Analytics") or "No se pudieron leer los reportes.",
                         "google-analytics"))
    else:
        estado, flujos = _guardado(("flujos", prop), lambda: _flujos_ga(cred, prop))
        if estado == "ok" and ga not in flujos:
            out.append(_item("Google Analytics", "corregir",
                             f"La tienda manda las visitas a {ga}, pero la propiedad {prop} tiene "
                             f"{', '.join(flujos) or 'ningún flujo web'}. Pon ese ID de medición.", "google-analytics"))
        elif _en_sitio(ga) is False:
            out.append(_item("Google Analytics", "corregir", f"{ga} está guardado, pero no aparece en la página de la tienda: revisa "
                             "que el servidor esté actualizado.", "google-analytics"))
        elif estado == "api":
            out.append(_item("Google Analytics", "corregir", "No puedo comprobar que el ID de medición sea de esta propiedad: "
                             "habilita la «Google Analytics Admin API» en el proyecto de Google Cloud rey-basar "
                             "(console.cloud.google.com › APIs y servicios › Biblioteca).", "google-analytics"))
        else:
            vis = _guardado(("vis", prop), lambda: _visitas_recientes(cred, prop))
            trafico = f"{int(vis)} visitantes en 48 h" if isinstance(vis, float) and vis else "sin visitas en las últimas 48 h (no es error)"
            donde = "instalado en la tienda" if _en_sitio(ga) else "configurado"
            out.append(_item("Google Analytics", "ok", f"{ga} {donde} y es de la propiedad {prop}; {trafico}."))

    # Search Console (usa la misma cuenta de servicio)
    if not cred:
        out.append(_item("Search Console", "falta", "Te falta configurar la cuenta de servicio en Google Analytics (la usa también "
                         "Search Console).", "google-analytics"))
    elif r.get("search_console"):
        out.append(_item("Search Console", "ok", "Lee búsquedas, clics y posición."))
    else:
        out.append(_item("Search Console", "corregir", _aviso(r, "Search Console") or "No se pudo leer Search Console: agrega la "
                         "cuenta de servicio como usuario del sitio.", "search-console"))

    # Tag Manager (claves.gtm_id() viene vacío si está apagado en Configuración)
    gtm = claves.gtm_id()
    if not gtm:
        out.append(_item("Google Tag Manager", "falta", "Tag Manager no está configurado o está apagado (GTM-…).", "google-tag-manager"))
    else:
        pub = _guardado(("gtm", gtm), lambda: _gtm_publicado(gtm))
        if _en_sitio(gtm) is False:
            out.append(_item("Google Tag Manager", "corregir", f"{gtm} está guardado, pero no aparece en la página de la tienda.",
                             "google-tag-manager"))
        elif pub is True:
            out.append(_item("Google Tag Manager", "ok", f"{gtm} publicado y cargando en la tienda."))
        else:
            out.append(_item("Google Tag Manager", "corregir", f"{gtm} está en la tienda pero el contenedor no tiene una versión "
                             "publicada: en Tag Manager da clic en «Enviar» → «Publicar».", "google-tag-manager"))

    # Meta: Facebook e Instagram (el token vive en Catálogo de Facebook)
    redes = r.get("redes") or {}
    sin_token = not token(db)
    for k, nombre in (("facebook", "Facebook"), ("instagram", "Instagram")):
        if k in redes:
            out.append(_item(nombre, "ok", "Métricas conectadas."))
        elif sin_token:
            out.append(_item(nombre, "falta", "Te falta el token de Meta en Configuración › Catálogo de Facebook.", "catalogo-facebook"))
        else:
            aviso = _aviso(r, nombre) or _aviso(r, "La página de Facebook")
            out.append(_item(nombre, "corregir", aviso or f"No se pudieron leer las métricas de {nombre}.", "facebook-instagram"))

    # Marketing: ¿se puede publicar en Instagram? (consulta el límite de publicaciones; no publica nada)
    from . import meta_publicar
    estado, detalle = _guardado("publicar_ig", lambda: meta_publicar.revisar_instagram(db))
    if estado == "error":
        estado, detalle = "corregir", f"No se pudo revisar: {detalle}"
    out.append(_item("Publicar en Instagram", estado, detalle, "" if estado == "ok" else "catalogo-facebook"))

    # Pixel de Meta (en la tienda se escribe fbq("init", "ID"))
    px = pixel_id(db)
    marca_px = f'fbq("init", "{px}")'
    if not px:
        out.append(_item("Pixel de Meta", "falta", "Te falta configurar el Pixel de Meta.", "pixel-meta"))
    elif not meta.get("pixel"):
        out.append(_item("Pixel de Meta", "corregir", _aviso(r, "Pixel de Meta") or
                         "El Pixel está guardado, pero no se pudieron leer sus eventos (revisa el token de Meta).", "pixel-meta"))
    elif _en_sitio(marca_px) is False:
        out.append(_item("Pixel de Meta", "corregir", f"El Pixel {px} está guardado, pero no aparece en la página de la tienda.",
                         "pixel-meta"))
    else:
        ultimo = meta["pixel"].get("ultimo_evento") or ""
        nota = f"último evento {ultimo}" if ultimo else "todavía no recibe su primer evento (llega con la primera visita)"
        donde = "instalado en la tienda" if _en_sitio(marca_px) else "configurado"
        out.append(_item("Pixel de Meta", "ok", f"{px} {donde} y Meta lo reconoce; {nota}."))

    # Catálogo de Facebook (propio de Rey Basar)
    cat = meta.get("catalogo")
    if not catalogo_id(db) or sin_token:
        out.append(_item("Catálogo de Facebook", "falta", "Te falta el catálogo o el token de Meta.", "catalogo-facebook"))
    elif not cat:
        out.append(_item("Catálogo de Facebook", "corregir", _aviso(r, "Catálogo de Meta") or "No se pudo leer el catálogo.",
                         "catalogo-facebook"))
    elif not cat.get("productos"):
        out.append(_item("Catálogo de Facebook", "corregir", "El catálogo está vacío: usa «Sincronizar» en Catálogo.", "catalogo-facebook"))
    elif cat.get("rechazados"):
        out.append(_item("Catálogo de Facebook", "corregir", f"Meta rechazó {cat['rechazados']} de {cat['productos']} productos: "
                         "revísalos en Commerce Manager › Catálogo › Problemas.", "catalogo-facebook"))
    else:
        rev = f", {cat['en_revision']} en revisión" if cat.get("en_revision") else ""
        out.append(_item("Catálogo de Facebook", "ok", f"{cat['productos']} productos, {cat.get('aprobados', 0)} aprobados{rev}."))

    # Clarity
    if not clarity.proyecto_id(db):
        out.append(_item("Microsoft Clarity", "falta", "Te falta configurar Microsoft Clarity.", "clarity"))
    elif not clarity.token(db):
        out.append(_item("Microsoft Clarity", "falta", "Clarity graba en la tienda, pero falta el token de la API para leer sus datos.",
                         "clarity"))
    elif not r.get("clarity"):
        aviso = _aviso(r, "Microsoft Clarity")
        espera = "primera foto diaria" in aviso
        out.append(_item("Microsoft Clarity", "ok" if espera else "corregir",
                         aviso or "Está en la tienda, pero todavía no hay foto diaria.", "" if espera else "clarity"))
    else:
        out.append(_item("Microsoft Clarity", "ok", "Grabando sesiones y foto diaria guardada."))

    # Menciones en IA
    if r.get("menciones_ia") is None:
        out.append(_item("Menciones en IA", "falta", "Te falta configurar las claves de las IA (OpenAI, Perplexity o Gemini).",
                         "menciones-ia"))
    elif _aviso(r, "Menciones en IA: Revisando"):
        out.append(_item("Menciones en IA", "ok", "Revisión de esta semana en curso."))
    elif _aviso(r, "Menciones en IA"):
        out.append(_item("Menciones en IA", "corregir", _aviso(r, "Menciones en IA"), "menciones-ia"))
    else:
        out.append(_item("Menciones en IA", "ok", "Revisión semanal activa."))
    return out
