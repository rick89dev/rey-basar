"""Admin › Caja de ahorro › Cierre del año (parte 3).

En diciembre se entrega a cada socio su ahorro más su parte de los intereses cobrados por préstamos,
en proporción a lo que ahorró (ver repartir() en app/caja_calculo.py). El reparto se calcula de una
sola vez para todos y se guarda al cerrar: así queda fijo y nadie recibe de más ni de menos.

Antes de cerrar todos los préstamos deben estar liquidados (los socios saben que deben pagar antes de
la entrega): si alguno sigue activo, no se puede cerrar. Si se cerró por error, se puede reabrir."""
from datetime import datetime

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from .admin_extra import solo_admin
from .caja import _anio, _anios, _sincronizar, _volver, ahorro_por_socio
from .caja_calculo import repartir
from .caja_prestamos import estado, prestamos_de_caja, resumen_caja
from .db import CajaAnio, RepartoCaja, SocioCaja, Usuario, dinero
from .web import get_db, render

router = APIRouter(prefix="/admin/caja/cierre")


def calcular_reparto(db, caja: CajaAnio) -> list[dict]:
    """Vista previa (caja abierta) o reparto guardado (caja cerrada), ordenado por nombre."""
    if caja.cerrada:
        filas = db.scalars(select(RepartoCaja).options(selectinload(RepartoCaja.socio).selectinload(SocioCaja.usuario))
                           .where(RepartoCaja.caja_id == caja.id))
        lista = [{"socio": r.socio, "ahorro": r.ahorro, "porcentaje": r.porcentaje, "interes": r.interes,
                  "total": r.total} for r in filas]
    else:
        socios = list(db.scalars(select(SocioCaja).options(selectinload(SocioCaja.usuario))
                                 .where(SocioCaja.caja_id == caja.id)))
        ahorros = ahorro_por_socio(db, caja)
        bolsa = float(resumen_caja(db, caja)["intereses"])
        partes = repartir({s.id: float(ahorros.get(s.id, 0)) for s in socios}, bolsa)
        lista = []
        for s in socios:
            pct, parte = partes[s.id]
            ah = ahorros.get(s.id, 0)
            lista.append({"socio": s, "ahorro": ah, "porcentaje": pct, "interes": dinero(parte),
                          "total": dinero(float(ah) + parte)})
    return sorted(lista, key=lambda x: (x["socio"].usuario.nombre or "").lower())


@router.get("", response_class=HTMLResponse)
def ver(request: Request, anio: str = "", ok: str = "", error: str = "",
        yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    a = _anio(anio, db)
    caja = _sincronizar(db, a)
    filas, activos, res = [], [], None
    if caja:
        filas = calcular_reparto(db, caja)
        res = resumen_caja(db, caja)
        activos = [(p, estado(p)) for p in prestamos_de_caja(db, caja) if p.estado == "activo"]
    totales = {k: dinero(sum(float(f[k]) for f in filas) or 0) for k in ("ahorro", "interes", "total")}
    return render(request, "admin/caja_cierre.html", anio=a, anios=_anios(db), caja=caja, filas=filas,
                  activos=activos, res=res, totales=totales, ok=ok, error=error)


@router.post("/{anio}/cerrar")
def cerrar(anio: int, yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    caja = db.scalar(select(CajaAnio).where(CajaAnio.anio == anio))
    url = "/admin/caja/cierre"
    if caja is None or caja.cerrada:
        return _volver(url, anio=anio)
    if any(p.estado == "activo" for p in prestamos_de_caja(db, caja)):
        return _volver(url, anio=anio, error="activos")
    for f in calcular_reparto(db, caja):
        db.add(RepartoCaja(caja_id=caja.id, socio_id=f["socio"].id, ahorro=f["ahorro"],
                           porcentaje=f["porcentaje"], interes=f["interes"], total=f["total"]))
    caja.cerrada, caja.fecha_cierre = True, datetime.now()
    db.commit()
    return _volver(url, anio=anio, ok="cerrada")


@router.post("/{anio}/reabrir")
def reabrir(anio: int, yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    """Para corregir un cierre hecho por error: borra el reparto guardado y la caja vuelve a aceptar cambios."""
    caja = db.scalar(select(CajaAnio).where(CajaAnio.anio == anio))
    if caja and caja.cerrada:
        for r in db.scalars(select(RepartoCaja).where(RepartoCaja.caja_id == caja.id)):
            db.delete(r)
        caja.cerrada, caja.fecha_cierre = False, None
        db.commit()
    return _volver("/admin/caja/cierre", anio=anio, ok="reabierta")
