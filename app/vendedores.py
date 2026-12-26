"""Marketplace, fase 1: vendedores externos.

- Admin › Vendedores: alta, comisión (por venta o cuota mensual), suspender, nueva contraseña.
- /vendedor: panel del vendedor. Solo ve SUS productos y SU inversión; nunca clientes,
  otros vendedores ni las cuentas de Rey Basar.
"""
import re
import secrets
from types import SimpleNamespace

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import selectinload

from urllib.parse import quote

from .auth import hashear, usuario_staff
from datetime import datetime

from .db import (CATEGORIAS_GASTO_VENDEDOR, COMISIONES, CatalogoVendedor, Gasto, Producto, Usuario, Vendedor,
                 Venta, dinero)
from .web import get_db, o404, render

EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

router_admin = APIRouter(prefix="/admin/vendedores")
router_panel = APIRouter(prefix="/vendedor")
router_publico = APIRouter()


def asegurar_slug(db, v: Vendedor) -> str:
    """Dirección pública de su tienda: /tienda/<slug>, única."""
    if not v.slug:
        from .catalogo import slugify
        base = slugify(v.nombre) or f"vendedor-{v.id}"
        slug, n = base, 2
        while db.scalar(select(Vendedor.id).where(Vendedor.slug == slug, Vendedor.id != v.id)):
            slug, n = f"{base}-{n}", n + 1
        v.slug = slug
        db.commit()
    return v.slug


def solo_admin(request: Request, db=Depends(get_db)) -> Usuario:
    u = usuario_staff(request, db)
    if not u:
        raise HTTPException(303, headers={"Location": f"/admin/entrar?siguiente={quote(request.url.path)}"})
    if not u.es_admin:
        raise HTTPException(403, "Solo administradores")
    return u


def _pesos(v):
    """Precio/costo/monto con centavos (99.5). Nunca negativo. Vacío o inválido = None."""
    from .db import dinero
    try:
        n = dinero(v)
    except ValueError:
        return None
    return None if n is None else max(n, 0)


def _entero(v) -> int | None:
    v = str(v or "").replace("$", "").replace("%", "").replace(",", "").strip()
    try:
        return max(int(round(float(v))), 0) if v else None
    except ValueError:
        return None


def _telefono(v: str) -> str:
    return re.sub(r"\D", "", v or "")[-10:]


def _clave_temporal() -> str:
    # Fácil de dictar por WhatsApp: sin 0/O ni 1/l.
    letras = "abcdefghjkmnpqrstuvwxyz23456789"
    return "".join(secrets.choice(letras) for _ in range(10))


def _comision(tipo: str, pct: str, cuota: str) -> tuple[str, int | None, int | None, str]:
    tipo = tipo if tipo in dict(COMISIONES) else "venta"
    pct_n, cuota_n = _entero(pct), _entero(cuota)
    if tipo == "venta" and (pct_n is None or pct_n > 100):
        return tipo, pct_n, cuota_n, "Escribe el porcentaje de comisión (0 a 100)."
    if tipo == "mensual" and cuota_n is None:
        return tipo, pct_n, cuota_n, "Escribe la cuota mensual."
    return tipo, pct_n, cuota_n, ""


def _resumen(db, v: Vendedor, proveedor: int | None = None, lote: int | None = None) -> dict:
    """Números de UN vendedor, calculados solo con sus productos (y, si se pide, solo de un proveedor
    o de un lote)."""
    qp = select(Producto).options(selectinload(Producto.fotos)).where(Producto.vendedor_id == v.id)
    if proveedor:
        qp = qp.where(Producto.proveedor_id == proveedor)
    if lote:
        qp = qp.where(Producto.lote_id == lote)
    productos = list(db.scalars(qp.order_by(Producto.id.desc())))
    ids = [p.id for p in productos]
    ventas = list(db.scalars(select(Venta).where(Venta.producto_id.in_(ids)))) if ids else []
    en_venta = [p for p in productos if p.visible and not p.vendido]
    # Sus cuentas, igual que el resumen del admin pero solo con lo suyo:
    mercancia = sum(p.inversion_vendedor for p in productos)
    qg = select(func.coalesce(func.sum(Gasto.monto), 0)).where(Gasto.vendedor_id == v.id)
    if proveedor:
        qg = qg.where(Gasto.proveedor_id == proveedor)
    if lote:
        qg = qg.where(Gasto.lote_id == lote)
    gastos = db.scalar(qg) or 0
    # Los gastos de sus lotes ya van dentro del costo real de sus productos: no se cuentan dos veces.
    from .lotes import repartido_de
    gastos_sueltos = dinero(gastos - repartido_de(db, productos, v.id))
    inversion = dinero(mercancia + gastos_sueltos)
    cobrado = sum(x.total for x in ventas)
    recuperado = sum((x.costo_unitario or 0) * x.cantidad for x in ventas)
    ganancia = sum((x.precio_unitario - x.costo_unitario) * x.cantidad for x in ventas if x.costo_unitario is not None)
    devoluciones = [x for x in ventas if x.cantidad < 0]
    # Reventa: lo que este vendedor debe a otros por vender sus productos, y lo que ganó vendiendo los de otros.
    com_pagar = sum(x.comision_reventa * x.cantidad for x in ventas if x.revendedor_id)
    ganadas = [] if (proveedor or lote) else list(db.scalars(select(Venta).where(Venta.revendedor_id == v.id)))
    com_ganadas = sum(x.comision_reventa * x.cantidad for x in ganadas)
    ganancia = ganancia - com_pagar + com_ganadas
    cobrado = cobrado - com_pagar + com_ganadas
    return {
        "comisiones_pagar": com_pagar,
        "comisiones_ganadas": com_ganadas,
        "piezas_revendidas": sum(x.cantidad for x in ganadas),
        "mercancia": mercancia,
        "gastos": gastos,
        "gastos_sueltos": gastos_sueltos,
        "inversion_total": inversion,
        "recuperado": recuperado,
        "por_recuperar": mercancia - recuperado,
        "ganancia": ganancia,
        "ganancia_neta": dinero(ganancia - gastos_sueltos),
        "balance": cobrado - inversion,
        "recuperado_pct": round(100 * cobrado / inversion) if inversion else 0,
        "devoluciones": -sum(x.total for x in devoluciones),
        "piezas_existencia": sum(p.en_existencia for p in productos if p.visible),
        "piezas_total": (pt := sum(p.piezas or 0 for p in productos)),
        "pct_vendido": round(100 * sum(x.cantidad for x in ventas) / pt) if pt else 0,
        "productos": productos,
        "piezas_venta": sum(p.disponibles for p in en_venta),
        "apartadas": sum(p.apartadas or 0 for p in productos),
        "inversion": sum(p.inversion_vendedor for p in productos),
        "inversion_en_venta": sum((p.costo_real or 0) * p.en_existencia for p in productos),
        "valor_en_venta": sum(p.precio * p.en_existencia for p in productos),
        "vendido": sum(x.total for x in ventas),
        "piezas_vendidas": sum(x.cantidad for x in ventas),
        "sin_costo": sum(1 for p in productos if p.costo is None),
        "ocultos": sum(1 for p in productos if not p.visible),
    }


def proveedores_de(db, v: Vendedor) -> list:
    """Proveedores con productos o gastos de este vendedor (para el filtro del resumen del admin)."""
    from .db import Proveedor
    ids = set(db.scalars(select(Producto.proveedor_id).where(Producto.vendedor_id == v.id,
                                                             Producto.proveedor_id.is_not(None)))) | \
        set(db.scalars(select(Gasto.proveedor_id).where(Gasto.vendedor_id == v.id, Gasto.proveedor_id.is_not(None))))
    ids |= set(db.scalars(select(Proveedor.id).where(Proveedor.vendedor_id == v.id)))  # sus propios proveedores
    return list(db.scalars(select(Proveedor).where(Proveedor.id.in_(ids)).order_by(Proveedor.nombre))) if ids else []


# ---------------------------------------------------------------- admin
@router_admin.get("", response_class=HTMLResponse)
def lista(request: Request, yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    vendedores = list(db.scalars(select(Vendedor).options(selectinload(Vendedor.usuario))
                                 .order_by(Vendedor.activo.desc(), Vendedor.nombre)))
    conteo = dict(db.execute(select(Producto.vendedor_id, func.count())
                             .where(Producto.vendedor_id.is_not(None)).group_by(Producto.vendedor_id)).all())
    return render(request, "admin/vendedores.html", vendedores=vendedores, conteo=conteo)


def _form(request, v=None, datos=None, error="", clave_nueva="", ok="", db=None, status_code=200):
    from .marca import TEMAS
    return render(request, "admin/vendedor.html", v=v, datos=datos or {}, error=error, ok=ok, temas=TEMAS,
                  clave_nueva=clave_nueva, comisiones=COMISIONES,
                  r=_resumen(db, v) if v and db else None, status_code=status_code)


@router_admin.get("/nuevo", response_class=HTMLResponse)
def nuevo_form(request: Request, yo: Usuario = Depends(solo_admin)):
    return _form(request, datos={"comision_tipo": "venta"})


@router_admin.post("/nuevo", response_class=HTMLResponse)
def nuevo(request: Request, nombre: str = Form(...), email: str = Form(...), telefono: str = Form(""),
          comision_tipo: str = Form("venta"), comision_pct: str = Form(""), cuota_mensual: str = Form(""),
          notas: str = Form(""), yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    email = email.strip().lower()
    datos = dict(nombre=nombre, email=email, telefono=telefono, comision_tipo=comision_tipo,
                 comision_pct=comision_pct, cuota_mensual=cuota_mensual, notas=notas)
    tipo, pct, cuota, error = _comision(comision_tipo, comision_pct, cuota_mensual)
    existente = db.scalar(select(Usuario).where(Usuario.email == email)) if EMAIL.match(email) else None
    if len(nombre.strip()) < 3:
        error = "Escribe el nombre del vendedor."
    elif not EMAIL.match(email):
        error = "El correo no es válido."
    elif telefono and len(_telefono(telefono)) != 10:
        error = "El teléfono debe tener 10 dígitos."
    elif existente and existente.es_admin:
        error = "Ese correo es de un administrador; usa otro correo para la cuenta de vendedor."
    elif existente and db.scalar(select(Vendedor.id).where(Vendedor.usuario_id == existente.id)):
        error = "Ese correo ya es de un vendedor."
    if error:
        return _form(request, datos=datos, error=error, status_code=400)

    clave = ""
    if existente:
        # Un cliente que ya tenía cuenta: se vuelve vendedor y conserva su contraseña.
        u = existente
        u.rol = "vendedor"
        u.activo = True
    else:
        clave = _clave_temporal()
        u = Usuario(nombre=nombre.strip(), email=email, telefono=_telefono(telefono),
                    password=hashear(clave), rol="vendedor")
        db.add(u)
        db.flush()
    v = Vendedor(usuario_id=u.id, nombre=nombre.strip(), telefono=_telefono(telefono), comision_tipo=tipo,
                 comision_pct=pct, cuota_mensual=cuota, notas=notas.strip())
    db.add(v)
    db.commit()
    ok = "Vendedor dado de alta ✓" + ("" if clave else " Ya tenía cuenta: entra con su contraseña de siempre.")
    return _form(request, v=v, clave_nueva=clave, ok=ok, db=db)


@router_admin.get("/{vid}", response_class=HTMLResponse)
def ver(request: Request, vid: int, ok: str = "", yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    v = o404(db.get(Vendedor, vid))
    return _form(request, v=v, ok="Cambios guardados ✓" if ok else "", db=db)


@router_admin.post("/{vid}", response_class=HTMLResponse)
def guardar(request: Request, vid: int, nombre: str = Form(...), telefono: str = Form(""),
            comision_tipo: str = Form("venta"), comision_pct: str = Form(""), cuota_mensual: str = Form(""),
            notas: str = Form(""), yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    v = o404(db.get(Vendedor, vid))
    tipo, pct, cuota, error = _comision(comision_tipo, comision_pct, cuota_mensual)
    if len(nombre.strip()) < 3:
        error = "Escribe el nombre del vendedor."
    elif telefono and len(_telefono(telefono)) != 10:
        error = "El teléfono debe tener 10 dígitos."
    if error:
        return _form(request, v=v, error=error, db=db, status_code=400)
    v.nombre, v.telefono, v.notas = nombre.strip(), _telefono(telefono), notas.strip()
    v.comision_tipo, v.comision_pct, v.cuota_mensual = tipo, pct, cuota
    db.commit()
    return RedirectResponse(f"/admin/vendedores/{v.id}?ok=1", 303)


@router_admin.post("/{vid}/marca", response_class=HTMLResponse)
async def guardar_marca(request: Request, vid: int, dominio: str = Form(""), marca_nombre: str = Form(""),
                        marca_color: str = Form(""), marca_whatsapp: str = Form(""), quitar_logo: str = Form(""), marca_tema: str = Form(""),
                        marca_ga: str = Form(""), marca_gtm: str = Form(""),
                        logo: UploadFile | None = File(None), yo: Usuario = Depends(solo_admin),
                        db=Depends(get_db)):
    """Tienda con marca propia: su dominio, nombre, logo, color y WhatsApp."""
    from io import BytesIO
    from PIL import Image, ImageOps
    from . import config, marca
    v = o404(db.get(Vendedor, vid))
    dom = marca.normalizar(dominio)
    color = marca_color.strip().lower()
    wa = _telefono(marca_whatsapp)
    ga, gtm = marca_ga.strip().upper(), marca_gtm.strip().upper()
    error = ""
    if dom and not marca.DOMINIO_RE.match(dom):
        error = "El dominio no es válido. Escríbelo así: sylene.mx"
    elif dom and marca.normalizar(config.SITIO_URL) == dom:
        error = "Ese es el dominio de Rey Basar."
    elif dom and db.scalar(select(Vendedor.id).where(Vendedor.dominio == dom, Vendedor.id != v.id)):
        error = "Ese dominio ya es de otro vendedor."
    elif color and not re.fullmatch(r"#[0-9a-f]{6}", color):
        error = "El color no es válido."
    elif marca_tema not in marca.TEMAS:
        error = "Estilo no válido."
    elif marca_whatsapp.strip() and len(wa) != 10:
        error = "El WhatsApp de la tienda debe tener 10 dígitos."
    elif ga and not marca.GA_RE.match(ga):
        error = "El ID de Google Analytics debe verse así: G-AB12CD34EF"
    elif gtm and not marca.GTM_RE.match(gtm):
        error = "El ID de Tag Manager debe verse así: GTM-AB12CD3"
    datos_logo = await logo.read() if logo and logo.filename else b""
    if not error and datos_logo:
        try:
            img = ImageOps.exif_transpose(Image.open(BytesIO(datos_logo))).convert("RGBA")
            img.thumbnail((600, 200))
            carpeta = config.MEDIA_DIR / "marcas"
            carpeta.mkdir(parents=True, exist_ok=True)
            nombre = f"vendedor-{v.id}-{secrets.token_hex(4)}.png"
            img.save(carpeta / nombre, "PNG", optimize=True)
            v.marca_logo = f"/media/marcas/{nombre}"
        except Exception:
            error = "No pude leer el logo; sube una imagen PNG o JPG."
    if error:
        return _form(request, v=v, error=error, db=db, status_code=400)
    if quitar_logo and not datos_logo:
        v.marca_logo = ""
    if color == "#c9a24a":  # el valor por defecto del selector: sin color propio
        color = ""
    v.dominio, v.marca_nombre, v.marca_color, v.marca_whatsapp = dom, marca_nombre.strip()[:80], color, wa
    v.marca_tema, v.marca_ga, v.marca_gtm = marca_tema, ga, gtm
    db.commit()
    marca.invalidar()
    return RedirectResponse(f"/admin/vendedores/{v.id}?ok=1#marca", 303)


@router_admin.post("/{vid}/activo")
def cambiar_activo(vid: int, yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    """Suspender: no puede entrar a su panel y sus productos salen de la tienda (sin borrar nada)."""
    v = o404(db.get(Vendedor, vid))
    v.activo = not v.activo
    db.commit()
    return RedirectResponse(f"/admin/vendedores/{v.id}", 303)


@router_admin.post("/{vid}/clave", response_class=HTMLResponse)
def nueva_clave(request: Request, vid: int, yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    v = o404(db.get(Vendedor, vid))
    clave = _clave_temporal()
    v.usuario.password = hashear(clave)
    db.commit()
    return _form(request, v=v, clave_nueva=clave, ok="Nueva contraseña creada ✓", db=db)


# ---------------------------------------------------------------- panel del vendedor
def vendedor_requerido(request: Request, db=Depends(get_db)) -> Vendedor:
    u = usuario_staff(request, db)
    if not u:
        raise HTTPException(303, headers={"Location": "/vendedor/entrar"})
    v = db.scalar(select(Vendedor).where(Vendedor.usuario_id == u.id)) if u.es_vendedor else None
    if not v:
        raise HTTPException(403, "Esta sección es solo para vendedores de Rey Basar.")
    if not v.activo:
        raise HTTPException(403, "Tu cuenta de vendedor está suspendida. Escríbenos por WhatsApp.")
    return v


@router_panel.get("", response_class=HTMLResponse)
def panel(request: Request, estado: str = "", proveedor: str = "", lote: str = "", lote_venta: str = "", solo: str = "",
          ok: str = "", error: str = "", v: Vendedor = Depends(vendedor_requerido), db=Depends(get_db)):
    if estado:  # enlaces viejos: el listado de productos ahora vive en Catálogo
        return RedirectResponse(f"/vendedor/catalogo?estado={estado}", 303)
    from .db import proveedor_valido, proveedores_de_dueno
    from .lotes import lote_valido, lotes_de, tabla
    prov = proveedor_valido(db, proveedor, v.id)
    lt = lote_valido(db, lote, v.id)
    if lt and prov and lt.proveedor_id != prov.id:
        lt = None
    if lt and not prov:
        prov = lt.proveedor
    lotes = lotes_de(db, v.id, prov.id if prov else None)
    r = _resumen(db, v, prov.id if prov else None, lt.id if lt else None)
    from .cuentas_vendedoras import cuenta
    k = cuenta(db, v)
    fv = _filtro_ventas_lote(db, v, k["filas"], lote_venta)
    pend = [f for f in fv["filas"] if f.get("falta", 0) > 0]
    fv.update(solo=solo if solo == "pendientes" else "", n_pend=len(pend), suma_pend=dinero(sum(f["falta"] for f in pend)))
    if fv["solo"]:
        fv["filas"] = pend
    return render(request, "vendedor/panel.html", v=v, r=r, prov=prov, lt=lt, lotes=lotes, k=k, fv=fv,
                  proveedores=proveedores_de_dueno(db, v.id), por_lote=tabla(db, [lt] if lt else lotes),
                  cats=CATEGORIAS_GASTO_VENDEDOR, hoy=datetime.now().strftime("%Y-%m-%d"),
                  ok=ok, error=error, puede_deshacer=lambda x: puede_deshacer(x, v))


def _filtro_ventas_lote(db, v: Vendedor, filas: list, lote_venta: str) -> dict:
    """Filtro por lote de la tabla "Mis ventas": lotes que el admin le asignó + lotes de lo que ya vendió.
    Solo filtra la tabla; las tarjetas de su cuenta siguen siendo de todas sus ventas."""
    from .db import Lote, LoteVendedor

    def lote_de(f):
        pr = f["venta"].producto
        return pr.lote_id if pr is not None else None

    ids = set(db.scalars(select(LoteVendedor.lote_id).where(LoteVendedor.vendedor_id == v.id)))
    ids |= {lote_de(f) for f in filas if lote_de(f)}
    opciones = list(db.scalars(select(Lote).where(Lote.id.in_(ids)).order_by(Lote.fecha.desc(), Lote.id.desc()))) if ids else []
    hay_sin_lote = any(not lote_de(f) for f in filas)
    sel = lote_venta if lote_venta == "sin" or (lote_venta.isdigit() and int(lote_venta) in ids) else ""
    if sel == "sin":
        filas = [f for f in filas if not lote_de(f)]
    elif sel:
        filas = [f for f in filas if lote_de(f) == int(sel)]
    return {"sel": sel, "opciones": opciones, "hay_sin_lote": hay_sin_lote, "filas": filas,
            "piezas": sum(f["venta"].cantidad for f in filas), "total": dinero(sum(f["venta"].total for f in filas)),
            "parte": dinero(sum(f["parte"] for f in filas)), "debe": dinero(sum(f["debe"] for f in filas))}


# ---------------------------------------------------------------- gastos del vendedor
def _monto(v: str):
    return _pesos(v) or 0


def _gasto_mio(db, v: Vendedor, gid: int) -> Gasto:
    g = db.get(Gasto, gid)
    if not g or g.vendedor_id != v.id:  # nunca el de otro vendedor ni los de Rey Basar
        raise HTTPException(404)
    return g


@router_panel.get("/gastos", response_class=HTMLResponse)
def mis_gastos(request: Request, editar: int = 0, ok: str = "", error: str = "",
               v: Vendedor = Depends(vendedor_requerido), db=Depends(get_db)):
    lista = list(db.scalars(select(Gasto).where(Gasto.vendedor_id == v.id)
                            .order_by(Gasto.fecha.desc(), Gasto.id.desc())))
    por_cat = {}
    for g in lista:
        por_cat[g.categoria] = por_cat.get(g.categoria, 0) + g.monto
    return render(request, "vendedor/gastos.html", v=v, gastos=lista, por_cat=por_cat, total=sum(por_cat.values()),
                  cats=CATEGORIAS_GASTO_VENDEDOR, editar=_gasto_mio(db, v, editar) if editar else None,
                  ok=ok, error=error, hoy=datetime.now().strftime("%Y-%m-%d"), lotes=_mis_lotes(db, v))


def _mis_lotes(db, v: Vendedor) -> list:
    from .lotes import lotes_de
    return lotes_de(db, v.id)


@router_panel.post("/gastos")
def guardar_gasto(concepto: str = Form(...), monto: str = Form(...), categoria: str = Form("otros"),
                  fecha: str = Form(""), nota: str = Form(""), gid: int = Form(0), volver: str = Form(""),
                  lote_id: str = Form(""), v: Vendedor = Depends(vendedor_requerido), db=Depends(get_db)):
    from .lotes import lote_valido, repartir
    cantidad = _monto(monto)
    if not concepto.strip() or cantidad <= 0:
        return RedirectResponse("/vendedor/gastos?error=Escribe+el+concepto+y+un+monto+mayor+a+0", 303)
    g = _gasto_mio(db, v, gid) if gid else Gasto(vendedor_id=v.id)
    g.concepto, g.monto, g.nota = concepto.strip()[:160], cantidad, nota.strip()[:250]
    g.categoria = categoria if categoria in dict(CATEGORIAS_GASTO_VENDEDOR) else "otros"
    try:
        g.fecha = datetime.strptime(fecha, "%Y-%m-%d")
    except (TypeError, ValueError):
        g.fecha = datetime.now()
    lote_antes = g.lote_id
    lt = lote_valido(db, lote_id, v.id)  # solo SUS lotes
    g.lote_id = lt.id if lt else None
    g.proveedor_id = lt.proveedor_id if lt else g.proveedor_id
    if not gid:
        db.add(g)
    db.flush()
    if lote_antes and lote_antes != g.lote_id:
        repartir(db, lote_antes)
    repartir(db, g.lote_id)
    db.commit()
    if volver.startswith("lote:") and volver[5:].isdigit():
        return RedirectResponse(f"/vendedor/lotes/{volver[5:]}?ok=gasto", 303)
    return RedirectResponse("/vendedor?ok=gasto" if volver == "resumen" else "/vendedor/gastos?ok=1", 303)


@router_panel.post("/gastos/{gid}/borrar")
def borrar_gasto(gid: int, v: Vendedor = Depends(vendedor_requerido), db=Depends(get_db)):
    g = _gasto_mio(db, v, gid)
    lote = g.lote_id
    db.delete(g)
    from .lotes import repartir
    repartir(db, lote)
    db.commit()
    return RedirectResponse("/vendedor/gastos?ok=borrado", 303)


# ---------------------------------------------------------------- productos del vendedor (alta y edición)
def _producto_mio(db, v: Vendedor, pid: int) -> Producto:
    p = db.get(Producto, pid)
    if not p or p.vendedor_id != v.id:  # el de otro vendedor o de Rey Basar: como si no existiera
        raise HTTPException(404)
    return p


def _prov_lote(db, v: Vendedor, f: dict, campos: dict) -> None:
    """Proveedor y lote del vendedor (solo los SUYOS). El lote siempre es de un proveedor: manda el suyo."""
    from .db import proveedor_valido
    from .lotes import lote_valido
    pv = proveedor_valido(db, f.get("proveedor_id"), v.id)
    lt = lote_valido(db, f.get("lote_id"), v.id)
    campos["proveedor_id"] = lt.proveedor_id if lt and lt.proveedor_id else (pv.id if pv else None)
    campos["lote_id"] = lt.id if lt else None


def _listas(db, v: Vendedor) -> dict:
    from .db import proveedores_de_dueno
    from .lotes import lotes_de
    return {"proveedores": proveedores_de_dueno(db, v.id), "lotes": lotes_de(db, v.id)}


def _campos_vendedor(f: dict) -> tuple[dict, str]:
    """Valida el formulario del vendedor. Devuelve (campos, error)."""
    from . import catalogo
    categoria, sub = catalogo.normalizar_categoria(f.get("categoria", ""), f.get("subcategoria", ""))
    precio, costo, piezas = _pesos(f.get("precio")), _pesos(f.get("costo")), _entero(f.get("piezas")) or 1
    reventa = bool(f.get("reventa"))
    tipo = "fijo" if f.get("reventa_tipo") == "fijo" else "pct"
    monto = _pesos(f.get("reventa_monto"))
    error = ""
    if len((f.get("nombre") or "").strip()) < 3:
        error = "Escribe el nombre del producto."
    elif not precio:
        error = "Escribe el precio al público."
    elif costo is not None and costo > precio:
        error = "El precio original no puede ser mayor que el precio al público."
    elif reventa and not monto:
        error = "Escribe la comisión que ofreces a otros vendedores."
    elif reventa and tipo == "pct" and costo is None:
        error = "Para dar la comisión en porcentaje captura cuánto pagaste por pieza: se calcula sobre tu ganancia."
    elif reventa and tipo == "pct" and monto > 90:
        error = "La comisión en porcentaje debe ser de 1 a 90."
    elif reventa and tipo == "fijo" and monto >= precio:
        error = "La comisión fija debe ser menor que el precio al público."
    campos = dict(nombre=(f.get("nombre") or "").strip()[:160], categoria=categoria,
                  subcategoria=catalogo.subcategoria_valida(categoria, sub),
                  condicion="nuevo" if f.get("condicion") == "nuevo" else "usado",
                  talla=(f.get("talla") or "").strip()[:30], marca=(f.get("marca") or "").strip()[:60],
                  descripcion=(f.get("descripcion") or "").strip(), precio=precio or 0, costo=costo,
                  piezas=piezas, reventa=reventa, reventa_tipo=tipo, reventa_monto=monto if reventa else None,
                  precio_antes=_pesos(f.get("precio_antes")) or None)
    return campos, error


@router_panel.get("/nuevo", response_class=HTMLResponse)
def producto_nuevo_form(request: Request, v: Vendedor = Depends(vendedor_requerido), db=Depends(get_db)):
    return render(request, "vendedor/editar.html", v=v, p=None, f={"piezas": 1, "reventa": True, "reventa_tipo": "pct", "reventa_monto": 10}, error="",
                  **_listas(db, v))


@router_panel.post("/nuevo", response_class=HTMLResponse)
async def producto_nuevo(request: Request, v: Vendedor = Depends(vendedor_requerido), db=Depends(get_db)):
    from . import catalogo
    form = await request.form()
    f = {k: form.get(k) for k in form.keys() if k != "fotos"}
    campos, error = _campos_vendedor(f)
    if error:
        return render(request, "vendedor/editar.html", v=v, p=None, f=f, error=error, status_code=400,
                      **_listas(db, v))
    _prov_lote(db, v, f, campos)
    datos = [await x.read() for x in form.getlist("fotos") if getattr(x, "filename", "")]
    p = catalogo.crear(db, fotos=datos, creado_por=f"vendedor:{v.id}", origen="vendedor", vendedor_id=v.id,
                       visible=True, en_revision=False, **campos)
    from .envia import medidas_desde_form
    medidas_desde_form(p, form)
    from .lotes import despues_de_guardar_producto
    despues_de_guardar_producto(db, p, None)  # reparte los gastos del lote con este producto
    db.commit()
    return RedirectResponse(f"/vendedor/catalogo?ok=guardado&pid={p.id}", 303)


@router_panel.get("/producto/{pid}", response_class=HTMLResponse)
def producto_editar_form(request: Request, pid: int, ok: str = "", error: str = "",
                         v: Vendedor = Depends(vendedor_requerido),
                         db=Depends(get_db)):
    p = _producto_mio(db, v, pid)
    f = dict(nombre=p.nombre, categoria=p.categoria, subcategoria=p.subcategoria, condicion=p.condicion,
             talla=p.talla, marca=p.marca, descripcion=p.descripcion, precio=p.precio,
             costo="" if p.costo is None else p.costo, piezas=p.piezas, reventa=p.reventa,
             reventa_tipo=p.reventa_tipo, reventa_monto=p.reventa_monto or "", precio_antes=p.precio_antes or "")
    from . import catalogo
    return render(request, "vendedor/editar.html", v=v, p=p, f=f, ok=ok, error=error,
                  ventas=catalogo.ventas_de(db, pid), **_listas(db, v))


@router_panel.post("/producto/{pid}", response_class=HTMLResponse)
async def producto_editar(request: Request, pid: int, v: Vendedor = Depends(vendedor_requerido), db=Depends(get_db)):
    from . import catalogo
    p = _producto_mio(db, v, pid)
    form = await request.form()
    f = {k: form.get(k) for k in form.keys() if k != "fotos"}
    campos, error = _campos_vendedor(f)
    comprometidas = (p.vendidas or 0) + (p.apartadas or 0)
    if not error and campos["piezas"] < comprometidas:
        error = f"No puedes dejar {campos['piezas']} piezas: ya hay {comprometidas} vendidas o apartadas."
    if error:
        return render(request, "vendedor/editar.html", v=v, p=p, f=f, error=error,
                      ventas=catalogo.ventas_de(db, pid), status_code=400, **_listas(db, v))
    _prov_lote(db, v, f, campos)
    lote_antes = p.lote_id
    catalogo.actualizar(db, p, **campos)
    from .envia import medidas_desde_form
    medidas_desde_form(p, form)
    catalogo.recalcular(db, p)
    from .lotes import despues_de_guardar_producto
    despues_de_guardar_producto(db, p, lote_antes)
    db.commit()
    datos = [await x.read() for x in form.getlist("fotos") if getattr(x, "filename", "")]
    if datos:
        catalogo.agregar_fotos(db, p, datos)
        db.commit()
    return RedirectResponse(f"/vendedor/catalogo?ok=guardado&pid={p.id}", 303)


# ---------------------------------------------------------------- ventas por fuera (solo de SUS productos)
@router_panel.post("/producto/{pid}/venta")
def producto_venta(pid: int, cantidad: str = Form("1"), precio: str = Form(""), nota: str = Form(""),
                   volver: str = Form(""), v: Vendedor = Depends(vendedor_requerido), db=Depends(get_db)):
    from . import catalogo
    p = _producto_mio(db, v, pid)
    cant = _entero(cantidad) or 1
    if cant < 1 or cant > p.disponibles:
        return RedirectResponse(f"/vendedor/producto/{pid}?error=" + quote(
            f"Solo hay {p.disponibles} pieza(s) disponible(s).") + "#ventas", 303)
    precio_u = _pesos(precio)
    catalogo.registrar_venta(db, p, cant, p.precio if precio_u is None else precio_u, canal="tienda", nota=nota)
    db.commit()
    if volver == "lista":
        return RedirectResponse("/vendedor/catalogo?ok=venta", 303)
    return RedirectResponse(f"/vendedor/producto/{pid}?ok=venta#ventas", 303)


def puede_deshacer(vt: Venta, v: Vendedor) -> bool:
    """Venta por fuera que ELLA registró con "Vender 1" (Productos que revendo) y que se puede deshacer:
    sin pedido web, sin apartado, sin devoluciones y sin que el admin la haya tocado (las que registra o
    corrige el admin quedan con vendedor_revisado). Sin límite de tiempo (decidido 20-dic-2026)."""
    return (vt.revendedor_id == v.id and vt.cobro_vendedor_id == v.id and not vt.pedido_id
            and vt.canal == "tienda" and not vt.es_devolucion and not vt.devoluciones
            and not vt.vendedor_revisado and (vt.nota or "").startswith("Venta por fuera de "))


@router_panel.post("/venta/{vid}/deshacer")
def venta_deshacer(vid: int, v: Vendedor = Depends(vendedor_requerido), db=Depends(get_db)):
    """La vendedora deshace una venta por fuera que capturó por error: se borra la venta, la pieza regresa
    al inventario y su cuenta (ganancia, cobrado, lo que debe) se recalcula sola porque sale de las ventas."""
    from . import catalogo
    vt = db.get(Venta, vid)
    if not vt or not puede_deshacer(vt, v):
        return RedirectResponse("/vendedor?error=deshacer#mis-ventas", 303)
    catalogo.borrar_venta(db, vt)
    db.commit()
    return RedirectResponse("/vendedor?ok=deshecha#mis-ventas", 303)


@router_panel.post("/venta/{vid}/borrar")
def venta_borrar(vid: int, volver: str = Form(""), v: Vendedor = Depends(vendedor_requerido), db=Depends(get_db)):
    """Deshacer una venta capturada por error. Las de pedidos web no se borran aquí."""
    from . import catalogo
    vt = db.get(Venta, vid)
    if not vt or not vt.producto_id:
        raise HTTPException(404)
    p = _producto_mio(db, v, vt.producto_id)
    if vt.pedido_id and not vt.es_devolucion:
        return RedirectResponse(f"/vendedor/producto/{p.id}?error=" + quote(
            "Esta venta viene de un pedido de la tienda en línea; escríbenos si hay que corregirla.") + "#ventas", 303)
    catalogo.borrar_venta(db, vt)
    db.commit()
    return RedirectResponse(f"/vendedor/producto/{p.id}?ok=venta_borrada#ventas", 303)


@router_panel.post("/venta/{vid}/devolucion")
def venta_devolucion(vid: int, cantidad: str = Form("1"), monto: str = Form(""), nota: str = Form(""),
                     volver: str = Form(""), v: Vendedor = Depends(vendedor_requerido), db=Depends(get_db)):
    """El cliente regresa piezas; el vendedor le regresa dinero. Las piezas vuelven a su inventario."""
    from . import catalogo
    vt = db.get(Venta, vid)
    if not vt or not vt.producto_id:
        raise HTTPException(404)
    p = _producto_mio(db, v, vt.producto_id)
    monto_pieza = _pesos(monto)
    try:
        catalogo.registrar_devolucion(db, vt, _entero(cantidad) or 1,
                                      vt.precio_unitario if monto_pieza is None else monto_pieza,
                                      nota=nota or "Devolución")
    except ValueError as e:
        return RedirectResponse(f"/vendedor/producto/{p.id}?error=" + quote(str(e)) + "#ventas", 303)
    db.commit()
    return RedirectResponse(f"/vendedor/producto/{p.id}?ok=devolucion#ventas", 303)


# ---------------------------------------------------------------- pedidos con productos del vendedor
def _pedidos_mios(db, v: Vendedor):
    from .db import Pedido, PedidoItem
    ids = select(PedidoItem.pedido_id).join(Producto, Producto.id == PedidoItem.producto_id) \
        .where(Producto.vendedor_id == v.id)
    return or_(Pedido.id.in_(ids), Pedido.tienda_id == v.id)


def _pedido_mio(db, v: Vendedor, pid: int):
    from .db import Pedido
    p = db.scalar(select(Pedido).where(Pedido.id == pid, _pedidos_mios(db, v)))
    if not p:
        raise HTTPException(404)
    mios = {i.id for i in p.items if i.producto and i.producto.vendedor_id == v.id}
    # Solo lo administra si TODAS sus piezas son de este vendedor; si va mezclado, lo lleva Rey Basar.
    puede = bool(p.items) and len(mios) == len(p.items)
    return p, mios, puede


@router_panel.get("/pedidos", response_class=HTMLResponse)
def mis_pedidos(request: Request, estado: str = "", v: Vendedor = Depends(vendedor_requerido), db=Depends(get_db)):
    from .db import ESTADOS_PEDIDO, Pedido
    cond = _pedidos_mios(db, v)
    q = select(Pedido).options(selectinload(Pedido.items)).where(cond).order_by(Pedido.id.desc())
    por_cobrar = (Pedido.pagado.is_(False), Pedido.estado.in_(("confirmado", "entregado")))
    if estado == "por_cobrar":
        q = q.where(*por_cobrar)
    elif estado:
        q = q.where(Pedido.estado == estado)
    conteo = dict(db.execute(select(Pedido.estado, func.count()).where(cond).group_by(Pedido.estado)).all())
    conteo["por_cobrar"] = db.scalar(select(func.count()).select_from(Pedido).where(cond, *por_cobrar))
    pedidos = list(db.scalars(q))
    # De cada pedido solo cuentan SUS piezas: no ve qué compraron a otros vendedores.
    suyo = {p.id: [i for i in p.items if i.producto and i.producto.vendedor_id == v.id] for p in pedidos}
    return render(request, "admin/pedidos.html", pedidos=pedidos, estado=estado, estados=ESTADOS_PEDIDO,
                  conteo=conteo, tiendas={}, B="/vendedor", layout="vendedor/base.html", v=v,
                  suyo={k: (sum(i.cantidad for i in its), sum(i.total for i in its)) for k, its in suyo.items()})


@router_panel.get("/pedidos/{pid}", response_class=HTMLResponse)
def mi_pedido(request: Request, pid: int, error: str = "", v: Vendedor = Depends(vendedor_requerido),
              db=Depends(get_db)):
    from .admin_extra import ERRORES_PEDIDO
    from .db import ESTADOS_PEDIDO, METODOS_PAGO
    p, mios, puede = _pedido_mio(db, v, pid)
    tel = f"52{p.telefono}" if len(p.telefono) == 10 else p.telefono
    return render(request, "admin/pedido.html", p=p, estados=ESTADOS_PEDIDO, wa_cliente=f"https://wa.me/{tel}",
                  metodos=METODOS_PAGO, hoy=datetime.now().strftime("%Y-%m-%d"), B="/vendedor",
                  layout="vendedor/base.html", v=v, mios=mios, puede=puede,
                  error=ERRORES_PEDIDO.get(error, ""))


@router_panel.post("/pedidos/{pid}/estado")
def mi_pedido_estado(pid: int, estado: str = Form(...), v: Vendedor = Depends(vendedor_requerido),
                     db=Depends(get_db)):
    from .admin_extra import aplicar_estado
    from .db import ESTADOS_PEDIDO
    p, _, puede = _pedido_mio(db, v, pid)
    if not puede or estado not in dict(ESTADOS_PEDIDO):
        raise HTTPException(403, "Este pedido incluye productos de otros vendedores; lo administra Rey Basar.")
    if not aplicar_estado(db, p, estado):
        return RedirectResponse(f"/vendedor/pedidos/{pid}?error=sin_piezas", 303)
    db.commit()
    return RedirectResponse(f"/vendedor/pedidos/{pid}", 303)


@router_panel.post("/pedidos/{pid}/pago")
def mi_pedido_pago(pid: int, metodo: str = Form("efectivo"), monto: str = Form(""), fecha: str = Form(""),
                   nota: str = Form(""), v: Vendedor = Depends(vendedor_requerido), db=Depends(get_db)):
    from .admin_extra import aplicar_pago
    p, _, puede = _pedido_mio(db, v, pid)
    if not puede:
        raise HTTPException(403, "Este pedido incluye productos de otros vendedores; lo administra Rey Basar.")
    if not aplicar_pago(db, p, metodo, monto, fecha, nota):
        return RedirectResponse(f"/vendedor/pedidos/{pid}?error=sin_piezas_pago", 303)
    db.commit()
    return RedirectResponse(f"/vendedor/pedidos/{pid}?ok=pago", 303)


@router_panel.post("/pedidos/{pid}/pago/deshacer")
def mi_pedido_pago_deshacer(pid: int, v: Vendedor = Depends(vendedor_requerido), db=Depends(get_db)):
    from .admin_extra import quitar_pago
    p, _, puede = _pedido_mio(db, v, pid)
    if not puede:
        raise HTTPException(403, "Este pedido incluye productos de otros vendedores; lo administra Rey Basar.")
    quitar_pago(db, p)
    db.commit()
    return RedirectResponse(f"/vendedor/pedidos/{pid}", 303)


def _foto_mia(db, v: Vendedor, fid: int):
    from .db import Foto
    f = db.get(Foto, fid)
    if not f or not f.producto or f.producto.vendedor_id != v.id:  # foto de otro: como si no existiera
        raise HTTPException(404)
    return f


@router_panel.post("/foto/{fid}/principal")
def foto_principal(fid: int, v: Vendedor = Depends(vendedor_requerido), db=Depends(get_db)):
    from . import catalogo
    f = _foto_mia(db, v, fid)
    catalogo.hacer_principal(db, f.producto, fid)
    return RedirectResponse(f"/vendedor/producto/{f.producto_id}?ok=foto", 303)


@router_panel.post("/foto/{fid}/quitar")
def foto_quitar(fid: int, v: Vendedor = Depends(vendedor_requerido), db=Depends(get_db)):
    from . import catalogo
    f = _foto_mia(db, v, fid)
    pid = f.producto_id
    catalogo.quitar_foto(db, f)
    return RedirectResponse(f"/vendedor/producto/{pid}?ok=foto", 303)


@router_panel.post("/producto/{pid}/eliminar")
def producto_eliminar(pid: int, v: Vendedor = Depends(vendedor_requerido), db=Depends(get_db)):
    from . import catalogo
    p = _producto_mio(db, v, pid)
    if catalogo.tiene_ventas(db, p) or p.apartadas:
        return RedirectResponse(f"/vendedor/producto/{pid}?error=" + quote(
            "Este producto ya tiene ventas o pedidos, así que no se puede borrar (se descuadran las cuentas). "
            "Si ya no lo tienes, baja las piezas a las que ya vendiste."), 303)
    catalogo.eliminar(db, p)
    return RedirectResponse("/vendedor/catalogo?ok=eliminado", 303)


@router_panel.post("/ia/ficha")
async def vendedor_ia_ficha(fotos: list[UploadFile] = File(default=[]), texto: str = Form(""),
                            v: Vendedor = Depends(vendedor_requerido)):
    """Llena la ficha con IA a partir de las fotos, igual que en el admin (solo para vendedores activos)."""
    from fastapi.responses import JSONResponse
    from . import ia
    datos = [await f.read() for f in fotos if f.filename][:6]
    if not datos:
        return JSONResponse({"error": "Selecciona al menos una foto."}, 400)
    try:
        return await ia.llenar_ficha(datos, texto)
    except ia.SinClave as e:
        return JSONResponse({"error": str(e)}, 503)
    except Exception as e:  # red, cuota, respuesta inválida
        msg = ia.explicar(e)
        return JSONResponse({"error": msg or f"La IA no respondió ({type(e).__name__}). Llena los campos a mano o intenta de nuevo."}, 503 if msg else 502)


# ---------------------------------------------------------------- reventa: productos de otros vendedores
def _revendibles(db, v: Vendedor):
    """Productos de OTROS vendedores activos (o de Rey Basar) que permiten reventa y siguen a la venta."""
    activos = select(Vendedor.id).where(Vendedor.activo.is_(True), Vendedor.id != v.id)
    return (select(Producto).options(selectinload(Producto.fotos), selectinload(Producto.cuenta_vendedor))
            .where(Producto.reventa.is_(True), or_(Producto.vendedor_id.in_(activos), Producto.vendedor_id.is_(None)),
                   # En porcentaje la comisión sale de la ganancia: sin costo o sin ganancia no se ofrece.
                   or_(Producto.reventa_tipo == "fijo",
                       and_(Producto.costo.is_not(None),
                            Producto.precio > Producto.costo + func.coalesce(Producto.costo_extra, 0))),
                   Producto.visible.is_(True),
                   Producto.vendido.is_(False), Producto.en_revision.is_(False)))


def _incluidos(db, v: Vendedor) -> set[int]:
    """Los que incluyó uno por uno (se pueden quitar)."""
    return set(db.scalars(select(CatalogoVendedor.producto_id).where(CatalogoVendedor.vendedor_id == v.id)))


def _revende(db, v: Vendedor) -> set[int]:
    """Todo lo que revende: incluidos uno por uno + productos de los lotes que el admin le asignó."""
    from .db import revende_ids
    return set(db.scalars(revende_ids(v.id)))


@router_panel.get("/otros", response_class=HTMLResponse)
def otros_vendedores(request: Request, ok: str = "", v: Vendedor = Depends(vendedor_requerido), db=Depends(get_db)):
    """Lista de vendedores que dejan revender sus productos."""
    incl = _incluidos(db, v)
    grupos: dict[int, dict] = {}
    for p in db.scalars(_revendibles(db, v)):
        g = grupos.setdefault(p.dueno_id, {"id": p.dueno_id, "nombre": p.dueno_nombre, "productos": 0, "incluidos": 0,
                                              "max_comision": 0, "categorias": set()})
        g["productos"] += 1
        g["incluidos"] += p.id in incl
        g["max_comision"] = max(g["max_comision"], p.comision_reventa)
        g["categorias"].add(p.categoria_nombre)
    vendedores = sorted(grupos.values(), key=lambda g: (-g["productos"], g["nombre"]))
    return render(request, "vendedor/otros.html", v=v, vendedores=vendedores, ok=ok)


@router_panel.get("/otros/vendedor/{vid}", response_class=HTMLResponse)
def otros_de_vendedor(request: Request, vid: int, categoria: str = "", ok: str = "",
                      v: Vendedor = Depends(vendedor_requerido), db=Depends(get_db)):
    if vid == 0:  # productos de Rey Basar
        otro = SimpleNamespace(id=0, nombre="Rey Basar")
        filtro = Producto.vendedor_id.is_(None)
    else:
        otro = db.get(Vendedor, vid)
        if not otro or not otro.activo or otro.id == v.id:
            raise HTTPException(404)
        filtro = Producto.vendedor_id == vid
    consulta = _revendibles(db, v).where(filtro).order_by(Producto.id.desc())
    todos = list(db.scalars(consulta))
    productos = [p for p in todos if not categoria or p.categoria == categoria]
    cats = sorted({(p.categoria, p.categoria_nombre) for p in todos}, key=lambda c: c[1])
    return render(request, "vendedor/otros_productos.html", v=v, otro=otro, productos=productos, cats=cats,
                  categoria=categoria, incluidos=_incluidos(db, v), ok=ok, modo="vendedor",
                  volver=str(request.url.path) + (f"?categoria={categoria}" if categoria else ""))


@router_panel.get("/otros/comision", response_class=HTMLResponse)
def otros_mayor_comision(request: Request, categoria: str = "", ok: str = "",
                         v: Vendedor = Depends(vendedor_requerido), db=Depends(get_db)):
    """Productos de otros vendedores ordenados por la comisión que dejan (en pesos)."""
    todos = list(db.scalars(_revendibles(db, v)))
    cats = sorted({(p.categoria, p.categoria_nombre) for p in todos}, key=lambda c: c[1])
    productos = sorted((p for p in todos if not categoria or p.categoria == categoria),
                       key=lambda p: (-p.comision_reventa, -p.id))[:100]
    return render(request, "vendedor/otros_productos.html", v=v, otro=None, productos=productos, cats=cats,
                  categoria=categoria, incluidos=_incluidos(db, v), ok=ok, modo="comision",
                  volver=str(request.url.path) + (f"?categoria={categoria}" if categoria else ""))


@router_panel.post("/otros/seleccion")
async def otros_seleccion(request: Request, v: Vendedor = Depends(vendedor_requerido), db=Depends(get_db)):
    """Incluye o quita de golpe los productos marcados con checkbox."""
    form = await request.form()
    accion = form.get("accion", "incluir")
    volver = str(form.get("volver") or "/vendedor/otros")
    if not volver.startswith("/vendedor/") or "//" in volver:
        volver = "/vendedor/otros"
    ids = {n for n in (_entero(x) for x in form.getlist("pid")) if n}
    incl = _incluidos(db, v)
    n = 0
    if ids and accion == "incluir":
        validos = set(db.scalars(_revendibles(db, v).with_only_columns(Producto.id).where(Producto.id.in_(ids))))
        for pid in validos - incl:
            db.add(CatalogoVendedor(vendedor_id=v.id, producto_id=pid))
            n += 1
    elif ids and accion == "quitar":
        for c in db.scalars(select(CatalogoVendedor).where(CatalogoVendedor.vendedor_id == v.id,
                                                           CatalogoVendedor.producto_id.in_(ids))):
            db.delete(c)
            n += 1
    db.commit()
    sep = "&" if "?" in volver else "?"
    return RedirectResponse(f"{volver}{sep}ok={'incluidos' if accion == 'incluir' else 'quitados'}-{n}", 303)


@router_panel.post("/otros/{pid}/incluir")
def incluir(pid: int, volver: str = Form("otros"), v: Vendedor = Depends(vendedor_requerido), db=Depends(get_db)):
    p = db.scalar(_revendibles(db, v).where(Producto.id == pid))
    if not p:
        raise HTTPException(404)
    if pid not in _incluidos(db, v):
        db.add(CatalogoVendedor(vendedor_id=v.id, producto_id=pid))
        db.commit()
    return RedirectResponse("/vendedor/catalogo?ok=incluido" if volver == "catalogo" else "/vendedor/otros?ok=incluido", 303)


@router_panel.post("/otros/{pid}/quitar")
def quitar(pid: int, volver: str = Form("otros"), v: Vendedor = Depends(vendedor_requerido), db=Depends(get_db)):
    for c in db.scalars(select(CatalogoVendedor).where(CatalogoVendedor.vendedor_id == v.id,
                                                       CatalogoVendedor.producto_id == pid)):
        db.delete(c)
    db.commit()
    return RedirectResponse("/vendedor/catalogo?tab=otros&ok=quitado" if volver == "catalogo" else "/vendedor/otros?ok=quitado", 303)


@router_panel.post("/otros/{pid}/venta")
def otros_venta(pid: int, cantidad: str = Form("1"), v: Vendedor = Depends(vendedor_requerido), db=Depends(get_db)):
    """Venta por fuera de un producto que revende (p. ej. de Rey Basar): ella cobra, gana su comisión
    y le debe a Rey Basar el resto (Admin › Resumen › Todos › Cuánto me debe cada vendedora)."""
    from . import catalogo
    p = db.scalar(_revendibles(db, v).where(Producto.id == pid))
    if not p or pid not in _revende(db, v):
        raise HTTPException(404)
    cant = _entero(cantidad) or 1
    if cant < 1 or cant > p.disponibles:
        return RedirectResponse("/vendedor/catalogo?tab=otros&ok=sin-piezas", 303)
    catalogo.registrar_venta(db, p, cant, p.precio, canal="tienda", nota=f"Venta por fuera de {v.nombre}",
                             revendedor_id=v.id, comision_reventa=p.comision_reventa, cobro_vendedor_id=v.id)
    db.commit()
    return RedirectResponse("/vendedor/catalogo?tab=otros&ok=venta", 303)


def _productos_que_revendo(db, v: Vendedor, ver: str, rlote: str, categoria: str, q: str) -> SimpleNamespace:
    """Pestaña "Productos que revendo": TODO lo que revende (incluidos + lotes asignados), también lo ya
    vendido, para que vea su historial. Solo los disponibles llevan el botón "Vender 1"."""
    from .db import Lote
    ids = _revende(db, v)
    todos = list(db.scalars(select(Producto).options(selectinload(Producto.fotos), selectinload(Producto.cuenta_vendedor))
                            .where(Producto.id.in_(ids), or_(Producto.vendedor_id.is_(None), Producto.vendedor_id != v.id))
                            .order_by(Producto.id.desc()))) if ids else []
    disp = {p.id for p in db.scalars(_revendibles(db, v).where(Producto.id.in_(ids)))} if ids else set()
    vendidos = {p.id for p in todos if p.id not in disp and p.vendidas}
    lotes_ids = {p.lote_id for p in todos if p.lote_id}
    lotes = list(db.scalars(select(Lote).where(Lote.id.in_(lotes_ids)).order_by(Lote.fecha.desc()))) if lotes_ids else []
    cats = sorted({(p.categoria, p.categoria_nombre) for p in todos}, key=lambda c: c[1])
    ver = ver if ver in ("disponibles", "vendidos") else "todos"
    lista = todos
    if rlote.isdigit():
        lista = [p for p in lista if p.lote_id == int(rlote)]
    if categoria:
        lista = [p for p in lista if p.categoria == categoria]
    if q:
        ql = q.lower()
        lista = [p for p in lista if ql in p.nombre.lower() or ql in (p.sku or "").lower()]
    conteo = {"todos": len(lista), "disponibles": sum(1 for p in lista if p.id in disp),
              "vendidos": sum(1 for p in lista if p.id in vendidos)}
    if ver == "disponibles":
        lista = [p for p in lista if p.id in disp]
    elif ver == "vendidos":
        lista = [p for p in lista if p.id in vendidos]
    return SimpleNamespace(productos=lista, disp=disp, incluidos=_incluidos(db, v), total=len(todos),
                           conteo=conteo, ver=ver, rlote=rlote, categoria=categoria, lotes=lotes, cats=cats)


def catalogo_de(db, v: Vendedor) -> tuple[list, list]:
    """(sus productos publicados, productos ajenos que incluyó y siguen disponibles para reventa)."""
    propios = list(db.scalars(select(Producto).options(selectinload(Producto.fotos))
                              .where(Producto.vendedor_id == v.id, Producto.visible.is_(True),
                                     Producto.vendido.is_(False), Producto.en_revision.is_(False))
                              .order_by(Producto.id.desc())))
    ids = _revende(db, v)
    ajenos = list(db.scalars(_revendibles(db, v).where(Producto.id.in_(ids)).order_by(Producto.id.desc()))) if ids else []
    return propios, ajenos


@router_panel.get("/catalogo", response_class=HTMLResponse)
def mi_catalogo(request: Request, tab: str = "", estado: str = "", q: str = "", ok: str = "",
                proveedor: str = "", lote: str = "", ver: str = "", rlote: str = "", categoria: str = "",
                v: Vendedor = Depends(vendedor_requerido), db=Depends(get_db)):
    """Catálogo del vendedor estilo Magento: listado de sus productos (con botón Nuevo producto)
    y, en otra pestaña, los productos de otros vendedores que revende."""
    r = _resumen(db, v)
    mios = r["productos"]
    conteo = {"todos": len(mios),
              "venta": sum(1 for p in mios if p.visible and not p.vendido),
              "revision": sum(1 for p in mios if p.en_revision),
              "vendidos": sum(1 for p in mios if p.vendidas),
              "ocultos": sum(1 for p in mios if not p.visible and not p.en_revision)}
    productos = mios
    if estado == "venta":
        productos = [p for p in mios if p.visible and not p.vendido]
    elif estado == "revision":
        productos = [p for p in mios if p.en_revision]
    elif estado == "vendidos":
        productos = [p for p in mios if p.vendidas]
    elif estado == "ocultos":
        productos = [p for p in mios if not p.visible and not p.en_revision]
    if q:
        ql = q.lower()
        productos = [p for p in productos if ql in p.nombre.lower() or ql in (p.sku or "").lower()]
    # Filtros por proveedor y lote (el lote siempre es de un proveedor: elegirlo fija el proveedor).
    from .db import proveedor_valido, proveedores_de_dueno
    from .lotes import lote_valido, lotes_de
    prov = proveedor_valido(db, proveedor, v.id)
    lt = lote_valido(db, lote, v.id)
    if lt and prov and lt.proveedor_id != prov.id:
        lt = None
    if lt and not prov:
        prov = lt.proveedor
    if prov:
        productos = [p for p in productos if p.proveedor_id == prov.id]
    if lt:
        productos = [p for p in productos if p.lote_id == lt.id]
    rv = _productos_que_revendo(db, v, ver, rlote, categoria, q if tab == "otros" else "")
    return render(request, "vendedor/catalogo.html", v=v, r=r, productos=productos, rv=rv, ok=ok,
                  tab="otros" if tab == "otros" else "mios", estado=estado, q=q, conteo=conteo,
                  prov=prov, lt=lt, proveedores=proveedores_de_dueno(db, v.id),
                  lotes=lotes_de(db, v.id, prov.id if prov else None),
                  url_tienda=f"{str(request.base_url).rstrip('/')}/tienda/{asegurar_slug(db, v)}")


@router_publico.get("/tienda/{slug}", response_class=HTMLResponse)
def tienda_vendedor(request: Request, slug: str, db=Depends(get_db)):
    """Catálogo público de un vendedor: sus productos y los que revende. Quien compre desde aquí
    queda ligado a este vendedor (la comisión de reventa es para él)."""
    v = db.scalar(select(Vendedor).where(Vendedor.slug == slug, Vendedor.activo.is_(True)))
    if not v:
        raise HTTPException(404)
    propios, ajenos = catalogo_de(db, v)
    request.session["ref_vendedor"] = v.id
    return render(request, "listado.html", titulo=f"Tienda de {v.nombre}", clave="", productos=propios + ajenos,
                  condicion="", orden="nuevos")
