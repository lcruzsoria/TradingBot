"""Orden que Cortex le pasa a Setup: todo lo que hace falta para operar, ya decidido."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date

MAX_HOLD_SECONDS = 24 * 3600          # un trade de patrón se cierra por tiempo 24 h después de la entrada (como en el backtest)


@dataclass(frozen=True)
class Order:
    symbol: str              # activo a operar
    timeframe: str           # temporalidad con la que se identificó el patrón
    direction: str           # "long" o "short"
    pattern: str             # patrón de entrada identificado (título)
    pattern_key: str
    tbr_zone: str            # TBR usada: nombre, día y niveles
    tbr_day: date
    tbr_high: float
    tbr_low: float
    tbr_mid: float
    price: float             # precio de referencia del patrón (entrada)
    stop: float | None       # los que defina el patrón (hit.levels["stop"], ["target"])
    target: float | None
    bias: str                # sesgo vigente (Bullish / Bearish / No Bias) y su puntuación
    score: float
    reason: str              # por qué Cortex da GO
    close_at: str | None = None    # cierre por tiempo, si la estrategia lo tiene (Calendario), para mostrarlo
    entry_ts: int | None = None    # hora de servidor de la vela de entrada y del cierre por tiempo: Setup sigue la posición
    close_ts: int | None = None
    caso: str = ""                 # caso del patrón («A. Ideal» / «B. Flexible» en Continuación), para el diario del forwardtest
    lateral: bool = False          # el filtro de lateralidad dejó el sesgo en No Bias (la puntuación es la de las reglas)
    efficiency: float | None = None   # eficiencia del precio en las últimas horas (0 lateral, 1 tendencia) al dar la orden
    htf_candle: str = ""           # CRT: la vela HTF del sweep (C2) en la que entró, p. ej. «H4 02/11 21:00–01:00 NY»
    ticket: int | None = None      # perfiles que operan de verdad (MT5_<PERFIL>_SEND_ORDERS), lo pone Setup: la posición en
    volume: float | None = None    # MT5, sus lotes, el precio de la señal (`price` pasa a ser el de ejecución), el riesgo en
    signal_price: float | None = None   # dinero al abrir y si el stop ya está en breakeven (y desde cuándo, hora del servidor)
    risk_money: float | None = None
    be_sent: bool = False
    be_at: int | None = None
    be_price: float | None = None  # precio que, al tocarlo, pasa el stop a la entrada (Barrido RTH: el Low/High de NY Open); None: sin este breakeven
    be_stop: float | None = None   # adónde pasa el stop al tocar `be_price` (Continuación del RTH: +1,5 R asegurados); None: a la entrada
    target_desde: int | None = None   # objetivo dinámico (Continuación del RTH): el rango [desde, hasta) (horas del servidor, el NY Open 10-12)
    target_hasta: int | None = None   # y `target_sd` veces su altura más allá de su High/Low; hasta que cierra, `target` es solo una referencia
    target_sd: float | None = None
    target_base: str = ""             # "entrada": el objetivo se mide desde la entrada y no desde el High/Low del rango
    solo_tiempo: bool = False      # sin objetivo: la posición cierra en el stop o por tiempo, al precio de mercado (Barrido PDH/PDL); `target` solo es una referencia

    @property
    def label(self) -> str:
        where = f" en {self.tbr_zone}" if self.tbr_zone else ""
        return f"{self.direction.capitalize()} {self.symbol} {self.timeframe} ({self.pattern}{where})"


def close_time(entry_ts: int | None, session_close: int | None) -> int | None:
    """Cierre por tiempo de un trade de patrón: el fin del día de trading, y como tope 24 h tras la entrada."""
    if not entry_ts:
        return None
    limit = entry_ts + MAX_HOLD_SECONDS
    return min(limit, session_close) if session_close else limit


def _entero(x) -> int | None:
    return None if x is None else int(x)


def _lateral(bias_result) -> dict:
    """Lo que dijo el filtro de lateralidad del sesgo (nada si no se consultó el sesgo)."""
    eff = getattr(bias_result, "efficiency", None)
    return {"lateral": bool(getattr(bias_result, "lateral", False)), "efficiency": None if eff is None else float(eff)}


def build_order(payload: dict, decision, bias_result) -> Order:
    """Orden a partir de un `pattern.detected`, la decisión de Cortex y el sesgo vigente."""
    hit, tbr = payload["hit"], payload["tbr"]
    return Order(payload["symbol"], payload["timeframe"], hit.direction, hit.title, hit.key, tbr.zone, tbr.day,
                 tbr.high, tbr.low, tbr.mid, hit.price, hit.levels.get("stop"), hit.levels.get("target"),
                 bias_result.bias.value, float(bias_result.score), decision.reason, "cierre del rango" if hit.levels.get("cierre") else "fin del día de trading",
                 hit.ts or None, close_time(hit.ts, payload.get("session_close")), caso=getattr(hit, "variant", "") or "",
                 be_price=hit.levels.get("be"), be_stop=hit.levels.get("be_stop"), solo_tiempo=bool(hit.levels.get("solo_tiempo")),
                 target_desde=_entero(hit.levels.get("target_desde")), target_hasta=_entero(hit.levels.get("target_hasta")), target_sd=hit.levels.get("target_sd"),
                 **_lateral(bias_result))


def build_calendar_order(payload: dict, bias_result, reason: str) -> Order:
    """Orden a partir de un `calendar.signal` (o `crt.signal`): sin TBR ni patrón, con cierre por tiempo."""
    price = payload["price"]
    bias = bias_result.bias.value if bias_result is not None else "sin consultar"
    score = float(bias_result.score) if bias_result is not None else 0.0
    return Order(payload["symbol"], payload["timeframe"], payload["direction"], payload.get("pattern", "Calendario (largo a hora fija)"),
                 payload.get("pattern_key", "calendario"),
                 "", payload["day"], price, price, price, price, payload["stop"], payload["target"], bias, score, reason,
                 payload["close_at"], payload["entry_ts"], payload["close_ts"], htf_candle=payload.get("htf_candle", ""), **_lateral(bias_result))
