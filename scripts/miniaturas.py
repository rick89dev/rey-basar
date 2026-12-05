#!/usr/bin/env python3
"""
Crea las copias WebP de 400 y 800 px de las fotos de producto que aún no las tienen
(las fotos nuevas ya las generan solas al subirse). Se puede correr las veces que sea: salta las que ya están.

    cd /srv/reybasar/app && set -a && . /etc/reybasar/reybasar.env && set +a \
      && .venv/bin/python scripts/miniaturas.py && chown -R reybasar:reybasar /srv/reybasar/media
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import select  # noqa: E402

from app.catalogo import generar_miniaturas  # noqa: E402
from app.config import MEDIA_DIR  # noqa: E402
from app.db import Foto, SessionLocal  # noqa: E402


def main() -> None:
    hechas = faltan = 0
    with SessionLocal() as db:
        for archivo in db.scalars(select(Foto.archivo)):
            if "/" in archivo:
                continue  # URL externa o subcarpeta: no es una foto subida
            if not (MEDIA_DIR / archivo).exists():
                faltan += 1
                continue
            try:
                hechas += generar_miniaturas(archivo)
            except Exception as e:  # una foto dañada no detiene las demás
                print(f"  no se pudo {archivo}: {e}")
    print(f"Listo: {hechas} fotos con copias nuevas, {faltan} archivos no encontrados en {MEDIA_DIR}")


if __name__ == "__main__":
    main()
