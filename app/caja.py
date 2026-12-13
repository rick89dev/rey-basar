"""Admin › Caja de ahorro (parte 1: socios y ahorros).

Una caja por año, de enero a diciembre. Los socios depositan lo que quieren y pueden; el ahorro es
forzoso: no hay retiros, el dinero sale solo en la entrega de diciembre (parte 3). Los préstamos
(parte 2) solo se dan a socios y salen del dinero de la caja.

Solo el admin maneja la caja. Cada socio verá únicamente su propio ahorro (parte 4)."""
import re
from datetime import datetime

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import func, select
from sqlalchemy.orm import selectinload

from .admin_extra import solo_admin
from .apartados import _cliente_de, alta_cliente, etiqueta_cliente
from .db import CajaAnio, DepositoCaja, SocioCaja, Usuario, dinero
from .web import get_db, render

router = APIRouter(prefix="/admin/caja")

MESES = ["Ene", "Feb", "Mar", "Abr", "May", "Jun", "Jul", "Ago", "Sep", "Oct", "Nov", "Dic"]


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


def _caja_o_crear(db, anio: int) -> CajaAnio:
    """La caja de un año existe en cuanto se le agrega el primer socio o se le pone fecha de entrega."""
    caja = _caja(db, anio)
    if caja is None:
        caja = CajaAnio(anio=anio)
        db.add(caja)
        db.flush()
    return caja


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
    if fecha.year != caja.anio:
        return f"La fecha debe ser del {caja.anio}: cada depósito va en la caja de su año."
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
    caja = _caja(db, a)
    lista, por_socio, total = [], {}, 0
    if caja:
        lista = list(db.scalars(select(SocioCaja).options(selectinload(SocioCaja.usuario))
                                .where(SocioCaja.caja_id == caja.id)))
        lista.sort(key=lambda s: (s.usuario.nombre or "").lower())
        por_socio = ahorro_por_socio(db, caja)
        total = dinero(sum(por_socio.values()) or 0)
    ya = {s.usuario_id for s in lista}
    usuarios = [u for u in db.scalars(select(Usuario).where(Usuario.activo.is_(True)).order_by(Usuario.nombre))
                if u.id not in ya]
    return render(request, "admin/caja_socios.html", anio=a, anios=_anios(db), caja=caja, socios=lista,
                  por_socio=por_socio, total=total, usuarios=usuarios, etiqueta=etiqueta_cliente,
                  ok=ok, error=error)


@router.post("/{anio}/entrega")
def cambiar_entrega(anio: int, fecha_entrega: str = Form(""),
                    yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    caja = _caja_o_crear(db, anio)
    if not caja.cerrada:
        caja.fecha_entrega = _fecha(fecha_entrega)
    db.commit()
    return _volver("/admin/caja/socios", anio=anio, ok="entrega")


@router.post("/socios/agregar")
def agregar_socio(anio: str = Form(...), cliente: str = Form(""), nombre: str = Form(""),
                  telefono: str = Form(""), yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    a = _anio(anio, db)
    caja = _caja_o_crear(db, a)
    if caja.cerrada:
        return _volver("/admin/caja/socios", anio=a, error="cerrada")
    if nombre.strip() or telefono.strip():
        u, err = alta_cliente(db, nombre, telefono)
        if u is None:
            db.rollback()
            return _volver("/admin/caja/socios", anio=a, error=err)
    else:
        u = _cliente_de(cliente, db)
        if u is None:
            return _volver("/admin/caja/socios", anio=a, error="Elige a la persona de la lista o da de alta una nueva.")
    if db.scalar(select(SocioCaja.id).where(SocioCaja.caja_id == caja.id, SocioCaja.usuario_id == u.id)):
        db.rollback()
        return _volver("/admin/caja/socios", anio=a, error=f"{u.nombre} ya es socio de la caja {a}.")
    s = SocioCaja(caja_id=caja.id, usuario_id=u.id)
    db.add(s)
    db.commit()
    return RedirectResponse(f"/admin/caja/socios/{s.id}?ok=nuevo", 303)


@router.post("/socios/{sid}/quitar")
def quitar_socio(sid: int, yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    """Solo si no tiene depósitos: con dinero ya entregado, quitarlo borraría su ahorro."""
    s = db.get(SocioCaja, sid)
    if s is None:
        return RedirectResponse("/admin/caja/socios", 303)
    a = s.caja.anio
    if s.caja.cerrada:
        return _volver(f"/admin/caja/socios/{sid}", error="cerrada")
    if s.depositos:
        return _volver(f"/admin/caja/socios/{sid}", error="con_depositos")
    db.delete(s)
    db.commit()
    return _volver("/admin/caja/socios", anio=a, ok="quitado")


@router.get("/socios/{sid}", response_class=HTMLResponse)
def ver_socio(sid: int, request: Request, editar: str = "", ok: str = "", error: str = "",
              yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    s = db.get(SocioCaja, sid)
    if s is None:
        return RedirectResponse("/admin/caja/socios", 303)
    caja = s.caja
    total_socio = dinero(sum(d.monto for d in s.depositos) or 0)
    total_caja = total_ahorrado(db, caja)
    por_mes = [0] * 12
    for d in s.depositos:
        por_mes[d.fecha.month - 1] = dinero(por_mes[d.fecha.month - 1] + d.monto)
    dep = None
    if editar.isdigit():
        dep = db.get(DepositoCaja, int(editar))
        if dep is None or dep.socio_id != s.id:
            dep = None
    hoy = datetime.now()
    sugerida = hoy if hoy.year == caja.anio else datetime(caja.anio, 12, 31)
    futura = caja.anio > hoy.year  # aún no empieza: ya hay socios, pero los depósitos van desde enero
    return render(request, "admin/caja_socio.html", s=s, caja=caja, total_socio=total_socio,
                  total_caja=total_caja, por_mes=por_mes, meses=MESES, dep=dep,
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
    caja = _caja(db, a)
    depositos, socios_caja, por_mes, total = [], [], [0] * 12, 0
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
            por_mes[d.fecha.month - 1] = dinero(por_mes[d.fecha.month - 1] + d.monto)
        total = dinero(sum(d.monto for d in depositos) or 0)
    return render(request, "admin/caja_ahorros.html", anio=a, anios=_anios(db), caja=caja,
                  depositos=depositos, socios=socios_caja, socio=int(socio) if socio.isdigit() else None,
                  por_mes=por_mes, meses=MESES, total=total)
