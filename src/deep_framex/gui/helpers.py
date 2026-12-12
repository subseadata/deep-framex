
"""Helper functions used throughout the GUI for YAML serialization, UTC conversion, and Qt widgets."""

from datetime import datetime, timezone
import yaml

from PySide6.QtCore import (
    QDate,
    QDateTime,
    Qt,
    QTime,
    QTimeZone,
    Signal,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QDateTimeEdit,
    QDoubleSpinBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableWidget,
    QWidget,
)


# --------------------------------------------------------------------------
# YAML helpers
# --------------------------------------------------------------------------
class Quoted(str):
    """String that is always written with double quotes."""


class FlowList(list):
    """List written in [a, b] flow style."""


class SpecDumper(yaml.SafeDumper):
    def increase_indent(self, flow=False, indentless=False):  # indent list items
        return super().increase_indent(flow, False)


SpecDumper.add_representer(
    Quoted,
    lambda d, v: d.represent_scalar("tag:yaml.org,2002:str", str(v), style='"'),
)
SpecDumper.add_representer(
    FlowList,
    lambda d, v: d.represent_sequence("tag:yaml.org,2002:seq", list(v), flow_style=True),
)


def dump_spec(spec: dict) -> str:
    body = yaml.dump(
        spec,
        Dumper=SpecDumper,
        sort_keys=False,
        default_flow_style=False,
        allow_unicode=True,
        width=1000,
    )
    # blank line between top-level sections
    out, first = [], True
    for line in body.splitlines():
        if line and line[0] not in " -#":
            if not first:
                out.append("")
            first = False
        out.append(line)
    return "# deep-framex extraction spec (written by spec_editor.py)\n" + "\n".join(out) + "\n"



# --------------------------------------------------------------------------
# Date/time helpers (everything is UTC)
# --------------------------------------------------------------------------
def make_qdt(y, mo, d, h, mi, s, ms=0) -> QDateTime:
    date, time = QDate(y, mo, d), QTime(h, mi, s, ms)
    try:
        return QDateTime(date, time, QTimeZone.utc())
    except TypeError:  # older PySide6
        return QDateTime(date, time, Qt.TimeSpec.UTC)


def to_qdt(value) -> QDateTime | None:
    """ISO 8601 string (or datetime) -> QDateTime holding the UTC fields."""
    if isinstance(value, datetime):
        dt = value
    else:
        s = str(value).strip()
        if s[-1:] in ("Z", "z"):
            s = s[:-1] + "+00:00"
        try:
            dt = datetime.fromisoformat(s)
        except ValueError:
            return None
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc)
    return make_qdt(dt.year, dt.month, dt.day, dt.hour, dt.minute, dt.second, dt.microsecond // 1000)


def from_qdt(q: QDateTime) -> str:
    d, t = q.date(), q.time()
    s = f"{d.year():04d}-{d.month():02d}-{d.day():02d}T{t.hour():02d}:{t.minute():02d}:{t.second():02d}"
    if t.msec():
        s += f".{t.msec():03d}"
    return s + "Z"


def now_utc_iso(add_secs: int = 0) -> str:
    q = QDateTime.currentDateTimeUtc()
    q = q.addSecs(-q.time().second() + add_secs).addMSecs(-q.time().msec())
    return from_qdt(q)


class NoScrollQDateTimeEdit(QDateTimeEdit):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def wheelEvent(self, event):
        if self.hasFocus():
            super().wheelEvent(event)
        else:
            event.ignore()

def utc_edit(iso: str | None = None) -> QDateTimeEdit:
    w = NoScrollQDateTimeEdit()
    w.setCalendarPopup(True)
    w.setDisplayFormat("yyyy-MM-dd HH:mm:ss.zzz 'UTC'")
    w.setDateTime(to_qdt(iso or now_utc_iso()) or QDateTime.currentDateTimeUtc())
    return w

    
# --------------------------------------------------------------------------
# Small widget helpers
# --------------------------------------------------------------------------
class OptionalNumber(QWidget):
    """A checkbox + spin box. value() is None while the checkbox is off."""

    changed = Signal()

    def __init__(self, spin, label="", parent=None):
        super().__init__(parent)
        self.spin = spin
        self.check = QCheckBox(label)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.check)
        lay.addWidget(spin, 1)
        spin.setEnabled(False)
        self.check.toggled.connect(self._toggled)
        spin.valueChanged.connect(lambda *_: self.changed.emit())

    def _toggled(self, on):
        self.spin.setEnabled(on)
        self.changed.emit()

    def value(self):
        return self.spin.value() if self.check.isChecked() else None

    def set_value(self, v):
        self.check.blockSignals(True)
        self.spin.blockSignals(True)
        if v is None:
            self.check.setChecked(False)
            self.spin.setEnabled(False)
        else:
            self.check.setChecked(True)
            self.spin.setEnabled(True)
            self.spin.setValue(v)
        self.check.blockSignals(False)
        self.spin.blockSignals(False)


def number_spin(decimals=3, lo=-1e9, hi=1e9, suffix="", value=0.0) -> QDoubleSpinBox:
    s = QDoubleSpinBox()
    s.setDecimals(decimals)
    s.setRange(lo, hi)
    s.setSuffix(suffix)
    s.setValue(value)
    s.setStepType(QDoubleSpinBox.StepType.AdaptiveDecimalStepType)
    return s


class NoScrollComboBox(QComboBox):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def wheelEvent(self, event):
        if self.hasFocus():
            super().wheelEvent(event)
        else:
            event.ignore()

def editable_combo(items=(), placeholder="") -> QComboBox:
    c = NoScrollComboBox()
    c.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
    c.setEditable(True)
    c.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
    c.addItems(list(items))
    c.setCurrentIndex(-1)
    c.setEditText("")
    if placeholder:
        c.lineEdit().setPlaceholderText(placeholder)
    return c


def refill_combo(combo: QComboBox, items):
    """Replace the items of a non-editable combo, keeping the current choice."""
    cur = combo.currentText()
    items = list(items)
    if cur and cur not in items:
        items.append(cur)
    combo.blockSignals(True)
    combo.clear()
    combo.addItems(items)
    combo.setCurrentText(cur)
    combo.blockSignals(False)


def _select_row_of(table: QTableWidget, widget):
    """When focus lands inside a cell widget, make that cell the current one.

    Cell widgets (combos, date pickers...) swallow the click, so without this
    the table never learns which row the user is working on and the
    Remove / ↑ / ↓ buttons would act on the wrong row.
    """
    try:
        if widget is None or not table.isAncestorOf(widget):
            return
        w = widget
        while w is not None and w.parentWidget() is not table.viewport():
            w = w.parentWidget()
        if w is None:
            return
        idx = table.indexAt(w.pos())
        if idx.isValid():
            table.setCurrentCell(idx.row(), idx.column())
    except RuntimeError:  # table already deleted
        pass


def make_table(headers) -> QTableWidget:
    t = QTableWidget(0, len(headers))
    QApplication.instance().focusChanged.connect(lambda _old, new, t=t: _select_row_of(t, new))
    t.setHorizontalHeaderLabels(headers)
    t.verticalHeader().setVisible(False)
    t.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    t.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    for c in range(len(headers)):
        t.horizontalHeader().setSectionResizeMode(c, QHeaderView.ResizeMode.Stretch)
    t.verticalHeader().setDefaultSectionSize(32)
    t.setMinimumHeight(110)
    return t


def remove_selected_row(table: QTableWidget) -> bool:
    row = table.currentRow()
    if row < 0:
        row = table.rowCount() - 1
    if row < 0:
        return False
    table.removeRow(row)
    return True


def button(text, slot, tip="", width=None) -> QPushButton:
    b = QPushButton(text)
    b.clicked.connect(lambda *_: slot())
    if tip:
        b.setToolTip(tip)
    if width:
        b.setFixedWidth(width)
    return b


def arrow_buttons(up_slot, down_slot):
    """Small ↑ / ↓ buttons used next to every reorderable list or table."""
    return (
        button("↑", up_slot, "Move up", width=30),
        button("↓", down_slot, "Move down", width=30),
    )


def hint(text) -> QLabel:
    lab = QLabel(text)
    lab.setWordWrap(True)
    lab.setStyleSheet("color: gray;")
    return lab
