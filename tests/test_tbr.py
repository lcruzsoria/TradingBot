"""Zonas TBR (hora de Nueva York) y sus niveles High / Low / 50 %."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import time
from datetime import datetime, timezone

import numpy as np
import pandas as pd
import pytest

from tradingbot.skills.tbr import zones as tbr
from tradingbot.envconfig import EnvConfig, parse
from tradingbot.clock import server_minus_ny
from tradingbot.skills.tbr.zones import Zone, compute, parse_hours, zones_from_settings

AHEAD = 7 * 3600                                      # servidor = NY + 7 h
NY_DAY = datetime(2026, 10, 6, tzinfo=timezone.utc)   # medianoche NY del día de prueba (como época "ingenua")


def server_ts(hour: float, day_shift: int = 0) -> int:
    """Hora del servidor de una vela que en Nueva York abre a `hour` del día de prueba."""
    return int(NY_DAY.timestamp() + day_shift * 86400 + hour * 3600 + AHEAD)


def candles(start_hour: float, count: int, tf_min: int = 15, highs=None, lows=None):
    ts = np.array([server_ts(start_hour + i * tf_min / 60) for i in range(count)], dtype=np.int64)
    high = np.array(highs if highs is not None else [100.0] * count, dtype=float)
    low = np.array(lows if lows is not None else [99.0] * count, dtype=float)
    return ts, high, low


def zone(start, end, key="Z"):
    s, e = parse_hours(f"{start}-{end}")
    return Zone(key, key, s, e, "#FF0000")


def test_horarios_y_zonas_por_defecto():
    assert parse_hours("20:00-00:00") == (1200, 0) and parse_hours("13:30-16:30") == (810, 990)
    assert zone("20:00", "00:00").minutes == 240 and zone("22:00", "02:00").minutes == 240
    with pytest.raises(ValueError, match="HH:MM"):
        parse_hours("20h-24h")
    zones = zones_from_settings(EnvConfig())
    assert [(z.name, z.hours) for z in zones] == [("Asia", "20:00-00:00"), ("London", "02:00-05:00"),
                                                   ("NY Open", "10:00-12:00")]         # solo tres zonas por defecto
    # RTH y NY-PM siguen definidas en tradingbot.env: se recuperan añadiéndolas a TBR_ZONES
    env = EnvConfig(parse("TBR_ZONES=ASIA, LONDON, PRE_NY, NY_AM, NY_PM\nTBR_PRE_NY_NAME=Pre-NY\nTBR_PRE_NY_HOURS=09:00-10:00\n"
                          "TBR_PRE_NY_COLOR=#9E9E9E\nTBR_NY_PM_NAME=NY-PM\nTBR_NY_PM_HOURS=13:30-16:30\nTBR_NY_PM_COLOR=#A64DFF\n"))
    assert [z.name for z in zones_from_settings(env.section("TBR"))] == ["Asia", "London", "Pre-NY", "NY Open", "NY-PM"]


def test_zonas_desde_tradingbot_env():
    env = EnvConfig(parse("TBR_ZONES=ny_am, kz\nTBR_NY_AM_COLOR=#123456\nTBR_KZ_NAME=Killzone\n"
                          "TBR_KZ_HOURS=07:00-09:00\nTBR_KZ_COLOR=#abcdef\n")).section("TBR")
    zones = zones_from_settings(env)
    assert [(z.key, z.name, z.hours, z.color) for z in zones] == [
        ("NY_AM", "NY Open", "10:00-12:00", "#123456"), ("KZ", "Killzone", "07:00-09:00", "#ABCDEF")]
    with pytest.raises(ValueError, match="TBR_X_HOURS"):
        zones_from_settings(EnvConfig(parse("TBR_ZONES=X\n")).section("TBR"))
    with pytest.raises(ValueError, match="RRGGBB"):
        zones_from_settings(EnvConfig(parse("TBR_ASIA_COLOR=amarillo\n")).section("TBR"))


def test_niveles_high_low_y_50_se_prolongan_hasta_que_se_toman():
    # Zona 10:00-11:00 (4 velas de M15): máximo 105, mínimo 95, 50 % = 100.
    highs = [101, 105, 102, 101,   103, 104, 106, 104]
    lows = [99, 98, 95, 99,        101, 100.5, 101, 99]
    ts, high, low = candles(10, 8, highs=highs, lows=lows)
    [s] = compute(ts, high, low, [zone("10:00", "11:00")], AHEAD, 15, days=1)
    assert (s.x0, s.x1, s.complete, s.high, s.low) == (-0.5, 3.5, True, 105, 95)   # caja del Low al High
    lv = {level.kind: level for level in s.levels}
    assert (lv["high"].price, lv["low"].price, lv["mid"].price) == (105, 95, 100)
    assert lv["high"].taken and lv["high"].x1 == 6           # la vela 6 (máx. 106) toma el High
    assert lv["mid"].taken and lv["mid"].x1 == 7             # la 7 baja hasta 99: toca el 50 %
    assert not lv["low"].taken and lv["low"].x1 == 7 + tbr.EXTEND_BARS   # intacto: hasta el borde derecho
    assert all(level.x0 == s.x1 for level in s.levels)       # salen del borde derecho de la caja


def test_zona_que_cruza_medianoche_y_zona_en_curso_sin_niveles():
    ts, high, low = candles(19, 24)                         # 19:00 a 00:45 en M15
    [asia] = compute(ts, high, low, [zone("20:00", "00:00")], AHEAD, 15, days=2)
    assert (asia.x0, asia.x1, asia.complete) == (3.5, 19.5, True)   # velas de 20:00 a 23:45
    ts, high, low = candles(10, 4)                          # NY Open aún abierta: 10:00 a 10:45
    [live] = compute(ts, high, low, [zone("10:00", "12:00")], AHEAD, 15, days=1)
    assert not live.complete and live.levels == () and (live.high, live.low) == (100, 99)   # la caja ya crece


def test_con_h1_la_zona_1330_recoge_las_velas_que_se_solapan():
    ts, high, low = candles(12, 6, tf_min=60)               # 12:00 ... 17:00
    [s] = compute(ts, high, low, [zone("13:30", "16:30")], AHEAD, 60, days=1)
    assert (s.x0, s.x1) == (0.5, 4.5)                       # velas de 13:00, 14:00, 15:00 y 16:00


def test_desfase_del_servidor():
    ts, high, low = candles(10, 8)
    # si el servidor fuera NY + 6 h, la misma vela de las 10:00 (servidor) serían las 11:00 en NY
    [s] = compute(ts, high, low, [zone("11:00", "12:00")], 6 * 3600, 15, days=1)
    assert s.x0 == -0.5
    assert server_minus_ny(None) == (7 * 3600, True)
    summer = datetime(2026, 7, 1, 12, tzinfo=timezone.utc)
    assert server_minus_ny(3 * 3600, summer) == (7 * 3600, False)  # servidor UTC+3, NY UTC-4
    assert server_minus_ny(2 * 3600, datetime(2026, 1, 15, 12, tzinfo=timezone.utc)) == (7 * 3600, False)


def test_solo_los_ultimos_dias_y_sin_velas_no_hay_zona():
    ts = np.array([server_ts(10, d) for d in range(5)], dtype=np.int64)
    sessions = compute(ts, np.ones(5), np.ones(5), [zone("10:00", "11:00")], AHEAD, 15, days=2)
    assert len(sessions) == 2
    assert compute(ts, np.ones(5), np.ones(5), [zone("03:00", "04:00")], AHEAD, 15, days=5) == []
    assert compute(np.array([], dtype=np.int64), [], [], [zone("10:00", "11:00")], AHEAD, 15) == []


def run_skill(env_text, timeframe="15m", offset=None):
    from tradingbot.core import EventBus, Services, SkillManager
    import tradingbot.skills  # noqa: F401
    bus, events = EventBus(), []
    bus.subscribe("t", "tbr.updated", events.append)
    env = EnvConfig(parse(env_text))
    manager = SkillManager(bus, Services(None, None, {"app": {}}, env), [{"type": "tbr"}])
    manager.start()
    ts, high, low = candles(9, 16)
    df = pd.DataFrame({"ts": ts, "high": high, "low": low})
    if offset is not None:
        bus.publish("clock.offset", {"server_offset": offset, "offset_source": "detectado"}, source="quotes")
    bus.publish("candles.loaded", {"symbol": "EURUSD", "timeframe": timeframe, "df": df}, source="feed")
    deadline = time.time() + 3
    while not events and time.time() < deadline:
        time.sleep(0.02)
    manager.stop()
    return manager.skills["tbr"], events


def test_la_skill_publica_las_zonas():
    skill, events = run_skill("TBR_OPACITY=20\nTBR_LINE_OPACITY=50\nTBR_DAYS=1\n", offset=None)
    p = events[-1].payload
    assert p["available"] and p["estimated"] and p["opacity"] == 0.2 and p["line_opacity"] == 0.5
    assert [s.zone.name for s in p["sessions"]] == ["NY Open"]
    _, events = run_skill("", timeframe="4h")
    assert events[-1].payload["available"] is False and events[-1].payload["sessions"] == []


def test_la_skill_rechaza_valores_no_validos():
    skill, events = run_skill("TBR_OPACITY=150\n")
    assert skill.state.value == "error" and "TBR_OPACITY" in skill.note and not events
    skill, events = run_skill("TBR_LINE_OPACITY=-5\n")
    assert skill.state.value == "error" and "TBR_LINE_OPACITY" in skill.note and not events


def test_el_boton_tbr_muestra_y_oculta_las_zonas(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication
    from tradingbot import settings
    from tradingbot.core import EventBus, Services, SkillManager
    from tradingbot.ui.main_window import MainWindow
    import tradingbot.skills  # noqa: F401
    QApplication.instance() or QApplication([])
    monkeypatch.setattr(settings, "SETTINGS_FILE", tmp_path / "s.json")
    cfg = {"app": {"symbol": "EURUSD", "timeframe": "15m", "watchlist": ["EURUSD"]}}
    bus = EventBus()
    env = EnvConfig(parse("TBR_SHOW=false\n"))
    win = MainWindow(bus, SkillManager(bus, Services(None, None, cfg, env), [{"type": "tbr"}]), cfg, "t")
    assert win.tbr_btn.isVisible() or not win.isVisible()
    assert win.tbr_btn.text() == "TBR" and not win.tbr_btn.isChecked()
    assert win.chart_panel.note.text() == ""                  # ya no está el texto "Precio bid - hora del servidor"
    ts, high, low = candles(9, 16, highs=[100 + i % 3 for i in range(16)])
    df = pd.DataFrame({"ts": ts, "open": high, "high": high, "low": low, "close": low,
                       "time": pd.to_datetime(ts, unit="s")})
    win._on_candles({"df": df, "symbol": "EURUSD", "timeframe": "15m", "seconds": 0.1})
    sessions = compute(ts, high, low, zones_from_settings(EnvConfig()), AHEAD, 15, 1)
    win._on_tbr({"symbol": "EURUSD", "timeframe": "15m", "sessions": sessions, "available": True,
                 "estimated": False, "opacity": 0.15, "zones": zones_from_settings(EnvConfig()), "max_tf": 60})
    assert win.chart.tbr_item_count == 0                      # calculadas, pero ocultas
    win.tbr_btn.setChecked(True)
    assert win.chart.tbr_item_count > 0
    win.tbr_btn.setChecked(False)
    assert win.chart.tbr_item_count == 0
    win._on_tbr({"symbol": "EURUSD", "timeframe": "15m", "sessions": [], "available": False, "estimated": False,
                 "opacity": 0.15, "zones": [], "max_tf": 60})
    assert not win.tbr_btn.isEnabled() and "H1" in win.tbr_btn.toolTip()


def test_pulsar_un_tbr_dibuja_sus_desviaciones_solo_del_lado_roto():
    from datetime import date
    from PySide6.QtWidgets import QApplication
    from tradingbot.skills.tbr.zones import Level, Session
    from tradingbot.ui.chart import TBR_SD, ChartView
    QApplication.instance() or QApplication([])
    ts, high, low = candles(9, 40)
    df = pd.DataFrame({"ts": ts, "open": high, "high": high, "low": low, "close": low})
    chart = ChartView()
    chart.resize(800, 500)
    chart.set_candles(df)
    zone = Zone("london", "London", 120, 300, "#FF0000")
    def session(day, high_taken, low_taken):
        return Session(zone, day, -0.5, 9.5, True, 110.0, 100.0, (
            Level("high", 110.0, 9.5, 20.0 if high_taken else 41.0, high_taken),
            Level("low", 100.0, 9.5, 25.0 if low_taken else 41.0, low_taken),
            Level("mid", 105.0, 9.5, 12.0, True)))
    inside_only = session(date(2026, 10, 6), False, False)
    chart.set_tbr([inside_only], 0.15)
    vb = chart.getPlotItem().getViewBox()
    vb.setRange(xRange=(-2, 40), yRange=(60, 150), padding=0)
    from PySide6.QtCore import QPointF
    inside = vb.mapViewToScene(QPointF(4.5, 105.0))
    assert chart._tbr_at(inside) is None                     # con las zonas ocultas no se pulsa nada
    chart.show_tbr(True)
    base = chart.tbr_item_count
    assert chart._tbr_at(inside) == inside_only
    chart.toggle_tbr_sd(inside_only)
    assert chart.tbr_sd_count == 0 and chart.tbr_item_count == base   # el precio sigue dentro: sin líneas
    broke_up = session(date(2026, 10, 6), True, False)
    chart.set_tbr([broke_up])                                 # se recalcula: el TBR pulsado sigue marcado
    assert chart.tbr_sd_count == 1
    assert chart.tbr_item_count == base + 1 + len(TBR_SD)     # una curva y una etiqueta por nivel, solo arriba
    labels = {it.toPlainText(): it.pos() for it in chart._tbr_items if hasattr(it, "toPlainText")}
    assert set(labels) == {"+1 SD", "+2 SD", "+3 SD"}
    assert labels["+2 SD"].y() == 112.5 and labels["+2 SD"].x() == 9.5    # High + 2/8 del rango, desde el final del TBR   # desde la vela que rompe
    chart.set_tbr([session(date(2026, 10, 6), True, True)])  # luego toma también el Low: siguen solo las de arriba
    assert chart.tbr_sd_count == 1
    assert {it.toPlainText() for it in chart._tbr_items if hasattr(it, "toPlainText")} == {"+1 SD", "+2 SD", "+3 SD"}
    chart.toggle_tbr_sd(broke_up)
    assert chart.tbr_sd_count == 0 and chart.tbr_item_count == base


def test_las_desviaciones_coinciden_con_el_premarket_range_de_referencia():
    """NY Premarket Range del 2-dic-2026 (NAS100): Low 27.336,5, High 27.510 → −1/−2/−3 en 27.314,75 / 27.293,25 / 27.271,50."""
    from tradingbot.ui.chart import TBR_SD, TBR_SD_STEP
    high, low = 27510.0, 27336.5
    got = [low - n * TBR_SD_STEP * (high - low) for n in TBR_SD]
    assert [round(p * 4) / 4 for p in got] == pytest.approx([27314.75, 27293.25, 27271.5], abs=0.25)


def test_la_tbr_pre_mkt_va_de_7_a_9_en_azul_claro_en_ventana9_55_y_barrido_nyam():
    from pathlib import Path
    from tradingbot.envconfig import load
    env = load(Path(__file__).resolve().parent.parent / "tradingbot.env", environ={})
    for profile in ("VENTANA9_55", "BARRIDO_NYAM"):
        own = env.section(f"{profile}_TBR")
        zones = {z.key: z for z in zones_from_settings(env.section("TBR"), own.get_list("ZONES"), own)}
        z = zones["PRE_MKT"]
        assert (z.name, z.hours, z.color, z.box, z.mid, z.opacity) == ("Pre-Mkt", "07:00-09:00", "#B3E5FC", True, True, 0.04)
        assert zones["PRE_NY"].draw is (profile != "VENTANA9_55")                     # el RTH se calcula, pero en Ventana9_55 no se ve
        assert zones["ASIA"].opacity is None                                           # el resto, con la opacidad general
        assert {"ASIA", "LONDON"} <= set(zones) and zones["ASIA"].box and zones["ASIA"].mid
    assert "PRE_MKT" not in {z.key for z in zones_from_settings(env.section("TBR"))}   # el resto de perfiles no cambia


def test_una_zona_con_draw_false_se_calcula_pero_no_se_dibuja():
    from PySide6.QtWidgets import QApplication
    from tradingbot.ui.chart import ChartView
    QApplication.instance() or QApplication([])
    ts, high, low = candles(9, 16)
    env = EnvConfig({"TBR_ZONES": "PRE_NY, NY_AM", "X_TBR_PRE_NY_DRAW": "false"})
    zs = zones_from_settings(env.section("TBR"), overrides=env.section("X_TBR"))
    sessions = compute(ts, high, low, zs, AHEAD, 15, 1)
    assert {s.zone.key for s in sessions} == {"PRE_NY", "NY_AM"}
    chart = ChartView()
    df = pd.DataFrame({"ts": ts, "open": high, "high": high, "low": low, "close": low})
    chart.set_candles(df)
    chart.set_tbr(sessions)
    assert {s.zone.key for s in chart._tbr_sessions} == {"NY_AM"}


def test_los_niveles_sin_tomar_se_cortan_en_el_cambio_de_dia_del_dia_siguiente():
    """London del lunes (NAS100, día de 18:00 a 18:00): sin tomar, llega hasta el martes a las 18:00."""
    zone = Zone("LONDON", "London", 120, 300, "#FF3B30")
    hours = [h for h in np.arange(-24 + 2, 24 * 3, 1.0) if not (17 <= h % 24 < 18)]   # velas H1 desde el lunes 02:00, sin la pausa 17-18
    ts = np.array([server_ts(h) for h in hours], dtype=np.int64)
    first = np.array([h < -24 + 5 for h in hours])                    # nadie vuelve a tocar el High ni el Low de London del lunes
    high = np.where(first, 110.0, 105.0)
    low = np.where(first, 100.0, 104.0)
    monday = compute(ts, high, low, [zone], AHEAD, 60, 10, 18 * 60)[0]
    assert monday.day.weekday() == 0
    level = {l.kind: l for l in monday.levels}
    assert not level["high"].taken
    assert level["high"].x1 == float(np.searchsorted(ts, server_ts(18))) - 0.5        # martes 18:00 (NY_DAY es martes)
    young = compute(ts[:30], high[:30], low[:30], [zone], AHEAD, 60, 10, 18 * 60)[0]   # el martes aún no ha cerrado: llega al borde
    assert {l.kind: l for l in young.levels}["high"].x1 == 30 - 1 + tbr.EXTEND_BARS
