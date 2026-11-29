"""EOB: el cuerpo de una vela envuelve por completo la mecha de la vela anterior, de color contrario.

Bajista: tras una vela alcista (blanca), una bajista (negra) que abre en o por encima de la apertura de la blanca
(la base de su cuerpo) y cierra en o por debajo de su mínimo: su cuerpo envuelve toda la mecha inferior.
Alcista: tras una vela bajista (negra), una alcista (blanca) que abre en o por debajo de la apertura de la negra
(el techo de su cuerpo) y cierra en o por encima de su máximo: su cuerpo envuelve toda la mecha superior.
"""
from __future__ import annotations

import numpy as np

DEFAULT_EOB_BARS = 1000      # velas (las últimas descargadas) en las que se buscan
DEFAULT_EOB_BOX_BARS = 5     # largo, en velas, del recuadro amarillo de la mecha envuelta


def find_eob(o, h, l, c, last_n: int | None = DEFAULT_EOB_BARS) -> list[tuple[int, str]]:
    """Índices de las velas EOB entre las últimas last_n (None o 0: todas), con su lado: "bull" o "bear"."""
    o, h, l, c = (np.asarray(a, dtype=float) for a in (o, h, l, c))
    n = len(c)
    if n < 2:
        return []
    start = 1 if not last_n else max(1, n - int(last_n))
    po, ph, pl, pc = o[start - 1:n - 1], h[start - 1:n - 1], l[start - 1:n - 1], c[start - 1:n - 1]
    co, cc = o[start:], c[start:]
    bear = (pc > po) & (cc < co) & (co >= po) & (cc <= pl)     # cuerpo negro sobre toda la mecha inferior de la blanca
    bull = (pc < po) & (cc > co) & (co <= po) & (cc >= ph)     # cuerpo blanco sobre toda la mecha superior de la negra
    out = [(start + int(i), "bear") for i in np.flatnonzero(bear)]
    out += [(start + int(i), "bull") for i in np.flatnonzero(bull)]
    return sorted(out)


def wick_zone(o, h, l, i: int, side: str) -> tuple[float, float]:
    """(mín., máx.) de la mecha envuelta: la de la vela anterior a la EOB i."""
    j = i - 1
    return (float(l[j]), float(o[j])) if side == "bear" else (float(o[j]), float(h[j]))
