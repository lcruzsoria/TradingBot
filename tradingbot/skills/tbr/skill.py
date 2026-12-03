"""Skill TBR: zonas horarias (Time-Based Ranges) en hora de Nueva York y sus niveles High, Low y 50 %."""
from __future__ import annotations

from ...core import Event, Skill, background_of, register_skill
from ...clock import server_minus_ny
from .zones import (DEFAULT_DAYS, DEFAULT_LINE_OPACITY, DEFAULT_MAX_TF_MINUTES, DEFAULT_OPACITY, compute,
                    zones_from_settings)
from ...timeframes import display_label, minutes
from ..levels.daylevels import DEFAULT_DAY_START, DEFAULT_INDEX_DAY_START, DEFAULT_US_INDICES, is_us_index, parse_time


@register_skill("tbr")
class TbrSkill(Skill):
    title = "TBR"
    description = ("Marca las zonas horarias del día en hora de Nueva York (Asia, London, NY Open) y sus "
                   "niveles High, Low y 50 %, que se prolongan hasta que una vela los toma.")
    subscribes = ("candles.loaded", "clock.offset")
    publishes = ("tbr.updated",)
    slot = 2

    def on_start(self) -> None:
        self.error = "Configuración TBR no válida"   # con la configuración mal, el hexágono queda en rojo con el motivo
        self.offset: int | None = None
        self._last: dict | None = None
        try:
            self._load_settings()
        except ValueError as exc:
            self.error = str(exc)
            raise
        self.error = ""
        self.set_caption(f"{len(self.zones)} zonas")

    @property
    def strategy(self) -> str:
        """Estrategia del perfil (vacía en los perfiles normales)."""
        cfg = self.services.app_cfg
        return (cfg["app"].get("strategy") or "") if cfg else ""

    def _load_settings(self) -> None:
        # tradingbot.env, bloque TBR
        env = self.services.env
        own = env.section(f"{self.strategy}_TBR") if env is not None and self.strategy else None   # <ESTRATEGIA>_TBR_ZONES / _<CLAVE>_HOURS: solo ese perfil
        keys = own.get_list("ZONES", []) if own is not None else []
        self.zones = zones_from_settings(self.settings, keys or None, own)
        self.days = self.settings.get_int("DAYS", DEFAULT_DAYS)
        levels = env.section("LEVELS") if env is not None else None       # cambio de día de cada mercado (como los niveles del día)
        get = (lambda k, d: levels.get(k, d)) if levels is not None else (lambda k, d: d)
        self.day_start = parse_time(get("DAY_START", DEFAULT_DAY_START), "LEVELS_DAY_START")
        self.index_day_start = parse_time(get("INDEX_DAY_START", DEFAULT_INDEX_DAY_START), "LEVELS_INDEX_DAY_START")
        self.us_indices = levels.get_list("US_INDICES", list(DEFAULT_US_INDICES)) if levels is not None else list(DEFAULT_US_INDICES)
        self.max_tf = self.settings.get_int("MAX_TF_MINUTES", DEFAULT_MAX_TF_MINUTES)
        opacity = self.settings.get_float("OPACITY", DEFAULT_OPACITY)
        line_opacity = self.settings.get_float("LINE_OPACITY", DEFAULT_LINE_OPACITY)
        for key, value in (("OPACITY", opacity), ("LINE_OPACITY", line_opacity)):
            if not 0 <= value <= 100:
                raise ValueError(f"TBR_{key}={value:g} debe estar entre 0 y 100 (%).")
        if self.days < 1:
            raise ValueError(f"TBR_DAYS={self.days} debe ser 1 o más.")
        self.opacity = opacity / 100
        self.line_opacity = line_opacity / 100

    def handle(self, event: Event) -> None:
        if self.error:
            raise ValueError(self.error)
        if event.topic == "clock.offset":
            if event.payload.get("server_offset") == self.offset:
                return
            self.offset = event.payload.get("server_offset")
        elif event.payload.get("background"):            # barrido de la watchlist: se calcula y se publica, sin tocar el gráfico
            self.update(event.payload)
            return
        else:
            self._last = event.payload
        if self._last is not None:
            self.update()

    def update(self, p: dict | None = None) -> None:
        background = p is not None
        p = p if background else self._last
        tf = p["timeframe"]
        available = minutes(tf) <= self.max_tf
        ahead, estimated = server_minus_ny(self.offset)
        sessions = []
        if available:
            df = p["df"]
            sessions = compute(df["ts"].to_numpy(), df["high"].to_numpy(), df["low"].to_numpy(), self.zones, ahead,
                               minutes(tf), self.days,
                               self.index_day_start if is_us_index(p["symbol"], self.us_indices) else self.day_start)
        if not background:
            self.set_caption(f"{len(sessions)} zonas" if available else f"no en {display_label(tf)}")
        self.publish("tbr.updated", {"symbol": p["symbol"], "timeframe": tf, "sessions": sessions,
                                     "available": available, "estimated": estimated, "opacity": self.opacity,
                                     "line_opacity": self.line_opacity,
                                     "zones": self.zones, "max_tf": self.max_tf, **background_of(p)})
