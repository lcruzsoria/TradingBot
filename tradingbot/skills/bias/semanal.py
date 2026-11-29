"""Predicción de la vela semanal (perfil CRTology): cómo se relacionará la semana con el rango de la semana anterior.

Se calcula una vez por semana de trading (domingo 17:00 NY → viernes 17:00 NY) con la última semana cerrada y vale para
toda la semana: no cambia aunque el precio se mueva. Fuera de mercado (viernes 17:00 → domingo 17:00) ya es la de la
semana que va a empezar.

El modelo es la tabla de frecuencias de `scripts/prediccion_vela_semanal.py` (9.063 semanas de EURUSD, GBPUSD, NAS100,
DJ30, SP500, XAUUSD y XAGUSD, 2000-2026). En la validación walk-forward desde 2010 fue lo único que batió a la clase más
frecuente: acierta la relación CRT un 36 % frente al 28 %. La dirección, el tipo de vela y qué extremo se forma primero
no se pudieron predecir mejor que el azar, así que no se pronostican.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

import numpy as np

CRT_NAMES = ("Interior", "Barre máximo y cierra dentro", "Barre mínimo y cierra dentro", "Rompe y cierra arriba",
             "Rompe y cierra abajo", "Exterior (barre ambos)")
CRT_SHORT = ("Interior", "Barre PWH y vuelve", "Barre PWL y vuelve", "Rompe PWH", "Rompe PWL", "Barre ambos")
RANGE_LABELS = ("pequeño", "normal", "grande")
CLOSE_LABELS = ("en el tercio bajo", "en el medio", "en el tercio alto")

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
MEAN_WEEKS = 12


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
    progress: dict = field(default_factory=dict)   # lo que lleva hecho la semana en curso (pwh / pwl tomados)

    @property
    def ranked(self) -> list[tuple[str, float]]:
        order = np.argsort(self.probs)[::-1]
        return [(CRT_SHORT[i], self.probs[i]) for i in order]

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

    @property
    def reason(self) -> str:
        r, c = self.cell
        (n1, p1), (n2, p2) = self.ranked[:2]
        lead = "PWH" if self.p_pwh > self.p_pwl else "PWL"
        return (f"Semana del {self.week:%d/%m}. La anterior tuvo un rango {RANGE_LABELS[r]} ({self.range_rel:.2f}× la media de "
                f"{MEAN_WEEKS} semanas) y cerró {CLOSE_LABELS[c]} de su rango ({self.close_pos:.0%}). En las {_miles(self.samples)} "
                f"semanas históricas con ese perfil lo más frecuente fue «{n1}» ({p1:.0%}), seguido de «{n2}» ({p2:.0%}). "
                f"Lado con más probabilidad de ser tomado: {lead} (PWH {self.pwh:g}: {self.p_pwh:.0%}, PWL {self.pwl:g}: "
                f"{self.p_pwl:.0%}). La dirección no se pronostica: en el histórico el {BULL_RATE:.0%} de las semanas son "
                f"alcistas, y ningún modelo lo mejoró. Validado walk-forward desde 2010 con {_miles(WEEKS)} semanas de 7 activos "
                f"({YEARS[0]}-{YEARS[1]}): acierta la relación CRT un 36 % frente al 28 % de apostar siempre lo más frecuente.")


def _miles(n: int) -> str:
    return f"{n:,}".replace(",", ".")


def trading_monday(ny: datetime) -> date:
    """Lunes de la semana de trading de una hora de NY: domingo 17:00 → viernes 17:00; el fin de semana, la siguiente."""
    shifted = ny + timedelta(hours=7)                     # domingo 17:00 NY → lunes 00:00
    monday = shifted.date() - timedelta(days=shifted.weekday())
    return monday + timedelta(days=7) if shifted.weekday() >= 5 else monday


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
    if len(closed) < MEAN_WEEKS:
        return None
    closed = closed[-MEAN_WEEKS:]
    last = closed[-1]
    ranges = h[closed] - l[closed]
    rng = float(h[last] - l[last])
    mean = float(ranges.mean())
    if rng <= 0 or mean <= 0:
        return None
    range_rel = rng / mean
    close_pos = float((c[last] - l[last]) / rng)
    cell = (int(np.digitize(range_rel, RANGE_CUTS)), int(np.digitize(close_pos, CLOSE_CUTS)))
    samples, probs = TABLE[cell]
    progress: dict = {}
    current = [i for i, m in enumerate(mondays) if m == target]
    if current:
        i = current[-1]
        progress = {"pwh": bool(h[i] > h[last]), "pwl": bool(l[i] < l[last])}
    return WeeklyForecast(target, float(h[last]), float(l[last]), range_rel, close_pos, cell, tuple(probs), samples, progress)
