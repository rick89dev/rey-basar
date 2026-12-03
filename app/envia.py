"""Cotizador de envíos con Envia.com (https://docs.envia.com).

Todo se configura en Admin → Envío y pagos (tabla `ajustes`): token, ambiente, paqueterías,
dirección de origen y el paquete típico de cada categoría. Nada de esto va en el código.
Un producto puede traer su propio peso y medidas (admin y panel de vendedor); si no, se usa
el de su categoría. Se arma una sola caja por pedido y se cotiza cada paquetería en paralelo.
"""
import json
import math
from concurrent.futures import ThreadPoolExecutor

import httpx

from .config import CATEGORIAS
from .db import Ajuste

HOSTS = {"produccion": "https://api.envia.com", "pruebas": "https://api-test.envia.com"}
HOSTS_CONSULTA = {"produccion": "https://queries.envia.com", "pruebas": "https://queries.test.envia.com"}
PAQUETERIAS_DEFECTO = "fedex,dhl,estafeta,paquetexpress"
NOMBRES = {"fedex": "FedEx", "dhl": "DHL", "estafeta": "Estafeta", "paquetexpress": "Paquetexpress",
           "ups": "UPS", "redpack": "Redpack", "sendex": "Sendex", "noventa9minutos": "99 Minutos"}
# Códigos de estado que pide Envia (docs.envia.com/docs/shipping-to-mexico)
CODIGO_ESTADO = {
    "Aguascalientes": "AG", "Baja California": "BC", "Baja California Sur": "BS", "Campeche": "CM",
    "Chiapas": "CS", "Chihuahua": "CH", "Ciudad de México": "CX", "Coahuila": "CO", "Colima": "CL",
    "Durango": "DG", "Estado de México": "EM", "Guanajuato": "GT", "Guerrero": "GR", "Hidalgo": "HG",
    "Jalisco": "JA", "Michoacán": "MI", "Morelos": "MO", "Nayarit": "NA", "Nuevo León": "NL", "Oaxaca": "OA",
    "Puebla": "PU", "Querétaro": "QT", "Quintana Roo": "QR", "San Luis Potosí": "SL", "Sinaloa": "SI",
    "Sonora": "SO", "Tabasco": "TB", "Tamaulipas": "TM", "Tlaxcala": "TL", "Veracruz": "VE", "Yucatán": "YU",
    "Zacatecas": "ZA"}
# Paquete típico por categoría: (kg, largo, ancho, alto en cm). Editable en el admin.
PAQUETES_DEFECTO = {"ropa": (0.5, 30, 25, 5), "juguetes": (1.0, 30, 25, 15), "deportes": (1.5, 40, 30, 15),
                    "alberca": (1.0, 35, 25, 10), "electronicos": (1.0, 30, 20, 12), "otros": (1.0, 30, 25, 15),
                    "demo": (0.5, 30, 25, 5)}
CAMPOS_ORIGEN = (("nombre", "Nombre o negocio"), ("telefono", "Teléfono"), ("email", "Correo"),
                 ("calle", "Calle"), ("numero", "Número"), ("colonia", "Colonia"), ("cp", "Código postal"),
                 ("ciudad", "Ciudad o municipio"), ("entidad", "Estado"), ("referencias", "Referencias"))
OBLIGATORIOS_ORIGEN = ("nombre", "telefono", "calle", "numero", "colonia", "cp", "ciudad", "entidad")


# ---------------------------------------------------------------- ajustes
def _ajuste(db, clave: str, defecto: str = "") -> str:
    a = db.get(Ajuste, clave)
    return a.valor if a and a.valor is not None else defecto


def guardar_ajuste(db, clave: str, valor: str) -> None:
    a = db.get(Ajuste, clave)
    if a is None:
        db.add(Ajuste(clave=clave, valor=valor))
    else:
        a.valor = valor


def token(db) -> str:
    return _ajuste(db, "envia_token").strip()


def ambiente(db) -> str:
    return "pruebas" if _ajuste(db, "envia_ambiente") == "pruebas" else "produccion"


def paqueterias(db) -> list[str]:
    txt = _ajuste(db, "envia_paqueterias", PAQUETERIAS_DEFECTO) or PAQUETERIAS_DEFECTO
    return [x.strip().lower() for x in txt.split(",") if x.strip()][:8]


def origen(db) -> dict:
    try:
        d = json.loads(_ajuste(db, "envia_origen", "{}") or "{}")
    except ValueError:
        d = {}
    return {k: str(d.get(k, "")) for k, _ in CAMPOS_ORIGEN}


def origen_completo(o: dict) -> bool:
    return all(o.get(k) for k in OBLIGATORIOS_ORIGEN) and o["entidad"] in CODIGO_ESTADO


def paquetes(db) -> dict:
    try:
        guardados = json.loads(_ajuste(db, "envia_paquetes", "{}") or "{}")
    except ValueError:
        guardados = {}
    res = {}
    for k, _ in CATEGORIAS:
        v = guardados.get(k) or PAQUETES_DEFECTO.get(k) or PAQUETES_DEFECTO["otros"]
        res[k] = tuple(float(x) for x in v)
    return res


def activo(db) -> bool:
    return bool(token(db)) and origen_completo(origen(db))


# ---------------------------------------------------------------- paquete del pedido
def _num(v) -> float:
    try:
        return max(0.0, float(str(v).replace(",", ".")))
    except (TypeError, ValueError):
        return 0.0


def medidas_desde_form(p, form) -> None:
    """Peso y medidas opcionales del producto (0 = usar el paquete de su categoría)."""
    for campo in ("peso_kg", "largo_cm", "ancho_cm", "alto_cm"):
        setattr(p, campo, round(min(_num(form.get(campo)), 999), 2))


def armar_paquete(db, items: list) -> dict:
    """Una caja para todo el pedido: suma de pesos, el largo y ancho mayores y la suma de altos.
    items = [(producto, cantidad)]"""
    tipicos = paquetes(db)
    peso = largo = ancho = alto = 0.0
    valor = 0.0
    for p, cant in items:
        kg, l, w, h = tipicos.get(p.categoria, tipicos.get("otros", PAQUETES_DEFECTO["otros"]))
        if p.peso_kg:
            kg = p.peso_kg
        if p.largo_cm and p.ancho_cm and p.alto_cm:
            l, w, h = p.largo_cm, p.ancho_cm, p.alto_cm
        peso += kg * cant
        largo, ancho = max(largo, l), max(ancho, w)
        alto += h * cant
        valor += float(p.precio) * cant
    return {"type": "box", "content": "Ropa y artículos de bazar", "amount": 1,
            "weight": round(max(peso, 0.1), 2), "weightUnit": "KG", "lengthUnit": "CM",
            "dimensions": {"length": max(largo, 1), "width": max(ancho, 1), "height": round(min(max(alto, 1), 150), 1)},
            "declaredValue": round(valor, 2)}


# ---------------------------------------------------------------- cotizar
def _direccion_origen(o: dict) -> dict:
    return {"name": o["nombre"], "phone": o["telefono"], "email": o.get("email", ""), "street": o["calle"],
            "number": o["numero"], "district": o["colonia"], "city": o["ciudad"],
            "state": CODIGO_ESTADO.get(o["entidad"], ""), "country": "MX", "postalCode": o["cp"],
            "reference": o.get("referencias", "")}


def _direccion_destino(d: dict) -> dict:
    return {"name": d.get("nombre") or "Cliente", "phone": d.get("telefono") or "", "email": d.get("email") or "",
            "street": d.get("direccion") or "", "district": d.get("colonia") or "", "city": d.get("municipio") or "",
            "state": CODIGO_ESTADO.get(d.get("entidad", ""), ""), "country": "MX", "postalCode": d.get("cp") or ""}


def _cotizar_una(host: str, tk: str, cuerpo: dict) -> tuple[list, str]:
    try:
        r = httpx.post(f"{host}/ship/rate/", json=cuerpo, timeout=15,
                       headers={"Authorization": f"Bearer {tk}", "Content-Type": "application/json"})
    except httpx.HTTPError as e:
        return [], f"sin conexión ({e.__class__.__name__})"
    if r.status_code == 401:
        return [], "token no válido para este ambiente"
    try:
        j = r.json()
    except ValueError:
        return [], f"respuesta inesperada ({r.status_code})"
    if not isinstance(j, dict) or j.get("meta") == "error" or "data" not in j:
        err = j.get("error", {}) if isinstance(j, dict) else {}
        return [], str(err.get("message") or err or j)[:200]
    return j.get("data") or [], ""


def cotizar(db, destino: dict, items: list) -> tuple[list[dict], list[str]]:
    """Opciones de envío ordenadas por tiempo de entrega y luego precio. ([], errores) si no hay ninguna."""
    if not activo(db):
        return [], ["Envia.com no está configurado"]
    tk, amb, o = token(db), ambiente(db), origen(db)
    paquete = armar_paquete(db, items)
    base = {"origin": _direccion_origen(o), "destination": _direccion_destino(destino), "packages": [paquete],
            "settings": {"currency": "MXN"}}
    carriers = paqueterias(db)
    with ThreadPoolExecutor(max_workers=len(carriers) or 1) as ex:
        resultados = list(ex.map(lambda c: (c, *_cotizar_una(HOSTS[amb], tk, {**base, "shipment": {"type": 1, "carrier": c}})),
                                 carriers))
    opciones, errores, vistos = [], [], set()
    for carrier, datos, error in resultados:
        if error:
            errores.append(f"{NOMBRES.get(carrier, carrier)}: {error}")
        for x in datos:
            if not isinstance(x, dict) or x.get("dropOff", 0) not in (0, None) or x.get("totalPrice") is None:
                continue
            clave = f"{x.get('carrier') or carrier}:{x.get('service', '')}"
            if clave in vistos:
                continue
            vistos.add(clave)
            fecha = x.get("deliveryDate") or {}
            dias = fecha.get("dateDifference") if isinstance(fecha, dict) else None
            opciones.append({"id": clave, "carrier": x.get("carrier") or carrier, "servicio": x.get("service", ""),
                             "paqueteria": NOMBRES.get(x.get("carrier") or carrier, (x.get("carrier") or carrier).title()),
                             "descripcion": x.get("serviceDescription") or x.get("service", ""),
                             "estimado": x.get("deliveryEstimate") or "",
                             "dias": int(dias) if isinstance(dias, (int, float)) else None,
                             "precio": math.ceil(float(x["totalPrice"]) * 100) / 100})
    opciones.sort(key=lambda x: (x["dias"] if x["dias"] is not None else 99, x["precio"]))
    return opciones[:8], errores


def probar(db) -> dict:
    """Para el botón "Probar conexión" del admin: paqueterías y servicios habilitados en la cuenta."""
    tk, amb = token(db), ambiente(db)
    if not tk:
        return {"ok": False, "mensaje": "Falta el token."}
    try:
        r = httpx.get(f"{HOSTS_CONSULTA[amb]}/available-carrier/MX/0/1", timeout=15,
                      headers={"Authorization": f"Bearer {tk}"})
    except httpx.HTTPError as e:
        return {"ok": False, "mensaje": f"No hubo conexión con Envia.com ({e.__class__.__name__})."}
    if r.status_code == 401:
        return {"ok": False, "mensaje": f"Envia.com rechazó el token en el ambiente de {amb}. "
                "Revisa que el token sea de ese ambiente."}
    try:
        datos = r.json().get("data") or []
    except (ValueError, AttributeError):
        return {"ok": False, "mensaje": f"Respuesta inesperada de Envia.com ({r.status_code})."}
    lista = []
    for c in datos:
        nombre = c.get("name") or c.get("carrier") or ""
        servicios = [s.get("name") or s.get("service") or "" for s in (c.get("services") or []) if isinstance(s, dict)]
        lista.append((nombre, servicios))
    return {"ok": True, "mensaje": f"Conexión correcta ({amb}).", "paqueterias": lista}
