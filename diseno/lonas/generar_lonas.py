"""Bocetos a escala de las 2 lonas (80 x 180 cm), pensadas para verse desde el auto. 1 px = 1 mm.
Uso: python diseno/lonas/generar_lonas.py && node diseno/lonas/render.js  (requiere segno; node + playwright)."""
import base64, pathlib, segno

AQUI = pathlib.Path(__file__).parent
IMG = AQUI.parent.parent / "app/static/img"
FONT = AQUI.parent.parent / "app/static/fonts"
QR = {"comprar": "https://reybasar.mx/?utm_source=lona&utm_medium=impreso&utm_campaign=lona_comprar",
      "vender": "https://reybasar.mx/quiero-vender?utm_source=lona&utm_medium=impreso&utm_campaign=lona_vender&utm_content=qr"}

def b64(p): return base64.b64encode(pathlib.Path(p).read_bytes()).decode()

def qr_svg(nombre):
    q = segno.make(QR[nombre], error="q")
    q.save(AQUI / f"qr-{nombre}.svg", scale=10, border=0)
    return b64(AQUI / f"qr-{nombre}.svg")

CSS = f"""
@font-face{{font-family:T;font-weight:600;src:url(data:font/ttf;base64,{b64(FONT/'TitilliumWeb-SemiBold.ttf')})}}
@font-face{{font-family:T;font-weight:700;src:url(data:font/ttf;base64,{b64(FONT/'TitilliumWeb-Bold.ttf')})}}
@font-face{{font-family:T;font-weight:900;src:url(data:font/ttf;base64,{b64(FONT/'TitilliumWeb-Black.ttf')})}}
*{{box-sizing:border-box;margin:0;padding:0}}
html,body{{width:800px;height:1800px}}
body{{font-family:T;position:relative;overflow:hidden;text-align:center}}
.lona{{position:absolute;inset:0}}
.blanca{{background:#fff;color:#000}} .negra{{background:#000;color:#fff}}
.z{{position:absolute;left:0;right:0;display:flex;flex-direction:column;align-items:center;justify-content:center}}
.top{{top:0;height:210px}} .blanca .top{{background:#000}} .negra .top{{background:#fff}}
.top img{{width:640px}}
.t{{font-weight:900;text-transform:uppercase;line-height:.9}}
.chico{{font-weight:700;letter-spacing:.18em;font-size:44px;text-transform:uppercase}}
.oro{{background:#f2b630;color:#000}}
.url{{background:#000;color:#fff;font-weight:900;line-height:1}}
.negra .url{{background:#fff;color:#000}}
.qr{{display:flex;align-items:center;gap:24px;font-size:30px;font-weight:700;text-align:left;line-height:1.2}}
.qr img{{width:150px;height:150px;background:#fff;padding:10px}}
.guia{{position:absolute;left:0;right:0;border-top:3px dashed #e33;z-index:9;color:#e33;font:700 20px T;text-align:left;padding-left:8px}}
"""

def html(contenido, clase, guias):
    g = "".join(f'<div class="guia" style="top:{t}px">{txt}</div>' for t, txt in guias) if guias else ""
    return f'<!doctype html><html><head><meta charset="utf-8"><style>{CSS}</style></head><body><div class="lona {clase}">{contenido}</div>{g}</body></html>'

def lona_comprar(qr):
    return f"""
<div class="z top"><img src="data:image/png;base64,{b64(IMG/'logo-blanco.png')}"></div>
<div class="z" style="top:240px;height:300px"><div class="t" style="font-size:228px">Bazar</div>
<div class="chico" style="margin-top:6px">Nuevo y seminuevo</div></div>
<div class="z oro" style="top:580px;height:560px"><div class="t" style="font-size:118px;line-height:1.08">Ropa<br>Zapatos<br>Juguetes<br><span style="font-size:96px">Electrónicos</span></div></div>
<div class="z" style="top:1170px;height:260px"><div class="chico" style="letter-spacing:.08em;font-size:46px;margin-bottom:12px">Ve el catálogo en</div>
<div class="url" style="font-size:118px;padding:14px 26px 22px">reybasar.mx</div></div>
<div class="z" style="top:1480px;height:280px"><div class="qr"><img src="data:image/svg+xml;base64,{qr}"><div>Escanea<br>y aparta<br>tu pieza</div></div></div>
"""

def lona_vender(qr):
    return f"""
<div class="z top"><img src="data:image/png;base64,{b64(IMG/'logo-negro.png')}"></div>
<div class="z" style="top:240px;height:330px"><div class="t" style="font-size:150px">¿Ya no<br>lo usas?</div></div>
<div class="z oro" style="top:600px;height:420px"><div class="t" style="font-size:120px;line-height:1.02"><span style="font-size:190px">Te lo</span><br>compramos</div></div>
<div class="z" style="top:1030px;height:140px"><div class="chico" style="letter-spacing:.06em;font-size:44px;line-height:1.25">Ropa · Zapatos<br>Juguetes · Electrónicos</div></div>
<div class="z" style="top:1180px;height:300px"><div class="chico" style="letter-spacing:.08em;font-size:46px;margin-bottom:12px">Cotiza en</div>
<div class="url" style="font-size:108px;padding:10px 30px 20px;line-height:.95">reybasar.mx<br>/vender</div></div>
<div class="z" style="top:1500px;height:270px"><div class="qr"><img src="data:image/svg+xml;base64,{qr}"><div>Escanea y<br>mándanos<br>fotos</div></div></div>
"""

GUIAS = [(1450, "Abajo: lo tapan gente, autos y la base (<45 cm del piso)")]

for nombre, fn, clase in [("comprar", lona_comprar, "blanca"), ("vender", lona_vender, "negra")]:
    qr = qr_svg(nombre)
    (AQUI / f"_lona-{nombre}.html").write_text(html(fn(qr), clase, None))
    (AQUI / f"_lona-{nombre}-guias.html").write_text(html(fn(qr), clase, GUIAS))
