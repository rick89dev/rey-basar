"""Cuentas de clientes y administradores (un solo login), y pedidos."""
import re
from urllib.parse import quote

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from . import catalogo, config
from .auth import hashear, rol_inicial, usuario_actual, verificar
from .db import Pedido, PedidoItem, Producto, Usuario
from .web import get_db, o404, pesos, render

router = APIRouter()
EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[a-z]{2,}$", re.I)


def _siguiente(valor: str) -> str:
    """Solo rutas internas, para no redirigir a otro sitio."""
    return valor if valor.startswith("/") and not valor.startswith("//") else "/cuenta"


def _telefono(valor: str) -> str:
    return re.sub(r"\D", "", valor or "")[-10:]


def requiere_usuario(request: Request, db=Depends(get_db)) -> Usuario:
    u = usuario_actual(request, db)
    if not u:
        raise HTTPException(303, headers={"Location": f"/cuenta/entrar?siguiente={quote(request.url.path)}"})
    return u


# ---------------------------------------------------------------- entrar / registro
@router.get("/cuenta/entrar", response_class=HTMLResponse)
def entrar_form(request: Request, siguiente: str = "/cuenta", db=Depends(get_db)):
    if usuario_actual(request, db):
        return RedirectResponse(_siguiente(siguiente), 303)
    return render(request, "cuenta/entrar.html", siguiente=siguiente, error="", email="")


@router.post("/cuenta/entrar")
def entrar(request: Request, email: str = Form(...), clave: str = Form(...),
           siguiente: str = Form("/cuenta"), db=Depends(get_db)):
    email = email.strip().lower()
    u = db.scalar(select(Usuario).where(Usuario.email == email))
    if not u or not u.activo or not verificar(clave, u.password):
        return render(request, "cuenta/entrar.html", siguiente=siguiente, email=email,
                      error="Correo o contraseña incorrectos.", status_code=400)
    request.session["uid"] = u.id
    destino = _siguiente(siguiente)
    return RedirectResponse(destino, 303)


@router.get("/cuenta/registro", response_class=HTMLResponse)
def registro_form(request: Request, siguiente: str = "/cuenta"):
    return render(request, "cuenta/registro.html", siguiente=siguiente, error="", datos={})


@router.post("/cuenta/registro")
def registro(request: Request, nombre: str = Form(...), email: str = Form(...), telefono: str = Form(...),
             clave: str = Form(...), clave2: str = Form(...), siguiente: str = Form("/cuenta"),
             acepto: str = Form(""), db=Depends(get_db)):
    email = email.strip().lower()
    datos = {"nombre": nombre, "email": email, "telefono": telefono}
    error = ""
    if len(nombre.strip()) < 3:
        error = "Escribe tu nombre."
    elif not EMAIL.match(email):
        error = "El correo no es válido."
    elif len(_telefono(telefono)) != 10:
        error = "El teléfono debe tener 10 dígitos."
    elif len(clave) < 8:
        error = "La contraseña debe tener al menos 8 caracteres."
    elif clave != clave2:
        error = "Las contraseñas no coinciden."
    elif not acepto:
        error = "Para crear tu cuenta acepta el Aviso de privacidad y los Términos y condiciones."
    elif db.scalar(select(Usuario.id).where(Usuario.email == email)):
        error = "Ya hay una cuenta con ese correo. Inicia sesión."
    if error:
        return render(request, "cuenta/registro.html", siguiente=siguiente, error=error, datos=datos,
                      status_code=400)
    u = Usuario(nombre=nombre.strip(), email=email, telefono=_telefono(telefono), password=hashear(clave),
                rol=rol_inicial(db, email))
    db.add(u)
    db.commit()
    request.session["uid"] = u.id
    destino = _siguiente(siguiente)
    if u.es_admin:  # el primer usuario nace admin: le abrimos también el back-office
        request.session["staff_uid"] = u.id
        if destino == "/cuenta":
            destino = "/admin?bienvenida=1"
    return RedirectResponse(destino, 303)


@router.get("/cuenta/salir")
def salir(request: Request, siguiente: str = "/"):
    request.session.pop("uid", None)  # solo la sesión de cliente; la del admin es aparte
    return RedirectResponse(_siguiente(siguiente), 303)


# ---------------------------------------------------------------- mi cuenta
@router.get("/cuenta", response_class=HTMLResponse)
def mi_cuenta(request: Request, ok: int = 0, tab: str = "pedidos", anio: str = "",
              u: Usuario = Depends(requiere_usuario), db=Depends(get_db)):
    pedidos = list(db.scalars(select(Pedido).options(selectinload(Pedido.items))
                              .where(Pedido.usuario_id == u.id).order_by(Pedido.id.desc())))
    from .apartados import apartados_de
    from .caja_cuenta import contexto_caja, es_socio
    socio_caja = es_socio(db, u)
    caja = contexto_caja(db, u, anio) if socio_caja else {"s": None, "socios": []}
    if tab not in ("ahorros", "prestamos") or not socio_caja:
        tab = "pedidos"
    return render(request, "cuenta/mi_cuenta.html", u=u, pedidos=pedidos, apartados=apartados_de(db, u), ok=ok,
                  socio_caja=socio_caja, tab=tab, **caja)


@router.post("/cuenta")
def guardar_cuenta(request: Request, nombre: str = Form(...), telefono: str = Form(""),
                   direccion: str = Form(""), referencias: str = Form(""),
                   u: Usuario = Depends(requiere_usuario), db=Depends(get_db)):
    u = db.merge(u)
    u.nombre = nombre.strip() or u.nombre
    u.telefono = _telefono(telefono) or u.telefono
    u.direccion = direccion.strip()[:250]
    u.referencias = referencias.strip()[:250]
    db.commit()
    return RedirectResponse("/cuenta?ok=1", 303)


@router.get("/cuenta/pedidos/{pid}", response_class=HTMLResponse)
def ver_pedido(request: Request, pid: int, nuevo: int = 0, db=Depends(get_db)):
    """El dueño de la cuenta, un admin o (invitado) el navegador donde se hizo el pedido."""
    u = usuario_actual(request, db)
    p = o404(db.get(Pedido, pid))
    propio = (u and (p.usuario_id == u.id or u.es_admin)) or pid in request.session.get("mis_pedidos", [])
    if not propio:
        if not u:
            return RedirectResponse(f"/cuenta/entrar?siguiente={quote(request.url.path)}", 303)
        raise HTTPException(404)
    from .checkout import instrucciones_transferencia
    return render(request, "cuenta/pedido.html", p=p, nuevo=nuevo, wa=mensaje_whatsapp(p),
                  transferencia=instrucciones_transferencia(db) if p.forma_pago == "transferencia" else "")


def mensaje_whatsapp(p: Pedido) -> str:
    lineas = "\n".join(f"• {i.cantidad} × {i.nombre} ({i.sku}) {pesos(i.precio)}" if i.cantidad > 1
                       else f"• {i.nombre} ({i.sku}) {pesos(i.precio)}" for i in p.items)
    envio = pesos(p.envio) if p.envio else ("gratis" if p.envio_tipo else "por acordar")
    from .marca import marca_actual
    m = marca_actual.get()
    txt = (f"Hola {m.nombre}, hice el pedido *{p.folio}*:\n{lineas}\n\n"
           f"Total: {pesos(p.total)} (envío {envio})\n"
           + (f"Pago: {p.forma_pago_nombre}\n" if p.forma_pago else "")
           + f"Enviar a: {p.direccion_completa or 'por acordar'}"
           + f"\nNombre: {p.nombre} · Tel. {p.telefono}")
    return f"https://wa.me/{m.whatsapp}?text={quote(txt)}"


# ---------------------------------------------------------------- API carrito / pedidos
@router.get("/api/disponibles")
def disponibles(ids: str = "", db=Depends(get_db)):
    """Piezas disponibles de cada producto del carrito (0 = ya no hay)."""
    lista = [int(x) for x in ids.split(",") if x.strip().isdigit()][:50]
    if not lista:
        return {"disponibles": {}, "no_disponibles": []}
    ps = {p.id: p for p in db.scalars(select(Producto).where(Producto.id.in_(lista))).all()}
    ps = {i: p for i, p in ps.items() if catalogo.en_tienda(db, p)}  # tienda con marca propia: solo su catálogo
    disp = {str(i): (ps[i].disponibles if i in ps and ps[i].visible and not ps[i].vendedor_suspendido else 0)
            for i in lista}
    return {"disponibles": disp, "no_disponibles": [i for i in lista if disp[str(i)] == 0]}


# El pedido se crea en el checkout por pasos: ver checkout.py (POST /api/pedidos).
