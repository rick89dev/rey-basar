"""Admin › Configuración: todos los ajustes de la tienda en un solo lugar, como Tiendas › Configuración
de Magento (secciones a la izquierda; cada una con su página y su botón Guardar).

Aquí solo viven los ajustes (IDs, tokens, claves). Las páginas de trabajo siguen en su lugar:
Métricas (reportes) y Catálogo › Sincronizar catálogos (Facebook y Google Shopping).
Todo se guarda en la tabla Ajuste (clave → valor), así que no hay cambios de base de datos.
"""
import json
import re
import secrets

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from . import claves, clarity, config, envia, ga4, geo, gsc, meta_metricas
from .admin_extra import solo_admin
from .db import ENTIDADES, Usuario
from .envia import _ajuste, guardar_ajuste
from .web import get_db, render

router = APIRouter(prefix="/admin/configuracion")

# (grupo, [(slug, nombre)]): el menú de la izquierda, en este orden
SECCIONES = [
    ("Ventas", [("envios", "Envíos"), ("formas-de-pago", "Formas de pago")]),
    ("Google", [("google-analytics", "Google Analytics"), ("google-tag-manager", "Google Tag Manager"),
                ("search-console", "Search Console"), ("google-shopping", "Google Shopping")]),
    ("Meta", [("facebook-instagram", "Facebook e Instagram"), ("catalogo-facebook", "Catálogo de Facebook"),
              ("pixel-meta", "Pixel de Meta")]),
    ("Medición e IA", [("clarity", "Microsoft Clarity"), ("menciones-ia", "Menciones en IA"),
                       ("agente-ia", "Agente de IA")]),
]
claves.aplicar_openai()  # al arrancar: la clave de OpenAI guardada en el admin (si hay) manda sobre la del .env
NOMBRES = {slug: n for _, secs in SECCIONES for slug, n in secs}
GA_RE = re.compile(r"^G-[A-Z0-9]{4,16}$")
GTM_RE = re.compile(r"^GTM-[A-Z0-9]{4,12}$")


def _mask(tk: str) -> str:
    return ("••••" + tk[-4:]) if tk else ""


def _correo_servicio(db) -> str:
    try:
        return ga4.leer_credenciales(_ajuste(db, "ga4_credenciales").strip())["client_email"]
    except ga4.ErrorGA:
        return ""


def _limpiar_caches() -> None:
    claves.aplicar_openai()
    ga4.limpiar_cache()
    gsc.limpiar_cache()
    meta_metricas.limpiar_cache()


# ---------------------------------------------------------------- datos de cada sección
def _ctx(seccion: str, request: Request, db) -> dict:
    from .metricas import PAGINA_FB_DEFECTO
    if seccion in ("envios", "formas-de-pago"):
        from .checkout import _ctx_admin
        return dict(_ctx_admin(db), entidades=ENTIDADES)
    if seccion == "google-analytics":
        return dict(ga_id=claves.ga_id(), ga_prop=re.sub(r"\D", "", _ajuste(db, "ga4_propiedad")),
                    correo=_correo_servicio(db), ga_guardado=bool(_ajuste(db, "ga4_credenciales").strip()))
    if seccion == "google-tag-manager":
        return dict(gtm_id=_ajuste(db, "gtm_id", config.GTM_ID).strip(), gtm_activo=_ajuste(db, "gtm_activo") == "1")
    if seccion == "search-console":
        from .google_merchant import verificacion
        return dict(gsc_sitio=_ajuste(db, "gsc_sitio"), verif=verificacion(db), correo=_correo_servicio(db))
    if seccion == "google-shopping":
        from .google_merchant import cuenta
        return dict(cid=cuenta(db), correo=_correo_servicio(db))
    if seccion == "facebook-instagram":
        from .facebook_catalogo import token
        tk = token(db)
        pagina = re.sub(r"\D", "", _ajuste(db, "fb_pagina_id", PAGINA_FB_DEFECTO)) or PAGINA_FB_DEFECTO
        try:
            cuentas_ig = meta_metricas.cuentas_instagram(tk, pagina) if tk else []
        except Exception:
            cuentas_ig = []
        return dict(fb_pagina=pagina, cuentas_ig=cuentas_ig, ig_elegida=_ajuste(db, "ig_cuenta_id"), hay_token=bool(tk))
    if seccion == "catalogo-facebook":
        from .facebook_catalogo import catalogo_id, token
        return dict(cid=catalogo_id(db), token_mask=_mask(token(db)))
    if seccion == "pixel-meta":
        from .facebook_catalogo import pixel_id
        return dict(pixel=pixel_id(db))
    if seccion == "clarity":
        return dict(clarity_proyecto=clarity.proyecto_id(db), clarity_token=bool(clarity.token(db)),
                    clarity_error=_ajuste(db, "clarity_error"))
    if seccion == "menciones-ia":
        return dict(geo_preguntas="\n".join(geo.preguntas(db)), openai_mask=_mask(claves.openai()),
                    openai_servidor=not _ajuste(db, "openai_clave") and bool(claves.OPENAI_SERVIDOR),
                    geo_claves={ia: bool(geo.clave(db, ia)) for ia in geo.IAS_AUTO if ia != "chatgpt"},
                    geo_modelos={ia: geo.modelo(db, ia) for ia in geo.IAS_AUTO}, geo_nombres=geo.NOMBRES)
    if seccion == "agente-ia":
        clave = _ajuste(db, "metricas_clave_agente").strip()
        base = str(request.base_url).rstrip("/")
        if request.headers.get("x-forwarded-proto") == "https":
            base = base.replace("http://", "https://", 1)
        return dict(url_agente=f"{base}/metricas/agente.md?clave={clave}" if clave else "",
                    url_agente_json=f"{base}/metricas/agente.json?clave={clave}" if clave else "")
    return {}


def _pagina(request: Request, db, seccion: str, ok: str = "", error: str = "", **extra):
    if seccion not in NOMBRES:
        raise HTTPException(404)
    return render(request, "admin/configuracion.html", secciones=SECCIONES, seccion=seccion,
                  titulo=NOMBRES[seccion], ok=ok, error=error, **{**_ctx(seccion, request, db), **extra})


# ---------------------------------------------------------------- guardar cada sección
async def _guardar(seccion: str, f, db) -> str:
    """Guarda los campos de la sección. Regresa un mensaje de error o vacío."""
    t = lambda k, n=200: str(f.get(k, "")).strip()[:n]  # noqa: E731
    digitos = lambda k, n=30: re.sub(r"\D", "", str(f.get(k, "")))[:n]  # noqa: E731

    if seccion == "envios":
        from .checkout import guardar_envios
        guardar_envios(db, f)
    elif seccion == "formas-de-pago":
        from .checkout import AJUSTE_TRANSFERENCIA
        guardar_ajuste(db, AJUSTE_TRANSFERENCIA, t("transferencia", 2000))
    elif seccion == "google-analytics":
        gid = t("ga_id", 30).upper()
        if gid and not GA_RE.match(gid):
            return "El ID de medición debe verse así: G-XXXXXXXXXX."
        guardar_ajuste(db, "ga_id", gid)
        texto = str(f.get("credenciales", "")).strip()
        archivo = f.get("archivo")
        if archivo is not None and hasattr(archivo, "read"):
            contenido = (await archivo.read())[:20000]
            if contenido:
                texto = contenido.decode("utf-8", "ignore").strip()
        if texto:
            try:
                ga4.leer_credenciales(texto)
            except ga4.ErrorGA as e:
                return str(e)
            guardar_ajuste(db, "ga4_credenciales", texto)
        if f.get("borrar"):
            guardar_ajuste(db, "ga4_credenciales", "")
        guardar_ajuste(db, "ga4_propiedad", digitos("propiedad", 20))
    elif seccion == "google-tag-manager":
        gid = t("gtm_id", 30).upper()
        if gid and not GTM_RE.match(gid):
            return "El ID del contenedor debe verse así: GTM-XXXXXXX."
        guardar_ajuste(db, "gtm_id", gid)
        guardar_ajuste(db, "gtm_activo", "1" if f.get("gtm_activo") and gid else "")
    elif seccion == "search-console":
        from .google_merchant import _codigo_verificacion
        guardar_ajuste(db, "gsc_sitio", t("gsc_sitio", 120))
        guardar_ajuste(db, "google_verificacion", _codigo_verificacion(str(f.get("verificacion", ""))))
    elif seccion == "google-shopping":
        from .google_merchant import cuenta
        nueva = digitos("cuenta", 20)
        if nueva != cuenta(db):  # otra cuenta: su fuente de datos y sus productos son otros
            guardar_ajuste(db, "gmc_fuente", "")
            guardar_ajuste(db, "gmc_ids", "[]")
        guardar_ajuste(db, "gmc_cuenta", nueva)
    elif seccion == "facebook-instagram":
        guardar_ajuste(db, "fb_pagina_id", digitos("fb_pagina_id"))
        guardar_ajuste(db, "ig_cuenta_id", digitos("ig_cuenta_id"))
    elif seccion == "catalogo-facebook":
        guardar_ajuste(db, "fb_catalogo_id", digitos("catalogo_id"))
        nuevo = t("token", 600)
        if f.get("borrar_token"):
            guardar_ajuste(db, "fb_catalogo_token", "")
        elif nuevo:  # vacío = conservar el que ya está guardado
            guardar_ajuste(db, "fb_catalogo_token", nuevo)
    elif seccion == "pixel-meta":
        guardar_ajuste(db, "fb_pixel_id", digitos("pixel_id", 20))
    elif seccion == "clarity":
        guardar_ajuste(db, "clarity_proyecto", re.sub(r"[^a-z0-9]", "", t("clarity_proyecto").lower())[:20])
        tok = t("clarity_token", 2000)
        if tok:
            guardar_ajuste(db, "clarity_token", tok)
        if f.get("clarity_borrar"):
            guardar_ajuste(db, "clarity_token", "")
        if tok:  # primera foto en cuanto se guarda (si aún no hay una de ayer)
            db.commit()
            guardar_ajuste(db, "clarity_error", clarity.tomar_foto(db)[:300])
    elif seccion == "menciones-ia":
        lineas = [x.strip()[:300] for x in str(f.get("geo_preguntas", "")).splitlines() if x.strip()][:geo.MAX_PREGUNTAS]
        guardar_ajuste(db, "geo_preguntas", "\n".join(lineas))
        k = t("openai_clave", 500)
        if k:
            guardar_ajuste(db, "openai_clave", k)
        if f.get("openai_borrar"):
            guardar_ajuste(db, "openai_clave", "")
        for ia in ("perplexity", "gemini"):
            k = t(f"geo_clave_{ia}", 500)
            if k:
                guardar_ajuste(db, f"geo_clave_{ia}", k)
            if f.get(f"geo_borrar_{ia}"):
                guardar_ajuste(db, f"geo_clave_{ia}", "")
        for ia in geo.IAS_AUTO:
            if f"geo_modelo_{ia}" in f:
                m = re.sub(r"[^\w.\-/:]", "", str(f.get(f"geo_modelo_{ia}", "")))[:80]
                guardar_ajuste(db, f"geo_modelo_{ia}", "" if m == geo.MODELOS_DEFECTO[ia] else m)
    elif seccion == "agente-ia":
        guardar_ajuste(db, "metricas_clave_agente", "" if f.get("quitar") else secrets.token_urlsafe(24))
    return ""


# ---------------------------------------------------------------- rutas
@router.get("", response_class=HTMLResponse)
def inicio(yo: Usuario = Depends(solo_admin)):
    return RedirectResponse(f"/admin/configuracion/{SECCIONES[0][1][0][0]}", 303)


@router.get("/facebook-instagram/diagnostico", response_class=HTMLResponse)
def diagnostico_meta(request: Request, yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    """Qué responde Meta a cada consulta de Facebook e Instagram (para saber por qué un número sale en 0)."""
    from .facebook_catalogo import token
    from .metricas import PAGINA_FB_DEFECTO
    tk = token(db)
    pagina = re.sub(r"\D", "", _ajuste(db, "fb_pagina_id", PAGINA_FB_DEFECTO)) or PAGINA_FB_DEFECTO
    if not tk:
        diag = [{"prueba": "Token", "consulta": "", "estado": 0,
                 "respuesta": {"error": "No hay token guardado en Configuración › Catálogo de Facebook."}}]
    else:
        cuentas = meta_metricas.cuentas_instagram(tk, pagina)
        ig = re.sub(r"\D", "", _ajuste(db, "ig_cuenta_id")) or (cuentas[0]["id"] if cuentas else "")
        diag = meta_metricas.diagnostico(tk, pagina, ig)
    for d in diag:
        d["texto"] = json.dumps(d["respuesta"], ensure_ascii=False, indent=1)[:2500]
    return _pagina(request, db, "facebook-instagram", diag=diag)


@router.get("/clarity/diagnostico", response_class=HTMLResponse)
def diagnostico_clarity(request: Request, yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    """Respuesta original de Clarity de la última foto (para revisar si cambió algo)."""
    crudo = clarity.crudo_ultimo(db)
    try:
        crudo = json.dumps(json.loads(crudo), ensure_ascii=False, indent=1)[:6000] if crudo else "Todavía no hay fotos de Clarity."
    except ValueError:
        pass
    return _pagina(request, db, "clarity", clarity_crudo=crudo)


@router.post("/envios/probar", response_class=HTMLResponse)
def probar_envia(request: Request, yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    return _pagina(request, db, "envios", prueba=envia.probar(db))


@router.get("/{seccion}", response_class=HTMLResponse)
def pagina(seccion: str, request: Request, ok: int = 0, yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    return _pagina(request, db, seccion, ok="1" if ok else "")


@router.post("/{seccion}", response_class=HTMLResponse)
async def guardar(seccion: str, request: Request, yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    if seccion not in NOMBRES:
        raise HTTPException(404)
    error = await _guardar(seccion, await request.form(), db)
    if error:
        db.rollback()
        return _pagina(request, db, seccion, error=error)
    db.commit()
    _limpiar_caches()
    return RedirectResponse(f"/admin/configuracion/{seccion}?ok=1", 303)


# ---------------------------------------------------------------- Catálogo › Sincronizar catálogos
router_sincronizar = APIRouter(prefix="/admin/sincronizar")


def pagina_sincronizar(request: Request, db, fb_resultado=None, gmc_resultado=None, revision=None):
    """Una sola página con los botones Sincronizar de Facebook y de Google Shopping (el día a día);
    sus ajustes están en Configuración."""
    from . import facebook_catalogo as fbc, google_merchant as gm
    return render(request, "admin/sincronizar.html", fb=fbc._ctx(db), gm=gm._ctx(db),
                  fb_resultado=fb_resultado, gmc_resultado=gmc_resultado, revision=revision)


@router_sincronizar.get("", response_class=HTMLResponse)
def sincronizar(request: Request, gmc: str = "", yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    # ?gmc=1: venimos del botón de Google (corre en segundo plano); al terminar se muestra su resultado.
    if gmc:
        from . import google_merchant as gm
        if not gm.en_curso():
            import json
            try:
                return pagina_sincronizar(request, db, gmc_resultado=json.loads(gm._ajuste(db, "gmc_resultado", "{}")))
            except ValueError:
                pass
    return pagina_sincronizar(request, db)
