"""Órdenes › Órdenes: todas las ventas en una sola lista (estilo Ventas › Órdenes de Magento).

Una fila por venta:
- Pedido en línea (una fila por pedido, con su estado; los cancelados solo si se filtran).
- Venta por fuera de la plataforma (registrada desde el producto: en persona, WhatsApp, etc.).
- Apartado liquidado.
- Devolución (fila en rojo, monto negativo).

No guarda nada nuevo: todo sale de pedidos, ventas y apartados. El admin ve todo; el vendedor ve la
misma lista solo con sus productos (/vendedor/ordenes)."""
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse
from sqlalchemy import and_, or_, select
from sqlalchemy.orm import selectinload

from .admin_extra import solo_admin
from .db import ESTADOS_PEDIDO, Apartado, Pedido, PedidoItem, Producto, Usuario, Vendedor, Venta, dinero
from .vendedores import _pedidos_mios, vendedor_requerido
from .web import get_db, render

router_admin = APIRouter(prefix="/admin/ordenes")
router_vendedor = APIRouter(prefix="/vendedor/ordenes")

TIPOS = [("linea", "En línea"), ("fuera", "Por fuera"), ("apartado", "Apartado"), ("devolucion", "Devolución")]
ESTADOS = ESTADOS_PEDIDO + [("por_cobrar", "Por cobrar")]
PERIODOS = [("", "Todas las fechas"), ("hoy", "Hoy"), ("7", "Últimos 7 días"), ("30", "Últimos 30 días"),
            ("mes", "Este mes"), ("rango", "Rango…")]
POR_PAGINA = 50


@dataclass
class Orden:
    tipo: str            # linea | fuera | apartado | devolucion
    folio: str
    fecha: datetime
    cliente: str
    telefono: str
    productos: list[str]
    vendedores: list[str]
    piezas: int
    total: int
    ganancia: int | None
    estado: str          # clave para el color (nuevo, confirmado, entregado, cancelado)
    estado_nombre: str
    url: str
    pago: str = ""       # Pagado / Sin pago (pedidos)
    nota: str = ""
    vendedor_ids: set = field(default_factory=set)  # 0 = Rey Basar
    estado_pedido: str = ""
    por_cobrar: bool = False
    venta_id: int | None = None      # venta por fuera o de apartado (para corregir quién la vendió)
    sin_vendedora: bool = False      # sin vendedora y nadie ha revisado quién la vendió: sale en rojo

    @property
    def tipo_nombre(self) -> str:
        return dict(TIPOS)[self.tipo]

    @property
    def busqueda(self) -> str:
        return " ".join([self.folio, self.cliente, self.telefono, self.nota, *self.productos]).lower()


def _suma(valores) -> int | None:
    vals = [x for x in valores if x is not None]
    return dinero(sum(vals)) if vals else None


def _dueno(p: Producto | None) -> tuple[int, str]:
    if p is None:
        return -1, "—"
    return p.vendedor_id or 0, (p.cuenta_vendedor.nombre if p.cuenta_vendedor else "Rey Basar")


def _es_mio(v: Vendedor | None, producto: Producto | None, revendedor_id: int | None) -> bool:
    if v is None:
        return True
    return (producto is not None and producto.vendedor_id == v.id) or revendedor_id == v.id


def _ganancia(vt: Venta, v: Vendedor | None) -> int | None:
    """Ganancia de una venta para quien la ve: el revendedor ve su comisión; el dueño, su margen menos la comisión."""
    com = dinero((vt.comision_reventa or 0) * vt.cantidad) if vt.revendedor_id else 0
    if v and vt.revendedor_id == v.id:
        return com
    g = vt.ganancia
    return None if g is None else dinero(g - com)


def juntar(db, v: Vendedor | None, B: str) -> list[Orden]:
    """Todas las ventas como filas, de la más nueva a la más vieja (v = vendedor: solo lo suyo)."""
    filas: list[Orden] = []
    # Dic 2026: todo es de Rey Basar, así que la columna Vendedor muestra quién la VENDIÓ (la
    # revendedora) y no al dueño del producto. Sin vendedora = Rey Basar.
    nombres = {0: "Rey Basar", **{x.id: x.nombre for x in db.scalars(select(Vendedor))}}

    def quien(revendedor_id: int | None) -> tuple[int, str]:
        k = revendedor_id or 0
        return k, nombres.get(k, "—")

    # ---- pedidos en línea
    q = select(Pedido).options(selectinload(Pedido.items).selectinload(PedidoItem.producto)
                               .selectinload(Producto.cuenta_vendedor))
    if v:
        q = q.where(_pedidos_mios(db, v))
    pedidos = list(db.scalars(q))
    ventas_web: dict[int, list[Venta]] = {}
    if pedidos:
        for vt in db.scalars(select(Venta).options(selectinload(Venta.producto))
                             .where(Venta.pedido_id.in_([p.id for p in pedidos]), Venta.cantidad > 0)):
            ventas_web.setdefault(vt.pedido_id, []).append(vt)
    for p in pedidos:
        items = [i for i in p.items if _es_mio(v, i.producto, i.revendedor_id)] if v else list(p.items)
        if v and not items and p.tienda_id != v.id:
            continue
        duenos = dict(quien(i.revendedor_id) for i in items)
        vts = [x for x in ventas_web.get(p.id, []) if _es_mio(v, x.producto, x.revendedor_id)]
        filas.append(Orden(
            tipo="linea", folio=p.folio, fecha=p.creado, cliente=p.nombre, telefono=p.telefono,
            productos=[i.nombre + (f" ×{i.cantidad}" if (i.cantidad or 1) > 1 else "") for i in items],
            vendedores=sorted(set(duenos.values())), vendedor_ids=set(duenos),
            piezas=sum(i.cantidad or 1 for i in items),
            total=p.total if not v else dinero(sum(i.total for i in items)),
            ganancia=_suma(_ganancia(x, v) for x in vts),
            estado=p.estado, estado_nombre=p.estado_nombre, estado_pedido=p.estado, por_cobrar=p.por_cobrar,
            pago=("Pagado" if p.pagado else ("" if p.estado == "cancelado" else "Sin pago")),
            url=f"{B}/pedidos/{p.id}"))

    # ---- ventas por fuera y devoluciones (las ventas web positivas ya van dentro de su pedido)
    q = select(Venta).options(selectinload(Venta.producto).selectinload(Producto.cuenta_vendedor)) \
        .where(or_(and_(Venta.pedido_id.is_(None), Venta.canal != "apartado"), Venta.cantidad < 0))
    for vt in db.scalars(q):
        if not _es_mio(v, vt.producto, vt.revendedor_id):
            continue
        k, n = quien(vt.revendedor_id)
        devol = vt.cantidad < 0
        url = f"{B}/producto/{vt.producto_id}#ventas" if vt.producto_id else ""
        if devol and vt.pedido_id:
            url = f"{B}/pedidos/{vt.pedido_id}"
        origen = (f"de P-{vt.pedido_id:05d}" if vt.pedido_id else "venta por fuera") if devol else ""
        filas.append(Orden(
            tipo="devolucion" if devol else "fuera",
            folio=f"{'D' if devol else 'V'}-{vt.id:05d}", fecha=vt.fecha,
            cliente="", telefono="", nota=" · ".join(x for x in (origen, vt.nota) if x),
            productos=[vt.nombre + (f" ×{abs(vt.cantidad)}" if abs(vt.cantidad) > 1 else "")],
            vendedores=[n] if k >= 0 else [], vendedor_ids={k} if k >= 0 else set(),
            piezas=vt.cantidad, total=vt.total, ganancia=_ganancia(vt, v),
            venta_id=None if devol else vt.id,
            sin_vendedora=not devol and not vt.revendedor_id and not vt.vendedor_revisado,
            estado="cancelado" if devol else "entregado",
            estado_nombre="Devolución" if devol else ("Vendida" if not vt.devueltas else f"{vt.devueltas} devuelta(s)"),
            url=url))

    # ---- apartados liquidados
    q = select(Apartado).options(selectinload(Apartado.producto).selectinload(Producto.cuenta_vendedor),
                                 selectinload(Apartado.abonos)).where(Apartado.estado == "liquidado")
    aps = list(db.scalars(q))
    ganancias, revende, revisada = {}, {}, {}
    ids = [a.venta_id for a in aps if a.venta_id]
    if ids:
        for x in db.scalars(select(Venta).where(Venta.id.in_(ids))):
            ganancias[x.id] = x.ganancia
            revende[x.id] = x.revendedor_id  # dic 2026: la vendedora que vendió/cobró la mercancía de Rey Basar
            revisada[x.id] = x.vendedor_revisado
    for a in aps:
        if not _es_mio(v, a.producto, revende.get(a.venta_id)):
            continue
        k, n = quien(revende.get(a.venta_id))
        filas.append(Orden(
            tipo="apartado", folio=a.folio, fecha=a.cerrado or a.creado, cliente=a.nombre, telefono=a.telefono,
            productos=[(a.producto_nombre or "Producto") + (f" ×{a.cantidad}" if a.cantidad > 1 else "")],
            vendedores=[n] if k >= 0 else [], vendedor_ids={k} if k >= 0 else set(),
            piezas=a.cantidad, total=a.precio, ganancia=ganancias.get(a.venta_id),
            venta_id=a.venta_id,
            sin_vendedora=bool(a.venta_id) and not revende.get(a.venta_id) and not revisada.get(a.venta_id),
            estado="entregado", estado_nombre="Liquidado", nota=f"{len(a.abonos)} abono(s)",
            url=f"{B}/apartados/{a.id}"))

    filas.sort(key=lambda o: o.fecha, reverse=True)
    return filas


def _rango(periodo: str, desde: str, hasta: str) -> tuple[datetime | None, datetime | None]:
    hoy = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    if periodo == "hoy":
        return hoy, None
    if periodo in ("7", "30"):
        return hoy - timedelta(days=int(periodo) - 1), None
    if periodo == "mes":
        return hoy.replace(day=1), None
    if periodo == "rango":
        def f(x):
            try:
                return datetime.strptime(x, "%Y-%m-%d")
            except ValueError:
                return None
        d, h = f(desde), f(hasta)
        return d, (h + timedelta(days=1)) if h else None
    return None, None


def _pagina(request: Request, db, v: Vendedor | None, B: str, layout: str | None,
            q: str, tipo: str, estado: str, vendedor: str, periodo: str, desde: str, hasta: str, pagina: int):
    filas = juntar(db, v, B)
    ini, fin = _rango(periodo, desde, hasta)
    if ini:
        filas = [o for o in filas if o.fecha >= ini]
    if fin:
        filas = [o for o in filas if o.fecha < fin]
    if tipo:
        filas = [o for o in filas if o.tipo == tipo]
    if estado == "por_cobrar":
        filas = [o for o in filas if o.por_cobrar]
    elif estado:
        filas = [o for o in filas if o.estado_pedido == estado]
    else:  # como Magento: los pedidos cancelados solo salen si se filtran
        filas = [o for o in filas if o.estado_pedido != "cancelado"]
    if vendedor and not v:
        clave = 0 if vendedor == "rb" else (int(vendedor) if vendedor.isdigit() else -2)
        filas = [o for o in filas if clave in o.vendedor_ids]
    texto = q.strip().lower()
    if texto:
        filas = [o for o in filas if texto in o.busqueda]

    validas = [o for o in filas if o.estado_pedido != "cancelado"]
    totales = {"ordenes": len([o for o in validas if o.tipo != "devolucion"]),
               "vendido": dinero(sum(o.total for o in validas)) or 0,
               "ganancia": _suma(o.ganancia for o in validas) or 0,
               "por_cobrar": dinero(sum(o.total for o in validas if o.por_cobrar)) or 0,
               "devoluciones": dinero(-sum(o.total for o in validas if o.tipo == "devolucion")) or 0}
    paginas = max(1, -(-len(filas) // POR_PAGINA))
    pagina = min(max(pagina, 1), paginas)
    vendedores = [] if v else list(db.scalars(select(Vendedor).order_by(Vendedor.nombre)))
    params = {k: x for k, x in dict(q=q, tipo=tipo, estado=estado, vendedor=vendedor, periodo=periodo,
                                     desde=desde, hasta=hasta).items() if x}
    return render(request, "admin/ordenes.html", ordenes=filas[(pagina - 1) * POR_PAGINA: pagina * POR_PAGINA],
                  total_filas=len(filas), pagina=pagina, paginas=paginas, params=params, totales=totales,
                  q=q, tipo=tipo, estado=estado, vendedor=vendedor, periodo=periodo, desde=desde, hasta=hasta,
                  tipos=TIPOS, estados=ESTADOS, periodos=PERIODOS, vendedores=vendedores,
                  B=B, layout=layout, v=v, error=request.query_params.get("error", "")[:200])


@router_admin.get("", response_class=HTMLResponse)
def ordenes_admin(request: Request, q: str = "", tipo: str = "", estado: str = "", vendedor: str = "",
                  periodo: str = "", desde: str = "", hasta: str = "", pagina: int = 1,
                  yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    return _pagina(request, db, None, "/admin", None, q, tipo, estado, vendedor, periodo, desde, hasta, pagina)


@router_vendedor.get("", response_class=HTMLResponse)
def ordenes_vendedor(request: Request, q: str = "", tipo: str = "", estado: str = "",
                     periodo: str = "", desde: str = "", hasta: str = "", pagina: int = 1,
                     v: Vendedor = Depends(vendedor_requerido), db=Depends(get_db)):
    return _pagina(request, db, v, "/vendedor", "vendedor/base.html", q, tipo, estado, "", periodo, desde, hasta,
                   pagina)


# ---------------------------------------------------------------- comisiones de reventa
@dataclass
class Comision:
    fecha: datetime
    folio: str
    url: str
    producto: str
    dueno: str
    revendedor: str
    piezas: int
    precio: int
    por_pieza: int
    estado: str          # entregado | pendiente | devuelto
    estado_nombre: str

    @property
    def total(self) -> int:
        return dinero(self.por_pieza * self.piezas)


def comisiones(db, v: Vendedor | None, B: str) -> list[Comision]:
    """Ventas de productos ajenos conseguidas por un vendedor (v) o por todos (admin), con su comisión.
    Entregadas: ya ganadas (sin las piezas devueltas). Pendientes: pedidos nuevos o confirmados."""
    nombres = {x.id: x.nombre for x in db.scalars(select(Vendedor))}
    filas: list[Comision] = []
    q = select(Venta).options(selectinload(Venta.producto).selectinload(Producto.cuenta_vendedor),
                              selectinload(Venta.devoluciones)) \
        .where(Venta.revendedor_id.is_not(None), Venta.cantidad > 0)
    if v:
        q = q.where(Venta.revendedor_id == v.id)
    for vt in db.scalars(q):
        netas = vt.cantidad - vt.devueltas
        folio = f"P-{vt.pedido_id:05d}" if vt.pedido_id else f"V-{vt.id:05d}"
        url = f"{B}/pedidos/{vt.pedido_id}" if vt.pedido_id else (f"{B}/producto/{vt.producto_id}#ventas"
                                                                  if vt.producto_id and not v else "")
        filas.append(Comision(
            fecha=vt.fecha, folio=folio, url=url, producto=vt.nombre, dueno=_dueno(vt.producto)[1],
            revendedor=nombres.get(vt.revendedor_id, "—"), piezas=netas, precio=vt.precio_unitario,
            por_pieza=vt.comision_reventa or 0,
            estado="entregado" if netas > 0 else "cancelado",
            estado_nombre=("Entregado" if not vt.devueltas else f"{vt.devueltas} devuelta(s)") if netas > 0
            else "Devuelto"))
    q = select(PedidoItem, Pedido).join(Pedido, PedidoItem.pedido_id == Pedido.id) \
        .options(selectinload(PedidoItem.producto).selectinload(Producto.cuenta_vendedor)) \
        .where(PedidoItem.revendedor_id.is_not(None), Pedido.estado.in_(("nuevo", "confirmado")))
    if v:
        q = q.where(PedidoItem.revendedor_id == v.id)
    for it, ped in db.execute(q):
        filas.append(Comision(
            fecha=ped.creado, folio=ped.folio, url=f"{B}/pedidos/{ped.id}", producto=it.nombre,
            dueno=_dueno(it.producto)[1], revendedor=nombres.get(it.revendedor_id, "—"),
            piezas=it.cantidad or 1, precio=it.precio, por_pieza=it.comision_reventa or 0,
            estado="nuevo", estado_nombre=f"Pendiente ({ped.estado_nombre.lower()})"))
    filas.sort(key=lambda c: c.fecha, reverse=True)
    return filas


def _pagina_comisiones(request: Request, db, v: Vendedor | None, B: str, layout: str | None, vendedor: str,
                       periodo: str, desde: str, hasta: str):
    filas = comisiones(db, v, B)
    ini, fin = _rango(periodo, desde, hasta)
    if ini:
        filas = [c for c in filas if c.fecha >= ini]
    if fin:
        filas = [c for c in filas if c.fecha < fin]
    vendedores = [] if v else list(db.scalars(select(Vendedor).order_by(Vendedor.nombre)))
    if vendedor and not v:
        nombre = next((x.nombre for x in vendedores if str(x.id) == vendedor), None)
        filas = [c for c in filas if c.revendedor == nombre]
    ganadas = [c for c in filas if c.estado == "entregado"]
    pendientes = [c for c in filas if c.estado == "nuevo"]
    totales = {"ganado": dinero(sum(c.total for c in ganadas)) or 0, "piezas": sum(c.piezas for c in ganadas),
               "pendiente": dinero(sum(c.total for c in pendientes)) or 0,
               "piezas_pendientes": sum(c.piezas for c in pendientes)}
    params = {k: x for k, x in dict(vendedor=vendedor, periodo=periodo, desde=desde, hasta=hasta).items() if x}
    return render(request, "admin/comisiones.html", comisiones=filas, totales=totales, params=params,
                  vendedor=vendedor, periodo=periodo, desde=desde, hasta=hasta, periodos=PERIODOS,
                  vendedores=vendedores, B=B, layout=layout, v=v)


@router_admin.get("/comisiones", response_class=HTMLResponse)
def comisiones_admin(request: Request, vendedor: str = "", periodo: str = "", desde: str = "", hasta: str = "",
                     yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    return _pagina_comisiones(request, db, None, "/admin", None, vendedor, periodo, desde, hasta)


@router_vendedor.get("/comisiones", response_class=HTMLResponse)
def comisiones_vendedor(request: Request, periodo: str = "", desde: str = "", hasta: str = "",
                        v: Vendedor = Depends(vendedor_requerido), db=Depends(get_db)):
    return _pagina_comisiones(request, db, v, "/vendedor", "vendedor/base.html", "", periodo, desde, hasta)
