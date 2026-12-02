"""Apartados con abonos.

Admin › Apartados: alguien aparta una pieza (p. ej. un juguete) y se van anotando sus abonos.
No hace falta que la persona tenga cuenta: basta con su nombre y teléfono (o se elige un cliente ya
dado de alta). Mientras el apartado está activo la pieza cuenta como apartada: nadie más la puede pedir
ni comprar y, si ya no quedan piezas libres, deja de verse en la tienda. Cuando los abonos cubren el
total se liquida solo y se registra la venta. Si vence o se cancela, la pieza regresa a la tienda y se
anota qué se hizo con lo abonado.

Cliente: lo ve en Mi cuenta (su cuenta ligada, o cualquier cuenta con el mismo WhatsApp)."""
import re
from datetime import datetime

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import func, or_, select
from sqlalchemy.orm import selectinload

from . import catalogo
from .admin_extra import solo_admin
from .cuenta import requiere_usuario
from .db import ESTADOS_APARTADO, METODOS_PAGO, SIN_CORREO, Abono, Apartado, Pedido, Producto, Usuario, Venta
from .web import get_db, o404, render

router_admin = APIRouter(prefix="/admin/apartados")

# Qué se hace con lo abonado cuando un apartado vence o se cancela (se anota en las notas).
DESTINOS_ABONADO = [("devuelto", "se le devolvió"), ("a_favor", "queda como saldo a favor del cliente"),
                    ("retenido", "se queda en la tienda (no se devuelve)")]
router_cliente = APIRouter()


def _telefono(valor: str) -> str:
    return re.sub(r"\D", "", valor or "")[-10:]


def _monto(valor: str) -> int:
    limpio = re.sub(r"[^\d.]", "", valor or "")
    if not limpio:
        raise ValueError
    return round(float(limpio))


def _fecha(valor: str) -> datetime | None:
    try:
        return datetime.strptime(valor.strip(), "%Y-%m-%d")
    except ValueError:
        return None


def _volver(aid: int, **q) -> RedirectResponse:
    extra = "&".join(f"{k}={v}" for k, v in q.items())
    return RedirectResponse(f"/admin/apartados/{aid}" + (f"?{extra}" if extra else ""), 303)


# ---------------------------------------------------------------- admin
@router_admin.get("", response_class=HTMLResponse)
def lista(request: Request, estado: str = "activo", q: str = "", yo: Usuario = Depends(solo_admin),
          db=Depends(get_db)):
    consulta = select(Apartado).options(selectinload(Apartado.abonos)).order_by(Apartado.id.desc())
    if estado in dict(ESTADOS_APARTADO):
        consulta = consulta.where(Apartado.estado == estado)
    if q.strip():
        like = f"%{q.strip()}%"
        consulta = consulta.where(or_(Apartado.nombre.ilike(like), Apartado.telefono.ilike(like),
                                      Apartado.producto_nombre.ilike(like), Apartado.producto_sku.ilike(like)))
    apartados = list(db.scalars(consulta))
    conteo = dict(db.execute(select(Apartado.estado, func.count()).group_by(Apartado.estado)).all())
    activos = list(db.scalars(select(Apartado).options(selectinload(Apartado.abonos))
                              .where(Apartado.estado == "activo")))
    totales = {"abonado": sum(a.pagado for a in activos), "saldo": sum(a.saldo for a in activos)}
    return render(request, "admin/apartados.html", apartados=apartados, estado=estado, q=q,
                  estados=ESTADOS_APARTADO, conteo=conteo, totales=totales)


@router_admin.get("/nuevo", response_class=HTMLResponse)
def nuevo_form(request: Request, producto: str = "", cliente: str = "", error: str = "", yo: Usuario = Depends(solo_admin),
               db=Depends(get_db)):
    disponibles = list(db.scalars(select(Producto).where(Producto.vendido.is_(False), Producto.apartado.is_(False))
                                  .order_by(Producto.id.desc())))
    elegido = db.get(Producto, int(producto)) if producto.isdigit() else None
    cli = db.get(Usuario, int(cliente)) if cliente.isdigit() else None
    return render(request, "admin/apartado_nuevo.html", disponibles=disponibles, elegido=elegido,
                  clientes=_clientes(db), cli=cli, error=error, metodos=METODOS_PAGO,
                  pedidos_por=dict(db.execute(select(Pedido.usuario_id, func.count()).group_by(Pedido.usuario_id)).all()),
                  apartados_por=dict(db.execute(select(Apartado.usuario_id, func.count()).group_by(Apartado.usuario_id)).all()),
                  hoy=datetime.now().strftime("%Y-%m-%d"))


def _clientes(db) -> list[Usuario]:
    return list(db.scalars(select(Usuario).where(Usuario.activo.is_(True)).order_by(Usuario.nombre)))


def etiqueta_cliente(u: Usuario) -> str:
    """Lo que se ve y se elige en la lista: "Nombre · 7771234567 · #12" (el #id es lo que se lee)."""
    return " · ".join(x for x in (u.nombre, u.telefono, f"#{u.id}") if x)


def _cliente_de(texto: str, db) -> Usuario | None:
    """Acepta lo que muestra la lista ("… #12"), o un teléfono de 10 dígitos de un cliente dado de alta."""
    m = re.search(r"#(\d+)\s*$", texto or "")
    if m:
        return db.get(Usuario, int(m.group(1)))
    tel = _telefono(texto)
    if len(tel) == 10:
        return db.scalar(select(Usuario).where(Usuario.telefono == tel).order_by(Usuario.id))
    return None


def alta_cliente(db, nombre: str, telefono: str, email: str = "") -> tuple[Usuario | None, str]:
    """Alta rápida desde el admin. Sin correo se guarda uno interno; la persona no puede entrar con él,
    pero si después crea su cuenta con ese WhatsApp verá sus apartados. Si el WhatsApp ya existe, usa ese cliente."""
    import secrets
    from .auth import hashear
    nombre, tel, email = " ".join(nombre.split())[:120], _telefono(telefono), (email or "").strip().lower()
    if len(nombre) < 2:
        return None, "Escribe el nombre del cliente."
    if len(tel) != 10:
        return None, "El WhatsApp del cliente debe tener 10 dígitos."
    existe = db.scalar(select(Usuario).where(Usuario.telefono == tel).order_by(Usuario.id))
    if existe:
        return existe, ""
    if email:
        from .cuenta import EMAIL
        if not EMAIL.match(email):
            return None, "El correo del cliente no es válido (o déjalo vacío)."
        if db.scalar(select(Usuario.id).where(Usuario.email == email)):
            return None, "Ya hay un cliente con ese correo: búscalo en la lista."
    else:
        email = f"{tel}.{secrets.token_hex(3)}{SIN_CORREO}"
    u = Usuario(nombre=nombre, email=email, telefono=tel, password=hashear(secrets.token_urlsafe(24)), rol="cliente")
    db.add(u)
    db.flush()
    return u, ""


def _producto_de(texto: str, db) -> Producto | None:
    """Acepta el id, el SKU (RB-0012) o lo que muestra la lista ("RB-0012 · Nombre")."""
    m = re.match(r"\s*(?:rb-?)?0*(\d+)\b", texto or "", re.I)
    return db.get(Producto, int(m.group(1))) if m else None


@router_admin.post("/nuevo")
def crear(producto: str = Form(...), cliente: str = Form(""), nuevo: str = Form(""), nuevo_nombre: str = Form(""),
          nuevo_telefono: str = Form(""), nuevo_email: str = Form(""), cantidad: str = Form("1"),
          precio: str = Form(""), fecha_limite: str = Form(""), notas: str = Form(""), abono: str = Form(""),
          metodo: str = Form("efectivo"), yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    def error(msg: str) -> RedirectResponse:
        from urllib.parse import quote
        return RedirectResponse(f"/admin/apartados/nuevo?error={quote(msg)}", 303)

    p = _producto_de(producto, db)
    if not p:
        return error("Elige el producto que te apartaron (escribe su SKU, p. ej. RB-0012).")
    if nuevo:  # sin cuenta: solo nombre y teléfono, no se crea usuario
        u = None
        nombre, tel = " ".join(nuevo_nombre.split())[:120], _telefono(nuevo_telefono)
        if len(nombre) < 2:
            return error("Escribe el nombre de quien aparta.")
        if len(tel) != 10:
            return error("El teléfono debe tener 10 dígitos.")
    else:
        u = _cliente_de(cliente, db)
        if not u:
            return error("Elige un cliente de la lista, o usa “Sin cuenta” y escribe nombre y teléfono.")
        nombre, tel = u.nombre, _telefono(u.telefono)
    cant = int(cantidad) if cantidad.strip().isdigit() and int(cantidad) > 0 else 1
    if p.disponibles < cant:
        return error(f"{p.sku} solo tiene {p.disponibles} pieza(s) disponible(s); no se pueden apartar {cant}.")
    try:
        total = _monto(precio) if precio.strip() else p.precio * cant
    except ValueError:
        total = p.precio * cant
    a = Apartado(producto_id=p.id, usuario_id=u.id if u else None, nombre=nombre, telefono=tel, cantidad=cant,
                 precio=total, fecha_limite=_fecha(fecha_limite), notas=notas.strip(),
                 producto_nombre=p.nombre, producto_sku=p.sku, producto_foto=p.foto or "")
    db.add(a)
    try:
        primero = _monto(abono) if abono.strip() else 0
    except ValueError:
        primero = 0
    if primero > 0:
        a.abonos.append(Abono(monto=primero, metodo=metodo if metodo in dict(METODOS_PAGO) else "otro",
                              nota="Anticipo"))
    db.flush()
    catalogo.recalcular(db, p)
    if a.saldo <= 0:  # pagó todo de una vez
        _liquidar(db, a)
        db.commit()
        return _volver(a.id, ok="liquidado")
    db.commit()
    return _volver(a.id, ok="nuevo")


@router_admin.get("/{aid}", response_class=HTMLResponse)
def ver(request: Request, aid: int, ok: str = "", error: str = "", yo: Usuario = Depends(solo_admin),
        db=Depends(get_db)):
    a = o404(db.get(Apartado, aid))
    tel = f"52{a.telefono}" if len(a.telefono) == 10 else a.telefono
    otros = []
    if a.usuario_id:
        otros = list(db.scalars(select(Apartado).where(Apartado.usuario_id == a.usuario_id, Apartado.id != a.id)
                                .order_by(Apartado.id.desc())))
    return render(request, "admin/apartado.html", a=a, metodos=METODOS_PAGO, estados=ESTADOS_APARTADO,
                  destinos=DESTINOS_ABONADO,
                  hoy=datetime.now().strftime("%Y-%m-%d"), wa=f"https://wa.me/{tel}", otros=otros,
                  clientes=_clientes(db), etiqueta=etiqueta_cliente, ok=ok, error=error)


@router_admin.post("/{aid}/datos")
def guardar_datos(aid: int, nombre: str = Form(""), telefono: str = Form(""), cliente: str = Form(""),
                  precio: str = Form(...), fecha_limite: str = Form(""), notas: str = Form(""),
                  yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    a = o404(db.get(Apartado, aid))
    nombre, tel = " ".join(nombre.split())[:120], _telefono(telefono)
    if len(nombre) < 2 or len(tel) != 10:
        return _volver(aid, error="datos")
    a.nombre, a.telefono = nombre, tel
    u = _cliente_de(cliente, db) if cliente.strip() else None  # cuenta ligada: opcional
    a.usuario_id = u.id if u else None
    try:
        a.precio = _monto(precio)
    except ValueError:
        pass
    a.fecha_limite = _fecha(fecha_limite)
    a.notas = notas.strip()
    db.commit()
    return _volver(aid, ok="datos")


@router_admin.post("/{aid}/abono")
def agregar_abono(aid: int, monto: str = Form(...), metodo: str = Form("efectivo"), fecha: str = Form(""),
                  nota: str = Form(""), yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    a = o404(db.get(Apartado, aid))
    if a.estado != "activo":
        return _volver(aid, error="cerrado")
    try:
        cantidad = _monto(monto)
    except ValueError:
        return _volver(aid, error="monto")
    if cantidad <= 0:
        return _volver(aid, error="monto")
    if cantidad > a.saldo:
        return _volver(aid, error="excede")
    f = _fecha(fecha)
    if f and f.date() == datetime.now().date():
        f = datetime.now()
    a.abonos.append(Abono(monto=cantidad, metodo=metodo if metodo in dict(METODOS_PAGO) else "otro",
                          fecha=f or datetime.now(), nota=nota.strip()[:250]))
    db.flush()
    if a.saldo <= 0:  # quedó en $0: se marca vendido solo
        _liquidar(db, a)
        db.commit()
        return _volver(aid, ok="liquidado")
    db.commit()
    return _volver(aid, ok="abono")


@router_admin.post("/{aid}/abono/{bid}/borrar")
def borrar_abono(aid: int, bid: int, yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    a = o404(db.get(Apartado, aid))
    b = db.get(Abono, bid)
    if b and b.apartado_id == a.id and a.estado == "activo":
        db.delete(b)
        db.commit()
    return _volver(aid)


@router_admin.post("/{aid}/liquidar")
def liquidar(aid: int, yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    """Pago completo: se entrega y se registra la venta (cuenta en el resumen)."""
    a = o404(db.get(Apartado, aid))
    if a.estado != "activo":
        return _volver(aid)
    if a.saldo > 0:
        return _volver(aid, error="saldo")
    _liquidar(db, a)
    db.commit()
    return _volver(aid, ok="liquidado")


def _liquidar(db, a: Apartado) -> None:
    """Pagado completo: se cierra y se registra la venta (cuenta como vendido en el resumen)."""
    a.estado, a.cerrado = "liquidado", datetime.now()
    db.flush()
    if a.producto:
        v = catalogo.registrar_venta(db, a.producto, a.cantidad, round(a.precio / (a.cantidad or 1)),
                                     canal="apartado", nota=f"Apartado {a.folio} · {a.nombre}")
        a.venta_id = v.id


@router_admin.post("/{aid}/cancelar")
def cancelar(aid: int, abonado: str = Form(""), yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    """Vencido o cancelado: la pieza vuelve a la tienda. Los abonos quedan anotados como historial
    y se anota qué se hizo con lo abonado (lo decide el admin)."""
    a = o404(db.get(Apartado, aid))
    if a.estado != "activo":
        return _volver(aid)
    if a.pagado and abonado in dict(DESTINOS_ABONADO):
        motivo = "Vencido" if a.vencido else "Cancelado"
        linea = f"{motivo} el {datetime.now():%d/%m/%Y}: lo abonado ({a.pagado:,} pesos) {dict(DESTINOS_ABONADO)[abonado]}."
        a.notas = (a.notas + "\n" if a.notas else "") + linea
    a.estado, a.cerrado = "cancelado", datetime.now()
    db.flush()
    if a.producto:
        catalogo.recalcular(db, a.producto)
    db.commit()
    return _volver(aid, ok="cancelado")


@router_admin.post("/{aid}/reabrir")
def reabrir(aid: int, yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    """Deshace liquidar o cancelar (por si fue un error). Borra la venta que generó."""
    a = o404(db.get(Apartado, aid))
    if a.estado == "activo":
        return _volver(aid)
    if a.estado == "cancelado" and a.producto and a.producto.disponibles < a.cantidad:
        return _volver(aid, error="sin_piezas")
    if a.venta_id:
        v = db.get(Venta, a.venta_id)
        if v:
            if v.devoluciones:
                return _volver(aid, error="devolucion")
            db.delete(v)
        a.venta_id = None
    a.estado, a.cerrado = "activo", None
    db.flush()
    if a.producto:
        catalogo.recalcular(db, a.producto)
    db.commit()
    return _volver(aid, ok="reabierto")


@router_admin.post("/{aid}/eliminar")
def eliminar(aid: int, yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    """Solo apartados cancelados (para limpiar errores de captura)."""
    a = o404(db.get(Apartado, aid))
    if a.estado != "cancelado":
        return _volver(aid)
    db.delete(a)
    db.commit()
    return RedirectResponse("/admin/apartados?estado=cancelado", 303)


# ---------------------------------------------------------------- cliente (Mi cuenta)
def apartados_de(db, u: Usuario) -> list[Apartado]:
    """Apartados ligados a la cuenta del cliente, o con su mismo WhatsApp (si se registró por su cuenta)."""
    tel = _telefono(u.telefono)
    cond = Apartado.usuario_id == u.id
    if len(tel) == 10:
        cond = or_(cond, Apartado.telefono == tel)
    return list(db.scalars(select(Apartado).options(selectinload(Apartado.abonos))
                           .where(cond).order_by(Apartado.id.desc())))


@router_cliente.get("/cuenta/apartados/{aid}", response_class=HTMLResponse)
def ver_cliente(request: Request, aid: int, u: Usuario = Depends(requiere_usuario), db=Depends(get_db)):
    a = o404(db.get(Apartado, aid))
    mismo_tel = len(a.telefono) == 10 and a.telefono == _telefono(u.telefono)
    if a.usuario_id != u.id and not mismo_tel and not u.es_admin:
        raise HTTPException(404)
    from urllib.parse import quote
    from .marca import marca_actual
    m = marca_actual.get()
    txt = f"Hola {m.nombre}, te escribo por mi apartado *{a.folio}* ({a.producto_nombre})."
    return render(request, "cuenta/apartado.html", a=a, wa=f"https://wa.me/{m.whatsapp}?text={quote(txt)}")
