"""Cálculo de los préstamos de la caja de ahorro. Funciones puras: sin base de datos.

Reglas (las de winclub, con su error del día de corte corregido):
- Interés simple mensual sobre el capital pendiente. El interés atrasado no genera más interés.
- Cada mes se cobra al ABRIR: prestar $5,000 al 10 % = deber $5,500 desde ese día.
- El corte cae siempre en el día del préstamo (si es 31, en febrero es el 28 y en marzo vuelve al 31).
- La base de cada mes es el capital pendiente el día que abre. Un abono a capital hecho ESE MISMO día
  ya cuenta: si el socio paga en su día de corte, el mes que abre se calcula sobre lo que queda
  (y si liquida todo, ese mes no se cobra). El primer mes siempre se cobra completo.
- Los pagos de interés cubren los meses del más viejo al más nuevo.
"""
import calendar
from dataclasses import dataclass, field
from datetime import date, datetime


def _d(x) -> date:
    return x.date() if isinstance(x, datetime) else x


def sumar_meses(inicio: date, meses: int) -> date:
    """Mismo día del mes que el inicio, ajustado al último día si el mes es más corto."""
    inicio = _d(inicio)
    total = inicio.month - 1 + meses
    anio, mes = inicio.year + total // 12, total % 12 + 1
    return date(anio, mes, min(inicio.day, calendar.monthrange(anio, mes)[1]))


def meses_transcurridos(inicio: date, hoy: date) -> int:
    """Cortes ya cumplidos: un préstamo del 19-feb cumple el primero el 19-mar."""
    inicio, hoy = _d(inicio), _d(hoy)
    n = (hoy.year - inicio.year) * 12 + hoy.month - inicio.month
    if n < 0:
        return 0
    while n > 0 and sumar_meses(inicio, n) > hoy:
        n -= 1
    while sumar_meses(inicio, n + 1) <= hoy:
        n += 1
    return n


def r2(x: float) -> float:
    return round(x + 0.0, 2)


@dataclass
class Pago:
    fecha: date
    capital: float = 0.0
    interes: float = 0.0


@dataclass
class Mes:
    numero: int
    inicio: date
    fin: date
    base: float
    interes: float
    pagado: float = 0.0

    @property
    def debe(self) -> float:
        return r2(self.interes - self.pagado)

    @property
    def estado(self) -> str:
        if self.debe <= 0.004:
            return "pagado"
        return "parcial" if self.pagado > 0.004 else "pendiente"


@dataclass
class Estado:
    meses: list[Mes] = field(default_factory=list)
    capital_pendiente: float = 0.0
    interes_generado: float = 0.0
    interes_pagado: float = 0.0
    proximo_corte: date | None = None
    interes_proximo: float = 0.0  # lo que se sumará en el próximo corte

    @property
    def interes_debe(self) -> float:
        return r2(max(0.0, self.interes_generado - self.interes_pagado))

    @property
    def saldo_a_favor(self) -> float:
        return r2(max(0.0, self.interes_pagado - self.interes_generado))

    @property
    def debe_hoy(self) -> float:
        return r2(max(0.0, self.capital_pendiente + self.interes_debe - self.saldo_a_favor))

    @property
    def meses_atrasados(self) -> list[Mes]:
        return [m for m in self.meses if m.debe > 0.004]

    @property
    def liquidado(self) -> bool:
        return self.capital_pendiente <= 0.004 and self.interes_debe <= 0.004


def calcular(monto: float, tasa: float, inicio: date, pagos: list[Pago], hoy: date) -> Estado:
    """Estado del préstamo en la fecha `hoy`, contando solo los pagos hechos hasta ese día."""
    inicio, hoy = _d(inicio), _d(hoy)
    pagos = [p for p in pagos if _d(p.fecha) <= hoy]

    def capital_en(dia: date) -> float:
        return r2(max(0.0, monto - sum(p.capital for p in pagos if _d(p.fecha) <= dia)))

    n = meses_transcurridos(inicio, hoy) + 1 if hoy >= inicio else 0
    meses = []
    for i in range(1, n + 1):
        ini, fin = sumar_meses(inicio, i - 1), sumar_meses(inicio, i)
        # El primer mes siempre es sobre lo prestado: aunque lo regrese el mismo día, ese mes ya se cobró.
        base = r2(monto) if i == 1 else capital_en(ini)
        meses.append(Mes(i, ini, fin, base, r2(base * tasa / 100)))

    pagado = r2(sum(p.interes for p in pagos))
    resto = pagado
    for m in meses:  # del más viejo al más nuevo
        aplica = min(m.interes, resto)
        m.pagado = r2(aplica)
        resto = r2(resto - aplica)

    proximo = sumar_meses(inicio, n)
    return Estado(meses=meses, capital_pendiente=capital_en(hoy),
                  interes_generado=r2(sum(m.interes for m in meses)), interes_pagado=pagado,
                  proximo_corte=proximo, interes_proximo=r2(capital_en(hoy) * tasa / 100))


def meses_por_pagar(monto: float, tasa: float, inicio: date, pagos: list[Pago], dia: date,
                    capital_hoy: float = 0.0) -> list[Mes]:
    """Meses con interés pendiente si ese día además se abona `capital_hoy` a capital.

    El abono del mismo día baja (o anula) el interés del mes que abre ese día: así el socio que
    paga en su corte no paga un mes de más."""
    extra = [Pago(_d(dia), capital=capital_hoy)] if capital_hoy > 0 else []
    return calcular(monto, tasa, inicio, pagos + extra, dia).meses_atrasados


def cotizar_liquidacion(monto: float, tasa: float, inicio: date, pagos: list[Pago], dia: date) -> dict:
    """Cuánto cuesta liquidar el préstamo completo en `dia`: capital pendiente + intereses que se deban."""
    e = calcular(monto, tasa, inicio, pagos, dia)
    capital = e.capital_pendiente
    interes = r2(sum(m.debe for m in meses_por_pagar(monto, tasa, inicio, pagos, dia, capital)))
    return {"capital": capital, "interes": interes, "total": r2(capital + interes)}


def repartir(ahorros: dict, bolsa: float) -> dict:
    """Reparte la bolsa de intereses en proporción a lo ahorrado, en centavos exactos.

    Método del residuo mayor: cada quien recibe su parte redondeada hacia abajo y los centavos que
    sobran van a los residuos más grandes. Así las partes suman exactamente la bolsa. Se calcula para
    todos a la vez (repartir uno por uno cambiaba las partes de los demás, error de winclub).
    Devuelve {clave: (porcentaje, parte)}."""
    saldos = {k: max(0.0, float(v)) for k, v in ahorros.items()}
    total = sum(saldos.values())
    centavos = max(0, int(round(bolsa * 100)))
    res, residuos, asignado = {}, [], 0
    for orden, (k, v) in enumerate(saldos.items()):
        frac = v / total if total > 0 else 0.0
        exacto = centavos * frac
        piso = int(exacto)
        res[k] = [frac * 100, piso]
        asignado += piso
        if v > 0:
            residuos.append((-(exacto - piso), orden, k))
    for _, _, k in sorted(residuos)[:centavos - asignado]:
        res[k][1] += 1
    return {k: (pct, c / 100) for k, (pct, c) in res.items()}
