"""Mi cuenta › Mi caja de ahorro (parte 4): lo que ve el socio.

Dos pestañas: Ahorros (historial de sus depósitos) y Préstamos (dinero disponible para préstamos de la
caja y sus préstamos; al dar clic en uno ve su historial). Cada socio ve SOLO lo suyo: de la caja
únicamente el dinero disponible para préstamos, nunca el ahorro de otros socios."""
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from .caja import indice_mes, meses_caja
from .caja_prestamos import estado, liquidacion, resumen_caja
from .cuenta import requiere_usuario
from .db import CajaAnio, PrestamoCaja, RepartoCaja, SocioCaja, Usuario, dinero
from .web import get_db, render

router = APIRouter(prefix="/cuenta/caja")
router_publico = APIRouter()


@router_publico.get("/caja-de-ahorro", response_class=HTMLResponse)
def reglas(request: Request):
    """Página pública con la dinámica y los términos de la caja de ahorro."""
    return render(request, "legal/caja_ahorro.html")


def mis_socios(db, u: Usuario) -> list[SocioCaja]:
    """Las cajas (años) en las que la persona es socia, la más reciente primero."""
    return list(db.scalars(select(SocioCaja).join(CajaAnio, CajaAnio.id == SocioCaja.caja_id)
                           .options(selectinload(SocioCaja.caja), selectinload(SocioCaja.depositos))
                           .where(SocioCaja.usuario_id == u.id).order_by(CajaAnio.anio.desc())))


def es_socio(db, u: Usuario) -> bool:
    return bool(u.caja_ahorro or mis_socios(db, u))


def contexto_caja(db, u: Usuario, anio: str = "") -> dict:
    """Lo que muestran las pestañas Mis ahorros y Préstamos de Mi cuenta (solo datos del socio)."""
    socios = mis_socios(db, u)
    if not socios:
        return {"s": None, "socios": []}
    s = next((x for x in socios if str(x.caja.anio) == anio), socios[0])
    ahorrado = dinero(sum(d.monto for d in s.depositos) or 0)
    por_mes = [0] * 13
    for d in s.depositos:
        i = indice_mes(s.caja.anio, d.fecha)
        por_mes[i] = dinero(por_mes[i] + d.monto)
    prestamos = [(p, estado(p)) for p in db.scalars(
        select(PrestamoCaja).options(selectinload(PrestamoCaja.pagos))
        .where(PrestamoCaja.socio_id == s.id).order_by(PrestamoCaja.fecha.desc()))]
    reparto = db.scalar(select(RepartoCaja).where(RepartoCaja.caja_id == s.caja_id, RepartoCaja.socio_id == s.id)) \
        if s.caja.cerrada else None
    return {"s": s, "socios": socios, "ahorrado": ahorrado, "por_mes": por_mes, "meses": meses_caja(s.caja.anio),
            "prestamos": prestamos, "reparto": reparto, "disponible": resumen_caja(db, s.caja)["disponible"]}


@router.get("")
def mi_caja(tab: str = "ahorros", anio: str = "", u: Usuario = Depends(requiere_usuario)):
    """Las pestañas viven en Mi cuenta; esta dirección queda por si alguien la tiene guardada."""
    tab = tab if tab in ("ahorros", "prestamos") else "ahorros"
    return RedirectResponse(f"/cuenta?tab={tab}" + (f"&anio={anio}" if anio.isdigit() else ""), 303)


@router.get("/prestamos/{pid}", response_class=HTMLResponse)
def mi_prestamo(request: Request, pid: int, u: Usuario = Depends(requiere_usuario), db=Depends(get_db)):
    p = db.get(PrestamoCaja, pid)
    if p is None or p.socio.usuario_id != u.id:  # solo el dueño del préstamo
        raise HTTPException(404)
    hoy = datetime.now().date()
    return render(request, "cuenta/caja_prestamo.html", u=u, p=p, e=estado(p, hoy), liq=liquidacion(p, hoy))
