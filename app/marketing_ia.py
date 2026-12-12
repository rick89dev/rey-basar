"""
Conceptos de publicidad con IA para Admin -> Marketing.

Dos pasos, a proposito separados:
  1. Un modelo de texto piensa el concepto (titulo, subtitulo, texto, hashtags y la escena) a partir
     de lo que ya hay y de la indicacion del admin.
  2. Un modelo de imagen pinta SOLO la escena, sin letras: los modelos de imagen todavia escriben
     mal. Las letras, el logo y el sitio los pone marketing_img.concepto() con la tipografia de la marca.

Si la indicacion solo pide cambios de texto, se reusa la escena anterior: no se paga otra imagen
ni se esperan 1-2 minutos por nada.

Corre en segundo plano (una tarea asyncio; el servicio tiene un solo worker): la pagina muestra
"La IA esta trabajando" y se actualiza sola.
"""
from __future__ import annotations

import asyncio
import base64
import json
import re
from io import BytesIO

from PIL import Image

from . import config, marketing_img
from .db import Publicacion, SessionLocal

MODELOS_IMAGEN = ("gpt-image-2", "gpt-image-1.5", "gpt-image-1")
LLAMADAS = ("reybasar.mx", "reybasar.mx/quiero-vender")

ESTILO_ESCENA = ("Photorealistic lifestyle photograph, natural warm daylight, 35mm lens, shallow depth of field, "
                 "bright and cheerful, a modest Mexican family home or a street in Cuernavaca. Absolutely no text, "
                 "letters, numbers, logos or brand names anywhere in the image. No recognizable faces. Leave calm "
                 "empty space for a headline in the {zona}.")

REGLAS = """Eres el director creativo de Rey Basar, bazar en linea familiar de Cuernavaca, Morelos, con articulos
NUEVOS y SEMINUEVOS (ropa, zapatos, juguetes, electronicos y mas), revisados y con fotos reales. Envio gratis en
Cuernavaca y $200 al resto de Mexico; pago contra entrega o transferencia. Tambien vende por la gente: le compra lo
que ya no usa, lo recibe a consignacion o le abre su espacio como vendedor del marketplace.
Pedidos en https://reybasar.mx o por WhatsApp al {telefono}. Venderle a Rey Basar: https://reybasar.mx/quiero-vender.

Haces publicaciones que detienen el scroll, como la mejor publicidad: UNA sola idea grande, que la persona se
sienta identificada, con un tono mitad serio (confiable en lo importante) y mitad divertido, y un toque local.
Habla del cliente, no de nosotros. Nunca menciones regateo ni negociar precio, ni prometas cambios o devoluciones.

Decides CON NUMEROS: si te paso las metricas de Rey Basar, como les fue a nuestras publicaciones, el documento de
contexto y la guia de marketing, aplicalos. Si los datos muestran que temas, formatos o llamadas funcionan, siguelos;
si algo no funciona, no lo repitas. Con pocos datos, dilo y prueba algo distinto para aprender.

Reglas que no se rompen:
- Nada de marcas, logotipos ni personajes con derechos (Disney, Marvel, etc.), ni en el texto ni en la escena.
- Prohibido inventar precios, descuentos, promociones, fechas, sucursales o servicios que no esten arriba.
- La escena no lleva caras reconocibles: manos, objetos, espacios, personas de espaldas o recortadas.
- Espanol de Mexico, cercano y sin groserias. Maximo 2 emojis en el texto.

Devuelve:
- titulo: la frase grande de la imagen, maximo 7 palabras.
- destacado: la parte final del titulo que va en dorado (copiada tal cual del titulo) o "".
- subtitulo: una frase de apoyo para la imagen, maximo 18 palabras.
- llamada: "reybasar.mx" si invita a comprar o "reybasar.mx/quiero-vender" si invita a vender.
- texto_arriba: true si el titulo va arriba de la imagen, false si va abajo.
- cambiar_escena: true si hace falta una escena nueva (no hay escena, o la indicacion pide cambiar lo
  que se ve); false si basta con cambiar textos.
- escena: descripcion EN INGLES de la foto (que se ve, donde, luz, composicion), sin texto en la imagen.
- texto: la publicacion para Facebook, de 3 a 7 renglones cortos, que termine con la llamada a la accion
  y el enlace completo con https:// (https://reybasar.mx o https://reybasar.mx/quiero-vender). Sin hashtags.
- hashtags: de 5 a 8 en espanol separados por espacio; siempre #ReyBasar y #Cuernavaca.
- texto_ig: la misma publicacion para Instagram, SIN enlaces (ahi no se pueden abrir): termina con la
  llamada a la accion y "Link en la bio 👆". Sin hashtags.
- hashtags_ig: de 10 a 15 en espanol para Instagram; siempre #ReyBasar y #Cuernavaca.
- fundamento: 2 a 4 frases en espanol que expliquen POR QUE esta publicacion, citando numeros concretos de las
  metricas que te pase y que metrica busca mover. Si no hay datos suficientes, dilo asi. Nunca inventes numeros."""

ESQUEMA = {"type": "object", "additionalProperties": False,
           "required": ["titulo", "destacado", "subtitulo", "llamada", "texto_arriba", "cambiar_escena",
                        "escena", "texto", "hashtags", "texto_ig", "hashtags_ig", "fundamento"],
           "properties": {"titulo": {"type": "string"}, "destacado": {"type": "string"},
                          "subtitulo": {"type": "string"}, "llamada": {"type": "string", "enum": list(LLAMADAS)},
                          "texto_arriba": {"type": "boolean"}, "cambiar_escena": {"type": "boolean"},
                          "escena": {"type": "string"}, "texto": {"type": "string"},
                          "hashtags": {"type": "string"}, "texto_ig": {"type": "string"},
                          "hashtags_ig": {"type": "string"}, "fundamento": {"type": "string"}}}


class SinClave(Exception):
    pass


def _explicar(e):
    from .ia import explicar
    return explicar(e)


def _cliente():
    from .claves import openai as clave_openai
    if not clave_openai():
        raise SinClave("Falta la clave de OpenAI (Admin › Configuración › Menciones en IA).")
    from openai import OpenAI
    return OpenAI(api_key=clave_openai(), timeout=240, max_retries=4)


def _telefono() -> str:
    t = "".join(c for c in config.WHATSAPP if c.isdigit())[-10:]
    return f"{t[:3]} {t[3:6]} {t[6:]}" if len(t) == 10 else config.WHATSAPP


def _sistema(base: str, datos: str = "", segmento: str = "") -> str:
    return (base + ("\n\nA QUIEN LE HABLAS Y PARA QUE (obligatorio):\n" + segmento if segmento else "")
            + ("\n\n" + datos if datos else ""))


def pensar_concepto(actual: dict, indicacion: str, datos: str = "", segmento: str = "") -> dict:
    """Modelo de texto: devuelve el concepto nuevo (dict con las llaves de ESQUEMA)."""
    cliente = _cliente()
    pedido = {"publicacion_actual": actual, "indicacion_del_dueno": indicacion.strip() or "(ninguna: mejoralo)"}
    r = cliente.chat.completions.create(
        model=config.IA_MODELO, temperature=0.8,
        messages=[{"role": "system", "content": _sistema(REGLAS.format(telefono=_telefono()), datos, segmento)},
                  {"role": "user", "content": json.dumps(pedido, ensure_ascii=False)}],
        response_format={"type": "json_schema", "json_schema": {"name": "concepto", "schema": ESQUEMA, "strict": True}})
    c = json.loads(r.choices[0].message.content or "{}")
    c["titulo"] = (c.get("titulo") or "").strip()[:120]
    c["destacado"] = c.get("destacado", "").strip() if c.get("destacado", "").strip() in c["titulo"] else ""
    from .marketing import con_base
    c["hashtags"] = con_base(c.get("hashtags", ""), 400)
    c["hashtags_ig"] = con_base(c.get("hashtags_ig", ""), 600)
    c["texto_ig"] = (c.get("texto_ig") or "").strip()[:2000]
    c["fundamento"] = (c.get("fundamento") or "").strip()[:1500]
    if c.get("llamada") not in LLAMADAS:
        c["llamada"] = LLAMADAS[0]
    return c


def pintar_escena(descripcion: str, texto_arriba: bool) -> Image.Image:
    """Modelo de imagen: solo la escena, sin letras. Prueba modelos del mas nuevo al mas viejo."""
    cliente = _cliente()
    prompt = descripcion.strip() + " " + ESTILO_ESCENA.format(zona="upper half" if texto_arriba else "lower third")
    ultimo = None
    for modelo in MODELOS_IMAGEN:
        try:
            r = cliente.images.generate(model=modelo, prompt=prompt, size="1024x1536", quality="medium", n=1)
            return Image.open(BytesIO(base64.b64decode(r.data[0].b64_json))).convert("RGB")
        except Exception as e:   # modelo no disponible para la cuenta: siguiente
            ultimo = e
    raise RuntimeError(f"No se pudo crear la escena: {str(ultimo)[:200]}")


def _actual(pub: Publicacion) -> dict:
    return {"tipo": pub.tipo, "titulo_imagen": pub.encabezado, "subtitulo_imagen": pub.subtitulo,
            "texto": pub.texto, "hashtags": pub.hashtags, "texto_instagram": pub.texto_instagram, "escena": pub.escena or "(no tiene escena todavia)"}


def _guardar_escena(escena: Image.Image) -> str:
    """Guarda la escena sin texto para poder recomponer sin pagar otra."""
    import uuid
    marketing_img.CARPETA.mkdir(parents=True, exist_ok=True)
    nombre = f"escena-{uuid.uuid4().hex[:16]}.jpg"
    escena.save(marketing_img.CARPETA / nombre, "JPEG", quality=92)
    return nombre


def retrabajar_sync(pid: int, indicacion: str) -> None:
    """El trabajo completo (bloqueante). Deja la publicacion en tipo 'concepto'."""
    with SessionLocal() as db:
        pub = db.get(Publicacion, pid)
        if not pub:
            return
        try:
            datos, foto = _datos(db, "texto")
            c = pensar_concepto(_actual(pub), indicacion, datos, regla_segmento(pub.publico, pub.objetivo))
            escena_vieja = marketing_img.CARPETA / pub.escena_archivo if pub.escena_archivo else None
            necesita = c["cambiar_escena"] or not (escena_vieja and escena_vieja.exists())
            if necesita:
                escena = pintar_escena(c["escena"], c["texto_arriba"])
                nueva_escena = _guardar_escena(escena)
            else:
                escena = Image.open(escena_vieja).convert("RGB")
                nueva_escena = pub.escena_archivo
            imagen = marketing_img.concepto(escena, c["titulo"], c["destacado"], c["subtitulo"],
                                            c["llamada"], c["texto_arriba"])
            anteriores = [pub.imagen] + ([pub.escena_archivo] if nueva_escena != pub.escena_archivo else [])
            pub.tipo, pub.imagen, pub.escena_archivo = "concepto", imagen, nueva_escena
            pub.encabezado, pub.destacado, pub.subtitulo = c["titulo"][:160], c["destacado"][:160], c["subtitulo"][:200]
            pub.llamada, pub.texto_arriba = c["llamada"], bool(c["texto_arriba"])
            pub.escena = c["escena"][:4000] if necesita else pub.escena
            pub.texto, pub.hashtags = c["texto"].strip()[:5000], c["hashtags"]
            pub.texto_ig, pub.hashtags_ig = c["texto_ig"], c["hashtags_ig"]
            pub.fundamento = _fundamento(pub.fundamento, c["fundamento"])
            pub.datos_usados = foto
            if pub.titulo.startswith(("Nueva idea", "Prueba IA")) or not pub.titulo:
                pub.titulo = c["titulo"][:120]
            pub.error_ia = ""
            for a in anteriores:
                marketing_img.borrar(a)
        except Exception as e:
            pub.error_ia = (str(e) if isinstance(e, (SinClave, RuntimeError)) else
                            (_explicar(e) or f"La IA no pudo terminar ({type(e).__name__}). Intenta de nuevo."))[:300]
        finally:
            pub.trabajando = False
            db.commit()


def texto_con_indicacion_sync(pid: int, indicacion: str, piezas_datos: list[dict]) -> None:
    """Publicaciones de productos: solo el texto, con la indicacion; la imagen (fotos reales) no se toca."""
    with SessionLocal() as db:
        pub = db.get(Publicacion, pid)
        if not pub:
            return
        try:
            cliente = _cliente()
            from .marketing import ESQUEMA_DATOS as ESQ_TEXTO, REGLAS as REGLAS_TEXTO
            datos, foto = _datos(db, "texto")
            sistema = _sistema(REGLAS_TEXTO.format(sitio=config.SITIO_URL, telefono=_telefono()) + FUNDAMENTO_PIEZA,
                               datos, regla_segmento(pub.publico, pub.objetivo))
            r = cliente.chat.completions.create(
                model=config.IA_MODELO, temperature=0.8,
                messages=[{"role": "system", "content": sistema},
                          {"role": "user", "content": json.dumps(
                              {"piezas": piezas_datos, "texto_actual": pub.texto,
                               "indicacion_del_dueno": indicacion}, ensure_ascii=False)}],
                response_format={"type": "json_schema",
                                 "json_schema": {"name": "publicacion", "schema": ESQ_TEXTO, "strict": True}})
            d = json.loads(r.choices[0].message.content or "{}")
            if d.get("texto"):
                from .marketing import con_base
                pub.texto = d["texto"].strip()[:5000]
                pub.hashtags = con_base(d.get("hashtags", ""), 400)
                pub.texto_ig = (d.get("texto_ig") or "").strip()[:2000]
                pub.hashtags_ig = con_base(d.get("hashtags_ig", ""), 600)
                pub.fundamento = _fundamento(pub.fundamento, (d.get("fundamento") or "").strip()[:1500])
                pub.datos_usados = foto
            pub.error_ia = ""
        except Exception as e:
            pub.error_ia = (str(e) if isinstance(e, SinClave) else
                            (_explicar(e) or f"La IA no pudo terminar ({type(e).__name__}). Intenta de nuevo."))[:300]
        finally:
            pub.trabajando = False
            db.commit()


FUNDAMENTO_PIEZA = """
- fundamento: 2 a 4 frases en espanol que expliquen POR QUE esta publicacion de la pieza, citando numeros concretos
  de las metricas que te paso (si los hay) y que metrica busca mover. Si no hay datos suficientes, dilo. Nunca inventes."""


def _datos(db, para: str) -> tuple[str, str]:
    """Contexto con metricas para la IA y el nombre de la foto que vio. Sin metricas tambien se trabaja."""
    try:
        from . import marketing_datos
        return marketing_datos.contexto(db, para), marketing_datos.foto(db)["nombre"]
    except Exception:  # noqa: BLE001
        return "", ""


def _fundamento(anterior: str, nuevo: str) -> str:
    """Conserva el porque del plan (si lo hay) y agrega el de la IA al escribir."""
    plan = anterior.split("\n\n")[0] if (anterior or "").startswith("Plan:") else ""
    return ((plan + "\n\n") if plan else "") + nuevo


# ── publico y objetivo de cada publicacion ───────────────────────────────────
PUBLICOS = {"compradores": "Quienes compran", "venden": "Quienes nos venden sus cosas",
            "emprendedores": "Emprendedores (vender en Rey Basar)", "mezcla": "Mezcla (la IA reparte)"}
OBJETIVOS = {"vender": "Vender piezas", "contacto": "Que nos escriban", "audiencia": "Crecer seguidores"}
PUBLICO_REGLA = {
    "compradores": ("PUBLICO: hombres y mujeres de 18 a 55 anos de Cuernavaca y Morelos (y de todo Mexico por envio) que "
                    "buscan articulos nuevos o en buen estado a buen precio. Habla de su dia a dia y de lo que ganan: "
                    "piezas revisadas, fotos reales, piezas unicas, envio gratis en Cuernavaca."),
    "venden": ("PUBLICO: personas con ropa, juguetes o articulos en buen estado que ya no usan. Mensaje central: "
               "'vendemos por ti': te evitamos publicar, contestar y quedar con desconocidos; te compramos y pagamos al "
               "momento o lo vendemos a consignacion. Llamada: https://reybasar.mx/quiero-vender (manda fotos y te hacemos "
               "una oferta). Nunca publiques montos ni porcentajes de pago."),
    "emprendedores": ("PUBLICO: emprendedoras y emprendedores que hoy no tienen un canal digital y quieren promover sus "
                      "productos. Mensaje: vende en Rey Basar, tu catalogo en una tienda en linea que ya tiene clientes y "
                      "redes, sin armar nada. Llamada: escribir por WhatsApp. No inventes comisiones ni precios."),
}
OBJETIVO_REGLA = {
    "vender": ("OBJETIVO: vender piezas. Muestra producto, beneficio y urgencia real (piezas unicas). Llamada a comprar en "
               "https://reybasar.mx o por WhatsApp. Precios solo si vienen en los datos."),
    "contacto": ("OBJETIVO: que nos escriban: por WhatsApp, en Quiero vender o para ser vendedor (segun el publico). "
                 "Problema -> solucion y una llamada clara."),
    "audiencia": ("OBJETIVO: crecer seguidores y alcance. Contenido que la gente quiera guardar, compartir o comentar: "
                  "consejos, listas, humor de la vida diaria, preguntas. NADA de venta directa ni precios. Cierra "
                  "invitando a seguir la pagina, guardar o compartir."),
}


def regla_segmento(publico: str, objetivo: str) -> str:
    return (PUBLICO_REGLA.get(publico, PUBLICO_REGLA["compradores"]) + "\n" +
            OBJETIVO_REGLA.get(objetivo, OBJETIVO_REGLA["vender"]))


_tareas: set = set()


def en_segundo_plano(funcion, *args) -> None:
    """Corre `funcion` en un hilo sin bloquear la pagina. Guarda la referencia para que no se pierda."""
    tarea = asyncio.get_running_loop().create_task(asyncio.to_thread(funcion, *args))
    _tareas.add(tarea)
    tarea.add_done_callback(_tareas.discard)


def soltar_atoradas() -> None:
    """Al arrancar: si el servicio se reinicio a media tarea, no dejar la publicacion 'trabajando' para siempre."""
    with SessionLocal() as db:
        for pub in db.query(Publicacion).filter(Publicacion.trabajando.is_(True)):
            pub.trabajando, pub.error_ia = False, "Se interrumpió (reinicio del servidor). Vuelve a intentarlo."
        db.commit()


# ── planear publicaciones (dias, cuantas por dia, horarios, publico y objetivo) ────────────
PLAN = """Eres el director creativo de Rey Basar (bazar en linea familiar de Cuernavaca con articulos nuevos y
seminuevos; tambien compra lo que la gente ya no usa y tiene vendedores en su marketplace). Planea las publicaciones
de los proximos dias que te paso.

Cada publicacion es de uno de dos tipos:
- "pieza": muestra una pieza real en stock (el sistema elige cual; tu das el angulo). Es lo que mas vende.
- "tema": una idea libre (humor o vida diaria, consejo util, moda accesible, "vendemos por ti", temporada o fecha
  cercana sin inventar eventos, orgullo local, invitar a emprendedores a vender en Rey Basar).
No uses mas publicaciones "pieza" que las piezas disponibles que te digo. Con objetivo "vender", al menos la mitad son
"pieza". Mezcla temas distintos, sin repetir dos iguales seguidos, y evita los temas recientes que te paso.

Decide CON NUMEROS: abajo van las metricas actuales de Rey Basar, como les fue a nuestras publicaciones, el documento
de contexto y la guia de marketing. Elige lo que los datos dicen que funciona y lo que ataca la metrica mas debil.
Las estadisticas mandan sobre las corazonadas. Si faltan datos, dilo y prueba variedad para aprender.

Te digo cuantas publicaciones por dia y a que horas; si te pido que lo recomiendes, decidelo con los datos y la guia;
en `recomendacion` explica en 2 o 3 frases cuantas por dia y en que horarios conviene publicar y por que.
Cada publicacion lleva `dia` (AAAA-MM-DD, uno de los que te paso), `hora` (HH:MM, hora de Ciudad de Mexico), `tipo`,
`indicacion` (1 o 2 frases con la idea concreta y el angulo), `por_que` (1 o 2 frases con los numeros que la
justifican y que metrica busca mover) y `publico`. Sin marcas ni personajes con derechos, sin prometer precios ni
promociones, sin mencionar regateo ni devoluciones."""

ESQUEMA_PLAN = {"type": "object", "additionalProperties": False, "required": ["temas", "recomendacion"],
                "properties": {
                    "recomendacion": {"type": "string"},
                    "temas": {"type": "array", "items": {
                        "type": "object", "additionalProperties": False,
                        "required": ["dia", "hora", "tipo", "indicacion", "por_que", "publico"],
                        "properties": {"dia": {"type": "string"}, "hora": {"type": "string"},
                                       "tipo": {"type": "string", "enum": ["pieza", "tema"]},
                                       "indicacion": {"type": "string"}, "por_que": {"type": "string"},
                                       "publico": {"type": "string", "enum": list(PUBLICO_REGLA)}}}}}}

DIAS_SEMANA = ["lunes", "martes", "miercoles", "jueves", "viernes", "sabado", "domingo"]
HORAS_DEFECTO = ("14:00", "20:00", "11:00")


def _hora(texto: str, defecto: str = "20:00") -> str:
    m = re.match(r"^(\d{1,2}):(\d{2})", (texto or "").strip())
    if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59:
        return defecto
    return f"{int(m.group(1)):02d}:{m.group(2)}"


def planear_temas(dias: list, recientes: list[str], datos: str = "", publico: str = "compradores",
                  objetivo: str = "vender", por_dia: int | None = 2, horas: list[str] | None = None,
                  piezas: int = 0) -> tuple[list[dict], str]:
    """Plan: [{dia, hora, tipo, indicacion, por_que, publico}] y la recomendacion de la IA.
    por_dia=None -> la IA decide cuantas por dia (1 a 3); horas=None -> la IA elige los horarios."""
    cliente = _cliente()
    pedido = {"dias": [f"{DIAS_SEMANA[d.weekday()]} {d.isoformat()}" for d in dias], "temas_recientes": recientes[:30],
              "piezas_disponibles": piezas,
              "publicaciones_por_dia": por_dia or "recomiendalo tu (de 1 a 3) segun los datos y la etapa de la cuenta",
              "horarios": horas or "recomiendalos tu (hora de Ciudad de Mexico, formato HH:MM) segun los datos y la guia"}
    if publico == "mezcla":
        segmento = ("PUBLICO: reparte las publicaciones entre los publicos segun las prioridades del documento de contexto "
                    "y marca cada una con `publico`.\n- " + "\n- ".join(PUBLICO_REGLA.values()) + "\n" +
                    OBJETIVO_REGLA.get(objetivo, OBJETIVO_REGLA["vender"]))
    else:
        segmento = regla_segmento(publico, objetivo) + f"\nEn `publico` pon siempre '{publico}'."
    r = cliente.chat.completions.create(
        model=config.IA_MODELO, temperature=0.7,
        messages=[{"role": "system", "content": _sistema(PLAN, datos, segmento)},
                  {"role": "user", "content": json.dumps(pedido, ensure_ascii=False)}],
        response_format={"type": "json_schema", "json_schema": {"name": "plan", "schema": ESQUEMA_PLAN, "strict": True}})
    plan = json.loads(r.choices[0].message.content or "{}")
    validos = {d.isoformat(): d for d in dias}
    por_fecha: dict = {d: [] for d in dias}
    quedan = piezas
    defecto_pub = "compradores" if publico == "mezcla" else publico
    for t in plan.get("temas", []):
        dia = validos.get(str(t.get("dia", ""))[-10:])
        if not dia or not t.get("indicacion", "").strip() or len(por_fecha[dia]) >= (por_dia or 3):
            continue
        tipo = "pieza" if t.get("tipo") == "pieza" and quedan > 0 else "tema"
        quedan -= tipo == "pieza"
        por_fecha[dia].append({"dia": dia, "hora": _hora(t.get("hora", "")), "tipo": tipo,
                               "indicacion": t["indicacion"].strip(), "por_que": t.get("por_que", "").strip(),
                               "publico": t.get("publico") if t.get("publico") in PUBLICO_REGLA else defecto_pub})
    temas = []
    for dia, lista in por_fecha.items():
        while len(lista) < (por_dia or 1):   # si la IA dejo huecos, se llenan con un tema libre
            lista.append({"dia": dia, "hora": HORAS_DEFECTO[len(lista) % 3], "tipo": "tema", "por_que": "",
                          "publico": defecto_pub,
                          "indicacion": "Tema libre: algo con lo que la gente de Cuernavaca se identifique."})
        if horas:   # horarios que eligio el admin: en orden, uno por publicacion del dia
            for i, t in enumerate(lista):
                t["hora"] = _hora(horas[i % len(horas)])
        temas.extend(sorted(lista, key=lambda t: t["hora"]))
    return temas, plan.get("recomendacion", "").strip()


def parrilla_sync(dias: list, recientes: list[str], publico: str = "compradores", objetivo: str = "vender",
                  por_dia: int | None = 2, horas: list[str] | None = None) -> None:
    """Segundo plano: toma metricas frescas, planea (cuantas, a que hora y de que) y crea cada publicacion."""
    from datetime import datetime as _dt
    from .envia import guardar_ajuste
    from . import marketing, marketing_datos
    try:
        with SessionLocal() as db:
            piezas = marketing._piezas_para_semana(db, 21)
            try:
                marketing_datos.foto(db, forzar=True)   # metricas frescas para este plan
                datos = marketing_datos.contexto(db, "plan")
            except Exception:  # noqa: BLE001
                datos = ""
        temas, recomendacion = planear_temas(dias, recientes, datos, publico, objetivo, por_dia, horas, len(piezas))
    except Exception as e:  # noqa: BLE001
        with SessionLocal() as db:
            guardar_ajuste(db, "mk_planeando", "")
            guardar_ajuste(db, "mk_plan_error", (str(e) if isinstance(e, SinClave) else
                                                 (_explicar(e) or f"La IA no pudo planear ({type(e).__name__}).")) [:300])
            db.commit()
        return
    conceptos, productos = [], []
    with SessionLocal() as db:
        cola = [p.id for p in piezas]
        for t in temas:
            h, m = map(int, t["hora"].split(":"))
            cuando = _dt.combine(t["dia"], _dt.min.time()).replace(hour=h, minute=m)
            fundamento = f"Plan: {t['por_que']}"[:800] if t["por_que"] else ""
            if t["tipo"] == "pieza" and cola:
                p = marketing._productos(db, [cola.pop(0)])[0]
                texto, tags, texto_ig, tags_ig = marketing._texto_plantilla([p])
                pub = Publicacion(tipo="producto", titulo=p.nombre[:120], productos=str(p.id), texto=texto, hashtags=tags,
                                  texto_ig=texto_ig, hashtags_ig=tags_ig, imagen=marketing_img.producto(p), orden=-1,
                                  trabajando=True, publico=t["publico"], objetivo=objetivo, fundamento=fundamento,
                                  indicacion=t["indicacion"], propuesta_para=cuando)
                db.add(pub)
                db.flush()
                productos.append((pub.id, t["indicacion"], [marketing._datos_pieza(p)]))
            else:
                pub = Publicacion(tipo="concepto", titulo=f"Nueva idea: {t['indicacion']}"[:120], indicacion=t["indicacion"],
                                  trabajando=True, publico=t["publico"], objetivo=objetivo, fundamento=fundamento,
                                  propuesta_para=cuando)
                db.add(pub)
                db.flush()
                conceptos.append((pub.id, t["indicacion"]))
        guardar_ajuste(db, "mk_planeando", "")
        guardar_ajuste(db, "mk_plan_error", "")
        guardar_ajuste(db, "mk_recomendacion", recomendacion[:1500])
        db.commit()
    for pid, indicacion, datos_pieza in productos:   # primero los textos de piezas (rapidos)
        texto_con_indicacion_sync(pid, indicacion, datos_pieza)
    for pid, tema in conceptos:
        retrabajar_sync(pid, tema)
