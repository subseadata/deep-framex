"""Editor tab for project metadata embedded in each extracted frame."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QHBoxLayout,
    QHeaderView,
    QMenu,
    QTableWidgetItem,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ..output.output_frames import _BUILTIN_KEYS

from .helpers import (
    button,
    hint,
    arrow_buttons,
    make_table,
    remove_selected_row,
    Quoted,
)


# --------------------------------------------------------------------------
# Constants
# --------------------------------------------------------------------------

# Variables every filename template can use, from the library (utc first).
FILENAME_BUILTINS = sorted(_BUILTIN_KEYS, key=lambda k: (k != "utc", k))

# metadata presets: layer -> [(key, where it ends up)]
METADATA_PRESETS = {
    "iFDO": [
        ("cruise_id", "iFDO image-sequence-name"),
        ("dive_id", "iFDO image-deployment-id"),
        ("vehicle", "iFDO image-platform.name"),
        ("pi_name", "iFDO image-pi.name"),
        ("pi_orcid", "iFDO image-pi.orcid"),
        ("project", "iFDO"),
        ("license", "iFDO"),
    ],
    "IPTC": [
        ("credit", "IPTC"),
        ("source", "IPTC"),
        ("copyright", "IPTC"),
        ("caption", "IPTC"),
    ],
    "EXIF": [
        ("camera_make", "EXIF"),
        ("camera_model", "EXIF"),
    ],
    "XMP (custom)": [
        ("institution", "XMP custom namespace"),
        ("expedition", "XMP custom namespace"),
    ],
}

METADATA_TARGETS = {k: t for items in METADATA_PRESETS.values() for k, t in items}


# --------------------------------------------------------------------------
# Metadata tab
# --------------------------------------------------------------------------
class MetadataTab(QWidget):
    """Edits the spec's metadata: key/value pairs written into every frame.

    Each row shows where its key ends up (iFDO, IPTC, EXIF or the custom
    XMP namespace).
    """

    def __init__(self) -> None:
        super().__init__()
        lay = QVBoxLayout(self)
        lay.addWidget(
            hint(
                "Key/value pairs embedded in every output frame (all values are strings). "
                "Keys can also be used in the filename template, e.g. {dive_id}."
            )
        )
        self.table = make_table(["Key", "Value", "Written to"])
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.table.cellChanged.connect(self._cell_changed)
        lay.addWidget(self.table, 1)

        bar = QHBoxLayout()
        menu_btn = QToolButton()
        menu_btn.setText("Add common field ▾")
        menu_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu = QMenu(menu_btn)
        for layer, items in METADATA_PRESETS.items():
            sub = menu.addMenu(layer)
            for key, _target in items:
                act = sub.addAction(key)
                act.triggered.connect(lambda _=False, k=key: self.add_preset(k))
        menu_btn.setMenu(menu)
        bar.addWidget(menu_btn)
        bar.addWidget(button("+ Add custom field", lambda: self.add_row()))
        bar.addWidget(button("Remove", lambda: remove_selected_row(self.table)))
        bar.addStretch(1)
        for b in arrow_buttons(lambda: self._move(-1), lambda: self._move(1)):
            bar.addWidget(b)
        lay.addLayout(bar)

    def _set_target(self, row) -> None:
        key = (self.table.item(row, 0).text() if self.table.item(row, 0) else "").strip()
        text = METADATA_TARGETS.get(key, "XMP custom namespace" if key else "")
        item = QTableWidgetItem(text)
        item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
        self.table.setItem(row, 2, item)

    def _cell_changed(self, row, col) -> None:
        if col == 0:
            self.table.blockSignals(True)
            self._set_target(row)
            self.table.blockSignals(False)

    def add_row(self, key: str = "", value: str = "", focus: bool = True) -> None:
        """Append a key/value row; with focus, start editing it."""
        self.table.blockSignals(True)
        r = self.table.rowCount()
        self.table.insertRow(r)
        self.table.setItem(r, 0, QTableWidgetItem(key))
        self.table.setItem(r, 1, QTableWidgetItem(value))
        self._set_target(r)
        self.table.blockSignals(False)
        if focus:
            self.table.setCurrentCell(r, 1 if key else 0)
            self.table.editItem(self.table.item(r, 1 if key else 0))

    def _move(self, delta) -> None:
        r = self.table.currentRow()
        r2 = r + delta
        if r < 0 or not 0 <= r2 < self.table.rowCount():
            return
        rows = [
            (
                self.table.item(i, 0).text() if self.table.item(i, 0) else "",
                self.table.item(i, 1).text() if self.table.item(i, 1) else "",
            )
            for i in range(self.table.rowCount())
        ]
        rows[r], rows[r2] = rows[r2], rows[r]
        self.table.setRowCount(0)
        for k, v in rows:
            self.add_row(k, v, focus=False)
        self.table.setCurrentCell(r2, 0)

    def add_preset(self, key: str) -> None:
        """Add a row for a common key, or select it if it is already there."""
        if key in self.keys():
            self.table.setCurrentCell(self.keys().index(key), 1)
            return
        self.add_row(key)

    def keys(self) -> list[str]:
        """Every row's key, stripped (empty for rows with no key yet)."""
        out = []
        for r in range(self.table.rowCount()):
            it = self.table.item(r, 0)
            out.append(it.text().strip() if it else "")
        return out

    # ---- import / export / validation --------------------------------------------
    def to_dict(self) -> dict:
        """The spec's 'metadata' mapping; rows with no key are left out."""
        d = {}
        for r in range(self.table.rowCount()):
            k = self.table.item(r, 0).text().strip() if self.table.item(r, 0) else ""
            v = self.table.item(r, 1).text() if self.table.item(r, 1) else ""
            if k:
                d[k] = Quoted(v)
        return d

    def from_dict(self, data: dict | None, warnings: list[str]) -> None:
        """Load the spec's 'metadata' mapping, replacing the rows.

        Args:
            data:     the 'metadata' value from the spec.
            warnings: a problem with it is appended here.
        """
        self.table.setRowCount(0)
        if data is None:
            return
        if not isinstance(data, dict):
            warnings.append("'metadata' must be a mapping; it was ignored.")
            return
        for k, v in data.items():
            self.add_row(str(k), "" if v is None else str(v), focus=False)

    def validate(self) -> tuple[list[str], list[str]]:
        """Check the rows; returns (errors, warnings)."""
        errors, warnings = [], []
        keys = [k for k in self.keys() if k]
        for k in sorted({k for k in keys if keys.count(k) > 1}):
            errors.append(f"Metadata: key '{k}' appears more than once.")
        for r, k in enumerate(self.keys()):
            val = self.table.item(r, 1).text() if self.table.item(r, 1) else ""
            if k and not val:
                warnings.append(f"Metadata: '{k}' has an empty value.")
        return errors, warnings

