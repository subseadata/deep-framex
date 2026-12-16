
"""Editor tab for importing sensor CSV files and mapping their columns."""

import os
import copy
import csv
import re
from pathlib import Path

from PySide6.QtCore import (
    QRegularExpression,
    Qt,
)
from PySide6.QtGui import QRegularExpressionValidator
from PySide6.QtWidgets import (
    QAbstractItemView,
    QButtonGroup,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QRadioButton,
    QScrollArea,
    QSpinBox,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..config.spec_parser import _SENSOR_RESERVED, _parse_hms
from ..models.core import DISTANCE_COLUMN

from .helpers import (
    button,
    hint,
    arrow_buttons,
    make_table,
    utc_edit,
    now_utc_iso,
    remove_selected_row,
    OptionalNumber,
    Quoted,
    editable_combo,
    refill_combo,
    FlowList,
    parse_iso,
    iso_utc,
    set_utc,
    utc_text,
)


# --------------------------------------------------------------------------
# Constants
# --------------------------------------------------------------------------
RECOGNISED_NAMES = ["latitude", "longitude", "depth", "altitude", "heading", "pitch", "roll"]
NAME_RE = re.compile(r"^[A-Za-z0-9_]+$")

TIMESTAMP_FORMATS = [
    "",
    "%d/%m/%Y %H:%M:%S",
    "%m/%d/%Y %H:%M:%S",
    "%Y/%m/%d %H:%M:%S",
    "%d/%m/%Y %H:%M:%S.%f",
]

# Restricts typing in the time_shift field; _parse_hms is what validates it.
SHIFT_RE = QRegularExpression(r"^[+-]?\d{1,3}:[0-5]\d:[0-5]\d$")

# Keys inside a `sensors` entry that are NOT sensor-name mappings.
SENSOR_RESERVED = _SENSOR_RESERVED



# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------
def read_csv_preview(path: str, nrows: int = 6) -> list[list[str]]:
    """The first nrows rows of a CSV (header first), guessing the delimiter.

    Returns:
        The rows as lists of cells; empty if the file is missing or unreadable.
    """
    if not path or not os.path.isfile(path):
        return []
    try:
        with open(path, newline="", encoding="utf-8-sig", errors="replace") as f:
            sample = f.read(8192)
            f.seek(0)
            try:
                dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
            except csv.Error:
                dialect = csv.excel
            rows = []
            for row in csv.reader(f, dialect):
                rows.append(row)
                if len(rows) >= nrows:
                    break
            return rows
    except OSError:
        return []


# --------------------------------------------------------------------------
# Sensors tab
# --------------------------------------------------------------------------
class SensorsTab(QWidget):
    """Edits the spec's sensors list: one entry per CSV file, with its
    timestamp column(s) and format, the columns to read, an optional clock
    correction and an optional interpolation window.

    Each entry is held as a dict with keys file, ts (timestamp columns),
    ts_format, mappings ([name, CSV column] pairs), corr ("none", "shift" or
    "start"), shift, start and window.

    Attributes:
        base_dir: folder of the loaded spec, used to find CSVs given as
                  relative paths; None for a new spec.
    """

    def __init__(self) -> None:
        super().__init__()
        self._entries: list[dict] = []
        self._row = -1
        self._loading = False
        self._headers: list[str] = []
        self.base_dir: str | None = None  # folder of the loaded YAML (to resolve relative CSV paths)

        # ---- left: list of sensor files
        self.list = QListWidget()
        self.list.currentRowChanged.connect(self._on_row)
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.addWidget(QLabel("<b>Sensor files</b>"))
        ll.addWidget(self.list, 1)
        lb = QHBoxLayout()
        lb.addWidget(button("+ Add", self.add_entry))
        lb.addWidget(button("Duplicate", self.duplicate_entry))
        lb.addWidget(button("Delete", self.delete_entry))
        lb.addStretch(1)
        for b in arrow_buttons(lambda: self.move_entry(-1), lambda: self.move_entry(1)):
            lb.addWidget(b)
        ll.addLayout(lb)

        # ---- right: editor (scrollable)
        self.editor = QWidget()
        el = QVBoxLayout(self.editor)

        # file
        fg = QGroupBox("CSV file")
        fl = QVBoxLayout(fg)
        fr = QHBoxLayout()
        self.file_edit = QLineEdit()
        self.file_edit.setPlaceholderText("path/to/sensors.csv")
        self.file_edit.textChanged.connect(self._changed)
        self.file_edit.editingFinished.connect(self._refresh_headers)
        fr.addWidget(self.file_edit, 1)
        fr.addWidget(button("Browse…", self._browse))
        fl.addLayout(fr)
        self.preview = QTableWidget(0, 0)
        self.preview.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.preview.setMaximumHeight(150)
        self.preview.verticalHeader().setVisible(False)
        fl.addWidget(self.preview)
        el.addWidget(fg)

        # timestamp
        tg = QGroupBox("Timestamp")
        tl = QFormLayout(tg)
        self.ts_table = make_table(["Timestamp column(s) in the CSV"])
        self.ts_table.setMinimumHeight(80)
        tb = QHBoxLayout()
        tb.addWidget(button("+ Add column", self._add_ts_clicked))
        tb.addWidget(button("Remove", self._remove_ts_clicked))
        tb.addStretch(1)
        for b in arrow_buttons(lambda: self._move_ts(-1), lambda: self._move_ts(1)):
            tb.addWidget(b)
        ts_box = QVBoxLayout()
        ts_box.addWidget(self.ts_table)
        ts_box.addLayout(tb)
        tl.addRow(ts_box)
        tl.addRow(
            hint(
                "One column, or several (e.g. a date column then a time column): their "
                "values are joined with a space, in this order, before parsing."
            )
        )
        self.fmt = editable_combo(TIMESTAMP_FORMATS[1:], "auto-detect (ISO 8601, dotted dates)")
        tl.addRow("timestamp_format:", self.fmt)
        tl.addRow(
            hint(
                "Leave the format empty for ISO 8601 and dotted dates (01.09.2022 00:00:00). "
                "Slash-separated dates (01/09/2022) ALWAYS need a format. Timestamps without "
                "a timezone are assumed to be UTC."
            )
        )
        self.fmt.editTextChanged.connect(self._changed)
        el.addWidget(tg)

        # mappings
        mg = QGroupBox("Columns to read")
        ml = QVBoxLayout(mg)
        self.map_table = make_table(["Name used by the tool", "Column in the CSV"])
        ml.addWidget(self.map_table)
        mb = QHBoxLayout()
        mb.addWidget(button("+ Add column", self._add_map_clicked))
        mb.addWidget(button("Remove", self._remove_map_clicked))
        mb.addStretch(1)
        for b in arrow_buttons(lambda: self._move_map(-1), lambda: self._move_map(1)):
            mb.addWidget(b)
        ml.addLayout(mb)
        ml.addWidget(
            hint(
                "Names: letters, digits and underscores only. latitude, longitude, depth, "
                "altitude, heading, pitch and roll are written to EXIF / iFDO automatically; "
                "any other name goes to the XMP layer. Two files cannot use the same name."
            )
        )
        el.addWidget(mg)

        # clock correction
        cg = QGroupBox("Clock correction (this logger)")
        cl = QFormLayout(cg)
        self.rb_none = QRadioButton("None")
        self.rb_shift = QRadioButton("Shift (time_shift)")
        self.rb_start = QRadioButton("Set earliest reading (start_time)")
        self.rb_none.setChecked(True)
        self.corr_group = QButtonGroup(self)
        for rb in (self.rb_none, self.rb_shift, self.rb_start):
            self.corr_group.addButton(rb)
            rb.toggled.connect(self._corr_changed)
        cl.addRow(self.rb_none)
        self.shift_edit = QLineEdit()
        self.shift_edit.setPlaceholderText("-01:30:00  (signed HH:MM:SS)")
        self.shift_edit.setValidator(QRegularExpressionValidator(SHIFT_RE))
        self.shift_edit.textChanged.connect(self._changed)
        cl.addRow(self.rb_shift, self.shift_edit)
        self.start_edit = utc_edit()
        self.start_edit.dateTimeChanged.connect(self._changed)
        cl.addRow(self.rb_start, self.start_edit)
        cl.addRow(
            hint(
                "Use when the logger's clock disagreed with the video clock. Only one of the "
                "two can be used. Neither corrects clock drift; check with --plan."
            )
        )
        el.addWidget(cg)

        # interpolation window
        ig = QGroupBox("Interpolation")
        il = QFormLayout(ig)
        win = QSpinBox()
        win.setRange(1, 1000)
        win.setValue(2)
        self.window = OptionalNumber(win, "override")
        self.window.changed.connect(self._changed)
        il.addRow("interpolation_window:", self.window)
        il.addRow(hint("Readings used on each side of a frame. Unchecked = the global default (Settings tab)."))
        el.addWidget(ig)
        el.addStretch(1)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(self.editor)

        split = QSplitter(Qt.Orientation.Horizontal)
        split.addWidget(left)
        split.addWidget(scroll)
        split.setStretchFactor(0, 1)
        split.setStretchFactor(1, 3)
        lay = QVBoxLayout(self)
        lay.addWidget(split)
        self._populate(None)

    # ---- entries list ----------------------------------------------------
    @staticmethod
    def _new_entry() -> dict:
        return {
            "file": "",
            "ts": [""],  # timestamp column(s), joined with a space when several
            "ts_format": "",
            "mappings": [],
            "corr": "none",
            "shift": "",
            "start": now_utc_iso(),
            "window": None,
        }

    @staticmethod
    def _label(e: dict) -> str:
        name = Path(e["file"]).name if e["file"] else "(no file yet)"
        n = len([m for m in e["mappings"] if m[0]])
        return f"{name} · {n} column(s)"

    def _refresh_items(self) -> None:
        for i, e in enumerate(self._entries):
            self.list.item(i).setText(self._label(e))

    def add_entry(self) -> None:
        """Append an empty sensor entry and select it."""
        self._entries.append(self._new_entry())
        self.list.addItem(self._label(self._entries[-1]))
        self.list.setCurrentRow(len(self._entries) - 1)

    def duplicate_entry(self) -> None:
        """Insert a copy of the selected entry after it."""
        r = self.list.currentRow()
        if r < 0:
            return
        self._entries.insert(r + 1, copy.deepcopy(self._entries[r]))
        self.list.insertItem(r + 1, "")
        self._refresh_items()
        self.list.setCurrentRow(r + 1)

    def delete_entry(self) -> None:
        """Delete the selected entry."""
        r = self.list.currentRow()
        if r < 0:
            return
        del self._entries[r]
        self.list.takeItem(r)
        self._refresh_items()

    def move_entry(self, delta: int) -> None:
        """Move the selected entry up (delta -1) or down (+1)."""
        r = self.list.currentRow()
        r2 = r + delta
        if r < 0 or not 0 <= r2 < len(self._entries):
            return
        self._entries[r], self._entries[r2] = self._entries[r2], self._entries[r]
        self._refresh_items()
        self.list.setCurrentRow(r2)

    # ---- editor <-> model --------------------------------------------------
    def _on_row(self, row) -> None:
        self._row = row
        self._populate(self._entries[row] if 0 <= row < len(self._entries) else None)

    def _populate(self, e) -> None:
        self._loading = True
        self.map_table.setRowCount(0)
        self.ts_table.setRowCount(0)
        if e is None:
            self.editor.setEnabled(False)
            self.file_edit.setText("")
            self._headers = []
            self.preview.clear()
            self.preview.setRowCount(0)
            self.preview.setColumnCount(0)
        else:
            self.editor.setEnabled(True)
            self.file_edit.setText(e["file"])
            self._refresh_headers()
            for col in e["ts"]:
                self._add_ts_row(col)
            self.fmt.setEditText(e["ts_format"])
            for name, col in e["mappings"]:
                self._add_map_row(name, col)
            {"none": self.rb_none, "shift": self.rb_shift, "start": self.rb_start}[e["corr"]].setChecked(True)
            self.shift_edit.setText(e["shift"])
            set_utc(self.start_edit, e["start"])
            self.window.set_value(e["window"])
            self._update_enabled()
            self._highlight_clashes()
        self._loading = False

    def _collect(self) -> dict:
        maps = []
        for r in range(self.map_table.rowCount()):
            maps.append(
                [
                    self.map_table.cellWidget(r, 0).currentText().strip(),
                    self.map_table.cellWidget(r, 1).currentText(),
                ]
            )
        corr = "shift" if self.rb_shift.isChecked() else "start" if self.rb_start.isChecked() else "none"
        return {
            "file": self.file_edit.text().strip(),
            "ts": self._ts_columns(),
            "ts_format": self.fmt.currentText(),
            "mappings": maps,
            "corr": corr,
            "shift": self.shift_edit.text().strip(),
            "start": utc_text(self.start_edit),
            "window": self.window.value(),
        }

    def _changed(self, *_) -> None:
        if self._loading or not 0 <= self._row < len(self._entries):
            return
        self._entries[self._row] = self._collect()
        self.list.item(self._row).setText(self._label(self._entries[self._row]))
        self._highlight_clashes()

    def _update_enabled(self) -> None:
        self.shift_edit.setEnabled(self.rb_shift.isChecked())
        self.start_edit.setEnabled(self.rb_start.isChecked())

    def _corr_changed(self, *_) -> None:
        self._update_enabled()
        self._changed()

    # ---- csv headers ---------------------------------------------------------
    def _resolve(self, p: str) -> str:
        if not p:
            return ""
        cands = [Path(p).expanduser()]
        if self.base_dir and not cands[0].is_absolute():
            cands.append(Path(self.base_dir) / p)
        for c in cands:
            if c.is_file():
                return str(c)
        return ""

    def _browse(self) -> None:
        start = str(Path(self.file_edit.text()).parent) if self.file_edit.text() else ""
        path, _ = QFileDialog.getOpenFileName(
            self, "Sensor CSV", start, "CSV / text (*.csv *.tsv *.txt);;All files (*)"
        )
        if path:
            self.file_edit.setText(path)
            self._refresh_headers()

    def _refresh_headers(self) -> None:
        rows = read_csv_preview(self._resolve(self.file_edit.text().strip()))
        self._headers = rows[0] if rows else []
        # preview
        self.preview.clear()
        if rows:
            self.preview.setColumnCount(len(rows[0]))
            self.preview.setHorizontalHeaderLabels(rows[0])
            self.preview.setRowCount(len(rows) - 1)
            for r, row in enumerate(rows[1:]):
                for c, val in enumerate(row[: len(rows[0])]):
                    self.preview.setItem(r, c, QTableWidgetItem(val))
        else:
            self.preview.setRowCount(0)
            self.preview.setColumnCount(0)
        # combos
        for r in range(self.ts_table.rowCount()):
            refill_combo(self.ts_table.cellWidget(r, 0), self._headers)
        for r in range(self.map_table.rowCount()):
            refill_combo(self.map_table.cellWidget(r, 1), self._headers)

    # ---- timestamp column rows -------------------------------------------------
    def _ts_columns(self) -> list[str]:
        return [self.ts_table.cellWidget(r, 0).currentText() for r in range(self.ts_table.rowCount())]

    def _add_ts_row(self, col="") -> None:
        r = self.ts_table.rowCount()
        self.ts_table.insertRow(r)
        c = editable_combo(self._headers, "CSV column")
        c.setEditText(col)
        c.editTextChanged.connect(self._changed)
        self.ts_table.setCellWidget(r, 0, c)

    def _add_ts_clicked(self) -> None:
        if self._row < 0:
            return
        self._add_ts_row()
        self._changed()

    def _remove_ts_clicked(self) -> None:
        if remove_selected_row(self.ts_table):
            self._changed()

    def _move_ts(self, delta) -> None:
        r = self.ts_table.currentRow()
        r2 = r + delta
        if r < 0 or not 0 <= r2 < self.ts_table.rowCount():
            return
        cols = self._ts_columns()
        cols[r], cols[r2] = cols[r2], cols[r]
        self._loading = True  # rebuilding rows must not trigger commits
        self.ts_table.setRowCount(0)
        for col in cols:
            self._add_ts_row(col)
        self._loading = False
        self.ts_table.setCurrentCell(r2, 0)
        self._changed()

    # ---- mapping rows ----------------------------------------------------------
    def _add_map_row(self, name="", col="") -> None:
        r = self.map_table.rowCount()
        self.map_table.insertRow(r)
        n = editable_combo(RECOGNISED_NAMES, "e.g. depth")
        n.setEditText(name)
        c = editable_combo(self._headers, "CSV column")
        c.setEditText(col)
        n.editTextChanged.connect(self._changed)
        c.editTextChanged.connect(self._changed)
        self.map_table.setCellWidget(r, 0, n)
        self.map_table.setCellWidget(r, 1, c)

    def _add_map_clicked(self) -> None:
        if self._row < 0:
            return
        self._add_map_row()
        self._changed()

    def _remove_map_clicked(self) -> None:
        if remove_selected_row(self.map_table):
            self._changed()

    def _move_map(self, delta) -> None:
        r = self.map_table.currentRow()
        r2 = r + delta
        if r < 0 or not 0 <= r2 < self.map_table.rowCount():
            return
        maps = self._collect()["mappings"]
        maps[r], maps[r2] = maps[r2], maps[r]
        self._loading = True  # rebuilding rows must not trigger commits
        self.map_table.setRowCount(0)
        for name, col in maps:
            self._add_map_row(name, col)
        self._loading = False
        self.map_table.setCurrentCell(r2, 0)
        self._changed()

    def _highlight_clashes(self) -> None:
        others = set()
        for i, e in enumerate(self._entries):
            if i != self._row:
                others |= {m[0] for m in e["mappings"] if m[0]}
        for r in range(self.map_table.rowCount()):
            combo = self.map_table.cellWidget(r, 0)
            bad = combo.currentText().strip() in others
            combo.setStyleSheet("color: #c0392b;" if bad else "")
            combo.setToolTip("Another sensor file already uses this name." if bad else "")

    # ---- import / export / validation -------------------------------------------
    def has_position(self) -> bool:
        """True when one file maps both latitude and longitude: the library then
        derives distance_along from it, which interval_m rules need."""
        return any(
            {"latitude", "longitude"} <= {name for name, col in e["mappings"] if name and col}
            for e in self._entries
        )

    def names(self) -> list[str]:
        """Every mapped sensor name, in order, without repeats."""
        seen, out = set(), []
        for e in self._entries:
            for name, _ in e["mappings"]:
                if name and name not in seen:
                    seen.add(name)
                    out.append(name)
        return out

    def to_list(self, absolute_paths: bool = False) -> list[dict]:
        """Sensor entries as spec dicts.

        absolute_paths resolves each file the way the CSV preview does (as
        typed, then against the loaded spec's folder), so a run reads the same
        file the user previewed whatever directory it starts in.  Saving keeps
        the paths as typed so the spec stays portable.
        """
        out = []
        for e in self._entries:
            file = e["file"]
            if absolute_paths:
                resolved = self._resolve(file)
                if resolved:
                    file = str(Path(resolved).resolve())
            d = {"file": file}
            # One column is written as a plain string, several as [a, b, ...].
            d["timestamp"] = e["ts"][0] if len(e["ts"]) == 1 else FlowList(e["ts"])
            if e["ts_format"]:
                d["timestamp_format"] = Quoted(e["ts_format"])
            for name, col in e["mappings"]:
                if name and col:
                    d[name] = col
            if e["corr"] == "shift" and e["shift"]:
                d["time_shift"] = Quoted(e["shift"])
            elif e["corr"] == "start":
                d["start_time"] = Quoted(e["start"])
            if e["window"] is not None:
                d["interpolation_window"] = int(e["window"])
            out.append(d)
        return out

    def from_list(self, data: list | None, warnings: list[str]) -> None:
        """Load the spec's 'sensors' list, replacing the current entries.

        Args:
            data:     the 'sensors' value from the spec.
            warnings: problems found (skipped entries, unreadable values)
                      are appended here.
        """
        self._entries = []
        self._row = -1
        self.list.clear()
        for i, item in enumerate(data or [], 1):
            if not isinstance(item, dict):
                warnings.append(f"Sensor entry {i} skipped: it must be a mapping.")
                continue
            e = self._new_entry()
            e["file"] = str(item.get("file", "") or "")
            ts = item.get("timestamp", "")
            if isinstance(ts, list):
                e["ts"] = [str(col) for col in ts] or [""]
            else:
                e["ts"] = [str(ts or "")]
            e["ts_format"] = str(item.get("timestamp_format", "") or "")
            if "time_shift" in item:
                e["corr"] = "shift"
                e["shift"] = str(item["time_shift"])
                if "start_time" in item:
                    warnings.append(f"Sensor entry {i}: both time_shift and start_time were set; start_time was ignored.")
            elif "start_time" in item:
                dt = parse_iso(item["start_time"])
                if dt is None:
                    warnings.append(f"Sensor entry {i}: start_time could not be read and was dropped.")
                else:
                    if dt.tzinfo is None:
                        warnings.append(
                            f"Sensor entry {i}: start_time has no timezone; it was read as UTC "
                            "and will be saved with Z."
                        )
                    e["corr"] = "start"
                    e["start"] = iso_utc(dt)
            if item.get("interpolation_window") is not None:
                try:
                    e["window"] = int(item["interpolation_window"])
                except (TypeError, ValueError):
                    warnings.append(f"Sensor entry {i}: interpolation_window is not an integer and was dropped.")
            e["mappings"] = [[str(k), str(v)] for k, v in item.items() if k not in SENSOR_RESERVED]
            self._entries.append(e)
            self.list.addItem(self._label(e))
        if self._entries:
            self.list.setCurrentRow(0)
        else:
            self._populate(None)

    def validate(self) -> tuple[list[str], list[str]]:
        """Check the entries; returns (errors, warnings)."""
        errors, warnings = [], []
        owners: dict[str, list[str]] = {}
        for i, e in enumerate(self._entries, 1):
            tag = f"Sensor {i} ({Path(e['file']).name or 'no file'})"
            if not e["file"]:
                errors.append(f"{tag}: choose the CSV file.")
            elif not self._resolve(e["file"]):
                warnings.append(f"{tag}: the CSV file '{e['file']}' was not found.")
            if not e["ts"]:
                errors.append(f"{tag}: add the timestamp column.")
            elif not all(col.strip() for col in e["ts"]):
                errors.append(f"{tag}: choose a CSV column in every timestamp row, or remove the empty row.")
            if e["corr"] == "shift":
                try:
                    _parse_hms(e["shift"])
                except ValueError:
                    errors.append(f"{tag}: time_shift must look like -01:30:00 (signed HH:MM:SS).")
            if not [m for m in e["mappings"] if m[0]]:
                warnings.append(f"{tag}: no columns are mapped.")
            for name, col in e["mappings"]:
                if not name and not col:
                    continue
                if not name or not col:
                    errors.append(f"{tag}: every row needs both a name and a CSV column.")
                    continue
                if not NAME_RE.match(name):
                    errors.append(f"{tag}: name '{name}' may only contain letters, digits and underscores.")
                elif name in SENSOR_RESERVED:
                    errors.append(f"{tag}: '{name}' is a reserved key and cannot be used as a sensor name.")
                elif name == DISTANCE_COLUMN:
                    errors.append(
                        f"{tag}: '{DISTANCE_COLUMN}' is reserved: it is derived from latitude and "
                        "longitude. Map your column under another name (e.g. 'nav_distance')."
                    )
                owners.setdefault(name, []).append(tag)
        for name, tags in owners.items():
            if len(tags) > 1:
                errors.append(f"Name '{name}' is mapped more than once: {', '.join(tags)}.")
        return errors, warnings
