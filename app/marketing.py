"""
Admin → Marketing: publicaciones para la página de Facebook de ReyBasar.

Nada se publica sin que un admin lo apruebe viendo la imagen final, el texto y los hashtags
(decisión de Ricardo, nov 2026). Las publicaciones nacen de dos lados:
  - la campaña de arranque ("Estamos de regreso" y "Quiero vender"), ya escrita;
  - piezas de la tienda que el admin elige: la imagen sale de sus fotos reales y la IA escribe
    el texto con los datos de la pieza (nunca inventa precio, talla ni estado).

Programar: la guardamos nosotros con su hora y la publica el revisor que corre dentro de la
app cada minuto. No usamos la programación de Facebook para poder cancelar o editar desde
aquí hasta el último momento, y para no depender de sus reglas de fotos programadas.
"""
from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta
from urllib.parse import quote

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from sqlalchemy import func, select
from sqlalchemy.orm import selectinload

from . import config, marketing_ia, marketing_img, meta_publicar
from .admin_extra import solo_admin
from .db import ESTADOS_PUBLICACION, Producto, Publicacion, SessionLocal, Usuario
from .web import get_db, o404, render

router = APIRouter(prefix="/admin/marketing")
MAX_PIEZAS = 4
BASE_HASHTAGS = "#ReyBasar #Cuernavaca #Morelos"
BASE_HASHTAGS_IG = "#ReyBasar #Cuernavaca #Morelos #BazarEnLinea #RopaSeminueva #ModaCircular #CompraVenta #SegundaMano"
REDES = (("fb", "Facebook"), ("ig", "Instagram"))


def _volver(pid: int | None = None, **q) -> RedirectResponse:
    extra = "&".join(f"{k}={quote(str(v))}" for k, v in q.items())
    ruta = f"/admin/marketing/{pid}" if pid else "/admin/marketing"
    return RedirectResponse(ruta + (f"?{extra}" if extra else ""), 303)


def _productos(db, ids: list[int]) -> list[Producto]:
    if not ids:
        return []
    filas = {p.id: p for p in db.scalars(select(Producto).options(selectinload(Producto.fotos))
                                         .where(Producto.id.in_(ids)))}
    return [filas[i] for i in ids if i in filas]


# ── campaña de arranque ──────────────────────────────────────────────────────
# (clave, titulo, encabezado de la imagen, subtitulo, texto, hashtags extra)
# R8 no va aquí: es "lo nuevo de la semana" y se arma con las piezas reales.
CAMPANA = [
    ("R1", "Regreso · El anuncio", "¡ReyBasar está de regreso!",
     "Ropa y juguetes nuevos y seminuevos, ahora con tienda en línea",
     "¡ReyBasar está de regreso!\n\nDespués de una pausa, volvemos con todo y ahora con tienda en línea: "
     "ropa y juguetes nuevos y seminuevos, revisados y a buen precio, aquí en Cuernavaca.\n\n"
     "Gracias a quienes nos siguieron todo este tiempo. Esto apenas empieza.\n\n"
     "Ve lo que ya tenemos: {sitio}", "#EstamosDeRegreso #RopaSeminueva #Juguetes"),
    ("R2", "Regreso · Nuestra historia", "¿Basar con S?", "No es error de ortografía. Te contamos por qué.",
     "¿Basar con S? Sí, lo sabemos. No es error de ortografía.\n\n"
     "ReyBasar nació en 2019 como un proyecto familiar en Cuernavaca. Al elegir el nombre quisimos que "
     "cada persona que lo comenzó estuviera presente con la inicial de su nombre. Por eso la S está ahí, "
     "y es muy especial para nosotros.\n\nLa pandemia nos obligó a pausar, pero hoy volvemos con más ganas.\n\n"
     "Conoce la historia completa: {sitio}/sobre-nosotros", "#NegocioFamiliar #HechoEnCuernavaca"),
    ("R3", "Regreso · Qué vendemos", "¿Qué encuentras en ReyBasar?",
     "Ropa · Juguetes · Electrónicos · Deportes · Alberca y verano",
     "¿Qué encuentras en ReyBasar?\n\n- Ropa para dama, caballero, niñas y niños\n- Juguetes\n- Electrónicos\n"
     "- Deportes y ejercicio\n- Alberca y verano\n\nNuevo y seminuevo, todo revisado y con fotos reales de "
     "cada pieza.\n\nEcha un vistazo: {sitio}", "#RopaSeminueva #Juguetes #ComprasCuernavaca"),
    ("R4", "Regreso · Cómo comprar", "Comprar es así de fácil", "Elige · Agrega al carrito · Te contactamos por WhatsApp",
     "Comprar en ReyBasar es así de fácil:\n\n1. Entra a {sitio} y elige lo que te guste.\n"
     "2. Agrégalo al carrito y envía tu pedido.\n3. Te contactamos por WhatsApp para confirmar y acordar "
     "dónde te lo entregamos.\n\nSin complicaciones y sin quedar con desconocidos.\n\n"
     "¿Dudas? Escríbenos al WhatsApp {telefono}.", "#ComprasEnLinea #ComprasCuernavaca"),
    ("R5", "Regreso · Nuevo y seminuevo", "¿Nuevo o seminuevo?", "Tenemos los dos. Lo que ves en la foto es lo que recibes.",
     "¿Nuevo o seminuevo? En ReyBasar tenemos los dos.\n\nCada pieza dice claramente si es nueva o seminueva, "
     "y las seminuevas las revisamos antes de publicarlas. Si tiene algún detalle, te lo decimos en la "
     "descripción.\n\nLo que ves en la foto es lo que recibes.\n\n{sitio}", "#RopaSeminueva #ModaCircular"),
    ("R6", "Regreso · Entregas", "Somos de aquí y entregamos aquí", "Entregas en Cuernavaca, en el punto que te quede mejor",
     "Somos de aquí y entregamos aquí.\n\nHacemos entregas en Cuernavaca y acordamos contigo el punto de entrega "
     "que te quede mejor. Sin envíos de paquetería ni esperas de semanas.\n\n"
     "Haz tu pedido en {sitio} o escríbenos al WhatsApp {telefono}.", "#ComprasCuernavaca #EntregasLocales"),
    ("R7", "Regreso · La tienda en línea", "Conoce nuestra tienda en línea", "Busca por categoría, filtra nuevo o seminuevo y pide desde tu celular",
     "Te damos un recorrido por nuestra nueva tienda en línea.\n\nBusca por categoría, filtra por nuevo o "
     "seminuevo, mira todas las fotos de cada pieza y arma tu pedido desde el celular.\n\nPruébala tú: {sitio}",
     "#ComprasEnLinea #TiendaEnLinea"),
    ("V1", "Quiero vender · Te compramos", "Lo que ya no usas, conviértelo en dinero hoy", "Te compramos ropa y juguetes en buen estado",
     "¿Tienes ropa o juguetes en buen estado que ya no usas?\n\nTe los compramos y te pagamos al momento. "
     "Sin publicar, sin esperar a que alguien se interese y sin quedar con desconocidos.\n\n"
     "Mándanos fotos y te decimos cuánto te damos: {sitio}/quiero-vender", "#VendeTuRopa #DineroExtra"),
    ("V2", "Quiero vender · ¿Y si lo vendo yo?", "¿Y si lo vendo yo?", "Claro que puedes. Esto es lo que te ahorras con ReyBasar.",
     "Claro que puedes venderlo tú. Pero piensa en lo que te toca:\n\n- Tomar fotos y publicar pieza por pieza\n"
     "- Contestar mil veces \"¿sigue disponible?\"\n- Aguantar el regateo\n- Quedar con desconocidos que a veces "
     "ni llegan\n- Esperar semanas\n\nCon ReyBasar te lo compramos y te pagamos hoy mismo.\n\n{sitio}/quiero-vender",
     "#VendeTuRopa #DineroExtra"),
    ("V3", "Quiero vender · Cómo funciona", "Vender en 3 pasos", "1. Fotos  ·  2. Oferta  ·  3. Dinero",
     "Vender con ReyBasar en 3 pasos:\n\n1. Nos mandas fotos de lo que quieres vender.\n2. Te decimos cuánto te "
     "pagamos.\n3. Nos vemos en Cuernavaca, revisamos las piezas, firmamos un contrato sencillo y te pagamos al "
     "momento.\n\nSi prefieres esperar a que se venda, también lo dejamos a consignación.\n\n"
     "Empieza aquí: {sitio}/quiero-vender", "#VendeTuRopa #Consignacion"),
    ("V4", "Quiero vender · Limpia tu clóset", "Libera espacio y gana dinero", "En el mismo día",
     "Esa ropa que ya no le queda a los niños. Esos juguetes que ya nadie usa. Esa prenda que nunca estrenaste.\n\n"
     "Libera espacio y gana dinero en el mismo día. Nosotros nos encargamos de darle una segunda vida.\n\n"
     "{sitio}/quiero-vender", "#LimpiaTuCloset #VendeTuRopa"),
    ("V5", "Quiero vender · Recordatorio", "Lo que ya no usas vale dinero", "Te compramos ropa y juguetes y te pagamos al momento",
     "Recordatorio: lo que ya no usas vale dinero.\n\nEn ReyBasar te compramos ropa y juguetes en buen estado y "
     "te pagamos al momento, aquí en Cuernavaca.\n\nEscríbenos al WhatsApp {telefono} o entra a {sitio}/quiero-vender",
     "#VendeTuRopa #DineroExtra"),
]


HORA_PROPUESTA = 20   # 8 pm: cuando las familias revisan el celular


def _dias_ocupados(db) -> set:
    dias = set()
    for p in db.scalars(select(Publicacion).where(Publicacion.estado.in_(("borrador", "programada")))):
        if p.fecha:
            dias.add(p.fecha.date())
    return dias


def siguiente_libre(db, ocupados: set | None = None) -> datetime:
    """Primer día desde mañana sin otra publicación por aprobar o programada, a las 8 pm."""
    ocupados = _dias_ocupados(db) if ocupados is None else ocupados
    dia = (datetime.now() + timedelta(days=1)).replace(hour=HORA_PROPUESTA, minute=0, second=0, microsecond=0)
    while dia.date() in ocupados:
        dia += timedelta(days=1)
    ocupados.add(dia.date())
    return dia


def proponer_fechas(db) -> int:
    """Da fecha propuesta, en orden, a las publicaciones por aprobar que no tienen."""
    ocupados = _dias_ocupados(db)
    sin = list(db.scalars(select(Publicacion).where(Publicacion.estado == "borrador",
                                                    Publicacion.propuesta_para.is_(None))
                          .order_by(Publicacion.orden, Publicacion.id)))
    for p in sin:
        p.propuesta_para = siguiente_libre(db, ocupados)
    db.commit()
    return len(sin)


def _telefono() -> str:
    t = "".join(c for c in config.WHATSAPP if c.isdigit())[-10:]
    return f"{t[:3]} {t[3:6]} {t[6:]}" if len(t) == 10 else config.WHATSAPP


def cargar_campana(db) -> int:
    """Crea en borrador las publicaciones de la campaña que todavía no existan."""
    ya = set(db.scalars(select(Publicacion.titulo).where(Publicacion.tipo == "campana")))
    sitio = config.SITIO_URL
    nuevas = 0
    for orden, (_, titulo, enc, sub, texto, tags) in enumerate(CAMPANA):
        if titulo in ya:
            continue
        db.add(Publicacion(tipo="campana", titulo=titulo, encabezado=enc, subtitulo=sub, orden=orden,
                           texto=texto.format(sitio=sitio, telefono=_telefono()),
                           hashtags=f"{BASE_HASHTAGS} {tags}", hashtags_ig=f"{BASE_HASHTAGS_IG} {tags}",
                           imagen=marketing_img.tarjeta(enc, sub)))
        nuevas += 1
    db.commit()
    proponer_fechas(db)
    return nuevas


# ── textos de productos con IA ───────────────────────────────────────────────
REGLAS = """Escribes publicaciones de Facebook para ReyBasar, una tienda en Cuernavaca, México, de ropa y
juguetes NUEVOS y SEMINUEVOS. Las piezas son únicas. Entregamos solo en Cuernavaca, en un punto que
acordamos con el cliente. Pedidos en {sitio} o por WhatsApp al {telefono}.

Te paso los datos reales de 1 a 4 piezas. Devuelve:
- texto: español de México, cálido y directo, de 3 a 6 renglones cortos. Menciona cada pieza con su
  precio exacto y si es nueva o seminueva; la talla solo si viene en los datos. Usa SOLO los datos que
  te paso: prohibido inventar marcas, materiales, medidas, descuentos o promociones. Termina invitando a
  pedirla en el enlace que te paso (o en {sitio} si son varias) y recordando que son piezas únicas.
  Como máximo 2 emojis en todo el texto. No pongas hashtags en el texto.
- hashtags: de 5 a 8 hashtags en español, separados por espacio, relevantes a las piezas. Incluye
  siempre #ReyBasar y #Cuernavaca.
- texto_ig: la misma publicación para Instagram, con los mismos datos y reglas, pero SIN enlaces (en
  Instagram no se pueden abrir): termina con "Link en la bio 👆" y el WhatsApp {telefono}.
- hashtags_ig: de 10 a 15 hashtags en español para Instagram; siempre #ReyBasar y #Cuernavaca."""

ESQUEMA = {"type": "object", "additionalProperties": False, "required": ["texto", "hashtags", "texto_ig", "hashtags_ig"],
           "properties": {"texto": {"type": "string"}, "hashtags": {"type": "string"},
                          "texto_ig": {"type": "string"}, "hashtags_ig": {"type": "string"}}}


# Con métricas (parrilla y retrabajar): además el porqué de la publicación
ESQUEMA_DATOS = {**ESQUEMA, "required": ESQUEMA["required"] + ["fundamento"],
                 "properties": {**ESQUEMA["properties"], "fundamento": {"type": "string"}}}


def con_base(tags: str, limite: int) -> str:
    """Hashtags en un renglón, siempre con #ReyBasar y #Cuernavaca."""
    for base in ("#Cuernavaca", "#ReyBasar"):
        if base.lower() not in (tags or "").lower():
            tags = f"{base} {tags or ''}".strip()
    return " ".join(tags.split())[:limite]


def _datos_pieza(p: Producto) -> dict:
    return {"nombre": p.nombre, "precio": p.precio, "precio_antes": p.precio_antes,
            "estado": "nuevo" if p.condicion == "nuevo" else "seminuevo", "talla": p.talla or None,
            "marca": p.marca or None, "categoria": p.categoria_nombre, "descripcion": p.descripcion[:400],
            "enlace": f"{config.SITIO_URL}/producto/{p.slug}"}


def _texto_plantilla(piezas: list[Producto]) -> tuple[str, str, str, str]:
    """Sin clave de OpenAI (o si falla): un texto sencillo y correcto con los datos reales."""
    sitio = config.SITIO_URL
    renglones = []
    for p in piezas:
        estado = "Nuevo" if p.condicion == "nuevo" else "Seminuevo"
        talla = f" · Talla {p.talla}" if p.talla else ""
        renglones.append(f"{p.nombre} · {estado}{talla} · ${p.precio:,}")
    destino = f"{sitio}/producto/{piezas[0].slug}" if len(piezas) == 1 else sitio
    texto = ("Nuevo en ReyBasar:\n\n" if len(piezas) > 1 else "") + "\n".join(renglones) + \
        f"\n\nSon piezas únicas: cuando se van, se van.\nPíde{'la' if len(piezas) == 1 else 'las'} en {destino} " \
        f"o por WhatsApp al {_telefono()}."
    texto_ig = ("Nuevo en ReyBasar:\n\n" if len(piezas) > 1 else "") + "\n".join(renglones) + \
        f"\n\nSon piezas únicas: cuando se van, se van.\nLink en la bio 👆 o por WhatsApp al {_telefono()}."
    return texto, f"{BASE_HASHTAGS} #RopaSeminueva #ModaCircular", texto_ig, BASE_HASHTAGS_IG


async def texto_ia(piezas: list[Producto]) -> tuple[str, str, str, str]:
    """Texto y hashtags para Facebook y para Instagram, con los datos reales de las piezas."""
    from .claves import openai as clave_openai
    if not clave_openai():
        return _texto_plantilla(piezas)
    try:
        from openai import AsyncOpenAI
        cliente = AsyncOpenAI(api_key=clave_openai(), timeout=45)
        r = await cliente.chat.completions.create(
            model=config.IA_MODELO, temperature=0.7,
            messages=[{"role": "system", "content": REGLAS.format(
                          sitio=config.SITIO_URL, telefono=_telefono())},
                      {"role": "user", "content": json.dumps([_datos_pieza(p) for p in piezas], ensure_ascii=False)}],
            response_format={"type": "json_schema",
                             "json_schema": {"name": "publicacion", "schema": ESQUEMA, "strict": True}})
        d = json.loads(r.choices[0].message.content or "{}")
        texto = (d.get("texto") or "").strip()
        if not texto:
            return _texto_plantilla(piezas)
        return (texto, con_base(d.get("hashtags", ""), 400), (d.get("texto_ig") or "").strip()[:2000],
                con_base(d.get("hashtags_ig", ""), 600))
    except Exception:
        return _texto_plantilla(piezas)


# ── Facebook e Instagram ─────────────────────────────────────────────────────
async def _publicar(db, pub: Publicacion) -> None:
    """Publica en las redes elegidas que falten. Si una falla, al reintentar no se repite la otra."""
    ruta = marketing_img.CARPETA / pub.imagen if pub.imagen else None
    if not ruta or not ruta.exists():
        pub.error = "La publicación no tiene imagen."
        db.commit()
        return
    errores = []
    for red in pub.pendientes:
        try:
            if red == "fb":
                pub.fb_post_id = await meta_publicar.publicar_facebook(db, pub.mensaje, ruta.read_bytes(), ruta.name)
            else:
                # Instagram descarga la imagen de la URL pública de la tienda
                pub.ig_post_id, pub.ig_permalink = await meta_publicar.publicar_instagram(
                    db, pub.caption_ig, f"{config.SITIO_URL.rstrip('/')}{pub.imagen_url}")
        except meta_publicar.ErrorMeta as e:
            errores.append(str(e))
        except Exception as e:  # red, timeout: se queda donde estaba y se ve el error
            errores.append(f"{dict(REDES)[red]}: no se pudo conectar ({type(e).__name__})")
        db.commit()
    pub.error = " · ".join(errores)[:400]
    if not pub.pendientes:
        pub.estado, pub.publicada_en = "publicada", pub.publicada_en or datetime.now()
    db.commit()


async def revisar_programadas() -> int:
    """Publica las programadas cuya hora ya llegó. Lo llama el bucle de fondo cada minuto."""
    hechas = 0
    with SessionLocal() as db:
        pendientes = list(db.scalars(select(Publicacion).where(
            Publicacion.estado == "programada", Publicacion.programada_para <= datetime.now(),
            Publicacion.error == "")))
        for pub in pendientes:
            await _publicar(db, pub)
            hechas += pub.estado == "publicada"
    return hechas


async def bucle_programadas() -> None:
    while True:
        try:
            await revisar_programadas()
        except Exception:
            pass
        await asyncio.sleep(60)


# ── pantallas ────────────────────────────────────────────────────────────────
SEMANAS = 4
DIAS = ["Lun", "Mar", "Mié", "Jue", "Vie", "Sáb", "Dom"]


@router.get("", response_class=HTMLResponse)
def lista(request: Request, estado: str = "", ok: str = "", semana: int = 0, yo: Usuario = Depends(solo_admin),
          db=Depends(get_db)):
    if estado not in dict(ESTADOS_PUBLICACION):
        return calendario(request, ok, semana, db)
    orden = {"borrador": (Publicacion.orden, Publicacion.id), "programada": (Publicacion.programada_para,),
             "publicada": (Publicacion.publicada_en.desc(),), "descartada": (Publicacion.id.desc(),)}[estado]
    pubs = list(db.scalars(select(Publicacion).where(Publicacion.estado == estado).order_by(*orden)))
    conteo = dict(db.execute(select(Publicacion.estado, func.count()).group_by(Publicacion.estado)).all())
    campana_cargada = db.scalar(select(func.count()).where(Publicacion.tipo == "campana")) or 0
    return render(request, "admin/marketing.html", pubs=pubs, estado=estado, estados=ESTADOS_PUBLICACION,
                  conteo=conteo, ok=ok, campana_cargada=campana_cargada, total_campana=len(CAMPANA),
                  fb_listo=meta_publicar.listo(db))


def _planeando(db) -> bool:
    """La IA está planeando (se considera atorada después de 10 minutos)."""
    from .envia import _ajuste
    marca = _ajuste(db, "mk_planeando")
    try:
        return bool(marca) and datetime.now() - datetime.fromisoformat(marca) < timedelta(minutes=10)
    except ValueError:
        return False


def calendario(request: Request, ok: str, semana: int, db):
    hoy = datetime.now().date()
    inicio = hoy - timedelta(days=hoy.weekday()) + timedelta(weeks=max(min(semana, 52), -52))
    fin = inicio + timedelta(weeks=SEMANAS)
    por_dia: dict = {}
    sin_fecha = []
    for p in db.scalars(select(Publicacion).where(Publicacion.estado.in_(("borrador", "programada", "publicada")))
                        .order_by(Publicacion.orden, Publicacion.id)):
        f = p.fecha
        if f is None:
            if p.estado == "borrador":
                sin_fecha.append(p)
        elif inicio <= f.date() < fin:
            por_dia.setdefault(f.date(), []).append(p)
    for lista_dia in por_dia.values():
        lista_dia.sort(key=lambda p: p.fecha)
    semanas = [[inicio + timedelta(days=7 * s + d) for d in range(7)] for s in range(SEMANAS)]
    conteo = dict(db.execute(select(Publicacion.estado, func.count()).group_by(Publicacion.estado)).all())
    campana_cargada = db.scalar(select(func.count()).where(Publicacion.tipo == "campana")) or 0
    from .envia import _ajuste
    return render(request, "admin/marketing_calendario.html", semanas=semanas, por_dia=por_dia, sin_fecha=sin_fecha,
                  primer_libre=_primer_dia_libre(db), en_stock=len(_piezas_para_semana(db, 99)),
                  dias_parrilla=DIAS_PARRILLA,
                  publicos=marketing_ia.PUBLICOS, objetivos=marketing_ia.OBJETIVOS,
                  mk_publico=_ajuste(db, "mk_publico") or "compradores", mk_objetivo=_ajuste(db, "mk_objetivo") or "vender",
                  mk_por_dia=_ajuste(db, "mk_por_dia") or "2",
                  mk_horas=(_ajuste(db, "mk_horas") or ",".join(marketing_ia.HORAS_DEFECTO)).split(","),
                  mk_horas_ia=_ajuste(db, "mk_horas") == "" and _ajuste(db, "mk_por_dia") != "",
                  mk_planeando=_planeando(db), mk_plan_error=_ajuste(db, "mk_plan_error"),
                  mk_recomendacion=_ajuste(db, "mk_recomendacion"),
                  hoy=hoy, semana=semana, dias=DIAS, estados=ESTADOS_PUBLICACION, conteo=conteo, ok=ok,
                  campana_cargada=campana_cargada, total_campana=len(CAMPANA),
                  fb_listo=meta_publicar.listo(db))


# ── datos que usa la IA (descargables) ───────────────────────────────────────
@router.get("/datos.md")
def datos_md(yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    from . import marketing_datos
    f = marketing_datos.foto(db, forzar=True)
    return FileResponse(marketing_datos.CARPETA / f"{f['nombre']}.md", media_type="text/markdown; charset=utf-8",
                        filename=f"{f['nombre']}.md")


@router.get("/datos.json")
def datos_json(yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    from . import marketing_datos
    f = marketing_datos.foto(db, forzar=True)
    return FileResponse(marketing_datos.CARPETA / f"{f['nombre']}.json", media_type="application/json",
                        filename=f"{f['nombre']}.json")


@router.get("/datos/{archivo}")
def datos_guardados(archivo: str, yo: Usuario = Depends(solo_admin)):
    from . import marketing_datos
    f = marketing_datos.archivo(archivo)
    if not f:
        raise HTTPException(404)
    return FileResponse(f, media_type="text/markdown; charset=utf-8" if archivo.endswith(".md") else "application/json",
                        filename=archivo)


@router.post("/proponer")
def proponer(yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    proponer_fechas(db)
    return _volver()


def _mover(pub: Publicacion, nueva: datetime) -> str:
    """Cambia la fecha de una por aprobar o programada. Devuelve el error o ''."""
    if pub.estado not in ("borrador", "programada"):
        return "Las publicaciones ya publicadas no se mueven."
    if nueva <= datetime.now():
        return "Esa fecha ya pasó: elige una más adelante."
    if pub.estado == "programada":
        pub.programada_para, pub.error = nueva, ""
    else:
        pub.propuesta_para = nueva
    return ""


@router.post("/{pid}/mover")
def mover(pid: int, dia: str = Form(""), yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    """Arrastrar en el calendario: cambia el día y conserva la hora."""
    pub = o404(db.get(Publicacion, pid))
    try:
        d = datetime.strptime(dia, "%Y-%m-%d")
    except ValueError:
        return JSONResponse({"error": "Día inválido."}, 400)
    actual = pub.fecha or d.replace(hour=HORA_PROPUESTA)
    error = _mover(pub, d.replace(hour=actual.hour, minute=actual.minute))
    if error:
        return JSONResponse({"error": error}, 400)
    db.commit()
    f = pub.fecha
    return {"ok": True, "fecha": f.strftime("%Y-%m-%d %H:%M"), "hora": f.strftime("%H:%M")}


@router.post("/{pid}/intercambiar")
def intercambiar(pid: int, con: int = Form(0), yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    """Soltar una publicacion encima de otra: intercambian dia y hora (sirve para decidir cual va
    a las 2 pm y cual a las 8 pm el mismo dia)."""
    a, b = o404(db.get(Publicacion, pid)), o404(db.get(Publicacion, con))
    fa, fb = a.fecha, b.fecha
    if not (fa and fb) or a.id == b.id:
        return JSONResponse({"error": "Las dos publicaciones necesitan fecha."}, 400)
    error = _mover(a, fb) or _mover(b, fa)
    if error:
        db.rollback()
        return JSONResponse({"error": error}, 400)
    db.commit()
    return {"ok": True, "a": {"dia": a.fecha.date().isoformat(), "hora": a.fecha.strftime("%H:%M")},
            "b": {"dia": b.fecha.date().isoformat(), "hora": b.fecha.strftime("%H:%M")}}


@router.post("/{pid}/fecha")
def fecha(pid: int, cuando: str = Form(""), yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    """Desde el detalle: día y hora exactos de la propuesta (o de la programada)."""
    pub = o404(db.get(Publicacion, pid))
    try:
        error = _mover(pub, datetime.fromisoformat(cuando))
    except ValueError:
        error = "Elige día y hora."
    if error:
        return _volver(pid, error=error)
    db.commit()
    return _volver(pid, ok="fecha")


HORA_PRODUCTO, HORA_TEMA = 14, HORA_PROPUESTA
DIAS_PARRILLA = 3   # Ricardo prefiere revisar de 3 en 3 dias (nov 2026)


def _primer_dia_libre(db):
    ocupados = _dias_ocupados(db)
    dia = (datetime.now() + timedelta(days=1)).date()
    while dia in ocupados:
        dia += timedelta(days=1)
    return dia


def _piezas_para_semana(db, cuantas: int) -> list[Producto]:
    """En stock, primero las nunca publicadas ni propuestas; luego las que llevan mas tiempo sin salir."""
    ultima: dict[int, datetime] = {}
    for pub in db.scalars(select(Publicacion).where(Publicacion.tipo == "producto",
                                                    Publicacion.estado != "descartada")):
        fecha = pub.fecha or pub.creado
        for i in pub.ids_productos:
            if i not in ultima or fecha > ultima[i]:
                ultima[i] = fecha
    piezas = [p for p in db.scalars(select(Producto).options(selectinload(Producto.fotos))
                                    .where(Producto.visible.is_(True), Producto.vendido.is_(False)))
              if p.disponibles > 0 and p.fotos]
    piezas.sort(key=lambda p: (p.id in ultima, ultima.get(p.id, datetime.min), -p.id))
    return piezas[:cuantas]


def _segmento(db, publico: str, objetivo: str, permitir_mezcla: bool = True) -> tuple[str, str]:
    """Valida y recuerda la última elección (para que el formulario la proponga la próxima vez)."""
    from .envia import guardar_ajuste
    validos = marketing_ia.PUBLICOS if permitir_mezcla else marketing_ia.PUBLICO_REGLA
    publico = publico if publico in validos else "compradores"
    objetivo = objetivo if objetivo in marketing_ia.OBJETIVOS else "vender"
    guardar_ajuste(db, "mk_publico", publico)
    guardar_ajuste(db, "mk_objetivo", objetivo)
    return publico, objetivo


@router.post("/parrilla")
async def parrilla(inicio: str = Form(""), dias_n: int = Form(DIAS_PARRILLA), por_dia: str = Form("2"),
                   horas_ia: str = Form(""), hora1: str = Form("14:00"), hora2: str = Form("20:00"), hora3: str = Form("11:00"),
                   publico: str = Form("compradores"), objetivo: str = Form("vender"),
                   yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    """Planea N días: cuántas publicaciones por día, a qué horas y de qué (piezas o temas), con las métricas."""
    from .claves import openai as clave_openai
    from .envia import guardar_ajuste
    try:
        primero = datetime.strptime(inicio, "%Y-%m-%d").date()
    except ValueError:
        primero = _primer_dia_libre(db)
    if primero <= datetime.now().date():
        primero = (datetime.now() + timedelta(days=1)).date()
    dias = [primero + timedelta(days=i) for i in range(max(1, min(dias_n, 7)))]
    n = int(por_dia) if por_dia in ("1", "2", "3") else None          # None = que la IA recomiende
    horas = None if horas_ia or n is None else [h for h in (hora1, hora2, hora3)[:n] if h]
    publico, objetivo = _segmento(db, publico, objetivo)
    guardar_ajuste(db, "mk_por_dia", por_dia)
    guardar_ajuste(db, "mk_horas", "" if horas_ia or n is None else ",".join((hora1, hora2, hora3)))
    if not clave_openai():
        db.commit()
        return _volver(error="Falta la clave de OpenAI (Configuración › Menciones en IA).")
    recientes = [t for (t,) in db.execute(select(Publicacion.titulo).order_by(Publicacion.id.desc()).limit(30))]
    guardar_ajuste(db, "mk_planeando", datetime.now().isoformat(timespec="minutes"))
    guardar_ajuste(db, "mk_plan_error", "")
    db.commit()
    marketing_ia.en_segundo_plano(marketing_ia.parrilla_sync, dias, recientes, publico, objetivo, n, horas)
    semana = (primero - (datetime.now().date() - timedelta(days=datetime.now().weekday()))).days // 7
    return _volver(ok="parrilla", semana=max(semana, 0))


@router.post("/idea")
async def idea(idea: str = Form(""), publico: str = Form("compradores"), objetivo: str = Form("vender"),
               yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    """Una idea suelta del admin -> la IA arma la publicacion completa en segundo plano."""
    idea = idea.strip()[:1000]
    if not idea:
        return _volver()
    publico, objetivo = _segmento(db, publico, objetivo, permitir_mezcla=False)
    pub = Publicacion(tipo="concepto", titulo=f"Nueva idea: {idea}"[:120], indicacion=idea,
                      propuesta_para=siguiente_libre(db), trabajando=True, publico=publico, objetivo=objetivo)
    db.add(pub)
    db.commit()
    marketing_ia.en_segundo_plano(marketing_ia.retrabajar_sync, pub.id, idea)
    return _volver(pub.id, ok="trabajando")


@router.post("/{pid}/retrabajar")
async def retrabajar(pid: int, indicacion: str = Form(""), publico: str = Form(""), objetivo: str = Form(""),
                     yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    pub = o404(db.get(Publicacion, pid))
    if pub.trabajando or not _editable(pub):
        return _volver(pid)
    if publico in marketing_ia.PUBLICO_REGLA:
        pub.publico = publico
    if objetivo in marketing_ia.OBJETIVOS:
        pub.objetivo = objetivo
    indicacion = indicacion.strip()[:1000]
    pub.indicacion, pub.trabajando, pub.error_ia = indicacion, True, ""
    db.commit()
    if pub.tipo == "producto":
        datos = [_datos_pieza(p) for p in _productos(db, pub.ids_productos)]
        marketing_ia.en_segundo_plano(marketing_ia.texto_con_indicacion_sync, pid, indicacion, datos)
    else:
        marketing_ia.en_segundo_plano(marketing_ia.retrabajar_sync, pid, indicacion)
    return _volver(pid, ok="trabajando")


@router.post("/campana")
def campana(yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    n = cargar_campana(db)
    return _volver(ok=f"campana:{n}")


@router.get("/nueva", response_class=HTMLResponse)
def nueva(request: Request, yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    piezas = [p for p in db.scalars(select(Producto).options(selectinload(Producto.fotos))
                                    .where(Producto.visible.is_(True), Producto.vendido.is_(False))
                                    .order_by(Producto.creado.desc())) if p.disponibles > 0]
    publicadas = {}
    for pub in db.scalars(select(Publicacion).where(Publicacion.tipo == "producto",
                                                    Publicacion.estado.in_(("publicada", "programada")))):
        for i in pub.ids_productos:
            fecha = pub.publicada_en or pub.programada_para
            if fecha and (i not in publicadas or fecha > publicadas[i]):
                publicadas[i] = fecha
    return render(request, "admin/marketing_nueva.html", piezas=piezas, publicadas=publicadas,
                  max_piezas=MAX_PIEZAS, error="")


@router.post("/nueva")
async def crear(request: Request, yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    form = await request.form()
    ids = [int(x) for x in form.getlist("pieza") if str(x).isdigit()][:MAX_PIEZAS]
    piezas = _productos(db, ids)
    if not piezas:
        return RedirectResponse("/admin/marketing/nueva", 303)
    titulo = (form.get("titulo") or "").strip()[:60] or "Lo nuevo en ReyBasar"
    imagen = marketing_img.producto(piezas[0]) if len(piezas) == 1 else marketing_img.varios(piezas, titulo)
    texto, tags, texto_ig, tags_ig = await texto_ia(piezas)
    nombre = piezas[0].nombre if len(piezas) == 1 else f"{titulo} ({len(piezas)} piezas)"
    pub = Publicacion(tipo="producto", titulo=nombre[:120], encabezado=titulo if len(piezas) > 1 else "",
                      productos=",".join(str(p.id) for p in piezas), texto=texto, hashtags=tags[:400],
                      texto_ig=texto_ig, hashtags_ig=tags_ig,
                      imagen=imagen, orden=-1, propuesta_para=siguiente_libre(db))
    db.add(pub)
    db.commit()
    return _volver(pub.id, ok="creada")


@router.get("/{pid}", response_class=HTMLResponse)
def ver(request: Request, pid: int, ok: str = "", yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    pub = o404(db.get(Publicacion, pid))
    sugerida = pub.propuesta_para
    if not sugerida or sugerida <= datetime.now():
        sugerida = datetime.now().replace(hour=HORA_PROPUESTA, minute=0, second=0, microsecond=0)
        if sugerida <= datetime.now() + timedelta(minutes=15):
            sugerida += timedelta(days=1)
    return render(request, "admin/marketing_ver.html", pub=pub, piezas=_productos(db, pub.ids_productos),
                  ok=ok, sugerida=sugerida, fb_listo=meta_publicar.listo(db), redes=REDES,
                  publicos=marketing_ia.PUBLICOS, objetivos=marketing_ia.OBJETIVOS)


def _editable(pub: Publicacion) -> bool:
    return pub.estado in ("borrador", "programada", "descartada")


@router.post("/{pid}/guardar")
async def guardar(pid: int, request: Request, yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    pub = o404(db.get(Publicacion, pid))
    f = await request.form()
    if _editable(pub):
        redes = [r for r, _ in REDES if f.get(f"red_{r}")]
        if not redes:
            return _volver(pid, error="Elige al menos una red: Facebook o Instagram.")
        pub.texto, pub.hashtags = str(f.get("texto", "")).strip()[:5000], " ".join(str(f.get("hashtags", "")).split())[:400]
        pub.texto_ig = str(f.get("texto_ig", "")).strip()[:2000]
        pub.hashtags_ig = " ".join(str(f.get("hashtags_ig", "")).split())[:600]
        pub.redes = ",".join(redes)
        db.commit()
    return _volver(pid, ok="guardada")


@router.post("/{pid}/texto")
async def rehacer_texto(pid: int, yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    pub = o404(db.get(Publicacion, pid))
    piezas = _productos(db, pub.ids_productos)
    if _editable(pub) and piezas:
        pub.texto, pub.hashtags, pub.texto_ig, pub.hashtags_ig = await texto_ia(piezas)
        db.commit()
    return _volver(pid, ok="texto")


@router.post("/{pid}/imagen")
def rehacer_imagen(pid: int, encabezado: str = Form(""), subtitulo: str = Form(""),
                   yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    pub = o404(db.get(Publicacion, pid))
    if not _editable(pub):
        return _volver(pid)
    anterior = pub.imagen
    if pub.tipo == "campana":
        pub.encabezado, pub.subtitulo = encabezado.strip()[:160] or pub.encabezado, subtitulo.strip()[:200]
        pub.imagen = marketing_img.tarjeta(pub.encabezado, pub.subtitulo)
    else:
        piezas = _productos(db, pub.ids_productos)
        if not piezas:
            return _volver(pid)
        titulo = encabezado.strip()[:60] or pub.encabezado or "Lo nuevo en ReyBasar"
        pub.encabezado = titulo if len(piezas) > 1 else ""
        pub.imagen = marketing_img.producto(piezas[0]) if len(piezas) == 1 else marketing_img.varios(piezas, titulo)
    db.commit()
    marketing_img.borrar(anterior)
    return _volver(pid, ok="imagen")


@router.post("/{pid}/publicar")
async def publicar(pid: int, yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    pub = o404(db.get(Publicacion, pid))
    if pub.estado in ("borrador", "programada", "descartada") and not pub.trabajando:
        pub.aprobada_por = yo.primer_nombre
        await _publicar(db, pub)
    return _volver(pid, ok="publicada" if pub.estado == "publicada" else "")


@router.post("/{pid}/programar")
def programar(pid: int, cuando: str = Form(""), yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    pub = o404(db.get(Publicacion, pid))
    try:
        fecha = datetime.fromisoformat(cuando)
    except ValueError:
        return _volver(pid, error="Elige día y hora.")
    if fecha <= datetime.now():
        return _volver(pid, error="Esa hora ya pasó: elige una más adelante.")
    if pub.estado in ("borrador", "programada", "descartada") and not pub.trabajando:
        pub.estado, pub.programada_para, pub.error, pub.aprobada_por = "programada", fecha, "", yo.primer_nombre
        db.commit()
    return _volver(pid, ok="programada")


@router.post("/{pid}/cancelar")
def cancelar(pid: int, yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    """Programada o descartada → vuelve a Por aprobar."""
    pub = o404(db.get(Publicacion, pid))
    if pub.estado in ("programada", "descartada"):
        if pub.estado == "programada" and pub.programada_para and pub.programada_para > datetime.now():
            pub.propuesta_para = pub.programada_para   # conserva el día que ya tenía
        pub.estado, pub.programada_para, pub.error = "borrador", None, ""
        db.commit()
    return _volver(pid)


@router.post("/{pid}/descartar")
def descartar(pid: int, yo: Usuario = Depends(solo_admin), db=Depends(get_db)):
    pub = o404(db.get(Publicacion, pid))
    if pub.estado in ("borrador", "programada"):
        pub.estado, pub.programada_para = "descartada", None
        db.commit()
    return _volver()
