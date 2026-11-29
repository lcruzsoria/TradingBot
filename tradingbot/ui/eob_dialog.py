"""Configuración del botón EOB: velas en las que se buscan, largo de los recuadros, color de cada tipo, relleno y opacidad."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QCheckBox, QColorDialog, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QLabel,
                               QPushButton, QSlider, QSpinBox, QVBoxLayout)

from ..skills.levels.eob import DEFAULT_EOB_COLORS, DEFAULT_EOB_MIN_WICK, MAX_EOB_MIN_WICK
from . import theme
from .sma_dialog import contrast_text

KIND_NAMES = {"mecha": "Recuadro de la mecha envuelta por el cuerpo",
              "cuerpo": "Recuadro de la mecha que cubre el cuerpo anterior"}


class EobDialog(QDialog):
    def __init__(self, parent, bars: int, box_bars: int, colors: dict[str, str], fill: bool, opacity: int,
                 min_wick: int = DEFAULT_EOB_MIN_WICK) -> None:
        super().__init__(parent)
        self.setWindowTitle("EOB")
        self.setMinimumWidth(400)
        self._colors = {**DEFAULT_EOB_COLORS, **colors}
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(10)
        intro = QLabel("Amarillo: el cuerpo de una vela envuelve toda la mecha de la anterior (de color contrario).\n"
                       "Azul: la mecha de una vela cubre todo el cuerpo de la anterior.\n"
                       "Cada uno con su lado alcista y bajista.")
        intro.setWordWrap(True)
        intro.setObjectName("Muted")
        root.addWidget(intro)
        form = QFormLayout()
        form.setHorizontalSpacing(14)
        form.setVerticalSpacing(8)
        self.bars_spin = QSpinBox()
        self.bars_spin.setRange(0, 100000)
        self.bars_spin.setSingleStep(100)
        self.bars_spin.setValue(bars)
        self.bars_spin.setSuffix(" velas")
        self.bars_spin.setSpecialValueText("Todas")
        form.addRow("Buscar en las últimas", self.bars_spin)
        self.box_spin = QSpinBox()
        self.box_spin.setRange(1, 200)
        self.box_spin.setValue(box_bars)
        self.box_spin.setSuffix(" velas")
        form.addRow("Largo de los recuadros", self.box_spin)
        wick_row = QHBoxLayout()
        self.wick_slider = QSlider(Qt.Orientation.Horizontal)
        self.wick_slider.setRange(0, MAX_EOB_MIN_WICK)
        self.wick_slider.setValue(max(0, min(MAX_EOB_MIN_WICK, int(min_wick))))
        self.wick_slider.setToolTip("La mecha que marca el recuadro debe medir al menos este % del tamaño de su vela "
                                    "(máximo - mínimo): la de C1 en el amarillo y la de C2 en el azul. 0: cualquier mecha.")
        self.wick_label = QLabel()
        self.wick_label.setMinimumWidth(70)
        wick_row.addWidget(self.wick_slider, 1)
        wick_row.addWidget(self.wick_label)
        form.addRow("Mecha mínima", wick_row)
        self.color_btns: dict[str, QPushButton] = {}
        for kind in ("mecha", "cuerpo"):
            btn = QPushButton()
            btn.clicked.connect(lambda _=False, k=kind: self._pick(k))
            self.color_btns[kind] = btn
            form.addRow(KIND_NAMES[kind], btn)
        self.fill_check = QCheckBox("Rellenar los recuadros")
        self.fill_check.setChecked(fill)
        form.addRow("Relleno", self.fill_check)
        row = QHBoxLayout()
        self.opacity_slider = QSlider(Qt.Orientation.Horizontal)
        self.opacity_slider.setRange(0, 100)
        self.opacity_slider.setValue(opacity)
        self.opacity_label = QLabel()
        self.opacity_label.setMinimumWidth(40)
        row.addWidget(self.opacity_slider, 1)
        row.addWidget(self.opacity_label)
        form.addRow("Opacidad del relleno", row)
        root.addLayout(form)
        buttons = QDialogButtonBox()
        buttons.addButton("Guardar y aplicar", QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.addButton("Cancelar", QDialogButtonBox.ButtonRole.RejectRole)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)
        self.opacity_slider.valueChanged.connect(self._sync)
        self.wick_slider.valueChanged.connect(self._sync)
        self.fill_check.toggled.connect(self._sync)
        self._paint()
        self._sync()

    def _sync(self) -> None:
        self.opacity_label.setText(f"{self.opacity_slider.value()} %")
        wick = self.wick_slider.value()
        self.wick_label.setText(f"{wick} %" if wick else "Cualquiera")
        self.opacity_slider.setEnabled(self.fill_check.isChecked())

    def _paint(self) -> None:
        for kind, btn in self.color_btns.items():
            color = self._colors[kind]
            btn.setText(color.upper())
            btn.setStyleSheet(f"background: {color}; color: {contrast_text(color)}; "
                              f"border: 1px solid {theme.BORDER}; font-weight: 600;")

    def _pick(self, kind: str) -> None:
        color = QColorDialog.getColor(QColor(self._colors[kind]), self, KIND_NAMES[kind])
        if color.isValid():
            self._colors[kind] = color.name().upper()
            self._paint()

    def values(self) -> tuple[int, int, dict[str, str], bool, int, int]:
        """(velas en las que se buscan, largo de los recuadros, colores por tipo, relleno, opacidad %, mecha mínima %)."""
        return (self.bars_spin.value(), self.box_spin.value(), dict(self._colors), self.fill_check.isChecked(),
                self.opacity_slider.value(), self.wick_slider.value())
