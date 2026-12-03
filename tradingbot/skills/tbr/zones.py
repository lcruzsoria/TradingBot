"""TBR (Time-Based Ranges): zonas horarias del día en hora de Nueva York y sus niveles.

Cada zona (Asia, London, NY Open...) es una franja horaria fija en hora de Nueva York. Para cada día y
zona se calcula el máximo (High), el mínimo (Low) y el punto medio (50 %) de las velas de esa franja: la zona se dibuja
como una caja del Low al High. Cuando la franja termina, cada nivel sale del borde derecho de la caja y se extiende
hasta que una vela posterior lo "toma" (lo toca o lo atraviesa); si ninguna lo ha tomado aún, llega al borde derecho.

Las velas llegan con la hora del servidor del broker. `server_minus_ny` es cuánto va el servidor por delante de Nueva
York (en los brokers con cierre en Nueva York, como Vantage, siempre 7 h, también al cambiar de horario).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date

import numpy as np


DAY = 86_400
EXTEND_BARS = 8          # un nivel aún no tomado se prolonga hasta este margen a la derecha de la última vela

# Valores por defecto (se cambian en tradingbot.env, bloque TBR)
DEFAULT_SHOW = False
DEFAULT_DAYS = 10
DEFAULT_OPACITY = 12     # % de opacidad del relleno de las zonas (traslúcido)
DEFAULT_LINE_OPACITY = 60   # % de opacidad de las líneas High, Low y 50 %
DEFAULT_MAX_TF_MINUTES = 60
DEFAULT_DAY_START = 17 * 60   # cambio de día de trading (minutos NY; los índices USA, 18:00): los niveles sin tomar se cortan en el del día siguiente
DEFAULT_ZONES = (        # zonas de trabajo: clave, nombre, horario NY, color
    ("ASIA", "Asia", "20:00-00:00", "#FFD60A"),
    ("LONDON", "London", "02:00-05:00", "#FF3B30"),
    ("NY_AM", "NY Open", "10:00-12:00", "#00C853"),
)
KNOWN_ZONES = DEFAULT_ZONES + (   # definidas pero no activas por defecto (la skill Pattern usa NY_PM como límite de NY Open)
    ("PRE_MKT", "Pre-Mkt", "07:00-09:00", "#B3E5FC"),
    ("PRE_NY", "RTH", "09:00-10:00", "#9E9E9E"),
    ("NY_PM", "NY-PM", "13:30-16:30", "#A64DFF"),
)

HOURS = re.compile(r"^\s*(\d{1,2}):(\d{2})\s*-\s*(\d{1,2}):(\d{2})\s*$")
COLOR = re.compile(r"^#[0-9A-Fa-f]{6}$")


@dataclass(frozen=True)
class Zone:
    key: str
    name: str
    start: int           # minutos desde medianoche (hora de NY)
    end: int
    color: str           # #RRGGBB
    box: bool = True     # dibuja la caja de la zona (False: solo sus niveles High y Low)
    mid: bool = True     # dibuja el 50 % de la zona
    opacity: float | None = None   # opacidad propia del relleno (0-1); None: la general TBR_OPACITY
    draw: bool = True    # False: la zona se calcula (los setups la usan) pero no se dibuja en el gráfico

    @property
    def minutes(self) -> int:
        """Duración; si termina a la misma hora o antes que empieza, acaba al día siguiente (20:00-00:00 = 4 h)."""
        return (self.end - self.start) % 1440 or 1440

    @property
    def hours(self) -> str:
        return f"{self.start // 60:02d}:{self.start % 60:02d}-{self.end // 60:02d}:{self.end % 60:02d}"


@dataclass(frozen=True)
class Level:
    kind: str            # "high", "low" o "mid" (50 %)
    price: float
    x0: float            # desde el final de la zona (índice de vela)...
    x1: float            # ...hasta la vela que lo toma, o el borde derecho si sigue intacto
    taken: bool


@dataclass(frozen=True)
class Session:
    zone: Zone
    day: date            # día (hora de NY) en que empieza la zona
    x0: float            # bordes de la zona en el eje del gráfico (índice de vela +- 0,5)
    x1: float
    complete: bool       # False mientras la franja sigue en curso (aún sin niveles)
    high: float          # caja de la zona: del Low al High de sus velas (en curso: lo que va de franja)
    low: float
    levels: tuple[Level, ...] = ()


def parse_hours(text: str, key: str = "HOURS") -> tuple[int, int]:
    match = HOURS.match(text or "")
    if not match:
        raise ValueError(f"TBR_{key}={text!r}: usa el formato HH:MM-HH:MM (por ejemplo 20:00-00:00).")
    h0, m0, h1, m1 = (int(g) for g in match.groups())
    if h0 > 23 or h1 > 24 or m0 > 59 or m1 > 59 or (h1 == 24 and m1):
        raise ValueError(f"TBR_{key}={text!r}: hora no válida.")
    return h0 * 60 + m0, (h1 * 60 + m1) % 1440


def zones_from_settings(settings, keys: list[str] | None = None, overrides=None) -> list[Zone]:
    """Zonas del bloque TBR de tradingbot.env (`settings` ya sin el prefijo TBR_).

    `keys`: otras zonas a leer (por su clave) en lugar de las de TBR_ZONES; sirve para consultar el horario de una zona que
    no está activa (por ejemplo NY_PM, que marca el límite de NY Open).
    `overrides`: ajustes de una estrategia (además de `<CLAVE>_HOURS`, `<CLAVE>_BOX=false` quita la caja de la zona, `<CLAVE>_MID=false` su 50 % y `<CLAVE>_DRAW=false` no la dibuja)
     (por ejemplo `env.section("CRT_TBR")`) con su propio horario para una zona (`<CLAVE>_HOURS`, p. ej. NY_AM_HOURS):
    esa estrategia usa ese horario y el resto, el de TBR_<CLAVE>_HOURS.
    """
    defaults = {key: (name, hours, color) for key, name, hours, color in KNOWN_ZONES}
    keys = [k.upper() for k in (keys if keys is not None else settings.get_list("ZONES", [z[0] for z in DEFAULT_ZONES]))]
    zones = []
    for key in keys:
        name, hours, color = defaults.get(key, (key.replace("_", " ").title(), None, None))
        hours = settings.get(f"{key}_HOURS", hours)
        if overrides is not None:
            hours = overrides.get(f"{key}_HOURS", hours)
        color = settings.get(f"{key}_COLOR", color)
        if hours is None or color is None:
            raise ValueError(f"La zona TBR {key} necesita TBR_{key}_HOURS y TBR_{key}_COLOR en tradingbot.env.")
        if not COLOR.match(color):
            raise ValueError(f"TBR_{key}_COLOR={color!r}: usa un color #RRGGBB.")
        start, end = parse_hours(hours, f"{key}_HOURS")
        own = overrides if overrides is not None else settings
        opacity = settings.get_float(f"{key}_OPACITY")
        if opacity is not None and not 0 <= opacity <= 100:
            raise ValueError(f"TBR_{key}_OPACITY={opacity:g} debe estar entre 0 y 100 (%).")
        zones.append(Zone(key, settings.get(f"{key}_NAME", name), start, end, color.upper(),
                          own.get_bool(f"{key}_BOX", True), own.get_bool(f"{key}_MID", True),
                          None if opacity is None else opacity / 100, own.get_bool(f"{key}_DRAW", True)))
    return zones


def compute(ts, high, low, zones: list[Zone], server_ahead: int, tf_minutes: int,
            days: int = DEFAULT_DAYS, day_start: int = DEFAULT_DAY_START) -> list[Session]:
    """Zonas y niveles de los últimos `days` días (naturales, en hora de NY).

    `ts` son las horas de apertura de las velas (servidor, segundos), ordenadas. Una vela pertenece a la zona si se
    solapa con ella (así H1 también recoge la franja 13:30-16:30). `day_start`: hora de NY (minutos) del cambio de día de
    trading del mercado. Los niveles High / Low / 50 % sin tomar se dejan de dibujar en el cambio de día que cierra el día de
    trading siguiente al de la zona (London del lunes: hasta el martes a las 17:00 / 18:00; el viernes pasa al lunes). Solo el
    dibujo: `taken` mira todas las velas.
    """
    n = len(ts)
    if n == 0 or not zones or days <= 0:
        return []
    ny = np.asarray(ts, dtype=np.int64) - int(server_ahead)
    high, low = np.asarray(high, dtype=float), np.asarray(low, dtype=float)
    tf = int(tf_minutes) * 60
    last_day = int(ny[-1] // DAY)
    out: list[Session] = []
    for day in range(last_day - days + 1, last_day + 1):
        for zone in zones:
            start = day * DAY + zone.start * 60
            end = start + zone.minutes * 60
            i0 = int(np.searchsorted(ny, start - tf, "right"))      # primera vela que termina después del inicio
            i1 = int(np.searchsorted(ny, end, "left"))              # velas que empiezan antes del final
            if i1 <= i0:
                continue                                            # sin velas (fin de semana, festivo...)
            complete = i1 < n or int(ny[-1]) + tf >= end
            x0, x1 = i0 - 0.5, i1 - 0.5
            hi, lo = float(high[i0:i1].max()), float(low[i0:i1].min())
            levels: tuple[Level, ...] = ()
            if complete:
                mid = (hi + lo) / 2
                after_h, after_l = high[i1:], low[i1:]
                cap = _day_after_cap(ny, end, day_start * 60)
                levels = tuple(_level(kind, price, hit, x1, i1, n, cap) for kind, price, hit in (
                    ("high", hi, after_h >= hi),
                    ("low", lo, after_l <= lo),
                    ("mid", mid, (after_l <= mid) & (after_h >= mid)),
                ))
            out.append(Session(zone, date.fromordinal(date(1970, 1, 1).toordinal() + day), x0, x1, complete, hi, lo,
                               levels))
    return out


def _day_after_cap(ny: np.ndarray, end: int, ds: int) -> float:
    """Hasta dónde (x) llegan los niveles sin tomar de una zona que acaba en `end` (NY, s): el cambio de día que cierra el día de
    trading siguiente al de la zona. Si ese día aún no ha terminado, hasta el borde (inf)."""
    n = len(ny)
    first = -((ds - end) // DAY) * DAY + ds                         # primer cambio de día a la hora de la zona o después
    j = int(np.searchsorted(ny, first, "left"))                     # primera vela del día de trading siguiente (tras el fin de semana)
    if j >= n:
        return float("inf")
    close = ((int(ny[j]) - ds) // DAY + 1) * DAY + ds               # cambio de día que cierra ese día de trading
    stop = int(np.searchsorted(ny, close, "left"))
    return stop - 0.5 if stop < n else float("inf")


def _level(kind: str, price: float, hit: np.ndarray, x0: float, i1: int, n: int, cap: float = float("inf")) -> Level:
    idx = np.flatnonzero(hit)
    if idx.size:
        return Level(kind, price, x0, float(min(i1 + idx[0], cap)), True)
    return Level(kind, price, x0, float(min(n - 1 + EXTEND_BARS, cap)), False)
