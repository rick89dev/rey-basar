"""Cómo les fue a las publicaciones del admin (proceso automático; copiado de Eterlabs y adaptado a Rey Basar).

Cada 6 horas se consultan a Meta los resultados de las publicaciones de los últimos 30 días (Facebook e Instagram) y se
guardan en la publicación (columna `rendimiento`, JSON). La IA de Marketing lee después una tabla Markdown corta desde
la base de datos: sin volver a llamar a Meta y gastando pocos tokens.
"""
from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime, timedelta

import httpx
from sqlalchemy import select

from . import config, meta_publicar
from .db import Publicacion, SessionLocal

log = logging.getLogger("reybasar.rendimiento")
DIAS = 30
CADA_SEG = 6 * 3600


def _valores(d: dict) -> dict:
    return {m.get("name"): (m.get("values") or [{}])[0].get("value") for m in d.get("data", [])}


async def _fb(c: httpx.AsyncClient, post_id: str, token: str) -> dict:
    p = (await c.get(f"{config.FB_GRAPH}/{post_id}", params={
        "fields": "reactions.summary(true).limit(0),comments.summary(true).limit(0),shares", "access_token": token})).json()
    if "error" in p:
        raise RuntimeError(p["error"].get("message", "Facebook"))
    val = _valores((await c.get(f"{config.FB_GRAPH}/{post_id}/insights", params={
        "metric": "post_impressions_unique,post_clicks", "access_token": token})).json())   # si Meta ya no la da: None
    reac = (p.get("reactions") or {}).get("summary", {}).get("total_count", 0)
    com = (p.get("comments") or {}).get("summary", {}).get("total_count", 0)
    comp = (p.get("shares") or {}).get("count", 0)
    return {"alcance": val.get("post_impressions_unique"), "clics": val.get("post_clicks"),
            "reacciones": reac, "comentarios": com, "compartidos": comp, "interacciones": reac + com + comp}


async def _ig(c: httpx.AsyncClient, media_id: str, token: str) -> dict:
    p = (await c.get(f"{config.FB_GRAPH}/{media_id}", params={"fields": "like_count,comments_count", "access_token": token})).json()
    if "error" in p:
        raise RuntimeError(p["error"].get("message", "Instagram"))
    val = _valores((await c.get(f"{config.FB_GRAPH}/{media_id}/insights", params={
        "metric": "views,reach,saved,shares", "access_token": token})).json())
    likes, com = p.get("like_count") or 0, p.get("comments_count") or 0
    return {"alcance": val.get("reach"), "vistas": val.get("views"), "guardados": val.get("saved"),
            "compartidos": val.get("shares"), "likes": likes, "comentarios": com,
            "interacciones": likes + com + (val.get("saved") or 0) + (val.get("shares") or 0)}


async def actualizar() -> int:
    """Actualiza los resultados de las publicaciones de los últimos DIAS días. Devuelve cuántas actualizó."""
    desde = datetime.now() - timedelta(days=DIAS)
    hechas = 0
    with SessionLocal() as db:
        tokens = meta_publicar.tokens(db)
        if not tokens:
            return 0
        token = tokens[0]
        pubs = list(db.scalars(select(Publicacion).where(Publicacion.estado == "publicada", Publicacion.publicada_en >= desde)))
        async with httpx.AsyncClient(timeout=20) as c:
            for pub in pubs:
                rend = {}
                for red, pid, fn in (("fb", pub.fb_post_id, _fb), ("ig", pub.ig_post_id, _ig)):
                    if not pid:
                        continue
                    try:
                        rend[red] = await fn(c, pid, token)
                    except Exception:  # noqa: BLE001  una publicación borrada o sin permisos no detiene a las demás
                        log.warning("Resultados de la publicación %s en %s", pub.id, red, exc_info=True)
                if rend:
                    rend["actualizado"] = datetime.now().isoformat(timespec="minutes")
                    pub.rendimiento = json.dumps(rend, ensure_ascii=False)
                    hechas += 1
        db.commit()
    return hechas


async def bucle() -> None:
    await asyncio.sleep(120)   # que arranque la tienda primero
    while True:
        try:
            await actualizar()
        except Exception:  # noqa: BLE001
            log.exception("Resultados de publicaciones")
        await asyncio.sleep(CADA_SEG)


def _n(v) -> str:
    return "—" if v is None else f"{v:,}" if isinstance(v, int) else str(v)


def tabla_markdown(db, limite: int = 25) -> str:
    """Tabla corta para la IA: tema, público, objetivo y resultados de cada publicación (más recientes primero)."""
    desde = datetime.now() - timedelta(days=DIAS)
    pubs = list(db.scalars(select(Publicacion).where(Publicacion.estado == "publicada", Publicacion.publicada_en >= desde)
                           .order_by(Publicacion.publicada_en.desc()).limit(limite)))
    if not pubs:
        return "## Cómo les fue a nuestras publicaciones (30 días)\n\nTodavía no hay publicaciones hechas desde el admin."
    L = ["## Cómo les fue a nuestras publicaciones (30 días)", "",
         "| Fecha | Tipo | Tema | Público | Objetivo | FB alcance | FB interacc. | IG alcance | IG vistas | IG interacc. | IG guardados |",
         "|---|---|---|---|---|---|---|---|---|---|---|"]
    for p in pubs:
        r = p.resultados
        fb, ig = r.get("fb") or {}, r.get("ig") or {}
        tema = (p.encabezado or p.titulo or "").replace("|", "/")[:60]
        L.append(f"| {p.publicada_en:%d/%m %H:%M} | {p.tipo} | {tema} | {p.publico} | {p.objetivo} | {_n(fb.get('alcance'))} | "
                 f"{_n(fb.get('interacciones'))} | {_n(ig.get('alcance'))} | {_n(ig.get('vistas'))} | "
                 f"{_n(ig.get('interacciones'))} | {_n(ig.get('guardados'))} |")
    sin = sum(1 for p in pubs if not p.rendimiento)
    if sin:
        L += ["", f"({sin} sin resultados todavía: se actualizan cada 6 horas.)"]
    return "\n".join(L)
