"""EOB: patrones de dos velas que se marcan en el gráfico (botón EOB), cada uno con su lado alcista y bajista.

Tipo "mecha" (recuadro amarillo): el CUERPO de la vela envuelve por completo la MECHA de la anterior, de color contrario.
  Bajista: tras una blanca, una negra que abre en o por encima de la apertura de la blanca (la base de su cuerpo) y
           cierra en o por debajo de su mínimo: su cuerpo envuelve la mecha inferior de la blanca.
  Alcista: tras una negra, una blanca que abre en o por debajo de la apertura de la negra (el techo de su cuerpo) y
           cierra en o por encima de su máximo: su cuerpo envuelve la mecha superior de la negra.
  El recuadro va sobre la mecha envuelta y empieza en la vela anterior.

Tipo "cuerpo" (recuadro azul): la MECHA de la vela cubre por completo el CUERPO de la anterior.
  Bajista: una negra cuya mecha superior cubre todo el cuerpo de la anterior: su máximo llega al techo de ese cuerpo y
           su apertura (el techo de su propio cuerpo) queda en o por debajo de la base de ese cuerpo.
  Alcista: una blanca cuya mecha inferior cubre todo el cuerpo de la anterior: su mínimo llega a la base de ese cuerpo
           y su apertura queda en o por encima del techo de ese cuerpo.
  No vale si la EOB barre el otro extremo de la anterior: la bajista no puede bajar del mínimo de la anterior (ese
  barrido del mínimo es señal alcista) y la alcista no puede superar su máximo.
  El recuadro va sobre esa mecha (la que cubre el cuerpo) y empieza en la propia vela EOB.

Filtro de mecha (min_wick_pct, 0-50 %): la mecha que marca el recuadro debe medir al menos ese % del tamaño total
(máximo - mínimo) de su vela: la de C1 en el tipo "mecha" y la de C2 en el tipo "cuerpo". Con 0 vale cualquier mecha.
"""
from __future__ import annotations

from typing import NamedTuple

import numpy as np

DEFAULT_EOB_BARS = 1000      # velas (las últimas descargadas) en las que se buscan
DEFAULT_EOB_BOX_BARS = 5     # largo, en velas, de los recuadros
EOB_KINDS = ("mecha", "cuerpo")
DEFAULT_EOB_COLORS = {"mecha": "#FFD60A", "cuerpo": "#2979FF"}   # amarillo y azul
DEFAULT_EOB_FILL = True
DEFAULT_EOB_OPACITY = 10     # % de opacidad del relleno: muy sutil
DEFAULT_EOB_MIN_WICK = 0     # % mínimo de la mecha marcada respecto al tamaño de su vela (0: cualquiera)
MAX_EOB_MIN_WICK = 50


class Eob(NamedTuple):
    index: int               # vela EOB (la segunda del patrón)
    side: str                # "bull" o "bear"
    kind: str                # "mecha" o "cuerpo"
    x0: int                  # vela donde empieza el recuadro
    lo: float                # recuadro: de lo a hi
    hi: float


def find_eob(o, h, l, c, last_n: int | None = DEFAULT_EOB_BARS, min_wick_pct: float = DEFAULT_EOB_MIN_WICK) -> list[Eob]:
    """Los EOB de los dos tipos entre las últimas last_n velas (None o 0: todas), ordenados por vela, cuya mecha
    marcada mide al menos min_wick_pct % de su vela."""
    o, h, l, c = (np.asarray(a, dtype=float) for a in (o, h, l, c))
    n = len(c)
    if n < 2:
        return []
    start = 1 if not last_n else max(1, n - int(last_n))
    sl, pv = slice(start, n), slice(start - 1, n - 1)
    co, ch, cl, cc = o[sl], h[sl], l[sl], c[sl]
    po, ph, pl, pc = o[pv], h[pv], l[pv], c[pv]
    ptop, pbot = np.maximum(po, pc), np.minimum(po, pc)
    up, down = cc > co, cc < co
    masks = (
        ("mecha", "bear", (pc > po) & down & (co >= po) & (cc <= pl)),
        ("mecha", "bull", (pc < po) & up & (co <= po) & (cc >= ph)),
        ("cuerpo", "bear", down & (ch >= ptop) & (co <= pbot) & (cl >= pl)),   # sin barrer el mínimo de la anterior
        ("cuerpo", "bull", up & (cl <= pbot) & (co >= ptop) & (ch <= ph)),     # sin barrer el máximo de la anterior
    )
    out: list[Eob] = []
    for kind, side, mask in masks:
        for k in np.flatnonzero(mask):
            i = start + int(k)
            if kind == "mecha":            # la mecha envuelta, en la vela anterior
                lo, hi = (l[i - 1], o[i - 1]) if side == "bear" else (o[i - 1], h[i - 1])
                x0 = i - 1
            else:                          # la mecha de la EOB que cubre el cuerpo anterior
                lo, hi = (o[i], h[i]) if side == "bear" else (l[i], o[i])
                x0 = i
            if min_wick_pct > 0:
                size = h[x0] - l[x0]
                if size <= 0 or (hi - lo) / size * 100 < min_wick_pct - 1e-9:
                    continue
            out.append(Eob(i, side, kind, x0, float(lo), float(hi)))
    return sorted(out)
