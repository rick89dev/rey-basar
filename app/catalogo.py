"""Lógica del catálogo: alta, edición, fotos y consultas."""
import re
import unicodedata
import uuid
from pathlib import Path

from PIL import Image, ImageOps
from sqlalchemy import and_, case, or_, select
from sqlalchemy.orm import Session, selectinload

from .config import CATEGORIA_NOMBRE, MEDIA_DIR
from .db import Foto, Producto, dinero

MAX_LADO = 1600
MINIATURAS = (400, 800)  # copias WebP para tarjetas y galería: <nombre>-400.webp y <nombre>-800.webp


def slugify(texto: str) -> str:
    t = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", t.lower()).strip("-") or "producto"


def _slug_unico(db: Session, base: str, excluir: int | None = None) -> str:
    slug, n = base, 2
    while True:
        q = select(Producto.id).where(Producto.slug == slug)
        if excluir:
            q = q.where(Producto.id != excluir)
        if not db.scalar(q):
            return slug
        slug, n = f"{base}-{n}", n + 1


def guardar_imagen(datos: bytes) -> str:
    """Guarda la foto tal cual (solo orienta y limita a 1600px). Devuelve nombre relativo."""
    from io import BytesIO
    MEDIA_DIR.mkdir(parents=True, exist_ok=True)
    img = ImageOps.exif_transpose(Image.open(BytesIO(datos)))
    if img.mode not in ("RGB", "RGBA"):
        img = img.convert("RGB")
    img.thumbnail((MAX_LADO, MAX_LADO))
    nombre = f"{uuid.uuid4().hex[:16]}"
    if img.mode == "RGBA":
        nombre += ".png"
        img.save(MEDIA_DIR / nombre, optimize=True)
    else:
        nombre += ".jpg"
        img.save(MEDIA_DIR / nombre, quality=88, optimize=True)
    guardar_miniaturas(img, nombre)
    return nombre


def ruta_miniatura(nombre: str, ancho: int) -> Path:
    return MEDIA_DIR / f"{Path(nombre).stem}-{ancho}.webp"


def guardar_miniaturas(img: Image.Image, nombre: str) -> None:
    """Copias WebP chicas de la foto (el original de 1600px pesa 300-400 KB y en una tarjeta se ve de ~200px)."""
    for ancho in MINIATURAS:
        copia = img.copy()
        copia.thumbnail((ancho, ancho * 2))  # limita el ancho; las fotos verticales conservan su proporción
        copia.save(ruta_miniatura(nombre, ancho), "WEBP", quality=80, method=6)


def generar_miniaturas(nombre: str) -> bool:
    """Crea las miniaturas que falten de una foto ya guardada. Devuelve True si creó alguna."""
    if "/" in nombre or not (MEDIA_DIR / nombre).exists():
        return False
    if all(ruta_miniatura(nombre, a).exists() for a in MINIATURAS):
        return False
    img = Image.open(MEDIA_DIR / nombre)
    if img.mode not in ("RGB", "RGBA"):
        img = img.convert("RGB")
    guardar_miniaturas(img, nombre)
    return True


def normalizar_categoria(categoria: str, sub: str | None = "") -> tuple[str, str]:
    """Acepta las claves viejas (dama, caballero, ninas, ninos) y las pasa a Ropa → subcategoría."""
    from .config import CATEGORIAS_ANTERIORES
    categoria = (categoria or "").strip().lower()
    if categoria in CATEGORIAS_ANTERIORES:
        return CATEGORIAS_ANTERIORES[categoria], categoria
    return categoria, (sub or "")


def subcategoria_valida(categoria: str, sub: str | None) -> str:
    from .config import SUBCATEGORIAS
    return sub if sub and sub in dict(SUBCATEGORIAS.get(categoria, [])) else ""


def crear(db: Session, *, nombre: str, categoria: str, precio: int, fotos: list[bytes] = (),
          **campos) -> Producto:
    categoria, campos["subcategoria"] = normalizar_categoria(categoria, campos.get("subcategoria"))
    if categoria not in CATEGORIA_NOMBRE:
        raise ValueError(f"Categoría inválida: {categoria}")
    campos["subcategoria"] = subcategoria_valida(categoria, campos.get("subcategoria"))
    p = Producto(nombre=nombre.strip(), categoria=categoria, precio=dinero(precio) or 0, slug="tmp", **campos)
    db.add(p)
    db.flush()
    p.slug = _slug_unico(db, slugify(p.nombre))
    agregar_fotos(db, p, fotos)
    db.commit()
    return p


def actualizar(db: Session, p: Producto, **campos) -> Producto:
    for k, v in campos.items():
        setattr(p, k, v)
    if "nombre" in campos:
        p.slug = _slug_unico(db, slugify(p.nombre), excluir=p.id)
    db.commit()
    return p


def agregar_fotos(db: Session, p: Producto, fotos) -> None:
    orden = max((f.orden for f in p.fotos), default=-1) + 1
    for datos in fotos:
        if datos:
            p.fotos.append(Foto(archivo=guardar_imagen(datos), orden=orden))
            orden += 1


def quitar_foto(db: Session, foto: Foto) -> None:
    _borrar_archivo(foto.archivo)
    db.delete(foto)
    db.commit()


def hacer_principal(db: Session, p: Producto, foto_id: int) -> None:
    fotos = sorted(p.fotos, key=lambda f: (f.id != foto_id, f.orden))
    for i, f in enumerate(fotos):
        f.orden = i
    db.commit()


def tiene_ventas(db: Session, p: Producto) -> bool:
    from .db import Venta
    return bool(db.scalar(select(Venta.id).where(Venta.producto_id == p.id).limit(1)))


def eliminar(db: Session, p: Producto) -> None:
    from .db import CatalogoVendedor
    # Quitarlo también de los catálogos de reventa de otros vendedores (SQLite no borra en cascada).
    for c in db.scalars(select(CatalogoVendedor).where(CatalogoVendedor.producto_id == p.id)):
        db.delete(c)
    for f in p.fotos:
        _borrar_archivo(f.archivo)
    db.delete(p)
    db.commit()


def _borrar_archivo(nombre: str) -> None:
    if "/" not in nombre:
        Path(MEDIA_DIR / nombre).unlink(missing_ok=True)
        for ancho in MINIATURAS:
            ruta_miniatura(nombre, ancho).unlink(missing_ok=True)


def en_catalogo_de(vid: int):
    """Condición SQL: productos que muestra la tienda del vendedor (los suyos + los que revende)."""
    from .db import revende_ids
    incluidos = revende_ids(vid)  # incluidos uno por uno + lotes asignados por el admin
    return or_(Producto.vendedor_id == vid, and_(Producto.reventa.is_(True), Producto.id.in_(incluidos)))


def _base():
    from .db import Vendedor
    from .marca import marca_actual
    # Los productos de un vendedor suspendido no salen en la tienda.
    activos = select(Vendedor.id).where(Vendedor.activo.is_(True))
    q = (select(Producto).options(selectinload(Producto.fotos))
         .where(Producto.visible.is_(True), Producto.vendido.is_(False),
                # Apartado (todas sus piezas en apartados o pedidos abiertos): no sale en la tienda
                Producto.apartado.is_(False),
                or_(Producto.vendedor_id.is_(None), Producto.vendedor_id.in_(activos))))
    m = marca_actual.get()
    if not m.es_rb:  # tienda con marca propia: solo su catálogo
        q = q.where(en_catalogo_de(m.vid))
    return q


def en_tienda(db: Session, p: Producto) -> bool:
    """¿Se puede ver/comprar este producto en la tienda (dominio) actual?"""
    from .marca import marca_actual
    m = marca_actual.get()
    return m.es_rb or db.scalar(select(Producto.id).where(Producto.id == p.id, en_catalogo_de(m.vid))) is not None


def _nivel(subcategoria: str | None):
    """0 = asignado directo a lo que se ve; 1, 2… = subcategorías cada vez más profundas."""
    sub = subcategoria or ""
    sin_guion = ~Producto.subcategoria.like("%\\_%", escape="\\")
    if sub:
        return case((Producto.subcategoria == sub, 0), else_=1)
    return case((Producto.subcategoria == "", 0), (sin_guion, 1), else_=2)


def listar(db: Session, *, categoria: str | None = None, subcategoria: str | None = None,
           condicion: str | None = None,
           texto: str | None = None, orden: str = "nuevos", limite: int | None = None,
           destacados: bool = False, descuentos: bool = False, por_nivel: bool = False) -> list[Producto]:
    q = _base()
    if categoria:
        q = q.where(Producto.categoria == categoria)
    if subcategoria:  # "dama" incluye "dama_accesorios"
        q = q.where(or_(Producto.subcategoria == subcategoria, Producto.subcategoria.like(subcategoria + "\\_%", escape="\\")))
    if condicion:
        q = q.where(Producto.condicion == condicion)
    if destacados:
        q = q.where(Producto.destacado.is_(True))
    if descuentos:
        q = q.where(Producto.precio_antes > Producto.precio)
    if texto:
        like = f"%{texto.strip()}%"
        filtros = [Producto.nombre.ilike(like), Producto.descripcion.ilike(like),
                   Producto.marca.ilike(like)]
        m = re.fullmatch(r"(?i)rb-?0*(\d+)", texto.strip())
        if m:
            filtros.append(Producto.id == int(m.group(1)))
        q = q.where(or_(*filtros))
    if categoria and por_nivel and orden not in ("precio_asc", "precio_desc"):
        # Primero los productos de la categoría/subcategoría que se está viendo y después
        # los de sus subcategorías (ej. en Dama: primero la ropa de Dama, luego Dama · Accesorios).
        q = q.order_by(_nivel(subcategoria))
    q = q.order_by({"precio_asc": Producto.precio.asc(), "precio_desc": Producto.precio.desc()}
                   .get(orden, Producto.id.desc()))
    if limite:
        q = q.limit(limite)
    return list(db.scalars(q))


def por_slug(db: Session, slug: str) -> Producto | None:
    return db.scalar(select(Producto).options(selectinload(Producto.fotos))
                     .where(Producto.slug == slug))


def todos_admin(db: Session, texto: str = "", estado: str = "", proveedor: int | None = None,
                vendedor: str = "", lote: int | None = None) -> list[Producto]:
    """vendedor: "" todos, "rb" solo los de Rey Basar (sin vendedor), o el id de un vendedor."""
    q = select(Producto).options(selectinload(Producto.fotos), selectinload(Producto.lote)).order_by(Producto.id.desc())
    if proveedor:
        q = q.where(Producto.proveedor_id == proveedor)
    if lote:
        q = q.where(Producto.lote_id == lote)
    if vendedor == "rb":
        q = q.where(Producto.vendedor_id.is_(None))
    elif vendedor.isdigit():
        q = q.where(Producto.vendedor_id == int(vendedor))
    if texto:
        like = f"%{texto}%"
        m = re.fullmatch(r"(?i)rb-?0*(\d+)", texto.strip())
        q = q.where(or_(Producto.nombre.ilike(like), Producto.id == int(m.group(1)) if m else False))
    if estado == "vendidos":
        q = q.where(Producto.vendido.is_(True))
    elif estado == "ocultos":
        q = q.where(Producto.visible.is_(False))
    elif estado == "consigna":
        q = q.where(Producto.origen == "consigna")
    elif estado == "vendedores":
        q = q.where(Producto.vendedor_id.is_not(None))
    elif estado == "revision":
        q = q.where(Producto.en_revision.is_(True))
    elif estado == "disponibles":
        q = q.where(Producto.vendido.is_(False), Producto.apartado.is_(False))
    elif estado == "sin_costo":
        q = q.where(Producto.origen == "propio", Producto.costo.is_(None))
    return list(db.scalars(q))


# ---------------------------------------------------------------- inventario y ventas
from sqlalchemy import func  # noqa: E402

from .db import Pedido, PedidoItem, Venta  # noqa: E402

PEDIDO_ABIERTO = ("nuevo", "confirmado")


def hay_piezas(pedido: Pedido) -> bool:
    """¿Siguen disponibles las piezas de este pedido? Un pedido sin pagar no reserva nada, así que
    otra persona pudo comprarlas mientras; uno pagado y abierto ya tiene las suyas reservadas."""
    propias = pedido.pagado and pedido.estado in PEDIDO_ABIERTO
    return all(i.producto.disponibles + (i.cantidad if propias else 0) >= i.cantidad
               for i in pedido.items if i.producto)


def recalcular(db: Session, p: Producto) -> None:
    """Actualiza vendidas/apartadas y las banderas vendido/apartado a partir de ventas y pedidos."""
    p.vendidas = db.scalar(select(func.coalesce(func.sum(Venta.cantidad), 0))
                           .where(Venta.producto_id == p.id)) or 0
    p.apartadas = db.scalar(select(func.coalesce(func.sum(PedidoItem.cantidad), 0))
                            .join(Pedido, Pedido.id == PedidoItem.pedido_id)
                            .where(PedidoItem.producto_id == p.id, Pedido.estado.in_(PEDIDO_ABIERTO),
                                   # un pedido solo reserva piezas cuando ya está pagado
                                   Pedido.pagado.is_(True))) or 0
    from .db import Apartado  # apartados con abonos (Admin › Apartados): la pieza no se vende a nadie más
    p.apartadas += db.scalar(select(func.coalesce(func.sum(Apartado.cantidad), 0))
                             .where(Apartado.producto_id == p.id, Apartado.estado == "activo")) or 0
    p.vendido = p.vendidas >= (p.piezas or 0)
    p.apartado = not p.vendido and p.disponibles == 0


def registrar_venta(db: Session, p: Producto, cantidad: int, precio_unitario: int, *, canal: str = "tienda",
                    pedido_id: int | None = None, nota: str = "", revendedor_id: int | None = None,
                    comision_reventa: int = 0, cobro_vendedor_id: int | None = None) -> Venta:
    v = Venta(producto_id=p.id, pedido_id=pedido_id, nombre=p.nombre, sku=p.sku, cantidad=cantidad,
              precio_unitario=precio_unitario, costo_unitario=p.costo_real, origen_producto=p.origen,
              canal=canal, nota=nota[:250], revendedor_id=revendedor_id,
              comision_reventa=comision_reventa if revendedor_id else 0, cobro_vendedor_id=cobro_vendedor_id)
    db.add(v)
    db.flush()
    recalcular(db, p)
    return v


def comision_vendedora(p: Producto | None, precio_unitario, costo_unitario) -> int:
    """Comisión por pieza de la vendedora que vendió un producto de Rey Basar, con el precio y costo
    de ESA venta. Usa la reventa configurada en el producto; si no tiene, 90% de la ganancia
    (regla del 12-dic-2026: las vendedoras ganan el 90% de la ganancia)."""
    from .db import dinero
    tipo, monto = "pct", 90
    if p is not None and p.reventa and p.reventa_monto:
        tipo, monto = p.reventa_tipo, p.reventa_monto
    if tipo == "fijo":
        return monto
    if costo_unitario is None:
        return 0
    return dinero(max(0, (precio_unitario or 0) - costo_unitario) * monto / 100)


def asignar_vendedora(db: Session, v: Venta, vendedora_id: int | None, cobro_ella: bool) -> None:
    """Indica qué vendedora hizo una venta y quién cobró (ella o Rey Basar). Sin vendedora = Rey Basar.
    Sus devoluciones se ajustan igual para que la cuenta cuadre."""
    com = comision_vendedora(v.producto, v.precio_unitario, v.costo_unitario) if vendedora_id else 0
    for x in [v, *v.devoluciones]:
        x.revendedor_id = vendedora_id
        x.comision_reventa = com
        x.cobro_vendedor_id = vendedora_id if (vendedora_id and cobro_ella) else None
        x.vendedor_revisado = True
    db.flush()


def registrar_devolucion(db: Session, v: Venta, cantidad: int, monto_por_pieza: int, nota: str = "") -> Venta:
    """Devolución de piezas de una venta: renglón negativo; las piezas regresan al inventario."""
    if v.es_devolucion or cantidad < 1 or cantidad > v.devolvibles:
        raise ValueError(f"Solo puedes devolver hasta {v.devolvibles} pieza(s) de esta venta.")
    d = Venta(producto_id=v.producto_id, pedido_id=v.pedido_id, nombre=v.nombre, sku=v.sku,
              cantidad=-cantidad, precio_unitario=monto_por_pieza, costo_unitario=v.costo_unitario,
              origen_producto=v.origen_producto, canal="devolucion", nota=nota[:250], devolucion_de=v.id,
              # La comisión y quién cobró van igual que en la venta: con cantidad negativa se revierten.
              revendedor_id=v.revendedor_id, comision_reventa=v.comision_reventa or 0,
              cobro_vendedor_id=v.cobro_vendedor_id)
    db.add(d)
    db.flush()
    if v.producto:
        recalcular(db, v.producto)
    return d


def ultimas_ventas(db: Session, limite: int = 15, proveedor: int | None = None,
                   lote: int | None = None) -> list[Venta]:
    q = select(Venta).order_by(Venta.id.desc()).limit(limite)
    if proveedor or lote:
        q = q.join(Producto, Venta.producto_id == Producto.id)
    if proveedor:
        q = q.where(Producto.proveedor_id == proveedor)
    if lote:
        q = q.where(Producto.lote_id == lote)
    return list(db.scalars(q))


def borrar_venta(db: Session, v: Venta) -> None:
    p = v.producto
    db.delete(v)
    db.flush()
    if p:
        recalcular(db, p)


def ventas_de(db: Session, producto_id: int) -> list[Venta]:
    return list(db.scalars(select(Venta).where(Venta.producto_id == producto_id).order_by(Venta.id.desc())))


def resumen_finanzas(db: Session, proveedor: int | None = None, lote: int | None = None) -> dict:
    """
    Inversión total = mercancía (costo × piezas compradas, solo propias) + gastos de operación.
    Recuperado = el costo de las piezas propias ya vendidas.
    Ganancia = lo cobrado por encima del costo en piezas propias.
    Por recuperar = mercancía - recuperado (lo que tienes en piezas sin vender).
    Ganancia neta = ganancia - gastos.
    Balance = ventas de piezas propias - inversión total (negativo = números rojos).
    Con proveedor: solo sus productos, las ventas de esos productos y los gastos ligados a él.
    Con lote: igual, pero solo lo del lote.
    Lotes: los gastos de un lote ya van dentro del costo real de sus productos (mercancía), así que
    solo los gastos que no se repartieron se suman aparte (para no contarlos dos veces).
    """
    from .db import Gasto
    qp, qg, qv = select(Producto), select(func.coalesce(func.sum(Gasto.monto), 0)).where(Gasto.vendedor_id.is_(None)), select(Venta)
    if proveedor:
        qp = qp.where(Producto.proveedor_id == proveedor)
        qg = qg.where(Gasto.proveedor_id == proveedor)
        qv = qv.join(Producto, Venta.producto_id == Producto.id).where(Producto.proveedor_id == proveedor)
    if lote:
        qp = qp.where(Producto.lote_id == lote)
        qg = qg.where(Gasto.lote_id == lote)
        qv = (qv if proveedor else qv.join(Producto, Venta.producto_id == Producto.id)).where(Producto.lote_id == lote)
    productos = db.scalars(qp).all()
    mercancia = sum(p.invertido for p in productos)
    gastos = db.scalar(qg) or 0
    # Parte de los gastos de lotes que ya está dentro de la mercancía (costo real de los productos).
    # (solo la parte que salió de gastos de Rey Basar y quedó en productos propios)
    from .lotes import repartido_de
    repartidos = repartido_de(db, [p for p in productos if p.origen == "propio"], None)
    gastos_sueltos = dinero(gastos - repartidos)
    inversion = dinero(mercancia + gastos_sueltos)
    sin_costo = sum(1 for p in productos if p.origen == "propio" and p.costo is None)
    ventas = db.scalars(qv).all()
    # Las ventas de vendedores externos las cobra el vendedor: no son tu dinero ni tu inversión.
    externas = [v for v in ventas if v.origen_producto == "vendedor"]
    ventas = [v for v in ventas if v.origen_producto != "vendedor"]
    propias = [v for v in ventas if v.origen_producto != "consigna"]
    cobrado_propio = sum(v.total for v in propias)
    recuperado = sum((v.costo_unitario or 0) * v.cantidad for v in propias)
    ganancia = sum(v.ganancia or 0 for v in propias)
    consigna = sum(v.total for v in ventas if v.origen_producto == "consigna")
    devoluciones = [v for v in ventas if v.cantidad < 0]
    # Si un vendedor revendió una pieza de Rey Basar, Rey Basar le paga su comisión.
    comisiones = sum((v.comision_reventa or 0) * v.cantidad for v in ventas if v.revendedor_id)
    return {
        "comisiones_reventa": comisiones,
        "inversion": inversion,
        "mercancia": mercancia,
        "gastos": gastos,
        "gastos_lotes": dinero(repartidos),
        "gastos_sueltos": gastos_sueltos,
        "ganancia_neta": dinero(ganancia - gastos_sueltos - comisiones),
        "ventas": sum(v.total for v in ventas),
        "ventas_consigna": consigna,
        "ventas_vendedores": sum(v.total for v in externas),
        "recuperado": recuperado,
        "ganancia": ganancia,
        "por_recuperar": mercancia - recuperado,
        "balance": cobrado_propio - inversion,
        "piezas_vendidas": sum(v.cantidad for v in ventas),
        "devoluciones": -sum(v.total for v in devoluciones),
        "piezas_devueltas": -sum(v.cantidad for v in devoluciones),
        "piezas_existencia": sum(p.en_existencia for p in productos if p.visible and p.origen != "vendedor"),
        "piezas_total": (pt := sum(p.piezas or 0 for p in productos if p.origen != "vendedor")),
        "pct_vendido": round(100 * sum(v.cantidad for v in ventas) / pt) if pt else 0,
        "sin_costo": sin_costo,
        # cuánto de lo que has puesto (mercancía + gastos) ya regresó en ventas
        "recuperado_pct": round(100 * cobrado_propio / inversion) if inversion else 0,
        **(_por_cobrar(db) if not (proveedor or lote) else {"por_cobrar": 0, "pedidos_por_cobrar": 0}),
    }


def finanzas_por_proveedor(db: Session) -> list[tuple]:
    """(proveedor, finanzas) de cada proveedor con productos o gastos, para la tabla del resumen."""
    from .db import Gasto, Proveedor
    con_algo = set(db.scalars(select(Producto.proveedor_id).where(Producto.proveedor_id.is_not(None)))) | \
        set(db.scalars(select(Gasto.proveedor_id).where(Gasto.proveedor_id.is_not(None))))
    provs = db.scalars(select(Proveedor).where(Proveedor.id.in_(con_algo), Proveedor.vendedor_id.is_(None)).order_by(Proveedor.nombre)).all()
    return [(pv, resumen_finanzas(db, pv.id)) for pv in provs]


def sincronizar(db: Session) -> None:
    """Al arrancar: ventas para pedidos entregados que no las tengan y existencias recalculadas."""
    for ped in db.scalars(select(Pedido).where(Pedido.estado == "entregado")).all():
        if not db.scalar(select(Venta.id).where(Venta.pedido_id == ped.id).limit(1)):
            for it in ped.items:
                if it.producto:
                    registrar_venta(db, it.producto, it.cantidad or 1, it.precio, canal="web", pedido_id=ped.id,
                                    revendedor_id=it.revendedor_id, comision_reventa=it.comision_reventa or 0)
    for p in db.scalars(select(Producto)).all():
        recalcular(db, p)
    db.commit()


def _por_cobrar(db: Session) -> dict:
    """Pedidos confirmados o entregados que todavía no registras como pagados."""
    pend = db.scalars(select(Pedido).where(Pedido.pagado.is_(False),
                                           Pedido.estado.in_(("confirmado", "entregado")))).all()
    return {"por_cobrar": sum(p.total for p in pend), "pedidos_por_cobrar": len(pend)}
