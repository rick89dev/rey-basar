"""Tiendas con marca propia ("marca blanca").

Un vendedor puede tener su propio dominio (p. ej. sylene.mx) que apunta a este mismo servidor.
Misma app, misma base de datos y mismo admin de Rey Basar; lo único que cambia según el dominio:
- la marca que se ve (nombre, logo, color, WhatsApp);
- el catálogo: solo sus productos y los de otros vendedores que incluyó en "Mi catálogo";
- los pedidos quedan a nombre de su tienda (y ella gana la comisión de lo que revende).
Si el dominio no es de ningún vendedor, todo funciona exactamente como Rey Basar.
"""
import contextvars
import re
import time
from dataclasses import dataclass

from . import config


@dataclass(frozen=True)
class Marca:
    vid: int | None        # vendedor dueño de la tienda; None = Rey Basar
    nombre: str
    logo: str              # URL del logo (vacío = se muestra el nombre en texto)
    whatsapp: str          # con lada de país, solo dígitos
    color: str             # color de acento (#rrggbb) o vacío
    dominio: str = ""
    tema: str = ""         # estilo de la tienda: "" (Rey Basar) o uno de TEMAS
    ga: str = ""           # ID de medición de Google Analytics 4 (G-...); vacío = sin Analytics
    gtm: str = ""          # contenedor de Google Tag Manager (GTM-...); vacío = sin Tag Manager

    @property
    def es_rb(self) -> bool:
        return self.vid is None


REY_BASAR = Marca(None, "ReyBasar", "/static/img/logo-blanco-420.webp", config.WHATSAPP, "", ga=config.GA_ID, gtm=config.GTM_ID)
marca_actual: contextvars.ContextVar[Marca] = contextvars.ContextVar("marca_actual", default=REY_BASAR)

TEMAS = {"": "Rey Basar (clásico)", "femenino": "Femenino (boutique de mujer)"}
_cache: dict = {"t": 0.0, "dominios": {}}
DOMINIO_RE = re.compile(r"^(?=.{4,120}$)([a-z0-9-]+\.)+[a-z]{2,}$")
GA_RE = re.compile(r"^G-[A-Z0-9]{4,16}$")
GTM_RE = re.compile(r"^GTM-[A-Z0-9]{4,12}$")


def normalizar(host: str) -> str:
    host = (host or "").strip().lower()
    for pre in ("https://", "http://"):
        host = host.removeprefix(pre)
    host = host.split("/")[0].split(":")[0].rstrip(".")
    return host[4:] if host.startswith("www.") else host


def whatsapp_de(telefono: str) -> str:
    d = "".join(c for c in (telefono or "") if c.isdigit())
    return ("52" + d) if len(d) == 10 else (d or config.WHATSAPP)


def invalidar() -> None:
    _cache["t"] = 0.0


def _dominios() -> dict:
    if time.time() - _cache["t"] > 60:
        from sqlalchemy import select
        from .db import SessionLocal, Vendedor
        d = {}
        with SessionLocal() as db:
            for v in db.scalars(select(Vendedor).where(Vendedor.dominio != "", Vendedor.activo.is_(True))):
                dom = normalizar(v.dominio)
                d[dom] = Marca(v.id, (v.marca_nombre or v.nombre).strip(), v.marca_logo or "",
                               whatsapp_de(v.marca_whatsapp or v.telefono), v.marca_color or "", dom,
                               v.marca_tema if v.marca_tema in TEMAS else "", v.marca_ga or "", v.marca_gtm or "")
        _cache.update(t=time.time(), dominios=d)
    return _cache["dominios"]


def marca_de_host(host: str) -> Marca:
    try:
        return _dominios().get(normalizar(host), REY_BASAR)
    except Exception:  # tabla sin columnas todavía (antes de init_db) u otro error: Rey Basar
        return REY_BASAR


class MarcaPorDominio:
    """Middleware: decide la marca por el dominio. En la tienda de un vendedor no hay admin ni API."""

    BLOQUEADAS = ("/admin", "/api/productos")
    A_INICIO = ("/quiero-vender", "/vender", "/sobre-nosotros")

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        host = next((v.decode("latin-1") for k, v in scope.get("headers", []) if k == b"host"), "")
        m = marca_de_host(host)
        if not m.es_rb:
            ruta = scope["path"]
            adm = config.ADMIN_PATH.rstrip("/")
            if any(ruta == b or ruta.startswith(b + "/") for b in (*self.BLOQUEADAS, adm)):
                return await self._responder(send, 404, [], "No encontrado")
            if ruta == "/vendedor" or ruta.startswith("/vendedor/"):  # el panel vive en Rey Basar
                return await self._responder(send, 302, [(b"location", (config.SITIO_URL.rstrip("/") + ruta).encode())], "")
            if ruta in self.A_INICIO:
                return await self._responder(send, 302, [(b"location", b"/")], "")
        token = marca_actual.set(m)
        try:
            await self.app(scope, receive, send)
        finally:
            marca_actual.reset(token)

    @staticmethod
    async def _responder(send, status, headers, cuerpo):
        await send({"type": "http.response.start", "status": status,
                    "headers": [(b"content-type", b"text/plain; charset=utf-8"), *headers]})
        await send({"type": "http.response.body", "body": cuerpo.encode()})
