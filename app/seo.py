"""SEO: robots.txt, sitemap.xml y aviso a Google de las páginas viejas que ya no existen.

Todo se arma con el dominio que se está visitando: reybasar.mx da el de Rey Basar y una tienda con
marca propia (p. ej. sylene.mx) da solo su catálogo, porque catalogo.listar ya filtra por tienda.
El sitemap se genera en cada visita: un producto nuevo aparece solo y uno vendido sale solo.
"""
import re
from xml.sax.saxutils import escape

from fastapi import APIRouter, Depends, Request
from fastapi.responses import PlainTextResponse, Response

from . import catalogo
from .web import get_db, menu_categorias, subcategorias_tienda

router = APIRouter()

# Páginas que no sirven en Google: carrito, pago, cuenta del cliente, búsquedas, paneles.
# El admin no se menciona: su dirección es secreta y sus páginas ya llevan "noindex".
NO_RASTREAR = ("/carrito", "/checkout", "/cuenta", "/buscar", "/api/", "/vendedor", "/apartado")

PAGINAS_FIJAS = [("", "daily", "1.0"), ("nuevos", "daily", "0.8"), ("usados", "daily", "0.8"),
                 ("descuentos", "daily", "0.6"), ("quiero-vender", "monthly", "0.5"),
                 ("sobre-nosotros", "yearly", "0.4"), ("preguntas-frecuentes", "monthly", "0.4"),
                 ("aviso-de-privacidad", "yearly", "0.1"), ("terminos-y-condiciones", "yearly", "0.1")]


def _raiz(request: Request) -> str:
    return str(request.base_url).rstrip("/")


def _absoluta(raiz: str, url: str) -> str:
    if url.startswith("//"):
        return "https:" + url
    return url if url.startswith("http") else raiz + "/" + url.lstrip("/")


@router.get("/robots.txt", include_in_schema=False)
def robots(request: Request):
    lineas = ["User-agent: *", "Allow: /"] + [f"Disallow: {r}" for r in NO_RASTREAR]
    lineas += ["", f"Sitemap: {_raiz(request)}/sitemap.xml", ""]
    return PlainTextResponse("\n".join(lineas), headers={"Cache-Control": "public, max-age=3600"})


@router.get("/sitemap.xml", include_in_schema=False)
def sitemap(request: Request, db=Depends(get_db)):
    raiz = _raiz(request)

    def url(ruta: str, frecuencia: str, prioridad: str, extra: str = "", fecha: str = "") -> str:
        f = f"<lastmod>{fecha}</lastmod>" if fecha else ""
        return (f"<url><loc>{escape(raiz + '/' + ruta)}</loc>{f}<changefreq>{frecuencia}</changefreq>"
                f"<priority>{prioridad}</priority>{extra}</url>")

    partes = [url(r, fr, pr) for r, fr, pr in PAGINAS_FIJAS]
    subs = subcategorias_tienda(db)
    for clave, _ in menu_categorias(db):  # solo categorías con productos a la venta en esta tienda
        partes.append(url(f"categoria/{clave}", "daily", "0.7"))
        partes += [url(f"categoria/{clave}/{sub}", "daily", "0.6") for sub, _ in subs.get(clave, [])]
    for p in catalogo.listar(db):  # solo productos a la venta (sin vendidos, apartados ni ocultos)
        fotos = "".join(f"<image:image><image:loc>{escape(_absoluta(raiz, f.url))}</image:loc></image:image>"
                        for f in p.fotos[:5])
        fecha = p.creado.strftime("%Y-%m-%d") if p.creado else ""
        partes.append(url(f"producto/{p.slug}", "weekly", "0.8", fotos, fecha))
    xml = ('<?xml version="1.0" encoding="UTF-8"?>\n'
           '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" '
           'xmlns:image="http://www.google.com/schemas/sitemap-image/1.1">\n'
           + "\n".join(partes) + "\n</urlset>\n")
    return Response(xml, media_type="application/xml", headers={"Cache-Control": "public, max-age=900"})


# Direcciones de la tienda Magento de prueba que Google guardó (ropa de yoga, relojes, "Winclub").
# Se responden con 410 ("ya no existe, no vuelvas") en vez de 404 para que Google las borre más rápido.
_MAGENTO = re.compile(
    r"^/(customer|catalog|catalogsearch|checkout/cart|wishlist|review|sales|gear|women|men|training|"
    r"what-is-new|collections|promotions|cms|contact|admin_rb|newsletter|static/version|media/catalog)(/|$)"
    r"|\.html$"
    r"|^/[a-z0-9]+(-[a-z0-9]+)+/?$"  # productos de Magento en la raíz: /portia-capri, /didi-sport-watch
)


def es_pagina_vieja(ruta: str) -> bool:
    return bool(_MAGENTO.search(ruta))
