"""Ventana principal de TradingBot.

La ventana no ejecuta tareas: publica peticiones en el bus (feed.load, bias.recalc,
trade.request) y pinta lo que las skills publican (candles.loaded, bias.updated, quotes.updated...).
"""
from __future__ import annotations

from datetime import datetime, timezone

import numpy as np
from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import (QApplication, QButtonGroup, QComboBox, QFrame, QGridLayout, QHBoxLayout, QLabel,
                               QMainWindow, QMessageBox, QProgressBar, QPushButton, QSizePolicy, QVBoxLayout, QWidget)

from ..skills.bias import BiasResult
from ..skills.bias.models import Bias, RuleVote
from ..skills.bias.rules import fmt_price
from ..clock import format_offset, ny_from_server, server_minus_ny, trading_day
from ..core import Event, EventBus, SkillManager
from ..skills.feed.datasource import AccountSnapshot
from ..skills.levels.daylevels import DEFAULT_COLORS, DEFAULT_SMA_SHOW, SMA_SHOWS
from ..config import BARRIDO_STRATEGIES
from ..timeframes import DEFAULT_TIMEFRAME, TIMEFRAMES, display_label, minutes, selector_timeframes
from . import theme
from .icons import gear_icon
from .bias_hist import PRICE_AXIS_WIDTH, BiasHistogram
from .enigma_stripes import EnigmaStripes
from ..skills.levels.eob import (DEFAULT_EOB_BARS, DEFAULT_EOB_BOX_BARS, DEFAULT_EOB_COLORS, DEFAULT_EOB_FILL,
                                 DEFAULT_EOB_MIN_WICK, DEFAULT_EOB_OPACITY, MAX_EOB_MIN_WICK)
from .eob_dialog import EobDialog
from .sma_dialog import SHOW_NAMES, SmaDialog
from .bridge import UiBridge
from .chart import ChartView
from .errors import explain_error
from .fmt import fecha_corta, fecha_hora, miles
from .logview import LogView
from .ring import FREE_SLOT_TEXT, RingView, describe_skill
from .rules_dialog import RulesDialog
from .backtest_dialog import BacktestDialog
from .stats_dialog import StatsDialog, TradeStats, _ny_today
from ..skills.stats.journal import Journal
from .theme_dialog import ThemeDialog
from .watchlist_dialog import WatchlistDialog
from ..skills.setup.account import outcome
from .. import envconfig, settings
from .widgets import MAX_MARKETS, BiasCard, MarketsGrid, Panel, RulesList, StatBlock, WeekPanel, repolish


RIGHT_WIDTH = 392                    # columna de la derecha (Skills y debajo) y área Stats, encima: mismo ancho
BE_GREY = "#9E9E9E"                  # punto de las operaciones en breakeven (G verde, P rojo, B gris)


# Lo que el barrido de la watchlist publica en segundo plano y no se pinta (sí se anotan patrones, GO / NO GO y operaciones)
QUARTER_PROFILES = ("enigma369", "crt_c3")   # perfiles con el modo gráfico de Enigma369: franjas de cuartos bajo el gráfico y sin Registro
CHART_TOPICS = frozenset({"candles.loaded", "tbr.updated", "enigma369.updated", "levels.updated", "bias.updated", "bias.history",
                          "pattern.updated", "pattern.session", "feed.failed"})


def short_reason(reason: str) -> str:
    """Motivo corto de una decisión de Cortex para la etiqueta de la entrada en el gráfico."""
    if reason.startswith(("T:", "I:")):
        return reason[0]                                             # T: el plazo se cortó por tiempo; I: se invalidó, antes de la entrada
    if reason.startswith("ya hay una posición abierta en "):
        return "posición abierta en " + reason.split("ya hay una posición abierta en ", 1)[1].split(" ")[0]
    if reason.startswith("la sesión "):
        return "sesión ya operada"
    if "puntuación" in reason:
        score = reason.split("puntuación", 1)[1].split()[0].rstrip(",;)")
        side = "lateral" if "lateral" in reason else ("a favor" if "a favor" in reason else
                                                       "en contra" if "contra" in reason else "sin sesgo")
        return f"{side} {score}"
    return reason.split(":")[0][:30]

# Por qué no hubo trade en un setup sin entrada, mientras Cortex aún no ha dado su motivo completo.
NO_TRADE_WHY = {"T": "El plazo de la TBR terminó sin que el precio llegara a la entrada (setup cortado por tiempo).",
                "I": "El setup se invalidó antes de llegar a la entrada: el precio perdió el nivel que lo sostenía."}


class MainWindow(QMainWindow):
    first_loaded = Signal()

    def __init__(self, bus: EventBus, manager: SkillManager, app_cfg: dict, subtitle: str, demo: bool = False,
                 theme_name: str = theme.DEFAULT_PRESET, switch_profile=None):
        super().__init__()
        self.profiles: list[tuple[str, str]] = list(app_cfg["app"].get("profiles") or [])   # (perfil, nombre visible)
        self.profile_name: str | None = app_cfg["app"].get("profile_name")
        self.switch_profile = switch_profile              # vuelve a arrancar el bot con otro perfil (lo pone __main__)
        self.virtual: dict | None = None                  # cuenta virtual del perfil (setup.account)
        self.trade_block: str | None = None               # operativa real: por qué MT5 no acepta las órdenes (setup.trading)
        self.challenge_rules: dict | None = None          # challenge simulado (perfil que opera de verdad): reglas y fase
        self.last_quotes: dict = {}
        self.bus = bus
        self.manager = manager
        self.bridge = UiBridge(bus)
        self.watchlist: list[str] = [s.strip() for s in app_cfg["app"].get("watchlist", [])]
        self.strategy = app_cfg["app"].get("strategy") or ""      # perfil de estrategia (calendario): dibuja las entradas de su backtest
        self.candles = None
        self.connected = False
        self._busy = False
        self._first_done = False
        self._probe_id = 0
        self.theme_name = theme_name
        self.all_symbols: list[str] = []
        self.charted_symbol = ""
        self.ny_shift, self.ny_estimated = server_minus_ny(None)   # servidor - Nueva York (estimado hasta medirlo)
        self.current_symbol = self._match_symbol(app_cfg["app"]["symbol"]) or (self.watchlist[0] if self.watchlist else "")

        self.setWindowTitle("TradingBot")
        self.resize(1540, 960)
        self.setMinimumSize(1240, 800)

        root = QWidget()
        root.setObjectName("Root")
        self.setCentralWidget(root)
        outer = QVBoxLayout(root)
        outer.setContentsMargins(12, 10, 12, 12)
        outer.setSpacing(10)
        # Arriba, la cabecera y el área de la skill Stats, con el mismo ancho que la columna de Skills que tiene debajo.
        top = QHBoxLayout()
        top.setSpacing(10)
        top.addWidget(self._build_header(subtitle, demo), 1)
        top.addWidget(self._build_stats_area())
        self.stats_area.setVisible("stats" in self.manager.skills)        # ya con padre: si no, sería una ventana suelta
        outer.addLayout(top)

        body = QHBoxLayout()
        body.setSpacing(10)
        body.addLayout(self._build_left(app_cfg), 1)
        right = self._build_right()
        right.setFixedWidth(RIGHT_WIDTH)
        body.addWidget(right)
        outer.addLayout(body, 1)

        self.tf_group.buttonClicked.connect(lambda _b: self.load_candles())
        self.tbr_btn.toggled.connect(self.chart.show_tbr)
        self.recalc_btn.clicked.connect(lambda: self.bus.publish("bias.recalc", {}, source="ui"))
        self.colors_btn.clicked.connect(self.open_theme_editor)
        self.stats = TradeStats()                                 # copia de la skill Stats (stats.session)
        self.stats_journal: Journal | None = None                 # diario mensual del forwardtest (para abrir meses guardados)
        self.stats_dialog: StatsDialog | None = None              # se crea la primera vez que se abre
        self.stats_btn.toggled.connect(self.toggle_stats)
        self.backtest, self.backtest_error = None, ""             # lo carga la skill Stats (stats.backtest)
        self.backtest_dialog: BacktestDialog | None = None
        self.backtest_btn.toggled.connect(self.toggle_backtest)
        self.edit_markets_btn.clicked.connect(self.edit_watchlist)
        self.markets.symbol_selected.connect(self._on_market_clicked)
        self.bias_card.probe.connect(self._probe_trade)
        self.bias_card.sketch.connect(self.open_week_sketch)
        self._weekly: tuple[str, object] | None = None                # (símbolo, predicción semanal vigente)
        self.ring.skill_clicked.connect(self._show_skill)
        self.ring.free_slot_clicked.connect(self._show_free_slot)
        self.bridge.event.connect(self._on_event)
        self.bridge.flow.connect(self.ring.flash)

        self.ring.set_skills(manager.infos())
        self.engine = getattr(getattr(manager, "services", None), "engine", None)
        self._sync_rules()
        self._handlers = {
            "feed.connected": self._on_connected, "feed.progress": self._on_progress,
            "feed.failed": self._on_failed, "candles.loaded": self._on_candles,
            "quotes.updated": self._on_quotes, "bias.updated": self._on_bias, "tbr.updated": self._on_tbr, "enigma369.updated": self._on_enigma,
            "levels.updated": self._on_day_levels, "market.closed": self._on_market_closed, "market.day": self._on_market_day, "cortex.decision": self._on_cortex_decision, "setup.executed": self._on_setup_executed, "setup.closed": self._on_setup_closed, "setup.account": self._on_setup_account,
            "setup.consolidated": self._on_setup_consolidated, "setup.skipped": self._on_setup_skipped,
            "setup.challenge": self._on_setup_challenge, "setup.trading": self._on_setup_trading,
            "stats.session": self._on_stats_session, "stats.backtest": self._on_stats_backtest, "pattern.updated": self._on_pattern_updated,
            "pattern.detected": self._on_pattern_detected, "pattern.discarded": self._on_pattern_discarded,
            "pattern.session": self._on_pattern_session,
            "bias.schedule": self._on_bias_schedule, "bias.history": self._on_bias_history, "bias.weekly": self._on_bias_weekly,
            "feed.refresh": self._on_refresh_request, "clock.offset": self._on_clock_offset,
            "telegram.capture.request": self._on_capture_request, "trade.verdict": self._on_verdict, "skill.state": self._on_skill_state,
            "skill.error": self._on_skill_error,
        }
        self._set_status("Sin conectar", "busy")
        self.recalc_btn.setEnabled(False)
        self.markets.set_selected(self.current_symbol)
        self._sync_top_heights()
        first = "cortex" if "cortex" in manager.skills else next(iter(manager.skills), None)
        if first:
            self.ring.selected = first
            self._show_skill(first)
        self.log("TradingBot listo.")
        self._refresh_rules_view()
        wanted = app_cfg["app"]["symbol"]
        if self.watchlist and self._match_symbol(wanted) is None:
            self.log(f"'{wanted}' no está en el panel Quotes: se usa {self.current_symbol}.")

    # -- construcción de la interfaz ---------------------------------------------------------
    def _build_header(self, subtitle: str, demo: bool) -> QFrame:
        bar = QFrame()
        bar.setObjectName("Toolbar")
        h = QHBoxLayout(bar)
        h.setContentsMargins(16, 10, 16, 10)
        h.setSpacing(16)

        left = QVBoxLayout()
        left.setSpacing(5)
        title_row = QHBoxLayout()
        title_row.setSpacing(10)
        brand = QLabel("TradingBot")
        brand.setObjectName("Brand")
        title_row.addWidget(brand)
        self.profile_box: QComboBox | None = None
        if self.profiles:                               # selector de perfil: cada uno es una cuenta con su saldo virtual
            box = QComboBox()
            box.setObjectName("ProfileSelect")
            for name, shown in self.profiles:
                box.addItem(shown, name)
            box.setCurrentIndex(max(0, box.findData(self.profile_name)))
            box.setToolTip(f"{subtitle}\nCambiar de perfil vuelve a arrancar el bot con esa cuenta.")
            box.activated.connect(self._on_profile_chosen)
            self.profile_box = box
            title_row.addWidget(box)
        elif not demo:
            sub = QLabel(subtitle)
            sub.setObjectName("Muted")
            title_row.addWidget(sub)
        if demo:
            badge = QLabel("Datos sintéticos")
            badge.setObjectName("DemoBadge")
            badge.setToolTip(subtitle)                  # «Modo demo sin conexión a MT5»: en la etiqueta no cabe
            title_row.addWidget(badge)
        title_row.addStretch(1)
        chips = QHBoxLayout()
        chips.setSpacing(6)
        self.status = QLabel("Sin conectar")
        self.status.setObjectName("StatusChip")
        self.account = QLabel("")
        self.account.setObjectName("AccountChip")
        self.account.hide()
        for chip in (self.status, self.account):        # las insignias se ven enteras: no se encogen
            chip.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        chips.addWidget(self.status)
        chips.addWidget(self.account)
        chips.addStretch(1)
        left.addLayout(title_row)
        left.addLayout(chips)
        left_box = QWidget()                            # nombre, perfil y estado: nunca se recortan
        left_box.setLayout(left)
        left.setContentsMargins(0, 0, 0, 0)
        left_box.setSizePolicy(QSizePolicy.Minimum, QSizePolicy.Preferred)
        h.addWidget(left_box)

        self.stat_balance = StatBlock("Saldo")
        self.stat_balance.setToolTip("Saldo virtual del perfil: el capital inicial más lo ganado o perdido en las operaciones "
                                     "simuladas de Setup (no se envía nada a MT5).")
        self.stat_pnl = StatBlock("P&L abierto")
        self.stat_pnl.setToolTip("Ganancia o pérdida flotante de las posiciones simuladas abiertas, con la cotización del "
                                 "panel Quotes.")
        self.stat_result = StatBlock("Resultado del perfil")
        self.stat_result.setToolTip("Lo ganado o perdido frente al capital inicial del perfil, con las operaciones cerradas.")
        self.stat_trades = StatBlock("Operaciones", clickable=True)     # pulsable: abre el Forwardtest del perfil
        self.stat_trades.value.setTextFormat(Qt.RichText)
        self.stat_trades.clicked.connect(lambda: self.toggle_stats(not self._stats_shown(), self.stat_trades))
        self._trades_day = None                                   # día (NY) que muestra la tarjeta Operaciones
        self._paint_trades()
        self.stat_challenge = StatBlock("Challenge")              # solo en perfiles que operan de verdad con challenge
        self.stat_challenge.value.setTextFormat(Qt.RichText)
        for i, block in enumerate((self.stat_balance, self.stat_pnl, self.stat_result, self.stat_trades, self.stat_challenge)):
            if i:
                divider = QFrame()
                divider.setObjectName("StatDivider")
                h.addWidget(divider)
                if block is self.stat_challenge:
                    self._challenge_divider = divider
            h.addWidget(block)
        self.stat_challenge.hide()
        self._challenge_divider.hide()

        # Las cifras del perfil van justo después de la cuenta; la hora y el botón Skins, a la derecha del todo.
        h.addStretch(1)
        self.stat_tick = StatBlock("Último tick")
        for w in (self.stat_tick.label, self.stat_tick.value, self.stat_tick.sub):
            w.setAlignment(Qt.AlignRight)
        h.addWidget(self.stat_tick)
        self.colors_btn = QPushButton("Skins")
        self.colors_btn.setToolTip("Cambiar la paleta (skin) y personalizar los colores de la interfaz")
        h.addWidget(self.colors_btn, 0, Qt.AlignRight | Qt.AlignVCenter)
        return bar

    def _build_stats_area(self) -> QFrame:
        """Área de la skill Stats: Forwardtest (lo que hace el bot desde que opera) y Backtest (análisis del histórico)."""
        area = Panel("Stats", "resultados del bot")
        area.setFixedWidth(RIGHT_WIDTH)
        row = QHBoxLayout()
        row.setSpacing(8)
        self.stats_btn = QPushButton("Forwardtest")
        self.stats_btn.setCheckable(True)
        self.stats_btn.setToolTip("Abrir o cerrar el forwardtest: las señales de Cortex y las operaciones simuladas desde que el "
                                  "bot opera, guardadas por meses (skill Stats)")
        self.backtest_btn = QPushButton("Backtest")
        self.backtest_btn.setCheckable(True)
        self.backtest_btn.setToolTip("Abrir o cerrar el backtest: los resultados de los patrones en el histórico (skill Stats)")
        row.addWidget(self.stats_btn, 1)
        row.addWidget(self.backtest_btn, 1)
        area.body.addLayout(row)
        self.stats_area = area
        return area

    def _build_left(self, app_cfg: dict) -> QVBoxLayout:
        left = QVBoxLayout()
        left.setSpacing(10)

        self.markets_panel = Panel("Quotes")            # como su skill en el hexágono
        self.markets_panel.title.setToolTip("Pulsa una tarjeta para ver su gráfico")
        self.markets_panel.note.hide()
        head = self.markets_panel.head
        head.takeAt(1)                                  # sin el hueco entre el título y la nota: ahí van las tarjetas
        self.markets = MarketsGrid(self.watchlist)      # una fila de hasta 8 tarjetas, en la misma línea que el título
        head.insertWidget(1, self.markets, 1)
        self.edit_markets_btn = QPushButton("Editar")
        self.edit_markets_btn.setToolTip(f"Elegir qué mercados se muestran (hasta {MAX_MARKETS})")
        self.markets_panel.add_header_widget(self.edit_markets_btn)
        left.addWidget(self.markets_panel)

        chart_panel = Panel("Gráfico")
        self.chart_panel = chart_panel
        chart_panel.title.setToolTip("Precio bid. El eje de tiempo va en hora de Nueva York.\n"
                                     "Arrastra un eje para redimensionarlo; doble clic en él: escala automática.")
        # TBR: zonas horarias de NY y sus niveles (skill tbr; horarios y colores en tradingbot.env, bloque TBR)
        self.tbr_btn = QPushButton("TBR")
        self.tbr_btn.setProperty("chip", "true")
        self.tbr_btn.setCheckable(True)
        self.tbr_btn.setToolTip("Mostrar las zonas horarias (hora de NY) y sus niveles High, Low y 50 %. Clic dentro de una zona: sus desviaciones estándar ±1, ±2 y ±3")
        tbr_skill = self.manager.skills.get("tbr")
        self.tbr_btn.setVisible(tbr_skill is not None)
        self.tbr_btn.setChecked(tbr_skill is not None and tbr_skill.settings.get_bool("SHOW", False))
        # Niveles del día (skill levels; colores en tradingbot.env, bloque LEVELS): un botón por grupo
        levels_skill = self.manager.skills.get("levels")
        self.level_btns: dict[str, QPushButton] = {}
        for group, text, tip, key in (
                ("tdo", "TDO", "Apertura del mercado: precio de apertura de la primera vela del día", "SHOW_TDO"),
                ("midnight", "Midnight", "Precio de apertura a las 00:00 de Nueva York", "SHOW_MIDNIGHT"),
                ("pdhl", "PDH/PDL", "Máximo y mínimo del día anterior (Previous Day High / Low)", "SHOW_PDHL"),
                ("ndog", "NDOG", "Hueco de apertura diario (cierre de las 17:00 frente a la reapertura) con su 50 %", "SHOW_NDOG"),
                ("nwog", "NWOG", "Hueco de apertura semanal (cierre del viernes frente a la apertura del domingo) con su 50 %", "SHOW_NWOG"),
                ("lw", "LW", "Objetivos del día según Larry Williams con el máximo, mínimo y cierre del día anterior: "
                             "X = (H + L + C) / 3, LWH = 2X - L, LWL = 2X - H", "SHOW_LW")):
            btn = QPushButton(text)
            btn.setProperty("chip", "true")
            btn.setCheckable(True)
            btn.setToolTip(tip)
            btn.setProperty("tip", tip)
            btn.setVisible(levels_skill is not None)
            btn.setChecked(levels_skill is not None and levels_skill.settings.get_bool(key, False))
            self.level_btns[group] = btn
        # SMA: media móvil de los cierres del timeframe visible y VWAP del día; clic derecho para configurarlos
        # (en la ventana se elige si el botón dibuja la SMA, el VWAP o los dos)
        self.sma_btn = QPushButton("SMA")
        self.sma_btn.setProperty("chip", "true")
        self.sma_btn.setCheckable(True)
        self.sma_btn.setVisible(levels_skill is not None)
        self.sma_btn.setChecked(levels_skill is not None and levels_skill.settings.get_bool("SHOW_SMA", False))
        self.sma_btn.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.sma_btn.customContextMenuRequested.connect(lambda _pos: self.open_sma_config())
        self.sma_cfg_btn = QPushButton()                    # rueda: abre la ventana de la SMA (periodos, color y trazo)
        self.sma_cfg_btn.setIcon(gear_icon(theme.TEXT))
        self.sma_cfg_btn.setIconSize(QSize(16, 16))
        self.sma_cfg_btn.setProperty("chip", "true")
        self.sma_cfg_btn.setFixedWidth(30)
        self.sma_cfg_btn.setToolTip("Configurar la SMA y el VWAP: cuál se muestra (uno, otro o los dos), periodos, colores y trazos")
        self.sma_cfg_btn.setVisible(levels_skill is not None)
        self.sma_cfg_btn.clicked.connect(self.open_sma_config)
        # EOB: marca en las últimas velas descargadas los dos patrones de dos velas (mecha envuelta y cuerpo cubierto)
        self.eob_btn = QPushButton("EOB")
        self.eob_btn.setProperty("chip", "true")
        self.eob_btn.setCheckable(True)
        self.eob_btn.setVisible(levels_skill is not None)
        self.eob_btn.setChecked(levels_skill is not None and levels_skill.settings.get_bool("SHOW_EOB", False))
        self.eob_btn.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.eob_btn.customContextMenuRequested.connect(lambda _pos: self.open_eob_config())
        self.eob_cfg_btn = QPushButton()                    # rueda: abre la ventana del EOB (velas, largo, colores y relleno)
        self.eob_cfg_btn.setIcon(gear_icon(theme.TEXT))
        self.eob_cfg_btn.setIconSize(QSize(16, 16))
        self.eob_cfg_btn.setProperty("chip", "true")
        self.eob_cfg_btn.setFixedWidth(30)
        self.eob_cfg_btn.setToolTip("Configurar el EOB: velas en las que se busca, largo de los recuadros, colores, relleno y opacidad")
        self.eob_cfg_btn.setVisible(levels_skill is not None)
        self.eob_cfg_btn.clicked.connect(self.open_eob_config)
        self._eob_cfg = self._read_eob_cfg(levels_skill)    # (velas, largo, colores, relleno, opacidad %, mecha mínima %)
        show = levels_skill.settings.get("SMA_SHOW", DEFAULT_SMA_SHOW).strip().lower() if levels_skill is not None else DEFAULT_SMA_SHOW
        self._sma_cfg = (30, "#00ACC1", "normal", show if show in SMA_SHOWS else DEFAULT_SMA_SHOW,
                         DEFAULT_COLORS["VWAP"], "normal")        # (periodos, color, trazo, qué mostrar, color y trazo del VWAP)
        # Fibonacci de los patrones (0, 0,5 y 1 del tramo): lo dibuja la skill Pattern
        pattern_skill = self.manager.skills.get("pattern") or self.manager.skills.get("barrido")
        self.fibo_btn = QPushButton("Fibo")
        self.fibo_btn.setProperty("chip", "true")
        self.fibo_btn.setCheckable(True)
        self.fibo_btn.setToolTip("Dibuja el fibonacci (niveles 0, 0,5 y 1) del tramo que da la rotura con cuerpo de las TBR "
                                 "recientes, con el patrón Continuación. La entrada es la reversión al 0,5.")
        self.fibo_btn.setVisible(pattern_skill is not None)
        self.fibo_btn.setChecked(pattern_skill is None or pattern_skill.settings.get_bool("SHOW_FIBO", True))
        # CRT (perfil CRT): marca en el gráfico los CRT de H3 / H4 que salieron en el backtest, donde en los demás perfiles va la SMA
        self.crt_btn = QPushButton("CRT")
        self.crt_btn.setProperty("chip", "true")
        self.crt_btn.setCheckable(True)
        self.crt_btn.setToolTip("Marca en el gráfico los CRT de H3 (H4 en forex) que salieron en el backtest: las velas C1, C2 y C3, el "
                                "nivel barrido (rojo si barre máximos, verde si mínimos), el FVG de LTF y una etiqueta discreta con CRT "
                                "alcista o bajista y el resultado (TP, SL, BE, Invalidado o Sin setup). Al pasar el ratón por encima, el "
                                "LTF y la entrada con los que se operó.")
        self.crt_btn.setVisible(self.strategy == "crt")
        self.crt_btn.setChecked(True)
        self.pos_btn = QPushButton("Entradas")
        self.pos_btn.setProperty("chip", "true")
        self.pos_btn.setCheckable(True)
        self.pos_btn.setToolTip("Dibuja las entradas de los patrones como la herramienta de posición de TradingView: zona verde hasta el "
                                "objetivo, zona roja hasta el stop, con el R:R.")
        self.pos_btn.setVisible(pattern_skill is not None or self.strategy == "calendario")
        self.pos_btn.setChecked(pattern_skill is None or pattern_skill.settings.get_bool("SHOW_POSITIONS", True))
        self.gaps_profile = app_cfg["app"].get("strategy") in BARRIDO_STRATEGIES     # perfiles Barrido: TBR y Entradas siempre a la vista, sin Fibo
        if self.gaps_profile:
            self.fibo_btn.setChecked(False)
            self.fibo_btn.setVisible(False)                     # sus entradas no son fibos
            self.tbr_btn.setChecked(self.manager.skills.get("tbr") is not None)
            self.pos_btn.setChecked(pattern_skill is not None)
        self._fibs: list = []                                   # fibonacci vigentes del activo del gráfico (Figure)
        self._positions: list = []                              # posiciones (entrada, stop y objetivo) de los patrones (Figure)
        self._decisions: dict = {}                              # (mercado, TBR, día, lado) -> GO / NO GO de Cortex y motivo corto
        self._decision_text: dict = {}                          # lo mismo -> el motivo completo, para la ficha del gráfico
        # Histograma del sesgo: puntuación del Bias en cada vela, bajo el gráfico de precio
        self.hist_btn = QPushButton("Sesgo")
        self.hist_btn.setProperty("chip", "true")
        self.hist_btn.setCheckable(True)
        self.hist_btn.setToolTip("Histograma de la puntuación del sesgo en cada vela del timeframe visible, bajo el gráfico.\n"
                                 "Verde: sesgo alcista; rojo: bajista; gris: sin sesgo. Las líneas discontinuas marcan el umbral.")
        # Cuartos (perfiles con el modo gráfico de Enigma369): zonas verticales de los cuartos en el gráfico; apagado, gráfico limpio
        enigma_cfg = self.manager.skills.get("enigma369")
        self.quarters_btn = QPushButton("Cuartos")
        self.quarters_btn.setProperty("chip", "true")
        self.quarters_btn.setCheckable(True)
        self.quarters_btn.setToolTip("Muestra en el gráfico las zonas verticales de los cuartos (alineaciones 3-6-9, inicio y fin del "
                                     "cuarto en curso y ventanas). Desactivado, el gráfico queda limpio; las franjas de abajo siguen.")
        self.quarters_btn.setVisible(self.strategy in QUARTER_PROFILES)
        self.quarters_btn.setChecked(enigma_cfg is None or enigma_cfg.settings.get_bool("SHOW_ZONES", True))
        self.quarters_btn.toggled.connect(lambda _on: self._paint_enigma())
        self._enigma_last: dict | None = None                   # lo último que publicó la skill Enigma369
        tools = QHBoxLayout()
        tools.setSpacing(6)
        self.tf_group = QButtonGroup(self)
        self.tf_group.setExclusive(True)
        wanted = app_cfg["app"].get("timeframe", DEFAULT_TIMEFRAME)
        for label in selector_timeframes(self.strategy):
            btn = QPushButton(display_label(label))
            btn.setProperty("chip", "true")
            btn.setProperty("tf", label)
            btn.setCheckable(True)
            btn.setChecked(label == wanted)
            self.tf_group.addButton(btn)
            tools.addWidget(btn)
        tools.addStretch(1)
        self.progress_label = QLabel("")
        self.progress_label.setObjectName("Muted")
        tools.addWidget(self.progress_label)

        # Cabecera del gráfico: título y timeframes | botones de niveles en 2x2 | sesgo de la sesión (compacto)
        chart_panel.layout().removeItem(chart_panel.head)      # el título pasa a la columna de la izquierda
        top = QHBoxLayout()
        top.setSpacing(12)
        left_col = QVBoxLayout()
        left_col.setSpacing(6)
        left_col.addWidget(chart_panel.title)
        left_col.addLayout(tools)
        top.addLayout(left_col, 1)
        grid = QGridLayout()
        grid.setHorizontalSpacing(6)
        grid.setVerticalSpacing(6)
        for i, btn in enumerate((self.level_btns["tdo"], self.level_btns["midnight"],
                                 self.level_btns["pdhl"], self.tbr_btn)):
            grid.addWidget(btn, i // 2, i % 2 + 1)
        if self.strategy in QUARTER_PROFILES:                # bajo Midnight (estos perfiles no tienen TBR)
            grid.addWidget(self.quarters_btn, 1, 2)
        if self.strategy == "crt_c3":                         # CRT_C3: las franjas de cuartos sustituyen al histograma del sesgo
            self.hist_btn.setParent(None)
            self.hist_btn.hide()
        else:
            grid.addWidget(self.hist_btn, 1, 0)              # bajo SMA
        grid.addWidget(self.fibo_btn, 0, 3)
        grid.addWidget(self.pos_btn, 0 if self.gaps_profile else 1, 3)     # sin Fibo, Entradas sube a su sitio
        sma_cell = QWidget()
        sma_row = QHBoxLayout(sma_cell)
        sma_row.setContentsMargins(0, 0, 0, 0)
        sma_row.setSpacing(4)
        sma_row.addWidget(self.sma_btn, 1)
        sma_row.addWidget(self.sma_cfg_btn)
        sma_row.addWidget(self.eob_btn)                       # EOB, junto al botón SMA / VWAP
        sma_row.addWidget(self.eob_cfg_btn)
        if self.strategy == "crt_c3":                        # sin Sesgo: EOB arriba y SMA / VWAP debajo, así caben todos los TF
            sma_row.removeWidget(self.eob_btn)
            sma_row.removeWidget(self.eob_cfg_btn)
            eob_cell = QWidget()
            eob_row = QHBoxLayout(eob_cell)
            eob_row.setContentsMargins(0, 0, 0, 0)
            eob_row.setSpacing(4)
            eob_row.addWidget(self.eob_btn, 1)
            eob_row.addWidget(self.eob_cfg_btn)
            grid.addWidget(eob_cell, 0, 0)
            grid.addWidget(sma_cell, 1, 0)
        elif self.strategy == "crt":
            grid.addWidget(self.crt_btn, 0, 0)               # CRT va donde en los demás perfiles va la SMA
            grid.addWidget(sma_cell, 0, 3)                   # y la SMA pasa al hueco de Fibo, que este perfil no usa
        else:
            grid.addWidget(sma_cell, 0, 0)               # a la izquierda de TDO (así el panel no crece en altura)
        lw = self.level_btns["lw"]                           # Larry Williams: oculto de momento (sin botón no se dibuja)
        lw.setChecked(False)
        lw.setParent(None)
        lw.hide()
        gap_btns = [self.level_btns[g] for g in ("ndog", "nwog")]
        if gap_btns:                                         # NDOG y NWOG (en todos los perfiles): en columna, a la izquierda de SMA y Sesgo
            gaps_col = QVBoxLayout()
            gaps_col.setSpacing(6)
            for btn in gap_btns:
                gaps_col.addWidget(btn)
            top.addLayout(gaps_col)
        top.addLayout(grid)
        self.bias_card = BiasCard()
        self.bias_card.week_box.hide()                       # la predicción de la vela semanal solo se ve en CRT_C3 (tarjeta Sesgo)
        top.addWidget(self.bias_card)
        chart_panel.body.addLayout(top)
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.setRange(0, 1)
        chart_panel.body.addWidget(self.progress)
        self.error_banner = QLabel("")
        self.error_banner.setObjectName("ErrorBanner")
        self.error_banner.setWordWrap(True)
        self.error_banner.setTextFormat(Qt.TextFormat.RichText)
        self.error_banner.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.error_banner.hide()
        chart_panel.body.addWidget(self.error_banner)
        self.chart = ChartView()
        self.chart.show_tbr(self.tbr_btn.isChecked())
        for group, btn in self.level_btns.items():
            self.chart.show_level(group, btn.isChecked())
            btn.toggled.connect(lambda on, g=group: self.chart.show_level(g, on))
        self.chart.show_positions(self.pos_btn.isChecked())
        self.pos_btn.toggled.connect(self.chart.show_positions)
        self.chart.show_fibs(self.fibo_btn.isChecked())
        self.fibo_btn.toggled.connect(self.chart.show_fibs)
        self.chart.show_crts(self.crt_btn.isChecked())
        self.crt_btn.toggled.connect(self.chart.show_crts)
        self.chart.set_ma_show(self._sma_cfg[3])
        self.chart.show_sma(self.sma_btn.isChecked())
        self.sma_btn.toggled.connect(self.chart.show_sma)
        self.chart.set_eob_bars(self._eob_cfg[0], self._eob_cfg[1], self._eob_cfg[5])
        self.chart.set_eob_style(*self._eob_cfg[2:5])
        self._refresh_eob_tip()
        self.chart.show_eob(self.eob_btn.isChecked())
        self.eob_btn.toggled.connect(self.chart.show_eob)
        self._refresh_sma_tip()
        chart_panel.body.addWidget(self.chart, 1)
        self.chart.getPlotItem().getAxis("right").setWidth(PRICE_AXIS_WIDTH)
        self.bias_hist = BiasHistogram()
        self.bias_hist.link_to(self.chart)
        self.bias_hist.setVisible(False)
        self.hist_btn.toggled.connect(self.bias_hist.setVisible)
        self.hist_btn.toggled.connect(lambda on: self._select_bar(None) if not on else None)
        self.bias_hist.bar_selected.connect(self._select_bar)
        chart_panel.body.addWidget(self.bias_hist)
        # Enigma369 (perfil Enigma369): selector de ciclos y franjas de cuartos, bajo el gráfico
        self.enigma = EnigmaStripes()
        self.enigma.link_to(self.chart)
        self.enigma.setVisible(self.strategy in QUARTER_PROFILES)
        self.enigma.mode_selected.connect(self._select_enigma_mode)
        enigma_skill = self.manager.skills.get("enigma369")
        self.enigma.set_mode((enigma_skill.settings.get("MODE", "semana") if enigma_skill is not None else "semana").lower())
        chart_panel.body.addWidget(self.enigma)
        self.chart_stats = QLabel("Sin velas cargadas")
        self.chart_stats.setObjectName("Tiny")
        chart_panel.body.addWidget(self.chart_stats)
        left.addWidget(chart_panel, 1)

        log = Panel("Registro")
        log.note.setText("Eventos de las skills  -  «+ detalle» amplía la información")
        self.log_view = LogView()
        self.log_view.setFixedHeight(110)
        self._logged: dict[str, object] = {}       # última traza de cada tipo: no se repite si no cambia
        log.body.addWidget(self.log_view)
        log.setVisible(self.strategy not in QUARTER_PROFILES)     # en Enigma369 (y CRT_C3) el gráfico ocupa también esa zona
        left.addWidget(log)
        return left

    def _build_right(self) -> QWidget:
        side = QWidget()
        col = QVBoxLayout(side)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(10)

        skills = Panel("Skills", "Cada hexágono es una skill")
        self.ring = RingView()
        skills.body.addWidget(self.ring, 1)
        self.skill_detail = QLabel("")
        self.skill_detail.setObjectName("SkillDetail")
        self.skill_detail.setWordWrap(True)
        self.skill_detail.setTextFormat(Qt.TextFormat.RichText)
        self.skill_detail.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self.skill_detail.setMinimumHeight(98)
        skills.body.addWidget(self.skill_detail)
        col.addWidget(skills, 1)

        rules = Panel("Reglas del sesgo")
        self.rules_panel = rules
        self.rules_when = QLabel("")                                 # vela a la que corresponden las reglas que se ven
        self.rules_when.setObjectName("CardNote")
        rules.head.insertWidget(1, self.rules_when)
        self._hist_data: dict | None = None                          # último bias.history (votos de cada regla en cada vela)
        self._live_result: BiasResult | None = None                  # sesgo de la vela actual (el que calcula el bot)
        rules.note.setTextFormat(Qt.TextFormat.RichText)             # «Voto de cada regla» es un enlace al editor
        rules.note.setCursor(Qt.CursorShape.PointingHandCursor)
        rules.note.setToolTip("Elige qué reglas aplican al sesgo y su peso")
        rules.note.linkActivated.connect(lambda _link: self.open_rules_editor())
        self._refresh_rules_link()
        self.rules_list = RulesList()
        self.rules_list.vote_clicked.connect(self._show_bias_zones)
        self._bias_shown: tuple | None = None                          # zonas HTF del sesgo CRT pintadas ahora
        rules.body.addWidget(self.rules_list)
        self.recalc_btn = QPushButton("Recalcular sesgo")
        rules.body.addWidget(self.recalc_btn)
        self.week_panel: WeekPanel | None = None
        if self.strategy == "crt_c3":                        # CRT_C3: solo la predicción de la vela semanal, sin reglas ni recalcular
            rules.title.setText("Sesgo")
            for w in (self.rules_when, rules.note, self.rules_list, self.recalc_btn):
                w.hide()
            self.bias_card.drop_week()
            self.week_panel = WeekPanel()
            self.week_panel.sketch.connect(self.open_week_sketch)
            rules.body.insertWidget(0, self.week_panel)
        col.addWidget(rules)
        return side

    # -- reglas del sesgo: lista y editor --------------------------------------------------------------
    def _refresh_rules_link(self) -> None:
        self.rules_panel.note.setText(f"<a href='reglas' style='color: {theme.ACCENT};'>Voto de cada regla</a>")

    def _engine_rules(self) -> list[tuple[str, float]]:
        engine = self.engine
        return [(r.title or r.key, r.weight) for r in getattr(engine, "rules", [])] if engine is not None else []

    def _sync_rules(self) -> None:
        if self.strategy == "crt":                                   # las reglas del sesgo CRT, no las del TBR
            from ..skills.crt.bias import RULES as CRT_RULES
            self.rules_list.set_rules([(title, 1.0) for _key, title in CRT_RULES])
            return
        self.rules_list.set_rules(self._engine_rules())

    def _show_bias_zones(self, zones: tuple) -> None:
        """Pinchar una regla del sesgo CRT: pinta su(s) zona(s) HTF en el gráfico y dice TF, hora de la vela y rango (otro clic la quita)."""
        from ..skills.crt.bias import zone_text
        marker = tuple((z["rule"], z["tf"], z["candle"]) for z in zones)
        if not zones or self._bias_shown == marker:
            self._bias_shown = None
            self.chart.set_bias_zones([])
            self._refresh_rules_view()
            return
        self._bias_shown = marker
        self.chart.set_bias_zones(list(zones))
        text = " · ".join(zone_text(z, self.ny_shift) for z in zones)
        self.rules_when.setText(f"  ·  {text}")
        self.log(f"sesgo CRT: zona HTF {text}", "Zona(s) HTF que dan el sesgo del último setup (pulsa de nuevo la regla para quitarla):\n"
                 + "\n".join("  " + zone_text(z, self.ny_shift) for z in zones))

    def _crt_rules_dialog(self) -> None:
        """«Voto de cada regla» en el perfil CRT: las reglas del sesgo CRT y cómo están configuradas (no las del TBR)."""
        from ..skills.crt import bias as crt_bias
        skill = self.manager.skills.get("crt")
        cfg = getattr(skill, "bias_cfg", None)
        rows = "".join(f"<li><b>{title}</b></li>" for _key, title in crt_bias.RULES)
        state = "" if cfg is None else (
            f"<p>Sesgo {'activado' if cfg.enabled else 'desactivado (CRT_BIAS_ENABLED=false)'} · "
            f"{'anula' if cfg.enforce else 'solo informa, no anula'} el trade (CRT_BIAS_ENFORCE) · TF {', '.join(cfg.tfs)} · "
            f"zonas de hasta {cfg.lookback_days:g} días antes de la C2 · puntos para GO: {cfg.min_score:g} · swing de {cfg.swing_width} vela(s) · "
            f"mecha del rejection block &gt; {cfg.rb_min_wick_pct:g} %</p>")
        box = QMessageBox(self)
        box.setWindowTitle("Reglas del sesgo CRT")
        box.setTextFormat(Qt.TextFormat.RichText)
        box.setText("<p>El sesgo del perfil CRT son los <b>puntos</b> que da un setup por las zonas de reversión del HTF (1h, 4h, 1d) "
                    "a su favor (soporte en largos, resistencia en cortos) con las que se solapa su BPR. Una regla da como mucho un punto, "
                    "el del TF mayor en que se cumple.</p><ul>" + rows + "</ul>" + state +
                    "<p>Pulsa una regla del panel para ver su zona: TF, hora de la vela que la define y rango (y se pinta en el gráfico). "
                    "Se configura con las variables CRT_BIAS_* de tradingbot.env.</p>")
        box.exec()

    def open_rules_editor(self) -> None:
        if self.strategy == "crt":
            self._crt_rules_dialog()
            return
        engine = self.engine
        if engine is None:
            return
        dialog = RulesDialog(self, [(r.key, r.weight) for r in engine.rules], engine.min_score,
                             getattr(engine, "lateral_min", 0.0))
        if dialog.exec():
            self._apply_rules(dialog.selection(), dialog.min_score(), dialog.lateral_min())

    def _apply_rules(self, selection: list[tuple[str, float]], min_score: float, lateral_min: float | None = None) -> None:
        """Aplica al momento las reglas elegidas, las guarda en tradingbot.env y recalcula el sesgo."""
        self.engine.configure(selection, min_score, lateral_min)
        keys = [key for key, _w in selection]
        try:
            envconfig.set_value(envconfig.ENV_FILE, "BIAS_RULES", ", ".join(keys) or "ninguna")
            for key, weight in selection:
                envconfig.set_value(envconfig.ENV_FILE, f"BIAS_{key.upper()}_WEIGHT", f"{weight:g}")
            envconfig.set_value(envconfig.ENV_FILE, "BIAS_MIN_SCORE", f"{min_score:g}")
            if lateral_min is not None:
                envconfig.set_value(envconfig.ENV_FILE, "BIAS_LATERAL_MIN_EFFICIENCY", f"{lateral_min:g}")
            saved = f"guardadas en {envconfig.ENV_FILE.name}"
        except OSError as exc:
            saved = f"no se pudieron guardar ({exc})"
        self._sync_rules()
        listing = ", ".join(f"{key} +{weight:g}" for key, weight in selection) or "ninguna"
        self.log(f"bias: reglas actualizadas - {listing}; umbral ±{min_score:g} ({saved})", tone="info")
        if self.candles is not None:
            self.bus.publish("bias.recalc", {}, source="ui")

    @staticmethod
    def _read_eob_cfg(levels_skill) -> tuple[int, int, dict[str, str], bool, int, int]:
        if levels_skill is None:
            return (DEFAULT_EOB_BARS, DEFAULT_EOB_BOX_BARS, dict(DEFAULT_EOB_COLORS), DEFAULT_EOB_FILL, DEFAULT_EOB_OPACITY,
                    DEFAULT_EOB_MIN_WICK)
        st = levels_skill.settings

        def number(key: str, default: int) -> int:
            try:
                value = st.get_int(key, default)
            except ValueError:
                value = default
            return default if value is None else value

        colors = {}
        for kind, default in DEFAULT_EOB_COLORS.items():
            value = st.get(f"EOB_{kind.upper()}_COLOR", default).strip()
            colors[kind] = value if theme.HEX.match(value) else default
        return (number("EOB_BARS", DEFAULT_EOB_BARS), max(1, number("EOB_BOX_BARS", DEFAULT_EOB_BOX_BARS)), colors,
                st.get_bool("EOB_FILL", DEFAULT_EOB_FILL), max(0, min(100, number("EOB_OPACITY", DEFAULT_EOB_OPACITY))),
                max(0, min(MAX_EOB_MIN_WICK, number("EOB_MIN_WICK", DEFAULT_EOB_MIN_WICK))))

    def _refresh_eob_tip(self) -> None:
        bars, box, colors, fill, opacity, min_wick = self._eob_cfg
        where = "todas las velas" if not bars else f"las últimas {bars} velas"
        self.eob_btn.setToolTip(
            f"EOB en {where} del timeframe visible, recuadros de {box} velas"
            f"{f' con relleno al {opacity} %' if fill else ' sin relleno'}, "
            f"{f'mecha de al menos el {min_wick} % de su vela' if min_wick else 'cualquier tamaño de mecha'}:\n"
            f"Amarillo ({colors['mecha']}): el cuerpo de una vela envuelve toda la mecha de la anterior, de color contrario.\n"
            f"Azul ({colors['cuerpo']}): la mecha de una vela cubre todo el cuerpo de la anterior.\n"
            "Cada uno con su lado alcista y bajista. Pulsa la rueda (o clic derecho) para configurarlo.")

    def open_eob_config(self) -> None:
        """Ventana del botón EOB; se aplica al momento y se guarda en tradingbot.env."""
        dialog = EobDialog(self, *self._eob_cfg)
        if dialog.exec() != dialog.DialogCode.Accepted:
            return
        self._apply_eob(*dialog.values())

    def _apply_eob(self, bars: int, box_bars: int, colors: dict[str, str], fill: bool, opacity: int,
                   min_wick: int = DEFAULT_EOB_MIN_WICK) -> None:
        self._eob_cfg = (bars, box_bars, dict(colors), fill, opacity, min_wick)
        try:
            for key, value in (("EOB_BARS", str(bars)), ("EOB_BOX_BARS", str(box_bars)),
                               ("EOB_MECHA_COLOR", colors["mecha"]), ("EOB_CUERPO_COLOR", colors["cuerpo"]),
                               ("EOB_FILL", "true" if fill else "false"), ("EOB_OPACITY", str(opacity)),
                               ("EOB_MIN_WICK", str(min_wick))):
                envconfig.set_value(envconfig.ENV_FILE, f"LEVELS_{key}", value)
            saved = f"guardado en {envconfig.ENV_FILE.name}"
        except OSError as exc:
            saved = f"no se pudo guardar ({exc})"
        self.chart.set_eob_bars(bars, box_bars, min_wick)
        self.chart.set_eob_style(colors, fill, opacity)
        self._refresh_eob_tip()
        self.log(f"levels: EOB en {bars or 'todas las'} velas, recuadros de {box_bars} velas, "
                 f"{'relleno ' + str(opacity) + ' %' if fill else 'sin relleno'}, mecha mínima {min_wick} % ({saved})", tone="info")

    def _refresh_sma_tip(self) -> None:
        period, color, style, show, vwap_color, vwap_style = self._sma_cfg
        self.sma_btn.setText({"sma": "SMA", "vwap": "VWAP", "ambos": "SMA+VWAP"}[show])
        parts = []
        if show in ("sma", "ambos"):
            parts.append(f"SMA: media móvil simple de {period} periodos ({style}, {color}) sobre las velas del timeframe visible.")
        if show in ("vwap", "ambos"):
            parts.append(f"VWAP: precio medio ponderado por volumen ({vwap_style}, {vwap_color}), reiniciado cada día de trading; "
                         "solo con velas intradía y volumen.")
        self.sma_btn.setToolTip("\n".join(parts) + "\nPulsa la rueda (o clic derecho en el botón) para elegir qué se muestra "
                                "(SMA, VWAP o los dos) y cambiar periodos, colores y trazos.")

    def open_sma_config(self) -> None:
        """Ventana del botón: SMA, VWAP o los dos, con sus colores y trazos; se aplica al momento y se guarda en tradingbot.env."""
        dialog = SmaDialog(self, *self._sma_cfg)
        if dialog.exec() != dialog.DialogCode.Accepted:
            return
        self._apply_sma(*dialog.values())

    def _apply_sma(self, period: int, color: str, style: str, show: str = DEFAULT_SMA_SHOW,
                   vwap_color: str = DEFAULT_COLORS["VWAP"], vwap_style: str = "normal") -> None:
        self._sma_cfg = (period, color, style, show, vwap_color, vwap_style)
        try:
            for key, value in (("SMA_PERIOD", str(period)), ("SMA_COLOR", color), ("SMA_STYLE", style), ("SMA_SHOW", show),
                               ("VWAP_COLOR", vwap_color), ("VWAP_STYLE", vwap_style)):
                envconfig.set_value(envconfig.ENV_FILE, f"LEVELS_{key}", value)
            saved = f"guardada en {envconfig.ENV_FILE.name}"
        except OSError as exc:
            saved = f"no se pudo guardar ({exc})"
        self.chart.set_ma_show(show)
        self._refresh_sma_tip()
        self.log(f"levels: {SHOW_NAMES[show]} - SMA de {period} periodos, {style}, {color}; VWAP {vwap_style}, {vwap_color} ({saved})",
                 tone="info")
        self.bus.publish("levels.sma", {"period": period, "color": color, "style": style, "show": show,
                                        "vwap_color": vwap_color, "vwap_style": vwap_style}, source="ui")

    # -- utilidades -----------------------------------------------------------------------------
    def _sync_top_heights(self) -> None:
        """Quotes, con la altura justa para sus tarjetas: el resto va al gráfico."""
        self.markets_panel.setFixedHeight(self.markets_panel.sizeHint().height())

    def log(self, message: str, detail: str | None = None, tone: str | None = None) -> None:
        self.log_view.add(message, detail, tone)

    def log_once(self, kind: str, key, message: str, detail: str | None = None, tone: str | None = None) -> None:
        """Anota el evento solo si cambia respecto al último de su tipo (las skills recalculan a menudo)."""
        if self._logged.get(kind) == key:
            return
        self._logged[kind] = key
        self.log(message, detail, tone)

    def _bar_time(self, x) -> str:
        """Hora de Nueva York de la vela `x` del gráfico actual."""
        df = self.candles
        if x is None or df is None or not 0 <= int(x) < len(df):
            return "-"
        return f"{self._ny(df['ts'].iloc[int(x)]):%d/%m %H:%M} NY"

    ENIGMA_NAMES = {"semana": "Semana", "dia": "Día", "sesion": "Sesión", "cuarto": "Cuarto 90m", "micro": "Micro"}

    def _select_enigma_mode(self, mode: str) -> None:
        """Semana → Cuarto usa velas de 5m y Día → Micro velas de 1m: se cambia el timeframe y se avisa a la skill."""
        from ..skills.enigma369.cuartos import MODE_TIMEFRAMES
        self.bus.publish("enigma369.mode", {"mode": mode}, source="ui")
        wanted = MODE_TIMEFRAMES[mode]
        if self.current_tf() != wanted:
            for btn in self.tf_group.buttons():
                if btn.property("tf") == wanted:
                    btn.click()
                    break

    def _on_enigma(self, p: dict) -> None:
        if p["symbol"] != self.charted_symbol or p["timeframe"] != self.current_tf():
            return                                      # llega tarde: ya se está viendo otro gráfico
        self._enigma_last = p
        self._paint_enigma()
        self.enigma.set_data(p, self.ENIGMA_NAMES)

    def _paint_enigma(self) -> None:
        """Zonas verticales de los cuartos en el gráfico, solo con el botón Cuartos activo (o en perfiles sin ese botón)."""
        p = self._enigma_last
        shown = p is not None and p.get("available") and (self.quarters_btn.isChecked() or self.strategy not in QUARTER_PROFILES)
        if not shown:
            self.chart.set_enigma([])
            return
        self.chart.set_enigma(p.get("areas", []), p.get("quarter_lines"), p.get("triples"), p.get("windows"))

    def current_tf(self) -> str:
        btn = self.tf_group.checkedButton()
        return btn.property("tf") if btn else DEFAULT_TIMEFRAME

    def _set_status(self, text: str, state: str) -> None:
        self.status.setText(text)
        self.status.setProperty("state", state)
        repolish(self.status)

    def _set_busy(self, busy: bool, message: str = "") -> None:
        self._busy = busy
        for b in self.tf_group.buttons():
            b.setEnabled(not busy)
        self.recalc_btn.setEnabled(not busy and self.candles is not None)
        if busy:
            self.progress.setRange(0, 0)
        else:
            self.progress.setRange(0, 1)
            self.progress.setValue(0)
        self.progress_label.setText(message)

    # -- acciones del usuario: publican en el bus --------------------------------------------
    def start(self) -> None:
        self.manager.start()
        self.load_candles()

    def _match_symbol(self, name: str) -> str | None:
        """Nombre exacto del mercado en el panel (sin distinguir mayúsculas), o None si no está."""
        wanted = name.strip().lower()
        return next((s for s in self.watchlist if s.lower() == wanted), None)

    def _on_market_clicked(self, symbol: str) -> None:
        """Pinchar un mercado del panel carga su gráfico."""
        if self._busy:
            return
        self.current_symbol = self._match_symbol(symbol) or symbol
        self.load_candles()

    def load_candles(self) -> None:
        if self._busy:
            return
        symbol = self.current_symbol
        if not symbol:
            self.log("No hay mercados en el panel Quotes: añade alguno con el botón Editar.")
            return
        tf = self.current_tf()
        self._set_busy(True, "Conectando…" if not self.connected else f"Cargando {symbol} {display_label(tf)}…")
        if not self.connected:
            self._set_status("Conectando…", "busy")
        self.markets.set_selected(symbol)
        self.error_banner.hide()
        self.status.setToolTip("")
        self.log(f"ui -> feed: cargar {symbol} {display_label(tf)}")
        self.bus.publish("feed.load", {"symbol": symbol, "timeframe": tf}, source="ui")

    def _probe_trade(self, direction) -> None:
        self._probe_id += 1
        self.bus.publish("trade.request", {"request_id": f"ui-{self._probe_id}", "direction": direction}, source="ui")

    def closeEvent(self, event) -> None:
        self.manager.stop()
        super().closeEvent(event)

    # -- lista de mercados ------------------------------------------------------------------------
    def edit_watchlist(self) -> None:
        dialog = WatchlistDialog(self, self.all_symbols, self.watchlist)
        if dialog.exec():
            self.set_watchlist(dialog.symbols)

    def set_watchlist(self, symbols: list[str]) -> None:
        """Cambia los mercados mostrados, avisa a la skill Quotes y guarda la elección."""
        symbols = settings.clean_symbols(symbols)
        self.watchlist = symbols
        self.markets.set_symbols(symbols)
        self._sync_top_heights()
        kept = self._match_symbol(self.current_symbol)
        self.current_symbol = kept or (symbols[0] if symbols else "")
        self.markets.set_selected(self.current_symbol)
        try:
            settings.save_watchlist(symbols, profile=self.profile_name)      # cada perfil, su lista
        except OSError as exc:
            self.log(f"No se pudo guardar la lista de mercados: {exc}")
        self.log(f"mercados: {', '.join(symbols) or 'ninguno'}")
        self.bus.publish("watchlist.changed", {"symbols": symbols}, source="ui")
        if kept is None and symbols and self.connected:
            self.log(f"El gráfico mostraba {self.charted_symbol or 'otro mercado'}, que ya no está en la lista: "
                     f"se carga {self.current_symbol}.")
            self.load_candles()

    # -- estadísticas -----------------------------------------------------------------------------
    def _stats_shown(self) -> bool:
        return self.stats_dialog is not None and self.stats_dialog.isVisible()

    def toggle_stats(self, show: bool, anchor: QWidget | None = None) -> None:
        """El botón Forwardtest (o el bloque Operaciones de la cabecera) abre la ventana flotante y, pulsado otra vez, la
        cierra. El botón refleja siempre si está abierta. Desde Operaciones se abre con el periodo «Hoy»; desde el botón
        Forwardtest, con «Todo»."""
        if self.stats_btn.isChecked() != show:
            self.stats_btn.blockSignals(True)
            self.stats_btn.setChecked(show)
            self.stats_btn.blockSignals(False)
        if not show:
            if self.stats_dialog is not None:
                self.stats_dialog.hide()
            return
        if self.stats_dialog is None:
            self.stats_dialog = StatsDialog(self, self.stats, lambda ts: self._ny(ts), lambda: list(self.watchlist),
                                            months=lambda: self.stats_journal.months() if self.stats_journal else [],
                                            load_month=self._load_stats_month)
            self.stats_dialog.set_challenge_marks(((self.virtual or {}).get("challenge") or {}).get("marks") or [])
            self.stats_dialog.hidden.connect(lambda: self.stats_btn.setChecked(False))
            self.stats_dialog.reset_requested.connect(lambda: self.bus.publish("stats.reset", {}, source="ui"))
            self.stats_dialog.market_clicked.connect(self._on_market_clicked)    # el mercado pinchado pasa al gráfico
        # Operaciones (cabecera): lo del día en curso; botón Forwardtest: todo lo que hay en el diario, en vivo
        if self.stats_dialog.month:
            self.stats_dialog.set_month(None)
        self.stats_dialog.set_window(0 if anchor is self.stat_trades else None)
        self.stats_dialog.popup_at(anchor or self.stats_btn)

    def _refresh_stats(self) -> None:
        if self.stats_dialog is not None:
            self.stats_dialog.stats = self.stats
            if self.stats_dialog.isVisible():
                self.stats_dialog.refresh()

    def _load_stats_month(self, month: str) -> TradeStats | None:
        """Un mes guardado del diario del forwardtest (lo lee la interfaz: la skill sigue con lo suyo)."""
        if self.stats_journal is None:
            return None
        try:
            return self.stats_journal.load_month(month)
        except OSError as exc:
            self.log(f"stats: no se pudo leer el diario de {month}: {exc}", tone="warn")
            return None

    def _on_stats_session(self, p: dict) -> None:
        """La skill Stats publica una copia de las cifras del forwardtest cada vez que cambian."""
        self.stats = p["stats"]
        self._paint_trades()
        self._apply_crts()                                       # y los CRT que el bot operó en directo
        changed = False
        for t in self.stats.trades:                              # el GO de lo que el bot ya operó vale aunque se reinicie la app:
            o = t.order                                          # si no, el gráfico lo marcaría NO GO «posición abierta»
            if o.tbr_zone:
                key = (o.symbol, o.tbr_zone, o.tbr_day.isoformat(), o.direction)
                if self._decisions.get(key, ("",))[0] != "GO":
                    self._decisions[key] = ("GO", short_reason(o.reason))
                    self._decision_text[key] = o.reason
                    changed = True
        if changed:                                              # redibujar solo si hay un GO nuevo: durante el replay llegan muchas copias
            self._apply_fibs()
        if self.strategy == "calendario":
            self._apply_fibs()                                   # sus operaciones en directo salen en el gráfico
        if p.get("folder") and (self.stats_journal is None or str(self.stats_journal.folder) != p["folder"]):
            self.stats_journal = Journal(p["folder"])
        self._refresh_stats()

    def _on_stats_backtest(self, p: dict) -> None:
        self.backtest, self.backtest_error = p["backtest"], p.get("error", "")
        if self.backtest_error:
            self.log(f"stats: {self.backtest_error}", tone="warn")
        elif self.backtest is not None:
            self.log(f"stats: backtest cargado ({', '.join(g.name for g in self.backtest.groups)})")
        if self.strategy == "calendario":
            self._apply_fibs()                                   # las entradas del gráfico salen de este backtest
        self._apply_crts()                                       # y los CRT del perfil CRT
        if self.backtest_dialog is not None:
            self.backtest_dialog.set_backtest(self.backtest, self.backtest_error)

    def toggle_backtest(self, show: bool) -> None:
        """El botón Backtest abre la ventana flotante y, pulsado otra vez, la cierra."""
        if not show:
            if self.backtest_dialog is not None:
                self.backtest_dialog.hide()
            return
        if self.backtest_dialog is None:
            self.backtest_dialog = BacktestDialog(self, self.backtest, self.backtest_error)
            self.backtest_dialog.challenge_sim = self._challenge_sim()
            self.backtest_dialog.hidden.connect(lambda: self.backtest_btn.setChecked(False))
            self.backtest_dialog.reload_requested.connect(lambda: self.bus.publish("stats.reload", {}, source="ui"))
            if self.backtest is not None and self.backtest.groups_of(self.strategy):     # un perfil con backtest propio (Enigma369) abre el suyo
                self.backtest_dialog.set_profile(self.strategy)
        self.backtest_dialog.popup_at(self.backtest_btn)

    # -- tema -------------------------------------------------------------------------------------
    def open_theme_editor(self) -> None:
        dialog = ThemeDialog(self, self.theme_name, theme.current(), self.apply_theme)
        dialog.exec()

    def apply_theme(self, name: str, palette) -> None:
        """Aplica una paleta a toda la interfaz sin reiniciar."""
        self.theme_name = name
        theme.apply(palette)
        QApplication.instance().setStyleSheet(theme.stylesheet())
        self.chart.apply_theme()
        self.bias_hist.style()
        self.enigma.style()
        self.sma_cfg_btn.setIcon(gear_icon(theme.TEXT))
        self._refresh_rules_link()
        self.rules_list.refresh()
        self.ring.update()
        if self.ring.selected in self.manager.skills:
            self._show_skill(self.ring.selected)
        self._refresh_stats()
        if self.backtest_dialog is not None:
            self.backtest_dialog.refresh()

    # -- eventos que llegan de las skills (hilo de la interfaz) -----------------------------------
    def _on_capture_request(self, p: dict) -> None:
        """La skill Telegram pide una captura de la ventana (/captura por Telegram): se dibuja aquí, en el hilo de la interfaz."""
        if p.get("enigma"):                          # /enigma369_1m y /enigma369_5m: gráfico propio con sus zonas, no la ventana
            from .enigma_shot import render
            try:
                png = render(p)
            except Exception as exc:  # noqa: BLE001 - la imagen no puede tumbar la interfaz
                self.log(f"telegram: no se pudo dibujar Enigma369 ({exc})", tone="warn")
                png = b""
            self.bus.publish("telegram.capture", {"request_id": p.get("request_id"), "png": png}, source="ui")
            return
        from PySide6.QtCore import QBuffer, QByteArray, QIODevice
        data = QByteArray()
        buffer = QBuffer(data)
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        ok = self.grab().save(buffer, "PNG")
        self.bus.publish("telegram.capture", {"request_id": p.get("request_id"), "png": bytes(data) if ok else b""}, source="ui")

    def _on_event(self, event: Event) -> None:
        if event.payload.get("background") and event.topic in CHART_TOPICS:
            return                                  # barrido de la watchlist en segundo plano: no mueve el gráfico
        handler = self._handlers.get(event.topic)
        if handler:
            handler(event.payload)

    def _set_connected_status(self) -> None:
        """Verde «Conectado»; en rojo «Desconectado» si el perfil opera de verdad y MT5 no acepta sus órdenes (Algo Trading apagado...)."""
        if self.trade_block:
            self._set_status("Desconectado", "error")
            self.status.setToolTip(f"MT5 no acepta las órdenes del bot: {self.trade_block}.\n"
                                   "Las señales no se envían hasta que se corrija (en MT5: botón Algo Trading).")
        else:
            self._set_status("Conectado", "ok")
            self.status.setToolTip("")

    def _on_connected(self, p: dict) -> None:
        self.connected = True
        self._set_connected_status()
        self.account.setText(" ".join(p["info"].split()[:2]))   # «PUPRIME DEMO»: el broker y el tipo; cuenta y saldo, en el tooltip
        self.account.setToolTip(p["info"])
        self.account.show()
        self.log(f"feed: conectado - {p['info']}")
        equivalents = p.get("equivalents") or {}
        found = [f"{ours} → {theirs}" for ours, theirs in equivalents.items() if theirs]
        if found:
            self.log(f"feed: en este broker se leen {', '.join(found)}", tone="info")
        missing = [ours for ours, theirs in equivalents.items() if not theirs]
        if missing:
            self.log(f"feed: este broker no tiene {', '.join(missing)} ni un equivalente. Cámbialos en «Editar» de Quotes "
                     "o indica su nombre en MT5_<PERFIL>_SYMBOLS del .env de cuentas.", tone="warn")
        self.all_symbols = p.get("all_symbols", [])

    def _on_progress(self, p: dict) -> None:
        self.progress_label.setText(f"{miles(p['count'])} velas cargadas…")

    def _on_failed(self, p: dict) -> None:
        self.log(f"feed: error - {p['error']}")
        self._set_status("Error de conexión" if p["stage"] == "connect" else "Error al cargar", "error")
        self.status.setToolTip(p["error"])
        what = (f"No se pudieron cargar las velas de {p['symbol']}." if p.get("symbol")
                else "No se pudo conectar con MT5.")
        self.error_banner.setText(f"<b>{what}</b><br>{p['error']}<br>"
                                  f"<span style='color:{theme.MUTED}'>{explain_error(p['error'])}</span>")
        self.error_banner.show()
        self._set_busy(False)

    def _on_candles(self, p: dict) -> None:
        df, symbol, tf = p["df"], p["symbol"], p["timeframe"]
        self.charted_symbol = symbol
        if not p.get("refresh"):
            self.bias_hist.select(None)                              # otro activo o timeframe: se pierde la vela marcada
            self.chart.set_marker(None)
            self._hist_data = None
        self.error_banner.hide()
        if self.connected:
            self._set_connected_status()
        refresh = bool(p.get("refresh")) and self.candles is not None
        self.candles = df
        self.chart.set_candles(df, keep_view=refresh)
        if symbol != getattr(self, "_fib_symbol", symbol):
            self._fibs, self._positions = [], []                 # otro activo: se olvidan los dibujos anteriores
        self._fib_symbol = symbol
        self._apply_fibs()
        self._apply_crts()
        self.chart.set_ny_shift(self.ny_shift)
        self.chart_panel.title.setText(f"{symbol}  {display_label(tf)}")
        self._update_chart_stats()
        first, last = self._ny(df["ts"].iloc[0]), self._ny(df["ts"].iloc[-1])
        if refresh and p.get("reason") == "live":
            pass                                             # vela nueva en directo: se ve en el gráfico, sin llenar el registro
        elif refresh:
            self.log(f"feed: velas de {symbol} {display_label(tf)} actualizadas (última {last:%d/%m %H:%M} NY) "
                     f"en {p['seconds']:.1f}s")
        else:
            self.log(f"feed: {miles(len(df))} velas de {symbol} {display_label(tf)} "
                     f"({first:%Y-%m-%d} a {last:%Y-%m-%d %H:%M} NY) en {p['seconds']:.1f}s")
        self._set_busy(False)
        if not self._first_done:
            self._first_done = True
            self.first_loaded.emit()

    def _ny(self, server_ts) -> datetime:
        """Hora de Nueva York de una marca de tiempo del servidor (sin zona, para mostrar)."""
        return datetime.fromtimestamp(int(server_ts) - self.ny_shift, tz=timezone.utc).replace(tzinfo=None)

    def _update_chart_stats(self) -> None:
        df = self.candles
        if df is None or not len(df):
            return
        first, last = self._ny(df["ts"].iloc[0]), self._ny(df["ts"].iloc[-1])
        zone = "hora de Nueva York (estimada)" if self.ny_estimated else "hora de Nueva York"
        self.chart_stats.setText(f"{miles(len(df))} velas  -  desde {fecha_corta(first)}  -  "
                                 f"última {fecha_hora(last)}  -  {zone}")

    def _on_quotes(self, p: dict) -> None:
        if trading_day(_ny_today()) != self._trades_day:
            self._paint_trades()                                # empieza otro día (NY): la tarjeta Operaciones vuelve a cero
        quotes, account = p["quotes"], p["account"]
        shift, estimated = server_minus_ny(p.get("server_offset"))
        if (shift, estimated) != (self.ny_shift, self.ny_estimated):
            self.ny_shift, self.ny_estimated = shift, estimated     # desfase medido: el eje pasa a hora exacta
            self.chart.set_ny_shift(shift)
            self._update_chart_stats()
        self.markets.set_quotes(quotes)
        self.last_quotes = {str(k).lower(): q for k, q in quotes.items() if q}
        live = [q for q in quotes.values() if q]
        if live:
            freshest = max(q.ts for q in live)
            self._show_last_tick(freshest, p.get("server_offset"), p.get("offset_source"))
        self._apply_account(account)

    def _show_last_tick(self, server_ts: int, offset: int | None, source: str | None) -> None:
        """Hora del último tick en Nueva York (la de los mercados americanos)."""
        ny, estimated = ny_from_server(server_ts, offset)
        server_clock = datetime.fromtimestamp(server_ts, tz=timezone.utc).strftime("%H:%M:%S")
        if estimated:
            sub, how = "Nueva York (estimada)", "Desfase del servidor aún sin medir: se asume servidor = Nueva York + 7 h."
        else:
            sub, how = f"Nueva York ({ny.tzname()})", f"Desfase del servidor {format_offset(offset)} ({source})."
        self.stat_tick.set_value(ny.strftime("%H:%M:%S"), sub)
        self.stat_tick.setToolTip(f"Último tick en hora de Nueva York.\nHora del servidor del broker: {server_clock}.\n{how}")

    def _apply_account(self, account: AccountSnapshot | None) -> None:
        if self.virtual and self.virtual.get("started"):
            self._paint_virtual()                      # el saldo es el virtual del perfil; solo cambia el flotante
            return
        if account is None:
            return
        self.stat_balance.set_value(f"{account.balance:,.2f}", f"{account.currency}  -  equity {account.equity:,.2f}")
        pct = account.profit / account.balance * 100 if account.balance else 0.0
        color = theme.BULL if account.profit > 0 else theme.BEAR if account.profit < 0 else None
        self.stat_pnl.set_value(f"{account.profit:+,.2f}", f"{pct:+.2f}% del saldo", color)

    def _challenge_sim(self) -> dict | None:
        """Las reglas del challenge del perfil (si opera de verdad) para simularlo sobre el backtest."""
        c = self.challenge_rules or {}
        return {"rules": c["rules"], "risk_pct": (self.virtual or {}).get("risk_pct") or 1.0} if c.get("rules") else None

    def _on_setup_account(self, p: dict) -> None:
        self.virtual = p
        marks = (p.get("challenge") or {}).get("marks") or []
        self.challenge_rules = p.get("challenge")
        if self.backtest_dialog is not None and self.backtest_dialog.challenge_sim != (sim := self._challenge_sim()):
            self.backtest_dialog.challenge_sim = sim
            if self.backtest_dialog.isVisible():
                self.backtest_dialog.refresh()
        if self.stats_dialog is not None:
            self.stats_dialog.set_challenge_marks(marks)
        if p.get("started"):
            self._paint_virtual()

    def floating(self) -> float | None:
        """P&L flotante de las posiciones simuladas abiertas con la última cotización (None si no hay ninguna)."""
        v = self.virtual or {}
        if not v.get("open"):
            return None
        total = 0.0
        for pos in v["open"]:
            q = self.last_quotes.get(str(pos["symbol"]).lower())
            dist = abs(pos["price"] - pos["stop"]) if pos.get("stop") is not None else 0
            if q is None or dist <= 0:
                continue                                # sin cotización (no está en el panel Quotes): no suma
            long = pos["direction"] == "long"
            exit_price = q.bid if long else q.ask
            total += (1 if long else -1) * (exit_price - pos["price"]) / dist * v["risk_amount"]
        return total

    def _paint_virtual(self) -> None:
        v = self.virtual
        balance, initial, cur = v["balance"], v["initial"] or 0.0, v.get("currency") or ""
        flt = self.floating()
        equity = f"equity {balance + (flt or 0):,.2f}"
        self.stat_balance.set_value(f"{balance:,.2f}", f"{cur}  -  {equity}" if cur else equity)
        if v.get("recovered"):                          # perfil que opera de verdad con operaciones recuperadas (no están en MT5)
            self.stat_balance.setToolTip(f"Saldo del Forwardtest: el real de MT5 ({v['real_balance']:,.2f}) más las operaciones "
                                         f"recuperadas con el equipo suspendido ({v['recovered']:+,.2f}), que no están en MT5.")
        if flt is None:
            self.stat_pnl.set_value(f"{0:+,.2f}", "sin posiciones abiertas")
        else:
            color = theme.BULL if flt > 0 else theme.BEAR if flt < 0 else None
            self.stat_pnl.set_value(f"{flt:+,.2f}", f"{flt / balance * 100 if balance else 0:+.2f}% del saldo", color)
        diff = balance - initial
        pct = diff / initial * 100 if initial else 0.0
        color = theme.BULL if diff > 0 else theme.BEAR if diff < 0 else None
        self.stat_result.set_value(f"{pct:+.2f}%", f"{diff:+,.2f}  -  capital inicial {initial:,.0f}", color)
        self._paint_trades()
        self._paint_challenge(v.get("challenge"), balance)

    def _paint_challenge(self, c: dict | None, balance: float) -> None:
        """Tarjeta Challenge: fase, estado, objetivo y equity mínimo de la fase; las reglas de todas las fases, en el tooltip."""
        shown = bool(c and c.get("start"))
        self.stat_challenge.setVisible(shown)
        self._challenge_divider.setVisible(shown)
        if not shown:
            return
        status, phase, phases = c.get("status"), c["phase"], c["phases"]
        if status == "congelado":
            until = str(c.get("frozen_until") or "")
            when = f"{until[8:10]}/{until[5:7]} {until[11:16]}" if len(until) >= 16 else "mañana 00:00"
            nxt = c.get("next_phase") or phase + 1
            if c.get("reason") == "drawdown":
                value, sub, color = "Drawdown", f"congelada · vuelve a la fase 1 el {when}", theme.BEAR
            else:
                value, sub, color = f"Fase {phase} superada", f"congelada · fase {nxt} el {when}", theme.BULL
        elif status == "suspendido":
            value, sub, color = "Suspendido", f"drawdown máximo en la fase {phase}", theme.BEAR
        elif status == "superado":
            value, sub, color = "Superado", f"{phases} fases", theme.BULL
        else:
            left = c["target"] - balance
            value = f"Fase {phase} de {phases}" + (f" · intento {c['attempt']}" if (c.get("attempt") or 1) > 1 else "")
            sub = f"objetivo {c['target']:,.0f} (faltan {max(left, 0):,.0f}) · mín. {c['floor']:,.0f}"
            color = None
        self.stat_challenge.set_value(value, sub, color)
        rules = "\n".join(f"  Fase {r['phase']}: objetivo +{r['target_pct']:g} %, drawdown máximo -{r['max_dd_pct']:g} %"
                          + ("   <- ahora" if r["phase"] == phase and status in ("en curso", "congelado") else "")
                          for r in c.get("rules") or [])
        self.stat_challenge.setToolTip(
            "Challenge simulado sobre la cuenta real (como el de una empresa de fondeo):\n" + rules + "\n\n"
            "Cada fase empieza con el saldo de ese momento. Al llegar al objetivo, el bot cierra lo abierto y congela la cuenta "
            "el resto del día; la fase siguiente empieza a las 00:00. Si el equity cae al drawdown máximo (en cualquier fase), "
            "el bot cierra lo abierto, congela la cuenta el resto del día y a las 00:00 vuelve a empezar en la fase 1.\n\n"
            f"Fase {phase}: inicio {c['start']:,.2f}, objetivo {c['target']:,.2f}, equity mínimo {c['floor']:,.2f}."
            + (f"\nIncluye {c['adjustment']:+,.2f} de operaciones recuperadas (no están en MT5)." if c.get("adjustment") else ""))

    def _paint_trades(self) -> None:
        """Tarjeta Operaciones: las del Forwardtest con entrada hoy (fecha de Nueva York), igual que la ventana con «Hoy»:
        ganadas (G), perdidas (P), en breakeven (B: 0 R), cerradas por tiempo (T) y las que siguen abiertas."""
        today = trading_day(_ny_today())
        self._trades_day = today
        stats = self.stats if getattr(self, "stats", None) is not None else TradeStats()   # aún sin la skill Stats
        open_trades: dict[str, list[str]] = {}                  # mercados con operación abierta: se marcan en Quotes
        for t in stats.open:
            open_trades.setdefault(t.order.symbol.lower(), []).append(t.order.direction)
        if hasattr(self, "markets"):
            self.markets.set_trades(open_trades)
        s = stats.only(lambda t: bool(t.order.entry_ts) and trading_day(self._ny(t.order.entry_ts)) == today,
                            lambda x: bool(x.ts) and trading_day(self._ny(x.ts)) == today)
        timed = s.by_time                                       # cerradas por tiempo (T): aparte, ganen o pierdan algo
        plain = [t for t in s.done if t.closed.result != "tiempo"]
        wins, losses, be = (sum(1 for t in plain if cond(t.r)) for cond in (lambda r: r > 0, lambda r: r < 0, lambda r: r == 0))
        opened = len(s.open)
        dot = '<span style="color:{};">●</span>'
        hollow = '<span style="color:{};">○</span>'                  # bola transparente: las NO GO de Cortex (NG)
        self.stat_trades.value.setText(f"{dot.format(theme.BULL)} {wins} G&nbsp;&nbsp;{dot.format(theme.BEAR)} {losses} P"
                                       f"&nbsp;&nbsp;{dot.format(BE_GREY)} {be} B"
                                       f"&nbsp;&nbsp;{dot.format(theme.WARN)} {timed} T"
                                       f"&nbsp;&nbsp;{hollow.format(theme.MUTED)} {s.nogo} NG")
        n = wins + losses + be + timed
        parts = [f"{n} cerrada{'s' if n != 1 else ''}"] if n else []
        if opened:
            parts.append(f"{opened} abierta{'s' if opened != 1 else ''}")
        text = (" · ".join(parts) + " hoy") if parts else "ninguna hoy"
        if n:
            text += f" · {s.total_r:+.2f} R"
        tip = (f"Operaciones del Forwardtest con entrada hoy (día de trading del {today:%d/%m/%Y}: desde las 20:00 NY del día anterior, inicio de Asia): ganadas (G), "
               "perdidas (P), en breakeven (B: 0 R) y cerradas por tiempo (T: sin tocar stop ni objetivo), más las que siguen abiertas.\nPulsa para abrir o cerrar el "
               "Forwardtest con el día en curso; el botón Forwardtest lo abre con todo el diario.")
        reached = [f"{name}: {avg:.2f} R" for result, name in (("stop", "stops"), ("breakeven", "breakeven"), ("tiempo", "por tiempo"))
                   if (avg := s.avg_max_r(result)) is not None]
        if reached:                                             # hasta dónde llegaron antes de cerrar sin ganar
            tip += "\nMáximo a favor medio de hoy antes de cerrar (" + ", ".join(reached) + ")."
        v = self.virtual or {}
        if v.get("pending"):
            at = f" a las {self._ny(v['next_at']):%H:%M}" if v.get("next_at") else ""
            tip += (f"\nSaldo del perfil: {v['pending']} cerrada{'s' if v['pending'] != 1 else ''} esperando a consolidar; "
                    f"la próxima{at} (NY).")
        self.stat_trades.sub.setText(text)
        self.stat_trades.setToolTip(tip)

    def _on_profile_chosen(self, index: int) -> None:
        name = self.profile_box.itemData(index)
        current = max(0, self.profile_box.findData(self.profile_name))
        if name == self.profile_name or self.switch_profile is None:
            self.profile_box.setCurrentIndex(current)
            return
        shown = self.profile_box.itemText(index)
        answer = QMessageBox.question(self, "Cambiar de perfil",
                                      f"El bot se volverá a arrancar con el perfil {shown}: su cuenta, su saldo virtual y "
                                      "sus posiciones simuladas. Lo del perfil actual queda guardado.\n\n¿Cambiar?")
        if answer != QMessageBox.Yes:
            self.profile_box.setCurrentIndex(current)
            return
        self.log(f"perfil: cambiando a {shown}; el bot se vuelve a arrancar")
        self.switch_profile(name)

    def _on_bias(self, p: dict) -> None:
        result: BiasResult = p["result"]
        self.bias_card.set_result(result)
        self._live_result = result
        self._refresh_rules_view()
        # Los niveles del día (apertura, máximo y mínimo previos) los pinta ahora la skill levels con sus botones.
        tone = "go" if result.bias.value == "Bullish" else "nogo" if result.bias.value == "Bearish" else None
        reason = p.get("reason") or "carga de velas"
        lines = [f"Sesgo: {result.bias.value}   ({p.get('symbol', '')}, día {result.day})",
                 f"Motivo del cálculo: {reason}",
                 f"Puntuación: {result.score:+g}  (Bullish con +{result.min_score:g} o más, "
                 f"Bearish con -{result.min_score:g} o menos)", "", "Reglas (voto, peso y puntos):"]
        marks = {1: "▲ alcista", -1: "▼ bajista", 0: "– sin voto"}
        for v in result.votes:
            lines.append(f"  {marks[v.vote]:<11} peso {v.weight * v.vote if v.vote else v.weight:+g}: {v.points:+g}   {v.rule}: {v.detail}")
        if result.levels:
            lines += ["", "Niveles: " + ", ".join(f"{k} {fmt_price(val)}" for k, val in result.levels.items())]
        self.log(f"bias: {result.bias.value} ({p.get('symbol', '')}, puntuación {result.score:+g}) - {reason}",
                 "\n".join(lines), tone)

    def _on_tbr(self, p: dict) -> None:
        if p["symbol"] != self.charted_symbol or p["timeframe"] != self.current_tf():
            return                                      # llega tarde: ya se está viendo otro gráfico
        self.chart.set_tbr(p["sessions"], p["opacity"], p.get("line_opacity"))
        zones = ", ".join(f"{z.name} {z.hours}" for z in p["zones"])
        if p["available"]:
            tip = (f"Zonas TBR en hora de Nueva York: {zones}.\n"
                   "Cajas del Low al High; sus niveles High, Low y 50 % (punteado) siguen hasta que una vela los toma.")
            if p["estimated"]:
                tip += "\nDesfase del servidor aún sin medir: se asume servidor = Nueva York + 7 h."
        else:
            top = max((t for t in TIMEFRAMES if TIMEFRAMES[t] <= p["max_tf"]), key=TIMEFRAMES.get, default=None)
            tip = (f"Las zonas TBR solo se dibujan hasta {display_label(top) if top else '—'} "
                   f"(TBR_MAX_TF_MINUTES): con velas más grandes no caben.")
        self.tbr_btn.setEnabled(p["available"])
        self.tbr_btn.setToolTip(tip)
        self._log_tbr(p)

    def _log_tbr(self, p: dict) -> None:
        sessions = [s for s in p["sessions"] if s.complete]
        intact = [(s, lv) for s in sessions for lv in s.levels if lv.kind in ("high", "low") and not lv.taken]
        key = (p["symbol"], p["timeframe"], p["available"], len(p["sessions"]), len(intact))
        if not p["available"]:
            self.log_once("tbr", key, f"tbr: sin zonas en {display_label(p['timeframe'])} (solo hasta "
                                      f"TBR_MAX_TF_MINUTES={p['max_tf']} min)")
            return
        lines = [f"Zonas TBR de {p['symbol']} {display_label(p['timeframe'])} (hora de NY):", ""]
        for s in p["sessions"][-10:]:
            state = "en curso" if not s.complete else ", ".join(
                f"{lv.kind.upper()} {fmt_price(lv.price)} {'tomado ' + self._bar_time(lv.x1) if lv.taken else 'intacto'}"
                for lv in s.levels if lv.kind in ("high", "low"))
            lines.append(f"  {s.day:%d/%m} {s.zone.name:<7} {s.zone.hours}  H {fmt_price(s.high)}  "
                         f"L {fmt_price(s.low)}  -  {state}")
        lines += ["", "Liquidez aún sin tomar (posibles objetivos o zonas de setup):"]
        lines += [f"  {lv.kind.upper()} de {s.zone.name} {s.day:%d/%m}: {fmt_price(lv.price)}" for s, lv in intact[-12:]]
        self.log_once("tbr", key, f"tbr: {len(p['sessions'])} zonas en {p['symbol']} "
                                  f"{display_label(p['timeframe'])}, {len(intact)} niveles High/Low aún sin tomar",
                      "\n".join(lines))

    def _on_day_levels(self, p: dict) -> None:
        if p["symbol"] != self.charted_symbol or p["timeframe"] != self.current_tf():
            return
        self.chart.set_day_levels(p["lines"], p["days"], p["colors"])
        vwap_color, vwap_style = p["colors"].get("vwap", DEFAULT_COLORS["VWAP"]), p.get("vwap_style", "normal")
        self._sma_cfg = (p["sma_period"], p["colors"]["sma"], p["sma_style"], p.get("sma_show", self._sma_cfg[3]),
                         vwap_color, vwap_style)
        self.chart.set_ma_show(self._sma_cfg[3])
        self.chart.set_sma(p["sma"], p["colors"]["sma"], p["sma_style"])
        self.chart.set_vwap(p.get("vwap"), p.get("vwap_breaks", ()), vwap_color, vwap_style)
        self._refresh_sma_tip()
        for btn in self.level_btns.values():
            btn.setEnabled(p["available"])
            btn.setToolTip(btn.property("tip") if p["available"] else
                           "Los niveles del día no se dibujan con velas diarias o semanales (LEVELS_MAX_TF_MINUTES).")
        if not p["available"]:
            return
        today: dict[str, float] = {}
        for line in sorted(p["lines"], key=lambda ln: ln.x0):       # el último de cada tipo es el del día en curso
            today[line.kind] = line.price
        start = p["day_start"]
        kind = "índice USA" if p.get("us_index") else "resto de mercados"
        names = {"tdo": "TDO", "midnight": "Midnight", "pdh": "PDH", "pdl": "PDL", "lwh": "LWH", "lwl": "LWL"}
        levels = ", ".join(f"{names[k]} {fmt_price(v)}" for k, v in today.items() if k in names)
        self.log_once("levels", (p["symbol"], p["timeframe"], start, tuple(sorted(today.items()))),
                      f"levels: día de trading desde las {start // 60:02d}:{start % 60:02d} NY ({kind}) - "
                      f"{levels or 'sin niveles'}")

    # -- reglas de la vela marcada en el histograma ------------------------------------------------------------------
    def _select_bar(self, index) -> None:
        self.bias_hist.select(index)
        self.chart.set_marker(index)
        self._refresh_rules_view()

    def _historic_result(self, index: int) -> BiasResult | None:
        """El sesgo de la vela `index` reconstruido con los votos congelados de cada regla (sin precios: solo voto y peso)."""
        p = self._hist_data
        if p is None or not 0 <= index < len(p["scores"]):
            return None
        votes = tuple(RuleVote(title, int(p["votes"][index][k]), "Voto del bloque de esa vela (reconstruido del histórico)", weight)
                      for k, (title, weight) in enumerate(p["rules"]))
        score, minimum = float(p["scores"][index]), float(p["min_score"])
        lateral = bool(p.get("lateral") is not None and p["lateral"][index])
        bias = Bias.NO_BIAS if lateral else Bias.BULLISH if score >= minimum else Bias.BEARISH if score <= -minimum else Bias.NO_BIAS
        return BiasResult(bias, None, votes, {}, f"Vela del {self._bar_time(index)}", score, minimum, lateral)

    def _refresh_rules_view(self) -> None:
        """Panel de reglas: las de la vela marcada en el histograma o, si no hay ninguna, las de la vela actual."""
        index = self.bias_hist.selected if self.bias_hist.isVisibleTo(self) else None
        shown = self._historic_result(index) if index is not None else None
        tf = f"TF={display_label(self.current_tf())}"
        if shown is not None:
            self.rules_when.setText(f"  ·  {tf}  ·  {self._bar_time(index)}")
            self.rules_list.set_result(shown)
        else:
            self.rules_when.setText("  ·  Último setup CRT" if self.strategy == "crt" else f"  ·  {tf}  ·  Vela actual")
            self.rules_list.set_result(self._live_result)

    def _on_bias_weekly(self, p: dict) -> None:
        fc = p.get("forecast")
        self._weekly = (p["symbol"], fc) if fc is not None else None
        self.bias_card.set_weekly(p["symbol"], fc, p.get("error"))
        if self.week_panel is not None:
            self.week_panel.set_forecast(p["symbol"], fc, p.get("error"))
        if fc is None:
            self.log(f"bias: sin predicción semanal de {p['symbol']} - {p.get('error')}", tone="warn")
        else:
            self.log(f"bias: semana del {fc.week:%d/%m} en {p['symbol']} - {fc.headline} ({fc.sides}). {fc.reason}", tone="info")

    def open_week_sketch(self) -> None:
        """Dibujo de la vela semanal propuesta (enlace «Ver vela» de la tarjeta de Bias)."""
        if self._weekly is None:
            return
        from .semana_sketch import WeekSketchDialog
        WeekSketchDialog(self._weekly[1], self._weekly[0], self).exec()

    def _on_bias_history(self, p: dict) -> None:
        if p["symbol"] != self.charted_symbol or p["timeframe"] != self.current_tf():
            return
        self._hist_data = p
        self.bias_hist.set_scores(p["scores"], p["min_score"], p.get("lateral"))
        self._apply_fibs()                                              # el GO / NO GO de cada entrada depende de este sesgo
        self._refresh_rules_view()

    def _on_market_closed(self, p: dict) -> None:
        hour = p["when"].strftime("%H:%M")
        hhmm = lambda m: f"{m // 60:02d}:{m % 60:02d}"          # noqa: E731
        if p["weekly"]:
            self.log(f"mercados: cierre semanal a las {hour} NY - Forex y futuros de índices USA",
                     f"Cierre semanal (viernes {hour} NY): cierran Forex y los futuros de los índices americanos.\n"
                     f"Reabren el domingo: Forex a las {hhmm(p['reopen'])} NY y los índices a las {hhmm(p['index_reopen'])} NY.",
                     tone="warn")
        else:
            self.log(f"mercados: cierre de los futuros de índices USA a las {hour} NY",
                     f"Cierre diario de los futuros de los índices americanos ({hour} NY): reabren a las "
                     f"{hhmm(p['index_reopen'])} NY con un nuevo día de trading.\nForex sigue abierto: su día de trading "
                     f"empieza a las {hhmm(p['reopen'])} NY.", tone="warn")

    def _on_market_day(self, p: dict) -> None:
        """Cambio de día de trading: a las 18:00 NY en los índices americanos y a las 17:00 en el resto de activos."""
        from ..skills.levels.daylevels import is_us_index
        symbols = [s for s in self.watchlist if is_us_index(s, p["us_indices"]) == p["index"]]
        hour = p["when"].strftime("%H:%M")
        group = "índices USA" if p["index"] else "Forex, metales y resto"
        names = ", ".join(symbols) or "ninguno de tu lista de Quotes"
        self.log(f"mercados: nuevo día de trading ({p['day']}) a las {hour} NY - {group}",
                 f"Empieza el día de trading del {p['day']} para {group} ({hour} NY).\nActivos de tu lista: {names}.\n"
                 "Los niveles TDO, PDH/PDL y los separadores del gráfico se renuevan con este día.", tone="info")

    def _apply_fibs(self) -> None:
        """Pinta los fibonacci del activo del gráfico, buscando sus horas en las velas actuales (valen para cualquier timeframe)."""
        df = self.candles
        if df is None or not len(df):
            self.chart.set_fibs([])
            self.chart.set_positions([])
            return
        ts = df["ts"].to_numpy()
        n = len(ts)
        positions = []
        for f in sorted(self._positions, key=lambda f: f.x0_ts):
            x0 = int(np.searchsorted(ts, f.x0_ts, "left"))
            decision, reason = self._entry_decision(x0, f.direction)
            positions.append({"x0": x0, "x1": min(int(np.searchsorted(ts, f.x1_ts, "left")), n + 4),
                              "entry": f.levels["entrada"], "stop": f.levels["stop"], "target": f.levels["objetivo"], "target2": f.levels.get("objetivo2"),
                              "entry_x": (int(np.searchsorted(ts, int(f.levels["entrada_ts"]), "left")) if f.levels.get("entrada_ts") else None),
                              "direction": f.direction, "state": f.state, "label": f.label, "decision": decision,
                              "reason": reason, "session": (f.zone, f.day)})
        busy_until = -1                                         # una sola posición abierta: las que llegan antes de que cierre no entran
        used = set()                                            # y una misma sesión no puede dar dos trades
        for pos in positions:
            key = (self.charted_symbol, *pos["session"], pos["direction"])
            real = self._decisions.get(key)
            pos["why"] = self._decision_text.get(key, "")        # el motivo completo, para la ficha al pasar el ratón
            if real is not None:                                # lo que decidió Cortex (con todos los mercados): manda
                pos["decision"], pos["reason"] = real
                if real[0] == "GO":
                    busy_until = max(busy_until, pos["x1"])
                    used.add(pos["session"])
                continue
            if not pos["decision"]:
                continue
            if pos["x0"] < busy_until:
                pos["decision"], pos["reason"] = "NO GO", "posición abierta"
                pos["why"] = "Ya había una posición abierta: hasta que no cierra (stop, objetivo o tiempo) no se abre otra"
            elif pos["session"] in used:
                pos["decision"], pos["reason"] = "NO GO", "sesión ya operada"
                pos["why"] = "Esta sesión (la TBR) ya dio su trade: no puede dar otro"
            elif pos["decision"] == "GO":
                busy_until = pos["x1"]
                used.add(pos["session"])
        sessions: dict = {}                                     # una sola entrada por TBR en el gráfico: la que opera Cortex (GO)
        for pos in positions:                                   # o, si no opera ninguna, la primera; las demás no se dibujan
            sessions.setdefault(pos["session"], []).append(pos)
        shown = [next((p for p in group if p["decision"] == "GO"), group[0]) for group in sessions.values()]
        fibs = []
        for f in self._fibs:
            fib = {"x0": int(np.searchsorted(ts, f.x0_ts, "left")), "x1": min(int(np.searchsorted(ts, f.x1_ts, "left")), n + 4),
                   "levels": f.levels, "label": f.label, "state": f.state, "direction": f.direction, "target": getattr(f, "target", "")}
            if f.state == "entrada":                            # el fibo lleva el GO / NO GO de su entrada: así se ve cuál se opera
                pos = next((p for p in positions if p["label"] == f.label and p["direction"] == f.direction
                            and fib["x0"] <= p["x0"] <= fib["x1"]), None)
                if pos is not None and not any(pos is p for p in shown):
                    continue                                    # otra entrada de esa TBR ya ocupa su sitio
                if pos is not None and pos["decision"]:
                    fib["decision"], fib["reason"] = pos["decision"], pos["reason"]
            elif any(p["session"] == (f.zone, f.day) for p in shown):
                continue                                        # fibo en curso de una TBR que ya dio su entrada
            elif f.state in ("vencida", "invalidada"):          # sin entrada: NO GO «T» (plazo) o «I» (invalidado), atenuado
                tag = "T" if f.state == "vencida" else "I"
                fib["decision"], fib["reason"], fib["tag"] = "NO GO", tag, tag
                fib["why"] = self._decision_text.get((self.charted_symbol, f.zone, f.day, f.direction)) or NO_TRADE_WHY[tag]

            fibs.append(fib)
        self.chart.set_fibs(fibs)
        self.chart.set_positions(sorted(shown + self._calendar_positions(), key=lambda p: p["x0"]))

    def _apply_crts(self) -> None:
        """Perfil CRT: marca los CRT del backtest que caen dentro de las velas cargadas (el LTF y la entrada que se enseñan de cada uno
        son el timeframe del gráfico, si es M5, M3 o M1, y CRT_ENTRY)."""
        if self.strategy != "crt":
            return
        df = self.candles
        if df is None or not len(df):
            self.chart.set_crts([])
            return
        from ..skills.crt.chart import crt_marks, retime, zone_marks
        from ..skills.levels.daylevels import DEFAULT_US_INDICES
        tf = minutes(self.current_tf())
        if tf > 60:
            self.chart.set_crts([])
            return
        skill = self.manager.skills.get("crt")
        ts, high, low = (df[k].to_numpy() for k in ("ts", "high", "low"))
        ltf, entry = (tf if tf in (5, 3, 1) else 5), int(getattr(skill, "entry", 1))
        marks = crt_marks(self.backtest, self.charted_symbol, ts, high, low, self.ny_shift, ltf, entry) if self.backtest is not None else []
        cache = getattr(skill, "marks", {}).get(self.charted_symbol)       # los setups, calculados una vez con las velas de la skill: el mismo estado en todos los timeframes
        if cache is not None:
            setups = retime(cache["marks"], cache["ts"], ts)
        elif tf in (5, 3):                                                  # la skill aún no ha visto este mercado: se calculan con las velas del gráfico
            setups = zone_marks(df, self.charted_symbol, self.ny_shift, tf, entry, getattr(getattr(skill, "rule", None), "rr", 2.0), 1.0,
                                getattr(skill, "indices", DEFAULT_US_INDICES))
        else:
            setups = []
        for trade in self.stats.trades:                                     # lo que el bot hizo en directo manda sobre el resultado simulado
            o = trade.order
            if o.pattern_key != "crt" or o.symbol != self.charted_symbol or not o.entry_ts:
                continue
            for m in setups:
                if m.get("entry_ts") == o.entry_ts and m["direction"] == o.direction:
                    c = trade.closed
                    m["state"] = {"objetivo": "objetivo", "asegurado": "objetivo", "stop": "stop", "breakeven": "be", "tiempo": "tiempo"}.get(c.result, "tiempo") if c else "abierta"
                    m["simulated"] = False
                    m["pos"].update(entry=o.price, stop=o.stop, target=o.target)
                    if c:
                        m["pos"]["x1"] = max(int(np.searchsorted(ts, c.exit_ts, "left")), m["pos"]["x0"])
        taken = {(m["x0"], m["direction"]) for m in setups}                 # los setups mandan sobre las marcas del backtest antiguo («sin evaluar»...)
        self.chart.set_crts(sorted([m for m in marks if (m["x0"], m["direction"]) not in taken] + setups, key=lambda m: m["x0"]))

    def _calendar_positions(self) -> list[dict]:
        """Perfil Calendario: todas las entradas del backtest dentro de las velas cargadas y, encima, las del forwardtest."""
        if self.strategy != "calendario" or self.candles is None or not len(self.candles):
            return []
        from ..skills.calendario.chart import backtest_positions
        df = self.candles
        ts, high, low = (df[k].to_numpy() for k in ("ts", "high", "low"))
        n = len(ts)
        out: dict[int, dict] = {}
        group = self.backtest.group("calendario") if self.backtest is not None else None
        if group is not None:
            for pos in backtest_positions(group, self.charted_symbol, ts, df["open"].to_numpy(), high, low, self.ny_shift):
                out[pos["x0"]] = pos
        for trade in self.stats.open + self.stats.done:         # lo que el bot hizo en directo manda sobre el backtest
            o = trade.order
            if o.pattern_key != "calendario" or o.symbol != self.charted_symbol or not o.entry_ts:
                continue
            x0 = int(np.searchsorted(ts, o.entry_ts, "left"))
            if x0 >= n or int(ts[x0]) != o.entry_ts:
                continue
            c = trade.closed
            end = c.exit_ts if c else o.close_ts
            state = {"objetivo": "objetivo", "asegurado": "objetivo", "stop": "stop", "breakeven": "be", "tiempo": "tiempo"}.get(c.result, "tiempo") if c else "abierta"
            out[x0] = {"x0": x0, "x1": min(int(np.searchsorted(ts, end, "left")), n + 4) if end else n + 4,
                       "entry": o.price, "stop": o.stop, "target": o.target, "direction": o.direction, "state": state,
                       "label": "Calendario", "decision": "GO", "reason": "forwardtest", "session": ("calendario", o.entry_ts)}
        return list(out.values())

    def _entry_decision(self, index: int, direction: str) -> tuple[str, str]:
        """GO / NO GO que habría dado Cortex a una entrada en la vela `index`, con el sesgo que tenía el bot en esa vela."""
        from types import SimpleNamespace
        from ..skills.bias.models import Bias
        from ..skills.cortex.validation import validate
        data = self._hist_data
        if not data or index >= len(data["scores"]) or len(data["scores"]) != len(self.candles):
            return "", ""
        score, min_score = float(data["scores"][index]), float(data["min_score"])
        lateral = data.get("lateral")
        side = bool(lateral[index]) if lateral is not None and len(lateral) == len(data["scores"]) else False
        bias = Bias.NO_BIAS if side else Bias.BULLISH if score >= min_score else Bias.BEARISH if score <= -min_score else Bias.NO_BIAS
        cortex = self.manager.skills.get("cortex")
        decision = validate(direction, SimpleNamespace(bias=bias, score=score, lateral=side, summary=f"puntuación {score:+g}"),
                            bool(getattr(cortex, "allow_no_bias", False)))
        return decision.verdict, f"{'lateral' if side else bias.value} {score:+g}"       # motivo corto para la etiqueta

    def _on_pattern_updated(self, p: dict) -> None:
        if p["symbol"] == self.charted_symbol:
            self._fibs = [f for f in p.get("figures", []) if f.kind == "fib"]
            self._positions = [f for f in p.get("figures", []) if f.kind == "pos"]
            self._apply_fibs()
        for error in p.get("errors", []):
            self.log_once("pattern_error", (p["symbol"], error), f"pattern: error en un patrón - {error}", tone="warn")
        for text in p.get("unavailable", []):
            self.log_once("pattern_tf", (p["symbol"], p["timeframe"], text), f"pattern: {text}", tone="warn")
        tbr = p["tbr"]
        if tbr is None:
            return
        tf = display_label(p["timeframe"])
        self.log_once("pattern_tbr", (p["symbol"], p["timeframe"], tbr.key, tbr.day, tbr.high, tbr.low),
                      f"pattern: TBR activa {tbr.zone} ({tbr.day:%d/%m}) en {p['symbol']} {tf} - High {fmt_price(tbr.high)}, "
                      f"Low {fmt_price(tbr.low)}, 50 % {fmt_price(tbr.mid)}",
                      f"La TBR activa es la última que cerró: {tbr.zone} del {tbr.day:%d/%m/%Y}.\n"
                      f"High {fmt_price(tbr.high)}   Low {fmt_price(tbr.low)}   50 % {fmt_price(tbr.mid)}   "
                      f"rango {fmt_price(tbr.range)}\nAhí se buscan los patrones definidos, hasta que empiece la TBR siguiente.", "info")

    def _pattern_lines(self, p: dict) -> tuple[str, str, list[str]]:
        """(lado, vela, líneas del detalle) de un resultado de patrón."""
        hit, tbr = p["hit"], p["tbr"]
        side = {"long": "Long", "short": "Short"}.get(hit.direction, "")
        if hit.ts:
            when = f"{self._ny(hit.ts):%d/%m %H:%M} NY"
        elif p["symbol"] == self.charted_symbol and p["timeframe"] == self.current_tf():
            when = self._bar_time(hit.x)
        else:
            when = "-"
        lines = [f"Patrón:   {hit.title}" + (f" ({side})" if side else ""),
                 f"TBR:      {tbr.zone} del {tbr.day:%d/%m/%Y} (High {fmt_price(tbr.high)}, Low {fmt_price(tbr.low)}, "
                 f"50 % {fmt_price(tbr.mid)})", f"Mercado:  {p['symbol']} {display_label(p['timeframe'])}", f"Vela:     {when}",
                 f"Precio:   {fmt_price(hit.price)}"]
        names = {"stop": "Stop", "target": "Objetivo"}
        lines += [f"{names.get(name, name.capitalize())}: {fmt_price(price)}" for name, price in hit.levels.items()]
        if hit.detail:
            lines += ["", hit.detail]
        return side, when, lines

    def _on_pattern_detected(self, p: dict) -> None:
        side, when, lines = self._pattern_lines(p)
        hit, tbr = p["hit"], p["tbr"]
        lines += ["", "La skill Setup lo valida ahora con el sesgo (GO / NO GO)."]
        self.log(f"pattern: {hit.title} {side} identificado en {tbr.zone} ({p['symbol']} {display_label(p['timeframe'])}, {when})",
                 "\n".join(lines), "info")

    def _on_pattern_discarded(self, p: dict) -> None:
        """Patrón invalidado, anulado o vencido: se anota por qué."""
        side, when, lines = self._pattern_lines(p)
        hit, tbr = p["hit"], p["tbr"]
        state = {"invalidated": "invalidado", "annulled": "anulado", "expired": "vencido"}.get(hit.status, hit.status)
        self.log(f"pattern: {hit.title}{' ' + side if side else ''} {state} en {tbr.zone} ({p['symbol']} "
                 f"{display_label(p['timeframe'])}, {when}) - {hit.detail}", "\n".join(lines), "warn")

    def _on_pattern_session(self, p: dict) -> None:
        tbr = p["tbr"]
        self.log_once("pattern_session", (p["symbol"], tbr.key, tbr.day),
                      f"pattern: fin de la jornada de setups en {p['symbol']} ({p['session_end']} NY): no se "
                      f"evalúan más hasta que cierre la próxima TBR", None, "warn")

    def _on_cortex_decision(self, p: dict) -> None:
        side, when, lines = self._pattern_lines(p)
        hit, tbr, decision = p["hit"], p["tbr"], p["decision"]
        key = (p["symbol"], tbr.zone, tbr.day.isoformat(), hit.direction)
        if key not in self._decisions or decision.allowed:     # de una sesión, el GO si lo hubo (solo puede haber uno)
            self._decisions[key] = (decision.verdict, short_reason(decision.reason))
            self._decision_text[key] = decision.reason
            if p["symbol"] == self.charted_symbol:
                self._apply_fibs()
        lines += ["", f"Sesgo:    {p['bias'].value if p['bias'] else 'sin calcular'}", f"Decisión: {decision.verdict} - {decision.reason}"]
        lines += ["", "Con GO, Cortex le pasa la orden a Setup." if decision.allowed else "Con NO GO, Setup no recibe ninguna orden."]
        self.log(f"cortex: {decision.verdict} {side} ({hit.title}, {tbr.zone}, {p['symbol']} {display_label(p['timeframe'])}, {when}) - "
                 f"{decision.reason}", "\n".join(lines), "go" if decision.allowed else "nogo")

    def _on_setup_executed(self, p: dict) -> None:
        o = p["order"]
        self.ring.trade_opened(o.direction, o.symbol)
        lines = [f"Orden:    {o.label}", f"Activo:   {o.symbol}   Temporalidad: {display_label(o.timeframe)}",
                 f"Sesgo:    {o.bias} (puntuación {o.score:+g})"]
        if o.tbr_zone:
            lines.append(f"TBR:      {o.tbr_zone} del {o.tbr_day:%d/%m/%Y} (High {fmt_price(o.tbr_high)}, Low {fmt_price(o.tbr_low)}, "
                         f"50 % {fmt_price(o.tbr_mid)})")
        lines.append(f"Patrón:   {o.pattern}{f' (caso {o.caso})' if getattr(o, 'caso', '') else ''}   Precio: {fmt_price(o.price)}")
        if o.stop is not None:
            lines.append(f"Stop:     {fmt_price(o.stop)}")
        if o.target is not None:
            lines.append(f"Objetivo: {fmt_price(o.target)}")
        if o.close_at:
            lines.append(f"Cierre:   a las {o.close_at} si no se ha tocado el stop ni el objetivo")
        lines += ["", f"Motivo:   {o.reason}", p["note"]]
        self.log(f"setup: orden {'enviada' if p['sent'] else 'preparada (simulación)'} - {o.label}", "\n".join(lines),
                 "info")

    def _on_setup_challenge(self, p: dict) -> None:
        """Challenge simulado: inicio, paso de fase, superado o suspendido (lo mismo que avisa Telegram)."""
        title = {"inicio": f"empieza la fase {p['phase']} de {p['phases']}", "fase": f"fase {p['phase']} superada: cuenta congelada hasta las 00:00, "
                 f"entonces empieza la fase {(p.get('next') or {}).get('phase', p['phase'] + 1)}",
                 "superado": "SUPERADO",
                 "suspendido": "drawdown máximo: cuenta congelada hasta las 00:00, entonces vuelve a empezar en la fase 1"}.get(p["kind"], p["kind"])
        cur = p.get("currency") or ""
        detail = (f"Saldo {p['balance']:,.2f} {cur}, equity {p['equity']:,.2f}. Inicio de la fase {p['start']:,.2f}: objetivo "
                  f"{p['target']:,.2f} (+{p['target_pct']:g} %), equity mínimo {p['floor']:,.2f} (-{p['max_dd_pct']:g} %).")
        self.log(f"setup: challenge {title}", detail, "nogo" if p["kind"] == "suspendido" else "go" if p["kind"] != "inicio"
                 else "info")

    def _on_setup_trading(self, p: dict) -> None:
        """Operativa real: MT5 deja de aceptar las órdenes del bot (Algo Trading apagado...) o vuelve a aceptarlas."""
        self.trade_block = p.get("blocked") or None
        if self.connected:
            self._set_connected_status()
        if p.get("blocked"):
            self.log("setup: MT5 NO acepta órdenes del bot", f"Motivo:   {p['blocked']}.\nLas señales no se envían "
                     "(ni entran en el Forwardtest) hasta que se corrija.", "nogo")
        else:
            self.log("setup: MT5 vuelve a aceptar órdenes del bot", None, "go")

    def _on_setup_skipped(self, p: dict) -> None:
        """Operativa real: una orden de Cortex que no llega a la cuenta de MT5 (ni al Forwardtest)."""
        o = p["order"]
        self.log(f"setup: orden NO enviada a MT5 - {o.label}", f"Orden:    {o.label}\nMotivo:   {p['note']}", "nogo")

    def _on_setup_closed(self, p: dict) -> None:
        o, c = p["order"], p["closed"]
        self.ring.trade_closed(c.result, c.r, o.symbol)
        why = {"objetivo": "objetivo alcanzado", "stop": "stop alcanzado", "tiempo": f"cierre por tiempo ({o.close_at})",
               "breakeven": "stop en breakeven (en la entrada) alcanzado", "asegurado": "stop asegurado (con ganancia) alcanzado"}.get(c.result, c.result)
        opened = f"{self._ny(o.entry_ts):%d/%m %H:%M}" if o.entry_ts else "-"
        closed = f"{self._ny(c.exit_ts):%d/%m %H:%M}"
        lines = [f"Orden:    {o.label}", f"Entrada:  {fmt_price(o.price)} ({opened} NY)   Salida: {fmt_price(c.exit_price)} ({closed} NY)",
                 f"Motivo:   {why}", f"Resultado: {c.r:+.2f} R ({c.pct:+.2f} % del precio, sin spread)"]
        if getattr(c, "max_r", None) is not None:
            lines.append(f"Máximo:   {c.max_r:.2f} R a favor antes de cerrar")
        if getattr(c, "be_ts", None):
            lines.append(f"Stop a breakeven al cierre de la vela de 15 min de las {self._ny(c.be_ts):%d/%m %H:%M} NY")
        if p.get("consolidate_at"):
            lines.append(f"Saldo virtual: pasa a la cuenta del perfil al cierre de la vela de {p.get('consolidate_hours')} h, "
                         f"a las {self._ny(p['consolidate_at']):%d/%m %H:%M} NY")
        real = p.get("real")
        if not real:
            lines.append("Modo simulación: no hubo posición real en MT5.")
        elif real.get("error"):
            lines.append(f"MT5: no se pudo cerrar la posición {real['ticket']} ({real['error']}): ciérrala a mano.")
        else:
            how = "cerrada por el bot" if real.get("closed_by_bot") else "ya cerrada en MT5 (stop u objetivo)"
            money = f", resultado {real['profit']:+,.2f}" if real.get("profit") is not None else ""
            lines.append(f"MT5: posición {real['ticket']} ({real.get('volume') or 0:g} lotes) {how}{money}.")
        verdict = {"objetivo": "GANADA (objetivo)", "stop": "PERDIDA (stop)", "tiempo": "cerrada por tiempo",
                   "breakeven": "BREAKEVEN (stop en la entrada)", "asegurado": "STOP ASEGURADO (con ganancia)"}.get(c.result, c.result)
        self.log(f"setup: posición {'real' if real and not real.get('error') else 'simulada'} {verdict} - {o.label}: {c.r:+.2f} R, {c.pct:+.2f} % ({opened} -> {closed} NY)",
                 chr(10).join(lines), "go" if c.r > 0 else "nogo" if c.r < 0 else "info")

    def _on_setup_consolidated(self, p: dict) -> None:
        """Las cerradas del Forwardtest que acaban de pasar al saldo virtual del perfil."""
        trades, cur = p["trades"], p.get("currency") or ""
        total = sum(float(t["importe"]) for t in trades)
        kinds = {"G": 0, "P": 0, "B": 0}
        for t in trades:
            kinds[outcome(float(t.get("r", 0)))] += 1
        lines = [f"{self._ny(t['cierre_ts']):%d/%m %H:%M} NY  {t['symbol']} {t['direction']}  {t['result']}  "
                 f"{float(t['r']):+.2f} R  {float(t['importe']):+,.2f}  ->  saldo {float(t['saldo']):,.2f}" for t in trades]
        self.log(f"cuenta: consolidadas {len(trades)} operación(es) del Forwardtest ({kinds['G']} G, {kinds['P']} P, "
                 f"{kinds['B']} B): {total:+,.2f} {cur} -> saldo {p['balance']:,.2f} {cur}".rstrip(),
                 "\n".join(lines), "go" if total > 0 else "nogo" if total < 0 else "info")

    def _on_bias_schedule(self, p: dict) -> None:
        start = p["day_start"]
        kind = "índice USA" if p["us_index"] else "resto de mercados"
        if p["next"] is None:
            self.log_once("schedule", (p["symbol"], None), f"bias: recálculo programado desactivado para {p['symbol']}")
            return
        self.log_once("schedule", (p["symbol"], p["next"]),
                      f"bias: próximo recálculo de {p['symbol']} a las {p['next']:%H:%M} NY (cada {p['hours']:g} h, "
                      f"{kind}; día desde las {start // 60:02d}:{start % 60:02d})")

    def _on_refresh_request(self, p: dict) -> None:
        if p.get("reason") == "bias":
            self.log(f"bias: hora del recálculo programado - recargando velas de {p['symbol']}", tone="info")

    def _on_clock_offset(self, p: dict) -> None:
        offset = p.get("server_offset")
        if offset is None:
            return
        self.log_once("offset", offset, f"quotes: desfase del servidor {format_offset(offset)} "
                                        f"({p.get('offset_source', 'detectado')}); la hora de NY ya no es estimada")

    def _on_verdict(self, p: dict) -> None:
        if str(p.get("request_id", "")).startswith("ui-"):
            self.log(f"cortex: {p['reason']}")

    def _on_skill_state(self, p: dict) -> None:
        self.ring.update_state(p)
        if p["key"] == self.ring.selected:
            self._show_skill(p["key"])

    def _on_skill_error(self, p: dict) -> None:
        self.log(f"skill {p['key']}: error - {p['error']}", tone="warn")

    # -- detalle de la skill seleccionada ---------------------------------------------------------
    def _show_skill(self, key: str) -> None:
        info = self.manager.skills[key].info
        self.skill_detail.setText(describe_skill(info, self.ring.views[key], self.ring.last_in.get(key),
                                                 self.ring.last_out.get(key)))

    def _show_free_slot(self, slot) -> None:
        self.ring.selected = None
        self.skill_detail.setText(FREE_SLOT_TEXT % (theme.MUTED, slot))
        self.ring.update()
