"""Admin › Caja de ahorro › Préstamos (parte 2).

Solo a socios, sin tope, del dinero disponible de la caja de su año:
    disponible = ahorros + intereses cobrados − capital prestado que falta por regresar.
El cálculo vive en app/caja_calculo.py. Nada se guarda "precalculado": cada pantalla recalcula
desde el préstamo y sus pagos, así nunca hay dos cifras que no cuadren.

Pagos: el interés se paga por meses completos, del más viejo al más nuevo, y solo se abona a capital
cuando los intereses están al corriente. Un préstamo capturado por error se borra (mientras no tenga
pagos); no hay "cancelar" porque un préstamo cancelado con dinero afuera descuadraba la caja."""
from datetime import datetime

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import func, select
from sqlalchemy.orm import selectinload

from .admin_extra import solo_admin
from .caja import MESES, _anio, en_caja, inicio_caja, texto_periodo, _fecha, _monto, _sincronizar, _volver, total_ahorrado
from .caja_calculo import Pago, calcular, cotizar_liquidacion, meses_por_pagar, r2
from .db import METODOS_PAGO_CAJA, CajaAnio, PagoPrestamo, PrestamoCaja, SocioCaja, Usuario, dinero
from .web import get_db, render

router = APIRouter(prefix="/admin/caja/prestamos")


# ---------------------------------------------------------------- cálculo
def _pagos(p: PrestamoCaja) -> list[Pago]:
    return [Pago(x.fecha.date(), float(x.capital or 0), float(x.interes or 0)) for x in p.pagos]


def estado(p: PrestamoCaja, dia=None):
    dia = dia or datetime.now().date()
    return calcular(float(p.monto), p.tasa, p.fecha.date(), _pagos(p), dia)


def liquidacion(p: PrestamoCaja, dia=None) -> dict:
    dia = dia or datetime.now().date()
    if p.estado != "activo":
        return {"capital": 0, "interes": 0, "total": 0}
    return cotizar_liquidacion(float(p.monto), p.tasa, p.fecha.date(), _pagos(p), dia)


def prestamos_de_caja(db, caja: CajaAnio) -> list[PrestamoCaja]:
    return list(db.scalars(select(PrestamoCaja).join(SocioCaja, SocioCaja.id == PrestamoCaja.socio_id)
                           .options(selectinload(PrestamoCaja.pagos),
                                    selectinload(PrestamoCaja.socio).selectinload(SocioCaja.usuario))
                           .where(SocioCaja.caja_id == caja.id)
                           .order_by(PrestamoCaja.fecha.desc(), PrestamoCaja.id.desc())))


def resumen_caja(db, caja: CajaAnio) -> dict:
    """Dinero de la caja: lo ahorrado más los intereses cobrados, menos el capital que sigue prestado."""
    prestamos = prestamos_de_caja(db, caja)
    prestado = r2(sum(float(p.monto) - sum(float(x.capital or 0) for x in p.pagos) for p in prestamos))
    intereses = r2(sum(float(x.interes or 0) for p in prestamos for x in p.pagos))
    ahorro = float(total_ahorrado(db, caja))
    return {"ahorro": dinero(ahorro), "intereses": dinero(intereses), "prestado": dinero(prestado),
            "disponible": dinero(r2(ahorro + intereses - prestado))}


def _actualizar_estado(p: PrestamoCaja) -> None:
    """Se marca pagado solo cuando ya no debe nada; si se borra un pago, se reabre."""
    hoy = datetime.now().date()
    e = estado(p, hoy)
    if e.liquidado:
        if p.estado != "pagado":
            p.estado = "pagado"
            p.fecha_pagado = p.pagos[-1].fecha if p.pagos else datetime.now()
    else:
        p.estado, p.fecha_pagado = "activo", None


# ---------------------------------------------------------------- páginas
@router.get("", response_class=HTMLResponse)
def lista(request: Request, anio: str = "", ver: str = "activos", ok: str = "", error: str = "",
          yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    from .caja import _anios
    a = _anio(anio, db)
    caja = _sincronizar(db, a)
    filas, socios, res = [], [], None
    hoy = datetime.now()
    if caja:
        res = resumen_caja(db, caja)
        for p in prestamos_de_caja(db, caja):
            if ver == "activos" and p.estado != "activo":
                continue
            filas.append((p, estado(p)))
        socios = sorted(db.scalars(select(SocioCaja).options(selectinload(SocioCaja.usuario))
                                   .where(SocioCaja.caja_id == caja.id)),
                        key=lambda s: (s.usuario.nombre or "").lower())
    sugerida = hoy if (caja and en_caja(caja.anio, datetime(hoy.year, hoy.month, hoy.day))) else None
    return render(request, "admin/caja_prestamos.html", anio=a, anios=_anios(db), caja=caja, filas=filas,
                  socios=socios, res=res, ver=ver, ok=ok, error=error,
                  hoy=sugerida.strftime("%Y-%m-%d") if sugerida else "", futura=datetime(hoy.year, hoy.month, hoy.day) < inicio_caja(a))


@router.post("/nuevo")
def nuevo(anio: str = Form(...), socio_id: str = Form(""), monto: str = Form(""), tasa: str = Form("10"),
          fecha: str = Form(""), nota: str = Form(""), yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    a = _anio(anio, db)
    caja = _sincronizar(db, a)
    url = "/admin/caja/prestamos"
    if caja is None:
        return _volver(url, anio=a, error="Esta caja todavía no tiene socios.")
    if caja.cerrada:
        return _volver(url, anio=a, error="La caja ya está cerrada.")
    s = db.get(SocioCaja, int(socio_id)) if socio_id.isdigit() else None
    if s is None or s.caja_id != caja.id:
        return _volver(url, anio=a, error="Elige al socio que recibe el préstamo.")
    m, f = _monto(monto), _fecha(fecha)
    try:
        t = round(float((tasa or "").replace("%", "").strip()), 4)
    except ValueError:
        t = -1
    if m is None or m <= 0:
        return _volver(url, anio=a, error="Escribe el monto del préstamo.")
    if not 0 <= t <= 100:
        return _volver(url, anio=a, error="La tasa mensual debe estar entre 0 y 100 %.")
    if f is None or not en_caja(caja.anio, f):
        return _volver(url, anio=a, error=f"La fecha del préstamo debe estar {texto_periodo(caja.anio)}.")
    if f.date() > datetime.now().date():
        return _volver(url, anio=a, error="La fecha del préstamo no puede ser futura.")
    disponible = resumen_caja(db, caja)["disponible"]
    if m - disponible > 0.004:
        return _volver(url, anio=a, error=f"La caja solo tiene ${disponible:,.2f} disponibles para prestar.")
    p = PrestamoCaja(socio_id=s.id, monto=m, tasa=t, fecha=f, nota=" ".join(nota.split())[:250], capturo_id=yo.id)
    db.add(p)
    db.commit()
    return RedirectResponse(f"/admin/caja/prestamos/{p.id}?ok=nuevo", 303)


@router.get("/{pid}", response_class=HTMLResponse)
def ver(pid: int, request: Request, ok: str = "", error: str = "",
        yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    p = db.get(PrestamoCaja, pid)
    if p is None:
        return RedirectResponse("/admin/caja/prestamos", 303)
    hoy = datetime.now().date()
    e = estado(p, hoy)
    return render(request, "admin/caja_prestamo.html", p=p, e=e, caja=p.socio.caja, liq=liquidacion(p, hoy),
                  por_pagar=meses_por_pagar(float(p.monto), p.tasa, p.fecha.date(), _pagos(p), hoy),
                  hoy=hoy.strftime("%Y-%m-%d"), metodos=METODOS_PAGO_CAJA, meses=MESES, ok=ok, error=error)


def _validar_fecha_pago(p: PrestamoCaja, f) -> str:
    if p.socio.caja.cerrada:
        return "La caja ya está cerrada."
    if p.estado != "activo":
        return "Este préstamo ya está pagado."
    if f is None:
        return "Escribe la fecha del pago."
    if f.date() > datetime.now().date():
        return "La fecha del pago no puede ser futura."
    if f.date() < p.fecha.date():
        return "La fecha del pago no puede ser anterior al préstamo."
    if p.pagos and f.date() < p.pagos[-1].fecha.date():
        return f"El último pago es del {p.pagos[-1].fecha.strftime('%d/%m/%Y')}: registra los pagos en orden."
    return ""


@router.post("/{pid}/pagar")
def pagar(pid: int, fecha: str = Form(""), meses: str = Form("0"), capital: str = Form(""),
          metodo: str = Form("efectivo"), nota: str = Form(""),
          yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    p = db.get(PrestamoCaja, pid)
    if p is None:
        return RedirectResponse("/admin/caja/prestamos", 303)
    url = f"/admin/caja/prestamos/{pid}"
    f = _fecha(fecha)
    err = _validar_fecha_pago(p, f)
    if err:
        return _volver(url, error=err)
    cap = _monto(capital) or 0
    pagos = _pagos(p)
    pendiente = calcular(float(p.monto), p.tasa, p.fecha.date(), pagos, f.date()).capital_pendiente
    if cap < 0 or cap - pendiente > 0.004:
        return _volver(url, error=f"El abono a capital no puede ser mayor a lo que falta (${pendiente:,.2f}).")
    debe = meses_por_pagar(float(p.monto), p.tasa, p.fecha.date(), pagos, f.date(), float(cap))
    n = int(meses) if meses.isdigit() else 0
    if n > len(debe):
        return _volver(url, error=f"Ese día solo debe {len(debe)} mes(es) de interés.")
    if cap > 0 and n < len(debe):
        total = r2(sum(m.debe for m in debe))
        return _volver(url, error=f"Para abonar a capital primero debe cubrir sus {len(debe)} mes(es) de interés "
                                  f"(${total:,.2f}).")
    interes = r2(sum(m.debe for m in debe[:n]))
    if interes + cap <= 0.004:
        return _volver(url, error="Elige cuántos meses de interés paga o escribe un abono a capital.")
    db.add(PagoPrestamo(prestamo_id=p.id, fecha=f, interes=dinero(interes), capital=dinero(cap),
                        metodo=metodo if metodo in dict(METODOS_PAGO_CAJA) else "efectivo",
                        nota=" ".join(nota.split())[:250], capturo_id=yo.id))
    db.flush()
    db.refresh(p)
    _actualizar_estado(p)
    db.commit()
    return _volver(url, ok="pagado" if p.estado == "pagado" else "pago")


@router.post("/{pid}/liquidar")
def liquidar(pid: int, fecha: str = Form(""), metodo: str = Form("efectivo"), nota: str = Form(""),
             yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    """Registra en un solo pago todo lo que debe ese día: capital pendiente + intereses atrasados."""
    p = db.get(PrestamoCaja, pid)
    if p is None:
        return RedirectResponse("/admin/caja/prestamos", 303)
    url = f"/admin/caja/prestamos/{pid}"
    f = _fecha(fecha)
    err = _validar_fecha_pago(p, f)
    if err:
        return _volver(url, error=err)
    q = liquidacion(p, f.date())
    db.add(PagoPrestamo(prestamo_id=p.id, fecha=f, interes=dinero(q["interes"]), capital=dinero(q["capital"]),
                        metodo=metodo if metodo in dict(METODOS_PAGO_CAJA) else "efectivo",
                        nota=(" ".join(nota.split()) or "Liquidación")[:250], capturo_id=yo.id))
    db.flush()
    db.refresh(p)
    _actualizar_estado(p)
    db.commit()
    return _volver(url, ok="pagado")


@router.post("/pagos/{gid}/borrar")
def borrar_pago(gid: int, yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    """Para corregir: solo el último pago, así los meses que cubrieron los anteriores no se mueven."""
    g = db.get(PagoPrestamo, gid)
    if g is None:
        return RedirectResponse("/admin/caja/prestamos", 303)
    p = g.prestamo
    url = f"/admin/caja/prestamos/{p.id}"
    if p.socio.caja.cerrada:
        return _volver(url, error="La caja ya está cerrada.")
    if p.pagos[-1].id != g.id:
        return _volver(url, error="Solo se puede borrar el último pago.")
    db.delete(g)
    db.flush()
    db.refresh(p)
    _actualizar_estado(p)
    db.commit()
    return _volver(url, ok="pago_borrado")


@router.post("/{pid}/borrar")
def borrar(pid: int, yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    """Solo un préstamo capturado por error y sin pagos."""
    p = db.get(PrestamoCaja, pid)
    if p is None:
        return RedirectResponse("/admin/caja/prestamos", 303)
    a = p.socio.caja.anio
    if p.pagos or p.socio.caja.cerrada:
        return _volver(f"/admin/caja/prestamos/{pid}", error="No se puede borrar: ya tiene pagos.")
    db.delete(p)
    db.commit()
    return _volver("/admin/caja/prestamos", anio=a, ok="borrado")


@router.post("/{pid}/nota")
def guardar_nota(pid: int, nota: str = Form(""), yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    p = db.get(PrestamoCaja, pid)
    if p is not None:
        p.nota = " ".join(nota.split())[:250]
        db.commit()
    return _volver(f"/admin/caja/prestamos/{pid}", ok="nota")
