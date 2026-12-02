"""Admin → Catálogo → Carruseles de portada: qué categoría muestra cada carrusel con banner
de la portada de Rey Basar (diseño de la tienda copiado de Magento)."""
from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from .admin_extra import solo_admin
from .categorias_admin import lugares
from .db import Ajuste, Usuario
from .web import get_db, render

router = APIRouter(prefix="/admin/portada")

# (clave del ajuste, título del carrusel, categoría por defecto "clave" o "clave/sub")
CARRUSELES = [
    ("carrusel_1", "Estrena sin gastar de más", "ropa"),
    ("carrusel_2", "Juguetes y diversión", "juguetes"),
]


def _validas() -> set[str]:
    return {f"{k}/{s}" if s else k for k, s, _ in lugares()}


def categoria_carrusel(db, clave: str) -> tuple[str, str]:
    """(categoría, subcategoría) elegida para el carrusel; si no hay ajuste válido, la de siempre."""
    defecto = dict((c, d) for c, _, d in CARRUSELES)[clave]
    a = db.get(Ajuste, clave)
    valor = a.valor if a and a.valor in _validas() else defecto
    cat, _, sub = valor.partition("/")
    return cat, sub


@router.get("", response_class=HTMLResponse)
def ver(request: Request, ok: str = "", yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    filas = [(c, t, "/".join(x for x in categoria_carrusel(db, c) if x)) for c, t, _ in CARRUSELES]
    return render(request, "admin/portada.html", filas=filas, lugares=lugares(), ok=ok)


@router.post("/guardar")
async def guardar(request: Request, yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    form = await request.form()
    validas = _validas()
    for clave, _, _ in CARRUSELES:
        valor = str(form.get(clave, ""))
        if valor not in validas:
            continue
        a = db.get(Ajuste, clave)
        if a is None:
            db.add(Ajuste(clave=clave, valor=valor))
        else:
            a.valor = valor
    db.commit()
    return RedirectResponse("/admin/portada?ok=1", 303)
