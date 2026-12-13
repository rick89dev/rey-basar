"""Admin: pedidos y usuarios."""
from urllib.parse import quote

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import func, or_, select
from sqlalchemy.orm import selectinload

from .auth import usuario_staff
from . import catalogo
from datetime import datetime

from .db import CATEGORIAS_GASTO, ESTADOS_PEDIDO, METODOS_PAGO, Gasto, Pedido, Proveedor, Usuario, Venta
from .web import get_db, o404, render

router = APIRouter(prefix="/admin")


def solo_admin(request: Request, db=Depends(get_db)) -> Usuario:
    u = usuario_staff(request, db)
    if not u:
        raise HTTPException(303, headers={"Location": f"/admin/entrar?siguiente={quote(request.url.path)}"})
    if not u.es_admin:
        raise HTTPException(403, "Solo administradores")
    return u


# ---------------------------------------------------------------- pedidos
@router.get("/pedidos", response_class=HTMLResponse)
def pedidos(request: Request, estado: str = "", yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    q = select(Pedido).options(selectinload(Pedido.items)).order_by(Pedido.id.desc())
    if estado == "por_cobrar":
        q = q.where(Pedido.pagado.is_(False), Pedido.estado.in_(("confirmado", "entregado")))
    elif estado:
        q = q.where(Pedido.estado == estado)
    conteo = dict(db.execute(select(Pedido.estado, func.count()).group_by(Pedido.estado)).all())
    conteo["por_cobrar"] = db.scalar(select(func.count()).select_from(Pedido).where(
        Pedido.pagado.is_(False), Pedido.estado.in_(("confirmado", "entregado"))))
    lista = list(db.scalars(q))
    from .db import Vendedor
    ids = {p.tienda_id for p in lista if p.tienda_id}
    tiendas = {v.id: (v.marca_nombre or v.nombre) for v in db.scalars(select(Vendedor).where(Vendedor.id.in_(ids)))} if ids else {}
    return render(request, "admin/pedidos.html", pedidos=lista, estado=estado,
                  estados=ESTADOS_PEDIDO, conteo=conteo, tiendas=tiendas)


@router.get("/pedidos/{pid}", response_class=HTMLResponse)
def pedido(request: Request, pid: int, error: str = "", yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    from .cuenta import mensaje_whatsapp
    p = o404(db.get(Pedido, pid))
    tel = f"52{p.telefono}" if len(p.telefono) == 10 else p.telefono
    return render(request, "admin/pedido.html", p=p, estados=ESTADOS_PEDIDO, wa_cliente=f"https://wa.me/{tel}",
                  metodos=METODOS_PAGO, hoy=datetime.now().strftime("%Y-%m-%d"),
                  error=ERRORES_PEDIDO.get(error, ""))


ERRORES_PEDIDO = {
    "sin_piezas": "Ya no hay piezas suficientes para este pedido: otra persona compró alguna mientras seguía sin pagar.",
    "sin_piezas_pago": "No se registró el pago: ya no hay piezas suficientes (otra persona compró alguna mientras el pedido seguía sin pagar).",
}


def aplicar_estado(db, p: Pedido, estado: str) -> bool:
    """Cambia el estado del pedido y ajusta ventas e inventario. False si no hay piezas para reactivarlo.
    Lo usan el admin y el vendedor (en pedidos que son solo suyos)."""
    if estado != "cancelado" and (p.estado == "cancelado" or (estado == "entregado" and p.estado != "entregado")):
        # reactivar un cancelado o entregar uno sin pagar: sus piezas pudieron venderse mientras tanto
        if not catalogo.hay_piezas(p):
            return False
    p.estado = estado
    db.flush()
    for v in db.scalars(select(Venta).where(Venta.pedido_id == p.id)).all():
        db.delete(v)
    db.flush()
    for item in p.items:
        if item.producto and estado == "entregado":
            catalogo.registrar_venta(db, item.producto, item.cantidad, item.precio, canal="web", pedido_id=p.id,
                                     revendedor_id=item.revendedor_id, comision_reventa=item.comision_reventa or 0)
        elif item.producto:
            catalogo.recalcular(db, item.producto)
    return True


def aplicar_pago(db, p: Pedido, metodo: str, monto: str, fecha: str, nota: str) -> bool:
    """Registra el pago. Al pagarse, el pedido aparta sus piezas (antes no reserva nada).
    False si ya no hay piezas (otra persona las compró mientras el pedido seguía sin pagar)."""
    if p.estado in ("nuevo", "confirmado") and not catalogo.hay_piezas(p):
        return False
    try:
        cantidad = _monto(monto) if monto.strip() else p.total
    except ValueError:
        cantidad = p.total
    p.pagado = True
    p.metodo_pago = metodo if metodo in dict(METODOS_PAGO) else "otro"
    p.monto_pagado = cantidad
    p.fecha_pago = _fecha(fecha)
    p.nota_pago = nota.strip()[:250]
    _recalcular_items(db, p)
    return True


def quitar_pago(db, p: Pedido) -> None:
    p.pagado, p.metodo_pago, p.monto_pagado, p.fecha_pago, p.nota_pago = False, "", 0, None, ""
    _recalcular_items(db, p)


def _recalcular_items(db, p: Pedido) -> None:
    db.flush()
    for item in p.items:
        if item.producto:
            catalogo.recalcular(db, item.producto)


@router.post("/pedidos/{pid}/estado")
def cambiar_estado(pid: int, estado: str = Form(...), yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    """
    Nuevo / Confirmado: las piezas quedan apartadas.
    Entregado: se registran las ventas (cuentan en tu resumen de inversión).
    Cancelado: se liberan las piezas (y se deshacen las ventas si ya estaba entregado).
    """
    p = o404(db.get(Pedido, pid))
    if estado not in dict(ESTADOS_PEDIDO):
        raise HTTPException(400)
    if not aplicar_estado(db, p, estado):
        return RedirectResponse(f"/admin/pedidos/{pid}?error=sin_piezas", 303)
    db.commit()
    return RedirectResponse(f"/admin/pedidos/{pid}", 303)


@router.post("/pedidos/{pid}/pago")
def registrar_pago(pid: int, metodo: str = Form("efectivo"), monto: str = Form(""), fecha: str = Form(""),
                   nota: str = Form(""), yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    p = o404(db.get(Pedido, pid))
    if not aplicar_pago(db, p, metodo, monto, fecha, nota):
        return RedirectResponse(f"/admin/pedidos/{pid}?error=sin_piezas_pago", 303)
    db.commit()
    return RedirectResponse(f"/admin/pedidos/{pid}?ok=pago", 303)


@router.post("/pedidos/{pid}/pago/deshacer")
def deshacer_pago(pid: int, yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    p = o404(db.get(Pedido, pid))
    quitar_pago(db, p)
    db.commit()
    return RedirectResponse(f"/admin/pedidos/{pid}", 303)


# ---------------------------------------------------------------- usuarios
def _lista_usuarios(request, db, yo, q: str, equipo: bool, ok: str = "", error: str = ""):
    """Usuarios › Clientes (los que se registran en la tienda) o › Administradores y vendedores."""
    roles = ("admin", "vendedor") if equipo else ("cliente",)
    consulta = select(Usuario).where(Usuario.rol.in_(roles)).order_by(Usuario.rol, Usuario.id.desc())
    if q:
        like = f"%{q}%"
        consulta = consulta.where(or_(Usuario.nombre.ilike(like), Usuario.email.ilike(like),
                                      Usuario.telefono.ilike(like)))
    pedidos_por = dict(db.execute(select(Pedido.usuario_id, func.count()).group_by(Pedido.usuario_id)).all())
    return render(request, "admin/usuarios.html", usuarios=list(db.scalars(consulta)), q=q, yo=yo,
                  pedidos_por=pedidos_por, equipo=equipo, ok=ok, error=error)


@router.get("/usuarios", response_class=HTMLResponse)
def usuarios(request: Request, q: str = "", ok: str = "", error: str = "",
             yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    return _lista_usuarios(request, db, yo, q, equipo=False, ok=ok, error=error)


@router.get("/usuarios/equipo", response_class=HTMLResponse)
def usuarios_equipo(request: Request, q: str = "", yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    return _lista_usuarios(request, db, yo, q, equipo=True)


def _volver_usuarios(volver: str) -> RedirectResponse:
    return RedirectResponse("/admin/usuarios/equipo" if volver == "equipo" else "/admin/usuarios", 303)


@router.post("/usuarios/{uid}/caja")
def cambiar_caja(uid: int, yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    """Marca o desmarca a un cliente como socio de la caja de ahorro (ver app/caja.py)."""
    from .caja import puede_dejar_caja
    u = o404(db.get(Usuario, uid))
    if not u.caja_ahorro:
        if u.rol != "cliente" or u.sin_correo or not u.activo:
            return RedirectResponse("/admin/usuarios?error=caja_sin_cuenta", 303)
        u.caja_ahorro = True
    else:
        if not puede_dejar_caja(db, u):
            return RedirectResponse("/admin/usuarios?error=caja_con_depositos", 303)
        u.caja_ahorro = False
    db.commit()
    return RedirectResponse(f"/admin/usuarios?ok=caja#u-{u.id}", 303)


@router.post("/usuarios/{uid}/rol")
def cambiar_rol(uid: int, rol: str = Form(...), volver: str = Form(""), yo: Usuario = Depends(solo_admin),
                db=Depends(get_db)):
    u = o404(db.get(Usuario, uid))
    if rol not in ("cliente", "admin"):
        raise HTTPException(400)
    if u.id == yo.id and rol != "admin":
        raise HTTPException(400, "No puedes quitarte el rol de administrador a ti mismo.")
    u.rol = rol
    db.commit()
    return _volver_usuarios(volver)


@router.post("/usuarios/{uid}/activo")
def cambiar_activo(uid: int, volver: str = Form(""), yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    u = o404(db.get(Usuario, uid))
    if u.id == yo.id:
        raise HTTPException(400, "No puedes desactivar tu propia cuenta.")
    u.activo = not u.activo
    db.commit()
    return _volver_usuarios(volver)


# ---------------------------------------------------------------- gastos de operación
def _monto(v: str):
    """Pesos con centavos (99.5)."""
    from .db import dinero
    n = dinero(v)
    return max(n, 0) if n is not None else 0


def _fecha(v: str) -> datetime:
    try:
        return datetime.strptime(v, "%Y-%m-%d")
    except (TypeError, ValueError):
        return datetime.now()


def _proveedores(db) -> list:
    return list(db.scalars(select(Proveedor).order_by(Proveedor.activo.desc(), Proveedor.nombre)))


def _gasto_admin(db, gid: int):
    """Solo gastos de Rey Basar; los de los vendedores son suyos."""
    g = db.get(Gasto, gid)
    return g if g and g.vendedor_id is None else None


@router.get("/gastos")
def gastos_ir_a_lotes(yo: Usuario = Depends(solo_admin)):
    """Dic 2026: la sección Gastos se quitó; los gastos se capturan en la ficha de cada lote."""
    return RedirectResponse("/admin/lotes", 303)


def gastos_viejo(request: Request, categoria: str = "", proveedor: str = "", editar: int = 0, ok: str = "",
           error: str = "", yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    prov = db.get(Proveedor, int(proveedor)) if proveedor.strip().isdigit() else None  # "" = todos
    base = [Gasto.vendedor_id.is_(None)] + ([Gasto.proveedor_id == prov.id] if prov else [])
    q = select(Gasto).where(*base).order_by(Gasto.fecha.desc(), Gasto.id.desc())
    if categoria:
        q = q.where(Gasto.categoria == categoria)
    lista = list(db.scalars(q))
    por_cat = dict(db.execute(select(Gasto.categoria, func.sum(Gasto.monto)).where(*base)
                              .group_by(Gasto.categoria)).all())
    total = sum(por_cat.values())
    por_mes = {}
    for g in db.scalars(select(Gasto).where(*base)).all():
        k = g.fecha.strftime("%Y-%m")
        por_mes[k] = por_mes.get(k, 0) + g.monto
    return render(request, "admin/gastos.html", gastos=lista, categoria=categoria, cats=CATEGORIAS_GASTO,
                  por_cat=por_cat, total=total, por_mes=sorted(por_mes.items(), reverse=True)[:6],
                  editar=_gasto_admin(db, editar) if editar else None, ok=ok, error=error,
                  hoy=datetime.now().strftime("%Y-%m-%d"), prov=prov, proveedores=_proveedores(db))


@router.post("/gastos")
def guardar_gasto(concepto: str = Form(...), monto: str = Form(...), categoria: str = Form("otros"),
                  fecha: str = Form(""), nota: str = Form(""), gid: int = Form(0), volver: str = Form(""),
                  proveedor_id: str = Form(""), yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    try:
        cantidad = _monto(monto)
    except ValueError:
        cantidad = 0
    if not concepto.strip() or cantidad <= 0:
        return RedirectResponse("/admin/gastos?error=Escribe+el+concepto+y+un+monto+mayor+a+0", 303)
    g = o404(_gasto_admin(db, gid)) if gid else Gasto()
    g.concepto = concepto.strip()[:160]
    g.monto = cantidad
    g.categoria = categoria if categoria in dict(CATEGORIAS_GASTO) else "otros"
    g.fecha = _fecha(fecha)
    g.nota = nota.strip()[:250]
    pv = db.get(Proveedor, int(proveedor_id)) if proveedor_id.strip().isdigit() else None
    g.proveedor_id = pv.id if pv else None
    if not gid:
        db.add(g)
    db.commit()
    return RedirectResponse("/admin?ok=gasto" if volver == "resumen" else "/admin/gastos?ok=1", 303)


@router.post("/gastos/{gid}/borrar")
def borrar_gasto(gid: int, yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    g = o404(_gasto_admin(db, gid))
    db.delete(g)
    db.commit()
    return RedirectResponse("/admin/gastos?ok=borrado", 303)
