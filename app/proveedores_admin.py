"""Catálogo → Proveedores: dónde se compra la mercancía.

Los de Rey Basar (vendedor_id vacío) son solo del admin. Cada vendedor tiene los suyos en
/vendedor/proveedores: solo él los ve (y el admin al revisar sus cuentas). Cada producto puede ligarse
a un proveedor desde su formulario, y cada lote siempre va ligado a uno."""
from types import SimpleNamespace

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import func, select

from .admin_extra import solo_admin
from .db import Lote, Producto, Proveedor, Usuario, Vendedor, proveedores_de_dueno
from .web import get_db, render

router = APIRouter(prefix="/admin/proveedores")
router_panel = APIRouter(prefix="/vendedor/proveedores")


def _ctx(admin: bool, v: Vendedor | None = None, db=None, dueno: str = "") -> SimpleNamespace:
    """El admin maneja los proveedores de Rey Basar y, eligiendo dueño, los de cualquier vendedor."""
    from .lotes import _ctx as ctx_lotes
    return ctx_lotes(admin, v, db, dueno)


def _mio(db, c, pid: int) -> Proveedor | None:
    pv = db.get(Proveedor, pid)
    return pv if pv and pv.vendedor_id == c.vid else None


def _lista(request, db, c, editar, ok, error):
    proveedores = proveedores_de_dueno(db, c.vid)
    conteo = dict(db.execute(select(Producto.proveedor_id, func.count()).where(
        Producto.proveedor_id.is_not(None)).group_by(Producto.proveedor_id)).all())
    lotes = dict(db.execute(select(Lote.proveedor_id, func.count()).where(
        Lote.proveedor_id.is_not(None)).group_by(Lote.proveedor_id)).all())
    actual = None
    if editar == "nuevo":
        actual = "nuevo"
    elif editar.isdigit():
        actual = _mio(db, c, int(editar))
    return render(request, "admin/proveedores.html", c=c, v=c.v, proveedores=proveedores, conteo=conteo,
                  lotes=lotes, actual=actual, ok=ok, error=error)


def _guardar(db, c, pid, nombre, contacto, telefono, direccion, notas, activo):
    B = c.B
    nombre = " ".join(nombre.split())[:120]
    if not nombre:
        return RedirectResponse(f"{B}/proveedores?error=nombre&{c.qs}", 303)
    if pid.isdigit():
        pv = _mio(db, c, int(pid))
        if pv is None:
            return RedirectResponse(f"{B}/proveedores?error=noexiste&{c.qs}", 303)
    else:
        pv = Proveedor(nombre=nombre, vendedor_id=c.vid)
        db.add(pv)
    pv.nombre = nombre
    pv.contacto = contacto.strip()[:120]
    pv.telefono = telefono.strip()[:20]
    pv.direccion = direccion.strip()[:250]
    pv.notas = notas.strip()
    pv.activo = bool(activo) if pid.isdigit() else True
    db.commit()
    return RedirectResponse(f"{B}/proveedores?ok=1&{c.qs}#prov-{pv.id}", 303)


def _eliminar(db, c, pid: int):
    """Solo se borra si ningún producto ni lote lo usa; si ya tiene, mejor desactivarlo."""
    B = c.B
    pv = _mio(db, c, pid)
    if pv is None:
        return RedirectResponse(f"{B}/proveedores?{c.qs}", 303)
    if db.scalar(select(func.count()).where(Producto.proveedor_id == pid)) or \
            db.scalar(select(func.count()).where(Lote.proveedor_id == pid)):
        return RedirectResponse(f"{B}/proveedores?error=con_productos&editar={pid}&{c.qs}#editar", 303)
    db.delete(pv)
    db.commit()
    return RedirectResponse(f"{B}/proveedores?ok=borrado&{c.qs}", 303)


# ---------------------------------------------------------------- admin (proveedores de Rey Basar)
@router.get("", response_class=HTMLResponse)
def lista(request: Request, editar: str = "", ok: str = "", error: str = "", vendedor: str = "",
          yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    return _lista(request, db, _ctx(True, db=db, dueno=vendedor), editar, ok, error)


@router.post("/guardar")
def guardar(pid: str = Form(""), nombre: str = Form(...), contacto: str = Form(""), telefono: str = Form(""),
            direccion: str = Form(""), notas: str = Form(""), activo: str = Form(""), vendedor: str = Form(""),
            yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    return _guardar(db, _ctx(True, db=db, dueno=vendedor), pid, nombre, contacto, telefono, direccion, notas, activo)


@router.post("/{pid}/eliminar")
def eliminar(pid: int, vendedor: str = "", yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    return _eliminar(db, _ctx(True, db=db, dueno=vendedor), pid)


# ---------------------------------------------------------------- vendedor (solo SUS proveedores)
def _vendedor(request: Request, db=Depends(get_db)) -> Vendedor:
    from .vendedores import vendedor_requerido
    return vendedor_requerido(request, db)


@router_panel.get("", response_class=HTMLResponse)
def panel_lista(request: Request, editar: str = "", ok: str = "", error: str = "",
                v: Vendedor = Depends(_vendedor), db=Depends(get_db)):
    return _lista(request, db, _ctx(False, v), editar, ok, error)


@router_panel.post("/guardar")
def panel_guardar(pid: str = Form(""), nombre: str = Form(...), contacto: str = Form(""), telefono: str = Form(""),
                  direccion: str = Form(""), notas: str = Form(""), activo: str = Form(""),
                  v: Vendedor = Depends(_vendedor), db=Depends(get_db)):
    return _guardar(db, _ctx(False, v), pid, nombre, contacto, telefono, direccion, notas, activo)


@router_panel.post("/{pid}/eliminar")
def panel_eliminar(pid: int, v: Vendedor = Depends(_vendedor), db=Depends(get_db)):
    return _eliminar(db, _ctx(False, v), pid)
