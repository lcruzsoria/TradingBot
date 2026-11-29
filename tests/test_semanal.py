"""Predicción de la vela semanal en la tarjeta de Bias (skills/bias/semanal.py)."""
from __future__ import annotations

import time
from datetime import date, datetime, timedelta

import numpy as np
import pandas as pd
import pytest

from tradingbot.skills.bias.semanal import CRT_SHORT, TABLE, forecast, trading_monday

AHEAD = 7 * 3600


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def weeks(n: int, first_monday: date, last=(1.10, 1.00, 1.09)) -> pd.DataFrame:
    """n velas W1 de rango 0,05 (la última con el máximo, mínimo y cierre dados), en hora del servidor (domingo 00:00)."""
    rows = []
    for i in range(n):
        sunday = datetime.combine(first_monday + timedelta(weeks=i), datetime.min.time()) - timedelta(days=1)
        ts = int((sunday - datetime(1970, 1, 1)).total_seconds())
        h, l, c = last if i == n - 1 else (1.05, 1.00, 1.02)
        rows.append((ts, 1.01, h, l, c))
    return pd.DataFrame(rows, columns=["ts", "open", "high", "low", "close"])


def test_semana_de_trading_domingo_17h_a_viernes_17h():
    assert trading_monday(datetime(2026, 11, 29, 16, 59)) == date(2026, 11, 30)    # domingo antes de abrir: la que empieza
    assert trading_monday(datetime(2026, 11, 29, 17, 0)) == date(2026, 11, 30)
    assert trading_monday(datetime(2026, 12, 4, 16, 59)) == date(2026, 11, 30)     # viernes antes del cierre
    assert trading_monday(datetime(2026, 12, 4, 17, 0)) == date(2026, 12, 7)       # viernes tras el cierre: la siguiente
    assert trading_monday(datetime(2026, 12, 2, 3, 0)) == date(2026, 11, 30)


def test_prediccion_con_la_ultima_semana_cerrada_y_fija_toda_la_semana():
    df = weeks(20, date(2026, 7, 20))                 # la última empieza el lunes 30/11
    args = (df["ts"], df["open"], df["high"], df["low"], df["close"], AHEAD)
    on_sunday = forecast(*args, datetime(2026, 11, 29, 18, 0))
    on_thursday = forecast(*args, datetime(2026, 12, 3, 10, 0))
    assert on_sunday == on_thursday                   # la vela en curso no cambia la predicción
    # la semana anterior (23/11) tuvo rango normal y cerró en el medio
    assert on_sunday.week == date(2026, 11, 30) and on_sunday.cell == (1, 1)
    assert on_sunday.probs == TABLE[(1, 1)][1]
    # el sábado anterior, con el mercado cerrado, ya era la predicción de esa misma semana
    saturday = forecast(*args, datetime(2026, 11, 28, 12, 0))
    assert saturday == on_sunday


def test_rango_grande_y_cierre_arriba_apunta_a_tomar_el_pwh():
    df = weeks(14, date(2026, 8, 24), last=(1.12, 1.00, 1.115))   # rango 0,12 (2,2× la media) y cierre arriba
    fc = forecast(df["ts"], df["open"], df["high"], df["low"], df["close"], AHEAD, datetime(2026, 12, 1, 9, 0))
    assert fc.cell == (2, 2)
    assert fc.headline.startswith(CRT_SHORT[3])        # «Rompe PWH»
    assert fc.p_pwh > fc.p_pwl and fc.pwh == pytest.approx(1.12)
    assert "rango grande" in fc.reason and "tercio alto" in fc.reason and "no se pronostica" in fc.reason


def test_sin_semanas_suficientes_no_hay_prediccion():
    df = weeks(8, date(2026, 10, 5))
    assert forecast(df["ts"], df["open"], df["high"], df["low"], df["close"], AHEAD, datetime(2026, 12, 1)) is None


def test_la_skill_bias_publica_la_prediccion_una_vez_por_semana():
    from tradingbot.core import EventBus, Services, SkillManager
    from tradingbot.envconfig import EnvConfig
    from tradingbot.skills.bias.engine import BiasEngine
    import tradingbot.skills  # noqa: F401

    loads = []

    class Source:
        def load_recent(self, symbol, tf, bars):
            loads.append((symbol, tf))
            return weeks(30, trading_monday(datetime.now()) - timedelta(weeks=29))

    bus, events = EventBus(), []
    bus.subscribe("t", "bias.weekly", events.append)
    manager = SkillManager(bus, Services(Source(), BiasEngine([]), {"app": {}}, EnvConfig()), [{"type": "bias"}])
    manager.start()
    df = pd.DataFrame({"ts": np.arange(10) * 900, "open": 1.0, "high": 1.1, "low": 0.9, "close": 1.0})
    for _ in range(3):                                # recargas de la misma semana: una sola predicción
        bus.publish("candles.loaded", {"symbol": "EURUSD", "timeframe": "15m", "df": df}, source="feed")
    deadline = time.time() + 3
    while not events and time.time() < deadline:
        time.sleep(0.02)
    time.sleep(0.2)
    manager.stop()
    assert loads == [("EURUSD", "1w")] and len(events) == 1
    assert events[0].payload["forecast"] is not None and events[0].payload["symbol"] == "EURUSD"


def test_la_tarjeta_muestra_la_prediccion(qapp):
    from tradingbot.ui.widgets import BiasCard
    df = weeks(14, date(2026, 8, 24), last=(1.12, 1.00, 1.115))
    fc = forecast(df["ts"], df["open"], df["high"], df["low"], df["close"], AHEAD, datetime(2026, 12, 1, 9, 0))
    card = BiasCard()
    card.set_weekly("EURUSD", fc)
    assert card.week_caption.text() == "Semana 30/11 · EURUSD"
    assert card.week_value.text() == fc.headline and "PWH" in card.week_detail.text()
    assert "tercio alto" in card.week_box.toolTip()
    card.set_weekly("EURUSD", None, "faltan semanas cerradas")
    assert card.week_value.text() == "Sin predicción"


def test_niveles_de_referencia_4_semanas_y_nwog():
    from tradingbot.skills.bias.semanal import reference_levels
    o = [1.00, 1.02, 1.04, 1.06, 1.08]
    h = [1.03, 1.05, 1.07, 1.09, 1.11]
    l = [0.985, 1.005, 1.025, 1.045, 1.065]
    c = [1.01, 1.03, 1.05, 1.07, 1.10]
    names = {lv.name: lv.price for lv in reference_levels(o, h, l, c, week_open=1.13)}
    assert names["PWH"] == 1.11 and names["PWL"] == 1.065 and names["Máx. sem. -4"] == 1.05
    assert "Máx. sem. -5" not in names
    assert names["NWOG techo"] == 1.13 and names["NWOG suelo"] == 1.10 and names["NWOG CE"] == pytest.approx(1.115)
    assert names["NWOG -1 techo"] == 1.08 and names["NWOG -1 CE"] == pytest.approx(1.075)   # suelo 1.07 = Máx. sem. -3: sin repetir
    assert "NWOG -4 techo" in names


@pytest.mark.parametrize("last", [(1.12, 1.00, 1.115), (1.12, 1.00, 1.005), (1.06, 1.00, 1.03), (1.03, 1.00, 1.015)])
def test_la_vela_esquematica_respeta_el_escenario(last):
    from tradingbot.skills.bias.semanal import SIDE_OF
    df = weeks(14, date(2026, 8, 24), last=last)
    fc = forecast(df["ts"], df["open"], df["high"], df["low"], df["close"], AHEAD, datetime(2026, 12, 1, 9, 0))
    k = fc.sketch()
    side = SIDE_OF[fc.top]
    assert k.low < k.open < k.high and k.low <= k.close <= k.high
    assert (k.high > fc.pwh) == (side in ("pwh", "ambos"))
    assert (k.low < fc.pwl) == (side in ("pwl", "ambos"))
    assert 0 <= k.high_day <= 4 and 0 <= k.low_day <= 4
    assert "Vela esquemática" in fc.summary()


def test_antes_de_abrir_las_zonas_parten_del_cierre_del_viernes():
    df = weeks(14, date(2026, 8, 24))
    fc = forecast(df["ts"], df["open"], df["high"], df["low"], df["close"], AHEAD, datetime(2026, 12, 5, 12, 0))  # sábado
    assert fc.week == date(2026, 12, 7) and fc.week_open is None and fc.anchor == fc.prev_close
    assert "cierre del viernes" in fc.reason


def test_el_dialogo_dibuja_la_vela(qapp):
    from tradingbot.ui.semana_sketch import WeekSketchDialog
    df = weeks(14, date(2026, 8, 24), last=(1.12, 1.00, 1.115))
    fc = forecast(df["ts"], df["open"], df["high"], df["low"], df["close"], AHEAD, datetime(2026, 12, 1, 9, 0))
    dlg = WeekSketchDialog(fc, "EURUSD")
    assert not dlg.sketch.grab().isNull()


def test_vela_menos_1_frente_a_menos_2_como_contexto():
    from tradingbot.skills.bias.semanal import TABLE
    df = weeks(14, date(2026, 8, 24), last=(1.12, 1.00, 1.115))     # la -1 rompe y cierra por encima de la -2 (1.05)
    fc = forecast(df["ts"], df["open"], df["high"], df["low"], df["close"], AHEAD, datetime(2026, 12, 1, 9, 0))
    assert fc.prev_relation == "Exterior (barre ambos)" or fc.prev_relation == "Rompe y cierra arriba"
    assert fc.probs == TABLE[fc.cell][1]                              # no cambia la predicción
    assert "Vela -1 frente a -2" in fc.prev_text and fc.prev_text in fc.summary() and "contexto" in fc.reason
