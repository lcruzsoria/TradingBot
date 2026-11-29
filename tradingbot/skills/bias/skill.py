"""Skill Bias: sesgo (Bullish / Bearish / No Bias) de la sesión del día en curso y su histórico por vela."""
from __future__ import annotations

from datetime import datetime

import numpy as np

from ...clock import NY, server_minus_ny
from ...core import Event, Skill, background_of, register_skill
from ...timeframes import minutes
from ..levels.daylevels import (DEFAULT_DAY_START, DEFAULT_INDEX_DAY_START, DEFAULT_MAX_TF_MINUTES, DEFAULT_US_INDICES,
                                compute as day_lines, is_us_index, parse_time)
from .htf import DEFAULT_HOURS as DEFAULT_SWEEP_HOURS, DEFAULT_INDEX_HOURS as DEFAULT_SWEEP_INDEX_HOURS, htf_break, htf_sweep
from ..levels.daylevels import DEFAULT_SMA_PERIOD
from .history import block_ids, frozen_votes, lateral_flags
from .semanal import forecast as weekly_forecast, market_open, trading_monday
from .schedule import CHECK_SECONDS, DEFAULT_HOURS, DEFAULT_INDEX_HOURS, next_recalc


@register_skill("bias")
class BiasSkill(Skill):
    title = "Bias"
    description = ("Evalúa las reglas del sesgo (voto x peso) y decide Bullish, Bearish o No Bias. Lo recalcula cada "
                   "3 h en los índices americanos y cada 4 h en el resto. La skill Setup lo usa para validar (GO / NO GO) "
                   "los patrones de entrada.")
    subscribes = ("candles.loaded", "bias.recalc", "levels.updated", "clock.offset")
    publishes = ("bias.updated", "bias.schedule", "bias.history", "bias.weekly", "feed.refresh")
    slot = 1
    interval = CHECK_SECONDS

    def on_start(self) -> None:
        self._last: dict | None = None
        self.result = None
        self.result_symbol = ""
        self._next: datetime | None = None
        self._plan: tuple | None = None          # (símbolo, timeframe, inicio del día, horas, índice USA)
        self._levels: dict | None = None         # último levels.updated (TDO y Midnight para las reglas)
        self._eval_levels: dict = {}             # niveles con los que se calculó el sesgo vigente
        self._offset: int | None = None          # desfase del servidor (clock.offset), para formar las velas H3 / H4
        self._reason = "carga de velas"
        self._sma_period: int | None = None      # periodos de la SMA con los que se calculó el sesgo vigente
        self._week_key: tuple | None = None      # (símbolo, lunes) de la predicción semanal vigente: una por semana
        # tradingbot.env, bloque BIAS
        self.index_hours = self.settings.get_float("RECALC_INDEX_HOURS", DEFAULT_INDEX_HOURS)
        self.hours = self.settings.get_float("RECALC_HOURS", DEFAULT_HOURS)
        for key, value in (("RECALC_INDEX_HOURS", self.index_hours), ("RECALC_HOURS", self.hours)):
            if value < 0:
                raise ValueError(f"BIAS_{key}={value:g} debe ser 0 (sin recálculo) o más.")
        self.sweep_index_hours = self.settings.get_int("HTF_SWEEP_INDEX_HOURS", DEFAULT_SWEEP_INDEX_HOURS)
        self.sweep_hours = self.settings.get_int("HTF_SWEEP_HOURS", DEFAULT_SWEEP_HOURS)
        for key, value in (("HTF_SWEEP_INDEX_HOURS", self.sweep_index_hours), ("HTF_SWEEP_HOURS", self.sweep_hours)):
            if value < 1:
                raise ValueError(f"BIAS_{key}={value} debe ser 1 o más.")
        # Para el barrido de la watchlist el sesgo calcula él mismo el TDO y el Midnight, con los ajustes de la skill Levels
        levels = self.services.env.section("LEVELS") if self.services.env is not None else self.settings
        self.day_start = parse_time(levels.get("DAY_START", DEFAULT_DAY_START), "LEVELS_DAY_START")
        self.index_day_start = parse_time(levels.get("INDEX_DAY_START", DEFAULT_INDEX_DAY_START), "LEVELS_INDEX_DAY_START")
        self.us_indices = levels.get_list("US_INDICES", list(DEFAULT_US_INDICES))
        self.levels_max_tf = levels.get_int("MAX_TF_MINUTES", DEFAULT_MAX_TF_MINUTES)
        self.levels_sma_period = levels.get_int("SMA_PERIOD", DEFAULT_SMA_PERIOD)

    # -- mensajes -----------------------------------------------------------------------------------
    def handle(self, event: Event) -> None:
        topic, p = event.topic, event.payload
        if topic == "candles.loaded" and p.get("background"):
            self._background(p)                                  # barrido de la watchlist: no toca el sesgo del gráfico
            return
        if topic == "levels.updated":
            self._schedule(p["symbol"], p["timeframe"], p["day_start"], p.get("us_index", False))
            self._levels = p
            if self._last is None:
                return
            # El sesgo se congela al abrirse cada vela HTF: los niveles solo lo recalculan si falta el TDO o es de otro día
            # (carga inicial o cambio de día); el Midnight que aparece a mitad de vela esperará al siguiente recálculo.
            now, old = self._day_levels(), self._eval_levels
            sma_changed = self._sma_active() and p.get("sma_period") != self._sma_period
            if not sma_changed and (now == old or ("tdo" in old and now.get("tdo") == old["tdo"])):
                return
            self._reason = "periodos de la SMA" if sma_changed else "niveles del día (TDO)"
        if topic == "clock.offset":
            if p.get("server_offset") == self._offset:
                return
            self._offset = p.get("server_offset")
            if self._last is None:
                return
            self._reason = "desfase del servidor"                # las velas H3 / H4 dependen de la hora de NY
        if topic == "candles.loaded":
            self._weekly(p["symbol"])
            if minutes(p["timeframe"]) > 1440:
                # Con velas semanales "el día" no existe: se conserva el último sesgo calculado.
                self.set_caption("sin velas semanales")
                return
            self._last = p
            if p.get("reason") == "bias":
                self._reason = "recálculo programado"
            elif p.get("reason"):
                self._reason = str(p["reason"])
            if self._plan is None or self._plan[0] != p["symbol"]:   # sin la skill levels: horario por el símbolo
                index = is_us_index(p["symbol"], DEFAULT_US_INDICES)
                start = parse_time(DEFAULT_INDEX_DAY_START if index else DEFAULT_DAY_START, "inicio del día")
                self._schedule(p["symbol"], p["timeframe"], start, index)
        elif topic == "bias.recalc":
            self._reason = "a petición (botón Recalcular)"
        if self._last is None:
            return
        self._eval_levels = self._day_levels()
        htf, brk = self._htf(self._last)
        self.result = self.services.engine.evaluate(self._last["df"], levels={**self._eval_levels, **self._sma_level()},
                                                    htf=htf, htf_break=brk)
        self.result_symbol = self._last["symbol"]
        self.set_caption(f"{self.result.bias.value} ({self.result.score:+g})")      # sesgo y puntuación que lo define
        self._history()                       # antes que el sesgo: Cortex valida cada patrón con el de su vela de entrada
        self.publish("bias.updated", {"result": self.result, "symbol": self._last["symbol"],
                                      "timeframe": self._last["timeframe"], "reason": self._reason})
        self._reason = "carga de velas"

    def _weekly(self, symbol: str) -> None:
        """Predicción de la vela de la semana (relación CRT con la anterior): se calcula al empezar cada semana de trading
        (domingo 17:00 NY), o al cambiar de activo, y no cambia en toda la semana."""
        now = datetime.now(NY).replace(tzinfo=None) if NY is not None else datetime.utcnow()
        key = (symbol, trading_monday(now), market_open(now))      # el domingo al abrir se rehace con la apertura real
        source = self.services.source
        if key == self._week_key or source is None:
            return
        self._week_key = key
        try:
            recent = getattr(source, "load_recent", None)
            df = recent(symbol, "1w", 30) if recent else source.load_candles(symbol, "1w")
            ahead, _ = server_minus_ny(self._offset)
            result = weekly_forecast(df["ts"], df["open"], df["high"], df["low"], df["close"], ahead, now)
        except Exception as exc:  # noqa: BLE001 - sin velas semanales: la tarjeta lo dice y el sesgo sigue
            self.publish("bias.weekly", {"symbol": symbol, "forecast": None, "error": f"{type(exc).__name__}: {exc}"})
            return
        if result is not None and result.week_open is None and market_open(now):
            self._week_key = None                                   # el broker aún no tiene la vela de la semana: se reintenta
        self.publish("bias.weekly", {"symbol": symbol, "forecast": result,
                                     "error": None if result else "faltan semanas cerradas (hacen falta 12)"})

    def _history(self, c: dict | None = None, index: bool | None = None, start: int | None = None) -> None:
        """Puntuación que habría tenido el sesgo en cada vela del gráfico (histograma bajo el precio). Cortex la usa para
        validar cada patrón con el sesgo que había en su vela de entrada (también en los mercados del barrido, `c`)."""
        background = c is not None
        c = c if background else self._last
        rules = [(r.key, r.weight) for r in getattr(self.services.engine, "rules", []) if getattr(r, "key", "")]
        if index is None:
            index = self._plan[4] if self._plan else is_us_index(c["symbol"], DEFAULT_US_INDICES)
        if start is None:
            start = self._plan[2] if self._plan else parse_time(DEFAULT_INDEX_DAY_START if index else DEFAULT_DAY_START, "inicio del día")
        ahead, _ = server_minus_ny(self._offset)
        htf_hours = self.sweep_index_hours if index else self.sweep_hours
        recalc = self._plan[3] if self._plan and not background else (self.index_hours if index else self.hours)
        df = c["df"]
        period = int((self._levels or {}).get("sma_period", DEFAULT_SMA_PERIOD if not background else self.levels_sma_period))
        votes = frozen_votes(df["ts"].to_numpy(), df["open"].to_numpy(), df["high"].to_numpy(), df["low"].to_numpy(),
                             df["close"].to_numpy(), rules, ahead, start, recalc, htf_hours, period)
        scores = votes @ np.array([float(w) for _k, w in rules]) if len(rules) else np.zeros(len(df))
        titles = [(r.title or r.key, r.weight) for r in getattr(self.services.engine, "rules", []) if getattr(r, "key", "")]
        engine = self.services.engine
        lateral = None
        if getattr(engine, "lateral_enabled", False):                    # velas cuyo bloque empezó con el mercado lateral
            ids = block_ids(df["ts"].to_numpy().astype("int64") - int(ahead), start * 60, recalc or htf_hours)
            lateral = lateral_flags(df["ts"].to_numpy(), df["close"].to_numpy(), engine.lateral_hours, engine.lateral_min, ids)
        self.publish("bias.history", {"symbol": c["symbol"], "timeframe": c["timeframe"], "scores": scores,
                                      "min_score": getattr(engine, "min_score", 1.0), "lateral": lateral,
                                      "rules": titles, "votes": votes, "ts": df["ts"].to_numpy(), **background_of(c)})

    def _sma_active(self) -> bool:
        return any(getattr(r, "key", "") == "sma" for r in getattr(self.services.engine, "rules", []))

    def _sma_level(self) -> dict:
        """Última SMA de las velas con las que se evalúa, con los periodos que fija el botón SMA (skill Levels)."""
        if not self._sma_active() or self._last is None:
            return {}
        self._sma_period = int((self._levels or {}).get("sma_period", DEFAULT_SMA_PERIOD))
        return sma_of(self._last["df"]["close"], self._sma_period)

    def _background(self, c: dict) -> None:
        """Sesgo de un mercado del barrido de la watchlist, con sus propios niveles del día: lo usa Cortex para validar los
        patrones de ese mercado. No cambia el sesgo del gráfico, ni su histórico, ni el recálculo programado."""
        tf, df = c["timeframe"], c["df"]
        if minutes(tf) > 1440 or not len(df):
            return
        index = is_us_index(c["symbol"], self.us_indices)
        start = self.index_day_start if index else self.day_start
        levels: dict = {}
        if minutes(tf) <= self.levels_max_tf:
            ahead, _ = server_minus_ny(self._offset)
            levels = today_levels(day_lines(df["ts"].to_numpy(), df["open"].to_numpy(), df["high"].to_numpy(),
                                            df["low"].to_numpy(), ahead, start, 2))
        if self._sma_active():
            levels.update(sma_of(df["close"], int((self._levels or {}).get("sma_period", self.levels_sma_period))))
        htf, brk = self._htf(c, index, start)
        result = self.services.engine.evaluate(df, levels=levels, htf=htf, htf_break=brk)
        self._history(c, index, start)
        self.publish("bias.updated", {"result": result, "symbol": c["symbol"], "timeframe": tf,
                                      "reason": "barrido de la watchlist", **background_of(c)})

    def _htf(self, c: dict, index: bool | None = None, start: int | None = None):
        """(barrido, continuación) de la vela anterior en H3 (índices) / H4 (resto); None en la que no esté activa."""
        active = {getattr(r, "key", "") for r in getattr(self.services.engine, "rules", [])}
        if not active & {"htf_sweep", "htf_break"}:
            return None, None
        if index is None:
            index = self._plan[4] if self._plan else is_us_index(c["symbol"], DEFAULT_US_INDICES)
        if start is None:
            start = self._plan[2] if self._plan else parse_time(DEFAULT_INDEX_DAY_START if index else DEFAULT_DAY_START, "inicio del día")
        ahead, _ = server_minus_ny(self._offset)
        args = (c["df"], ahead, start, self.sweep_index_hours if index else self.sweep_hours, minutes(c["timeframe"]))
        return (htf_sweep(*args) if "htf_sweep" in active else None), (htf_break(*args) if "htf_break" in active else None)

    def _day_levels(self) -> dict:
        """TDO y Midnight del día en curso, de la skill Levels, si corresponden a las velas con las que se evalúa."""
        p, c = self._levels, self._last
        if p is None or c is None or not p.get("available") or (p["symbol"], p["timeframe"]) != (c["symbol"], c["timeframe"]):
            return {}
        return today_levels(p["lines"])

    def tick(self) -> None:
        """Si ha llegado la hora del recálculo, pide velas nuevas al feed (el sesgo se recalcula al llegar)."""
        if self._next is None or self._last is None or datetime.now(NY) < self._next:
            return
        symbol, tf = self._last["symbol"], self._last["timeframe"]
        self.publish("feed.refresh", {"symbol": symbol, "timeframe": tf, "reason": "bias"})
        self._advance()

    # -- recálculo programado -----------------------------------------------------------------------------
    def _schedule(self, symbol: str, tf: str, day_start: int, us_index: bool) -> None:
        hours = self.index_hours if us_index else self.hours
        plan = (symbol, tf, day_start, hours, us_index)
        if plan == self._plan:
            return
        self._plan = plan
        self._advance()

    def _advance(self) -> None:
        symbol, tf, day_start, hours, us_index = self._plan
        self._next = next_recalc(datetime.now(NY), day_start, hours) if hours > 0 else None
        self.publish("bias.schedule", {"symbol": symbol, "next": self._next, "hours": hours, "us_index": us_index,
                                       "day_start": day_start})


def today_levels(lines) -> dict:
    """TDO y Midnight del día en curso a partir de las líneas de la skill Levels."""
    today: dict[str, float] = {}
    tdo = max((ln for ln in lines if ln.kind == "tdo"), key=lambda ln: ln.x0, default=None)
    if tdo is not None:
        today["tdo"] = tdo.price
        # el Midnight del día en curso: el que empieza después del TDO de hoy (antes de las 00:00 NY aún no existe)
        mid = max((ln for ln in lines if ln.kind == "midnight" and ln.x0 > tdo.x0), key=lambda ln: ln.x0, default=None)
        if mid is not None:
            today["midnight"] = mid.price
    return today


def sma_of(close, period: int) -> dict:
    """Última SMA de `period` velas (sin ella si aún no hay tantas)."""
    if len(close) < period:
        return {"sma_period": period}
    return {"sma": float(close.tail(period).mean()), "sma_period": period}
