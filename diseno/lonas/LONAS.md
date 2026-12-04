# Lonas Rey Basar (2 × 80 × 180 cm) · versión 2: para verse desde el auto

Quien pasa en auto tiene 2 o 3 segundos: máximo ~8 palabras, letra enorme, una idea por lona
y una dirección fácil de recordar. El QR es secundario (para quien camina o está parado) y va abajo.
Sin promesas que no se cumplen (se quitó "sin regateo": sí hay negociación).

| | Lona 1 · COMPRAR (blanca) | Lona 2 · VENDER (negra) |
|---|---|---|
| Arriba | Logo Rey Basar | Logo Rey Basar |
| Titular | **BAZAR** · nuevo y seminuevo | **¿YA NO LO USAS?** |
| Bloque dorado | ROPA / ZAPATOS / JUGUETES / ELECTRÓNICOS | **TE LO COMPRAMOS** |
| Apoyo | — | Ropa · Zapatos · Juguetes · Electrónicos |
| Dirección | Ve el catálogo en **reybasar.mx** | Cotiza en **reybasar.mx/vender** |
| QR chico (abajo) | "Escanea y aparta tu pieza" | "Escanea y mándanos fotos" |

- Letras principales de 12 a 20 cm de alto: se leen desde un auto a unos 20–30 m.
- `reybasar.mx/vender` redirige a `/quiero-vender` con UTM (ruta en `app/main.py`), así se cuentan las visitas de la lona 2.
- QR comprar: https://reybasar.mx/?utm_source=lona&utm_medium=impreso&utm_campaign=lona_comprar · QR vender: https://reybasar.mx/quiero-vender?utm_source=lona&utm_medium=impreso&utm_campaign=lona_vender&utm_content=qr (directo, no depende de la ruta /vender)
- Medir: `grep -c "lona_comprar\|GET /vender" /var/log/nginx/access.log`.

## Para la imprenta
- Medida final 80 × 180 cm + lo que pida el portabanner (suelen ser 5–10 cm extra abajo).
- `lona-*-imprenta-2400x5400.png` es referencia. El logo PNG es de baja resolución para este tamaño: pedir que lo redibujen o conseguirlo en vector. QR en SVG.
- Antes de imprimir: subir a producción la ruta `/vender` y probar ambos QR con el celular.

Regenerar: `python diseno/lonas/generar_lonas.py && node diseno/lonas/render.js`.
