"""Predicción de la vela semanal (perfil CRTology): qué lado del rango anterior tomará la semana, en qué zona y en qué
niveles se girarán el máximo y el mínimo, qué día suelen formarse, y la vela esquemática del escenario más probable.

Se calcula una vez por semana de trading (domingo 17:00 NY → viernes 17:00 NY) con las semanas cerradas y la apertura
del domingo, y vale para toda la semana: no cambia aunque el precio se mueva. Fuera de mercado (viernes 17:00 → domingo
17:00) es la de la semana que va a empezar, aún sin la apertura (se toma el cierre del viernes).

Todo sale de `scripts/prediccion_vela_semanal.py` (9.063 semanas de EURUSD, GBPUSD, NAS100, DJ30, SP500, XAUUSD y
XAGUSD, 2000-2026), validado walk-forward desde 2010 (cada año se predice solo con los anteriores):

- Relación CRT con la semana anterior, según el rango de la semana anterior y dónde cerró: acierta un 36 % frente al
  28 % de apostar siempre por lo más frecuente. La regresión logística y el bosque aleatorio con muchas más variables
  (rachas, momento de 4 y 12 semanas, tipo de vela, mes...) no pasan del 36-37 %: es el techo con estos datos.
- Zona del máximo y del mínimo: apertura ± los cuartiles de la excursión semanal (en medias de rango de 12 semanas).
  Contiene el extremo la mitad de las semanas (49-50 % fuera de muestra). Condicionarla al perfil de la semana anterior
  no la estrecha.
- Niveles de referencia: máximos y mínimos de las 4 semanas anteriores y los NWOG de esta semana y de las 4 anteriores
  (techo, suelo y CE). El extremo semanal se gira en uno de ellos más a menudo que en los mismos niveles desplazados
  (4 semanas: 50-52 % frente a 44-47 %; NWOG: 53-60 % frente a 43 %), pero elegir cuál de antemano no acierta más que la
  zona: por eso se dan los niveles que caen dentro de la zona, no un precio.
- Día del máximo y del mínimo: el más frecuente (máximo, viernes 31 %; mínimo, lunes 29 %; el domingo cuenta como
  lunes). Condicionarlo a la predicción CRT no lo mejora (30 % frente a 31 %); según el lado que acabe tomando la semana
  sí cambia mucho (si toma solo el PWH: máximo el viernes 44 % y mínimo el lunes 44 %).
- Vela -1 frente a vela -2 (criterio de las reglas de sesgo HTF: barrido del máximo o del mínimo y cierre dentro, o
  cierre con cuerpo fuera): se muestra como contexto, con lo que hizo la semana siguiente en el histórico, pero no
  cambia la predicción. Añadirla a la tabla empeoró la validación (log-loss 1,578 frente a 1,562; acierto 35 % frente
  a 36 %), porque lo que aporta ya lo recoge dónde cerró la vela -1. Y como regla de dirección semanal acierta un 51 %,
  menos que decir siempre alcista (55 %): tras un cierre con cuerpo por debajo de la vela -2, la siguiente semana fue
  alcista el 57 % de las veces (en semanal domina la reversión, no la continuación).
- La lente de Romeo (CRTology ep.2): lunes a miércoles, consolidación y manipulación (turtle soup de la consolidación)
  hacia un nivel clave semanal o diario emparejado con un viejo mínimo (o máximo); de miércoles a viernes, la explosión.
  Un nivel clave de un timeframe produce la expansión del inferior: semanal → diario, diario → H4, H4 → H1/M15 (el
  market maker model de ICT en ese timeframe). Se dibuja así, pero el reparto por días no es una ventaja: en el
  histórico el primer extremo cae de lunes a miércoles y el segundo de miércoles a viernes el 87 % de las semanas, y en
  un paseo aleatorio el 90 %. La ventaja está en el nivel donde gira la manipulación, no en el día.
- La dirección de la vela, su tipo y qué extremo se hace primero no se predicen mejor que el azar.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta

import numpy as np

CRT_NAMES = ("Interior", "Barre máximo y cierra dentro", "Barre mínimo y cierra dentro", "Rompe y cierra arriba",
             "Rompe y cierra abajo", "Exterior (barre ambos)")
CRT_SHORT = ("Interior", "Barre PWH y vuelve", "Barre PWL y vuelve", "Rompe PWH", "Rompe PWL", "Barre ambos")
RANGE_LABELS = ("pequeño", "normal", "grande")
CLOSE_LABELS = ("en el tercio bajo", "en el medio", "en el tercio alto")
DAYS = ("lunes", "martes", "miércoles", "jueves", "viernes")

# --- regenerar con: uv run --with scikit-learn --with openpyxl --with scipy python scripts/prediccion_vela_semanal.py ---
RANGE_CUTS = (0.80, 1.10)            # rango de la semana / media de las 12 últimas: tercios
CLOSE_CUTS = (1 / 3, 2 / 3)          # posición del cierre dentro del rango de la semana
WEEKS = 9063
YEARS = (2000, 2026)
TABLE = {                            # (tercio de rango, tercio de cierre): (semanas, probabilidad de cada CRT_NAMES)
    (0, 0): (777, (0.037, 0.069, 0.187, 0.165, 0.347, 0.194)),
    (0, 1): (997, (0.043, 0.114, 0.145, 0.267, 0.217, 0.214)),
    (0, 2): (1293, (0.036, 0.185, 0.065, 0.443, 0.092, 0.179)),
    (1, 0): (898, (0.097, 0.058, 0.298, 0.079, 0.375, 0.092)),
    (1, 1): (785, (0.108, 0.171, 0.161, 0.270, 0.210, 0.080)),
    (1, 2): (1293, (0.070, 0.275, 0.050, 0.432, 0.070, 0.102)),
    (2, 0): (1126, (0.202, 0.032, 0.347, 0.041, 0.332, 0.046)),
    (2, 1): (545, (0.277, 0.121, 0.182, 0.194, 0.189, 0.037)),
    (2, 2): (1349, (0.139, 0.273, 0.034, 0.471, 0.042, 0.040)),
}
BULL_RATE = 0.549                    # semanas alcistas en el histórico: la dirección no tiene ventaja
UP_Q = (0.20, 0.42, 0.73)            # (máximo - apertura) / media de rango: cuartiles 25, 50 y 75
DOWN_Q = (0.16, 0.38, 0.71)          # (apertura - mínimo) / media de rango
DAY_HIGH = (0.225, 0.152, 0.140, 0.168, 0.315)        # día del máximo semanal, lunes a viernes
DAY_LOW = (0.293, 0.168, 0.130, 0.156, 0.253)
DAY_BY_SIDE = {                       # lado del rango anterior que toma la semana: (día del máximo, día del mínimo)
    "pwh": ((0.082, 0.107, 0.158, 0.212, 0.441), (0.442, 0.200, 0.112, 0.111, 0.136)),
    "pwl": ((0.408, 0.196, 0.117, 0.111, 0.167), (0.117, 0.134, 0.154, 0.213, 0.382)),
    "ambos": ((0.250, 0.160, 0.114, 0.137, 0.339), (0.241, 0.142, 0.104, 0.144, 0.369)),
    "ninguno": ((0.203, 0.190, 0.170, 0.198, 0.240), (0.286, 0.176, 0.156, 0.173, 0.209)),
}
SIDE_OF = ("ninguno", "pwh", "pwl", "pwh", "pwl", "ambos")      # lado que toma cada relación CRT
SIDE_LABELS = {"pwh": "si toma solo el PWH", "pwl": "si toma solo el PWL", "ambos": "si toma los dos",
               "ninguno": "si se queda dentro"}
PREV_RULE = {                         # vela -1 frente a vela -2: (lectura de la regla de sesgo, semanas, % alcistas, % toma PWH, % toma PWL)
    "Interior": ("sin sesgo (interior)", 945, 0.522, 0.597, 0.541),
    "Barre máximo y cierra dentro": ("bajista (barrido del máximo)", 1419, 0.526, 0.434, 0.617),
    "Barre mínimo y cierra dentro": ("alcista (barrido del mínimo)", 1366, 0.569, 0.673, 0.364),
    "Rompe y cierra arriba": ("alcista (cierre con cuerpo arriba)", 2596, 0.549, 0.757, 0.247),
    "Rompe y cierra abajo": ("bajista (cierre con cuerpo abajo)", 1731, 0.566, 0.272, 0.666),
    "Exterior (barre ambos)": ("sin sesgo (barre ambos)", 999, 0.536, 0.475, 0.415),
}
MEAN_WEEKS = 12
LOOKBACK = 4                          # semanas anteriores cuyos máximos, mínimos y NWOG son niveles de referencia


@dataclass(frozen=True)
class RefLevel:
    name: str
    price: float


@dataclass(frozen=True)
class SketchCandle:
    """Vela esquemática del escenario más probable: precios y día (0 = lunes) del máximo y del mínimo."""
    scenario: str
    probability: float
    open: float
    high: float
    low: float
    close: float
    high_day: int
    low_day: int
    high_level: str                  # nivel de referencia en el que se gira el máximo ("" si ninguno en la zona)
    low_level: str


@dataclass(frozen=True)
class WeeklyForecast:
    week: date                       # lunes de la semana pronosticada
    pwh: float
    pwl: float
    range_rel: float                 # rango de la semana anterior / media de 12 semanas
    close_pos: float                 # 0 = cerró en el mínimo, 1 = en el máximo
    cell: tuple[int, int]
    probs: tuple[float, ...]         # una por CRT_NAMES
    samples: int
    mean_range: float = 0.0
    prev_close: float = 0.0
    prev_open: float = 0.0
    week_open: float | None = None   # apertura del domingo (antes de abrir, las zonas parten del cierre del viernes)
    levels: tuple[RefLevel, ...] = ()
    prev_relation: str = ""          # vela -1 frente a vela -2 (una de CRT_NAMES)
    progress: dict = field(default_factory=dict)

    # -- relación CRT ---------------------------------------------------------------------------------------------
    @property
    def ranked(self) -> list[tuple[str, float]]:
        order = np.argsort(self.probs)[::-1]
        return [(CRT_SHORT[i], self.probs[i]) for i in order]

    @property
    def top(self) -> int:
        return int(np.argmax(self.probs))

    @property
    def p_pwh(self) -> float:
        """Probabilidad de que la semana tome el máximo de la anterior (barrerlo o romperlo)."""
        return self.probs[1] + self.probs[3] + self.probs[5]

    @property
    def p_pwl(self) -> float:
        return self.probs[2] + self.probs[4] + self.probs[5]

    @property
    def headline(self) -> str:
        name, p = self.ranked[0]
        return f"{name} {p:.0%}"

    @property
    def sides(self) -> str:
        return f"PWH {self.p_pwh:.0%} · PWL {self.p_pwl:.0%}"

    # -- zonas y niveles ------------------------------------------------------------------------------------------
    @property
    def anchor(self) -> float:
        return self.prev_close if self.week_open is None else self.week_open

    @property
    def high_zone(self) -> tuple[float, float, float]:
        """(inicio, mediana, fin) de la zona del máximo: la mitad de las semanas lo hace dentro."""
        return tuple(self.anchor + q * self.mean_range for q in UP_Q)

    @property
    def low_zone(self) -> tuple[float, float, float]:
        return tuple(self.anchor - q * self.mean_range for q in DOWN_Q)

    def zone_levels(self, side: str) -> list[RefLevel]:
        """Niveles de referencia dentro de la zona del máximo (`high`) o del mínimo (`low`), del más cercano a la mediana."""
        zone = self.high_zone if side == "high" else self.low_zone
        lo, hi = min(zone[0], zone[2]), max(zone[0], zone[2])
        inside = [lv for lv in self.levels if lo <= lv.price <= hi]
        return sorted(inside, key=lambda lv: abs(lv.price - zone[1]))

    # -- días -----------------------------------------------------------------------------------------------------
    @property
    def high_day(self) -> tuple[str, float]:
        i = int(np.argmax(DAY_HIGH))
        return DAYS[i], DAY_HIGH[i]

    @property
    def low_day(self) -> tuple[str, float]:
        i = int(np.argmax(DAY_LOW))
        return DAYS[i], DAY_LOW[i]

    @property
    def days(self) -> str:
        (dh, ph), (dl, pl) = self.high_day, self.low_day
        return f"Máx. {dh[:3]} {ph:.0%} · Mín. {dl[:3]} {pl:.0%}"

    # -- vela esquemática -----------------------------------------------------------------------------------------
    def sketch(self) -> SketchCandle:
        """Vela del escenario CRT más probable: extremos en la mediana de su zona (ajustados para que respeten el
        escenario: si rompe el PWH, el máximo pasa del PWH) y pegados al nivel de referencia más cercano de la zona;
        días, los más frecuentes cuando la semana toma ese lado."""
        s, e, o = self.top, self.mean_range, self.anchor
        side = SIDE_OF[s]
        hi, lo = self.high_zone[1], self.low_zone[1]
        takes_h, takes_l = side in ("pwh", "ambos"), side in ("pwl", "ambos")
        hi = max(hi, self.pwh + 0.10 * e) if takes_h else min(hi, self.pwh - 0.05 * e)
        lo = min(lo, self.pwl - 0.10 * e) if takes_l else max(lo, self.pwl + 0.05 * e)
        hi, lo = max(hi, o + 0.05 * e), min(lo, o - 0.05 * e)
        hi, hname = self._snap(hi, "high", lambda p: (p > self.pwh) == takes_h and p > o)
        lo, lname = self._snap(lo, "low", lambda p: (p < self.pwl) == takes_l and p < o)
        r = hi - lo
        close = {0: lo + 0.5 * r, 1: min(self.pwh, hi) - 0.35 * r, 2: max(self.pwl, lo) + 0.35 * r,
                 3: hi - 0.15 * r, 4: lo + 0.15 * r, 5: o}[s]
        dh, dl = DAY_BY_SIDE[side]
        return SketchCandle(CRT_SHORT[s], self.probs[s], o, hi, lo, close, int(np.argmax(dh)), int(np.argmax(dl)),
                            hname, lname)

    def _snap(self, target: float, side: str, ok) -> tuple[float, str]:
        """El nivel de referencia de la zona más cercano a `target` que respete el escenario (o el propio target)."""
        cands = [lv for lv in self.zone_levels(side) if ok(lv.price)]
        if not cands:
            return target, ""
        best = min(cands, key=lambda lv: abs(lv.price - target))
        return best.price, best.name

    # -- textos ---------------------------------------------------------------------------------------------------
    def zone_text(self, side: str, fmt=lambda x: f"{x:g}") -> str:
        zone = self.high_zone if side == "high" else self.low_zone
        names = ", ".join(f"{lv.name} {fmt(lv.price)}" for lv in self.zone_levels(side)[:4]) or "ningún nivel de referencia dentro"
        a, b = sorted((zone[0], zone[2]))
        return f"{fmt(a)} - {fmt(b)} (mediana {fmt(zone[1])}); niveles: {names}"

    @property
    def prev_text(self) -> str:
        """Vela -1 frente a -2: lectura de la regla de sesgo y qué hizo la semana siguiente en el histórico."""
        if self.prev_relation not in PREV_RULE:
            return ""
        rule, n, up, th, tl = PREV_RULE[self.prev_relation]
        return (f"Vela -1 frente a -2: {self.prev_relation.lower()} → regla de sesgo {rule}; en {_miles(n)} semanas así, "
                f"la siguiente fue alcista el {up:.0%} (base {BULL_RATE:.0%}), tomó el PWH el {th:.0%} y el PWL el {tl:.0%}")

    def lens_text(self, fmt=lambda x: f"{x:g}") -> str:
        """Lente de Romeo: dónde se espera la manipulación y hacia dónde la explosión (market maker model del TF inferior)."""
        k = self.sketch()
        bull = k.close >= k.open
        man, exp = (k.low, k.high) if bull else (k.high, k.low)
        mlev, elev = (k.low_level, k.high_level) if bull else (k.high_level, k.low_level)
        old = "un viejo mínimo" if bull else "un viejo máximo"
        return (f"Manipulación lun-mié {'a la baja' if bull else 'al alza'} hacia {fmt(man)}"
                f"{' (' + mlev + ')' if mlev else ''}, nivel clave a emparejar con {old}; explosión "
                f"{'alcista' if bull else 'bajista'} mié-vie hacia {fmt(exp)}{' (' + elev + ')' if elev else ''}: MMM "
                f"{'alcista' if bull else 'bajista'} en D1 si el nivel es semanal, en H4 si es diario")

    def summary(self, fmt=lambda x: f"{x:g}") -> str:
        """Una línea: lo que se pone en el Excel y en el registro."""
        k = self.sketch()
        return (f"{self.headline} ({self.sides}) · Máximo en {self.zone_text('high', fmt)} · Mínimo en "
                f"{self.zone_text('low', fmt)} · Vela esquemática: mínimo el {DAYS[k.low_day]} en {fmt(k.low)}"
                f"{' (' + k.low_level + ')' if k.low_level else ''}, máximo el {DAYS[k.high_day]} en {fmt(k.high)}"
                f"{' (' + k.high_level + ')' if k.high_level else ''}" + (f" · {self.prev_text}" if self.prev_text else ""))

    @property
    def reason(self) -> str:
        r, c = self.cell
        (n1, p1), (n2, p2) = self.ranked[:2]
        lead = "PWH" if self.p_pwh > self.p_pwl else "PWL"
        k = self.sketch()
        side = SIDE_OF[self.top]
        h, l = DAY_BY_SIDE[side]
        opened = "la apertura del domingo" if self.week_open is not None else "el cierre del viernes (aún sin abrir)"
        return (f"Semana del {self.week:%d/%m}. La anterior tuvo un rango {RANGE_LABELS[r]} ({self.range_rel:.2f}× la media de "
                f"{MEAN_WEEKS} semanas) y cerró {CLOSE_LABELS[c]} de su rango ({self.close_pos:.0%}). En las {_miles(self.samples)} "
                f"semanas históricas con ese perfil lo más frecuente fue «{n1}» ({p1:.0%}), seguido de «{n2}» ({p2:.0%}). "
                f"Lado con más probabilidad de ser tomado: {lead} (PWH {self.pwh:g}: {self.p_pwh:.0%}, PWL {self.pwl:g}: "
                f"{self.p_pwl:.0%}). Zonas, desde {opened}: máximo {self.zone_text('high')}; mínimo "
                f"{self.zone_text('low')}. Cada zona contiene el extremo la mitad de las semanas; los niveles son los "
                f"máximos y mínimos de las {LOOKBACK} semanas anteriores y los NWOG (techo, suelo y CE) de esta y de las "
                f"{LOOKBACK} anteriores. Día: en general el máximo semanal se hace el viernes ({DAY_HIGH[4]:.0%}) y el "
                f"mínimo el lunes ({DAY_LOW[0]:.0%}); {SIDE_LABELS[side]}, el máximo el {DAYS[int(np.argmax(h))]} "
                f"({max(h):.0%}) y el mínimo el {DAYS[int(np.argmax(l))]} ({max(l):.0%}). Vela esquemática del escenario "
                f"«{k.scenario}»: mínimo el {DAYS[k.low_day]} hacia {k.low:g}{' (' + k.low_level + ')' if k.low_level else ''}, "
                f"máximo el {DAYS[k.high_day]} hacia {k.high:g}{' (' + k.high_level + ')' if k.high_level else ''}. "
                f"Lente de Romeo: {self.lens_text()}. "
                f"{self.prev_text + ' (contexto: no cambia la predicción, porque en la validación no la mejoró). ' if self.prev_text else ''}"
                f"La dirección por sí sola no se pronostica: el {BULL_RATE:.0%} de las semanas son alcistas y ningún "
                f"modelo lo mejoró. Validado walk-forward desde 2010 con {_miles(WEEKS)} semanas de 7 activos "
                f"({YEARS[0]}-{YEARS[1]}).")


def _miles(n: int) -> str:
    return f"{n:,}".replace(",", ".")


def reference_levels(o, h, l, c, week_open: float | None) -> tuple[RefLevel, ...]:
    """Máximos y mínimos de las 4 semanas cerradas más recientes y NWOG (techo, suelo, CE) de esta y de las 4 anteriores.

    `o, h, l, c`: semanas cerradas, de la más antigua a la más reciente."""
    n = len(h)
    out: list[RefLevel] = []
    for k in range(1, min(LOOKBACK, n) + 1):
        out.append(RefLevel("PWH" if k == 1 else f"Máx. sem. -{k}", float(h[n - k])))
        out.append(RefLevel("PWL" if k == 1 else f"Mín. sem. -{k}", float(l[n - k])))
    gaps = []
    if week_open is not None and n:
        gaps.append(("NWOG", float(c[n - 1]), float(week_open)))
    for k in range(1, LOOKBACK + 1):
        if n - k - 1 >= 0:
            gaps.append((f"NWOG -{k}", float(c[n - k - 1]), float(o[n - k])))
    for name, a, b in gaps:
        if a == b:
            continue
        out += [RefLevel(f"{name} techo", max(a, b)), RefLevel(f"{name} suelo", min(a, b)), RefLevel(f"{name} CE", (a + b) / 2)]
    seen, unique = set(), []
    for lv in out:
        key = round(lv.price, 6)
        if key not in seen:
            seen.add(key)
            unique.append(lv)
    return tuple(unique)


def predict(o, h, l, c, week: date, week_open: float | None = None) -> WeeklyForecast | None:
    """Predicción de la semana `week` con las semanas cerradas anteriores (`o, h, l, c`, de la más antigua a la más
    reciente; hacen falta 12) y, si ya abrió, su apertura."""
    o, h, l, c = (np.asarray(x, dtype=float) for x in (o, h, l, c))
    if len(h) < MEAN_WEEKS:
        return None
    rng = float(h[-1] - l[-1])
    mean = float((h[-MEAN_WEEKS:] - l[-MEAN_WEEKS:]).mean())
    if rng <= 0 or mean <= 0:
        return None
    range_rel = rng / mean
    close_pos = float((c[-1] - l[-1]) / rng)
    cell = (int(np.digitize(range_rel, RANGE_CUTS)), int(np.digitize(close_pos, CLOSE_CUTS)))
    samples, probs = TABLE[cell]
    prev_rel = _relation(h[-1], l[-1], c[-1], h[-2], l[-2]) if len(h) >= 2 else ""
    return WeeklyForecast(week, float(h[-1]), float(l[-1]), range_rel, close_pos, cell, tuple(probs), samples, mean,
                          float(c[-1]), float(o[-1]), None if week_open is None else float(week_open),
                          reference_levels(o, h, l, c, week_open), prev_rel)


def _relation(h, l, c, ph, pl) -> str:
    up, down = h > ph, l < pl
    if up and down:
        return CRT_NAMES[5]
    if up:
        return CRT_NAMES[3] if c > ph else CRT_NAMES[1]
    if down:
        return CRT_NAMES[4] if c < pl else CRT_NAMES[2]
    return CRT_NAMES[0]


def trading_monday(ny: datetime) -> date:
    """Lunes de la semana de trading de una hora de NY: domingo 17:00 → viernes 17:00; el fin de semana, la siguiente."""
    shifted = ny + timedelta(hours=7)                     # domingo 17:00 NY → lunes 00:00
    monday = shifted.date() - timedelta(days=shifted.weekday())
    return monday + timedelta(days=7) if shifted.weekday() >= 5 else monday


def market_open(ny: datetime) -> bool:
    """¿Ha abierto ya la semana de trading de `ny`? (domingo 17:00 NY a viernes 17:00 NY)."""
    return ny >= datetime.combine(trading_monday(ny), datetime.min.time()) - timedelta(hours=7)


def bar_monday(ny_start: datetime) -> date:
    """Lunes de una vela W1 (empieza el domingo a las 00:00 del servidor = sábado 17:00 NY, o el domingo)."""
    d = (ny_start + timedelta(hours=31)).date()
    return d - timedelta(days=d.weekday())


def forecast(ts, o, h, l, c, ahead: int, now_ny: datetime) -> WeeklyForecast | None:
    """Predicción de la semana de `now_ny` con velas W1 (ts del servidor; `ahead` = segundos servidor - NY)."""
    ts, o, h, l, c = (np.asarray(x) for x in (ts, o, h, l, c))
    if len(ts) == 0:
        return None
    target = trading_monday(now_ny)
    mondays = [bar_monday(datetime(1970, 1, 1) + timedelta(seconds=int(t) - int(ahead))) for t in ts]
    closed = [i for i, m in enumerate(mondays) if m < target]
    current = [i for i, m in enumerate(mondays) if m == target]
    week_open = float(o[current[-1]]) if current else None
    fc = predict(o[closed], h[closed], l[closed], c[closed], target, week_open)
    if fc is None or not current:
        return fc
    i, last = current[-1], closed[-1]
    return replace(fc, progress={"pwh": bool(h[i] > h[last]), "pwl": bool(l[i] < l[last])})
