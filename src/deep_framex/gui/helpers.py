
"""Helper functions used throughout the GUI for YAML serialization, UTC conversion, and Qt widgets."""

from datetime import datetime, timezone
from pathlib import Path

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


def parse_iso(value) -> datetime | None:
    """ISO 8601 string (or YAML datetime) -> datetime, or None if unreadable.

    The result is naive when the value gives no UTC offset; callers decide
    whether to warn about that before treating it as UTC.
    """
    if isinstance(value, datetime):
        return value
    s = str(value).strip()
    if s[-1:] in ("Z", "z"):
        s = s[:-1] + "+00:00"
    try:
        return datetime.fromisoformat(s)
    except ValueError:
        return None


def iso_utc(dt: datetime) -> str:
    """datetime -> ISO 8601 UTC text ending in Z, keeping microseconds.

    A naive datetime is taken to be UTC.
    """
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc)
    s = dt.strftime("%Y-%m-%dT%H:%M:%S")
    if dt.microsecond % 1000:
        s += f".{dt.microsecond:06d}"
    elif dt.microsecond:
        s += f".{dt.microsecond // 1000:03d}"
    return s + "Z"


def to_qdt(value) -> QDateTime | None:
    """ISO 8601 string (or datetime) -> QDateTime holding the UTC fields.

    QDateTime stores milliseconds, so anything finer is dropped here; see
    utc_text() for keeping a loaded value exact.
    """
    dt = parse_iso(value)
    if dt is None:
        return None
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc)
    return make_qdt(dt.year, dt.month, dt.day, dt.hour, dt.minute, dt.second, dt.microsecond // 1000)


def from_qdt(q: QDateTime) -> str:
    q = q.toUTC()
    d, t = q.date(), q.time()
    s = f"{d.year():04d}-{d.month():02d}-{d.day():02d}T{t.hour():02d}:{t.minute():02d}:{t.second():02d}"
    if t.msec():
        s += f".{t.msec():03d}"
    return s + "Z"


def now_utc_iso(add_secs: int = 0) -> str:
    q = QDateTime.currentDateTimeUtc()
    q = q.addSecs(-q.time().second() + add_secs).addMSecs(-q.time().msec())
    return from_qdt(q)


class _NoScrollUnlessFocused:
    """Mixin: ignore the mouse wheel unless the widget has focus, so scrolling
    a form does not change the combo or date edit under the pointer."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def wheelEvent(self, event):
        if self.hasFocus():
            super().wheelEvent(event)
        else:
            event.ignore()


class NoScrollQDateTimeEdit(_NoScrollUnlessFocused, QDateTimeEdit):
    pass


class NoScrollComboBox(_NoScrollUnlessFocused, QComboBox):
    pass


def utc_edit(iso: str | None = None) -> QDateTimeEdit:
    w = NoScrollQDateTimeEdit()
    w.setCalendarPopup(True)
    w.setDisplayFormat("yyyy-MM-dd HH:mm:ss.zzz 'UTC'")
    # Without this the edit works in the machine's local time zone: it shows
    # 10:00Z as 05:00 under the 'UTC' label on an EST machine, and reading it
    # back shifts every time by the UTC offset.
    w.setTimeZone(QTimeZone.utc())
    set_utc(w, iso or now_utc_iso())
    return w


# --------------------------------------------------------------------------
# Keeping loaded values exact
# --------------------------------------------------------------------------
# Spin boxes round to their decimals and clamp to their range, and date edits
# keep only milliseconds.  Each widget remembers the value it was loaded with
# (as a Qt property, which survives PySide re-wrapping cell widgets), and the
# readers below return that value while the widget still shows it, so an
# unedited field saves back exactly as loaded.
_LOADED = "deepFramexLoaded"


def set_utc(edit: QDateTimeEdit, iso: str) -> None:
    """Show iso in a date edit and remember it."""
    edit.setDateTime(to_qdt(iso) or QDateTime.currentDateTimeUtc())
    edit.setProperty(_LOADED, iso)


def utc_text(edit: QDateTimeEdit) -> str:
    """The date edit's time as UTC text: the loaded text if it is unchanged."""
    current = from_qdt(edit.dateTime())
    loaded = edit.property(_LOADED)
    if loaded and (q := to_qdt(loaded)) is not None and from_qdt(q) == current:
        return loaded
    return current


def set_spin(spin, value) -> None:
    """Show value in a spin box and remember it."""
    spin.setValue(value)
    spin.setProperty(_LOADED, value)


def spin_value(spin):
    """The spin box's value: the loaded value if the box still shows it."""
    loaded = spin.property(_LOADED)
    current = spin.value()
    if loaded is None:
        return current
    shown = min(max(loaded, spin.minimum()), spin.maximum())
    if isinstance(spin, QDoubleSpinBox):
        step = 10 ** -spin.decimals()
        return loaded if abs(round(shown, spin.decimals()) - current) < step / 10 else current
    return loaded if int(shown) == current else current

    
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
        return spin_value(self.spin) if self.check.isChecked() else None

    def set_value(self, v):
        self.check.blockSignals(True)
        self.spin.blockSignals(True)
        if v is None:
            self.check.setChecked(False)
            self.spin.setEnabled(False)
        else:
            self.check.setChecked(True)
            self.spin.setEnabled(True)
            set_spin(self.spin, v)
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


def editable_combo(items=(), placeholder="") -> QComboBox:
    c = NoScrollComboBox()
    c.setEditable(True)
    c.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
    c.addItems(list(items))
    c.setCurrentIndex(-1)
    c.setEditText("")
    if placeholder:
        c.lineEdit().setPlaceholderText(placeholder)
    return c


def refill_combo(combo: QComboBox, items):
    """Replace a combo's items, keeping what it shows.

    An editable combo keeps the typed text, with no item selected.  A
    non-editable one keeps its current choice, which is added to the items
    if it is no longer among them.
    """
    cur = combo.currentText()
    items = [str(i) for i in items]
    if not combo.isEditable() and cur and cur not in items:
        items.append(cur)
    combo.blockSignals(True)
    combo.clear()
    combo.addItems(items)
    if combo.isEditable():
        combo.setCurrentIndex(-1)
        combo.setEditText(cur)
    else:
        combo.setCurrentText(cur)
    combo.blockSignals(False)


def split_source(text: str) -> list[str]:
    """The Source field as paths: one directory, or comma-separated video files."""
    text = text.strip()
    if not text:
        return []
    if Path(text).is_dir():
        return [text]
    return [p.strip() for p in text.split(",") if p.strip()]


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
