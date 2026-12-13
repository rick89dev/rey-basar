"""Admin → Google Shopping: manda los productos de Rey Basar a Google Merchant Center con el botón
Sincronizar, para que salgan gratis en la pestaña Shopping de Google (fichas gratuitas).

Funciona igual que el catálogo de Facebook (decisión del usuario, 4-dic-2026):
- solo van los productos disponibles en reybasar.mx; los vendidos o apartados se quitan al sincronizar;
- los productos sin foto no se mandan (Google exige imagen);
- el número de cuenta de Merchant Center se captura aquí en el admin.

Usa la API de Merchant (merchantapi.googleapis.com, v1) con la misma cuenta de servicio de
Admin → Configuración → Google Analytics (Ajuste ga4_credenciales). Esa cuenta debe estar agregada como usuario en
Merchant Center. La primera sincronización crea sola la fuente de datos "Rey Basar (admin)".
"""
import json
import re
import threading
from datetime import datetime

import httpx
from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from . import ga4
from .admin_extra import solo_admin
from .db import SessionLocal, Usuario
from .envia import _ajuste, guardar_ajuste
from .facebook_catalogo import CATEGORIA_GOOGLE, _texto, _url, armar as armar_facebook
from .web import get_db, render

router = APIRouter(prefix="/admin/google-shopping")

API = "https://merchantapi.googleapis.com"
ALCANCE = "https://www.googleapis.com/auth/content"
CUENTA_DEFECTO = "5924332276"  # cuenta "Rey Basar" creada en Merchant Center el 4-dic-2026
IDIOMA, ETIQUETA = "es", "MX"  # idioma y "etiqueta de feed" (país) de los productos


class ErrorGoogle(RuntimeError):
    pass


def cuenta(db) -> str:
    return re.sub(r"\D", "", _ajuste(db, "gmc_cuenta", CUENTA_DEFECTO))[:20]


def verificacion(db) -> str:
    """Código de la etiqueta google-site-verification que pide Merchant Center para verificar reybasar.mx."""
    return _ajuste(db, "google_verificacion").strip()


def _codigo_verificacion(texto: str) -> str:
    """Acepta la etiqueta completa (<meta name="google-site-verification" content="...">) o solo el código."""
    m = re.search(r'content\s*=\s*["\']([^"\']+)', texto or "")
    codigo = m.group(1) if m else (texto or "").strip()
    return re.sub(r"[^A-Za-z0-9_\-]", "", codigo)[:100]


def credenciales(db) -> dict | None:
    try:
        return ga4.leer_credenciales(_ajuste(db, "ga4_credenciales").strip())
    except ga4.ErrorGA:
        return None


def _micros(v) -> str:
    return str(round(float(v or 0) * 1_000_000))


def armar(db) -> tuple[list[dict], list]:
    """(productos en el formato de Google, productos disponibles sin foto). Reusa la selección de Facebook."""
    items_fb, sin_foto = armar_facebook(db)
    items = []
    for d in items_fb:
        fotos = [i["url"] for i in d["image"]]
        attrs = {
            "title": d["title"][:150],
            "description": d["description"][:5000],
            "link": d["link"],
            "imageLink": fotos[0],
            "availability": "IN_STOCK",
            "condition": "NEW" if d["condition"] == "new" else "USED",
            "price": {"amountMicros": _micros(d["price"].split()[0]), "currencyCode": "MXN"},
            "identifierExists": False,  # piezas únicas y de segunda mano: sin código de barras (GTIN)
        }
        if fotos[1:]:
            attrs["additionalImageLinks"] = fotos[1:11]
        if d.get("sale_price"):
            attrs["salePrice"] = {"amountMicros": _micros(d["sale_price"].split()[0]), "currencyCode": "MXN"}
        if d.get("brand") and d["brand"] != "Rey Basar":  # solo la marca real de la pieza
            attrs["brand"] = d["brand"]
        if d.get("google_product_category"):
            attrs["googleProductCategory"] = d["google_product_category"]
        if d.get("product_type"):
            attrs["productTypes"] = [d["product_type"]]
        items.append({"offerId": d["id"], "contentLanguage": IDIOMA, "feedLabel": ETIQUETA,
                      "productAttributes": attrs})
    return items, sin_foto


def _pedir(cliente: httpx.Client, metodo: str, ruta: str, **kw) -> dict:
    r = cliente.request(metodo, API + ruta, **kw)
    try:
        d = r.json()
    except ValueError:
        d = {}
    if r.status_code >= 400:
        msg = (d.get("error") or {}).get("message") or f"Error {r.status_code}"
        if r.status_code in (401, 403):
            msg += (" — Revisa que la cuenta de servicio esté agregada como usuario en Merchant Center"
                    " con acceso de Administrador y que la API de Merchant esté habilitada en Google Cloud.")
        raise ErrorGoogle(msg)
    return d


def _cliente(db) -> tuple[httpx.Client, str]:
    cred, cid = credenciales(db), cuenta(db)
    if not cid:
        raise ErrorGoogle("Falta guardar el número de cuenta de Merchant Center.")
    if not cred:
        raise ErrorGoogle("Falta la cuenta de servicio de Google (se captura en Admin → Configuración → Google Analytics).")
    try:
        tk = ga4._token(cred, ALCANCE)
    except ga4.ErrorGA as e:
        raise ErrorGoogle(str(e))
    return httpx.Client(timeout=30, headers={"Authorization": f"Bearer {tk}"}), cid


def _fuente(db, cliente: httpx.Client, cid: str) -> str:
    """Fuente de datos de la API (accounts/<cuenta>/dataSources/<id>); la crea la primera vez."""
    guardada = _ajuste(db, "gmc_fuente")
    if guardada.startswith(f"accounts/{cid}/"):
        return guardada
    # Google pide registrar una vez el proyecto de Cloud como "desarrollador" de la cuenta antes de
    # usar la API (si no, responde AUTH_GCP_NOT_REGISTERED). La cuenta de servicio debe ser Administrador.
    # Sin developerEmail: Google no acepta el correo de una cuenta de servicio ahí (solo enlaza el proyecto).
    try:
        _pedir(cliente, "POST", f"/accounts/v1/accounts/{cid}/developerRegistration:registerGcp", json={})
    except ErrorGoogle as e:
        if "already" not in str(e).lower() and "ya " not in str(e).lower():
            raise
    d = _pedir(cliente, "POST", f"/datasources/v1/accounts/{cid}/dataSources", json={
        "displayName": "Rey Basar (admin)",
        "primaryProductDataSource": {"contentLanguage": IDIOMA, "feedLabel": ETIQUETA, "countries": [ETIQUETA]}})
    guardar_ajuste(db, "gmc_fuente", d["name"])
    db.commit()
    return d["name"]


# Sincronización en segundo plano: mandar ~100 productos uno por uno tarda más de lo que nginx espera
# (504). El botón arranca un hilo y regresa al instante; la página se recarga sola mientras corre.
_candado = threading.Lock()
_progreso = {"hechos": 0, "total": 0}


def en_curso() -> bool:
    return _candado.locked()


def _correr_en_fondo():
    try:
        with SessionLocal() as db:
            try:
                r = sincronizar(db)
            except Exception as e:  # que el error quede a la vista en la página, no solo en el log
                r = {"ok": False, "mensaje": f"Falló la sincronización: {e}",
                     "fecha": datetime.now().strftime("%d/%m/%Y %H:%M"), "enviados": 0, "borrados": 0,
                     "errores": [], "sin_foto": []}
            if not r.get("fecha"):  # errores tempranos (sin credenciales, Google rechazó) no traen fecha
                r["fecha"] = datetime.now().strftime("%d/%m/%Y %H:%M")
                r.setdefault("enviados", 0)
            guardar_ajuste(db, "gmc_resultado", json.dumps(r, ensure_ascii=False))
            db.commit()
    finally:
        _candado.release()


def sincronizar(db) -> dict:
    items, sin_foto = armar(db)
    sin_foto_ids = [p.id for p in sin_foto]
    try:
        cliente, cid = _cliente(db)
    except ErrorGoogle as e:
        return {"ok": False, "mensaje": str(e), "sin_foto": sin_foto_ids}
    actuales = {i["offerId"] for i in items}
    try:
        antes = set(json.loads(_ajuste(db, "gmc_ids", "[]")))
    except ValueError:
        antes = set()
    borrar = sorted(antes - actuales)
    errores, enviados = [], set()
    with cliente:
        try:
            fuente = _fuente(db, cliente, cid)
        except (ErrorGoogle, httpx.HTTPError) as e:
            return {"ok": False, "mensaje": f"Google respondió: {e}", "sin_foto": sin_foto_ids}
        _progreso.update(hechos=0, total=len(items))
        for i in items:
            _progreso["hechos"] += 1
            try:
                _pedir(cliente, "POST", f"/products/v1/accounts/{cid}/productInputs:insert",
                       params={"dataSource": fuente}, json=i)
                enviados.add(i["offerId"])
            except ErrorGoogle as e:
                errores.append(f"{i['offerId']}: {e}")
                if "cuenta de servicio" in str(e):  # sin permiso: no tiene caso seguir con los demás
                    return {"ok": False, "mensaje": f"Google respondió: {e}", "sin_foto": sin_foto_ids}
            except httpx.HTTPError as e:
                errores.append(f"{i['offerId']}: sin conexión con Google ({e})")
        quitados = 0
        for oid in borrar:
            try:
                _pedir(cliente, "DELETE", f"/products/v1/accounts/{cid}/productInputs/{IDIOMA}~{ETIQUETA}~{oid}",
                       params={"dataSource": fuente})
                quitados += 1
            except ErrorGoogle as e:
                if "not found" not in str(e).lower() and "404" not in str(e):
                    errores.append(f"{oid} (quitar): {e}")
                    enviados.add(oid)  # se vuelve a intentar quitar en la próxima
                else:
                    quitados += 1
            except httpx.HTTPError:
                enviados.add(oid)
    guardar_ajuste(db, "gmc_ids", json.dumps(sorted(enviados)))
    resultado = {"ok": not errores, "fecha": datetime.now().strftime("%d/%m/%Y %H:%M"),
                 "enviados": len(enviados & actuales), "borrados": quitados, "errores": errores[:50],
                 "sin_foto": sin_foto_ids}
    guardar_ajuste(db, "gmc_resultado", json.dumps(resultado, ensure_ascii=False))
    db.commit()
    return resultado


def estado(db) -> dict:
    """Cuántos productos aprobó Google y qué problemas reporta (Google tarda unos minutos en revisarlos)."""
    try:
        cliente, cid = _cliente(db)
    except ErrorGoogle as e:
        return {"mensaje": str(e)}
    total, aprobados, problemas = 0, 0, {}
    pagina = ""
    try:
        with cliente:
            for _ in range(20):
                d = _pedir(cliente, "GET", f"/products/v1/accounts/{cid}/products",
                           params={"pageSize": 1000, **({"pageToken": pagina} if pagina else {})})
                for p in d.get("products", []):
                    total += 1
                    st = p.get("productStatus") or {}
                    if any(x.get("approvedCountries") for x in st.get("destinationStatuses", [])):
                        aprobados += 1
                    for iss in st.get("itemLevelIssues", []):
                        texto = iss.get("description") or iss.get("code") or "Problema"
                        if iss.get("attribute"):
                            texto += f" ({iss['attribute']})"
                        problemas.setdefault(texto, []).append(p.get("offerId", ""))
                pagina = d.get("nextPageToken", "")
                if not pagina:
                    break
    except (ErrorGoogle, httpx.HTTPError) as e:
        return {"mensaje": f"Google respondió: {e}"}
    return {"total": total, "aprobados": aprobados,
            "problemas": sorted(problemas.items(), key=lambda x: -len(x[1]))[:30]}


def _ctx(db, **extra):
    try:
        ultimo = json.loads(_ajuste(db, "gmc_resultado", "{}"))
    except ValueError:
        ultimo = {}
    cred = credenciales(db)
    items, sin_foto = armar(db)
    return dict(cid=cuenta(db), verif=verificacion(db), correo=cred["client_email"] if cred else "", ultimo=ultimo,
                disponibles=len(items), sin_foto=sin_foto, en_curso=en_curso(), progreso=dict(_progreso), **extra)


@router.get("")
def pagina(yo: Usuario = Depends(solo_admin)):
    """Dirección vieja: Sincronizar está en Catálogo › Sincronizar catálogos y los ajustes en Configuración."""
    return RedirectResponse("/admin/sincronizar", 303)


@router.post("/sincronizar")
def boton_sincronizar(yo: Usuario = Depends(solo_admin)):
    """Arranca la sincronización en segundo plano (si ya va una, no arranca otra) y regresa a la página."""
    if _candado.acquire(blocking=False):
        _progreso.update(hechos=0, total=0)
        threading.Thread(target=_correr_en_fondo, daemon=True).start()
    return RedirectResponse("/admin/sincronizar?gmc=1#google", 303)


@router.post("/estado", response_class=HTMLResponse)
def boton_estado(request: Request, yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    from .configuracion import pagina_sincronizar
    return pagina_sincronizar(request, db, revision=estado(db))
