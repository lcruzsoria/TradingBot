"""Widgets propios: panel, tarjetas de mercado, tarjeta del Bias y reglas."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QFrame, QGridLayout, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from ..skills.bias import Bias, BiasResult, Direction
from ..skills.bias.rules import fmt_price
from ..skills.feed.datasource import Quote
from . import theme
from .fmt import fecha_larga, hace

STALE_AFTER_SECONDS = 300  # un tick más de 5 min por detrás del más reciente = mercado cerrado


def repolish(widget: QWidget) -> None:
    widget.style().unpolish(widget)
    widget.style().polish(widget)
    widget.update()


class ClickableLabel(QLabel):
    clicked = Signal()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()


class StatBlock(QWidget):
    """Cifra destacada de la cabecera: etiqueta, valor y nota. Con `clickable`, es una zona pulsable (clicked)."""

    clicked = Signal()

    def __init__(self, label: str, value: str = "-", sub: str = "", clickable: bool = False) -> None:
        super().__init__()
        self.clickable = clickable
        lay = QVBoxLayout(self)
        lay.setContentsMargins(*((6, 2, 6, 2) if clickable else (0, 0, 0, 0)))
        if clickable:
            self.setObjectName("StatLink")                  # borde y fondo al pasar el ratón (theme)
            self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
            self.setCursor(Qt.CursorShape.PointingHandCursor)
            label = f"{label}  ›"
        lay.setSpacing(0)
        self.label = QLabel(label)
        self.label.setObjectName("StatLabel")
        self.value = QLabel(value)
        self.value.setObjectName("StatValue")
        self.sub = QLabel(sub)
        self.sub.setObjectName("StatSub")
        for w in (self.label, self.value, self.sub):
            lay.addWidget(w)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if self.clickable and event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
            return
        super().mousePressEvent(event)

    def set_value(self, value: str, sub: str = "", color: str | None = None) -> None:
        self.value.setText(value)
        self.value.setStyleSheet(f"color: {color};" if color else "")
        self.sub.setText(sub)


class Panel(QFrame):
    """Panel con título a la izquierda y nota a la derecha."""

    def __init__(self, title: str, note: str = "") -> None:
        super().__init__()
        self.setObjectName("Card")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(14, 11, 14, 12)
        outer.setSpacing(8)
        head = QHBoxLayout()
        self.head = head
        self.title = QLabel(title)
        self.title.setObjectName("CardTitle")
        self.note = QLabel(note)
        self.note.setObjectName("CardNote")
        head.addWidget(self.title)
        head.addStretch(1)
        head.addWidget(self.note)
        outer.addLayout(head)
        self.body = QVBoxLayout()
        self.body.setSpacing(8)
        outer.addLayout(self.body, 1)

    def add_header_widget(self, widget: QWidget) -> None:
        """Coloca un control (p. ej. un botón) en la cabecera, a la derecha de la nota."""
        self.head.addWidget(widget)


class MarketCard(QFrame):
    clicked = Signal(str)

    def __init__(self, symbol: str) -> None:
        super().__init__()
        self.symbol = symbol
        self._last_bid: float | None = None
        self.setObjectName("MarketCard")
        self.setProperty("selected", "false")
        self.setProperty("stale", "false")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        # Compacta (dos líneas): símbolo y antigüedad del tick arriba, precio abajo; bid / ask en la ayuda emergente.
        lay = QVBoxLayout(self)
        lay.setContentsMargins(9, 5, 9, 5)
        lay.setSpacing(0)

        top = QHBoxLayout()
        top.setSpacing(4)
        self.name = QLabel(symbol)
        self.name.setObjectName("MkSymbol")
        self.badge = QLabel("Cerrado")
        self.badge.setObjectName("MkBadge")
        self.badge.setToolTip("Mercado cerrado: su último tick va más de 5 minutos por detrás del más reciente")
        self.badge.hide()
        self.age = QLabel("")
        self.age.setObjectName("MkSub")
        self.trade = QLabel("")             # operación abierta del Forwardtest en este mercado: ▲ LARGO / ▼ CORTO
        self.trade.setObjectName("MkTrade")
        self.trade.hide()
        self.setProperty("trade", "false")
        top.addWidget(self.name)
        top.addStretch(1)
        top.addWidget(self.trade)
        top.addWidget(self.badge)
        top.addWidget(self.age)
        self.price = QLabel("-")
        self.price.setObjectName("MkPrice")
        self.spread = QLabel("")            # bid / ask: no se muestra en la tarjeta, va en su ayuda emergente
        self.spread.setObjectName("MkSub")
        self.spread.hide()
        lay.addLayout(top)
        lay.addWidget(self.price)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(self.symbol)

    def set_selected(self, selected: bool) -> None:
        self.setProperty("selected", "true" if selected else "false")
        repolish(self)

    def set_trade(self, directions: list[str]) -> None:
        """Marca la tarjeta en amarillo si hay operaciones abiertas en el mercado (direcciones «long» / «short»)."""
        if directions:
            n = len(directions)
            if len(set(directions)) > 1:
                text = f"▲▼ {n}"
            else:
                text = ("▲ LARGO" if directions[0] == "long" else "▼ CORTO") + (f" ×{n}" if n > 1 else "")
            self.trade.setText(text)
            self.trade.setToolTip(f"{self.symbol}: {len(directions)} operación{'es' if len(directions) != 1 else ''} abierta"
                                  f"{'s' if len(directions) != 1 else ''} en el Forwardtest")
        self.trade.setVisible(bool(directions))
        self.setProperty("trade", "true" if directions else "false")
        repolish(self)
        repolish(self.name)

    def set_quote(self, quote: Quote | None, age: int = 0) -> None:
        if quote is None:
            self._last_bid = None
            self.price.setStyleSheet("")
            self.price.setText("-")
            self.spread.setText("No disponible en este broker")
            self.age.setText("N/D")
            self.setToolTip(f"{self.symbol}: no disponible en este broker")
            self._set_stale(True, badge=False)
            return
        stale = age > STALE_AFTER_SECONDS
        # El precio se tiñe de verde si el último tick sube y de rojo si baja; si no cambia, mantiene el color.
        if stale:
            self.price.setStyleSheet("")
        elif self._last_bid is not None and quote.bid != self._last_bid:
            self.price.setStyleSheet(f"color: {theme.BULL if quote.bid > self._last_bid else theme.BEAR};")
        self._last_bid = quote.bid
        self.price.setText(fmt_price(quote.bid))
        self.spread.setText(f"{fmt_price(quote.bid)} / {fmt_price(quote.ask)}")
        self.age.setText(hace(age))
        self.setToolTip(f"{self.symbol}  -  bid / ask: {self.spread.text()}\nÚltimo tick {hace(age)}. "
                        "Pulsa para ver su gráfico.")
        self._set_stale(stale, badge=stale)

    def _set_stale(self, stale: bool, badge: bool) -> None:
        self.badge.setVisible(badge)
        self.setProperty("stale", "true" if stale else "false")
        repolish(self)
        for child in (self.name, self.price):
            repolish(child)


MAX_MARKETS = 8          # tarjetas de Quotes: una sola fila, en la cabecera del panel


class MarketsGrid(QWidget):
    """Fila de cotizaciones de solo lectura (como mucho MAX_MARKETS); al pulsar una tarjeta se elige el símbolo."""

    symbol_selected = Signal(str)

    def __init__(self, symbols: list[str], columns: int = MAX_MARKETS) -> None:
        super().__init__()
        self.cards: dict[str, MarketCard] = {}
        self._columns = columns
        self._selected = ""
        self._trades: dict[str, list[str]] = {}
        self._grid = QGridLayout(self)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._grid.setSpacing(8)
        for c in range(columns):
            self._grid.setColumnStretch(c, 1)
        self.set_symbols(symbols)

    def set_symbols(self, symbols: list[str]) -> None:
        """Reconstruye las tarjetas con una lista nueva (conserva la selección si sigue en la lista)."""
        for card in self.cards.values():
            self._grid.removeWidget(card)
            card.deleteLater()
        self.cards = {}
        for i, sym in enumerate(symbols[:MAX_MARKETS]):
            card = MarketCard(sym)
            card.clicked.connect(self.symbol_selected)
            self.cards[sym] = card
            self._grid.addWidget(card, i // self._columns, i % self._columns)
        self.set_selected(self._selected)
        self.set_trades(self._trades)

    def set_selected(self, symbol: str) -> None:
        self._selected = symbol
        for sym, card in self.cards.items():
            card.set_selected(sym.lower() == symbol.strip().lower())

    def set_trades(self, open_trades: dict[str, list[str]]) -> None:
        """Operaciones abiertas por símbolo (en minúsculas) -> sus direcciones."""
        self._trades = open_trades
        for sym, card in self.cards.items():
            card.set_trade(open_trades.get(sym.lower(), []))

    def set_quotes(self, quotes: dict[str, Quote | None]) -> None:
        # Edad relativa al tick más reciente de la lista: no depende de la zona horaria del servidor.
        freshest = max((q.ts for q in quotes.values() if q), default=0)
        for sym, card in self.cards.items():
            q = quotes.get(sym)
            card.set_quote(q, freshest - q.ts if q else 0)


class BiasCard(QFrame):
    """Recuadro principal: sesgo de la sesión del día en curso.

    Pulsar Long o Short envía una petición de prueba a Cortex (`probe`).
    """

    probe = Signal(object)   # Direction
    sketch = Signal()        # enlace «Ver vela»: dibujo de la vela semanal propuesta

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("BiasCard")
        self.setProperty("state", "idle")
        # Compacto, dentro de la cabecera del gráfico: sesgo a la izquierda y chips Long / Short a la derecha.
        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 3, 6, 3)
        lay.setSpacing(10)
        text = QVBoxLayout()
        text.setSpacing(0)

        self.caption = QLabel("Bias")                   # como su skill en el hexágono
        self.caption.setObjectName("CardTitle")         # misma tipografía que el título del panel Skills
        self.caption.setToolTip("Sesgo de la sesión del día en curso")
        self.value = QLabel("Sin calcular")
        self.value.setObjectName("BiasValue")
        self.detail = QLabel("Carga velas para calcular el sesgo")
        self.detail.setObjectName("BiasDetail")
        self.detail.setWordWrap(True)

        chips = QVBoxLayout()
        chips.setSpacing(3)
        self.long_chip = ClickableLabel("Long")
        self.short_chip = ClickableLabel("Short")
        for chip, direction in ((self.long_chip, Direction.LONG), (self.short_chip, Direction.SHORT)):
            chip.setObjectName("Chip")
            chip.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            chip.setCursor(Qt.CursorShape.PointingHandCursor)
            chip.setToolTip("Pregunta a Cortex si esta dirección está permitida ahora")
            chip.clicked.connect(lambda d=direction: self.probe.emit(d))
            chips.addWidget(chip)

        self.detail.setWordWrap(False)
        text.addWidget(self.caption)
        text.addWidget(self.value)
        text.addWidget(self.detail)
        text.addStretch(1)
        self._text = text
        lay.addLayout(text, 1)

        # Predicción de la vela de la semana (relación CRT con la anterior): fija toda la semana de trading
        week = QVBoxLayout()
        week.setSpacing(0)
        self.week_caption = QLabel("Semana")
        self.week_caption.setObjectName("CardTitle")
        self.week_value = QLabel("Sin predicción")
        self.week_value.setObjectName("WeekValue")
        self.week_detail = QLabel("Carga velas para predecirla")
        self.week_detail.setObjectName("BiasDetail")
        self.week_days = QLabel("")
        self.week_days.setObjectName("BiasDetail")
        self.week_link = ClickableLabel("Ver vela ▸")
        self.week_link.setObjectName("WeekLink")
        self.week_link.setCursor(Qt.CursorShape.PointingHandCursor)
        self.week_link.setToolTip("Dibujo esquemático de la vela semanal propuesta y el motivo")
        self.week_link.clicked.connect(self.sketch.emit)
        self.week_link.hide()
        for w in (self.week_caption, self.week_value, self.week_detail, self.week_days, self.week_link):
            week.addWidget(w)
        week.addStretch(1)
        self.week_box = QWidget()
        self.week_box.setObjectName("WeekBox")
        self.week_box.setLayout(week)
        week.setContentsMargins(10, 0, 0, 0)
        self.week_box.setMinimumWidth(205)                  # «Barre PWH y vuelve 47 %» y «Máx. vie 44 % · Mín. lun 44 %» enteros
        self.week_box.setToolTip("Predicción de la vela semanal: se calcula al abrir el mercado el domingo y vale toda la semana")
        lay.addWidget(self.week_box)
        lay.addLayout(chips)

    def drop_week(self) -> None:
        """Sin la predicción semanal (perfil CRT_C3: va en la tarjeta Sesgo, `WeekPanel`): la tarjeta queda compacta, solo
        sesgo y Long / Short, para que quepan todos los timeframes en la cabecera del gráfico."""
        self.week_box.hide()
        self.layout().setStretchFactor(self._text, 0)
        for w in (self.caption, self.value, self.detail):
            w.setMaximumWidth(92)

    def set_loading(self) -> None:
        self.detail.setText("Calculando…")

    def set_result(self, result: BiasResult | None) -> None:
        if result is None:
            self.setProperty("state", "idle")
            self.value.setText("Sin calcular")
            self.detail.setText("Carga velas para calcular el sesgo")
            for chip, name in ((self.long_chip, "Long"), (self.short_chip, "Short")):
                chip.setProperty("allowed", "")
                chip.setText(name)
                repolish(chip)
        else:
            state = {Bias.BULLISH: "bull", Bias.BEARISH: "bear", Bias.NO_BIAS: "none"}[result.bias]
            self.setProperty("state", state)
            self.value.setText(result.bias.value)
            # la fecha en la tarjeta; el resumen de votos, en la ayuda emergente (no cabe en la versión compacta)
            self.detail.setText(fecha_larga(result.day) if result.day else result.summary)
            self.setToolTip(f"{fecha_larga(result.day)}. {result.summary}" if result.day else result.summary)
            for chip, direction, arrow in ((self.long_chip, Direction.LONG, "▲"), (self.short_chip, Direction.SHORT, "▼")):
                ok = result.allows(direction)
                chip.setProperty("allowed", "true" if ok else "false")
                chip.setText(f"{arrow} {direction.value} {'permitido' if ok else 'bloqueado'}")
                repolish(chip)
        repolish(self)
        repolish(self.value)


    def set_weekly(self, symbol: str, fc, error: str | None = None) -> None:
        """Predicción de la semana (`skills.bias.semanal.WeeklyForecast`) o el motivo por el que no la hay."""
        if fc is None:
            self.week_caption.setText(f"Semana · {symbol}" if symbol else "Semana")
            self.week_value.setText("Sin predicción")
            self.week_detail.setText(error or "")
            self.week_days.setText("")
            self.week_link.hide()
            self.week_box.setToolTip(error or "")
            return
        self.week_caption.setText(f"Semana {fc.week:%d/%m} · {symbol}")
        self.week_value.setText(fc.headline)
        self.week_detail.setText(fc.sides)
        self.week_days.setText(fc.days)
        self.week_link.show()
        others = "<br>".join(f"{name}: {p:.0%}" for name, p in fc.ranked)
        self.week_box.setToolTip(f"<p style='max-width:420px'>{fc.reason}</p><p>{others}</p>")
        if fc.prev_relation:
            from ..skills.bias.semanal import PREV_RULE
            self.week_days.setText(f"{fc.days} · -1: {PREV_RULE[fc.prev_relation][0].split(' (')[0]}")


class RulesList(QWidget):
    """Reglas activas del Bias, una línea cada una: voto, nombre, valor actual y peso (los precios van en la ayuda emergente)."""

    vote_clicked = Signal(object)                          # zonas de una regla con zona HTF (perfil CRT): se pinchó su línea

    def __init__(self) -> None:
        super().__init__()
        self._rows = QVBoxLayout(self)
        self._rows.setContentsMargins(0, 0, 0, 0)
        self._rows.setSpacing(4)
        self._result: BiasResult | None = None
        self._rules: list[tuple[str, float]] = []          # (nombre, peso) de las reglas activas
        self._render()

    def set_rules(self, rules: list[tuple[str, float]]) -> None:
        """Reglas activas del motor (para mostrarlas antes de que haya un sesgo calculado o si cambian)."""
        self._rules = list(rules)
        if self._result is not None and [(v.rule, v.weight) for v in self._result.votes] != self._rules:
            self._result = None                            # el sesgo mostrado era de otras reglas: se espera al nuevo
        self._render()

    def refresh(self) -> None:
        self._render()

    def set_result(self, result: BiasResult | None) -> None:
        self._result = result
        self._render()

    def _clear(self) -> None:
        while self._rows.count():
            item = self._rows.takeAt(0)
            widget = item.widget()
            if widget:
                widget.setParent(None)                     # sale ya de la interfaz; el borrado real llega después
                widget.deleteLater()

    def _line(self, mark: str, color: str, name: str, weight: float, tip: str, points: float | None = None, vote: int = 0, zones: tuple = ()) -> QWidget:
        row = QWidget()
        row.setToolTip(tip + ("\n\nPulsa para ver la zona HTF en el gráfico" if zones else ""))
        h = QHBoxLayout(row)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(8)
        mark_label = QLabel(mark)
        mark_label.setFixedWidth(14)
        mark_label.setStyleSheet(f"color: {color}; font-weight: 700;")
        name_label = QLabel(name)
        name_label.setStyleSheet("font-weight: 600;")
        value_label = QLabel("·" if points is None else f"{points:+g}" if points else "0")     # valor actual de la regla
        value_label.setStyleSheet(f"color: {color}; font-weight: 700;")
        value_label.setMinimumWidth(26)
        value_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        weight_label = QLabel(f"(peso {weight * vote:+g})" if vote else f"(peso {weight:g})")      # con el signo del voto
        weight_label.setObjectName("Muted")
        h.addWidget(mark_label)
        h.addWidget(name_label, 1)
        h.addWidget(value_label)
        h.addWidget(weight_label)
        if zones:                                          # regla con zona HTF (CRT): clicable, subrayada
            name_label.setStyleSheet("font-weight: 600; text-decoration: underline;")
            row.setCursor(Qt.CursorShape.PointingHandCursor)
            row.mousePressEvent = lambda _event, z=zones: self.vote_clicked.emit(z)
        return row

    def _render(self) -> None:
        self._clear()
        result = self._result
        if result is not None and result.votes:
            colors = {1: theme.BULL, -1: theme.BEAR, 0: theme.NEUTRAL}
            marks = {1: "▲", -1: "▼", 0: "–"}
            for vote in result.votes:
                self._rows.addWidget(self._line(marks[vote.vote], colors[vote.vote], vote.rule, vote.weight, vote.detail, vote.points, vote.vote, vote.zones))
            tone = {Bias.BULLISH: theme.BULL, Bias.BEARISH: theme.BEAR}.get(result.bias, theme.MUTED)
            threshold = {Bias.BULLISH: f"+{result.min_score:g}", Bias.BEARISH: f"-{result.min_score:g}"}.get(result.bias, f"±{result.min_score:g}")
            lateral = "  ·  lateral" if getattr(result, "lateral", False) else ""
            total = QLabel(f"Puntuación {result.score:+g}  ·  umbral {threshold}  ·  {result.bias.value}{lateral}")
            total.setStyleSheet(f"color: {tone}; font-size: 11px;")
            total.setToolTip(result.summary)
            self._rows.addWidget(total)
        elif self._rules:
            for name, weight in self._rules:
                self._rows.addWidget(self._line("·", theme.MUTED, name, weight, "Aún sin evaluar"))
        else:
            empty = QLabel("No hay reglas activas.")
            empty.setObjectName("Muted")
            self._rows.addWidget(empty)
        self._rows.addStretch(1)


class ProbBar(QWidget):
    """Barra fina con la probabilidad (0-1) rellena en su color."""

    def __init__(self, color: str = "", height: int = 6) -> None:
        super().__init__()
        self.value, self.color = 0.0, color
        self.setFixedHeight(height)
        self.setMinimumWidth(40)

    def set_value(self, value: float, color: str | None = None) -> None:
        self.value = max(0.0, min(1.0, float(value)))
        if color:
            self.color = color
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802
        from PySide6.QtGui import QColor, QPainter
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        r = self.height() / 2
        track = QColor(theme.BORDER or "#333")
        p.setBrush(track)
        p.drawRoundedRect(self.rect(), r, r)
        w = int(self.width() * self.value)
        if w > 0:
            p.setBrush(QColor(self.color or theme.ACCENT))
            p.drawRoundedRect(0, 0, max(w, self.height()), self.height(), r, r)
        p.end()


class WeekPanel(QWidget):
    """Predicción de la vela semanal a lo grande (perfil CRT_C3, en la tarjeta Sesgo): escenario más probable, qué lado
    del rango anterior toma, los otros escenarios, días del máximo y del mínimo y la vela -1."""

    sketch = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("WeekPanel")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        head = QHBoxLayout()
        self.caption = QLabel("Semana")
        self.caption.setObjectName("CardNote")
        self.link = ClickableLabel("Ver vela ▸")
        self.link.setObjectName("WeekLink")
        self.link.setCursor(Qt.CursorShape.PointingHandCursor)
        self.link.setToolTip("Dibujo esquemático de la vela semanal propuesta y el motivo")
        self.link.clicked.connect(self.sketch.emit)
        self.link.hide()
        head.addWidget(self.caption, 1)
        head.addWidget(self.link)
        lay.addLayout(head)
        hero = QHBoxLayout()                                   # escenario y su probabilidad, grandes
        self.scenario = QLabel("Sin predicción")
        self.scenario.setObjectName("WeekHero")
        self.prob = QLabel("")
        self.prob.setObjectName("WeekHeroPct")
        hero.addWidget(self.scenario, 1)
        hero.addWidget(self.prob, 0, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignBottom)
        lay.addLayout(hero)
        self.note = QLabel("Carga velas para predecirla")
        self.note.setObjectName("BiasDetail")
        self.note.setWordWrap(True)
        lay.addWidget(self.note)
        sides = QGridLayout()                                  # qué lado del rango anterior toma
        sides.setHorizontalSpacing(8)
        sides.setVerticalSpacing(4)
        self.side_rows = {}
        for row, key in enumerate(("pwh", "pwl")):
            name = QLabel("Toma PWH" if key == "pwh" else "Toma PWL")
            name.setObjectName("WeekRowName")
            bar = ProbBar(height=7)
            pct = QLabel("")
            pct.setObjectName("WeekRowPct")
            pct.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            pct.setMinimumWidth(36)
            sides.addWidget(name, row, 0)
            sides.addWidget(bar, row, 1)
            sides.addWidget(pct, row, 2)
            self.side_rows[key] = (bar, pct)
        sides.setColumnStretch(1, 1)
        self.sides_box = QWidget()
        self.sides_box.setLayout(sides)
        sides.setContentsMargins(0, 2, 0, 2)
        lay.addWidget(self.sides_box)
        self.others_title = QLabel("Otros escenarios")
        self.others_title.setObjectName("CardNote")
        lay.addWidget(self.others_title)
        others = QGridLayout()
        others.setHorizontalSpacing(8)
        others.setVerticalSpacing(3)
        self.other_rows = []
        for row in range(3):
            name = QLabel("")
            name.setObjectName("BiasDetail")
            bar = ProbBar(height=4)
            pct = QLabel("")
            pct.setObjectName("BiasDetail")
            pct.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            pct.setMinimumWidth(36)
            others.addWidget(name, row, 0)
            others.addWidget(bar, row, 1)
            others.addWidget(pct, row, 2)
            self.other_rows.append((name, bar, pct))
        others.setColumnStretch(1, 1)
        others.setColumnMinimumWidth(0, 120)
        self.others_box = QWidget()
        self.others_box.setLayout(others)
        others.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.others_box)
        chips = QHBoxLayout()                                  # días del máximo y del mínimo, y la vela -1
        chips.setSpacing(6)
        self.high_chip, self.low_chip, self.prev_chip = QLabel(""), QLabel(""), QLabel("")
        for chip in (self.high_chip, self.low_chip, self.prev_chip):
            chip.setObjectName("WeekChip")
            chips.addWidget(chip)
        chips.addStretch(1)
        lay.addLayout(chips)
        self._show_detail(False)

    def _show_detail(self, on: bool) -> None:
        for w in (self.sides_box, self.others_title, self.others_box, self.high_chip, self.low_chip, self.link):
            w.setVisible(on)
        self.prev_chip.setVisible(on and bool(self.prev_chip.text()))
        self.note.setVisible(not on)

    def set_forecast(self, symbol: str, fc, error: str | None = None) -> None:
        if fc is None:
            self.caption.setText(f"Semana · {symbol}" if symbol else "Semana")
            self.scenario.setText("Sin predicción")
            self.scenario.setStyleSheet("")
            self.prob.setText("")
            self.note.setText(error or "")
            self.setToolTip(error or "")
            self._show_detail(False)
            return
        from ..skills.bias.semanal import PREV_RULE, SIDE_OF
        self.caption.setText(f"Semana del {fc.week:%d/%m} · {symbol}")
        (name, p), *rest = fc.ranked
        side = SIDE_OF[fc.top]
        color = {"pwh": theme.BULL, "pwl": theme.BEAR}.get(side, theme.TEXT)
        self.scenario.setText(name)
        self.scenario.setStyleSheet(f"color: {color};")
        self.prob.setText(f"{p:.0%}")
        self.prob.setStyleSheet(f"color: {color};")
        for key, value, col in (("pwh", fc.p_pwh, theme.BULL), ("pwl", fc.p_pwl, theme.BEAR)):
            bar, pct = self.side_rows[key]
            bar.set_value(value, col)
            pct.setText(f"{value:.0%}")
        for (lab, bar, pct), (n, q) in zip(self.other_rows, rest[:3]):
            lab.setText(n)
            bar.set_value(q, theme.MUTED)
            pct.setText(f"{q:.0%}")
        (dh, ph), (dl, pl) = fc.high_day, fc.low_day
        self.high_chip.setText(f"▲ Máx. {dh[:3]} {ph:.0%}")
        self.low_chip.setText(f"▼ Mín. {dl[:3]} {pl:.0%}")
        self.prev_chip.setText(f"Vela -1: {PREV_RULE[fc.prev_relation][0].split(' (')[0]}" if fc.prev_relation in PREV_RULE else "")
        self.prev_chip.setToolTip(fc.prev_text)
        others = "<br>".join(f"{n}: {q:.0%}" for n, q in fc.ranked)
        self.setToolTip(f"<p style='max-width:420px'>{fc.reason}</p><p>{others}</p>")
        self._show_detail(True)
