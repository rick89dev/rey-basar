"""Configuración de ReyBasar (variables de entorno con valores por defecto para el demo local)."""
import os
import time
from pathlib import Path

# La tienda vive en Cuernavaca: todas las horas (pedidos, contratos, publicaciones programadas) son
# hora de Cuernavaca, aunque el servidor tenga el reloj en UTC. Sin esto, "programar a las 8 pm"
# publicaba a las 2 pm y una hora de hoy en la tarde se rechazaba como "ya pasó" (nov 2026).
ZONA_HORARIA = os.getenv("REYBASAR_TZ", "America/Mexico_City")
os.environ["TZ"] = ZONA_HORARIA
time.tzset()

BASE_DIR = Path(__file__).resolve().parent.parent


def _cargar_env(ruta: Path) -> None:
    """Lee KEY=VALOR de .env (sin pisar variables ya definidas)."""
    if not ruta.exists():
        return
    for linea in ruta.read_text(encoding="utf-8").splitlines():
        linea = linea.strip()
        if not linea or linea.startswith("#") or "=" not in linea:
            continue
        k, v = linea.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


_cargar_env(BASE_DIR / ".env")

# Dirección secreta del admin (como en Magento). Cámbiala en producción con REYBASAR_ADMIN_PATH.
ADMIN_PATH = "/" + os.getenv("REYBASAR_ADMIN_PATH", "panel-rb599b").strip().strip("/")
DATABASE_URL = os.getenv("REYBASAR_DATABASE_URL", f"sqlite:///{BASE_DIR / 'reybasar.db'}")
MEDIA_DIR = Path(os.getenv("REYBASAR_MEDIA_DIR", BASE_DIR / "media"))
SECRET_KEY = os.getenv("REYBASAR_SECRET_KEY", "cambia-esto-en-produccion")
# Correos que nacen administradores al registrarse (separados por coma). Vacío = el primero que se registre.
ADMINS = os.getenv("REYBASAR_ADMINS", "")
DEMO = os.getenv("REYBASAR_DEMO", "") == "1"  # carga productos de ejemplo una vez (solo local)
# IA para llenar fichas de producto desde el admin (misma clave de OpenAI que usa el bot)
OPENAI_API_KEY = os.getenv("REYBASAR_OPENAI_API_KEY") or os.getenv("OPENAI_API_KEY", "")

# Página de Facebook de ReyBasar (Admin → Marketing publica ahí). Token de página permanente,
# sacado de un token de usuario de larga duración. Vacío = el admin avisa y no publica.
FB_PAGE_ID = os.getenv("REYBASAR_FB_PAGE_ID", "")
FB_PAGE_TOKEN = os.getenv("REYBASAR_FB_PAGE_TOKEN", "")
FB_GRAPH = os.getenv("REYBASAR_FB_GRAPH", "https://graph.facebook.com/v23.0")
SITIO_URL = os.getenv("REYBASAR_SITIO_URL", "https://reybasar.mx")
IA_MODELO = os.getenv("REYBASAR_IA_MODELO", "gpt-4o")
BOT_TOKEN = os.getenv("REYBASAR_BOT_TOKEN", "")  # Bearer para el bot de WhatsApp
# Bearer de solo lectura para Eter (el asesor de finanzas): solo puede leer /api/finanzas. Vacío = apagado.
ETER_TOKEN = os.getenv("REYBASAR_ETER_TOKEN", "")
# Google Analytics 4 de reybasar.mx (ID de medición G-...). Las tiendas con marca propia ponen el suyo
# en Admin → Vendedores → Tienda con marca propia. Vacío = sin Analytics.
GA_ID = os.getenv("REYBASAR_GA_ID", "G-MV81W6JX6D")
# Google Tag Manager (GTM-...): recibe los mismos eventos en el dataLayer. Vacío = sin Tag Manager.
GTM_ID = os.getenv("REYBASAR_GTM_ID", "GTM-NGWLH7NR")

WHATSAPP = os.getenv("REYBASAR_WHATSAPP", "527773525475")
TELEFONO = os.getenv("REYBASAR_TELEFONO", "(777) 352 54 75")
ACTUALIZACION_LEGAL = os.getenv("REYBASAR_ACTUALIZACION_LEGAL", "16 de diciembre de 2026")
FACEBOOK = os.getenv("REYBASAR_FACEBOOK", "https://www.facebook.com/ReyBasarOnline")
INSTAGRAM = os.getenv("REYBASAR_INSTAGRAM", "https://www.instagram.com/_reybasar/")
TIKTOK = os.getenv("REYBASAR_TIKTOK", "https://www.tiktok.com/@_reybasar")

# Entregas: solo en Cuernavaca; el punto y la hora se acuerdan con el admin por WhatsApp.
ENTREGA_CIUDAD = os.getenv("REYBASAR_ENTREGA_CIUDAD", "Cuernavaca")
ENTREGA_COSTO = int(os.getenv("REYBASAR_ENTREGA_COSTO", "0"))  # 0 = se confirma por WhatsApp
ENTREGA_GRATIS_DESDE = int(os.getenv("REYBASAR_ENTREGA_GRATIS_DESDE", "0"))  # 0 = sin promoción
# Checkout (dic 2026): envío gratis en la ciudad (entrega local) y tarifa fija al resto del país.
# Pago contra entrega solo con entrega local. El cotizador de paqueterías llegará después.
ENTREGA_ESTADO = os.getenv("REYBASAR_ENTREGA_ESTADO", "Morelos")
ENVIO_LOCAL_COSTO = int(os.getenv("REYBASAR_ENVIO_LOCAL_COSTO", "0"))
ENVIO_NACIONAL_COSTO = int(os.getenv("REYBASAR_ENVIO_NACIONAL_COSTO", "200"))

# Quiero vender. Consignación: lo que recibe el vendedor se acuerda pieza por pieza (sin %).
# Compra directa de usados: % del precio de venta estimado, si la pieza está en buenas condiciones.
COMPRA_PCT_MIN = int(os.getenv("REYBASAR_COMPRA_PCT_MIN", "20"))
COMPRA_PCT_MAX = int(os.getenv("REYBASAR_COMPRA_PCT_MAX", "25"))
# Contratos: piezas con precio igual o mayor a esto requieren copia de INE del vendedor
INE_DESDE = int(os.getenv("REYBASAR_INE_DESDE", "1000"))
# Archivos privados (copias de INE): NUNCA dentro de media/ (que es público)
PRIVADO_DIR = Path(os.getenv("REYBASAR_PRIVADO_DIR", BASE_DIR / "privado"))

CATEGORIAS = [
    ("ropa", "Ropa"),
    ("juguetes", "Juguetes"),
    ("deportes", "Deportes"),
    ("alberca", "Alberca y verano"),
    ("electronicos", "Electrónicos"),
    ("otros", "Otros"),
    ("demo", "Demo"),  # solo aparece en el menú si tiene productos
]
CATEGORIA_NOMBRE = dict(CATEGORIAS)
# Categorías con submenú
SUBCATEGORIAS = {
    # "dama_accesorios" (bolsas, carteras, cinturones…) también aparece al ver Dama.
    "ropa": [("dama", "Dama"), ("dama_accesorios", "Dama · Accesorios"), ("caballero", "Caballero"),
             ("ninas", "Niñas"), ("ninos", "Niños")],
}
# Categorías que antes eran principales (nov 2026): hoy son subcategorías de Ropa.
CATEGORIAS_ANTERIORES = {"dama": "ropa", "caballero": "ropa", "ninas": "ropa", "ninos": "ropa"}
CONDICIONES = [("nuevo", "Nuevo"), ("usado", "Usado")]
ORIGENES = [("propio", "Propio"), ("consigna", "Consignación"), ("vendedor", "Vendedor externo")]
