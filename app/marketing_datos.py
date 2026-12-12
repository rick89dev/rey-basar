"""Datos para que la IA de Marketing decida con números (copiado de Eterlabs y adaptado a Rey Basar).

Antes de proponer contenido se toma una foto de las métricas (la misma que el archivo para agentes de Admin › Métricas),
se guarda en Markdown y JSON (privado/marketing-datos/) para poder descargarla y revisar qué vio la IA, y se arma el
contexto: números + resultados de nuestras publicaciones + documento de Rey Basar (.agents/product-marketing.md) +
una guía corta hecha con los skills de marketing (.claude/skills).
"""
from __future__ import annotations

import hashlib
import json
import re
import time
from datetime import datetime

from . import config

CARPETA = config.PRIVADO_DIR / "marketing-datos"
SKILLS = config.BASE_DIR / ".claude" / "skills"
PRODUCTO = config.BASE_DIR / ".agents" / "product-marketing.md"
SKILLS_PLAN = ("analytics", "cro", "social")        # para decidir qué temas tocar y por qué
SKILLS_TEXTO = ("social", "copywriting")             # para escribir cada publicación
CACHE_SEG = 1800
_cache: dict = {}


def _sin_frontmatter(texto: str) -> str:
    return re.sub(r"\A---\n.*?\n---\n", "", texto, flags=re.S).strip()


def skills(nombres: tuple[str, ...]) -> str:
    partes = []
    for n in nombres:
        f = SKILLS / n / "SKILL.md"
        if f.exists():
            partes.append(f"## Skill: {n}\n\n{_sin_frontmatter(f.read_text(encoding='utf-8'))}")
    return "\n\n".join(partes)


def producto() -> str:
    return PRODUCTO.read_text(encoding="utf-8") if PRODUCTO.exists() else ""


def foto(db, dias: int = 30, forzar: bool = False) -> dict:
    """Métricas actuales en Markdown y JSON, guardadas en disco. Se reutilizan 30 min para no repetir consultas."""
    if not forzar and _cache.get("t", 0) > time.time():
        return _cache["foto"]
    from .metricas import a_markdown, resumen
    r = resumen(db, dias)
    md = a_markdown(r)
    CARPETA.mkdir(parents=True, exist_ok=True)
    nombre = datetime.now().strftime("metricas-%Y%m%d-%H%M")
    (CARPETA / f"{nombre}.md").write_text(md, encoding="utf-8")
    (CARPETA / f"{nombre}.json").write_text(json.dumps(r, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    datos = {"nombre": nombre, "md": md, "resumen": r}
    _cache.update(t=time.time() + CACHE_SEG, foto=datos)
    return datos


def archivo(nombre: str):
    """Ruta segura a una foto guardada (solo metricas-AAAAMMDD-HHMM.md|json)."""
    if not re.fullmatch(r"metricas-\d{8}-\d{4}\.(md|json)", nombre or ""):
        return None
    f = CARPETA / nombre
    return f if f.exists() else None


GUIA = """Resume estos skills de marketing en una GUÍA DE REGLAS para la IA que planea y escribe las publicaciones de
Facebook e Instagram de Rey Basar (bazar en línea de Cuernavaca de artículos nuevos y seminuevos, que también compra lo
que la gente ya no usa y tiene vendedores en su marketplace). Máximo 2,500 caracteres, en español, en viñetas cortas y
accionables: qué formatos y temas priorizar, cómo escribir ganchos y llamadas, frecuencia y horarios, cómo leer las
métricas para decidir (alcance, interacciones, guardados, compartidos, ventas, contactos por WhatsApp) y qué evitar.
Nada de relleno."""


def guia(para: str = "plan") -> str:
    """Los skills condensados en una guía corta (se hace una vez con la IA y se guarda; se rehace si cambian los skills).
    Ahorra decenas de miles de caracteres por llamada. Si no hay IA disponible, usa un extracto de los skills."""
    texto = skills(SKILLS_PLAN if para == "plan" else SKILLS_TEXTO)
    if not texto:
        return ""
    huella = hashlib.sha1((GUIA + texto).encode()).hexdigest()[:10]
    f = CARPETA / f"guia-{para}-{huella}.md"
    if f.exists():
        return f.read_text(encoding="utf-8")
    try:
        from .marketing_ia import _cliente
        r = _cliente().chat.completions.create(model=config.IA_MODELO, temperature=0.2,
                                               messages=[{"role": "system", "content": GUIA}, {"role": "user", "content": texto}])
        resumen = (r.choices[0].message.content or "").strip()
    except Exception:  # noqa: BLE001
        return texto[:12000]
    if resumen:
        CARPETA.mkdir(parents=True, exist_ok=True)
        f.write_text(resumen, encoding="utf-8")
    return resumen or texto[:12000]


def contexto(db, para: str = "plan") -> str:
    """Bloque que recibe la IA, compacto: números, cómo les fue a nuestras publicaciones, quién es Rey Basar y la guía."""
    from .marketing_rend import tabla_markdown
    f = foto(db)
    return ("# MÉTRICAS ACTUALES DE REY BASAR (manda lo que digan estos números)\n\n" + f["md"][:9000] +
            "\n\n" + tabla_markdown(db) +
            "\n\nRegla: repite lo que más alcance, interacciones, guardados, contactos y ventas tuvo y deja de hacer lo que "
            "no funcionó; cítalo en el porqué. Con pocas publicaciones o sin datos, dilo y prueba variantes distintas "
            "(temas, formatos, horarios, colores) para aprender."
            "\n\n# QUIÉN ES REY BASAR\n\n" + producto()[:7000] +
            "\n\n# GUÍA DE MARKETING (skills resumidos)\n\n" + guia("plan" if para == "plan" else "texto"))


def limpiar_cache() -> None:
    _cache.clear()
