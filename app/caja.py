"""Admin › Caja de ahorro (parte 1: socios y ahorros).

Una caja por año: la caja del año N acepta movimientos desde el 1 de diciembre del año N-1
(arranca antes de enero) hasta el 31 de diciembre del año N. Los socios depositan lo que quieren y pueden; el ahorro es
forzoso: no hay retiros, el dinero sale solo en la entrega de diciembre (parte 3). Los préstamos
(parte 2) solo se dan a socios y salen del dinero de la caja.

Quién es socio se decide en Admin › Usuarios › Clientes (casilla "Caja de ahorro", solo clientes con
cuenta): los marcados aparecen solos en la caja del año. Solo el admin maneja la caja. Cada socio verá
únicamente su propio ahorro (parte 4)."""
import re
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import func, select
from sqlalchemy.orm import selectinload

from .admin_extra import solo_admin
from .db import CajaAnio, DepositoCaja, SocioCaja, Usuario, dinero
from .web import get_db, render

router = APIRouter(prefix="/admin/caja")

MESES = ["Ene", "Feb", "Mar", "Abr", "May", "Jun", "Jul", "Ago", "Sep", "Oct", "Nov", "Dic"]


def inicio_caja(anio: int) -> datetime:
    """La caja del año N arranca el 1 de diciembre del año anterior (decisión del 15-dic-2026)."""
    return datetime(anio - 1, 12, 1)


def fin_caja(anio: int) -> datetime:
    return datetime(anio, 12, 31)


def en_caja(anio: int, fecha: datetime) -> bool:
    return inicio_caja(anio) <= fecha < fin_caja(anio) + timedelta(days=1)


def texto_periodo(anio: int) -> str:
    return f"del 1 de diciembre de {anio - 1} al 31 de diciembre de {anio}"


def meses_caja(anio: int) -> list[str]:
    """13 columnas: diciembre del año anterior y luego enero a diciembre."""
    return [f"Dic {str(anio - 1)[2:]}"] + MESES


def indice_mes(anio: int, fecha: datetime) -> int:
    return 0 if fecha.year < anio else fecha.month


# ---------------------------------------------------------------- ayudas
def _anio_por_omision(db) -> int:
    """La caja más reciente; si aún no hay ninguna, la del año que sigue en diciembre (se arma antes de enero)."""
    ultima = db.scalar(select(func.max(CajaAnio.anio)))
    if ultima:
        return ultima
    hoy = datetime.now()
    return hoy.year + 1 if hoy.month == 12 else hoy.year


def _anio(valor, db) -> int:
    try:
        a = int(str(valor).strip())
    except (TypeError, ValueError):
        return _anio_por_omision(db)
    return a if 2000 <= a <= 2100 else _anio_por_omision(db)


def _caja(db, anio: int) -> CajaAnio | None:
    return db.scalar(select(CajaAnio).where(CajaAnio.anio == anio))


def _fecha(valor: str) -> datetime | None:
    try:
        return datetime.strptime((valor or "").strip()[:10], "%Y-%m-%d")
    except ValueError:
        return None


def _monto(valor: str):
    limpio = re.sub(r"[^\d.]", "", valor or "")
    try:
        return dinero(limpio) if limpio else None
    except ValueError:
        return None


def _volver(url: str, **qs) -> RedirectResponse:
    partes = "&".join(f"{k}={v}" for k, v in qs.items() if v not in (None, ""))
    return RedirectResponse(f"{url}{'?' + partes if partes else ''}", 303)


def _sincronizar(db, anio: int) -> CajaAnio | None:
    """Los socios de una caja abierta son los clientes marcados en Usuarios › Clientes.

    Agrega a los marcados que falten y quita a los desmarcados que no tengan depósitos. La caja de un
    año nuevo se crea sola en cuanto hay alguien marcado (no se crean cajas de años ya pasados)."""
    caja = _caja(db, anio)
    marcados = set(db.scalars(select(Usuario.id).where(Usuario.caja_ahorro.is_(True), Usuario.rol == "cliente")))
    if caja is None:
        if not marcados or anio < _anio_por_omision(db):
            return None
        caja = CajaAnio(anio=anio)
        db.add(caja)
        db.flush()
    if caja.cerrada:
        return caja
    filas = list(db.scalars(select(SocioCaja).where(SocioCaja.caja_id == caja.id)))
    ya = {f.usuario_id for f in filas}
    for uid in marcados - ya:
        db.add(SocioCaja(caja_id=caja.id, usuario_id=uid))
    for f in filas:
        if f.usuario_id not in marcados and not f.depositos and not _tiene_prestamos(db, f):
            db.delete(f)
    db.commit()
    return caja


def _tiene_prestamos(db, s: SocioCaja) -> bool:
    from .db import PrestamoCaja
    return bool(db.scalar(select(func.count(PrestamoCaja.id)).where(PrestamoCaja.socio_id == s.id)))


def puede_dejar_caja(db, u: Usuario) -> bool:
    """Un socio deja la caja solo si no tiene depósitos ni préstamos en una caja abierta."""
    from .db import PrestamoCaja
    con_prestamo = db.scalar(select(func.count(PrestamoCaja.id))
                             .join(SocioCaja, SocioCaja.id == PrestamoCaja.socio_id)
                             .join(CajaAnio, CajaAnio.id == SocioCaja.caja_id)
                             .where(SocioCaja.usuario_id == u.id, CajaAnio.cerrada.is_(False)))
    if con_prestamo:
        return False
    con_dinero = db.scalar(select(func.count(DepositoCaja.id))
                           .join(SocioCaja, SocioCaja.id == DepositoCaja.socio_id)
                           .join(CajaAnio, CajaAnio.id == SocioCaja.caja_id)
                           .where(SocioCaja.usuario_id == u.id, CajaAnio.cerrada.is_(False)))
    return not con_dinero


def ahorro_por_socio(db, caja: CajaAnio) -> dict[int, float]:
    """Total ahorrado por cada socio de la caja (socio_id → pesos)."""
    filas = db.execute(select(DepositoCaja.socio_id, func.sum(DepositoCaja.monto))
                       .join(SocioCaja, SocioCaja.id == DepositoCaja.socio_id)
                       .where(SocioCaja.caja_id == caja.id)
                       .group_by(DepositoCaja.socio_id)).all()
    return {sid: dinero(total or 0) for sid, total in filas}


def total_ahorrado(db, caja: CajaAnio) -> float:
    return dinero(sum(ahorro_por_socio(db, caja).values()) or 0)


def _anios(db) -> list[int]:
    """Las cajas que ya existen, más el año actual y el siguiente (para armar la nueva antes de enero)."""
    hoy = datetime.now().year
    anios = set(db.scalars(select(CajaAnio.anio))) | {hoy, hoy + 1}
    return sorted(anios, reverse=True)


def _validar_deposito(caja: CajaAnio, monto, fecha: datetime | None) -> str:
    if caja.cerrada:
        return "La caja de este año ya está cerrada: no acepta movimientos."
    if monto is None or monto <= 0:
        return "Escribe un monto mayor a cero."
    if fecha is None:
        return "Escribe la fecha en que el socio entregó el dinero."
    if not en_caja(caja.anio, fecha):
        return f"La fecha debe estar {texto_periodo(caja.anio)}: cada depósito va en la caja de su año."
    if fecha.date() > datetime.now().date():
        return "La fecha no puede ser futura."
    return ""


# ---------------------------------------------------------------- páginas
@router.get("", response_class=HTMLResponse)
def inicio(yo: Usuario = Depends(solo_admin)):
    return RedirectResponse("/admin/caja/socios", 303)


@router.get("/socios", response_class=HTMLResponse)
def socios(request: Request, anio: str = "", ok: str = "", error: str = "",
           yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    a = _anio(anio, db)
    caja = _sincronizar(db, a)
    lista, por_socio, total = [], {}, 0
    if caja:
        lista = list(db.scalars(select(SocioCaja).options(selectinload(SocioCaja.usuario))
                                .where(SocioCaja.caja_id == caja.id)))
        lista.sort(key=lambda s: (s.usuario.nombre or "").lower())
        por_socio = ahorro_por_socio(db, caja)
        total = dinero(sum(por_socio.values()) or 0)
    return render(request, "admin/caja_socios.html", anio=a, anios=_anios(db), caja=caja, socios=lista,
                  por_socio=por_socio, total=total, ok=ok, error=error)


@router.get("/socios/{sid}", response_class=HTMLResponse)
def ver_socio(sid: int, request: Request, editar: str = "", ok: str = "", error: str = "",
              yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    s = db.get(SocioCaja, sid)
    if s is None:
        return RedirectResponse("/admin/caja/socios", 303)
    caja = s.caja
    total_socio = dinero(sum(d.monto for d in s.depositos) or 0)
    total_caja = total_ahorrado(db, caja)
    por_mes = [0] * 13
    for d in s.depositos:
        i = indice_mes(caja.anio, d.fecha)
        por_mes[i] = dinero(por_mes[i] + d.monto)
    dep = None
    if editar.isdigit():
        dep = db.get(DepositoCaja, int(editar))
        if dep is None or dep.socio_id != s.id:
            dep = None
    hoy = datetime.now()
    sugerida = hoy if en_caja(caja.anio, hoy) else fin_caja(caja.anio)
    futura = hoy < inicio_caja(caja.anio)  # aún no empieza: ya hay socios, pero los depósitos van desde diciembre
    from .caja_prestamos import estado as estado_prestamo
    from .db import PrestamoCaja
    prestamos = [(p, estado_prestamo(p)) for p in db.scalars(
        select(PrestamoCaja).where(PrestamoCaja.socio_id == s.id).order_by(PrestamoCaja.fecha.desc()))]
    return render(request, "admin/caja_socio.html", s=s, caja=caja, prestamos=prestamos, total_socio=total_socio,
                  total_caja=total_caja, por_mes=por_mes, meses=meses_caja(caja.anio), dep=dep,
                  hoy=sugerida.strftime("%Y-%m-%d"), futura=futura, ok=ok, error=error)


@router.post("/socios/{sid}/depositos")
def guardar_deposito(sid: int, monto: str = Form(""), fecha: str = Form(""), nota: str = Form(""),
                     did: str = Form(""), yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    s = db.get(SocioCaja, sid)
    if s is None:
        return RedirectResponse("/admin/caja/socios", 303)
    m, f = _monto(monto), _fecha(fecha)
    err = _validar_deposito(s.caja, m, f)
    if err:
        return _volver(f"/admin/caja/socios/{sid}", error=err, editar=did if did.isdigit() else "")
    if did.isdigit():
        d = db.get(DepositoCaja, int(did))
        if d is None or d.socio_id != s.id:
            return _volver(f"/admin/caja/socios/{sid}", error="No encontré ese depósito.")
    else:
        d = DepositoCaja(socio_id=s.id, capturo_id=yo.id)
        db.add(d)
    d.monto, d.fecha, d.nota = m, f, " ".join(nota.split())[:250]
    db.commit()
    return _volver(f"/admin/caja/socios/{sid}", ok="editado" if did.isdigit() else "deposito")


@router.post("/depositos/{did}/borrar")
def borrar_deposito(did: int, yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    """Para corregir un depósito capturado por error, mientras la caja siga abierta."""
    d = db.get(DepositoCaja, did)
    if d is None:
        return RedirectResponse("/admin/caja/socios", 303)
    sid = d.socio_id
    if d.socio.caja.cerrada:
        return _volver(f"/admin/caja/socios/{sid}", error="cerrada")
    db.delete(d)
    db.commit()
    return _volver(f"/admin/caja/socios/{sid}", ok="borrado")


@router.get("/ahorros", response_class=HTMLResponse)
def ahorros(request: Request, anio: str = "", socio: str = "",
            yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    a = _anio(anio, db)
    caja = _sincronizar(db, a)
    depositos, socios_caja, por_mes, total = [], [], [0] * 13, 0
    if caja:
        socios_caja = sorted(db.scalars(select(SocioCaja).options(selectinload(SocioCaja.usuario))
                                        .where(SocioCaja.caja_id == caja.id)),
                             key=lambda s: (s.usuario.nombre or "").lower())
        q = (select(DepositoCaja).join(SocioCaja, SocioCaja.id == DepositoCaja.socio_id)
             .options(selectinload(DepositoCaja.socio).selectinload(SocioCaja.usuario))
             .where(SocioCaja.caja_id == caja.id)
             .order_by(DepositoCaja.fecha.desc(), DepositoCaja.id.desc()))
        if socio.isdigit():
            q = q.where(DepositoCaja.socio_id == int(socio))
        depositos = list(db.scalars(q))
        for d in depositos:
            i = indice_mes(caja.anio, d.fecha)
            por_mes[i] = dinero(por_mes[i] + d.monto)
        total = dinero(sum(d.monto for d in depositos) or 0)
    return render(request, "admin/caja_ahorros.html", anio=a, anios=_anios(db), caja=caja,
                  depositos=depositos, socios=socios_caja, socio=int(socio) if socio.isdigit() else None,
                  por_mes=por_mes, meses=meses_caja(a), total=total)
