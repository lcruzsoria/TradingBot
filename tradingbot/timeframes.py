"""Timeframes disponibles en la interfaz.

Claves internas: 1m 3m 5m 15m 30m 45m 1h 90m 3h 4h 6h 7h 12h 1d 1w. En pantalla se ven como
M1 M3 M5 M15 M30 M45 H1 M90 H3 H4 H6 H7 H12 1D 1W.

MT5 no tiene M45, M90 ni H7, así que se construyen agrupando velas de otro timeframe (ver DERIVED y
datasource.aggregate_candles); 6h también se agrupa (desde 1h) para que empiece a las 18:00 de Nueva York.
"""
from __future__ import annotations

# clave -> minutos que dura la vela
TIMEFRAMES: dict[str, int] = {
    "1m": 1, "3m": 3, "5m": 5, "15m": 15, "30m": 30, "45m": 45,
    "1h": 60, "90m": 90, "3h": 180, "4h": 240, "6h": 360, "7h": 420, "12h": 720,
    "1d": 1440, "1w": 10080,
}
DEFAULT_TIMEFRAME = "15m"

# clave -> constante del módulo MetaTrader5
NATIVE: dict[str, str] = {
    "1m": "TIMEFRAME_M1", "3m": "TIMEFRAME_M3", "5m": "TIMEFRAME_M5", "15m": "TIMEFRAME_M15", "30m": "TIMEFRAME_M30",
    "1h": "TIMEFRAME_H1", "3h": "TIMEFRAME_H3", "4h": "TIMEFRAME_H4", "12h": "TIMEFRAME_H12",
    "1d": "TIMEFRAME_D1", "1w": "TIMEFRAME_W1",
}

# timeframes que MT5 no ofrece y se construyen a partir de otro: clave -> timeframe base
DERIVED: dict[str, str] = {"7h": "1h", "45m": "15m", "90m": "15m", "6h": "1h"}

# 45m, 90m y 6h siguen las sesiones y los cuartos de Quarterly Theory: empiezan a las 18:00 de Nueva York (01:00 del servidor,
# que va 7 h por delante). Con ancla = su desfase en segundos desde la medianoche del servidor (ver aggregate_candles)
SESSION_ANCHORED: dict[str, int] = {"45m": 3600, "90m": 3600, "6h": 3600}

# Timeframes que solo salen en el selector de ciertos perfiles, y los que ese perfil quita: estrategia -> (añade, quita)
HIDDEN_BY_DEFAULT = ("90m",)
STRATEGY_TIMEFRAMES_CHANGES: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {"enigma369": (("90m", "6h"), ("7h",))}


def selector_timeframes(strategy: str | None = None) -> list[str]:
    """Los timeframes que enseña el selector del perfil de `strategy`, de menor a mayor."""
    add, drop = STRATEGY_TIMEFRAMES_CHANGES.get(strategy or "", ((), ()))
    return [t for t in TIMEFRAMES if (t not in HIDDEN_BY_DEFAULT or t in add) and t not in drop]


def minutes(label: str) -> int:
    try:
        return TIMEFRAMES[label]
    except KeyError:
        raise ValueError(f"Timeframe no soportado: {label!r}. Opciones: {', '.join(TIMEFRAMES)}") from None


def display_label(label: str) -> str:
    """Nombre que se ve en pantalla: M15, H4, 1D, 1W."""
    m = minutes(label)
    if m < 60 or (m < 1440 and m % 60):
        return f"M{m}"
    if m < 1440:
        return f"H{m // 60}"
    return "1D" if m == 1440 else "1W"


def parse_timeframe(text: str) -> str:
    """Acepta la clave interna (15m, 1h) o el nombre en pantalla (M15, H1, 1D), sin distinguir mayúsculas."""
    wanted = text.strip().lower()
    for label in TIMEFRAMES:
        if wanted in (label, display_label(label).lower()):
            return label
    raise ValueError(f"Timeframe no soportado: {text!r}. Opciones: "
                     f"{', '.join(display_label(t) for t in TIMEFRAMES)} (o {', '.join(TIMEFRAMES)})")


def base_timeframe(label: str) -> str:
    """Timeframe que hay que pedir realmente a MT5 (el mismo, salvo en los derivados)."""
    minutes(label)
    return DERIVED.get(label, label)


def mt5_constant(mt5_module, label: str) -> int:
    """Devuelve la constante TIMEFRAME_* de MetaTrader5 (solo para timeframes nativos)."""
    try:
        return getattr(mt5_module, NATIVE[label])
    except KeyError:
        raise ValueError(f"'{label}' no es un timeframe nativo de MT5 (usa base_timeframe).") from None
