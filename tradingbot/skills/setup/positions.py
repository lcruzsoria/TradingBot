"""Seguimiento de las posiciones simuladas: stop, objetivo, stop a breakeven y cierre por tiempo, con las velas del mercado."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

MARKET_CLOSED_SECONDS = 2 * 3600     # sin velas durante más de esto = mercado cerrado (el parón diario de 1 h no cuenta)


@dataclass(frozen=True)
class Closed:
    result: str              # "objetivo", "stop", "breakeven" (stop ya movido a la entrada), "asegurado" (stop movido con ganancia) o "tiempo"
    exit_price: float
    exit_ts: int             # hora de servidor de la vela en que se cierra
    r: float                 # resultado en R (sin spread)
    pct: float               # resultado en % del precio de entrada
    be_ts: int | None = None  # hora de servidor de la vela en que el precio tocó +be_r R y el stop pasó a la entrada (None: no pasó)
    max_r: float | None = None  # máximo a favor que llegó a alcanzar el precio entre la entrada y el cierre, en R (None: diarios antiguos)
    min_r: float | None = None  # máxima pérdida latente: lo más en contra que llegó a ir el precio (R, 0 o negativo; un stop es -1; None: diarios antiguos)


def trackable(order) -> bool:
    """Solo se siguen las órdenes que traen hora de entrada, stop, objetivo y hora de cierre."""
    return None not in (order.entry_ts, order.close_ts, order.stop, order.target)


def resolve(order, ts, high, low, close, be_r: float | None = None, bar_seconds: int | None = None,
            now: int | None = None) -> Closed | None:
    """Cierre de la posición `order` (larga o corta) con las velas dadas, o None si sigue abierta.

    Misma regla que el backtest: desde la vela de la entrada, si caben stop y objetivo en una vela cuenta el stop; el cierre por
    tiempo es al cierre de la última vela anterior a `close_ts` y solo se da cuando ya existe una vela posterior (así no se
    cierra con una vela que aún se está formando).

    Breakeven (`be_r`, en R; None = sin breakeven): en cuanto el precio toca la posición `be_r` R a favor (con el máximo o el mínimo
    de una vela, sin esperar a su cierre), el stop pasa al precio de entrada desde la vela siguiente; si después lo toca, la
    operación cierra a 0 R («breakeven»). `bar_seconds` es la duración de las velas (para detectar huecos de mercado cerrado).

    Objetivo dinámico (`target_desde`, `target_hasta`, `target_sd` de la orden, horas del servidor): mientras el rango [desde, hasta) se forma
    no hay objetivo (solo stop, stop asegurado y cierre por tiempo); desde la primera vela a partir de `hasta`, el objetivo es el High del rango
    más `target_sd` veces su altura en un largo (el Low menos, en un corto), o la entrada más/menos eso si `target_base="entrada"`.

    Si el mercado cierra (más de MARKET_CLOSED_SECONDS sin velas, o sin velas hasta `now`, la hora del servidor) la posición
    se cierra al precio de cierre de la última vela antes del cierre del mercado («tiempo»).
    """
    ts = np.asarray(ts, dtype=np.int64)
    long = order.direction == "long"
    entry, stop, target = order.price, order.stop, order.target
    risk = abs(entry - stop)
    if risk <= 0:
        return None
    sign = 1.0 if long else -1.0
    be_ts = None
    solo_tiempo = bool(getattr(order, "solo_tiempo", False))     # sin objetivo (Barrido PDH/PDL): solo stop o cierre por tiempo
    be_price = getattr(order, "be_price", None)       # breakeven por precio (Barrido RTH): al tocarlo el stop pasa a la entrada, además del de +be_r R
    be_stop = getattr(order, "be_stop", None)         # adónde pasa el stop en ese momento (Continuación del RTH: +1,5 R); None: a la entrada
    moved = entry if be_stop is None else float(be_stop)
    moved_result = "breakeven" if moved == entry else "asegurado"
    rango = (getattr(order, "target_desde", None), getattr(order, "target_hasta", None), getattr(order, "target_sd", None))
    dinamico = None not in rango                       # objetivo a ±SD de un rango que aún se forma (Continuación del RTH: NY Open 10-12)
    if dinamico:
        target = None                                  # sin objetivo hasta que el rango está cerrado

    def objetivo_del_rango(hasta_i: int) -> float | None:
        """+SD del rango [desde, hasta) del lado de la operación: desde su High (largo) o su Low (corto), o desde la entrada."""
        lo_i, hi_i = int(np.searchsorted(ts, rango[0], "left")), hasta_i
        if hi_i <= lo_i:
            return None
        hi, lo = float(np.max(np.asarray(high)[lo_i:hi_i])), float(np.min(np.asarray(low)[lo_i:hi_i]))
        paso = float(rango[2]) * (hi - lo)
        base = entry if getattr(order, "target_base", "") == "entrada" else (hi if long else lo)
        return base + sign * paso

    def done(result: str, price: float, i: int) -> Closed:
        move = sign * (price - entry)
        first = int(np.searchsorted(ts, order.entry_ts, "left"))
        best = (np.max(np.asarray(high)[first:i + 1]) - entry) if long else (entry - np.min(np.asarray(low)[first:i + 1]))     # extremo a favor de la operación
        if result == "stop":
            worst = risk                                    # un stop ya es la pérdida máxima: -1 R
        else:                                               # en un breakeven la vela de salida no cuenta: el stop ya estaba en la entrada
            end = i if result == "breakeven" and i > first else i + 1
            worst = (entry - np.min(np.asarray(low)[first:end])) if long else (np.max(np.asarray(high)[first:end]) - entry)
        return Closed(result, price, int(ts[i]), move / risk, 100 * move / entry, be_ts, round(max(float(best), 0.0) / risk, 4),
                      round(-min(max(float(worst), 0.0) / risk, 1.0), 4))

    start = int(np.searchsorted(ts, order.entry_ts, "left"))
    last = None
    bar = bar_seconds or 0
    for i in range(start, len(ts)):
        if last is not None and ts[i] - (ts[last] + bar) > MARKET_CLOSED_SECONDS:
            return done("tiempo", float(close[last]), last)        # el mercado cerró entre las dos velas
        if ts[i] >= order.close_ts:
            return done("tiempo", float(close[last]), last) if last is not None else None
        if dinamico and target is None and ts[i] >= rango[1]:
            target = objetivo_del_rango(i)             # el rango acaba de cerrar: desde esta vela hay objetivo
        current = moved if be_ts is not None else stop
        hit_stop = low[i] <= current if long else high[i] >= current
        hit_target = not solo_tiempo and target is not None and (high[i] >= target if long else low[i] <= target)
        if hit_stop:
            return done(moved_result if be_ts is not None else "stop", current, i)
        if hit_target:
            return done("objetivo", target, i)
        if be_ts is None and ((be_r is not None and sign * ((high[i] if long else low[i]) - entry) / risk >= be_r)
                              or (be_price is not None and i > start and (high[i] >= be_price if long else low[i] <= be_price))):      # la vela de entrada es anterior a la entrada: su extremo no cuenta como toque
            be_ts = int(ts[i])          # el precio tocó +be_r R (o el precio de breakeven de la orden): el stop pasa a la entrada desde la vela siguiente
        last = i
    if last is not None and now is not None and bar and now - (ts[last] + bar) > MARKET_CLOSED_SECONDS:
        return done("tiempo", float(close[last]), last)            # el mercado está cerrado ahora: se cierra con su última vela
    return None
