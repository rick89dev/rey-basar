"""Catálogo → Lotes: compras con un proveedor y sus gastos (viáticos, gasolina…).

Los gastos ligados a un lote se reparten entre sus productos EN PROPORCIÓN A LO QUE COSTÓ CADA UNO
(no en partes iguales). Ej.: compraste $1,000 de mercancía y gastaste $1,000 de viáticos → cada peso
de compra te costó $2: lo de $100 cuesta en realidad $200 y lo de $50, $100. Esa parte queda en
Producto.costo_extra (por pieza) y Producto.costo_real = costo + costo_extra. El precio de venta no se
toca. El reparto se recalcula solo cada vez que cambia algo del lote (productos, costos, piezas o gastos).

Un lote SIEMPRE va ligado a un proveedor. El admin maneja los lotes de Rey Basar con sus proveedores;
cada vendedor tiene sus propios proveedores y lotes en /vendedor/proveedores y /vendedor/lotes.
"""
from datetime import datetime
from types import SimpleNamespace

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import func, select
from sqlalchemy.orm import selectinload

from .admin_extra import solo_admin
from .db import (CATEGORIAS_GASTO, CATEGORIAS_GASTO_VENDEDOR, Gasto, Lote, LoteVendedor, Producto, Usuario,
                 Vendedor, Venta, dinero, proveedor_valido, proveedores_de_dueno)
from .web import get_db, render

router_admin = APIRouter(prefix="/admin/lotes")
router_panel = APIRouter(prefix="/vendedor/lotes")


# ---------------------------------------------------------------- reparto de gastos
def repartir(db, lote_id: int | None) -> None:
    """Reparte los gastos del lote entre sus productos según lo que costó cada uno y actualiza el costo
    de sus ventas ya registradas (para que la ganancia y lo recuperado salgan con el costo real)."""
    if not lote_id:
        return
    db.flush()
    productos = list(db.scalars(select(Producto).where(Producto.lote_id == lote_id)))
    gastos = db.scalar(select(func.coalesce(func.sum(Gasto.monto), 0)).where(Gasto.lote_id == lote_id)) or 0
    compra = sum(p.costo * (p.piezas or 0) for p in productos if p.costo)
    factor = gastos / compra if compra else 0
    for p in productos:
        p.costo_extra = dinero(p.costo * factor) if p.costo else 0
        _costo_en_ventas(db, p)


def sacar_de_lote(db, p: Producto) -> None:
    """El producto deja su lote: ya no lleva parte de esos gastos."""
    p.lote_id = None
    p.costo_extra = 0
    _costo_en_ventas(db, p)


def _costo_en_ventas(db, p: Producto) -> None:
    """Pasa el costo real nuevo a las ventas ya hechas y, si es reventa en %, rehace la comisión
    (sale de la ganancia = precio − costo real). Las devoluciones copian la comisión de su venta."""
    pct = p.reventa and p.reventa_tipo == "pct" and p.reventa_monto and p.costo is not None
    ventas = list(db.scalars(select(Venta).where(Venta.producto_id == p.id)))
    for v in ventas:
        v.costo_unitario = p.costo_real
        if pct and v.revendedor_id and not v.devolucion_de:
            v.comision_reventa = dinero(max(0, v.precio_unitario - p.costo_real) * p.reventa_monto / 100)
    for v in ventas:
        if v.devolucion_de and v.revendedor_id:
            orig = db.get(Venta, v.devolucion_de)
            if orig:
                v.comision_reventa = orig.comision_reventa or 0


def despues_de_guardar_producto(db, p: Producto, lote_antes: int | None) -> None:
    """Llamar después de crear/editar un producto: rehace el reparto del lote viejo y del nuevo."""
    if lote_antes and lote_antes != p.lote_id:
        if not p.lote_id:
            p.costo_extra = 0
            _costo_en_ventas(db, p)
        repartir(db, lote_antes)
    if p.lote_id:
        repartir(db, p.lote_id)


def repartido_de(db, productos, vendedor_id: int | None) -> float:
    """Cuánto de los gastos de ESTE dueño (Rey Basar = None, o un vendedor) ya va dentro del costo real
    de estos productos. En un lote puede haber gastos de varios dueños: se toma solo su parte, para que
    los resúmenes no cuenten el mismo gasto dos veces (como gasto y dentro de la mercancía)."""
    cache: dict[int, float] = {}
    total = 0.0
    for p in productos:
        if not p.lote_id or not p.costo_extra:
            continue
        if p.lote_id not in cache:
            filas = db.execute(select(Gasto.vendedor_id, Gasto.monto).where(Gasto.lote_id == p.lote_id)).all()
            todo = sum(m or 0 for _, m in filas)
            mio = sum(m or 0 for d, m in filas if d == vendedor_id)
            cache[p.lote_id] = mio / todo if todo else 0
        total += p.gastos_lote_repartidos * cache[p.lote_id]
    return total


def lote_valido(db, lote_id, vendedor_id: int | None) -> Lote | None:
    """El lote si existe y es del mismo dueño (Rey Basar = None, o ese vendedor)."""
    try:
        lid = int(str(lote_id or "").strip())
    except ValueError:
        return None
    lt = db.get(Lote, lid)
    return lt if lt and lt.vendedor_id == vendedor_id else None


# ---------------------------------------------------------------- números
def lotes_de(db, vendedor_id: int | None = None, proveedor_id: int | None = None) -> list[Lote]:
    q = select(Lote).options(selectinload(Lote.proveedor)).where(
        Lote.vendedor_id.is_(None) if vendedor_id is None else Lote.vendedor_id == vendedor_id)
    if proveedor_id:
        q = q.where(Lote.proveedor_id == proveedor_id)
    return list(db.scalars(q.order_by(Lote.fecha.desc(), Lote.id.desc())))


def numeros(db, lt: Lote) -> dict:
    """Todo lo que dice la ficha del lote: inversión, gastos, precio de venta, ganancia y avance."""
    productos = list(db.scalars(select(Producto).options(selectinload(Producto.fotos))
                                .where(Producto.lote_id == lt.id).order_by(Producto.id.desc())))
    ids = [p.id for p in productos]
    ventas = list(db.scalars(select(Venta).where(Venta.producto_id.in_(ids)))) if ids else []
    gastos = list(db.scalars(select(Gasto).where(Gasto.lote_id == lt.id).order_by(Gasto.fecha.desc())))
    total_gastos = sum(g.monto for g in gastos)
    compra = sum(p.costo * (p.piezas or 0) for p in productos if p.costo)
    repartido = sum(p.gastos_lote_repartidos for p in productos)
    costo_total = compra + total_gastos
    piezas = sum(p.piezas or 0 for p in productos)
    vendidas = sum(v.cantidad for v in ventas)
    venta_total = sum((p.precio or 0) * (p.piezas or 0) for p in productos)
    vendido = sum(v.total for v in ventas)
    recuperado = sum((v.costo_unitario or 0) * v.cantidad for v in ventas)
    comisiones = sum((v.comision_reventa or 0) * v.cantidad for v in ventas if v.revendedor_id)
    ganancia = sum((v.precio_unitario - v.costo_unitario) * v.cantidad for v in ventas
                   if v.costo_unitario is not None) - comisiones
    return {
        "productos": productos, "gastos": gastos, "ventas": ventas,
        "piezas": piezas, "vendidas": vendidas, "disponibles": sum(p.disponibles for p in productos),
        "apartadas": sum(p.apartadas or 0 for p in productos),
        "pct_vendido": round(100 * vendidas / piezas) if piezas else 0,
        "compra": compra, "total_gastos": total_gastos, "costo_total": costo_total,
        "factor": round(costo_total / compra, 2) if compra else None,
        "sin_repartir": dinero(total_gastos - repartido) if total_gastos else 0,
        "venta_total": venta_total, "ganancia_esperada": dinero(venta_total - costo_total),
        "vendido": vendido, "recuperado": recuperado, "ganancia": dinero(ganancia), "comisiones": comisiones,
        "por_vender": sum((p.precio or 0) * p.en_existencia for p in productos),
        "por_recuperar": dinero(costo_total - recuperado),
        "recuperado_pct": round(100 * vendido / costo_total) if costo_total else 0,
        "sin_costo": sum(1 for p in productos if p.costo is None),
    }


def tabla(db, lotes: list[Lote]) -> list[tuple]:
    return [(lt, numeros(db, lt)) for lt in lotes]


# ---------------------------------------------------------------- pantallas (admin y vendedor comparten)
def _ctx(admin: bool, v: Vendedor | None = None, db=None, dueno: str = "") -> SimpleNamespace:
    """admin: el administrador puede hacerlo todo, también con los lotes de cualquier vendedor
    (dueno = id del vendedor, vacío = Rey Basar). Vendedor: solo lo suyo."""
    vid = v.id if not admin else (int(dueno) if str(dueno).isdigit() else None)
    c = SimpleNamespace(admin=admin, vid=vid, B="/admin" if admin else "/vendedor", v=v,
                        base="admin/base.html" if admin else "vendedor/base.html", dueno=None, vendedores=[])
    if admin and db is not None:
        c.vendedores = list(db.scalars(select(Vendedor).order_by(Vendedor.nombre)))
        c.dueno = db.get(Vendedor, vid) if vid else None
        c.vid = c.dueno.id if c.dueno else None
    c.qs = f"vendedor={c.vid}" if admin and c.vid else ""
    return c


def _fecha(v: str) -> datetime:
    try:
        return datetime.strptime(v, "%Y-%m-%d")
    except (TypeError, ValueError):
        return datetime.now()


def _mio(db, c, lid: int) -> Lote:
    lt = db.get(Lote, lid)
    if not lt or (not c.admin and lt.vendedor_id != c.vid):
        raise HTTPException(404)
    if c.admin:  # el admin entra a cualquier lote: trabaja con el dueño de ese lote
        c.vid = lt.vendedor_id
        c.dueno = db.get(Vendedor, lt.vendedor_id) if lt.vendedor_id else None
        c.qs = f"vendedor={c.vid}" if c.vid else ""
    return lt


def _lista(request, db, c, proveedor: str, editar: str, ok: str, error: str):
    prov = proveedor_valido(db, proveedor, c.vid)
    lotes = lotes_de(db, c.vid, prov.id if prov else None)
    actual = "nuevo" if editar == "nuevo" else (_mio(db, c, int(editar)) if editar.isdigit() else None)
    provs = proveedores_de_dueno(db, c.vid)
    return render(request, "admin/lotes.html", c=c, v=c.v, filas=tabla(db, lotes), actual=actual, prov=prov,
                  proveedores=provs, ok=ok, error=error, hoy=datetime.now().strftime("%Y-%m-%d"))


def _guardar(db, c, lid: str, nombre: str, fecha: str, proveedor_id: str, notas: str):
    nombre = " ".join(nombre.split())[:120]
    if lid.isdigit():
        _mio(db, c, int(lid))  # fija el dueño del lote (el admin puede editar el de cualquiera)
    from .db import Proveedor
    # El admin puede ligar el lote a cualquier proveedor; el vendedor solo a los suyos.
    pv = (db.get(Proveedor, int(proveedor_id)) if proveedor_id.strip().isdigit() else None) if c.admin \
        else proveedor_valido(db, proveedor_id, c.vid)
    if not nombre or not pv:  # el lote siempre va ligado a un proveedor
        falta = "nombre" if not nombre else "proveedor"
        return RedirectResponse(f"{c.B}/lotes?error={falta}&editar={lid or 'nuevo'}&{c.qs}#editar", 303)
    if lid.isdigit():
        lt = _mio(db, c, int(lid))
    else:
        lt = Lote(vendedor_id=c.vid)
        db.add(lt)
    cambio_prov = lt.id and lt.proveedor_id != (pv.id if pv else None)
    lt.nombre, lt.fecha, lt.notas = nombre, _fecha(fecha), notas.strip()
    lt.proveedor_id = pv.id if pv else None
    db.flush()
    if cambio_prov:  # sus productos y gastos pasan al nuevo proveedor
        for p in db.scalars(select(Producto).where(Producto.lote_id == lt.id)):
            p.proveedor_id = lt.proveedor_id
        for g in db.scalars(select(Gasto).where(Gasto.lote_id == lt.id)):
            g.proveedor_id = lt.proveedor_id
    db.commit()
    return RedirectResponse(f"{c.B}/lotes/{lt.id}?ok=guardado", 303)


def _candidatos(db, c, lt: Lote) -> list[Producto]:
    """Productos que se pueden agregar al lote: sin lote, del mismo dueño (y proveedor, o sin proveedor)."""
    q = select(Producto).where(Producto.lote_id.is_(None))
    if c.admin:  # el admin puede meter al lote productos de cualquier dueño (menos consignación)
        q = q.where(Producto.origen.in_(("propio", "vendedor")))
    else:
        q = q.where(Producto.vendedor_id == c.vid)
    if lt.proveedor_id:
        q = q.where((Producto.proveedor_id == lt.proveedor_id) | Producto.proveedor_id.is_(None))
    return list(db.scalars(q.order_by(Producto.id.desc()).limit(300)))


def _cats(c) -> list:
    if c.admin:  # el admin captura gastos de cualquiera: todas las categorías
        return CATEGORIAS_GASTO + [x for x in CATEGORIAS_GASTO_VENDEDOR if x[0] not in dict(CATEGORIAS_GASTO)]
    return CATEGORIAS_GASTO_VENDEDOR


def _gastos_sin_lote(db, c, lt: Lote) -> list[Gasto]:
    """Gastos que todavía no tienen lote y se pueden asignar a éste. Vendedor: solo los suyos.
    Admin: los del dueño del lote y los de los dueños de sus productos (p. ej. Rey Basar y Sylene)."""
    q = select(Gasto).options(selectinload(Gasto.cuenta_vendedor)).where(Gasto.lote_id.is_(None))
    if not c.admin:
        q = q.where(Gasto.vendedor_id == c.vid)
    else:
        duenos = {lt.vendedor_id} | set(db.scalars(select(Producto.vendedor_id).where(Producto.lote_id == lt.id)))
        conds = [Gasto.vendedor_id.in_([d for d in duenos if d])] if any(duenos) else []
        if None in duenos:
            conds.append(Gasto.vendedor_id.is_(None))
        from sqlalchemy import or_
        q = q.where(or_(*conds))
    return list(db.scalars(q.order_by(Gasto.fecha.desc(), Gasto.id.desc())))


def _ficha(request, db, c, lid: int, ok: str, error: str, gasto: int = 0):
    lt = _mio(db, c, lid)
    n = numeros(db, lt)
    editar = db.get(Gasto, gasto) if gasto else None
    if editar and editar.lote_id != lt.id:
        editar = None
    # Solo el admin y solo en lotes de Rey Basar: qué vendedoras pueden ver y vender este lote.
    vendedoras, asignadas = [], set()
    if c.admin and lt.vendedor_id is None:
        vendedoras = list(db.scalars(select(Vendedor).where(Vendedor.activo.is_(True)).order_by(Vendedor.nombre)))
        asignadas = set(db.scalars(select(LoteVendedor.vendedor_id).where(LoteVendedor.lote_id == lt.id)))
    return render(request, "admin/lote.html", c=c, v=c.v, lt=lt, n=n, candidatos=_candidatos(db, c, lt),
                  ok=ok, error=error, cats=_cats(c), hoy=datetime.now().strftime("%Y-%m-%d"),
                  editar_gasto=editar, sin_lote=_gastos_sin_lote(db, c, lt),
                  vendedoras=vendedoras, asignadas=asignadas)


# ---------------------------------------------------------------- gastos del lote (se capturan aquí)
def _gasto_guardar(db, c, lid: int, gid: str, concepto: str, monto: str, categoria: str, fecha: str, nota: str):
    lt = _mio(db, c, lid)
    try:
        cantidad = dinero(monto) or 0
    except ValueError:
        cantidad = 0
    if not concepto.strip() or cantidad <= 0:
        return RedirectResponse(f"{c.B}/lotes/{lt.id}?error=Escribe+el+concepto+y+un+monto+mayor+a+0#gastos", 303)
    if gid.isdigit():
        g = db.get(Gasto, int(gid))
        if not g or g.lote_id != lt.id:
            raise HTTPException(404)
    else:
        # El gasto es de quien es dueño del lote (Rey Basar o el vendedor).
        g = Gasto(vendedor_id=lt.vendedor_id, lote_id=lt.id)
        db.add(g)
    g.concepto, g.monto, g.nota = concepto.strip()[:160], cantidad, nota.strip()[:250]
    g.categoria = categoria if categoria in dict(_cats(c)) else "otros"
    g.fecha = _fecha(fecha)
    g.proveedor_id = lt.proveedor_id
    repartir(db, lt.id)
    db.commit()
    return RedirectResponse(f"{c.B}/lotes/{lt.id}?ok=gasto#gastos", 303)


def _gasto_accion(db, c, lid: int, gid: int, accion: str):
    """borrar: elimina el gasto. quitar: lo deja sin lote. asignar: liga al lote un gasto sin lote."""
    lt = _mio(db, c, lid)
    g = db.get(Gasto, gid)
    if not g:
        raise HTTPException(404)
    if accion == "asignar":
        if g.id not in {x.id for x in _gastos_sin_lote(db, c, lt)}:
            raise HTTPException(404)
        g.lote_id, g.proveedor_id = lt.id, lt.proveedor_id
    elif g.lote_id != lt.id:
        raise HTTPException(404)
    elif accion == "borrar":
        db.delete(g)
    else:
        g.lote_id = None
    repartir(db, lt.id)
    db.commit()
    return RedirectResponse(f"{c.B}/lotes/{lt.id}?ok=gasto_{accion}#gastos", 303)


async def _agregar(request, db, c, lid: int):
    lt = _mio(db, c, lid)
    form = await request.form()
    ids = {int(x) for x in form.getlist("pid") if str(x).isdigit()}
    validos = {p.id: p for p in _candidatos(db, c, lt)}
    for pid in ids & validos.keys():
        p = validos[pid]
        p.lote_id = lt.id
        p.proveedor_id = lt.proveedor_id
    repartir(db, lt.id)
    db.commit()
    return RedirectResponse(f"{c.B}/lotes/{lt.id}?ok=agregados", 303)


def _quitar(db, c, lid: int, pid: int):
    lt = _mio(db, c, lid)
    p = db.get(Producto, pid)
    if p and p.lote_id == lt.id:
        sacar_de_lote(db, p)
        repartir(db, lt.id)
        db.commit()
    return RedirectResponse(f"{c.B}/lotes/{lt.id}?ok=quitado", 303)


def _eliminar(db, c, lid: int):
    """Borra el lote: sus productos y gastos se quedan, solo dejan de estar ligados (y sin reparto)."""
    lt = _mio(db, c, lid)
    for p in db.scalars(select(Producto).where(Producto.lote_id == lt.id)):
        sacar_de_lote(db, p)
    for g in db.scalars(select(Gasto).where(Gasto.lote_id == lt.id)):
        g.lote_id = None
    for a in db.scalars(select(LoteVendedor).where(LoteVendedor.lote_id == lt.id)):
        db.delete(a)
    db.delete(lt)
    db.commit()
    return RedirectResponse(f"{c.B}/lotes?ok=borrado&{c.qs}", 303)


# ---------------------------------------------------------------- admin
@router_admin.get("", response_class=HTMLResponse)
def admin_lista(request: Request, proveedor: str = "", editar: str = "", ok: str = "", error: str = "",
                vendedor: str = "", yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    return _lista(request, db, _ctx(True, db=db, dueno=vendedor), proveedor, editar, ok, error)


@router_admin.post("/guardar")
def admin_guardar(lid: str = Form(""), nombre: str = Form(""), fecha: str = Form(""), proveedor_id: str = Form(""),
                  notas: str = Form(""), vendedor: str = Form(""), yo: Usuario = Depends(solo_admin),
                  db=Depends(get_db)):
    return _guardar(db, _ctx(True, db=db, dueno=vendedor), lid, nombre, fecha, proveedor_id, notas)


@router_admin.get("/{lid}", response_class=HTMLResponse)
def admin_ficha(request: Request, lid: int, ok: str = "", error: str = "", gasto: int = 0,
                yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    return _ficha(request, db, _ctx(True, db=db), lid, ok, error, gasto)


@router_admin.post("/{lid}/gasto")
def admin_gasto(lid: int, gid: str = Form(""), concepto: str = Form(""), monto: str = Form(""),
                categoria: str = Form("otros"), fecha: str = Form(""), nota: str = Form(""),
                yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    return _gasto_guardar(db, _ctx(True, db=db), lid, gid, concepto, monto, categoria, fecha, nota)


@router_admin.post("/{lid}/gasto/{gid}/{accion}")
def admin_gasto_accion(lid: int, gid: int, accion: str, yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    if accion not in ("borrar", "quitar", "asignar"):
        raise HTTPException(404)
    return _gasto_accion(db, _ctx(True, db=db), lid, gid, accion)


@router_admin.post("/{lid}/agregar")
async def admin_agregar(request: Request, lid: int, yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    return await _agregar(request, db, _ctx(True, db=db), lid)


@router_admin.post("/{lid}/quitar/{pid}")
def admin_quitar(lid: int, pid: int, yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    return _quitar(db, _ctx(True, db=db), lid, pid)


@router_admin.post("/{lid}/vendedoras")
async def admin_vendedoras(request: Request, lid: int, yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    """Guarda qué vendedoras pueden ver y vender (como revendedoras) los productos de este lote de Rey Basar."""
    lt = db.get(Lote, lid)
    if not lt or lt.vendedor_id is not None:
        raise HTTPException(404)
    form = await request.form()
    activas = set(db.scalars(select(Vendedor.id).where(Vendedor.activo.is_(True))))
    elegidas = {int(x) for x in form.getlist("vid") if str(x).isdigit()} & activas
    for a in db.scalars(select(LoteVendedor).where(LoteVendedor.lote_id == lt.id)):
        if a.vendedor_id in activas and a.vendedor_id not in elegidas:
            db.delete(a)
        elegidas.discard(a.vendedor_id)
    for vid in elegidas:
        db.add(LoteVendedor(lote_id=lt.id, vendedor_id=vid))
    db.commit()
    return RedirectResponse(f"/admin/lotes/{lt.id}?ok=vendedoras#vendedoras", 303)


@router_admin.post("/{lid}/eliminar")
def admin_eliminar(lid: int, yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    return _eliminar(db, _ctx(True, db=db), lid)


# ---------------------------------------------------------------- vendedor (solo SUS lotes)
def _vendedor(request: Request, db=Depends(get_db)) -> Vendedor:
    from .vendedores import vendedor_requerido
    return vendedor_requerido(request, db)


@router_panel.get("", response_class=HTMLResponse)
def panel_lista(request: Request, proveedor: str = "", editar: str = "", ok: str = "", error: str = "",
                v: Vendedor = Depends(_vendedor), db=Depends(get_db)):
    return _lista(request, db, _ctx(False, v), proveedor, editar, ok, error)


@router_panel.post("/guardar")
def panel_guardar(lid: str = Form(""), nombre: str = Form(""), fecha: str = Form(""), proveedor_id: str = Form(""),
                  notas: str = Form(""), v: Vendedor = Depends(_vendedor), db=Depends(get_db)):
    return _guardar(db, _ctx(False, v), lid, nombre, fecha, proveedor_id, notas)


@router_panel.get("/{lid}", response_class=HTMLResponse)
def panel_ficha(request: Request, lid: int, ok: str = "", error: str = "", gasto: int = 0,
                v: Vendedor = Depends(_vendedor), db=Depends(get_db)):
    return _ficha(request, db, _ctx(False, v), lid, ok, error, gasto)


@router_panel.post("/{lid}/gasto")
def panel_gasto(lid: int, gid: str = Form(""), concepto: str = Form(""), monto: str = Form(""),
                categoria: str = Form("otros"), fecha: str = Form(""), nota: str = Form(""),
                v: Vendedor = Depends(_vendedor), db=Depends(get_db)):
    return _gasto_guardar(db, _ctx(False, v), lid, gid, concepto, monto, categoria, fecha, nota)


@router_panel.post("/{lid}/gasto/{gid}/{accion}")
def panel_gasto_accion(lid: int, gid: int, accion: str, v: Vendedor = Depends(_vendedor), db=Depends(get_db)):
    if accion not in ("borrar", "quitar", "asignar"):
        raise HTTPException(404)
    return _gasto_accion(db, _ctx(False, v), lid, gid, accion)


@router_panel.post("/{lid}/agregar")
async def panel_agregar(request: Request, lid: int, v: Vendedor = Depends(_vendedor), db=Depends(get_db)):
    return await _agregar(request, db, _ctx(False, v), lid)


@router_panel.post("/{lid}/quitar/{pid}")
def panel_quitar(lid: int, pid: int, v: Vendedor = Depends(_vendedor), db=Depends(get_db)):
    return _quitar(db, _ctx(False, v), lid, pid)


@router_panel.post("/{lid}/eliminar")
def panel_eliminar(lid: int, v: Vendedor = Depends(_vendedor), db=Depends(get_db)):
    return _eliminar(db, _ctx(False, v), lid)
