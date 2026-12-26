"""Admin → cuánto me debe cada vendedora.

Dic 2026: toda la mercancía es de Rey Basar. Las vendedoras venden como revendedoras: en cada venta ganan
su comisión de reventa (Producto.reventa_monto, hoy 90% de la GANANCIA = precio − costo real), que queda
guardada en la venta (Venta.comision_reventa, por pieza).
- Si la vendedora cobró (Venta.cobro_vendedor_id), le debe a Rey Basar lo cobrado menos su comisión.
- Si cobró Rey Basar (pedido web que entregó la tienda), Rey Basar le debe a ella su comisión (se resta).
Lo que ya entregó (EntregaVendedor) se resta y queda el saldo pendiente.
"""
from datetime import datetime

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import or_, select

from .admin_extra import solo_admin
from .db import EntregaVendedor, Usuario, Vendedor, Venta, dinero
from .web import get_db, render

router = APIRouter(prefix="/admin/cuentas-vendedoras")


def cuenta(db, v: Vendedor) -> dict:
    """Ventas que consiguió o cobró la vendedora y cuánto le debe a Rey Basar."""
    ventas = list(db.scalars(select(Venta).where(or_(Venta.cobro_vendedor_id == v.id, Venta.revendedor_id == v.id))
                             .order_by(Venta.fecha.desc(), Venta.id.desc())))
    filas, cobrado, costo, su_parte, sin_costo, rb_cobro = [], 0, 0, 0, 0, 0
    for x in ventas:
        c = (x.costo_unitario or 0) * x.cantidad
        if x.costo_unitario is None:
            sin_costo += 1
        cobro_ella = x.cobro_vendedor_id == v.id
        parte = (x.comision_reventa or 0) * x.cantidad if x.revendedor_id == v.id else 0
        total = x.total if cobro_ella else 0
        pr = x.producto
        base = dinero(pr.costo * x.cantidad) if pr is not None and pr.costo is not None and x.costo_unitario is not None else None
        filas.append({"venta": x, "costo": dinero(c), "ganancia": dinero(x.total - c), "parte": dinero(parte),
                      "cobro_ella": cobro_ella, "debe": dinero(total - parte),
                      # desglose: lo que se pagó por el producto, los gastos del lote que se le sumaron
                      # y la parte de la ganancia que le queda a Rey Basar (hoy el 10%)
                      "costo_base": base, "gastos": None if base is None else dinero(c - base),
                      "rb_ganancia": dinero(x.total - c - parte), "rb_total": dinero(x.total - parte)})
        cobrado += total
        rb_cobro += 0 if cobro_ella else x.total
        costo += c
        su_parte += parte
    entregas = list(db.scalars(select(EntregaVendedor).where(EntregaVendedor.vendedor_id == v.id)
                               .order_by(EntregaVendedor.fecha.desc(), EntregaVendedor.id.desc())))
    entregado = sum(e.monto for e in entregas)
    vendido = cobrado + rb_cobro
    debe = cobrado - su_parte
    _marcar_pagadas(filas, entregado)
    return {"v": v, "filas": filas, "piezas": sum(x.cantidad for x in ventas),
            "cobrado": dinero(cobrado), "rb_cobro": dinero(rb_cobro), "vendido": dinero(vendido),
            "costo": dinero(costo), "ganancia": dinero(vendido - costo),
            "su_parte": dinero(su_parte), "rb_ganancia": dinero(vendido - costo - su_parte),
            "debe": dinero(debe), "entregado": dinero(entregado), "saldo": dinero(debe - entregado),
            "entregas": entregas, "sin_costo": sin_costo}


def _marcar_pagadas(filas: list, entregado) -> None:
    """Pone a cada venta su estado: pagada, pendiente o parcial (con lo que falta).
    Las entregas no van ligadas a ventas, así que se aplican de la venta más vieja a la más nueva.
    Lo que Rey Basar le debe a ella (su comisión de ventas que cobró RB, debe < 0) también cubre ventas,
    así lo pendiente siempre suma lo mismo que el saldo."""
    bolsa = dinero(entregado + sum(-f["debe"] for f in filas if f["debe"] < 0))
    for f in reversed(filas):  # filas viene de la más nueva a la más vieja
        if f["debe"] < 0:
            f["estado"], f["falta"] = "credito", 0
        elif f["debe"] == 0:
            f["estado"], f["falta"] = "", 0
        else:
            cubre = min(bolsa, f["debe"])
            bolsa = dinero(bolsa - cubre)
            f["falta"] = dinero(f["debe"] - cubre)
            f["estado"] = "pagada" if f["falta"] <= 0 else ("pendiente" if cubre <= 0 else "parcial")


def todas(db) -> list[dict]:
    return [cuenta(db, v) for v in db.scalars(select(Vendedor).order_by(Vendedor.nombre))]


def _fecha(v: str) -> datetime:
    try:
        return datetime.strptime(v, "%Y-%m-%d")
    except (TypeError, ValueError):
        return datetime.now()


@router.get("/{vid}", response_class=HTMLResponse)
def ver(request: Request, vid: int, ok: str = "", error: str = "", editar: int = 0, solo: str = "",
        yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    v = db.get(Vendedor, vid)
    if not v:
        raise HTTPException(404)
    e = db.get(EntregaVendedor, editar) if editar else None
    k = cuenta(db, v)
    pendientes = [f for f in k["filas"] if f.get("falta", 0) > 0]
    filas = pendientes if solo == "pendientes" else k["filas"]
    return render(request, "admin/cuenta_vendedora.html", k=k, ok=ok, error=error, filas=filas, solo=solo,
                  n_pend=len(pendientes), suma_pend=dinero(sum(f["falta"] for f in pendientes)),
                  editar=e if e and e.vendedor_id == v.id else None, hoy=datetime.now().strftime("%Y-%m-%d"))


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


def dinero_real(db, fin: dict) -> dict:
    """Panel de Rey Basar: cuánto dinero de verdad te ha llegado (no solo lo vendido).
    Recibido = ventas que cobraste tú (de pedidos ya pagados o por fuera) + entregas de las vendedoras.
    Por cobrar a vendedoras = lo que cobraron − su comisión − lo que ya te entregaron.
    Balance = recibido − inversión total."""
    from .db import Pedido
    tuyas = list(db.scalars(select(Venta).where(Venta.cobro_vendedor_id.is_(None))))
    pagados = set(db.scalars(select(Pedido.id).where(Pedido.pagado.is_(True))))
    cobrado_rb = sum(x.total for x in tuyas if not x.pedido_id or x.pedido_id in pagados)
    pend_rb = sum(x.total for x in tuyas if x.pedido_id and x.pedido_id not in pagados)
    cuentas = todas(db)
    entregado = sum(k["entregado"] for k in cuentas)
    recibido = dinero(cobrado_rb + entregado)
    inversion = fin["inversion"]
    return {"cuentas": cuentas, "cobrado_rb": dinero(cobrado_rb), "pend_rb": dinero(pend_rb),
            "entregado": dinero(entregado), "recibido": recibido,
            "cobrado_vendedoras": dinero(sum(k["cobrado"] for k in cuentas)),
            "por_cobrar_vendedoras": dinero(sum(k["saldo"] for k in cuentas)),
            "comisiones": dinero(sum(k["su_parte"] for k in cuentas)),
            "balance": dinero(recibido - inversion),
            "recibido_pct": round(100 * recibido / inversion) if inversion else 0,
            "mercancia_sola": dinero(fin["mercancia"] - fin["gastos_lotes"])}
