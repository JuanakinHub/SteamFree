"""Publicaciones del proveedor que se pueden consultar en el navegador."""

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QHBoxLayout, QTableWidgetItem, QVBoxLayout, QWidget

from .history import results_table
from .widgets import button, field, label


class Listings(QWidget):
    def __init__(self):
        super().__init__()
        self.entries = []
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        top = QHBoxLayout()
        self.summary = label("Pulsa «Buscar ahora» para consultar GamerPower.", "muted")
        self.summary.setWordWrap(True)
        top.addWidget(self.summary, 1)
        self.filter = field()
        self.filter.setPlaceholderText("Filtrar por título, tipo o acceso")
        self.filter.setMinimumWidth(230)
        self.filter.setClearButtonEnabled(True)
        top.addWidget(self.filter)
        layout.addLayout(top)
        self.table = results_table(
            ["Publicación", "Tipo", "Acceso", "Fin previsto"], [145, 172, 120]
        )
        layout.addWidget(self.table, 1)
        bottom = QHBoxLayout()
        self.info = label("Las claves, sorteos, DLC y pruebas se consultan manualmente.", "muted")
        self.info.setWordWrap(True)
        bottom.addWidget(self.info, 1)
        self.open = button("Abrir en GamerPower", self._open)
        self.open.setEnabled(False)
        bottom.addWidget(self.open)
        layout.addLayout(bottom)
        self.filter.textChanged.connect(self.refresh)
        self.table.itemSelectionChanged.connect(self._selection)
        self.table.cellDoubleClicked.connect(self._open)
        self.visible = []

    def set_report(self, report):
        self.entries = report.listings
        self.summary.setText(
            f"{len(self.entries)} publicaciones  ·  {report.direct} para comprobar en Steam. "
            "Consulta el resultado del bot en la pestaña de Steam."
        )
        self.refresh()

    def refresh(self):
        pattern = self.filter.text().casefold().strip()
        self.visible = [
            entry
            for entry in self.entries
            if pattern in f"{entry.title} {entry.category} {entry.access}".casefold()
        ]
        self.table.clearSelection()
        self.table.setRowCount(len(self.visible))
        for index, entry in enumerate(self.visible):
            end = entry.expires[:10] if entry.expires not in ("", "N/A") else "—"
            for col, value in enumerate((entry.title, entry.category, entry.access, end)):
                item = QTableWidgetItem(value)
                item.setToolTip(entry.title)
                self.table.setItem(index, col, item)
        if self.visible:
            self.table.selectRow(0)
        self._selection()

    def _selection(self):
        index = self.table.currentRow()
        self.open.setEnabled(0 <= index < len(self.visible) and bool(self.visible[index].url))

    def _open(self):
        if self.open.isEnabled():
            QDesktopServices.openUrl(QUrl(self.visible[self.table.currentRow()].url))
