"""Controles, temas y utilidades compartidos por las ventanas."""

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSlider,
    QWidget,
)


# Calcula el tiempo restante hasta la próxima búsqueda o indica el estado del robot.
def countdown(remaining_ms, running, busy=False):
    if busy:
        return "Operación en curso"
    if not running:
        return "Robot pausado"
    if remaining_ms < 0:
        return "Temporizador detenido"
    seconds = (remaining_ms + 999) // 1000
    hours, seconds = divmod(seconds, 3600)
    minutes, seconds = divmod(seconds, 60)
    return f"Próxima búsqueda en {hours:02d}:{minutes:02d}:{seconds:02d}"


THEMES = {
    "Steam": ("#101c29", "#1a2c3e", "#eef7ff", "#a7bfd4", "#166bb1", "#2c455d"),
    "Claro": ("#edf1f6", "#ffffff", "#172334", "#475d77", "#1768b5", "#c5d3e2"),
    "Oscuro": ("#15181e", "#222832", "#f2f5f9", "#a8b4c5", "#2565ac", "#303a49"),
    "AMOLED": ("#000000", "#151515", "#f6f6f6", "#b0b0b0", "#7045b0", "#292929"),
    "Nord": ("#2e3440", "#3b4252", "#eceff4", "#c5d3e5", "#436680", "#4c566a"),
    "Cyberpunk": ("#20182d", "#352641", "#f8e9ff", "#c6a9dc", "#a73383", "#51365f"),
}


def apply_theme(name):
    bg, panel, fg, muted, accent, edge = THEMES[name]
    app = QApplication.instance()
    app.setProperty("light", name == "Claro")
    palette = app.palette()
    palette.setColor(QPalette.ColorRole.Link, QColor(accent if name == "Claro" else "#8ed3ff"))
    palette.setColor(QPalette.ColorRole.PlaceholderText, QColor(muted))
    app.setPalette(palette)
    QApplication.instance().setStyleSheet(f"""
    QWidget {{background:{bg};color:{fg};font-family:'Segoe UI', sans-serif;font-size:13px;}}
    QFrame, QGroupBox {{border:0;}} QGroupBox {{border:1px solid {edge};border-radius:8px;margin-top:12px;padding:12px;}}
    QGroupBox::title {{subcontrol-origin:margin;left:12px;padding:0 6px;}}
    QLabel#title {{font-size:25px;font-weight:700;}} QLabel#muted {{color:{muted};}}
    QLabel#heading {{font-size:18px;font-weight:600;}}
    QLabel#avatar {{background:{panel};color:{fg};font-weight:600;border-radius:8px;}}
    QCheckBox::indicator {{width:14px;height:14px;border:1px solid {muted};border-radius:4px;}}
    QCheckBox::indicator:checked {{background:{accent};border:3px solid {panel};width:10px;height:10px;}}
    QLabel#section {{font-weight:600;}} QLabel#badge {{background:#20384e;border-radius:10px;padding:4px 10px;font-weight:600;}}
    QLabel#empty {{border:1px solid {edge};background:{panel};color:{muted};font-size:15px;border-radius:10px;}}
    QWidget#panel {{background:{panel};border-radius:10px;}} QWidget#panel QLabel {{background:transparent;}}
    QPushButton {{background:{panel};border:1px solid {edge};border-radius:7px;padding:8px 13px;font-weight:600;}}
    QPushButton:hover {{border-color:{accent};}} QPushButton#primary {{background:{accent};color:white;border:0;}}
    QPushButton:disabled {{color:{muted};}} QLineEdit,QComboBox,QSpinBox,QTextEdit {{background:{panel};border:1px solid {edge};border-radius:5px;padding:6px;}}
    QTableView {{background:{panel};alternate-background-color:{bg};gridline-color:{edge};border:1px solid {edge};selection-background-color:{accent};selection-color:white;}}
    QHeaderView::section {{background:{panel};color:{muted};padding:8px;border:0;border-bottom:1px solid {edge};}}
    QTabWidget::pane {{border:1px solid {edge};}} QTabBar::tab {{background:{panel};padding:9px 16px;}} QTabBar::tab:selected {{border-bottom:3px solid {accent};}}
    QSlider::groove:horizontal {{height:6px;background:{edge};border-radius:3px;}} QSlider::handle:horizontal {{background:{accent};width:18px;margin:-6px 0;border-radius:9px;}}
    QProgressBar {{border:0;background:{edge};border-radius:5px;text-align:center;}} QProgressBar::chunk {{background:{accent};border-radius:5px;}}
    """)


# Crea una etiqueta con un nombre de estilo opcional.
def label(text, name=None):
    widget = QLabel(text)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    if name:
        widget.setObjectName(name)
    return widget


# Crea un botón y conecta su pulsación con la acción indicada.
def button(text, callback, primary=False):
    widget = QPushButton(text)
    widget.clicked.connect(callback)
    if primary:
        widget.setObjectName("primary")
    return widget


# Crea una casilla con el estado inicial solicitado.
def check(text, value=False):
    widget = QCheckBox(text)
    widget.setChecked(value)
    return widget


# Carga las opciones de una lista desplegable y selecciona el valor guardado.
def combo(items, current):
    widget = QComboBox()
    for key, text in items:
        widget.addItem(text, key)
    index = widget.findData(current)
    widget.setCurrentIndex(max(index, 0))
    return widget


# Crea un campo de texto que puede ocultar los caracteres introducidos.
def field(text="", secret=False):
    widget = QLineEdit(text)
    if secret:
        widget.setEchoMode(QLineEdit.EchoMode.Password)
    return widget


# Crea un deslizador de 0 a 100 y muestra su valor junto al control.
def score_slider(value):
    widget = QWidget()
    layout = QHBoxLayout(widget)
    layout.setContentsMargins(0, 0, 0, 0)
    slider = QSlider(Qt.Orientation.Horizontal)
    slider.setRange(0, 100)
    slider.setValue(value)
    value_label = label(f"{value}/100")
    value_label.setMinimumWidth(55)
    slider.valueChanged.connect(lambda v: value_label.setText(f"{v}/100"))
    layout.addWidget(slider, 1)
    layout.addWidget(value_label)
    return widget, slider
