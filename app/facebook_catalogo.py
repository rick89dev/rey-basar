"""Admin → Catálogo de Facebook: manda los productos de Rey Basar al catálogo de Meta
(Commerce Manager) con el botón Sincronizar.

Decisiones del usuario (4-dic-2026):
- solo van los productos disponibles en reybasar.mx (visibles, no vendidos, no apartados, de
  vendedores activos); lo que ya no está disponible se borra del catálogo al sincronizar;
- los productos sin foto no se mandan (Meta exige imagen) y la página dice cuáles son;
- el token y el número de catálogo se capturan aquí en el admin, como el token de Envia.

Usa la API de lotes de Meta (POST /{catalog_id}/items_batch): UPDATE crea o actualiza cada
producto por su SKU (RB-0001) y DELETE quita los que se mandaron antes y ya no están.
"""
import json
import re
import time
from datetime import datetime

import httpx
from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from . import catalogo, config
from .admin_extra import solo_admin
from .config import CATEGORIA_NOMBRE, SUBCATEGORIAS
from .db import Usuario
from .envia import _ajuste, guardar_ajuste
from .marca import REY_BASAR, marca_actual
from .web import get_db, render

router = APIRouter(prefix="/admin/facebook")

CATALOGO_DEFECTO = "4237497276387778"  # creado en Commerce Manager el 4-dic-2026
LOTE = 1000  # Meta acepta hasta 5000 por llamada; recomienda menos de 3000

# Categoría de Google (Meta la acepta por número): ayuda a que el catálogo se clasifique bien.
CATEGORIA_GOOGLE = {"ropa": "1604", "juguetes": "1239", "deportes": "988", "alberca": "2832",
                    "electronicos": "222"}
SUB_GENERO = {"dama": ("female", "adult"), "dama_accesorios": ("female", "adult"),
              "caballero": ("male", "adult"), "ninas": ("female", "kids"), "ninos": ("male", "kids")}


def catalogo_id(db) -> str:
    return re.sub(r"\D", "", _ajuste(db, "fb_catalogo_id", CATALOGO_DEFECTO))


def token(db) -> str:
    return _ajuste(db, "fb_catalogo_token").strip()


def pixel_id(db) -> str:
    """Pixel de Meta de reybasar.mx (Administrador de eventos). Vacío = la tienda no lo carga."""
    return re.sub(r"\D", "", _ajuste(db, "fb_pixel_id"))[:20]


def _precio(v) -> str:
    return f"{float(v or 0):.2f} MXN"


def _texto(s: str, limite: int) -> str:
    return re.sub(r"\s+", " ", (s or "")).strip()[:limite]


def _url(ruta: str) -> str:
    return ruta if ruta.startswith("http") else config.SITIO_URL.rstrip("/") + ruta


def armar(db) -> tuple[list[dict], list]:
    """(datos de cada producto para Meta, productos disponibles que no se mandan por no tener foto)."""
    subs = {k: n for lista in SUBCATEGORIAS.values() for k, n in lista}
    token_marca = marca_actual.set(REY_BASAR)  # siempre el catálogo completo de Rey Basar
    try:
        productos = catalogo.listar(db)
    finally:
        marca_actual.reset(token_marca)
    items, sin_foto = [], []
    for p in productos:
        if p.categoria == "demo" or not p.precio:
            continue
        if not p.fotos:
            sin_foto.append(p)
            continue
        fotos = [_url(f.url) for f in p.fotos]
        oferta = bool(p.precio_antes and p.precio_antes > p.precio)
        genero, edad = SUB_GENERO.get(p.subcategoria, ("", ""))
        tipo = CATEGORIA_NOMBRE.get(p.categoria, "")
        if p.subcategoria in subs:
            tipo += " > " + subs[p.subcategoria]
        nombre = _texto(p.nombre, 100)
        d = {
            "id": p.sku,  # RB-0001: el mismo SKU que manda el Pixel y que usa GA4
            "title": nombre,
            "description": _texto(p.descripcion, 5000) or nombre,
            "availability": "in stock",
            "condition": "new" if p.condicion == "nuevo" else "used",
            "price": _precio(p.precio_antes if oferta else p.precio),
            "link": _url(f"/producto/{p.slug}"),
            "image": [{"url": u} for u in fotos[:21]],
            "brand": _texto(p.marca, 100) or "Rey Basar",
        }
        extra = {"sale_price": _precio(p.precio) if oferta else "",
                 "google_product_category": CATEGORIA_GOOGLE.get(p.categoria, ""),
                 "product_type": tipo, "size": _texto(p.talla, 30), "gender": genero, "age_group": edad}
        d.update({k: v for k, v in extra.items() if v})
        items.append(d)
    return items, sin_foto


def _graph(metodo: str, ruta: str, tk: str, **kw) -> dict:
    r = httpx.request(metodo, f"{config.FB_GRAPH}/{ruta}", timeout=60,
                      headers={"Authorization": f"Bearer {tk}"}, **kw)
    try:
        datos = r.json()
    except ValueError:
        datos = {}
    if r.status_code >= 400 or "error" in datos:
        e = datos.get("error", {})
        raise RuntimeError(e.get("error_user_msg") or e.get("message") or f"Error {r.status_code} de Facebook")
    return datos


def sincronizar(db) -> dict:
    cid, tk = catalogo_id(db), token(db)
    if not cid or not tk:
        return {"ok": False, "mensaje": "Falta guardar el número de catálogo o el token."}
    items, sin_foto = armar(db)
    actuales = {d["id"] for d in items}
    try:
        antes = set(json.loads(_ajuste(db, "fb_catalogo_ids", "[]")))
    except ValueError:
        antes = set()
    borrar = sorted(antes - actuales)
    peticiones = ([{"method": "UPDATE", "data": d} for d in items]
                  + [{"method": "DELETE", "data": {"id": i}} for i in borrar])
    errores, handles = [], []
    try:
        for i in range(0, len(peticiones), LOTE):
            r = _graph("POST", f"{cid}/items_batch", tk, data={
                "item_type": "PRODUCT_ITEM", "allow_upsert": "true",
                "requests": json.dumps(peticiones[i:i + LOTE], ensure_ascii=False)})
            handles += r.get("handles", [])
            for v in r.get("validation_status", []):
                for e in v.get("errors", []):
                    errores.append(f"{v.get('retailer_id', '')}: {e.get('message', '')}")
        # Meta procesa el lote en segundo plano: esperamos un poco y leemos el resultado.
        for h in handles:
            for _ in range(10):
                time.sleep(2)
                est = _graph("GET", f"{cid}/check_batch_request_status", tk, params={
                    "handle": h, "load_ids_of_invalid_requests": "true",
                    "fields": "status,errors,errors_total_count,ids_of_invalid_requests"}).get("data", [{}])[0]
                if est.get("status") not in ("started", "in_progress", "dispatched"):
                    break
            for e in est.get("errors", []) or []:
                errores.append(f"{e.get('id', '')}: {e.get('message', '')}")
    except (RuntimeError, httpx.HTTPError) as e:
        return {"ok": False, "mensaje": f"Facebook respondió: {e}", "sin_foto": [p.id for p in sin_foto]}
    guardar_ajuste(db, "fb_catalogo_ids", json.dumps(sorted(actuales)))
    resultado = {"ok": not errores, "fecha": datetime.now().strftime("%d/%m/%Y %H:%M"),
                 "enviados": len(items), "borrados": len(borrar), "errores": errores[:50],
                 "sin_foto": [p.id for p in sin_foto]}
    guardar_ajuste(db, "fb_catalogo_resultado", json.dumps(resultado, ensure_ascii=False))
    db.commit()
    return resultado


def _ctx(db, **extra):
    tk = token(db)
    try:
        ultimo = json.loads(_ajuste(db, "fb_catalogo_resultado", "{}"))
    except ValueError:
        ultimo = {}
    items, sin_foto = armar(db)
    return dict(cid=catalogo_id(db), pixel=pixel_id(db), token_mask=("••••" + tk[-4:]) if tk else "", ultimo=ultimo,
                disponibles=len(items), sin_foto=sin_foto, **extra)


@router.get("", response_class=HTMLResponse)
def pagina(request: Request, ok: int = 0, yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    return render(request, "admin/facebook.html", ok=ok, resultado=None, **_ctx(db))


@router.post("")
async def guardar(request: Request, yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    f = await request.form()
    guardar_ajuste(db, "fb_catalogo_id", re.sub(r"\D", "", str(f.get("catalogo_id", "")))[:30])
    guardar_ajuste(db, "fb_pixel_id", re.sub(r"\D", "", str(f.get("pixel_id", "")))[:20])
    nuevo = str(f.get("token", "")).strip()
    if f.get("borrar_token"):
        guardar_ajuste(db, "fb_catalogo_token", "")
    elif nuevo:  # vacío = conservar el que ya está guardado
        guardar_ajuste(db, "fb_catalogo_token", nuevo[:600])
    db.commit()
    return RedirectResponse("/admin/facebook?ok=1", 303)


@router.post("/sincronizar", response_class=HTMLResponse)
def boton_sincronizar(request: Request, yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    resultado = sincronizar(db)
    return render(request, "admin/facebook.html", ok=0, resultado=resultado, **_ctx(db))
