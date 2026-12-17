from datetime import datetime

from sqlalchemy.types import TypeDecorator
from sqlalchemy import (Boolean, DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint,
                        create_engine)
from sqlalchemy.orm import (DeclarativeBase, Mapped, mapped_column, relationship,
                            sessionmaker)

from .config import CATEGORIA_NOMBRE, DATABASE_URL, SUBCATEGORIAS

engine = create_engine(DATABASE_URL, connect_args={"check_same_thread": False}
                       if DATABASE_URL.startswith("sqlite") else {})
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)


def dinero(v):
    """Dinero con centavos: 99.5 se guarda como 99.5; 100.0 como 100 (entero). None/"" = None."""
    if v is None or v == "":
        return None
    if isinstance(v, str):
        v = v.strip().replace("$", "").replace(",", "")
        if not v:
            return None
    n = round(float(v), 2)
    return int(n) if n == int(n) else n


class Dinero(TypeDecorator):
    """Columna de pesos que acepta centavos. En SQLite la columna sigue siendo la misma
    (no hace falta migrar): guarda 99.5 tal cual y los enteros de siempre se leen igual."""
    impl = Integer
    cache_ok = True

    def process_bind_param(self, value, dialect):
        return dinero(value)

    def process_result_value(self, value, dialect):
        return dinero(value)



class Base(DeclarativeBase):
    pass


class Producto(Base):
    __tablename__ = "productos"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    nombre: Mapped[str] = mapped_column(String(160))
    slug: Mapped[str] = mapped_column(String(200), unique=True, index=True)
    descripcion: Mapped[str] = mapped_column(Text, default="")
    categoria: Mapped[str] = mapped_column(String(20), index=True)
    subcategoria: Mapped[str] = mapped_column(String(20), default="", index=True)
    condicion: Mapped[str] = mapped_column(String(10), default="usado", index=True)
    talla: Mapped[str] = mapped_column(String(30), default="")
    marca: Mapped[str] = mapped_column(String(60), default="")
    # Envío (opcional; 0 = usar el paquete típico de su categoría, ver envia.py)
    peso_kg: Mapped[float] = mapped_column(Float, default=0)
    largo_cm: Mapped[float] = mapped_column(Float, default=0)
    ancho_cm: Mapped[float] = mapped_column(Float, default=0)
    alto_cm: Mapped[float] = mapped_column(Float, default=0)
    precio: Mapped[int] = mapped_column(Dinero)
    precio_antes: Mapped[int | None] = mapped_column(Dinero, nullable=True)
    costo: Mapped[int | None] = mapped_column(Dinero, nullable=True)
    origen: Mapped[str] = mapped_column(String(10), default="propio")
    vendedor: Mapped[str] = mapped_column(String(120), default="")  # consignación
    # Marketplace: cuenta del vendedor externo dueño del producto (origen = "vendedor").
    vendedor_id: Mapped[int | None] = mapped_column(ForeignKey("vendedores.id", ondelete="SET NULL"),
                                                    nullable=True, index=True)
    # Proveedor: dónde compró Rey Basar la pieza (solo productos propios; lo ve únicamente el admin).
    proveedor_id: Mapped[int | None] = mapped_column(ForeignKey("proveedores.id", ondelete="SET NULL"),
                                                     nullable=True, index=True)
    # Lote: compra con un proveedor (o del vendedor). Los gastos del lote (viáticos…) se reparten
    # entre sus productos en proporción a lo que costó cada uno: costo_extra es esa parte, por pieza.
    lote_id: Mapped[int | None] = mapped_column(ForeignKey("lotes.id", ondelete="SET NULL"),
                                                nullable=True, index=True)
    costo_extra: Mapped[int] = mapped_column(Dinero, default=0)
    # Quién puso el dinero de la mercancía: "rb" = Rey Basar (hoy, todo). Pensado para que después
    # pueda haber otros inversionistas; por ahora no hay pantalla para cambiarlo.
    invierte: Mapped[str] = mapped_column(String(20), default="rb")
    # Lo que sube un vendedor queda oculto "en revisión" hasta que el admin lo aprueba.
    en_revision: Mapped[bool] = mapped_column(Boolean, default=False)
    # Reventa: el dueño permite que otros vendedores lo vendan y les ofrece una comisión.
    reventa: Mapped[bool] = mapped_column(Boolean, default=False)
    reventa_tipo: Mapped[str] = mapped_column(String(10), default="pct")  # pct | fijo
    reventa_monto: Mapped[int | None] = mapped_column(Dinero, nullable=True)
    creado_por: Mapped[str] = mapped_column(String(60), default="")  # admin / quién lo mandó por WhatsApp
    destacado: Mapped[bool] = mapped_column(Boolean, default=False)
    apartado: Mapped[bool] = mapped_column(Boolean, default=False)  # sin piezas libres: todas en pedidos
    piezas: Mapped[int] = mapped_column(Integer, default=1)    # piezas compradas (inventario total)
    vendidas: Mapped[int] = mapped_column(Integer, default=0)  # cache: suma de ventas
    apartadas: Mapped[int] = mapped_column(Integer, default=0)  # cache: en pedidos nuevos/confirmados
    visible: Mapped[bool] = mapped_column(Boolean, default=True)
    vendido: Mapped[bool] = mapped_column(Boolean, default=False)
    creado: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)

    fotos: Mapped[list["Foto"]] = relationship(
        back_populates="producto", cascade="all, delete-orphan", order_by="Foto.orden")
    cuenta_vendedor: Mapped["Vendedor | None"] = relationship(back_populates="productos")
    proveedor: Mapped["Proveedor | None"] = relationship(back_populates="productos")
    lote: Mapped["Lote | None"] = relationship(back_populates="productos")

    @property
    def costo_real(self) -> int | None:
        """Lo que de verdad costó cada pieza: lo pagado + su parte de los gastos del lote (viáticos…)."""
        return None if self.costo is None else dinero(self.costo + (self.costo_extra or 0))

    @property
    def comision_reventa(self) -> int:
        """Pesos que gana el vendedor que consiga la venta de este producto ajeno."""
        if not self.reventa or not self.reventa_monto:
            return 0
        if self.reventa_tipo == "fijo":
            return self.reventa_monto
        # Porcentaje de la GANANCIA (precio − costo), no del precio: el dueño nunca pierde.
        if self.costo is None:
            return 0
        return dinero(max(0, (self.precio or 0) - self.costo_real) * self.reventa_monto / 100)

    @property
    def ganancia_reventa(self) -> int | None:
        """Ganancia por pieza sobre la que se calcula la comisión en porcentaje (None sin costo)."""
        return None if self.costo is None else dinero(max(0, (self.precio or 0) - self.costo_real))

    @property
    def dueno_id(self) -> int:
        """Id del dueño para la reventa: la cuenta de vendedor, o 0 si es de Rey Basar."""
        return self.vendedor_id or 0

    @property
    def dueno_nombre(self) -> str:
        return self.cuenta_vendedor.nombre if self.cuenta_vendedor else "Rey Basar"

    @property
    def comision_reventa_texto(self) -> str:
        if not self.reventa or not self.reventa_monto:
            return ""
        return f"${self.reventa_monto:,} fijo" if self.reventa_tipo == "fijo" else f"{self.reventa_monto}% de la ganancia"

    @property
    def es_de_vendedor(self) -> bool:
        return self.vendedor_id is not None

    @property
    def vendedor_suspendido(self) -> bool:
        """Producto de un vendedor suspendido: no se muestra ni se puede pedir en la tienda."""
        return self.cuenta_vendedor is not None and not self.cuenta_vendedor.activo

    @property
    def sku(self) -> str:
        return f"RB-{self.id:04d}"

    @property
    def categoria_nombre(self) -> str:
        return CATEGORIA_NOMBRE.get(self.categoria, self.categoria)

    @property
    def subcategoria_nombre(self) -> str:
        return dict(SUBCATEGORIAS.get(self.categoria, [])).get(self.subcategoria, "")

    @property
    def foto(self) -> str | None:
        return self.fotos[0].url if self.fotos else None

    @property
    def disponibles(self) -> int:
        return max((self.piezas or 0) - (self.vendidas or 0) - (self.apartadas or 0), 0)

    @property
    def en_existencia(self) -> int:
        """Piezas que aún no se venden (incluye apartadas)."""
        return max((self.piezas or 0) - (self.vendidas or 0), 0)

    @property
    def margen(self) -> int | None:
        return None if self.costo is None else dinero(self.precio - self.costo_real)

    @property
    def margen_pct(self) -> int | None:
        if self.costo is None or not self.costo_real:
            return None
        return round(100 * (self.precio - self.costo_real) / self.costo_real)

    @property
    def invertido(self) -> int:
        """Lo que pagaste por todas las piezas, con su parte de gastos del lote (consignación y
        vendedores externos = 0)."""
        if self.origen in ("consigna", "vendedor") or self.costo is None:
            return 0
        return dinero(self.costo_real * (self.piezas or 0))

    @property
    def gastos_lote_repartidos(self) -> int:
        """Parte de los gastos del lote que ya va dentro del costo de este producto (todas sus piezas)."""
        return 0 if self.costo is None else dinero((self.costo_extra or 0) * (self.piezas or 0))

    @property
    def inversion_vendedor(self) -> int:
        """Lo que el vendedor externo dice que pagó por todas sus piezas (su inversión, no la tuya)."""
        return dinero((self.costo_real or 0) * (self.piezas or 0))

    @property
    def descuento_pct(self) -> int:
        if self.precio_antes and self.precio_antes > self.precio:
            return round(100 * (self.precio_antes - self.precio) / self.precio_antes)
        return 0


class Proveedor(Base):
    """Admin → Catálogo → Proveedores: dónde compra Rey Basar su mercancía (tianguis, mayorista,
    tienda, persona…). Cada producto propio puede decir de qué proveedor salió."""
    __tablename__ = "proveedores"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    nombre: Mapped[str] = mapped_column(String(120))
    contacto: Mapped[str] = mapped_column(String(120), default="")   # persona con quien tratas
    telefono: Mapped[str] = mapped_column(String(20), default="")
    direccion: Mapped[str] = mapped_column(String(250), default="")  # dirección, tianguis, página web…
    notas: Mapped[str] = mapped_column(Text, default="")
    activo: Mapped[bool] = mapped_column(Boolean, default=True)      # inactivo = ya no sale en el select
    creado: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
    # Vacío = proveedor de Rey Basar (solo el admin). Con vendedor: proveedor propio de ese vendedor
    # (solo él lo ve, y el admin al revisar sus cuentas).
    vendedor_id: Mapped[int | None] = mapped_column(ForeignKey("vendedores.id", ondelete="CASCADE"),
                                                    nullable=True, index=True)

    productos: Mapped[list["Producto"]] = relationship(back_populates="proveedor")
    cuenta_vendedor: Mapped["Vendedor | None"] = relationship()

    @property
    def dueno_nombre(self) -> str:
        return self.cuenta_vendedor.nombre if self.cuenta_vendedor else "Rey Basar"


class Lote(Base):
    """Catálogo → Lotes: una compra con un proveedor (p. ej. "CDMX 12-dic"). Sus productos y sus gastos
    (viáticos, gasolina…) se ligan aquí; los gastos se reparten entre los productos en proporción a lo
    que costó cada uno. vendedor_id vacío = lote de Rey Basar; con vendedor, es de ese vendedor."""
    __tablename__ = "lotes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    nombre: Mapped[str] = mapped_column(String(120))
    fecha: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
    proveedor_id: Mapped[int | None] = mapped_column(ForeignKey("proveedores.id", ondelete="SET NULL"),
                                                     nullable=True, index=True)
    vendedor_id: Mapped[int | None] = mapped_column(ForeignKey("vendedores.id", ondelete="CASCADE"),
                                                    nullable=True, index=True)
    notas: Mapped[str] = mapped_column(Text, default="")
    creado: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)

    proveedor: Mapped["Proveedor | None"] = relationship()
    productos: Mapped[list["Producto"]] = relationship(back_populates="lote")
    cuenta_vendedor: Mapped["Vendedor | None"] = relationship()

    @property
    def dueno_nombre(self) -> str:
        return self.cuenta_vendedor.nombre if self.cuenta_vendedor else "Rey Basar"

    @property
    def titulo(self) -> str:
        prov = f" · {self.proveedor.nombre}" if self.proveedor else ""
        return f"{self.nombre}{prov} ({self.fecha.strftime('%d/%m/%Y')})"


def proveedores_de_dueno(db, vendedor_id: int | None = None) -> list:
    """Proveedores de Rey Basar (vendedor_id vacío) o de un vendedor: activos primero."""
    from sqlalchemy import select
    q = select(Proveedor).where(Proveedor.vendedor_id.is_(None) if vendedor_id is None
                                else Proveedor.vendedor_id == vendedor_id)
    return list(db.scalars(q.order_by(Proveedor.activo.desc(), Proveedor.nombre)))


def proveedor_valido(db, proveedor_id, vendedor_id: int | None = None):
    """El proveedor si existe y es del mismo dueño; si no, None."""
    try:
        pid = int(str(proveedor_id or "").strip())
    except ValueError:
        return None
    pv = db.get(Proveedor, pid)
    return pv if pv and pv.vendedor_id == vendedor_id else None


class EntregaVendedor(Base):
    """Dinero que una vendedora le entregó a Rey Basar por las ventas de mercancía de Rey Basar."""
    __tablename__ = "entregas_vendedor"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    vendedor_id: Mapped[int] = mapped_column(ForeignKey("vendedores.id", ondelete="CASCADE"), index=True)
    fecha: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
    monto: Mapped[int] = mapped_column(Dinero)
    nota: Mapped[str] = mapped_column(String(250), default="")
    creado: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)


class Foto(Base):
    __tablename__ = "fotos"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    producto_id: Mapped[int] = mapped_column(ForeignKey("productos.id", ondelete="CASCADE"))
    archivo: Mapped[str] = mapped_column(String(255))
    orden: Mapped[int] = mapped_column(Integer, default=0)

    producto: Mapped[Producto] = relationship(back_populates="fotos")

    @property
    def url(self) -> str:
        if self.archivo.startswith(("/", "http")):
            return self.archivo
        return f"/media/{self.archivo}"


class Venta(Base):
    """Una venta (en web al entregar un pedido, o en persona). Guarda el costo de ese momento."""
    __tablename__ = "ventas"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    producto_id: Mapped[int | None] = mapped_column(ForeignKey("productos.id", ondelete="SET NULL"),
                                                    nullable=True, index=True)
    pedido_id: Mapped[int | None] = mapped_column(ForeignKey("pedidos.id", ondelete="SET NULL"),
                                                  nullable=True, index=True)
    nombre: Mapped[str] = mapped_column(String(160))
    sku: Mapped[str] = mapped_column(String(20))
    cantidad: Mapped[int] = mapped_column(Integer, default=1)
    precio_unitario: Mapped[int] = mapped_column(Dinero)
    costo_unitario: Mapped[int | None] = mapped_column(Dinero, nullable=True)
    origen_producto: Mapped[str] = mapped_column(String(10), default="propio")  # propio | consigna | vendedor
    # Reventa: vendedor que consiguió la venta de un producto ajeno y su comisión por pieza.
    revendedor_id: Mapped[int | None] = mapped_column(ForeignKey("vendedores.id", ondelete="SET NULL"),
                                                      nullable=True, index=True)
    comision_reventa: Mapped[int] = mapped_column(Dinero, default=0)
    # Quién cobró el dinero: vacío = Rey Basar; con vendedora, ella lo tiene y se lo debe a Rey Basar
    # (menos su comisión). Ver cuentas_vendedoras.py.
    cobro_vendedor_id: Mapped[int | None] = mapped_column(ForeignKey("vendedores.id", ondelete="SET NULL"),
                                                          nullable=True, index=True)
    # Dic 2026: True cuando el admin ya eligió quién la vendió (aunque sea Rey Basar). Las ventas por
    # fuera viejas sin vendedora quedan en False y salen en rojo en Órdenes hasta que se revisen.
    vendedor_revisado: Mapped[bool] = mapped_column(Boolean, default=False)
    canal: Mapped[str] = mapped_column(String(10), default="tienda")  # web | tienda
    nota: Mapped[str] = mapped_column(String(250), default="")
    fecha: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
    # Devolución: renglón con cantidad NEGATIVA que apunta a la venta original
    devolucion_de: Mapped[int | None] = mapped_column(ForeignKey("ventas.id", ondelete="CASCADE"),
                                                      nullable=True, index=True)

    producto: Mapped["Producto | None"] = relationship()
    devoluciones: Mapped[list["Venta"]] = relationship(cascade="all, delete-orphan", single_parent=True)
    revendedor: Mapped["Vendedor | None"] = relationship(foreign_keys=[revendedor_id])
    cobrador: Mapped["Vendedor | None"] = relationship(foreign_keys=[cobro_vendedor_id])

    @property
    def es_devolucion(self) -> bool:
        return self.cantidad < 0

    @property
    def devueltas(self) -> int:
        return -sum(d.cantidad for d in self.devoluciones)

    @property
    def devolvibles(self) -> int:
        return 0 if self.es_devolucion else self.cantidad - self.devueltas

    @property
    def total(self) -> int:
        return dinero(self.precio_unitario * self.cantidad)

    @property
    def ganancia(self) -> int | None:
        if self.costo_unitario is None or self.origen_producto in ("consigna", "vendedor"):
            return None
        return dinero((self.precio_unitario - self.costo_unitario) * self.cantidad)


MODALIDADES = [("consigna", "Consignación"), ("compra", "Compra directa")]


class Contrato(Base):
    """Contrato con quien nos vende o deja a consignación sus piezas."""
    __tablename__ = "contratos"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    modalidad: Mapped[str] = mapped_column(String(10), default="consigna")
    nombre: Mapped[str] = mapped_column(String(150))
    telefono: Mapped[str] = mapped_column(String(20), default="")
    domicilio: Mapped[str] = mapped_column(String(250), default="")
    ine_clave: Mapped[str] = mapped_column(String(30), default="")      # clave de elector / folio
    ine_archivo: Mapped[str] = mapped_column(String(120), default="")   # en PRIVADO_DIR, nunca público
    dias_exhibicion: Mapped[int] = mapped_column(Integer, default=60)
    dias_pago: Mapped[int] = mapped_column(Integer, default=7)
    # Consignación: cuotas acordadas en cada contrato (vacías = se llenan a mano en el impreso)
    cuota_retiro: Mapped[int | None] = mapped_column(Integer, nullable=True)       # por pieza, retiro anticipado
    almacenaje_semana: Mapped[int | None] = mapped_column(Integer, nullable=True)  # por pieza por semana
    dias_gracia: Mapped[int] = mapped_column(Integer, default=15)                  # tras el aviso, antes de cobrar almacenaje
    notas: Mapped[str] = mapped_column(Text, default="")
    firmado: Mapped[bool] = mapped_column(Boolean, default=False)
    fecha_firma: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # Prueba de firma (todo en PRIVADO_DIR): firmas dibujadas en pantalla o foto del contrato firmado en papel
    firmado_metodo: Mapped[str] = mapped_column(String(10), default="")     # pantalla | papel
    firma_vendedor: Mapped[str] = mapped_column(String(120), default="")
    firma_tienda: Mapped[str] = mapped_column(String(120), default="")
    archivo_firmado: Mapped[str] = mapped_column(String(120), default="")
    pdf_final: Mapped[str] = mapped_column(String(120), default="")
    creado: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)

    piezas: Mapped[list["ContratoPieza"]] = relationship(back_populates="contrato", cascade="all, delete-orphan",
                                                          order_by="ContratoPieza.id")

    @property
    def folio(self) -> str:
        return f"C-{self.id:04d}"

    @property
    def modalidad_nombre(self) -> str:
        return dict(MODALIDADES).get(self.modalidad, self.modalidad)

    @property
    def total_venta(self) -> int:
        return sum(p.precio_venta or 0 for p in self.piezas)

    @property
    def total_vendedor(self) -> int:
        return sum(p.pago_vendedor or 0 for p in self.piezas)

    def requiere_ine(self, desde: int) -> bool:
        return any((p.precio_venta or 0) >= desde for p in self.piezas)


class ContratoPieza(Base):
    __tablename__ = "contrato_piezas"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    contrato_id: Mapped[int] = mapped_column(ForeignKey("contratos.id", ondelete="CASCADE"))
    descripcion: Mapped[str] = mapped_column(String(200))
    estado: Mapped[str] = mapped_column(String(60), default="")          # buenas condiciones, detalle…
    precio_venta: Mapped[int | None] = mapped_column(Integer, nullable=True)   # precio al que lo vendemos
    pago_vendedor: Mapped[int | None] = mapped_column(Integer, nullable=True)  # lo que recibe el vendedor
    producto_id: Mapped[int | None] = mapped_column(ForeignKey("productos.id", ondelete="SET NULL"), nullable=True)

    contrato: Mapped[Contrato] = relationship(back_populates="piezas")
    producto: Mapped["Producto | None"] = relationship()


CATEGORIAS_GASTO = [
    ("servidor", "Servidor y dominio"),
    ("software", "Software y licencias"),
    ("transporte", "Transporte"),
    ("viaticos", "Viáticos"),
    ("publicidad", "Publicidad"),
    ("empaque", "Empaque y envíos"),
    ("fotos", "Fotos y producción"),
    ("otros", "Otros"),
]


CATEGORIAS_GASTO_VENDEDOR = [
    ("comision", "Comisión a Rey Basar"),
    ("transporte", "Transporte y entregas"),
    ("viaticos", "Viáticos"),
    ("empaque", "Empaque"),
    ("publicidad", "Publicidad"),
    ("fotos", "Fotos y producción"),
    ("otros", "Otros"),
]


class Gasto(Base):
    """Gasto de operación (no mercancía): servidor, licencias, pasajes… Cuenta como inversión."""
    __tablename__ = "gastos"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    concepto: Mapped[str] = mapped_column(String(160))
    categoria: Mapped[str] = mapped_column(String(20), default="otros", index=True)
    monto: Mapped[int] = mapped_column(Dinero)
    fecha: Mapped[datetime] = mapped_column(DateTime, default=datetime.now, index=True)
    nota: Mapped[str] = mapped_column(String(250), default="")
    creado: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
    # Marketplace: gasto de un vendedor externo (solo él lo ve; no cuenta en las cuentas de Rey Basar).
    vendedor_id: Mapped[int | None] = mapped_column(ForeignKey("vendedores.id", ondelete="CASCADE"),
                                                    nullable=True, index=True)
    # Gasto ligado a un proveedor (p. ej. viáticos para ir a surtir con él). Solo gastos de Rey Basar.
    proveedor_id: Mapped[int | None] = mapped_column(ForeignKey("proveedores.id", ondelete="SET NULL"),
                                                     nullable=True, index=True)

    # Gasto de un lote (viáticos para ir a surtir…): se reparte entre los productos del lote.
    lote_id: Mapped[int | None] = mapped_column(ForeignKey("lotes.id", ondelete="SET NULL"),
                                                nullable=True, index=True)

    proveedor: Mapped["Proveedor | None"] = relationship()
    lote: Mapped["Lote | None"] = relationship()
    cuenta_vendedor: Mapped["Vendedor | None"] = relationship()

    @property
    def categoria_nombre(self) -> str:
        return {**dict(CATEGORIAS_GASTO), **dict(CATEGORIAS_GASTO_VENDEDOR)}.get(self.categoria, self.categoria)


SIN_CORREO = "@sin-correo.local"  # correo interno de clientes dados de alta sin correo


class Usuario(Base):
    __tablename__ = "usuarios"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    nombre: Mapped[str] = mapped_column(String(120))
    email: Mapped[str] = mapped_column(String(160), unique=True, index=True)
    telefono: Mapped[str] = mapped_column(String(20), default="")
    password: Mapped[str] = mapped_column(String(200))
    rol: Mapped[str] = mapped_column(String(10), default="cliente")  # cliente | admin | vendedor
    municipio: Mapped[str] = mapped_column(String(60), default="")
    direccion: Mapped[str] = mapped_column(String(250), default="")
    referencias: Mapped[str] = mapped_column(String(250), default="")
    colonia: Mapped[str] = mapped_column(String(120), default="")
    cp: Mapped[str] = mapped_column(String(5), default="")
    entidad: Mapped[str] = mapped_column(String(40), default="")  # estado de la República
    activo: Mapped[bool] = mapped_column(Boolean, default=True)
    creado: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
    # Admin › Usuarios › Clientes: cliente con cuenta que pertenece a la caja de ahorro (es socio).
    caja_ahorro: Mapped[bool] = mapped_column(Boolean, default=False)

    @property
    def es_admin(self) -> bool:
        return self.rol == "admin"

    @property
    def es_vendedor(self) -> bool:
        return self.rol == "vendedor"

    @property
    def primer_nombre(self) -> str:
        return (self.nombre or "").split(" ")[0]

    @property
    def sin_correo(self) -> bool:
        """Cliente que el admin dio de alta sin correo (p. ej. para un apartado)."""
        return (self.email or "").endswith(SIN_CORREO)

    @property
    def correo(self) -> str:
        return "" if self.sin_correo else self.email


COMISIONES = [("venta", "Porcentaje por venta"), ("mensual", "Cuota mensual")]


class Vendedor(Base):
    """Marketplace: vendedor externo. Entra con su cuenta (rol "vendedor") y solo ve sus productos.
    Él entrega y cobra al cliente (contra entrega); Rey Basar le cobra su comisión después."""
    __tablename__ = "vendedores"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    usuario_id: Mapped[int] = mapped_column(ForeignKey("usuarios.id", ondelete="CASCADE"), unique=True)
    nombre: Mapped[str] = mapped_column(String(120))                 # nombre o nombre de su tienda
    telefono: Mapped[str] = mapped_column(String(20), default="")    # WhatsApp
    comision_tipo: Mapped[str] = mapped_column(String(10), default="venta")  # venta | mensual
    comision_pct: Mapped[int | None] = mapped_column(Integer, nullable=True)  # % por venta
    cuota_mensual: Mapped[int | None] = mapped_column(Integer, nullable=True)  # $ al mes
    notas: Mapped[str] = mapped_column(Text, default="")             # privadas, solo admin
    slug: Mapped[str] = mapped_column(String(80), default="", index=True)  # /tienda/<slug>
    activo: Mapped[bool] = mapped_column(Boolean, default=True)
    creado: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
    # Tienda con marca propia (ver app/marca.py): su dominio muestra su marca y su catálogo.
    dominio: Mapped[str] = mapped_column(String(120), default="")
    marca_nombre: Mapped[str] = mapped_column(String(80), default="")
    marca_logo: Mapped[str] = mapped_column(String(200), default="")
    marca_color: Mapped[str] = mapped_column(String(7), default="")
    marca_whatsapp: Mapped[str] = mapped_column(String(20), default="")
    marca_tema: Mapped[str] = mapped_column(String(20), default="")  # "" = diseño Rey Basar; "femenino"
    marca_ga: Mapped[str] = mapped_column(String(20), default="")    # Google Analytics 4 de su tienda (G-...)
    marca_gtm: Mapped[str] = mapped_column(String(20), default="")   # Google Tag Manager de su tienda (GTM-...)
    # Cuando la mercancía la puso Rey Basar: % de la GANANCIA (precio − costo real) que se queda la
    # vendedora en cada venta; el resto de la ganancia y el costo se los entrega a Rey Basar.
    pct_ganancia: Mapped[int] = mapped_column(Integer, default=90)

    usuario: Mapped["Usuario"] = relationship()
    productos: Mapped[list["Producto"]] = relationship(back_populates="cuenta_vendedor")

    @property
    def comision_texto(self) -> str:
        if self.comision_tipo == "mensual":
            return f"${self.cuota_mensual or 0:,} al mes"
        return f"{self.comision_pct or 0}% por venta"


class CatalogoVendedor(Base):
    """Reventa: producto de otro vendedor que este vendedor incluyó en su catálogo."""
    __tablename__ = "catalogo_vendedor"
    __table_args__ = (UniqueConstraint("vendedor_id", "producto_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    vendedor_id: Mapped[int] = mapped_column(ForeignKey("vendedores.id", ondelete="CASCADE"), index=True)
    producto_id: Mapped[int] = mapped_column(ForeignKey("productos.id", ondelete="CASCADE"), index=True)
    creado: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)

    producto: Mapped["Producto"] = relationship()


class LoteVendedor(Base):
    """Reventa por lote: el admin decide qué vendedoras pueden ver y vender los productos de un lote
    de Rey Basar (sin tener que incluirlos uno por uno)."""
    __tablename__ = "lote_vendedor"
    __table_args__ = (UniqueConstraint("lote_id", "vendedor_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    lote_id: Mapped[int] = mapped_column(ForeignKey("lotes.id", ondelete="CASCADE"), index=True)
    vendedor_id: Mapped[int] = mapped_column(ForeignKey("vendedores.id", ondelete="CASCADE"), index=True)
    creado: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)


def revende_ids(vid: int):
    """SELECT de ids de productos que revende el vendedor: los que incluyó uno por uno
    + los de los lotes que el admin le asignó."""
    from sqlalchemy import select, union
    lotes = select(LoteVendedor.lote_id).where(LoteVendedor.vendedor_id == vid)
    return union(select(CatalogoVendedor.producto_id).where(CatalogoVendedor.vendedor_id == vid),
                 select(Producto.id).where(Producto.lote_id.in_(lotes)))


METODOS_PAGO = [("efectivo", "Efectivo"), ("transferencia", "Transferencia"), ("deposito", "Depósito"),
                ("otro", "Otro")]

# Formas de pago que elige el cliente en el checkout (el pago real lo registra el admin o el vendedor).
FORMAS_PAGO = [("contra_entrega", "Pago contra entrega"), ("transferencia", "Transferencia bancaria")]
# Estados de la República para la dirección de envío
ENTIDADES = ["Aguascalientes", "Baja California", "Baja California Sur", "Campeche", "Chiapas", "Chihuahua",
             "Ciudad de México", "Coahuila", "Colima", "Durango", "Estado de México", "Guanajuato", "Guerrero",
             "Hidalgo", "Jalisco", "Michoacán", "Morelos", "Nayarit", "Nuevo León", "Oaxaca", "Puebla", "Querétaro",
             "Quintana Roo", "San Luis Potosí", "Sinaloa", "Sonora", "Tabasco", "Tamaulipas", "Tlaxcala", "Veracruz",
             "Yucatán", "Zacatecas"]

ESTADOS_PEDIDO = [("nuevo", "Nuevo"), ("confirmado", "Confirmado"), ("entregado", "Entregado"),
                  ("cancelado", "Cancelado")]


class Pedido(Base):
    __tablename__ = "pedidos"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    usuario_id: Mapped[int | None] = mapped_column(ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True)
    estado: Mapped[str] = mapped_column(String(12), default="nuevo", index=True)
    nombre: Mapped[str] = mapped_column(String(120))
    telefono: Mapped[str] = mapped_column(String(20))
    municipio: Mapped[str] = mapped_column(String(60))
    direccion: Mapped[str] = mapped_column(String(250))
    referencias: Mapped[str] = mapped_column(String(250), default="")
    notas: Mapped[str] = mapped_column(Text, default="")
    # Checkout por pasos (dic 2026): dirección completa, envío y forma de pago elegidos por el cliente
    email: Mapped[str] = mapped_column(String(160), default="")
    colonia: Mapped[str] = mapped_column(String(120), default="")
    cp: Mapped[str] = mapped_column(String(5), default="")
    entidad: Mapped[str] = mapped_column(String(40), default="")
    envio_tipo: Mapped[str] = mapped_column(String(12), default="")  # local | nacional ("" = pedidos viejos)
    forma_pago: Mapped[str] = mapped_column(String(20), default="")  # contra_entrega | transferencia
    # Paquetería cotizada con Envia.com (envío nacional)
    envio_carrier: Mapped[str] = mapped_column(String(30), default="")
    envio_servicio: Mapped[str] = mapped_column(String(60), default="")
    envio_detalle: Mapped[str] = mapped_column(String(160), default="")
    subtotal: Mapped[int] = mapped_column(Dinero, default=0)
    envio: Mapped[int] = mapped_column(Dinero, default=0)
    total: Mapped[int] = mapped_column(Dinero, default=0)
    creado: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
    # Tienda con marca propia donde se hizo el pedido (None = reybasar.mx)
    tienda_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Pago (lo registra el admin a mano)
    pagado: Mapped[bool] = mapped_column(Boolean, default=False)
    metodo_pago: Mapped[str] = mapped_column(String(20), default="")
    monto_pagado: Mapped[int] = mapped_column(Dinero, default=0)
    fecha_pago: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    nota_pago: Mapped[str] = mapped_column(String(250), default="")
    # De dónde llegó el cliente (app/origen.py): canal facebook|instagram|tiktok|google|whatsapp|directo...
    # ("" = pedido anterior a dic 2026, sin dato); medio organico|pagado; fuente y campaña según utm o referer
    origen_canal: Mapped[str] = mapped_column(String(20), default="", index=True)
    origen_fuente: Mapped[str] = mapped_column(String(80), default="")
    origen_medio: Mapped[str] = mapped_column(String(20), default="")
    origen_campana: Mapped[str] = mapped_column(String(80), default="")

    usuario: Mapped[Usuario | None] = relationship()
    items: Mapped[list["PedidoItem"]] = relationship(back_populates="pedido", cascade="all, delete-orphan")

    @property
    def folio(self) -> str:
        return f"P-{self.id:05d}"

    @property
    def estado_nombre(self) -> str:
        return dict(ESTADOS_PEDIDO).get(self.estado, self.estado)

    @property
    def metodo_nombre(self) -> str:
        return dict(METODOS_PAGO).get(self.metodo_pago, self.metodo_pago)

    @property
    def origen_nombre(self) -> str:
        from .origen import CANALES
        nombre = CANALES.get(self.origen_canal or "sin_dato", self.origen_canal)
        return nombre + (" (anuncio)" if self.origen_medio == "pagado" else "")

    @property
    def forma_pago_nombre(self) -> str:
        return dict(FORMAS_PAGO).get(self.forma_pago, "")

    @property
    def envio_nombre(self) -> str:
        from .config import ENTREGA_CIUDAD
        if self.envio_tipo == "nacional" and self.envio_detalle:
            return self.envio_detalle
        return {"local": f"Entrega local en {ENTREGA_CIUDAD}", "nacional": "Envío nacional"}.get(self.envio_tipo, "")

    @property
    def direccion_completa(self) -> str:
        """Calle y número, colonia, CP, municipio y estado (pedidos viejos: solo el punto preferido)."""
        partes = [self.direccion, self.colonia and f"Col. {self.colonia}",
                  self.cp and f"C.P. {self.cp}", self.municipio, self.entidad]
        return ", ".join(x for x in partes if x)

    @property
    def por_cobrar(self) -> bool:
        return not self.pagado and self.estado in ("confirmado", "entregado")


class PedidoItem(Base):
    __tablename__ = "pedido_items"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    pedido_id: Mapped[int] = mapped_column(ForeignKey("pedidos.id", ondelete="CASCADE"))
    producto_id: Mapped[int | None] = mapped_column(ForeignKey("productos.id", ondelete="SET NULL"), nullable=True)
    nombre: Mapped[str] = mapped_column(String(160))
    sku: Mapped[str] = mapped_column(String(20))
    precio: Mapped[int] = mapped_column(Dinero)
    foto: Mapped[str] = mapped_column(String(300), default="")
    talla: Mapped[str] = mapped_column(String(30), default="")
    cantidad: Mapped[int] = mapped_column(Integer, default=1)
    revendedor_id: Mapped[int | None] = mapped_column(ForeignKey("vendedores.id", ondelete="SET NULL"), nullable=True)
    comision_reventa: Mapped[int] = mapped_column(Dinero, default=0)  # por pieza

    @property
    def total(self) -> int:
        return dinero(self.precio * (self.cantidad or 1))

    pedido: Mapped[Pedido] = relationship(back_populates="items")
    producto: Mapped[Producto | None] = relationship()


def init_db() -> None:
    Base.metadata.create_all(engine)
    _agregar_columnas_faltantes()
    _mover_ropa_a_subcategorias()


def _mover_ropa_a_subcategorias() -> None:
    """Nov 2026: Dama, Caballero, Niñas y Niños pasan a ser subcategorías de Ropa (idempotente)."""
    from sqlalchemy import text
    with engine.begin() as con:
        con.execute(text("UPDATE productos SET subcategoria = categoria, categoria = 'ropa' "
                         "WHERE categoria IN ('dama', 'caballero', 'ninas', 'ninos')"))
        # Deportes ya no tiene subcategorías: solo equipo y ejercicio.
        con.execute(text("UPDATE productos SET subcategoria = '' WHERE categoria = 'deportes' AND subcategoria != ''"))


def _agregar_columnas_faltantes() -> None:
    """Mini-migración: agrega columnas nuevas a tablas existentes (solo ADD COLUMN)."""
    from sqlalchemy import inspect, text
    insp = inspect(engine)
    with engine.begin() as con:
        for tabla in Base.metadata.sorted_tables:
            if not insp.has_table(tabla.name):
                continue
            existentes = {c["name"] for c in insp.get_columns(tabla.name)}
            for col in tabla.columns:
                if col.name in existentes:
                    continue
                tipo = col.type.compile(engine.dialect)
                default = col.default.arg if col.default is not None and not callable(col.default.arg) else None
                sql_default = ""
                if isinstance(default, bool):
                    sql_default = f" DEFAULT {int(default)}" if engine.dialect.name == "sqlite" else f" DEFAULT {str(default).lower()}"
                elif isinstance(default, (int, str)):
                    sql_default = f" DEFAULT {default!r}" if isinstance(default, str) else f" DEFAULT {default}"
                con.execute(text(f'ALTER TABLE {tabla.name} ADD COLUMN {col.name} {tipo}{sql_default}'))


ESTADOS_PUBLICACION = [("borrador", "Por aprobar"), ("programada", "Programadas"),
                       ("publicada", "Publicadas"), ("descartada", "Descartadas")]


class Publicacion(Base):
    """Admin → Marketing: una publicación de Facebook. La IA o la campaña la dejan en borrador
    y solo se publica cuando un admin la aprueba viendo la imagen final, el texto y los hashtags."""
    __tablename__ = "publicaciones"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tipo: Mapped[str] = mapped_column(String(20), default="producto")   # producto | campana
    titulo: Mapped[str] = mapped_column(String(120), default="")        # solo para el admin
    texto: Mapped[str] = mapped_column(Text, default="")
    hashtags: Mapped[str] = mapped_column(String(400), default="")
    imagen: Mapped[str] = mapped_column(String(160), default="")        # en MEDIA_DIR/marketing
    # Para rehacer la imagen de una campaña sin volver a escribirla
    encabezado: Mapped[str] = mapped_column(String(160), default="")
    subtitulo: Mapped[str] = mapped_column(String(200), default="")
    productos: Mapped[str] = mapped_column(String(200), default="")     # ids "3,8,12"
    # Conceptos con escena de IA: lo necesario para recomponer la imagen sin pagar otra escena
    destacado: Mapped[str] = mapped_column(String(160), default="")     # parte del encabezado en dorado
    llamada: Mapped[str] = mapped_column(String(80), default="")        # etiqueta dorada del pie
    texto_arriba: Mapped[bool] = mapped_column(Boolean, default=True)
    escena: Mapped[str] = mapped_column(Text, default="")               # descripcion de la escena (para la IA)
    escena_archivo: Mapped[str] = mapped_column(String(160), default="")  # escena sin texto, en marketing/
    indicacion: Mapped[str] = mapped_column(Text, default="")           # ultima indicacion del admin a la IA
    trabajando: Mapped[bool] = mapped_column(Boolean, default=False)    # la IA la esta rehaciendo
    error_ia: Mapped[str] = mapped_column(String(300), default="")
    estado: Mapped[str] = mapped_column(String(12), default="borrador", index=True)
    orden: Mapped[int] = mapped_column(Integer, default=0)
    # Fecha que propone el sistema (o que el admin arrastra en el calendario) mientras está por
    # aprobar. Al aprobar con "Programar" se vuelve programada_para.
    propuesta_para: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    programada_para: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    publicada_en: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    fb_post_id: Mapped[str] = mapped_column(String(80), default="")
    # Instagram (dic 2026): su propio texto (sin enlaces, que ahí no se pueden abrir) y más hashtags
    texto_ig: Mapped[str] = mapped_column(Text, default="")
    hashtags_ig: Mapped[str] = mapped_column(String(600), default="")
    redes: Mapped[str] = mapped_column(String(10), default="fb,ig")      # dónde se publica
    ig_post_id: Mapped[str] = mapped_column(String(80), default="")
    ig_permalink: Mapped[str] = mapped_column(String(300), default="")
    # Marketing que decide con números (dic 2026)
    publico: Mapped[str] = mapped_column(String(14), default="compradores")  # compradores | venden | emprendedores
    objetivo: Mapped[str] = mapped_column(String(12), default="vender")      # vender | contacto | audiencia
    fundamento: Mapped[str] = mapped_column(Text, default="")              # por qué esta publicación, con números
    datos_usados: Mapped[str] = mapped_column(String(40), default="")      # foto de métricas que vio la IA
    rendimiento: Mapped[str] = mapped_column(Text, default="")             # resultados en FB/IG (JSON, cada 6 h)
    error: Mapped[str] = mapped_column(String(400), default="")
    aprobada_por: Mapped[str] = mapped_column(String(60), default="")
    creado: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)

    @property
    def imagen_url(self) -> str:
        return f"/media/marketing/{self.imagen}" if self.imagen else ""

    @property
    def resultados(self) -> dict:
        import json
        try:
            return json.loads(self.rendimiento or "{}")
        except ValueError:
            return {}

    @property
    def en_fb(self) -> bool:
        return "fb" in (self.redes or "")

    @property
    def en_ig(self) -> bool:
        return "ig" in (self.redes or "")

    @property
    def texto_instagram(self) -> str:
        """El de Instagram; si la IA no lo escribió (campaña, plantilla), el de Facebook sin los renglones con enlace."""
        import re
        if (self.texto_ig or "").strip():
            return self.texto_ig.strip()
        enlace = re.compile(r"https?://|(www\.)?reybasar\.mx", re.I)
        t = "\n".join(r for r in self.texto.splitlines() if not enlace.search(r)).strip()
        t = re.sub(r"\n{3,}", "\n\n", t)
        return (t + "\n\nLink en la bio 👆").strip()

    @property
    def hashtags_instagram(self) -> str:
        return (self.hashtags_ig or "").strip() or (self.hashtags.strip() + " #BazarEnLinea #RopaSeminueva #ModaCircular "
                                                    "#Morelos #CompraVenta").strip()

    @property
    def caption_ig(self) -> str:
        """Lo que se manda a Instagram: texto y hashtags (máximo 2,200 caracteres)."""
        tags = self.hashtags_instagram
        return (self.texto_instagram + ("\n\n" + tags if tags else "")).strip()[:2200]

    @property
    def pendientes(self) -> list[str]:
        """Redes elegidas donde todavía no se publica."""
        return [r for r, hecho in (("fb", self.fb_post_id), ("ig", self.ig_post_id)) if r in (self.redes or "") and not hecho]

    @property
    def ig_url(self) -> str:
        return self.ig_permalink or ""

    @property
    def ids_productos(self) -> list[int]:
        return [int(x) for x in self.productos.split(",") if x.strip().isdigit()]

    @property
    def mensaje(self) -> str:
        """Lo que se manda a Facebook: el texto y, al final, los hashtags. Los enlaces a la tienda van
        siempre con https:// para que Facebook los haga clicables (sin el, a veces no lo hace)."""
        import re
        texto = re.sub(r"(?<![/\w.@])(www\.)?reybasar\.mx(?=[/\s.,;:!?)]|$)", "https://reybasar.mx", self.texto.strip())
        return (texto + ("\n\n" + self.hashtags.strip() if self.hashtags.strip() else "")).strip()

    @property
    def fecha(self) -> datetime | None:
        """La fecha que se ve en el calendario, según el estado."""
        return {"borrador": self.propuesta_para, "programada": self.programada_para,
                "publicada": self.publicada_en}.get(self.estado)

    @property
    def fb_url(self) -> str:
        return f"https://www.facebook.com/{self.fb_post_id}" if self.fb_post_id else ""



class CategoriaCompartir(Base):
    """Vista previa al compartir el enlace de una categoría (WhatsApp, Facebook): imagen, título y
    texto propios. Una por tienda: tienda 0 = Rey Basar; si no, el id del vendedor con marca propia."""
    __tablename__ = "categoria_compartir"
    __table_args__ = (UniqueConstraint("tienda", "clave", "sub"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tienda: Mapped[int] = mapped_column(Integer, default=0, index=True)
    clave: Mapped[str] = mapped_column(String(20))
    sub: Mapped[str] = mapped_column(String(20), default="")
    imagen: Mapped[str] = mapped_column(String(200), default="")  # /media/categorias/<archivo>.jpg
    titulo: Mapped[str] = mapped_column(String(120), default="")
    descripcion: Mapped[str] = mapped_column(String(250), default="")
    actualizado: Mapped[datetime] = mapped_column(DateTime, default=datetime.now, onupdate=datetime.now)


ESTADOS_APARTADO = [("activo", "Apartado"), ("liquidado", "Liquidado"), ("cancelado", "Cancelado")]


class Apartado(Base):
    """Admin → Apartados: una persona aparta una pieza y la va pagando en abonos.
    Mientras está activo, la pieza cuenta como apartada (no se puede vender a nadie más).
    Al liquidarlo se registra la venta. El cliente lo ve en su cuenta si su WhatsApp coincide."""
    __tablename__ = "apartados"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    producto_id: Mapped[int | None] = mapped_column(ForeignKey("productos.id", ondelete="SET NULL"),
                                                    nullable=True, index=True)
    # Cliente dado de alta (obligatorio al crear). nombre/telefono son copia para el historial.
    usuario_id: Mapped[int | None] = mapped_column(ForeignKey("usuarios.id", ondelete="SET NULL"),
                                                   nullable=True, index=True)
    nombre: Mapped[str] = mapped_column(String(120))
    telefono: Mapped[str] = mapped_column(String(20), index=True)   # 10 dígitos
    cantidad: Mapped[int] = mapped_column(Integer, default=1)
    precio: Mapped[int] = mapped_column(Dinero)                    # total acordado (todas las piezas)
    fecha_limite: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    estado: Mapped[str] = mapped_column(String(12), default="activo", index=True)
    notas: Mapped[str] = mapped_column(Text, default="")
    # Copia del producto por si después se borra
    producto_nombre: Mapped[str] = mapped_column(String(160), default="")
    producto_sku: Mapped[str] = mapped_column(String(20), default="")
    producto_foto: Mapped[str] = mapped_column(String(300), default="")
    venta_id: Mapped[int | None] = mapped_column(ForeignKey("ventas.id", ondelete="SET NULL"), nullable=True)
    creado: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
    cerrado: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    producto: Mapped["Producto | None"] = relationship()
    cliente: Mapped["Usuario | None"] = relationship()
    abonos: Mapped[list["Abono"]] = relationship(back_populates="apartado", cascade="all, delete-orphan",
                                                 order_by="Abono.fecha")

    @property
    def folio(self) -> str:
        return f"A-{self.id:04d}"

    @property
    def estado_nombre(self) -> str:
        return dict(ESTADOS_APARTADO).get(self.estado, self.estado)

    @property
    def pagado(self) -> int:
        return dinero(sum(a.monto for a in self.abonos)) or 0

    @property
    def saldo(self) -> int:
        return max(dinero((self.precio or 0) - self.pagado) or 0, 0)

    @property
    def pagado_pct(self) -> int:
        return min(100, round(100 * self.pagado / self.precio)) if self.precio else 0

    @property
    def vencido(self) -> bool:
        return self.estado == "activo" and self.fecha_limite is not None and self.fecha_limite.date() < datetime.now().date()


class Abono(Base):
    __tablename__ = "abonos"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    apartado_id: Mapped[int] = mapped_column(ForeignKey("apartados.id", ondelete="CASCADE"), index=True)
    monto: Mapped[int] = mapped_column(Dinero)
    metodo: Mapped[str] = mapped_column(String(20), default="efectivo")
    fecha: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
    nota: Mapped[str] = mapped_column(String(250), default="")

    apartado: Mapped[Apartado] = relationship(back_populates="abonos")

    @property
    def metodo_nombre(self) -> str:
        return dict(METODOS_PAGO).get(self.metodo, self.metodo)


class Ajuste(Base):
    """Ajustes sueltos de la tienda (clave → valor), por ejemplo la categoría de cada carrusel
    de la portada (Admin → Catálogo → Carruseles de portada)."""
    __tablename__ = "ajustes"

    clave: Mapped[str] = mapped_column(String(60), primary_key=True)
    valor: Mapped[str] = mapped_column(Text, default="")


class ClicWhatsapp(Base):
    """Admin → Métricas: cada clic a un botón de WhatsApp de la tienda (la conversión principal de un
    bazar que cierra ventas por chat). Lo manda el navegador al hacer clic (ver rb.js y metricas.py)."""
    __tablename__ = "clics_whatsapp"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    fecha: Mapped[datetime] = mapped_column(DateTime, default=datetime.now, index=True)
    ubicacion: Mapped[str] = mapped_column(String(20), default="sitio")  # producto | apartado | flotante | pie | pedido | sitio
    producto_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    sku: Mapped[str] = mapped_column(String(40), default="")
    nombre: Mapped[str] = mapped_column(String(200), default="")
    ruta: Mapped[str] = mapped_column(String(200), default="")
    origen_canal: Mapped[str] = mapped_column(String(20), default="")
    origen_fuente: Mapped[str] = mapped_column(String(80), default="")  # p. ej. "ChatGPT" si llegó desde una IA


class ClarityDia(Base):
    """Admin → Métricas: foto diaria de Microsoft Clarity. Su API solo da los últimos 3 días, así que
    se guarda un resumen por día para poder ver 7, 30 y 90 días (ver app/clarity.py)."""
    __tablename__ = "clarity_dias"

    fecha: Mapped[str] = mapped_column(String(10), primary_key=True)  # AAAA-MM-DD (día que cubre)
    datos: Mapped[str] = mapped_column(Text, default="{}")            # JSON con el resumen
    crudo: Mapped[str] = mapped_column(Text, default="")              # respuesta original de Clarity
    creado: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)


class MencionIA(Base):
    """Admin → Métricas → Menciones en IA (GEO): cada semana, por pregunta y por asistente, si la
    respuesta menciona a la tienda y si la enlaza. ChatGPT, Perplexity y Gemini se consultan solos por
    su API (app/geo.py); Google (resúmenes con IA) lo marca el admin a mano."""
    __tablename__ = "menciones_ia"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    semana: Mapped[str] = mapped_column(String(10), index=True)      # lunes de la semana, AAAA-MM-DD
    pregunta: Mapped[str] = mapped_column(String(300), default="")
    ia: Mapped[str] = mapped_column(String(20), default="")          # chatgpt | perplexity | gemini | google
    mencionado: Mapped[bool] = mapped_column(Boolean, default=False)
    enlazado: Mapped[bool] = mapped_column(Boolean, default=False)
    respuesta: Mapped[str] = mapped_column(Text, default="")
    fuentes: Mapped[str] = mapped_column(Text, default="")           # JSON: lista de enlaces que citó
    error: Mapped[str] = mapped_column(String(300), default="")
    creado: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)


# ---------------------------------------------------------------- caja de ahorro
class CajaAnio(Base):
    """Admin › Caja de ahorro: una caja por año (enero a diciembre). El ahorro es forzoso: nadie retira
    antes de la entrega de diciembre. Una caja cerrada ya no acepta movimientos."""
    __tablename__ = "caja_anios"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    anio: Mapped[int] = mapped_column(Integer, unique=True, index=True)
    fecha_entrega: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)  # cuándo se entrega el ahorro
    cerrada: Mapped[bool] = mapped_column(Boolean, default=False)
    fecha_cierre: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    nota: Mapped[str] = mapped_column(String(250), default="")
    creado: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)

    socios: Mapped[list["SocioCaja"]] = relationship(back_populates="caja", order_by="SocioCaja.id")


class SocioCaja(Base):
    """Un usuario inscrito en la caja de un año. Solo los socios ahorran y piden préstamos."""
    __tablename__ = "caja_socios"
    __table_args__ = (UniqueConstraint("caja_id", "usuario_id", name="uq_caja_socio"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    caja_id: Mapped[int] = mapped_column(ForeignKey("caja_anios.id"), index=True)
    usuario_id: Mapped[int] = mapped_column(ForeignKey("usuarios.id"), index=True)
    creado: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)

    caja: Mapped[CajaAnio] = relationship(back_populates="socios")
    usuario: Mapped[Usuario] = relationship()
    depositos: Mapped[list["DepositoCaja"]] = relationship(back_populates="socio",
                                                           order_by="[DepositoCaja.fecha, DepositoCaja.id]")


class DepositoCaja(Base):
    """Un depósito de ahorro. Solo entra dinero: no hay retiros (el ahorro es forzoso hasta diciembre)."""
    __tablename__ = "caja_depositos"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    socio_id: Mapped[int] = mapped_column(ForeignKey("caja_socios.id"), index=True)
    monto: Mapped[int] = mapped_column(Dinero)
    fecha: Mapped[datetime] = mapped_column(DateTime, index=True)  # día en que el socio entregó el dinero
    nota: Mapped[str] = mapped_column(String(250), default="")
    capturo_id: Mapped[int | None] = mapped_column(ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True)
    creado: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)

    socio: Mapped[SocioCaja] = relationship(back_populates="depositos")


class PrestamoCaja(Base):
    """Préstamo de la caja de ahorro a un socio. Interés simple mensual cobrado al abrir cada mes
    (ver app/caja_calculo.py). Solo socios; sale del dinero disponible de la caja de su año."""
    __tablename__ = "caja_prestamos"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    socio_id: Mapped[int] = mapped_column(ForeignKey("caja_socios.id"), index=True)
    monto: Mapped[int] = mapped_column(Dinero)                  # capital prestado
    tasa: Mapped[float] = mapped_column(Float, default=10.0)    # % mensual
    fecha: Mapped[datetime] = mapped_column(DateTime, index=True)  # día que se entregó (define el corte)
    estado: Mapped[str] = mapped_column(String(12), default="activo", index=True)  # activo | pagado
    fecha_pagado: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    nota: Mapped[str] = mapped_column(String(250), default="")
    capturo_id: Mapped[int | None] = mapped_column(ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True)
    creado: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)

    socio: Mapped[SocioCaja] = relationship()
    pagos: Mapped[list["PagoPrestamo"]] = relationship(back_populates="prestamo",
                                                       order_by="[PagoPrestamo.fecha, PagoPrestamo.id]")

    @property
    def folio(self) -> str:
        return f"PRE-{self.fecha.year}-{self.id:03d}"


METODOS_PAGO_CAJA = [("efectivo", "Efectivo"), ("transferencia", "Transferencia")]


class PagoPrestamo(Base):
    """Pago de un préstamo: parte a intereses (meses completos, del más viejo) y parte a capital."""
    __tablename__ = "caja_pagos_prestamo"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    prestamo_id: Mapped[int] = mapped_column(ForeignKey("caja_prestamos.id"), index=True)
    fecha: Mapped[datetime] = mapped_column(DateTime, index=True)
    interes: Mapped[int] = mapped_column(Dinero, default=0)
    capital: Mapped[int] = mapped_column(Dinero, default=0)
    metodo: Mapped[str] = mapped_column(String(15), default="efectivo")
    nota: Mapped[str] = mapped_column(String(250), default="")
    capturo_id: Mapped[int | None] = mapped_column(ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True)
    creado: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)

    prestamo: Mapped[PrestamoCaja] = relationship(back_populates="pagos")

    @property
    def total(self):
        return dinero((self.interes or 0) + (self.capital or 0))


class RepartoCaja(Base):
    """Cierre de la caja: lo que se entrega a cada socio (su ahorro + su parte de los intereses).
    Se guarda al cerrar para que el reparto quede fijo aunque después cambie algo."""
    __tablename__ = "caja_repartos"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    caja_id: Mapped[int] = mapped_column(ForeignKey("caja_anios.id"), index=True)
    socio_id: Mapped[int] = mapped_column(ForeignKey("caja_socios.id"), index=True)
    ahorro: Mapped[int] = mapped_column(Dinero, default=0)
    porcentaje: Mapped[float] = mapped_column(Float, default=0.0)
    interes: Mapped[int] = mapped_column(Dinero, default=0)
    total: Mapped[int] = mapped_column(Dinero, default=0)

    socio: Mapped[SocioCaja] = relationship()
