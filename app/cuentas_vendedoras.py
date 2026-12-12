"""Admin → cuánto me debe cada vendedora.

Hoy la mercancía la pone Rey Basar (Producto.invierte = "rb") y las vendedoras cobran las ventas.
En cada venta la vendedora se queda con su % de la GANANCIA (precio − costo real; Vendedor.pct_ganancia,
hoy 90%) y le debe a Rey Basar el resto: el costo real + su parte de la ganancia. Lo que ya entregó
(EntregaVendedor) se resta y queda el saldo pendiente.
"""
from datetime import datetime

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import select

from .admin_extra import solo_admin
from .db import EntregaVendedor, Producto, Usuario, Vendedor, Venta, dinero
from .web import get_db, render

router = APIRouter(prefix="/admin/cuentas-vendedoras")


def cuenta(db, v: Vendedor) -> dict:
    """Ventas de mercancía de Rey Basar que cobró la vendedora y cuánto le debe a Rey Basar."""
    ventas = list(db.scalars(select(Venta).join(Producto, Venta.producto_id == Producto.id)
                             .where(Producto.vendedor_id == v.id, Producto.invierte == "rb")
                             .order_by(Venta.fecha.desc(), Venta.id.desc())))
    pct = v.pct_ganancia if v.pct_ganancia is not None else 90
    filas, cobrado, costo, su_parte, sin_costo = [], 0, 0, 0, 0
    for x in ventas:
        c = (x.costo_unitario or 0) * x.cantidad
        if x.costo_unitario is None:
            sin_costo += 1
        gan = x.total - c
        parte = max(gan, 0) * pct / 100 if x.cantidad > 0 else gan * pct / 100  # devolución: se revierte
        filas.append({"venta": x, "costo": dinero(c), "ganancia": dinero(gan), "parte": dinero(parte),
                      "debe": dinero(x.total - parte)})
        cobrado += x.total
        costo += c
        su_parte += parte
    entregas = list(db.scalars(select(EntregaVendedor).where(EntregaVendedor.vendedor_id == v.id)
                               .order_by(EntregaVendedor.fecha.desc(), EntregaVendedor.id.desc())))
    entregado = sum(e.monto for e in entregas)
    debe = cobrado - su_parte
    return {"v": v, "pct": pct, "filas": filas, "piezas": sum(x.cantidad for x in ventas),
            "cobrado": dinero(cobrado), "costo": dinero(costo), "ganancia": dinero(cobrado - costo),
            "su_parte": dinero(su_parte), "rb_ganancia": dinero(cobrado - costo - su_parte),
            "debe": dinero(debe), "entregado": dinero(entregado), "saldo": dinero(debe - entregado),
            "entregas": entregas, "sin_costo": sin_costo}


def todas(db) -> list[dict]:
    return [cuenta(db, v) for v in db.scalars(select(Vendedor).order_by(Vendedor.nombre))]


def _fecha(v: str) -> datetime:
    try:
        return datetime.strptime(v, "%Y-%m-%d")
    except (TypeError, ValueError):
        return datetime.now()


@router.get("/{vid}", response_class=HTMLResponse)
def ver(request: Request, vid: int, ok: str = "", error: str = "", editar: int = 0,
        yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    v = db.get(Vendedor, vid)
    if not v:
        raise HTTPException(404)
    e = db.get(EntregaVendedor, editar) if editar else None
    return render(request, "admin/cuenta_vendedora.html", k=cuenta(db, v), ok=ok, error=error,
                  editar=e if e and e.vendedor_id == v.id else None, hoy=datetime.now().strftime("%Y-%m-%d"))


@router.post("/{vid}/pct")
def guardar_pct(vid: int, pct: str = Form(""), yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    v = db.get(Vendedor, vid)
    if not v:
        raise HTTPException(404)
    try:
        n = int(float(pct))
    except ValueError:
        n = -1
    if not 0 <= n <= 100:
        return RedirectResponse(f"/admin/cuentas-vendedoras/{vid}?error=El+porcentaje+debe+ser+de+0+a+100", 303)
    v.pct_ganancia = n
    db.commit()
    return RedirectResponse(f"/admin/cuentas-vendedoras/{vid}?ok=pct", 303)


@router.post("/{vid}/entrega")
def guardar_entrega(vid: int, monto: str = Form(""), fecha: str = Form(""), nota: str = Form(""),
                    eid: str = Form(""), yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    v = db.get(Vendedor, vid)
    if not v:
        raise HTTPException(404)
    try:
        m = dinero(monto) or 0
    except ValueError:
        m = 0
    if m <= 0:
        return RedirectResponse(f"/admin/cuentas-vendedoras/{vid}?error=Escribe+un+monto+mayor+a+0", 303)
    if eid.isdigit():
        e = db.get(EntregaVendedor, int(eid))
        if not e or e.vendedor_id != v.id:
            raise HTTPException(404)
    else:
        e = EntregaVendedor(vendedor_id=v.id)
        db.add(e)
    e.monto, e.fecha, e.nota = m, _fecha(fecha), nota.strip()[:250]
    db.commit()
    return RedirectResponse(f"/admin/cuentas-vendedoras/{vid}?ok=entrega", 303)


@router.post("/{vid}/entrega/{eid}/borrar")
def borrar_entrega(vid: int, eid: int, yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    e = db.get(EntregaVendedor, eid)
    if not e or e.vendedor_id != vid:
        raise HTTPException(404)
    db.delete(e)
    db.commit()
    return RedirectResponse(f"/admin/cuentas-vendedoras/{vid}?ok=borrada", 303)
