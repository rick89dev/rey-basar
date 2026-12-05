"""Piezas comunes de las rutas: plantillas, base de datos y usuario en sesión."""
from urllib.parse import quote

from fastapi import HTTPException, Request
from fastapi.templating import Jinja2Templates

from . import config
from .auth import usuario_actual, usuario_staff
from .config import BASE_DIR, CATEGORIAS, SUBCATEGORIAS
from .db import Producto, SessionLocal

APP_DIR = BASE_DIR / "app"
templates = Jinja2Templates(directory=APP_DIR / "templates")


def pesos(v) -> str:
    """$1,234 o, si lleva centavos, $1,234.50."""
    if v is None or v == "":
        return ""
    n = round(float(v), 2)
    return f"${n:,.2f}" if n != int(n) else f"${int(n):,}"


# Fotos de categoría: Unsplash (licencia libre, uso comercial permitido). Si existe
# app/static/img/categorias/foto-<clave>.jpg se usa la copia local (diseno/descargar_fotos.sh).
FOTOS_CATEGORIA = {
    "dama": "1612423284934-2850a4ea6b0f",       # blusas estampadas en ganchos de madera
    "caballero": "1489987707025-afc232f7ea0f",  # camisas colgadas
    "ninas": "1622290291720-ac961c43ee30",      # ropa de bebé rosa
    "ninos": "1622290319146-7b63df48a635",      # ropa de bebé azul
    "juguetes": "1596461404969-9ae70f2830c1",   # tren de madera
    "otros": "1540221652346-e5dd6b50f3e7",      # ropa en perchero de madera
    "demo": "1603252109303-2751441dd157",       # camisa blanca en gancho
}


def foto_categoria(clave: str, ancho: int = 900) -> str:
    local = APP_DIR / "static" / "img" / "categorias" / f"foto-{clave}.jpg"
    if local.exists():
        return f"/static/img/categorias/foto-{clave}.jpg"
    return (f"https://images.unsplash.com/photo-{FOTOS_CATEGORIA.get(clave, FOTOS_CATEGORIA['otros'])}"
            f"?w={ancho}&q=60&fit=crop&auto=format")


def _miniatura(url: str | None, ancho: int) -> str | None:
    """/media/<nombre>.jpg -> /media/<nombre>-<ancho>.webp si esa copia existe (fotos subidas antes no la tienen)."""
    from .catalogo import ruta_miniatura
    if not url or not url.startswith("/media/") or "/" in url[7:]:
        return None
    ruta = ruta_miniatura(url[7:], ancho)
    return f"/media/{ruta.name}" if ruta.exists() else None


def foto_mini(url: str | None, ancho: int = 400) -> str | None:
    """La foto en tamaño chico para tarjetas y miniaturas; si no hay copia, la original."""
    return _miniatura(url, ancho) or url


def foto_srcset(url: str | None) -> str:
    """srcset con las copias de 400 y 800px y la original (1600px). Vacío si la foto no tiene copias."""
    chica, media = _miniatura(url, 400), _miniatura(url, 800)
    if not chica or not media:
        return ""
    return f"{chica} 400w, {media} 800w, {url} 1600w"


def _version(nombre: str) -> str:
    """Huella del archivo estático: cambia sola cuando cambia el archivo (rompe la caché del navegador)."""
    import hashlib
    try:
        return hashlib.md5((APP_DIR / "static" / nombre).read_bytes()).hexdigest()[:8]
    except OSError:
        return "0"


ASSET_V = {"css": _version("rb.css"), "js": _version("rb.js"), "mg": _version("admin-mg.css"), "femenino": _version("temas/femenino.css"),
           "tienda": _version("tienda.css")}

templates.env.filters["pesos"] = pesos
templates.env.globals.update(ASSET_V=ASSET_V, cfg=config, CATEGORIAS=CATEGORIAS, SUBCATEGORIAS=SUBCATEGORIAS, quote=quote,
                             foto_categoria=foto_categoria, foto_mini=foto_mini, foto_srcset=foto_srcset, dict=dict)


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def o404(obj):
    if obj is None:
        raise HTTPException(404)
    return obj


def menu_categorias(db) -> list[tuple[str, str]]:
    """Categorías del menú: solo las que tienen productos a la venta en esta tienda
    (cuentan los de sus subcategorías). Una categoría vacía no se muestra."""
    from . import catalogo
    con = set(db.scalars(catalogo._base().with_only_columns(Producto.categoria).distinct()))
    return [(k, n) for k, n in CATEGORIAS if k in con]


def subcategorias_tienda(db) -> dict:
    """Solo las subcategorías con productos a la venta en esta tienda (dama incluye dama_*)."""
    from . import catalogo
    con = {sc or "" for sc in db.scalars(catalogo._base().with_only_columns(Producto.subcategoria).distinct())}
    return {c: [(k, n) for k, n in subs if any(x == k or x.startswith(k + "_") for x in con)]
            for c, subs in SUBCATEGORIAS.items()}


def render(request: Request, nombre: str, status_code: int = 200, **ctx):
    db = SessionLocal()
    try:
        ctx.setdefault("usuario", usuario_actual(request, db))
        ctx.setdefault("staff", usuario_staff(request, db))
        ctx.setdefault("menu", menu_categorias(db))
        from .marca import marca_actual
        ctx.setdefault("M", marca_actual.get())
        if ctx["M"].es_rb:  # GA4 y Tag Manager de Rey Basar: Admin › Configuración
            from dataclasses import replace
            from .claves import ga_id, gtm_id
            ctx["M"] = replace(ctx["M"], ga=ga_id(), gtm=gtm_id())
        if ctx["M"].es_rb and nombre.split("/")[0] not in ("admin", "vendedor"):
            from .facebook_catalogo import pixel_id
            ctx.setdefault("FB_PIXEL", pixel_id(db))
            from .google_merchant import verificacion  # etiqueta de verificación de Google (Admin → Configuración → Search Console)
            ctx.setdefault("GOOGLE_VERIF", verificacion(db))
            from .clarity import proyecto_id
            ctx.setdefault("CLARITY", proyecto_id(db))
        if nombre.split("/")[0] not in ("admin", "vendedor"):  # el admin necesita la lista completa
            ctx.setdefault("SUBCATEGORIAS", subcategorias_tienda(db))  # tienda: sin subcategorías vacías
        return templates.TemplateResponse(request, nombre, ctx, status_code=status_code)
    finally:
        db.close()
