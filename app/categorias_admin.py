"""Admin → Catálogo → Categorías: imagen, título y texto que se ven al compartir el enlace
de una categoría (vista previa de WhatsApp y Facebook, etiquetas og:). Una por tienda."""
import secrets
from io import BytesIO

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import select

from . import config
from .admin_extra import solo_admin
from .config import CATEGORIA_NOMBRE, CATEGORIAS, SUBCATEGORIAS
from .db import CategoriaCompartir, Usuario, Vendedor
from .web import get_db, render

router = APIRouter(prefix="/admin/categorias")

ANCHO, ALTO = 1200, 630  # tamaño recomendado por Facebook y WhatsApp para la vista previa
CARPETA = "categorias"


def lugares() -> list[tuple[str, str, str]]:
    """(clave, sub, nombre) de cada categoría y subcategoría de la tienda, en orden del menú."""
    filas = []
    for k, n in CATEGORIAS:
        filas.append((k, "", n))
        filas += [(k, s, f"{n} · {sn}") for s, sn in SUBCATEGORIAS.get(k, [])]
    return filas


def para_compartir(db, tienda: int, clave: str, sub: str = "") -> CategoriaCompartir | None:
    """Lo que se usa al compartir /categoria/<clave>[/<sub>] en esa tienda. Una subcategoría
    sin imagen propia usa la de su categoría. None = vista previa normal de la tienda."""
    filas = db.scalars(select(CategoriaCompartir).where(
        CategoriaCompartir.tienda == tienda, CategoriaCompartir.clave == clave,
        CategoriaCompartir.sub.in_({sub, ""}))).all()
    por_sub = {f.sub: f for f in filas}
    return por_sub.get(sub) or por_sub.get("")


def _tiendas(db) -> list[tuple[int, str]]:
    vs = db.scalars(select(Vendedor).where(Vendedor.dominio != "").order_by(Vendedor.nombre)).all()
    return [(0, "Rey Basar")] + [(v.id, f"{(v.marca_nombre or v.nombre).strip()} ({v.dominio})") for v in vs]


def _guardar_imagen(datos: bytes) -> str:
    """Recorta al centro y deja la imagen en 1200×630 JPG (ligera, para que WhatsApp sí la muestre)."""
    from PIL import Image, ImageOps
    img = ImageOps.exif_transpose(Image.open(BytesIO(datos)))
    if img.mode in ("RGBA", "LA", "P"):
        img = img.convert("RGBA")
        fondo = Image.new("RGB", img.size, (255, 255, 255))
        fondo.paste(img, mask=img.split()[-1])
        img = fondo
    img = ImageOps.fit(img.convert("RGB"), (ANCHO, ALTO), Image.LANCZOS)
    carpeta = config.MEDIA_DIR / CARPETA
    carpeta.mkdir(parents=True, exist_ok=True)
    # Nombre nuevo en cada cambio: Facebook y WhatsApp ven una imagen distinta y no usan la vieja.
    nombre = f"{secrets.token_hex(6)}.jpg"
    img.save(carpeta / nombre, "JPEG", quality=85, optimize=True, progressive=True)
    return f"/media/{CARPETA}/{nombre}"


def _borrar_archivo(ruta: str) -> None:
    if (ruta or "").startswith(f"/media/{CARPETA}/"):
        (config.MEDIA_DIR / ruta.removeprefix("/media/")).unlink(missing_ok=True)


@router.get("", response_class=HTMLResponse)
def lista(request: Request, tienda: int = 0, editar: str = "", ok: str = "", error: str = "",
          yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    tiendas = _tiendas(db)
    if tienda not in dict(tiendas):
        tienda = 0
    v = db.get(Vendedor, tienda) if tienda else None
    sitio = f"https://{v.dominio}" if v else config.SITIO_URL.rstrip("/")
    guardadas = {(f.clave, f.sub): f for f in db.scalars(
        select(CategoriaCompartir).where(CategoriaCompartir.tienda == tienda))}
    clave, _, sub = editar.partition("/")
    actual = None
    if clave in CATEGORIA_NOMBRE and (not sub or sub in dict(SUBCATEGORIAS.get(clave, []))):
        actual = (clave, sub, next(n for k, s, n in lugares() if k == clave and s == sub))
    return render(request, "admin/categorias.html", tiendas=tiendas, tienda=tienda, sitio=sitio,
                  lugares=lugares(), guardadas=guardadas, actual=actual,
                  f=guardadas.get((clave, sub)) if actual else None, ok=ok, error=error)


@router.post("/guardar")
async def guardar(tienda: int = Form(0), clave: str = Form(...), sub: str = Form(""),
                  titulo: str = Form(""), descripcion: str = Form(""), quitar_imagen: str = Form(""),
                  imagen: UploadFile | None = File(None), yo: Usuario = Depends(solo_admin),
                  db=Depends(get_db)):
    volver = f"/admin/categorias?tienda={tienda}"
    if clave not in CATEGORIA_NOMBRE or (sub and sub not in dict(SUBCATEGORIAS.get(clave, []))):
        return RedirectResponse(volver + "&error=categoria", 303)
    if tienda and not db.get(Vendedor, tienda):
        return RedirectResponse("/admin/categorias?error=tienda", 303)
    f = db.scalar(select(CategoriaCompartir).where(CategoriaCompartir.tienda == tienda,
                                                  CategoriaCompartir.clave == clave, CategoriaCompartir.sub == sub))
    if f is None:
        f = CategoriaCompartir(tienda=tienda, clave=clave, sub=sub, imagen="", titulo="", descripcion="")
        db.add(f)
    datos = await imagen.read() if imagen and imagen.filename else b""
    if datos:
        try:
            nueva = _guardar_imagen(datos)
        except Exception:
            return RedirectResponse(f"{volver}&editar={clave}/{sub}&error=imagen", 303)
        _borrar_archivo(f.imagen)
        f.imagen = nueva
    elif quitar_imagen:
        _borrar_archivo(f.imagen)
        f.imagen = ""
    f.titulo, f.descripcion = titulo.strip()[:120], " ".join(descripcion.split())[:250]
    if not (f.imagen or f.titulo or f.descripcion):  # todo vacío: vuelve a la vista previa normal
        db.delete(f)
    db.commit()
    return RedirectResponse(f"{volver}&ok=1#{clave}-{sub}", 303)
