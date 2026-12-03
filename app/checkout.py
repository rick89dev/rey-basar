"""Checkout por pasos, como Magento: carrito → 1. Envío (dirección) → 2. Pago → pedido recibido.

- Se puede comprar como invitado (correo + teléfono) o con cuenta (datos ya llenos).
- Envío: gratis con entrega local en ENTREGA_CIUDAD; tarifa fija ENVIO_NACIONAL_COSTO al resto del país.
- Pago: contra entrega (solo entrega local) o transferencia bancaria. El pago real lo registra el
  admin o el vendedor en el pedido; hasta entonces el pedido no aparta piezas.
- La dirección vive en la sesión entre pasos (el carrito sigue en localStorage del navegador).
"""
import re
import unicodedata

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from . import catalogo, config
from .admin_extra import solo_admin
from .auth import usuario_actual
from .db import ENTIDADES, FORMAS_PAGO, Ajuste, Pedido, PedidoItem, Producto, Usuario
from .web import get_db, render

router = APIRouter()
EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[a-z]{2,}$", re.I)
CAMPOS = ("nombre", "email", "telefono", "direccion", "colonia", "cp", "municipio", "entidad", "referencias")
AJUSTE_TRANSFERENCIA = "pago_transferencia"


def _norm(txt: str) -> str:
    sin_acentos = unicodedata.normalize("NFKD", txt or "").encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z ]", "", sin_acentos.lower()).strip()


def tipo_envio(municipio: str, entidad: str) -> str:
    """local si la dirección está en la ciudad de entrega (p. ej. Cuernavaca, Morelos); si no, nacional."""
    ciudad = _norm(config.ENTREGA_CIUDAD)
    local = _norm(municipio).startswith(ciudad) and _norm(entidad) == _norm(config.ENTREGA_ESTADO)
    return "local" if local else "nacional"


def costo_envio(tipo: str) -> int:
    return config.ENVIO_LOCAL_COSTO if tipo == "local" else config.ENVIO_NACIONAL_COSTO


def formas_pago(tipo: str) -> list[tuple[str, str]]:
    """Contra entrega solo cuando entregamos nosotros (entrega local)."""
    return [(k, n) for k, n in FORMAS_PAGO if k != "contra_entrega" or tipo == "local"]


def instrucciones_transferencia(db) -> str:
    a = db.get(Ajuste, AJUSTE_TRANSFERENCIA)
    return (a.valor if a else "").strip()


def _telefono(valor: str) -> str:
    return re.sub(r"\D", "", valor or "")[-10:]


def _datos_iniciales(request: Request, u: Usuario | None) -> dict:
    guardados = request.session.get("checkout")
    if guardados:
        return guardados
    if not u:
        return {"municipio": config.ENTREGA_CIUDAD, "entidad": config.ENTREGA_ESTADO}
    return {"nombre": u.nombre, "email": u.email, "telefono": u.telefono, "direccion": u.direccion,
            "colonia": u.colonia, "cp": u.cp, "municipio": u.municipio or config.ENTREGA_CIUDAD,
            "entidad": u.entidad or config.ENTREGA_ESTADO, "referencias": u.referencias}


def _validar(d: dict) -> str:
    if len(d["nombre"]) < 3:
        return "Escribe tu nombre completo."
    if not EMAIL.match(d["email"]):
        return "El correo no es válido."
    if len(d["telefono"]) != 10:
        return "El teléfono debe tener 10 dígitos."
    if len(d["direccion"]) < 5:
        return "Escribe la calle y el número."
    if len(d["colonia"]) < 2:
        return "Escribe la colonia."
    if not re.fullmatch(r"\d{5}", d["cp"]):
        return "El código postal debe tener 5 dígitos."
    if len(d["municipio"]) < 3:
        return "Escribe la ciudad o municipio."
    if d["entidad"] not in ENTIDADES:
        return "Elige el estado."
    return ""


def _ctx_envio(request, db, datos, error=""):
    return dict(datos=datos, error=error, entidades=ENTIDADES, paso=1,
                local=costo_envio("local"), nacional=costo_envio("nacional"))


# ---------------------------------------------------------------- paso 1: envío
@router.get("/checkout", response_class=HTMLResponse)
def paso_envio(request: Request, db=Depends(get_db)):
    u = usuario_actual(request, db)
    return render(request, "checkout/envio.html", **_ctx_envio(request, db, _datos_iniciales(request, u)))


@router.post("/checkout/envio")
async def guardar_envio(request: Request, db=Depends(get_db)):
    form = await request.form()
    u = usuario_actual(request, db)
    d = {k: str(form.get(k, "")).strip() for k in CAMPOS}
    d["email"] = (u.email if u else d["email"]).lower()[:160]
    d["telefono"] = _telefono(d["telefono"])
    d["cp"] = re.sub(r"\D", "", d["cp"])[:5]
    for k, n in (("nombre", 120), ("direccion", 250), ("colonia", 120), ("municipio", 60), ("referencias", 250)):
        d[k] = d[k][:n]
    error = _validar(d)
    if error:
        return render(request, "checkout/envio.html", status_code=400, **_ctx_envio(request, db, d, error))
    request.session["checkout"] = d
    return RedirectResponse("/checkout/pago", 303)


# ---------------------------------------------------------------- paso 2: pago
@router.get("/checkout/pago", response_class=HTMLResponse)
def paso_pago(request: Request, db=Depends(get_db)):
    d = request.session.get("checkout")
    if not d or _validar(d):
        return RedirectResponse("/checkout", 303)
    tipo = tipo_envio(d["municipio"], d["entidad"])
    return render(request, "checkout/pago.html", datos=d, paso=2, tipo=tipo, envio=costo_envio(tipo),
                  formas=formas_pago(tipo), transferencia=instrucciones_transferencia(db))


class ItemIn(BaseModel):
    id: int
    cantidad: int = 1


class PedidoIn(BaseModel):
    items: list[ItemIn] = []
    forma_pago: str = ""
    notas: str = ""
    acepto: bool = False


@router.post("/api/pedidos")
def crear_pedido(datos: PedidoIn, request: Request, db=Depends(get_db)):
    d = request.session.get("checkout")
    if not d or _validar(d):
        return JSONResponse({"error": "Falta tu dirección de envío.", "url": "/checkout"}, 400)
    tipo = tipo_envio(d["municipio"], d["entidad"])
    if datos.forma_pago not in dict(formas_pago(tipo)):
        return JSONResponse({"error": "Elige una forma de pago."}, 400)
    if not datos.acepto:
        return JSONResponse({"error": "Para hacer tu pedido acepta los Términos y condiciones."}, 400)
    pedidas: dict[int, int] = {}
    for it in datos.items[:30]:
        if it.cantidad > 0:
            pedidas[it.id] = pedidas.get(it.id, 0) + min(it.cantidad, 99)
    if not pedidas:
        return JSONResponse({"error": "Tu carrito está vacío.", "url": "/carrito"}, 400)

    productos = {p.id: p for p in db.scalars(select(Producto).options(selectinload(Producto.fotos))
                                              .where(Producto.id.in_(list(pedidas)))).all()}
    faltan = {}
    for pid, cant in pedidas.items():
        p = productos.get(pid)
        disp = p.disponibles if p and p.visible and not p.vendedor_suspendido and catalogo.en_tienda(db, p) else 0
        if disp < cant:
            faltan[str(pid)] = disp
    if faltan:
        return JSONResponse({"error": "Algunas piezas ya no están disponibles en esa cantidad; ajustamos tu carrito.",
                             "disponibles": faltan, "no_disponibles": [int(k) for k, v in faltan.items() if v == 0]}, 409)
    validos = [productos[pid] for pid in pedidas]
    subtotal = sum(p.precio * pedidas[p.id] for p in validos)
    envio = costo_envio(tipo)
    u = usuario_actual(request, db)
    pedido = Pedido(usuario_id=u.id if u else None, nombre=d["nombre"], email=d["email"], telefono=d["telefono"],
                    direccion=d["direccion"], colonia=d["colonia"], cp=d["cp"], municipio=d["municipio"],
                    entidad=d["entidad"], referencias=d["referencias"], notas=datos.notas.strip()[:1000],
                    envio_tipo=tipo, forma_pago=datos.forma_pago,
                    subtotal=subtotal, envio=envio, total=subtotal + envio)
    # Reventa: si el cliente llegó por la tienda de un vendedor que incluyó este producto ajeno,
    # ese vendedor gana la comisión que ofrece el dueño.
    from .db import CatalogoVendedor, Vendedor
    from .marca import marca_actual
    tienda = marca_actual.get()
    pedido.tienda_id = tienda.vid
    # En su propio dominio, la tienda es siempre la de ese vendedor; en reybasar.mx, la del link /tienda/<slug>.
    ref = tienda.vid if not tienda.es_rb else request.session.get("ref_vendedor")
    revende = set()
    if ref and db.scalar(select(Vendedor.id).where(Vendedor.id == ref, Vendedor.activo.is_(True))):
        revende = set(db.scalars(select(CatalogoVendedor.producto_id).where(CatalogoVendedor.vendedor_id == ref)))
    for p in validos:
        rev = ref if (p.id in revende and p.reventa and p.vendedor_id != ref) else None  # vendedor_id None = de Rey Basar
        pedido.items.append(PedidoItem(producto_id=p.id, nombre=p.nombre, sku=p.sku, precio=p.precio,
                                       foto=p.foto or "", talla=p.talla, cantidad=pedidas[p.id],
                                       revendedor_id=rev, comision_reventa=p.comision_reventa if rev else 0))
    db.add(pedido)
    db.flush()
    for p in validos:
        catalogo.recalcular(db, p)
    if u:  # con cuenta: guardamos la dirección para la próxima compra
        u = db.merge(u)
        for k in ("direccion", "colonia", "cp", "municipio", "entidad", "referencias"):
            setattr(u, k, d[k])
        if not u.telefono:
            u.telefono = d["telefono"]
    db.commit()
    # Invitado: puede ver su pedido desde este navegador (la sesión recuerda sus pedidos)
    request.session["mis_pedidos"] = (request.session.get("mis_pedidos", []) + [pedido.id])[-20:]
    from .cuenta import mensaje_whatsapp
    return {"id": pedido.id, "folio": pedido.folio, "url": f"/cuenta/pedidos/{pedido.id}?nuevo=1",
            "whatsapp": mensaje_whatsapp(pedido)}


# ---------------------------------------------------------------- admin: métodos de pago
@router.get("/admin/pagos", response_class=HTMLResponse)
def admin_pagos(request: Request, ok: int = 0, yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    return render(request, "admin/pagos.html", transferencia=instrucciones_transferencia(db), ok=ok,
                  local=costo_envio("local"), nacional=costo_envio("nacional"))


@router.post("/admin/pagos")
def admin_pagos_guardar(transferencia: str = Form(""), yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    a = db.get(Ajuste, AJUSTE_TRANSFERENCIA)
    if a is None:
        db.add(Ajuste(clave=AJUSTE_TRANSFERENCIA, valor=transferencia.strip()[:2000]))
    else:
        a.valor = transferencia.strip()[:2000]
    db.commit()
    return RedirectResponse("/admin/pagos?ok=1", 303)
