"""Presentación y filtrado del historial local."""

from datetime import datetime

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QColor, QDesktopServices
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QHBoxLayout,
    QHeaderView,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)
from robot.models import BASE

from .widgets import button, combo, field, label

STATUS = {
    "ready": "Cumple filtros",
    "confirmed": "Añadido",
    "owned": "En biblioteca",
    "excluded": "Descartado",
    "uncertain": "Revisar en Steam",
    "blocked": "Sin reclamar",
}

KIND = {
    "permanent": "Promoción",
    "f2p": "Free to Play",
    "temporary": "Temporal",
    "excluded": "Otros",
}

COLORS = {
    "ready": "#77cbff",
    "confirmed": "#68e5b3",
    "owned": "#98b6cc",
    "excluded": "#95a7bd",
    "uncertain": "#ffca70",
    "blocked": "#ff987b",
}
LIGHT_COLORS = {
    "ready": "#035f9d",
    "confirmed": "#0a6b45",
    "owned": "#375675",
    "excluded": "#52627a",
    "uncertain": "#925201",
    "blocked": "#9f3921",
}


def results_table(columns, widths):
    table = QTableWidget(0, len(columns))
    table.setHorizontalHeaderLabels(columns)
    table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    table.setAlternatingRowColors(True)
    table.setShowGrid(False)
    header = table.horizontalHeader()
    header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
    for column, width in enumerate(widths, 1):
        table.setColumnWidth(column, width)
    table.verticalHeader().hide()
    table.verticalHeader().setDefaultSectionSize(38)
    header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
    return table


class History(QWidget):
    def __init__(self):
        super().__init__()
        self.records = []
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(12)
        top = QHBoxLayout()
        top.addWidget(label("Historial", "heading"))
        self.count = label("", "muted")
        top.addWidget(self.count)
        top.addStretch()
        self.filter = field()
        self.filter.setPlaceholderText("Buscar por título o AppID")
        self.filter.setClearButtonEnabled(True)
        self.filter.setMinimumWidth(210)
        self.status = combo([("", "Todos los estados"), *STATUS.items()], "")
        top.addWidget(self.filter)
        top.addWidget(self.status)
        layout.addLayout(top)
        self.stack = QStackedWidget()
        self.empty = label("", "empty")
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.stack.addWidget(self.empty)
        self.table = results_table(
            ["Juego", "AppID", "Tipo", "Nota", "Estado", "Actualizado"], [98, 122, 70, 155, 140]
        )
        self.table.itemSelectionChanged.connect(self._selection)
        self.table.cellDoubleClicked.connect(self._open)
        self.stack.addWidget(self.table)
        layout.addWidget(self.stack, 1)
        bottom = QHBoxLayout()
        self.detail = label("", "muted")
        self.detail.setWordWrap(True)
        bottom.addWidget(self.detail, 1)
        self.open = button("Abrir en Steam", self._open)
        bottom.addWidget(self.open)
        layout.addLayout(bottom)
        self.filter.textChanged.connect(self.refresh)
        self.status.currentIndexChanged.connect(self.refresh)

    def set_records(self, records):
        self.records = records
        self.refresh()

    def refresh(self):
        pattern = self.filter.text().casefold().strip()
        status = self.status.currentData()
        self.visible = [
            row
            for row in self.records
            if (not status or row["status"] == status)
            and (pattern in row["title"].casefold() or pattern in row["appid"])
        ]
        self.count.setText(f"·  {len(self.visible)} de {len(self.records)}")
        self.table.setUpdatesEnabled(False)
        self.table.clearSelection()
        self.table.setRowCount(len(self.visible))
        colors = LIGHT_COLORS if QApplication.instance().property("light") else COLORS
        for index, row in enumerate(self.visible):
            stamp = datetime.fromtimestamp(row["updated"]).strftime("%d/%m/%Y %H:%M")
            cells = [
                row["title"],
                row["appid"],
                KIND[row["kind"]],
                str(row["score"]) if row["score"] is not None else "—",
                STATUS[row["status"]],
                stamp,
            ]
            for column, text in enumerate(cells):
                item = QTableWidgetItem(text)
                item.setToolTip(row["reason"])
                if column == 4:
                    item.setForeground(QColor(colors[row["status"]]))
                self.table.setItem(index, column, item)
        self.table.setUpdatesEnabled(True)
        if self.visible:
            self.stack.setCurrentWidget(self.table)
            self.table.selectRow(0)
        else:
            self.stack.setCurrentWidget(self.empty)
            self.empty.setText(
                "Ningún juego coincide con los filtros."
                if self.records
                else "Todavía no hay juegos verificados en el historial.\n\nPulsa «Buscar ahora» o activa Free to Play en Cuenta y filtros."
            )
        self._selection()

    def _selection(self):
        index = self.table.currentRow()
        self.open.setEnabled(0 <= index < len(self.visible))
        if self.open.isEnabled():
            row = self.visible[index]
            extra = "  ·  Fin anunciado " + row["expires"] if row["expires"] else ""
            self.detail.setText(row["reason"] + extra)
        else:
            self.detail.setText("Se muestran los últimos 500 juegos de la cuenta activa.")

    def _open(self):
        if self.open.isEnabled():
            appid = self.visible[self.table.currentRow()]["appid"]
            QDesktopServices.openUrl(QUrl(f"{BASE}/app/{appid}/"))
