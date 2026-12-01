"""Admin → Catálogo → Proveedores: dónde compra Rey Basar su mercancía.

Son solo del admin (Rey Basar): los vendedores externos no los ven ni los usan, porque su
mercancía es suya. Cada producto propio puede ligarse a un proveedor desde su formulario."""
from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import func, select

from .admin_extra import solo_admin
from .db import Producto, Proveedor, Usuario
from .web import get_db, render

router = APIRouter(prefix="/admin/proveedores")


@router.get("", response_class=HTMLResponse)
def lista(request: Request, editar: str = "", ok: str = "", error: str = "",
          yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    proveedores = list(db.scalars(select(Proveedor).order_by(Proveedor.activo.desc(), Proveedor.nombre)))
    conteo = dict(db.execute(select(Producto.proveedor_id, func.count()).where(
        Producto.proveedor_id.is_not(None)).group_by(Producto.proveedor_id)).all())
    actual = None
    if editar == "nuevo":
        actual = "nuevo"
    elif editar.isdigit():
        actual = db.get(Proveedor, int(editar))
    return render(request, "admin/proveedores.html", proveedores=proveedores, conteo=conteo,
                  actual=actual, ok=ok, error=error)


@router.post("/guardar")
def guardar(pid: str = Form(""), nombre: str = Form(...), contacto: str = Form(""), telefono: str = Form(""),
            direccion: str = Form(""), notas: str = Form(""), activo: str = Form(""),
            yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    nombre = " ".join(nombre.split())[:120]
    if not nombre:
        return RedirectResponse("/admin/proveedores?error=nombre", 303)
    if pid.isdigit():
        pv = db.get(Proveedor, int(pid))
        if pv is None:
            return RedirectResponse("/admin/proveedores?error=noexiste", 303)
    else:
        pv = Proveedor(nombre=nombre)
        db.add(pv)
    pv.nombre = nombre
    pv.contacto = contacto.strip()[:120]
    pv.telefono = telefono.strip()[:20]
    pv.direccion = direccion.strip()[:250]
    pv.notas = notas.strip()
    pv.activo = bool(activo) if pid.isdigit() else True
    db.commit()
    return RedirectResponse(f"/admin/proveedores?ok=1#prov-{pv.id}", 303)


@router.post("/{pid}/eliminar")
def eliminar(pid: int, yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    """Solo se borra si ningún producto lo usa; si ya tiene productos, mejor desactivarlo."""
    pv = db.get(Proveedor, pid)
    if pv is None:
        return RedirectResponse("/admin/proveedores", 303)
    if db.scalar(select(func.count()).where(Producto.proveedor_id == pid)):
        return RedirectResponse(f"/admin/proveedores?error=con_productos&editar={pid}#editar", 303)
    db.delete(pv)
    db.commit()
    return RedirectResponse("/admin/proveedores?ok=borrado", 303)
