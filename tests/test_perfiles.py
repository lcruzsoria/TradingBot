"""Perfiles: una cuenta por perfil con su saldo virtual, el stop a breakeven y la cabecera con el resultado del perfil."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import time
from datetime import date, datetime

import numpy as np
import pandas as pd
import pytest

from tradingbot.envconfig import EnvConfig, parse
from tradingbot.skills.cortex.order import Order
from tradingbot.skills.feed.datasource import AccountSnapshot, Quote
from tradingbot.skills.setup.account import Schedule, VirtualAccount, outcome
from tradingbot.skills.setup.positions import Closed, resolve

M15 = 900


def order(direction="long", price=100.0, stop=95.0, target=110.0, entry_ts=0):
    return Order("NAS100", "15m", direction, "Patrón de prueba", "p", "NY Open", date(2026, 10, 19), 0, 0, 0, price, stop,
                 target, "Bullish", 3.0, "GO", None, entry_ts, entry_ts + 24 * 3600)


def bars(rows, step=M15):
    """rows: (high, low, close) por vela, desde ts = 0."""
    return ([i * step for i in range(len(rows))], [r[0] for r in rows], [r[1] for r in rows], [r[2] for r in rows])


# -- breakeven ---------------------------------------------------------------------------------
def test_con_un_1r_a_favor_al_cierre_de_m15_el_stop_pasa_a_la_entrada_y_cierra_a_0():
    ts, high, low, close = bars([(105.5, 99.0, 105.2), (106.0, 99.9, 100.5), (101.0, 98.0, 99.0)])
    closed = resolve(order(), ts, high, low, close, be_r=1.0, bar_seconds=M15)
    assert closed.result == "breakeven" and closed.r == 0 and closed.exit_price == 100.0
    assert closed.exit_ts == M15 and closed.be_ts == 0 and outcome(closed.r) == "B"


def test_sin_breakeven_la_misma_operacion_acaba_en_stop():
    ts, high, low, close = bars([(105.5, 99.0, 105.2), (106.0, 99.9, 100.5), (101.0, 94.0, 95.0)])
    closed = resolve(order(), ts, high, low, close)
    assert closed.result == "stop" and closed.r == -1 and closed.be_ts is None


def test_el_breakeven_salta_en_cuanto_el_precio_toca_1r_sin_esperar_al_cierre_de_la_vela():
    # Entra en 100 con stop 95 (1 R = 105). La primera vela de 5 min toca 105,5 con su máximo y cierra en 103: el stop pasa a la
    # entrada desde la vela siguiente (aunque ningún cierre llegue a +1 R), y al volver a 99 cierra a 0 R.
    ts, high, low, close = bars([(105.5, 99.5, 103.0), (105.0, 101.0, 103.0), (103.0, 101.0, 102.0), (102.0, 99.0, 99.5),
                                 (99.0, 94.0, 94.5)], step=300)
    closed = resolve(order(), ts, high, low, close, be_r=1.0, bar_seconds=300)
    assert closed.result == "breakeven" and closed.r == 0 and closed.be_ts == int(ts[0])
    sin_toque = bars([(104.9, 99.5, 103.0), (103.0, 99.0, 99.5), (99.0, 94.0, 94.5)], step=300)       # el máximo se queda en +0,98 R
    assert resolve(order(), *sin_toque, be_r=1.0, bar_seconds=300).result == "stop"


def test_la_vela_que_aun_se_forma_no_cierra_la_posicion_y_en_cortos_el_breakeven_tambien_funciona():
    ts, high, low, close = bars([(101.0, 94.0, 94.5)])
    assert resolve(order("short", 100.0, 105.0, 90.0), ts, high, low, close, be_r=1.0, bar_seconds=M15) is None
    ts, high, low, close = bars([(101.0, 94.0, 94.5), (100.2, 96.0, 99.0)])
    closed = resolve(order("short", 100.0, 105.0, 90.0), ts, high, low, close, be_r=1.0, bar_seconds=M15)
    assert closed.result == "breakeven" and closed.r == 0


# -- cuenta virtual ----------------------------------------------------------------------------
def test_la_cuenta_virtual_empieza_con_el_saldo_y_suma_r_por_riesgo(tmp_path):
    path = tmp_path / "cuenta.json"
    acc = VirtualAccount(path, now=lambda: datetime(2026, 10, 19, 9, 0))
    assert acc.book(order(), Closed("objetivo", 110, 1, 2.0, 10.0), 1.0) is None       # sin capital inicial no apunta
    assert acc.start(100_000, "USD") and not acc.start(5, "EUR")                         # solo la primera vez
    assert acc.book(order(), Closed("objetivo", 110, 1, 2.0, 10.0), 1.0) == 2000.0      # +2 R con riesgo 1 % de 100.000
    assert acc.book(order(), Closed("stop", 95, 2, -1.0, -5.0), 1.0) == -1020.0         # 1 % de 102.000
    assert acc.book(order(), Closed("breakeven", 100, 3, 0.0, 0.0), 1.0) == 0.0
    again = VirtualAccount(path)                                                         # sigue ahí al reiniciar
    assert again.initial == 100_000 and again.balance == 100_980 and again.since == "2026-10-19T09:00:00"
    s = again.summary(1.0, [order()])
    assert (s["wins"], s["losses"], s["breakeven"]) == (1, 1, 1) and s["currency"] == "USD"
    assert s["open"] == [{"symbol": "NAS100", "direction": "long", "price": 100.0, "stop": 95.0}]


class FakeSource:
    def account(self):
        return AccountSnapshot(50_000.0, 50_000.0, 0.0, "USD")


def wait_for(items, n=1, seconds=3.0):
    deadline = time.time() + seconds
    while len(items) < n and time.time() < deadline:
        time.sleep(0.02)


def test_setup_fija_el_capital_al_conectar_y_consolida_el_forwardtest(tmp_path):
    """Setup cierra la operación, Stats la anota en el diario del perfil y, con la hora del servidor, la vela de 3 h del
    cierre ya terminó (todo ocurrió en 1970): pasa al saldo virtual."""
    from tradingbot.core import EventBus, Services, SkillManager
    import tradingbot.skills  # noqa: F401
    bus, accounts, closed, consolidated = EventBus(), [], [], []
    bus.subscribe("t", "setup.account", accounts.append)
    bus.subscribe("t", "setup.closed", closed.append)
    bus.subscribe("t", "setup.consolidated", consolidated.append)
    folder = tmp_path / "perfiles" / "puprime"
    cfg = {"app": {"data_dir": str(folder)}}
    manager = SkillManager(bus, Services(FakeSource(), None, cfg, EnvConfig(parse(""))),
                           [{"type": "setup"}, {"type": "stats"}])
    manager.start()
    bus.publish("feed.connected", {"info": "", "symbols": []}, source="feed")
    bus.publish("setup.order", {"order": order()}, source="cortex")
    df = pd.DataFrame({"ts": [0, M15, 2 * M15], "high": [105.5, 106.0, 101.0], "low": [99.0, 99.9, 98.0],
                       "close": [105.2, 100.5, 99.0]})
    bus.publish("setup.candles", {"symbol": "NAS100", "timeframe": "15m", "df": df}, source="cortex")
    wait_for(closed)
    deadline = time.time() + 3
    while not list(folder.glob("forwardtest/*.jsonl")) and time.time() < deadline:
        time.sleep(0.02)
    time.sleep(0.1)
    bus.publish("clock.offset", {"server_offset": 3 * 3600, "offset_source": "detectado"}, source="quotes")
    wait_for(consolidated)
    time.sleep(0.1)
    manager.stop()
    p = closed[0].payload
    assert p["closed"].result == "breakeven" and p["consolidate_at"] == 3 * 3600 and p["consolidate_hours"] == 3
    c = consolidated[0].payload
    assert [t["result"] for t in c["trades"]] == ["breakeven"] and c["balance"] == 50_000.0
    last = accounts[-1].payload
    assert last["started"] and last["initial"] == 50_000 and last["breakeven"] == 1 and last["open"] == []
    assert last["pending"] == 0
    assert (folder / "cuenta.json").exists() and (folder / "abiertas.json").exists()   # los datos van en su perfil


# -- consolidación del forwardtest ------------------------------------------------------------
H = 3600


def closing(symbol, exit_ts, r, entry_ts):
    from dataclasses import replace
    o = replace(order(entry_ts=entry_ts), symbol=symbol)
    return o,Closed("objetivo" if r > 0 else "stop" if r < 0 else "breakeven", 100.0, exit_ts, r, 0.0)


def test_cada_cierre_se_consolida_al_terminar_su_vela_de_3h_indices_o_4h_resto():
    sched = Schedule()
    assert sched.due("NAS100", 10 * H + 5) == 12 * H and sched.due("USTEC.s", 12 * H) == 15 * H     # índices: 3 h
    assert sched.due("EURUSD", 10 * H + 5) == 12 * H and sched.due("XAUUSD", 12 * H + 1) == 16 * H  # resto: 4 h
    with pytest.raises(ValueError, match="SETUP_CONSOLIDATE_HOURS"):
        Schedule(3, 5)


def test_la_cuenta_consolida_lo_que_toca_y_deja_lo_demas_pendiente(tmp_path):
    acc = VirtualAccount(tmp_path / "cuenta.json")
    closes = [closing("NAS100", 10 * H, -1.0, 9 * H), closing("EURUSD", 13 * H, 2.0, 11 * H),
              closing("US500", 11 * H, 0.0, 10 * H)]
    assert acc.consolidate(closes, 20 * H, 1.0, Schedule()) == [] and len(acc.pending) == 3    # sin capital: nada
    acc.start(100_000, "USD")
    new = acc.consolidate(closes, 12 * H, 1.0, Schedule())        # a las 12: la vela de 9-12 de los índices terminó
    assert [t["symbol"] for t in new] == ["NAS100", "US500"] and acc.balance == 99_000
    assert acc.pending == [16 * H]                                # EURUSD (cerró a las 13): al acabar la vela de 12-16
    assert acc.summary(1.0)["pending"] == 1 and acc.summary(1.0)["next_at"] == 16 * H
    assert acc.consolidate(closes, 15 * H, 1.0, Schedule()) == []
    assert [t["symbol"] for t in acc.consolidate(closes, 16 * H, 1.0, Schedule())] == ["EURUSD"]
    assert acc.balance == 99_000 + 1_980 and acc.pending == []    # +2 R con el 1 % de 99.000
    assert acc.consolidate(closes, 30 * H, 1.0, Schedule()) == []                     # nunca dos veces la misma
    again = VirtualAccount(tmp_path / "cuenta.json")
    assert again.balance == 100_980 and (again.count("G"), again.count("P"), again.count("B")) == (1, 1, 1)


def test_el_diario_da_todas_las_cerradas_sin_repetir(tmp_path):
    from tradingbot.skills.stats.journal import Journal
    months = iter([datetime(2026, 9, 30, 22), datetime(2026, 10, 1, 9), datetime(2026, 10, 1, 9, 5)])
    j = Journal(tmp_path, now=lambda: next(months))
    a, b = closing("NAS100", 10 * H, -1.0, 9 * H), closing("EURUSD", 13 * H, 2.0, 11 * H)
    j.closed(*a)
    j.closed(*b)
    j.closed(*b)                                                  # repetida (p. ej. tras reiniciar): una sola vez
    got = j.closes()
    assert sorted((o.symbol, c.r) for o, c in got) == [("EURUSD", 2.0), ("NAS100", -1.0)]


# -- configuración -----------------------------------------------------------------------------
def test_los_perfiles_tienen_nombre_visible_y_terminal_propio(tmp_path):
    from tradingbot.config import load_profiles
    env = tmp_path / ".env"
    env.write_text("MT5_DEFAULT=metaquotes\nMT5_PATH=C:\\mt5\\terminal64.exe\n"
                   "MT5_METAQUOTES_LOGIN=1\nMT5_METAQUOTES_SERVER=MetaQuotes-Demo\n"
                   "MT5_PUPRIME_LOGIN=2\nMT5_PUPRIME_SERVER=PUPrime-Demo\nMT5_PUPRIME_NAME=PUPrime-Demo\n"
                   "MT5_PUPRIME_PATH=C:\\puprime\\terminal64.exe\n", encoding="utf-8")
    profiles, default = load_profiles(env)
    assert default == "metaquotes" and profiles["metaquotes"].display == "metaquotes"
    assert profiles["puprime"].display == "PUPrime-Demo" and profiles["puprime"].label.startswith("PUPrime-Demo - 2 @")
    assert profiles["puprime"].terminal_path == "C:\\puprime\\terminal64.exe"
    assert profiles["metaquotes"].terminal_path == "C:\\mt5\\terminal64.exe"


def test_el_ultimo_perfil_elegido_se_recuerda(tmp_path):
    from tradingbot import settings
    path = tmp_path / "s.json"
    assert settings.load_profile(path) is None
    settings.save_watchlist(["NAS100"], path)
    settings.save_profile("PUPrime", path)
    assert settings.load_profile(path) == "puprime" and settings.load_watchlist([], path) == ["NAS100"]


def test_cada_perfil_tiene_su_lista_de_quotes(tmp_path):
    from tradingbot import settings
    path = tmp_path / "s.json"
    settings.save_watchlist(["NAS100", "USOIL"], path)                       # la de antes de los perfiles: la común
    settings.save_watchlist(["NAS100", "XAUUSD.s"], path, profile="PUPrime")
    assert settings.load_watchlist([], path, profile="puprime") == ["NAS100", "XAUUSD.s"]
    assert settings.load_watchlist([], path, profile="metaquotes") == ["NAS100", "USOIL"]   # sin lista propia: la común
    assert settings.load_watchlist([], path) == ["NAS100", "USOIL"]


# PUPrime-Demo: los mercados llevan el sufijo .s y el petróleo se llama CL-OIL.s; tiene acciones DOW, CL y SPX.
PUPRIME = ["NAS100.s", "NAS100ft.s", "SP500.s", "SP500ft.s", "SPX", "DJ30.s", "DJ30ft.s", "DOW", "EURUSD", "EURUSD.s",
           "XAUUSD.s", "XAUUSD.crp", "CL-OIL.s", "CL", "BTCUSD", "BTCUSD#", "ETHUSD"]


def names(listing):
    return {n.lower(): n for n in listing}


@pytest.mark.parametrize("ours, theirs", [
    ("NAS100", "NAS100.s"), ("nas100", "NAS100.s"), ("SP500", "SP500.s"), ("DJ30", "DJ30.s"), ("EURUSD", "EURUSD"),
    ("XAUUSD", "XAUUSD.s"), ("USOIL", "CL-OIL.s"), ("BTCUSD", "BTCUSD"), ("ETHUSD", "ETHUSD"), ("US500", "SP500.s"),
    ("GER40", None)])
def test_los_mercados_se_traducen_al_nombre_del_broker(ours, theirs):
    from tradingbot.skills.feed.mt5_client import equivalent
    assert equivalent(ours, names(PUPRIME)) == theirs


def test_la_equivalencia_propia_del_perfil_manda(tmp_path):
    from tradingbot.config import ConfigError, load_profiles
    from tradingbot.skills.feed.mt5_client import equivalent
    env = tmp_path / ".env"
    env.write_text("MT5_PUPRIME_LOGIN=2\nMT5_PUPRIME_SERVER=PUPrime-Demo\n"
                   "MT5_PUPRIME_SYMBOLS=NAS100=NAS100ft.s, usoil = CL-OIL.s\n", encoding="utf-8")
    profile = load_profiles(env)[0]["puprime"]
    assert profile.symbol_map == {"nas100": "NAS100ft.s", "usoil": "CL-OIL.s"}
    assert equivalent("NAS100", names(PUPRIME), profile.symbol_map) == "NAS100ft.s"
    assert equivalent("NAS100", names(PUPRIME), {"nas100": "NOEXISTE"}) is None   # si el broker no lo tiene, se avisa
    env.write_text("MT5_PUPRIME_LOGIN=2\nMT5_PUPRIME_SERVER=PUPrime-Demo\nMT5_PUPRIME_SYMBOLS=NAS100\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="MT5_PUPRIME_SYMBOLS"):
        load_profiles(env)


def test_al_cambiar_de_perfil_se_arranca_igual_pero_con_el_otro():
    from tradingbot.__main__ import relaunch_args
    assert relaunch_args(["--theme", "negro", "--profile", "metaquotes"], "puprime") == \
        ["-m", "tradingbot", "--theme", "negro", "--profile", "puprime"]
    assert relaunch_args(["--profile=metaquotes"], "puprime") == ["-m", "tradingbot", "--profile", "puprime"]


def test_los_datos_antiguos_pasan_al_perfil_por_defecto(tmp_path, monkeypatch):
    from tradingbot import __main__ as entry
    from tradingbot import config
    monkeypatch.setattr(entry, "PROJECT_ROOT", tmp_path)
    (tmp_path / "data" / "setup").mkdir(parents=True)
    (tmp_path / "data" / "setup" / "abiertas.json").write_text("[]", encoding="utf-8")
    (tmp_path / "data" / "forwardtest").mkdir()
    entry.migrate_legacy_data("puprime", "metaquotes")                                   # otro perfil: no se toca
    assert not config.profile_dir("puprime").exists()
    entry.migrate_legacy_data("metaquotes", "metaquotes")
    assert (config.profile_dir("metaquotes") / "abiertas.json").exists()
    assert (config.profile_dir("metaquotes") / "forwardtest").is_dir()
    assert not (tmp_path / "data" / "forwardtest").exists()


# -- letra ---------------------------------------------------------------------------------------
def test_ui_font_elige_la_letra_del_mockup_o_la_clasica():
    from tradingbot.ui import theme
    try:
        theme.set_font("mockup")
        sheet = theme.stylesheet()
        assert '"Inter"' in sheet.split("font-family:")[1].split(";")[0] and "font-weight: 700" not in sheet
        theme.set_font("clasica")
        assert "font-weight: 700" in theme.stylesheet() and theme.font_families()[0] == "Segoe UI"
        with pytest.raises(theme.ThemeError):
            theme.set_font("comic")
    finally:
        theme.set_font(None)


# -- cabecera ------------------------------------------------------------------------------------
def make_window(tmp_path, monkeypatch, app_extra=None):
    from PySide6.QtWidgets import QApplication
    from tradingbot import settings
    from tradingbot.core import EventBus, Services, SkillManager
    from tradingbot.ui.main_window import MainWindow
    QApplication.instance() or QApplication([])
    monkeypatch.setattr(settings, "SETTINGS_FILE", tmp_path / "s.json")
    cfg = {"app": {"symbol": "NAS100", "timeframe": "15m", "watchlist": ["NAS100"], **(app_extra or {})}}
    return MainWindow(EventBus(), SkillManager(EventBus(), Services(None, None, cfg, EnvConfig()), []), cfg, "t")


def test_la_cabecera_muestra_el_saldo_virtual_el_resultado_y_g_p_b(tmp_path, monkeypatch):
    win = make_window(tmp_path, monkeypatch, {"profiles": [("metaquotes", "metaquotes"), ("puprime", "PUPrime-Demo")],
                                               "profile_name": "puprime"})
    assert win.profile_box.currentText() == "PUPrime-Demo" and win.profile_box.count() == 2
    assert not hasattr(win, "stat_open")                                                 # «Mercados abiertos» ya no está
    win._on_setup_account({"started": True, "initial": 100_000.0, "balance": 102_350.0, "currency": "USD",
                           "since": "2026-10-19T09:00:00", "wins": 7, "losses": 3, "breakeven": 1, "risk_pct": 1.0,
                           "risk_amount": 1023.5, "open": [{"symbol": "NAS100", "direction": "long", "price": 100.0,
                                                            "stop": 95.0}]})
    assert win.stat_balance.value.text() == "102,350.00"
    assert win.stat_result.value.text() == "+2.35%" and "capital inicial 100,000" in win.stat_result.sub.text()
    assert "#9E9E9E" in win.stat_trades.value.text() and win.stat_trades.sub.text() == "ninguna hoy"   # sin forwardtest de hoy
    win.last_quotes = {"nas100": Quote("NAS100", 102.5, 102.6, 0)}                       # +0,5 R flotante
    win._apply_account(None)
    assert win.stat_pnl.value.text() == "+511.75" and "equity 102,861.75" in win.stat_balance.sub.text()


def test_la_tarjeta_operaciones_muestra_solo_el_dia_en_curso(tmp_path, monkeypatch):
    from dataclasses import replace
    from datetime import timezone
    from tradingbot.skills.stats.session import TradeStats
    from tradingbot.ui.stats_dialog import _ny_today
    win = make_window(tmp_path, monkeypatch)
    noon = _ny_today().replace(hour=12, minute=0, second=0, microsecond=0, tzinfo=timezone.utc)
    now = int(noon.timestamp()) + win.ny_shift                                  # hoy a mediodía NY, hora del servidor
    s = TradeStats()
    for i, (r, when, how) in enumerate(((2.0, now - 60, "objetivo"), (-1.0, now - 120, "stop"), (0.0, now - 180, "stop"),
                                        (2.0, now - 2 * 86400, "objetivo"), (0.4, now - 90, "tiempo"))):
        o = replace(order(), entry_ts=when, symbol=f"M{i}")
        s.executed(o)
        s.closed(o, Closed(how, 0.0, when + 60, r, 0.1))
    s.executed(replace(order(), entry_ts=now - 30, symbol="ABIERTA"))
    win._on_stats_session({"stats": s})
    text = win.stat_trades.value.text()
    assert "1 G" in text and "1 P" in text and "1 B" in text and "1 T" in text    # la de hace dos días no cuenta; la de tiempo, en T y no en G
    assert win.stat_trades.sub.text() == "4 cerradas · 1 abierta hoy · +1.40 R"
    assert "○" in text and "0 NG" in text                                         # bola transparente: las NO GO de hoy
    from tradingbot.skills.stats.session import Signal
    s.decision(False, Signal(False, "USTEC", "15m", "Reversión", "long", "contra el sesgo", now - 10, "London"))
    s.decision(False, Signal(False, "USTEC", "15m", "Reversión", "long", "contra el sesgo", now - 3 * 86400, "London"))
    win._on_stats_session({"stats": s})
    assert "1 NG" in win.stat_trades.value.text()                                  # la de hace tres días no cuenta


# -- perfil Calendario: la cuenta de PUPrime, solo con su estrategia y 25.000 USD simulados --------------------------
def test_un_perfil_con_base_usa_la_cuenta_de_otro_y_trae_su_estrategia_y_capital(tmp_path):
    from tradingbot.config import load_profiles, strategy_skills
    env = tmp_path / ".env"
    env.write_text("MT5_PUPRIME_LOGIN=7\nMT5_PUPRIME_SERVER=PUPrime-Demo\nMT5_PUPRIME_PASSWORD=x\n"
                   "MT5_CALENDARIO_BASE=puprime\nMT5_CALENDARIO_NAME=Calendario\nMT5_CALENDARIO_STRATEGY=Calendario\n"
                   "MT5_CALENDARIO_CAPITAL=25000\n", encoding="utf-8")
    profiles, _ = load_profiles(env)
    cal, pup = profiles["calendario"], profiles["puprime"]
    assert (cal.login, cal.server, cal.password) == (pup.login, pup.server, pup.password)
    assert (cal.strategy, cal.capital, cal.currency, cal.display) == ("calendario", 25_000.0, "USD", "Calendario")
    assert pup.strategy == "" and pup.capital is None
    kept = strategy_skills([{"type": t} for t in ("cortex", "pattern", "tbr", "calendario")], "calendario")
    assert [s["type"] for s in kept] == ["cortex", "calendario"]


def test_la_base_tiene_que_ser_otro_perfil(tmp_path):
    from tradingbot.config import ConfigError, load_profiles
    env = tmp_path / ".env"
    env.write_text("MT5_A_BASE=nadie\n", encoding="utf-8")
    with pytest.raises(ConfigError):
        load_profiles(env)


def test_el_capital_simulado_fijo_no_depende_del_saldo_de_mt5(tmp_path):
    acc = VirtualAccount(tmp_path / "cuenta.json")
    assert acc.start(25_000, "USD") and acc.initial == 25_000 and acc.currency == "USD"
    assert not acc.start(100_000, "EUR") and VirtualAccount(tmp_path / "cuenta.json").initial == 25_000


def test_la_lista_de_mercados_de_un_perfil_de_estrategia_no_hereda_la_comun(tmp_path):
    from tradingbot import settings
    path = tmp_path / "s.json"
    settings.save_watchlist(["EURUSD", "XAUUSD"], path)
    assert settings.load_watchlist(["NAS100", "DJ30"], path, profile="calendario", common=False) == ["NAS100", "DJ30"]
    assert settings.load_watchlist(["NAS100", "DJ30"], path, profile="calendario") == ["EURUSD", "XAUUSD"]
    settings.save_watchlist(["DJ30"], path, profile="calendario")
    assert settings.load_watchlist(["NAS100"], path, profile="calendario", common=False) == ["DJ30"]


def test_el_perfil_barrido_nyam_usa_la_cuenta_de_puprime_con_10000_y_solo_el_doble_barrido(tmp_path):
    from tradingbot.config import STRATEGY_PATTERNS, load_profiles, strategy_skills
    env = tmp_path / ".env"
    env.write_text("MT5_PUPRIME_LOGIN=7\nMT5_PUPRIME_SERVER=PUPrime-Demo\nMT5_PUPRIME_PASSWORD=x\n"
                   "MT5_BARRIDO_NYAM_BASE=puprime\nMT5_BARRIDO_NYAM_NAME=Barrido_NYAM\n"
                   "MT5_BARRIDO_NYAM_STRATEGY=barrido_nyam\nMT5_BARRIDO_NYAM_CAPITAL=10000\n", encoding="utf-8")
    p = load_profiles(env)[0]["barrido_nyam"]
    assert (p.login, p.server, p.display, p.strategy, p.capital, p.currency) == (7, "PUPrime-Demo", "Barrido_NYAM",
                                                                                "barrido_nyam", 10_000.0, "USD")
    assert "barrido_nyam" not in STRATEGY_PATTERNS                                   # no usa Pattern: tiene su propia skill
    kept = strategy_skills([{"type": t} for t in ("cortex", "pattern", "tbr", "calendario")], "barrido_nyam")
    assert [(s["type"], s.get("slot")) for s in kept] == [("cortex", None), ("tbr", None), ("barrido", 4), ("smt", "aux2")]   # skill propia en un hexágono grande, sin Pattern ni Calendario, y SMT en un auxiliar


# -- perfil Barrido_NYAM: barrido del RTH --------------------------------------------------------------------------
def _barrido_ctx(candles, rth=(100.0, 90.0), previas=(), symbol="NAS100"):
    """Velas de M5 desde las 09:55 (hora NY = servidor): (open, high, low, close). RTH 09:00-10:00 (rango `rth`: High, Low)."""
    from tradingbot.skills._comun.contratos import ActiveTbr
    from tradingbot.skills.barrido.rth import Contexto, Zona
    day, base = date(1970, 1, 1), 9 * 3600 + 55 * 60
    ts = np.array([base + 300 * i for i in range(len(candles))])
    o, h, l, c = (np.array(x, dtype=float) for x in zip(*candles))
    zona = Zona("PRE_NY", "RTH", day, rth[0], rth[1], 10 * 3600)
    return Contexto(symbol, 5, ts, o, h, l, c, 0, ActiveTbr("PRE_NY", "RTH", day, rth[0], rth[1], 0, 0), zona, tuple(previas), len(ts) - 1)


IN = (95, 98, 93, 95)           # vela dentro del RTH (90-100)
OUT = (102, 104, 100, 103)      # vela que cierra fuera (por arriba)


def test_barrido_rth_la_rotura_es_un_cierre_fuera_y_la_entrada_la_primera_vela_que_vuelve_dentro():
    from tradingbot.skills.barrido.rth import analizar
    # 09:55 y 10:00 dentro; 10:05 y 10:10 cierran fuera (rotura y swing en 105); 10:15 cierra dentro en 98: el stop fijo de 30 puntos (128) cubre el swing
    hits, _ = analizar(_barrido_ctx([(95, 99, 94, 96), (96, 98, 95, 97), (97, 103, 96, 102), (102, 105, 99, 101), (101, 102, 97, 98)]))
    assert [(h.direction, h.status, h.x) for h in hits] == [("short", "detected", 4)]
    assert hits[0].price == 98 and hits[0].levels == {"stop": 128.0, "target": 90.0, "be": 68.0}   # be: el Low de NY Open (95) está a 0,1 R de la entrada; el mínimo de 1 R lo deja en 98 - 30 = 68
    # el swing queda a más de 30 puntos de la entrada (140): el stop es el swing + 5
    hits, _ = analizar(_barrido_ctx([(95, 99, 94, 96), (96, 98, 95, 97), (97, 103, 96, 102), (102, 140, 99, 101), (101, 102, 97, 98)]))
    assert hits[0].levels["stop"] == 145.0
    # rompe por debajo: largo, entrada en 91, el stop fijo queda 30 puntos por debajo (61) y el objetivo es el High del RTH
    hits, _ = analizar(_barrido_ctx([(95, 99, 94, 96), (96, 98, 95, 97), (92, 93, 87, 88), (88, 91, 86, 91)]))
    assert [(h.direction, h.x) for h in hits] == [("long", 3)] and hits[0].levels == {"stop": 61.0, "target": 100.0, "be": 121.0}     # el High de NY Open (98) está a 0,23 R: el breakeven se arma a +1 R (91 + 30)
    # una mecha que supera el nivel y cierra dentro no es una rotura (caso del 3 de noviembre): la entrada es tras la rotura real
    hits, _ = analizar(_barrido_ctx([(95, 99, 94, 96), (96, 98, 95, 97), (97, 103, 96, 98), (98, 104, 97, 102), (102, 103, 99, 99)]))
    assert [(h.direction, h.x) for h in hits] == [("short", 4)] and hits[0].levels["stop"] == 129.0


def test_barrido_continuacion_toca_el_50_y_entra_a_favor_de_la_rotura_con_stop_40_y_2r():
    from tradingbot.skills.barrido.continuacion import Ajustes, KEY, analizar
    toca = (96, 98, 94, 97)                                              # toca el 50 % del RTH (95) con la mecha
    sin_toque = (97, 99, 96, 98)
    rth = Ajustes(target="rth")                                          # objetivo de la regla anterior (el otro lado del RTH, mínimo 2R)
    hits, _ = analizar(_barrido_ctx([IN, toca, (97, 104, 96, 103)]), rth)     # 10:05 cierra por encima: largo a favor
    assert [(h.key, h.direction, h.x, h.price, h.levels) for h in hits] == [(KEY, "long", 2, 103.0, {"stop": 63.0, "target": 183.0})]
    hits, _ = analizar(_barrido_ctx([IN, toca, (92, 93, 86, 88)]), rth)       # por debajo: corto (cualquier lado)
    assert [(h.direction, h.levels) for h in hits] == [("short", {"stop": 128.0, "target": 8.0})]
    assert analizar(_barrido_ctx([IN, sin_toque, (97, 104, 96, 103)]))[0] == []      # rompe sin haber tocado el 50 %
    assert analizar(_barrido_ctx([IN, (97, 104, 94, 103)]))[0] == []                 # el toque de la propia vela que rompe no cuenta
    assert analizar(_barrido_ctx([IN, toca, (97, 104, 96, 99)]))[0] == []            # una mecha fuera sin cierre fuera no es rotura
    tarde = [IN] + [sin_toque] * 11 + [toca, (97, 104, 96, 103)]                       # la rotura es la vela de las 11:00: anulado
    assert analizar(_barrido_ctx(tarde))[0] == []
    assert analizar(_barrido_ctx([IN, toca, (97, 104, 96, 103)], symbol="SP500"))[0] == []   # solo Nasdaq
    a = Ajustes.desde(EnvConfig(parse("STOP_POINTS=10\nRR=3\nMARKETS=SP500\nTARGET=rth\n")))
    hits, _ = analizar(_barrido_ctx([IN, toca, (97, 104, 96, 103)], symbol="SP500"), a)
    assert hits[0].levels == {"stop": 93.0, "target": 133.0, "be": 123.0, "be_stop": 118.0}   # objetivo a 3R: a +2R asegura +1,5R
    with pytest.raises(ValueError, match="BARRIDO_CONTINUACION_RR"):
        Ajustes.desde(EnvConfig(parse("RR=0\n")))


def test_barrido_continuacion_objetivo_en_el_otro_lado_del_rth_y_stop_asegurado_a_2r():
    from types import SimpleNamespace
    from tradingbot.skills.barrido.continuacion import Ajustes, analizar
    from tradingbot.skills.setup.positions import resolve
    rango = (100.0, 0.0)                                                 # RTH de 100 puntos: 50 % en 50
    hits, _ = analizar(_barrido_ctx([(50, 60, 45, 55), (55, 60, 48, 58), (58, 104, 57, 103)], rth=rango), Ajustes(target="rth"))
    # largo en 103: el otro lado (el Low, 0) queda a 103 puntos = 2,6 R > 2R -> objetivo 206; a +2R (183) el stop pasa a +1,5R (163)
    assert hits[0].levels == {"stop": 63.0, "target": 206.0, "be": 183.0, "be_stop": 163.0}
    sin_lock = Ajustes.desde(EnvConfig(parse("LOCK_AT=0\nTARGET=rth\n")))
    assert analizar(_barrido_ctx([(50, 60, 45, 55), (55, 60, 48, 58), (58, 104, 57, 103)], rth=rango), sin_lock)[0][0].levels == {
        "stop": 63.0, "target": 206.0}
    with pytest.raises(ValueError, match="LOCK_R"):
        Ajustes.desde(EnvConfig(parse("LOCK_R=2\n")))
    # Setup: toca +2R, el stop pasa a +1,5R desde la vela siguiente y, si vuelve, cierra «asegurado» con +1,5 R
    order = SimpleNamespace(direction="long", price=103.0, stop=63.0, target=206.0, entry_ts=0, close_ts=10_000, be_price=183.0,
                            be_stop=163.0)
    ts = np.array([0, 300, 600, 900])
    done = resolve(order, ts, np.array([110, 190, 170, 165]), np.array([100, 150, 165, 160]), np.array([105, 180, 168, 161]), None, 300)
    assert (done.result, done.exit_price, round(done.r, 2)) == ("asegurado", 163.0, 1.5)


def test_barrido_continuacion_objetivo_a_2_sd_del_ny_open_solo_cuando_cierra():
    from types import SimpleNamespace
    from tradingbot.skills.barrido.continuacion import Ajustes, analizar
    from tradingbot.skills.setup.positions import resolve
    a = Ajustes.desde(None)
    assert (a.target, a.target_sd, a.sd_step, a.target_hours) == ("ny_open", 2.0, 0.125, (600, 720))
    toca = (96, 98, 94, 97)
    hits, _ = analizar(_barrido_ctx([IN, toca, (97, 104, 96, 103)]), a)       # largo en 103 a las 10:05; el NY Open aún se forma
    lv = hits[0].levels
    assert (lv["target_desde"], lv["target_hasta"], lv["target_sd"]) == (36000, 43200, 0.25)     # 10:00-12:00 (NY = servidor) y 2 x 1/8
    assert lv["target"] == 106.5                                               # referencia con lo formado desde las 10:00 (High 104, Low 94)
    assert (lv["be"], lv["be_stop"]) == (183.0, 163.0)                         # el asegurado se arma aunque aún no haya objetivo
    with pytest.raises(ValueError, match="BARRIDO_CONTINUACION_TARGET"):
        Ajustes.desde(EnvConfig(parse("TARGET=luna\n")))
    # Setup: sin objetivo hasta que cierra el rango [0, 900); desde la vela de 900, objetivo = High 120 + 0,25 x 40 = 130
    order = SimpleNamespace(direction="long", price=100.0, stop=90.0, target=101.0, entry_ts=300, close_ts=10_000, target_desde=0,
                            target_hasta=900, target_sd=0.25)
    ts = np.array([0, 300, 600, 900, 1200])
    high, low = np.array([105, 120, 115, 125, 131]), np.array([80, 99, 100, 110, 120])
    done = resolve(order, ts, high, low, high - 1, None, 300)
    assert (done.result, done.exit_price, int(done.exit_ts)) == ("objetivo", 130.0, 1200)    # 120 y 115 superan la referencia (101) pero no cuentan
    order_e = SimpleNamespace(**{**vars(order), "target_base": "entrada"})                  # medido desde la entrada: 100 + 0,25 x 40 = 110
    assert resolve(order_e, ts, high, low, high - 1, None, 300).exit_price == 110.0


def test_barrido_rth_casos_sin_setup():
    from tradingbot.skills.barrido.rth import analizar
    solo_mechas = analizar(_barrido_ctx([(95, 99, 94, 96), (96, 98, 95, 97), (97, 103, 96, 98), (98, 99, 97, 98)]))[0]
    assert solo_mechas == []                                                       # nunca cierra fuera: no hay rotura
    no_vuelve = analizar(_barrido_ctx([(95, 99, 94, 96), (96, 98, 95, 97), (92, 93, 87, 92), (92, 92, 85, 86), (86, 88, 84, 85)]))[0]
    assert no_vuelve == []                                                         # rompe y nunca vuelve a cerrar dentro (caso del 5 de noviembre)
    otro_lado = analizar(_barrido_ctx([(95, 99, 94, 96), (96, 98, 95, 97), (97, 103, 96, 102), (102, 103, 87, 101), (101, 102, 88, 95)]))[0]
    assert [h.status for h in otro_lado] == ["invalidated"]                        # rompe también el Low antes de volver


def test_barrido_rth_ventanas_de_rotura_y_de_entrada():
    from tradingbot.skills.barrido.rth import Ajustes, analizar
    # 09:55 = vela 0; 10:00 = 1; 10:55 = 12; 11:00 = 13; 11:15 = 16; 12:00 = 25
    break_1055 = [(95, 99, 94, 96)] + [IN] * 11 + [OUT] * 4 + [(101, 102, 97, 98)]    # rotura a las 10:55, vuelve a las 11:15
    hits, _ = analizar(_barrido_ctx(break_1055))
    assert [(h.direction, h.x) for h in hits] == [("short", 16)]                      # la vuelta puede llegar después de las 11:00
    break_1100 = [(95, 99, 94, 96)] + [IN] * 12 + [OUT] + [(101, 102, 97, 98)]        # rotura a las 11:00: fuera de la ventana
    assert analizar(_barrido_ctx(break_1100))[0] == []
    assert [h.status for h in analizar(_barrido_ctx(break_1100), Ajustes(end=720))[0]] == ["detected"]   # con la ventana hasta las 12:00 sí vale
    late_back = [(95, 99, 94, 96)] + [IN] * 11 + [OUT] * 14 + [(101, 102, 97, 98)]    # vuelve a las 12:05: tarde
    assert analizar(_barrido_ctx(late_back))[0] == []


def test_barrido_rth_ajustes_configurables_y_validos():
    from tradingbot.envconfig import EnvConfig, parse
    from tradingbot.skills.barrido.rth import Ajustes
    with pytest.raises(ValueError, match="BARRIDO_RTH_END"):
        Ajustes.desde(EnvConfig(parse("START=10:30\nEND=10:00\n")))
    with pytest.raises(ValueError, match="ENTRY_END"):
        Ajustes.desde(EnvConfig(parse("END=11:00\nENTRY_END=10:00\n")))
    assert Ajustes.desde(EnvConfig(parse("ENTRY_END=13:00\n"))).entry_end == 13 * 60
    assert Ajustes.desde(None) == Ajustes() and Ajustes().stop_points == 30.0 and Ajustes().stop_buffer == 5.0
    with pytest.raises(ValueError, match="STOP_POINTS"):
        Ajustes.desde(EnvConfig(parse("STOP_POINTS=0\n")))


def test_barrido_nyam_pinta_su_rth_y_su_ciclo_solo_en_su_perfil(tmp_path):
    from tradingbot.core import Services
    from tradingbot.skills.tbr.skill import TbrSkill
    env = EnvConfig(parse("TBR_ZONES=ASIA, LONDON, NY_AM\nBARRIDO_NYAM_TBR_ZONES=ASIA, LONDON, PRE_NY, NY_AM\n"))

    def zones(strategy):
        cfg = {"app": {"strategy": strategy}}
        from tradingbot.core import EventBus
        skill = TbrSkill(EventBus(), Services(None, None, cfg, env))
        skill._load_settings()
        return [z.key for z in skill.zones]
    assert zones("barrido_nyam") == ["ASIA", "LONDON", "PRE_NY", "NY_AM"]
    assert zones("") == zones("crt") == ["ASIA", "LONDON", "NY_AM"]


def test_ndog_y_nwog_salen_del_cierre_de_las_17_y_de_la_pausa_del_fin_de_semana():
    from tradingbot.skills._comun.gaps import opening_gaps
    H, D = 3600, 86400
    # días 1970-01-05 (lunes) a 01-09 (viernes) y 01-12 (lunes); servidor = NY. Velas de 15 min.
    def day(d, a, b, price):
        return [(d * D + a * H + k * 900, price + k * 0.01) for k in range(int((b - a) * 4))]
    rows = []
    for d, p in ((4, 100.0), (5, 101.0), (6, 102.0), (7, 103.0), (8, 104.0)):         # lunes a viernes 1970: 4 = lunes 05-01... (índices de día)
        rows += day(d, 0, 17, p)                       # hasta las 17:00 NY (la última vela empieza a las 16:45)
        if d != 8:
            rows += day(d, 17, 24, p + 5)              # reabre a las 17:00 con un hueco de +5 sobre la última vela
    rows += day(11, 18, 24, 120.0)                     # domingo sobre las 18:00: hueco semanal
    ts = np.array([r[0] for r in rows])
    close = np.array([r[1] for r in rows])
    open_ = close.copy()
    gaps = opening_gaps(ts, open_, close, int(ts[-1]) + 900, 0)
    assert gaps["NWOG"].kind == "NWOG" and gaps["NWOG"].open == 120.0 and gaps["NWOG"].close_ts == 8 * D + 16 * H + 45 * 60
    assert gaps["NDOG"].kind == "NDOG" and gaps["NDOG"].open_ts == 7 * D + 17 * H and gaps["NDOG"].high > gaps["NDOG"].low
    assert opening_gaps(ts, open_, close, 4 * D, 0) == {"NDOG": None, "NWOG": None}   # sin velas anteriores


def test_barrido_rth_solo_busca_en_indices_usa():
    from dataclasses import replace
    from tradingbot.skills.barrido.rth import analizar
    ctx = _barrido_ctx([(95, 99, 94, 96), (96, 98, 95, 97), (97, 103, 96, 102), (102, 105, 99, 101), (101, 102, 97, 98)])
    assert analizar(replace(ctx, symbol="NAS100.s"))[0] and not analizar(replace(ctx, symbol="EURUSD"))[0]


def test_barrido_rth_objetivo_2_es_lo_que_este_antes_mas_alla_del_objetivo_1():
    from tradingbot.skills.barrido.rth import Zona, analizar
    velas = [(95, 99, 94, 96), (96, 98, 95, 97), (97, 103, 96, 102), (102, 105, 99, 101), (101, 102, 97, 98), (98, 99, 97, 98)]
    day = date(1970, 1, 1)
    asia, london = Zona("ASIA", "Asia", day, 88.0, 70.0, 0), Zona("LONDON", "London", day, 86.0, 60.0, 5 * 3600)
    hits, figs = analizar(_barrido_ctx(velas, previas=(asia, london)))
    assert hits[0].levels["target"] == 90.0 and hits[0].levels["target2"] == 70.0        # Low de Asia (70) más cercano que el de London (60)
    assert "Low de Asia" in hits[0].detail and figs[0].levels["objetivo2"] == 70.0
    only_london = analizar(_barrido_ctx(velas, previas=(Zona("ASIA", "Asia", day, 99.0, 95.0, 0), london)))[0]   # el de Asia (95) está antes que el RTH: no vale
    assert only_london[0].levels["target2"] == 60.0
    assert "target2" not in analizar(_barrido_ctx(velas))[0][0].levels                   # sin Asia ni London ni huecos: sin objetivo 2
    assert figs[0].levels["entrada_ts"] == float(9 * 3600 + 55 * 60 + 300 * 4)           # la vela de entrada, para marcarla en el gráfico


def test_las_lineas_de_ndog_nwog_llevan_los_bordes_y_el_50_por_ciento():
    from tradingbot.skills.levels.daylevels import Line
    from tradingbot.skills._comun.gaps import gap_lines
    H, D = 3600, 86400
    ts = np.array([7 * D + 16 * H + 45 * 60, 7 * D + 17 * H, 7 * D + 17 * H + 900])
    open_, close = np.array([100.0, 104.0, 104.5]), np.array([102.0, 104.5, 105.0])
    lines = gap_lines(ts, open_, close, 0, Line)
    assert sorted((l.kind, l.price) for l in lines) == [("ndog", 104.0), ("ndog50", 103.0), ("ndoglo", 102.0)]


def test_los_botones_de_huecos_existen_en_todos_los_perfiles(tmp_path, monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    for strategy in ("", "crt", "tbr_vwap"):
        plain = make_window(tmp_path, monkeypatch, {"strategy": strategy} if strategy else None)
        assert {"ndog", "nwog"} <= set(plain.level_btns)
    own = make_window(tmp_path, monkeypatch, {"strategy": "barrido_nyam"})
    assert {"ndog", "nwog"} <= set(own.level_btns)


def test_barrido_nyam_oculta_fibo_y_muestra_tbr_y_entradas(tmp_path, monkeypatch):
    from tradingbot.core import EventBus, Services, SkillManager
    import tradingbot.skills  # noqa: F401
    from PySide6.QtWidgets import QApplication
    from tradingbot import settings
    from tradingbot.ui.main_window import MainWindow
    QApplication.instance() or QApplication([])
    monkeypatch.setattr(settings, "SETTINGS_FILE", tmp_path / "s.json")
    cfg = {"app": {"symbol": "NAS100", "timeframe": "5m", "watchlist": ["NAS100"], "strategy": "barrido_nyam"}}
    bus = EventBus()
    win = MainWindow(bus, SkillManager(bus, Services(None, None, cfg, EnvConfig()), [{"type": "tbr"}, {"type": "pattern"}]), cfg, "t")
    assert win.fibo_btn.isHidden() and not win.fibo_btn.isChecked()
    assert win.tbr_btn.isChecked() and win.pos_btn.isChecked()


def test_barrido_nyam_asia_y_london_solo_con_maximos_y_minimos():
    from tradingbot.skills.tbr.zones import zones_from_settings
    env = EnvConfig(parse("TBR_ZONES=ASIA, LONDON, NY_AM\nBARRIDO_NYAM_TBR_ZONES=ASIA, LONDON, PRE_NY, NY_AM\n"
                          "BARRIDO_NYAM_TBR_ASIA_BOX=false\nBARRIDO_NYAM_TBR_ASIA_MID=false\nBARRIDO_NYAM_TBR_LONDON_BOX=false\n"))
    own = env.section("BARRIDO_NYAM_TBR")
    zones = {z.key: z for z in zones_from_settings(env.section("TBR"), own.get_list("ZONES"), own)}
    assert (zones["ASIA"].box, zones["ASIA"].mid) == (False, False) and (zones["LONDON"].box, zones["LONDON"].mid) == (False, True)
    assert zones["PRE_NY"].box and zones["NY_AM"].box                                   # el RTH y NY Open, pintados
    assert all(z.box and z.mid for z in zones_from_settings(env.section("TBR")))        # el resto de perfiles no cambia


def test_la_skill_barrido_es_independiente_de_pattern_y_ocupa_el_hexagono_grande_4_con_los_cuatro_setups():
    import ast
    from pathlib import Path
    from tradingbot.core import EventBus, Services, SkillManager
    from tradingbot.envconfig import load
    import tradingbot.skills  # noqa: F401
    root = Path(__file__).resolve().parent.parent
    env = load(root / "tradingbot.env")
    manager = SkillManager(EventBus(), Services(None, None, {"app": {"strategy": "barrido_nyam"}}, env), [{"type": "tbr"}, {"type": "barrido", "slot": 4}])
    skill = manager.skills["barrido"]
    skill.on_start()
    assert skill.slot == 4 and skill.error == ""
    assert list(skill.setups) == ["rth", "asia_continuacion", "londres", "continuacion", "preny"]      # BARRIDO_SETUPS de tradingbot.env: el PDH/PDL de Asia está desactivado
    r, asia = skill.setups["rth"][1], skill.setups["asia_continuacion"][1]
    assert (r.tf, r.start, r.end, r.entry_end, r.stop_points, r.stop_buffer, r.be) == ("5m", 600, 660, 720, 40.0, 0.0, True)   # BARRIDO_RTH_* de tradingbot.env
    assert (asia.start, asia.end, asia.stop_points, asia.rr) == (0, 30, 30.0, 3.0)                              # BARRIDO_ASIA_CONTINUACION_*
    from tradingbot.skills.barrido import pdh as _pdh
    pdh = _pdh.Ajustes.desde(env.section("BARRIDO_PDH"))                                                        # sigue configurado aunque esté desactivado
    assert (pdh.start, pdh.end, pdh.stop_points, pdh.stop_buffer) == (1200, 1260, 30.0, 5.0)                    # BARRIDO_PDH_*
    preny = skill.setups["preny"][1]
    assert (preny.start, preny.end, preny.stop_points, preny.rr) == (300, 540, 30.0, 2.0)                       # BARRIDO_PRENY_*
    for path in (root / "tradingbot" / "skills" / "barrido").glob("*.py"):           # ni hereda ni importa código de la skill Pattern
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            module = getattr(node, "module", None) or ""
            assert not (isinstance(node, ast.ImportFrom) and (module.startswith("pattern") or ".pattern" in module)), (path.name, module)


def test_la_skill_barrido_publica_el_setup_del_rth_del_3_de_noviembre_al_cerrar_la_vela_de_entrada(tmp_path):
    """Integración: con el RTH cerrado y las velas, la skill publica pattern.detected sin esperar a que NY Open termine."""
    import pandas as pd
    from tradingbot.core import EventBus, Services, SkillManager
    from tradingbot.skills.tbr.zones import Session, Zone
    import tradingbot.skills  # noqa: F401
    bus, found, updated = EventBus(), [], []
    bus.subscribe("t", "pattern.detected", found.append)
    bus.subscribe("t", "pattern.updated", updated.append)
    manager = SkillManager(bus, Services(None, None, {"app": {"strategy": "barrido_nyam"}}, EnvConfig(parse(""))), [{"type": "barrido"}])
    manager.start()
    day = date(2026, 11, 3)
    ny0 = (day.toordinal() - date(1970, 1, 1).toordinal()) * 86400 + 9 * 3600           # 09:00 NY (el servidor va 7 h por delante)
    rows = [(95, 99, 94, 96)] * 12 + [(95, 98, 93, 95)] * 2 + [(97, 103, 96, 102), (102, 105, 99, 101), (101, 102, 97, 98), (98, 99, 97, 98), (98, 99, 97, 98)]
    df = pd.DataFrame({"ts": [ny0 + 7 * 3600 + 300 * i for i in range(len(rows))], "open": [r[0] for r in rows], "high": [r[1] for r in rows],
                       "low": [r[2] for r in rows], "close": [r[3] for r in rows]})
    rth = Session(Zone("PRE_NY", "RTH", 9 * 60, 10 * 60, "#9E9E9E"), day, -0.5, 11.5, True, 100.0, 90.0)
    bus.publish("tbr.updated", {"symbol": "NAS100.s", "timeframe": "5m", "sessions": [rth], "available": True}, source="tbr")
    bus.publish("candles.loaded", {"symbol": "NAS100.s", "timeframe": "5m", "df": df}, source="feed")
    deadline = time.time() + 3
    while not found and time.time() < deadline:
        time.sleep(0.02)
    time.sleep(0.1)
    manager.stop()
    rth_found = [e for e in found if e.payload["hit"].key == "barrido_rth"]          # la continuación también salta con estas velas (largo en 102): aquí solo el RTH
    hit = rth_found[0].payload["hit"]
    assert (hit.direction, hit.price, hit.levels["stop"], hit.levels["target"]) == ("short", 98.0, 128.0, 90.0)
    assert rth_found[0].payload["tbr"].zone == "RTH" and rth_found[0].payload["tbr"].day == day
    assert updated[-1].payload["figures"][0].levels["entrada_ts"] == float(df["ts"][16])  # la vela cuyo cierre es la entrada


def test_el_grafico_marca_con_un_punto_la_vela_de_entrada_y_el_tp2(tmp_path, monkeypatch):
    import pyqtgraph as pg
    win = make_window(tmp_path, monkeypatch)
    pos = {"x0": 5, "x1": 20, "entry": 98.0, "stop": 105.0, "target": 90.0, "target2": 80.0, "entry_x": 4, "direction": "short",
           "state": "abierta", "label": "RTH ▼ barrido", "decision": "GO", "reason": "", "session": ("NY Open", "2026-11-03")}
    win.chart.show_positions(True)
    win.chart.set_positions([pos])
    dots = [i for i in win.chart._pos_items if isinstance(i, pg.ScatterPlotItem)]
    assert len(dots) == 1 and list(dots[0].data["x"]) == [4.0] and list(dots[0].data["y"]) == [98.0]   # el punto, en la vela de entrada
    win.chart.set_positions([{**pos, "entry_x": None, "target2": None}])
    assert not [i for i in win.chart._pos_items if isinstance(i, pg.ScatterPlotItem)]                  # sin vela de entrada, sin punto


def test_barrido_nyam_sin_breakeven_solo_tp1_o_sl_y_configurable():
    """BARRIDO_NYAM_SETUP_BE_TRIGGER_PCT=0 apaga el breakeven de Setup solo en este perfil; los demás siguen con SETUP_BE_TRIGGER_PCT."""
    from tradingbot.core import EventBus, Services, SkillManager
    import tradingbot.skills  # noqa: F401
    env = EnvConfig(parse("SETUP_BE_TRIGGER_PCT=1\nSETUP_RISK_PCT=1\nBARRIDO_NYAM_SETUP_BE_TRIGGER_PCT=0\n"))

    def be_r(strategy, text=None):
        e = env if text is None else EnvConfig(parse(text))
        skill = SkillManager(EventBus(), Services(None, None, {"app": {"strategy": strategy}}, e), [{"type": "setup"}]).skills["setup"]
        skill.on_start()
        return skill.be_r
    assert be_r("barrido_nyam") is None and be_r("") == 1.0 and be_r("crt") == 1.0
    assert be_r("barrido_nyam", "SETUP_BE_TRIGGER_PCT=1\nSETUP_RISK_PCT=1\nBARRIDO_NYAM_SETUP_BE_TRIGGER_PCT=0.5\n") == 0.5


def test_barrido_rth_breakeven_al_tomar_el_low_de_ny_open_y_configurable():
    from tradingbot.skills.barrido.rth import Ajustes, analizar
    from tradingbot.skills.cortex.order import Order
    from tradingbot.skills.setup.positions import resolve
    velas = [(95, 99, 94, 96), (96, 98, 95, 97), (97, 103, 96, 102), (102, 105, 99, 101), (101, 102, 97, 98)]
    ctx = _barrido_ctx(velas + [(98, 99, 94, 95), (95, 100, 94.5, 99), (99, 129, 98, 128)])    # toca 95 (breakeven), vuelve a 98 y sube al stop
    hit = analizar(ctx, Ajustes(be_min_r=0))[0][0]
    assert hit.levels["be"] == 95.0                                                   # sin mínimo: el Low del NY Open (95), a 0,1 R de la entrada (98, riesgo 30)
    assert analizar(ctx)[0][0].levels["be"] == 68.0                                   # con el mínimo de 1 R (BARRIDO_RTH_BE_MIN_R=1) se arma a +1 R: 98 - 30
    with pytest.raises(ValueError, match="BARRIDO_RTH_BE_MIN_R"):
        Ajustes.desde(EnvConfig(parse("BE_MIN_R=-1\n")))
    assert "be" not in analizar(ctx, Ajustes(be=False))[0][0].levels                  # BARRIDO_RTH_BE=false: sin este breakeven
    order = Order("NAS100", "5m", "short", "p", "barrido_rth", "RTH", date(1970, 1, 1), 100, 90, 95, 98.0, 128.0, 90.0, "No Bias", 0.0, "r",
                  entry_ts=int(ctx.ts[5]), close_ts=int(ctx.ts[-1]) + 3600, be_price=95.0)
    closed = resolve(order, ctx.ts, ctx.high, ctx.low, ctx.close)
    assert closed.result == "breakeven" and closed.r == 0 and closed.be_ts == int(ctx.ts[6])   # al tocar el Low pasó a la entrada y volvió a ella
    # el extremo de la propia vela de entrada es anterior a la entrada: no arma el breakeven (la vela 5 toca 95 pero es la de entrada)
    solo_entrada = resolve(order, ctx.ts[:6], ctx.high[:6], ctx.low[:6], ctx.close[:6])
    assert solo_entrada is None
    sin_be = resolve(replace_order(order), ctx.ts, ctx.high, ctx.low, ctx.close)
    assert sin_be.result == "stop" and sin_be.r < 0                                   # sin breakeven por precio, la misma vela acaba en stop


def replace_order(order):
    from dataclasses import replace
    return replace(order, be_price=None)


# -- perfil Barrido_ASIA: barrido del rango de Asia ----------------------------------------------------------------
def _asia_ctx(candles, asia=(100.0, 90.0), symbol="NAS100"):
    """Velas de M5 desde las 23:55 (hora NY = servidor): (open, high, low, close). Asia 20:00-00:00 del día 1970-01-01 (cierra a medianoche)."""
    from tradingbot.skills._comun.contratos import ActiveTbr
    from tradingbot.skills.barrido.asia import Contexto, Zona
    day, base = date(1970, 1, 1), 24 * 3600 - 300
    ts = np.array([base + 300 * i for i in range(len(candles))])
    o, h, l, c = (np.array(x, dtype=float) for x in zip(*candles))
    zona = Zona("Asia", day, asia[0], asia[1], 24 * 3600)
    return Contexto(symbol, 5, ts, o, h, l, c, 0, ActiveTbr("ASIA", "Asia", day, asia[0], asia[1], 0, 0), zona, len(ts) - 1)


def test_barrido_asia_rotura_con_cierre_fuera_entrada_al_volver_dentro_y_objetivo_en_el_otro_lado():
    from tradingbot.skills.barrido.asia import analizar
    # 23:55 y 00:00 dentro; 00:05 y 00:10 cierran fuera (rotura y swing en 105); 00:15 cierra dentro en 98: stop fijo 30 puntos (128) y objetivo en el Low de Asia
    hits, figs = analizar(_asia_ctx([(95, 99, 94, 96), (96, 98, 95, 97), (97, 103, 96, 102), (102, 105, 99, 101), (101, 102, 97, 98), (98, 99, 97, 98)]))
    assert [(h.direction, h.status, h.x) for h in hits] == [("short", "detected", 4)]
    assert hits[0].price == 98 and hits[0].levels == {"stop": 128.0, "target": 90.0}      # sin breakeven ni segundo objetivo
    assert figs[0].levels["entrada_ts"] == float(24 * 3600 - 300 + 300 * 4) and figs[0].zone == "Asia"
    # rompe por debajo: largo, objetivo en el High de Asia; con el swing a más de 30 puntos, el stop es el swing + 5
    hits, _ = analizar(_asia_ctx([(95, 99, 94, 96), (96, 98, 95, 97), (92, 93, 87, 88), (88, 91, 40, 91)]))
    assert [(h.direction, h.x) for h in hits] == [("long", 3)] and hits[0].levels == {"stop": 35.0, "target": 100.0}


def test_barrido_asia_casos_sin_setup_y_ventanas():
    from tradingbot.skills.barrido.asia import Ajustes, analizar
    IN, OUT = (95, 98, 93, 95), (102, 104, 100, 103)
    assert analizar(_asia_ctx([(95, 99, 94, 96), (96, 98, 95, 97), (97, 103, 96, 98), (98, 99, 97, 98)]))[0] == []      # una mecha no es rotura
    assert analizar(_asia_ctx([(95, 99, 94, 96), (96, 98, 95, 97), (92, 93, 87, 92), (92, 92, 85, 86), (86, 88, 84, 85)]))[0] == []   # nunca vuelve
    otro = analizar(_asia_ctx([(95, 99, 94, 96), (96, 98, 95, 97), (97, 103, 96, 102), (102, 103, 87, 101), (101, 102, 88, 95)]))[0]
    assert [h.status for h in otro] == ["invalidated"]                                  # rompe también el otro lado
    # 23:55 = vela 0; 00:00 = 1; 00:30 = 7; 00:55 = 12; 01:00 = 13
    back_0055 = [(95, 99, 94, 96)] + [IN] * 6 + [OUT] * 5 + [(101, 102, 97, 98)]         # rotura a las 00:30, la vela de 00:55 cierra dentro (a la 01:00): vale
    assert [(h.direction, h.x) for h in analizar(_asia_ctx(back_0055))[0]] == [("short", 12)]
    back_0100 = [(95, 99, 94, 96)] + [IN] * 6 + [OUT] * 6 + [(101, 102, 97, 98)]         # la vela que vuelve a cerrar dentro es la de 01:00: cierra a la 01:05, tarde
    assert analizar(_asia_ctx(back_0100))[0] == []
    break_0100 = [(95, 99, 94, 96)] + [IN] * 12 + [OUT] + [(101, 102, 97, 98)]           # rotura a la 01:00: fuera de la ventana
    assert analizar(_asia_ctx(break_0100))[0] == []
    assert [h.status for h in analizar(_asia_ctx(break_0100), Ajustes(end=120, entry_end=180))[0]] == ["detected"]
    assert analizar(_asia_ctx([(95, 99, 94, 96), (96, 98, 95, 97), (97, 103, 96, 102), (102, 105, 99, 101), (101, 102, 97, 98)], symbol="EURUSD"))[0] == []   # solo índices USA


def test_barrido_asia_ajustes_validos():
    from tradingbot.skills.barrido.asia import Ajustes
    with pytest.raises(ValueError, match="BARRIDO_ASIA_END"):
        Ajustes.desde(EnvConfig(parse("START=01:30\nEND=01:00\n")))
    with pytest.raises(ValueError, match="STOP_POINTS"):
        Ajustes.desde(EnvConfig(parse("STOP_POINTS=0\n")))
    a = Ajustes.desde(None)
    assert (a.start, a.end, a.entry_end, a.stop_points, a.stop_buffer) == (0, 60, 60, 30.0, 5.0)


# -- setup PDH/PDL en Asia (skill barrido) ------------------------------------------------------------------------
def _pdh_ctx(window, pre=None, pdh=100.0, pdl=90.0, asia=(104.0, 80.0), symbol="NAS100"):
    """Velas de M5 desde las 18:00 (hora NY = servidor) del 1970-01-01: 24 velas tranquilas hasta las 20:00 (o `pre`) y luego `window` desde las 20:00."""
    from tradingbot.skills._comun.contratos import ActiveTbr
    from tradingbot.skills.barrido.pdh import Contexto, Zona
    day, base = date(1970, 1, 1), 18 * 3600
    candles = list(pre or [(95, 97, 94, 96)] * 24) + list(window)
    ts = np.array([base + 300 * i for i in range(len(candles))])
    o, h, l, c = (np.array(x, dtype=float) for x in zip(*candles))
    return Contexto(symbol, 5, ts, o, h, l, c, 0, ActiveTbr("ASIA", "Asia", day, asia[0], asia[1], 0, 0), Zona("Asia", day, asia[0], asia[1], 24 * 3600),
                    pdh, pdl, 0, len(ts) - 1, 18 * 60)


def test_barrido_pdh_entrada_en_el_primer_cierre_de_vuelta_y_objetivo_en_el_otro_lado_de_asia():
    from tradingbot.skills.barrido.pdh import analizar
    # 20:00 barre el PDH (100) y cierra encima; 20:05 cierra de vuelta en 99: corto, swing 104, stop fijo 129 y objetivo en el Low de Asia
    hits, figs = analizar(_pdh_ctx([(96, 103, 95, 102), (102, 104, 98, 99)]))
    assert [(h.direction, h.status, h.x) for h in hits] == [("short", "detected", 25)]
    assert hits[0].price == 99 and hits[0].levels == {"stop": 129.0, "target": 95.0}      # objetivo: el Low de Asia ya formado en la entrada (95)
    assert figs == [] or figs[0].levels["entrada_ts"] == float(18 * 3600 + 300 * 25)        # sin velas posteriores no hay dibujo de posición
    # la propia vela del barrido cierra por debajo del nivel (mecha): es la entrada
    hits, _ = analizar(_pdh_ctx([(96, 103, 95, 98), (98, 99, 96, 97)]))
    assert [(h.direction, h.x, h.price) for h in hits] == [("short", 24, 98.0)]
    # PDL: barrido por debajo (mínimo 85) y cierre de vuelta en 91: largo, stop fijo 61 y objetivo en el High de Asia
    hits, _ = analizar(_pdh_ctx([(92, 93, 85, 87), (87, 91, 86, 91)]))
    assert [(h.direction, h.x) for h in hits] == [("long", 25)] and hits[0].levels == {"stop": 61.0, "target": 93.0}
    # el cierre de entrada ya está en el extremo opuesto del rango formado: sin objetivo, salida por tiempo (el Low final de Asia solo es la referencia)
    hits, _ = analizar(_pdh_ctx([(96, 103, 95, 95)]))
    assert hits[0].levels == {"stop": 125.0, "target": 80.0, "solo_tiempo": 1.0}
    # swing a más de 30 puntos de la entrada: el stop es el swing + 5
    hits, _ = analizar(_pdh_ctx([(96, 150, 95, 102), (102, 104, 98, 99)], asia=(150.0, 80.0)))
    assert hits[0].levels["stop"] == 155.0


def test_barrido_pdh_casos_sin_setup():
    from tradingbot.skills.barrido.pdh import Ajustes, analizar
    quiet = (95, 97, 94, 96)
    pre_tocado = [quiet] * 10 + [(96, 101, 95, 97)] + [quiet] * 13                       # el precio tocó el PDH a las 18:50: ya no está fresco
    assert analizar(_pdh_ctx([(96, 103, 95, 102), (102, 104, 98, 99)], pre=pre_tocado))[0] == []
    assert analizar(_pdh_ctx([quiet, (96, 99, 95, 98)]))[0] == []                         # no llega a barrer el nivel
    assert analizar(_pdh_ctx([(96, 103, 95, 102), (102, 105, 99, 103), (103, 104, 100, 102)]))[0] == []   # no vuelve a cerrar por debajo
    # 20:00 = vela 24; 20:55 = 35 (la última que puede ser la de entrada); 21:00 = 36
    tarde = [quiet] * 11 + [(96, 103, 95, 102), (102, 104, 98, 99)]                       # barre a las 20:55 y cierra de vuelta a las 21:00 (vela 36): tarde
    assert analizar(_pdh_ctx(tarde))[0] == []
    en_hora = [quiet] * 10 + [(96, 103, 95, 102), (102, 104, 98, 99)]                     # la vela de 20:55 cierra de vuelta (a las 21:00): vale
    assert [h.x for h in analizar(_pdh_ctx(en_hora))[0]] == [35]
    assert analizar(_pdh_ctx([(96, 103, 95, 102), (102, 104, 98, 99)], symbol="EURUSD"))[0] == []   # solo índices USA
    assert analizar(_pdh_ctx([(96, 103, 95, 102), (102, 104, 98, 99)], pdh=None))[0] == []         # sin día anterior
    assert [h.x for h in analizar(_pdh_ctx(tarde), Ajustes(end=22 * 60))[0]] == [36]


def test_barrido_pdh_ajustes_validos():
    from tradingbot.skills.barrido.pdh import Ajustes
    with pytest.raises(ValueError, match="BARRIDO_PDH_END"):
        Ajustes.desde(EnvConfig(parse("START=21:30\nEND=21:00\n")))
    with pytest.raises(ValueError, match="STOP_POINTS"):
        Ajustes.desde(EnvConfig(parse("STOP_POINTS=0\n")))
    a = Ajustes.desde(None)
    assert (a.start, a.end, a.stop_points, a.stop_buffer) == (20 * 60, 21 * 60, 30.0, 5.0)


def test_barrido_pdh_el_dia_anterior_va_de_las_18_a_las_18():
    from datetime import datetime, timezone
    from tradingbot.skills.barrido.pdh import contextos
    from tradingbot.skills.tbr.zones import Session, Zone
    t0 = int(datetime(2026, 11, 1, 18, tzinfo=timezone.utc).timestamp())              # NY = servidor (ahead 0): domingo 18:00, abre el día de trading del lunes
    n = 26 * 12 + 6                                                                   # hasta el lunes 20:30
    ts = np.array([t0 + 300 * i for i in range(n)])
    h, l = np.full(n, 97.0), np.full(n, 94.0)
    h[10], l[20] = 120.0, 70.0                                                         # extremos del día anterior (domingo 18:00 - lunes 18:00)
    h[12 * 24 + 2], l[12 * 24 + 4] = 130.0, 60.0                                       # lunes 18:10 y 18:20: ya son del día siguiente
    o = c = np.full(n, 95.0)
    asia = Session(Zone("ASIA", "Asia", 20 * 60, 0, "#FFD60A"), date(2026, 11, 2), -0.5, 47.5, True, 100.0, 90.0)
    ctx = contextos("NAS100.s", 5, ts, o, h, l, c, [asia], 0, 18 * 60)[0]
    assert (ctx.pdh, ctx.pdl) == (120.0, 70.0) and int(ts[ctx.dia_ini]) == t0 + 24 * 3600
    assert contextos("NAS100.s", 5, ts, o, h, l, c, [asia], 0, 17 * 60)[0].pdh == 120.0   # con día de 17:00, el 18:10 sigue siendo del mismo día pero el 130 se ve
    assert not contextos("NAS100.s", 5, ts, o, h, l, c, [], 0, 18 * 60)


def _londres_ctx(window, pdh=100.0, pdl=90.0, london=(104.0, 80.0), symbol="NAS100"):
    """Velas de M5 desde las 18:00 del 1970-01-01 (NY = servidor); Londres es la del 1970-01-02 (02:00 = vela 96, cierra a las 05:00)."""
    from tradingbot.skills._comun.contratos import ActiveTbr
    from tradingbot.skills.barrido.pdh import Contexto, Zona
    day, base = date(1970, 1, 2), 18 * 3600
    candles = [(95, 97, 94, 96)] * 96 + list(window)
    ts = np.array([base + 300 * i for i in range(len(candles))])
    o, h, l, c = (np.array(x, dtype=float) for x in zip(*candles))
    return Contexto(symbol, 5, ts, o, h, l, c, 0, ActiveTbr("LONDON", "London", day, london[0], london[1], 0, 0), Zona("London", day, london[0], london[1], 86400 + 5 * 3600),
                    pdh, pdl, 0, len(ts) - 1, 18 * 60, True)


def test_barrido_pdh_de_londres_mismas_reglas_con_objetivo_en_londres_y_salida_al_cierre():
    from tradingbot.skills.barrido.londres import Ajustes, KEY, analizar
    hits, _ = analizar(_londres_ctx([(96, 103, 95, 102), (102, 104, 98, 99)]))
    assert [(h.key, h.direction, h.x, h.price) for h in hits] == [(KEY, "short", 97, 99.0)]       # 02:00 barre, 02:05 cierra de vuelta
    assert hits[0].levels == {"stop": 129.0, "target": 95.0, "cierre": float(86400 + 5 * 3600)}    # objetivo en el Low ya formado; si no llega, salida por tiempo a las 05:00
    assert analizar(_londres_ctx([(96, 103, 95, 102), (102, 105, 99, 103)]))[0] == []              # no vuelve a cerrar por debajo
    tarde = [(95, 97, 94, 96)] * 11 + [(96, 103, 95, 102), (102, 104, 98, 99)]                     # cierra de vuelta a las 03:00 (vela 108): tarde
    assert analizar(_londres_ctx(tarde))[0] == []
    a = Ajustes.desde(None)
    assert (a.start, a.end) == (2 * 60, 3 * 60)
    with pytest.raises(ValueError, match="BARRIDO_LONDRES_END"):
        Ajustes.desde(EnvConfig(parse("START=03:30\nEND=03:00\n")))


def test_barrido_pdh_pre_ny_entra_al_cierre_de_vuelta_con_objetivo_fijo_2r():
    from tradingbot.skills.barrido.preny import Ajustes, KEY, analizar
    relleno = [(95, 97, 94, 96)] * 36                                                                 # de las 02:00 a las 05:00 sin tocar el PDH (100)
    hits, figs = analizar(_londres_ctx(relleno + [(96, 103, 95, 102), (102, 104, 98, 99), (99, 100, 97, 98)]))
    assert [(h.key, h.direction, h.x, h.price) for h in hits] == [(KEY, "short", 133, 99.0)]           # 05:00 barre, 05:05 cierra de vuelta
    assert hits[0].levels == {"stop": 129.0, "target": 39.0}                                           # stop fijo 30, objetivo 2R = 60 puntos
    assert len(figs) == 1
    assert analizar(_londres_ctx([(96, 101, 95, 96)] + [(95, 97, 94, 96)] * 35 + [(96, 103, 95, 102), (102, 104, 98, 99)]))[0] == []
    tarde = [(95, 97, 94, 96)] * 36 + [(95, 97, 94, 96)] * 47 + [(96, 103, 95, 102), (102, 104, 98, 99)]       # barre a las 08:55 y cierra de vuelta a las 09:00: fuera de la ventana
    # (la comprobación de frescura está en la línea anterior: un High de 101 a las 02:00 ya tocó el nivel)
    assert analizar(_londres_ctx(tarde))[0] == []
    a = Ajustes.desde(None)
    assert (a.start, a.end, a.rr) == (5 * 60, 9 * 60, 2.0)
    with pytest.raises(ValueError, match="BARRIDO_PRENY_RR"):
        Ajustes.desde(EnvConfig(parse("RR=0\n")))


def test_la_skill_barrido_publica_tambien_la_continuacion_de_asia():
    import pandas as pd
    from tradingbot.core import EventBus, Services, SkillManager
    from tradingbot.skills.tbr.zones import Session, Zone
    import tradingbot.skills  # noqa: F401
    bus, found = EventBus(), []
    bus.subscribe("t", "pattern.detected", found.append)
    manager = SkillManager(bus, Services(None, None, {"app": {"strategy": "barrido_nyam"}}, EnvConfig(parse(""))), [{"type": "barrido", "slot": 4}])
    manager.start()
    day = date(2026, 11, 3)                                                              # Asia del 3/11 20:00 a 4/11 00:00 NY
    nyx = (day.toordinal() - date(1970, 1, 1).toordinal()) * 86400 + 20 * 3600           # 20:00 NY (el servidor va 7 h por delante)
    rows = [(95, 99, 94, 96)] * 48 + [(95, 98, 93, 95)] * 2 + [(97, 103, 96, 102), (102, 105, 99, 101), (101, 102, 97, 98), (98, 99, 97, 98), (98, 99, 97, 98)]
    df = pd.DataFrame({"ts": [nyx + 7 * 3600 + 300 * i for i in range(len(rows))], "open": [r[0] for r in rows], "high": [r[1] for r in rows],
                       "low": [r[2] for r in rows], "close": [r[3] for r in rows]})
    asia = Session(Zone("ASIA", "Asia", 20 * 60, 0, "#FFD60A"), day, -0.5, 47.5, True, 100.0, 90.0)
    bus.publish("tbr.updated", {"symbol": "NAS100.s", "timeframe": "5m", "sessions": [asia], "available": True}, source="tbr")
    bus.publish("candles.loaded", {"symbol": "NAS100.s", "timeframe": "5m", "df": df}, source="feed")
    deadline = time.time() + 3
    while not found and time.time() < deadline:
        time.sleep(0.02)
    time.sleep(0.1)
    manager.stop()
    asia_found = [e for e in found if e.payload["hit"].key == "barrido_asia_continuacion"]
    hit = asia_found[0].payload["hit"]                                                   # 00:10 cierra sobre el High (100): largo a favor, stop 30 y 3R
    assert (hit.direction, hit.price, hit.levels["stop"], hit.levels["target"]) == ("long", 102.0, 72.0, 192.0)
    assert asia_found[0].payload["tbr"].zone == "Asia" and asia_found[0].payload["tbr"].day == day


def test_la_skill_barrido_elige_sus_setups_con_barrido_setups():
    from tradingbot.core import EventBus, Services, SkillManager
    import tradingbot.skills  # noqa: F401

    def skill(text):
        s = SkillManager(EventBus(), Services(None, None, {"app": {"strategy": "barrido_nyam"}}, EnvConfig(parse(text))), [{"type": "barrido"}]).skills["barrido"]
        s.on_start()
        return s
    assert list(skill("").setups) == ["rth", "asia_continuacion", "pdh", "londres", "continuacion", "preny"]   # sin BARRIDO_SETUPS, todos los módulos
    assert "pdh" in skill("BARRIDO_SETUPS=rth, pdh\n").setups                                          # el PDH/PDL de Asia se reactiva añadiéndolo
    assert list(skill("BARRIDO_SETUPS=asia_continuacion\n").setups) == ["asia_continuacion"]
    assert skill("BARRIDO_ASIA_CONTINUACION_STOP_POINTS=40\n").setups["asia_continuacion"][1].stop_points == 40.0   # cada setup, su bloque de ajustes
    with pytest.raises(ValueError, match="BARRIDO_SETUPS"):
        skill("BARRIDO_SETUPS=rth, luna\n")


def test_barrido_stop_fijo_por_mercado():
    """El stop fijo es el general (Nasdaq) salvo que el bloque defina STOP_POINTS_<MERCADO> / STOP_BUFFER_<MERCADO> (casa con el comienzo del símbolo)."""
    from tradingbot.envconfig import EnvConfig
    from tradingbot.skills.barrido import asia_continuacion, pdh, rth
    env = EnvConfig({"BARRIDO_RTH_STOP_POINTS": "30", "BARRIDO_RTH_STOP_BUFFER": "5", "BARRIDO_RTH_STOP_POINTS_DJ30": "75",
                     "BARRIDO_RTH_STOP_BUFFER_DJ30": "10", "BARRIDO_RTH_STOP_POINTS_SP500": "12"})
    a = rth.Ajustes.desde(env.section("BARRIDO_RTH"))
    assert a.stop_de("NAS100.s") == (30.0, 5.0) and a.stop_de("DJ30.s") == (75.0, 10.0)
    assert a.stop_de("SP500.s") == (12.0, 5.0)                                          # sin buffer propio, el general
    assert asia_continuacion.Ajustes.desde(None).stop_de("DJ30.s") == (30.0, 0.0) and pdh.Ajustes.desde(None).stop_de("SP500.s") == (30.0, 5.0)
    bad = EnvConfig({"BARRIDO_PDH_STOP_POINTS_DJ30": "0"})
    try:
        pdh.Ajustes.desde(bad.section("BARRIDO_PDH"))
    except ValueError as e:
        assert "STOP_POINTS_DJ30" in str(e)
    else:
        raise AssertionError("debe rechazar puntos <= 0")


# -- perfil Ventana9_55: la vela de las 10:00 barre la de las 09:55 --------------------------------------------------
def test_ventana_955_la_vela_de_las_10_barre_la_de_las_955_y_se_entra_en_contra_con_stop_en_su_punta_y_3r():
    from tradingbot.skills.barrido.ventana import Ajustes, KEY, analizar
    v1 = (95, 98, 93, 97)                                                 # 09:55, de cualquier color
    hits, figs = analizar(_barrido_ctx([v1, (97, 100, 94, 95), (95, 96, 90, 91)]))      # 10:00 supera su High (98) y cierra negra: corto
    assert [(h.key, h.direction, h.x, h.price, h.levels) for h in hits] == [(KEY, "short", 1, 95.0, {"stop": 100.0, "target": 80.0})]
    assert hits[0].ts == 10 * 3600 + 5 * 60 and len(figs) == 1          # la señal llega al cierre de la vela de las 10:00
    hits, _ = analizar(_barrido_ctx([(97, 98, 93, 94), (94, 96, 91, 95.5)]))             # baja de su Low (93) y cierra blanca: largo
    assert [(h.direction, h.levels) for h in hits] == [("long", {"stop": 91.0, "target": 109.0})]
    hits, _ = analizar(_barrido_ctx([v1, (97, 99, 92, 94)]))                              # toca los dos lados: decide su color (negra)
    assert [(h.direction, h.levels["stop"]) for h in hits] == [("short", 99.0)]
    hits, _ = analizar(_barrido_ctx([v1, (96, 100, 95, 97.5)]))          # blanca, pero cierra de vuelta bajo el High (98): corto
    assert [(h.direction, h.price, h.levels["stop"]) for h in hits] == [("short", 97.5, 100.0)]
    assert analizar(_barrido_ctx([v1, (96, 100, 95, 99)]))[0] == []      # supera el High y cierra por encima: no hay setup
    hits, _ = analizar(_barrido_ctx([(97, 98, 93, 94), (94, 96, 91, 93.5)]))             # negra, pero cierra de vuelta sobre el Low (93): largo
    assert [(h.direction, h.levels["stop"]) for h in hits] == [("long", 91.0)]
    assert analizar(_barrido_ctx([(97, 98, 93, 94), (94, 96, 91, 92)]))[0] == []         # baja del Low y cierra por debajo: no hay setup
    assert analizar(_barrido_ctx([v1, (97, 97.5, 94, 95)]))[0] == []     # negra sin barrer el High
    assert analizar(_barrido_ctx([v1, (97, 100, 94, 95)], symbol="SP500"))[0] == []      # solo Nasdaq
    assert analizar(_barrido_ctx([v1]))[0] == []                         # la vela de las 10:00 aún no ha cerrado
    a = Ajustes.desde(EnvConfig(parse("RR=2\n")))
    assert analizar(_barrido_ctx([v1, (97, 100, 94, 95)]), a)[0][0].levels["target"] == 85.0
    with pytest.raises(ValueError, match="BARRIDO_VENTANA_955_RR"):
        Ajustes.desde(EnvConfig(parse("RR=0\n")))


def test_el_perfil_ventana9_55_solo_busca_su_setup_y_barrido_nyam_no_lo_ve():
    from tradingbot.config import BARRIDO_STRATEGIES, STRATEGY_TIMEFRAMES, strategy_skills
    from tradingbot.core import EventBus, Services, SkillManager
    import tradingbot.skills  # noqa: F401

    def skill(strategy, text):
        s = SkillManager(EventBus(), Services(None, None, {"app": {"strategy": strategy}}, EnvConfig(parse(text))), [{"type": "barrido"}]).skills["barrido"]
        s.on_start()
        return s
    env = "BARRIDO_SETUPS=rth, continuacion\nVENTANA9_55_BARRIDO_SETUPS=ventana_955\n"
    assert list(skill("ventana9_55", env).setups) == ["ventana_955"]
    assert list(skill("barrido_nyam", env).setups) == ["rth", "continuacion"]
    assert "ventana_955" not in skill("barrido_nyam", "").setups          # sin BARRIDO_SETUPS tampoco entra en Barrido_NYAM
    kept = strategy_skills([{"type": "cortex"}, {"type": "pattern"}, {"type": "tbr"}, {"type": "calendario"}], "ventana9_55")
    assert [(s["type"], s.get("slot")) for s in kept] == [("cortex", None), ("tbr", None), ("barrido", 4)]
    assert "ventana9_55" in BARRIDO_STRATEGIES and STRATEGY_TIMEFRAMES["ventana9_55"] == "5m"


def test_perfil_crt_c3_vela_semanal():
    """CRT_C3 (CRTology): con Bias (tarjeta con la predicción semanal) y Levels (NDOG / NWOG, EOB); sin motores de patrones."""
    from tradingbot.config import STRATEGY_TIMEFRAMES, load_app_config, strategy_skills
    cfg = load_app_config()
    types = {s["type"] for s in strategy_skills(cfg["skills"], "crt_c3")}
    assert {"bias", "levels", "feed", "enigma369"} <= types          # franjas de cuartos de Enigma369 bajo el gráfico
    assert not types & {"pattern", "tbr", "calendario", "crt"}
    assert STRATEGY_TIMEFRAMES["crt_c3"] == "4h"
    from tradingbot import envconfig
    assert "XAGUSD" in envconfig.load(envconfig.ENV_FILE).section("CRT_C3").get_list("SYMBOLS", [])


def test_el_ndog_del_jueves_se_corta_en_el_cierre_del_viernes_y_los_huecos_no_dibujan_su_50():
    from tradingbot.skills.levels.daylevels import Line
    from tradingbot.skills._comun.gaps import gap_lines
    H, D = 3600, 86400
    thu = 7 * D                                                    # 8-ene-1970, jueves (hora de NY = servidor)
    ts = np.array([thu + 16 * H + 45 * 60, thu + 17 * H, thu + D + 10 * H, thu + D + 16 * H + 45 * 60,   # jue 16:45, 17:00, vie 10:00, 16:45
                   thu + 3 * D + 18 * H, thu + 3 * D + 19 * H])                                           # dom 18:00 (NWOG), 19:00
    open_ = np.array([100.0, 104.0, 104.5, 105.0, 110.0, 110.5])
    close = np.array([102.0, 104.5, 105.0, 106.0, 110.5, 111.0])
    lines = gap_lines(ts, open_, close, 0, Line, mid=False)
    assert {l.kind for l in lines} == {"ndog", "ndoglo", "nwog", "nwoglo"}                 # sin 50 %
    ndog = [l for l in lines if l.kind == "ndog"][0]
    assert (ndog.x0, ndog.x1) == (0.5, 3.5)                                                # hasta el final de la última vela del viernes
    nwog = [l for l in lines if l.kind == "nwog"][0]
    assert nwog.x0 == 3.5 and nwog.x1 > len(ts) - 1                                        # el NWOG sigue hasta el borde


def test_un_cierre_temprano_de_festivo_tambien_forma_el_ndog_del_dia_siguiente():
    """Thanksgiving: el jueves cierra a las 12:55 y reabre a las 18:00 (5 h de pausa); ese hueco es el NDOG del viernes."""
    from tradingbot.skills._comun.gaps import gap_list
    H, D = 3600, 86400
    thu = 7 * D
    ts = np.array([thu + 12 * H + 55 * 60, thu + 18 * H, thu + D + 13 * H, thu + 3 * D + 18 * H])
    open_, close = np.array([100.0, 104.0, 104.5, 110.0]), np.array([102.0, 104.5, 105.0, 110.5])
    assert [g.kind for g in gap_list(ts, open_, close, 0)] == ["NDOG", "NWOG"]
