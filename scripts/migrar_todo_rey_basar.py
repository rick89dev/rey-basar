#!/usr/bin/env python3
"""
Dic 2026: TODA la mercancía pasa a ser de Rey Basar (inversión 100% Rey Basar).

Las vendedoras siguen vendiendo esos productos como revendedoras: ganan el 90% de la ganancia
(precio − costo real) y Rey Basar el 10%. Qué hace, producto por producto:

  1. Si tenía vendedora: queda en el catálogo de ella (CatalogoVendedor), así lo sigue viendo y vendiendo
     (también en su dominio, p. ej. sylene.mx).
  2. Pasa a Rey Basar: origen "propio", sin vendedora, invierte "rb", reventa 90% de la ganancia.
  3. Sus ventas ya hechas siguen siendo de la vendedora que vendió y cobró: revendedora y "cobró" = ella,
     con su comisión (90% de la ganancia de esa venta). Así sale en "Cuánto me debe cada vendedora".
  4. Pedidos abiertos (nuevos o confirmados) de esos productos: quedan con ella como revendedora.
  5. Lotes, proveedores y gastos de las vendedoras pasan a Rey Basar.

Los productos en consignación (de terceros con contrato) NO se tocan salvo con --incluir-consigna.

Se puede correr las veces que sea: lo que ya está migrado no cambia. Sin --aplicar solo muestra
lo que haría (no guarda nada).

    cd /srv/reybasar/app && set -a && . /etc/reybasar/reybasar.env && set +a \
      && .venv/bin/python scripts/migrar_todo_rey_basar.py            # vista previa
    ... && .venv/bin/python scripts/migrar_todo_rey_basar.py --aplicar  # guarda
"""
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import func, select  # noqa: E402

from app.db import (CatalogoVendedor, Gasto, Lote, Pedido, PedidoItem, Producto, Proveedor,  # noqa: E402
                    SessionLocal, Vendedor, Venta, dinero, init_db)

PCT = 90  # % de la ganancia para la vendedora


def comision(precio, costo) -> int:
    if costo is None:
        return 0
    return dinero(max(0, (precio or 0) - costo) * PCT / 100)


def conteos(db) -> dict:
    c = {}
    c["productos"] = db.scalar(select(func.count(Producto.id)))
    c["piezas"] = db.scalar(select(func.coalesce(func.sum(Producto.piezas), 0)))
    for (o, n) in db.execute(select(Producto.origen, func.count(Producto.id)).group_by(Producto.origen)):
        c[f"productos origen={o}"] = n
    c["productos con vendedora"] = db.scalar(select(func.count(Producto.id)).where(Producto.vendedor_id.is_not(None)))
    c["productos con reventa 90%"] = db.scalar(select(func.count(Producto.id)).where(
        Producto.reventa.is_(True), Producto.reventa_tipo == "pct", Producto.reventa_monto == PCT))
    c["ventas"] = db.scalar(select(func.count(Venta.id)))
    c["ventas cobradas por vendedora"] = db.scalar(select(func.count(Venta.id)).where(Venta.cobro_vendedor_id.is_not(None)))
    c["lotes de vendedora"] = db.scalar(select(func.count(Lote.id)).where(Lote.vendedor_id.is_not(None)))
    c["proveedores de vendedora"] = db.scalar(select(func.count(Proveedor.id)).where(Proveedor.vendedor_id.is_not(None)))
    c["gastos de vendedora"] = db.scalar(select(func.count(Gasto.id)).where(Gasto.vendedor_id.is_not(None)))
    c["en catálogo de vendedoras"] = db.scalar(select(func.count(CatalogoVendedor.id)))
    return c


def imprimir(titulo: str, c: dict) -> None:
    print(f"\n== {titulo}")
    for k, v in c.items():
        print(f"   {k}: {v}")


def main() -> None:
    aplicar = "--aplicar" in sys.argv
    con_consigna = "--incluir-consigna" in sys.argv
    init_db()  # agrega columnas nuevas si faltan (ventas.cobro_vendedor_id)
    with SessionLocal() as db:
        antes = conteos(db)
        imprimir("ANTES", antes)
        nombres = {v.id: v.nombre for v in db.scalars(select(Vendedor))}
        cambios = Counter()
        avisos = []

        origenes = ("propio", "vendedor", "consigna") if con_consigna else ("propio", "vendedor")
        consigna = db.scalar(select(func.count(Producto.id)).where(Producto.origen == "consigna"))
        if consigna and not con_consigna:
            avisos.append(f"{consigna} producto(s) en consignación NO se tocan (usa --incluir-consigna para incluirlos).")

        catalogo = {(c.vendedor_id, c.producto_id) for c in db.scalars(select(CatalogoVendedor))}
        abiertos = select(Pedido.id).where(Pedido.estado.in_(("nuevo", "confirmado")))

        for p in db.scalars(select(Producto).where(Producto.origen.in_(origenes)).order_by(Producto.id)):
            vid = p.vendedor_id
            if vid:
                # 1) que siga en el catálogo de ella
                if (vid, p.id) not in catalogo:
                    db.add(CatalogoVendedor(vendedor_id=vid, producto_id=p.id))
                    catalogo.add((vid, p.id))
                    cambios["agregados al catálogo de su vendedora"] += 1
                # 3) ventas ya hechas: de ella
                for x in db.scalars(select(Venta).where(Venta.producto_id == p.id)):
                    if x.cobro_vendedor_id is None and x.revendedor_id in (None, vid):
                        x.cobro_vendedor_id = vid
                        x.revendedor_id = vid
                        x.comision_reventa = comision(x.precio_unitario, x.costo_unitario)
                        if x.devolucion_de:  # la devolución revierte la misma comisión de su venta
                            orig = db.get(Venta, x.devolucion_de)
                            if orig is not None:
                                x.comision_reventa = comision(orig.precio_unitario, orig.costo_unitario)
                        x.origen_producto = "propio"
                        cambios[f"ventas pasadas a cuenta de {nombres.get(vid, vid)}"] += 1
                        if x.costo_unitario is None:
                            avisos.append(f"Venta {x.id} ({x.nombre}) sin costo: comisión $0, todo lo cobrado se le debe a Rey Basar.")
                # 4) pedidos abiertos
                for it in db.scalars(select(PedidoItem).where(PedidoItem.producto_id == p.id,
                                                              PedidoItem.pedido_id.in_(abiertos),
                                                              PedidoItem.revendedor_id.is_(None))):
                    it.revendedor_id = vid
                    cambios["renglones de pedidos abiertos con ella como revendedora"] += 1
            # 2) a Rey Basar con reventa 90%
            nuevo = dict(origen="propio", vendedor_id=None, vendedor="", invierte="rb",
                         reventa=True, reventa_tipo="pct", reventa_monto=PCT)
            if any(getattr(p, k) != v for k, v in nuevo.items()):
                for k, v in nuevo.items():
                    setattr(p, k, v)
                cambios["productos pasados a Rey Basar / reventa 90%"] += 1
            if vid and (p.costo is None or (p.precio or 0) <= p.costo_real):
                avisos.append(f"Producto {p.id} ({p.nombre}): sin costo o precio ≤ costo; no aparecerá para revender "
                              f"(ni en la tienda de {nombres.get(vid, vid)}) hasta que le pongas costo/precio.")
        db.flush()
        # comisiones de pedidos abiertos con el producto ya en 90%
        for it in db.scalars(select(PedidoItem).where(PedidoItem.pedido_id.in_(abiertos),
                                                      PedidoItem.revendedor_id.is_not(None))):
            if it.producto and it.producto.reventa and it.comision_reventa != it.producto.comision_reventa:
                it.comision_reventa = it.producto.comision_reventa
                cambios["comisiones de pedidos abiertos actualizadas"] += 1

        # 5) lotes, proveedores y gastos
        for modelo, nombre in ((Lote, "lotes"), (Proveedor, "proveedores"), (Gasto, "gastos")):
            for o in db.scalars(select(modelo).where(modelo.vendedor_id.is_not(None))):
                o.vendedor_id = None
                cambios[f"{nombre} pasados a Rey Basar"] += 1

        print("\n== CAMBIOS" + ("" if aplicar else " (vista previa, no se guardó nada)"))
        for k, v in cambios.items():
            print(f"   {k}: {v}")
        if not cambios:
            print("   nada: ya estaba todo migrado")
        if avisos:
            print("\n== AVISOS")
            for a in avisos:
                print("   - " + a)

        db.flush()
        imprimir("DESPUÉS" + ("" if aplicar else " (si se aplica)"), conteos(db))
        if aplicar:
            db.commit()
            print("\nListo: cambios guardados.")
        else:
            db.rollback()
            print("\nVista previa. Para guardar: agrega --aplicar")


if __name__ == "__main__":
    main()
