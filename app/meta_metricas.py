"""Lectura de Facebook, Instagram, Pixel y catálogo de Meta para Admin → Métricas (fase 2, dic 2026).

Usa el MISMO token del usuario del sistema que ya se capturó en Admin → Catálogo de Facebook
(Ajuste fb_catalogo_token). Para leer estadísticas, ese usuario del sistema necesita en
Configuración del negocio:
- la página de Facebook y la cuenta de Instagram asignadas como activos (con permiso de ver estadísticas);
- un token generado con los permisos pages_show_list, pages_read_engagement, read_insights,
  instagram_basic, instagram_manage_insights, business_management y ads_read (para el Pixel).
Cada parte se lee por separado: si falta un permiso, solo esa sección sale con aviso.

Métricas de Meta usadas (las de impresiones de páginas se retiraron en 2025-2026):
- página: page_media_view (vistas), page_total_media_view_unique (personas que vieron),
  page_post_engagements, page_daily_follows_unique y page_daily_unfollows_unique (por día);
- Instagram: views, reach, accounts_engaged, total_interactions, profile_links_taps (total_value);
- publicaciones: reacciones, comentarios y compartidos; en Instagram además views, reach, saved y shares.
"""
import json
import time
from datetime import date, datetime, timedelta

import httpx

from . import config

CACHE_SEG = 30 * 60
_cache: dict = {}


class ErrorMeta(RuntimeError):
    pass


def _graph(ruta: str, token: str, **params) -> dict:
    clave = (ruta, token[-12:], json.dumps(params, sort_keys=True))
    if clave in _cache and _cache[clave][0] > time.time():
        return _cache[clave][1]
    r = httpx.get(f"{config.FB_GRAPH}/{ruta}", params=params, timeout=30, headers={"Authorization": f"Bearer {token}"})
    try:
        d = r.json()
    except ValueError:
        d = {}
    if r.status_code >= 400 or "error" in d:
        e = d.get("error", {})
        raise ErrorMeta(e.get("error_user_msg") or e.get("message") or f"Error {r.status_code} de Facebook")
    _cache[clave] = (time.time() + CACHE_SEG, d)
    return d


def _ts(d: date, fin: bool = False) -> int:
    return int(datetime.combine(d + timedelta(days=1) if fin else d, datetime.min.time()).timestamp())


def _tramos(desde: date, hasta: date, dias: int):
    """Meta limita el rango de cada consulta: se pide en tramos y se suman."""
    ini = desde
    while ini <= hasta:
        fin = min(hasta, ini + timedelta(days=dias - 1))
        yield ini, fin
        ini = fin + timedelta(days=1)


# ---------------------------------------------------------------- Facebook
def token_pagina(token: str, pagina: str) -> str:
    try:
        return _graph(pagina, token, fields="access_token").get("access_token") or token
    except ErrorMeta:
        return token


def facebook(token: str, pagina: str, desde: date, hasta: date, completo: bool = True) -> dict:
    """completo=False (periodo anterior): solo los totales, sin revisar publicaciones una por una."""
    tp = token_pagina(token, pagina)
    info = _graph(pagina, tp, fields="name,followers_count,fan_count,link,instagram_business_account")
    r = {"nombre": info.get("name", ""), "seguidores": info.get("followers_count") or info.get("fan_count") or 0,
         "enlace": info.get("link", ""), "instagram_id": (info.get("instagram_business_account") or {}).get("id", ""),
         "avisos": []}
    metricas = {"page_media_view": "vistas", "page_total_media_view_unique": "personas_alcanzadas",
                "page_post_engagements": "interacciones", "page_daily_follows_unique": "nuevos_seguidores",
                "page_daily_unfollows_unique": "dejaron_de_seguir"}
    totales = dict.fromkeys(metricas.values(), 0)
    leidas = set()
    for m, nombre in metricas.items():  # una por una: si Meta retira una métrica, las demás siguen
        try:
            for a, b in _tramos(desde, hasta, 90):
                for serie in _graph(f"{pagina}/insights", tp, metric=m, period="day",
                                    since=_ts(a), until=_ts(b, True)).get("data", []):
                    totales[nombre] += sum(int(v.get("value") or 0) for v in serie.get("values", [])
                                           if isinstance(v.get("value"), (int, float)))
            leidas.add(nombre)
        except ErrorMeta as e:
            r["avisos"].append(f"Facebook ({m}): {e}")
    for k, v in totales.items():
        r[k] = v if k in leidas else None
    if "nuevos_seguidores" in leidas and "dejaron_de_seguir" in leidas:
        r["seguidores_neto"] = totales["nuevos_seguidores"] - totales["dejaron_de_seguir"]
    else:
        r["seguidores_neto"] = None
    # publicaciones del periodo (reacciones, comentarios y compartidos no dependen de insights)
    pubs = []
    try:
        d = _graph(f"{pagina}/posts", tp, limit=50, since=_ts(desde), until=_ts(hasta, True),
                   fields="message,created_time,permalink_url,shares,reactions.summary(total_count).limit(0),"
                          "comments.summary(total_count).limit(0)")
        for p in d.get("data", []):
            reac = (p.get("reactions") or {}).get("summary", {}).get("total_count", 0)
            com = (p.get("comments") or {}).get("summary", {}).get("total_count", 0)
            comp = (p.get("shares") or {}).get("count", 0)
            pubs.append({"fecha": (p.get("created_time") or "")[:10], "texto": (p.get("message") or "").strip()[:120],
                         "enlace": p.get("permalink_url", ""), "reacciones": reac, "comentarios": com,
                         "compartidos": comp, "interacciones": reac + com + comp})
    except ErrorMeta as e:
        r["avisos"].append(f"Facebook (publicaciones): {e}")
    r["publicaciones"] = len(pubs)
    r["mejores_publicaciones"] = sorted(pubs, key=lambda p: -p["interacciones"])[:5]
    return r


# ---------------------------------------------------------------- Instagram
def instagram(token: str, ig: str, desde: date, hasta: date, completo: bool = True) -> dict:
    info = _graph(ig, token, fields="username,followers_count,media_count")
    r = {"usuario": info.get("username", ""), "seguidores": info.get("followers_count", 0),
         "publicaciones_totales": info.get("media_count", 0), "avisos": []}
    metricas = {"views": "vistas", "reach": "personas_alcanzadas", "accounts_engaged": "cuentas_que_interactuaron",
                "total_interactions": "interacciones", "profile_links_taps": "clics_en_perfil"}
    totales = dict.fromkeys(metricas.values(), 0)
    leidas = set()
    for m, nombre in metricas.items():
        try:
            for a, b in _tramos(desde, hasta, 30):
                for serie in _graph(f"{ig}/insights", token, metric=m, period="day", metric_type="total_value",
                                    since=_ts(a), until=_ts(b, True)).get("data", []):
                    totales[nombre] += int((serie.get("total_value") or {}).get("value") or 0)
            leidas.add(nombre)
        except ErrorMeta as e:
            r["avisos"].append(f"Instagram ({m}): {e}")
    for k, v in totales.items():
        r[k] = v if k in leidas else None
    pubs = []
    try:
        d = _graph(f"{ig}/media", token, limit=50,
                   fields="caption,media_type,media_product_type,permalink,timestamp,like_count,comments_count")
        for p in d.get("data", []):
            dia = (p.get("timestamp") or "")[:10]
            if not dia or not (desde.isoformat() <= dia <= hasta.isoformat()):
                continue
            x = {"fecha": dia, "tipo": p.get("media_product_type") or p.get("media_type", ""),
                 "texto": (p.get("caption") or "").strip()[:120], "enlace": p.get("permalink", ""),
                 "likes": p.get("like_count", 0), "comentarios": p.get("comments_count", 0),
                 "vistas": None, "alcance": None, "guardados": None, "compartidos": None}
            try:
                if not completo:
                    raise ErrorMeta("solo totales")
                for s in _graph(f"{p['id']}/insights", token, metric="views,reach,saved,shares").get("data", []):
                    val = (s.get("values") or [{}])[0].get("value")
                    x[{"views": "vistas", "reach": "alcance", "saved": "guardados", "shares": "compartidos"}[s["name"]]] = val
            except ErrorMeta:
                pass  # p. ej. álbumes viejos sin estadísticas: quedan solo likes y comentarios
            x["interacciones"] = (x["likes"] or 0) + (x["comentarios"] or 0) + (x["guardados"] or 0) + (x["compartidos"] or 0)
            pubs.append(x)
    except ErrorMeta as e:
        r["avisos"].append(f"Instagram (publicaciones): {e}")
    r["publicaciones"] = len(pubs)
    r["mejores_publicaciones"] = sorted(pubs, key=lambda p: (-p["interacciones"], -(p["vistas"] or 0)))[:5]
    return r


# ---------------------------------------------------------------- Pixel y catálogo
EVENTOS_PIXEL = {"PageView": "Vieron una página", "ViewContent": "Vieron un producto", "AddToCart": "Agregaron al carrito",
                 "InitiateCheckout": "Iniciaron la compra", "Purchase": "Compraron"}


def pixel(token: str, pixel_id: str, desde: date, hasta: date) -> dict:
    cuenta = dict.fromkeys(EVENTOS_PIXEL, 0)
    for a, b in _tramos(desde, hasta, 30):
        d = _graph(f"{pixel_id}/stats", token, aggregation="event", start_time=_ts(a), end_time=_ts(b, True))
        for bloque in d.get("data", []):
            for e in bloque.get("data", []):
                if e.get("value") in cuenta:
                    cuenta[e["value"]] += int(e.get("count") or 0)
    info = _graph(pixel_id, token, fields="name,last_fired_time")
    return {"nombre": info.get("name", ""), "ultimo_evento": (info.get("last_fired_time") or "")[:16].replace("T", " "),
            "eventos": [{"evento": k, "nombre": n, "veces": cuenta[k]} for k, n in EVENTOS_PIXEL.items()]}


def catalogo(token: str, catalogo_id: str) -> dict:
    info = _graph(catalogo_id, token, fields="name,product_count")
    estados: dict = {}
    d = _graph(f"{catalogo_id}/products", token, fields="review_status", limit=1000)
    for p in d.get("data", []):
        estados[p.get("review_status") or "sin_revisar"] = estados.get(p.get("review_status") or "sin_revisar", 0) + 1
    return {"nombre": info.get("name", ""), "productos": info.get("product_count", 0),
            "aprobados": estados.get("approved", 0), "rechazados": estados.get("rejected", 0),
            "en_revision": estados.get("pending", 0) + estados.get("sin_revisar", 0) + estados.get("outdated", 0)}


def limpiar_cache() -> None:
    _cache.clear()
