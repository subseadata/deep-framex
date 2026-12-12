
"""Editor tab for video start-time metadata and filename-derived timestamps."""

import copy
import re
from datetime import datetime, timezone, timedelta
from pathlib import Path
 
from PySide6.QtCore import (
    Qt,
    Signal,
    QThread,
    QTimer,
    QObject,
)
from PySide6.QtCore import QTimer, Qt
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QRadioButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
    QProgressBar
)
 
from ..extraction.video_reader import probe_video
from ..config.timestamp_discovery import parse_filename
from ..config.video_discovery import VIDEO_EXTENSIONS
 
from .helpers import (
    button,
    to_qdt,
    remove_selected_row,
    Quoted,
)
 

# --------------------------------------------------------------------------
# Spec file helpers
# --------------------------------------------------------------------------
 
_OFFSET_RE = re.compile(r"^([+-]?)(\d+):([0-5]?\d):([0-5]?\d)$")
_TZ_RE = re.compile(r"(Z|[+-]\d{2}:?\d{2})$", re.IGNORECASE)
 
 
def parse_offset(text) -> timedelta | None:
    """Signed HH:MM:SS (hours may exceed 24) -> timedelta; None if malformed."""
    m = _OFFSET_RE.match(str(text).strip())
    if not m:
        return None
    sign = -1 if m.group(1) == "-" else 1
    return sign * timedelta(hours=int(m.group(2)), minutes=int(m.group(3)), seconds=int(m.group(4)))
 
 
def format_offset(td: timedelta) -> str:
    """Format a duration as signed ``HH:MM:SS`` text for the YAML spec."""
    total = int(round(td.total_seconds()))
    sign = "-" if total < 0 else ""
    h, rem = divmod(abs(total), 3600)
    m, sec = divmod(rem, 60)
    return f"{sign}{h:02d}:{m:02d}:{sec:02d}"
 
 
def as_iso_utc(value) -> str:
    """Normalize a YAML datetime or string to ISO 8601 text ending in ``Z``."""
    if isinstance(value, datetime):
        if value.tzinfo is not None:
            value = value.astimezone(timezone.utc)
        text = value.strftime("%Y-%m-%dT%H:%M:%S")
        if value.microsecond:
            text += f".{value.microsecond:06d}"
        return text + "Z"
    return str(value)
 
 
# --------------------------------------------------------------------------
# Helper functions
# --------------------------------------------------------------------------
  
class ParseResult:
    def __init__(self, extracted: str | None = None,
                 converted: str | None = None,
                 error: str | None = None):
        self.extracted = extracted
        self.converted = converted
        self.error = error
 
 
class VideoProbeCache:
    def __init__(self, extracted: datetime | None = None, error: str | None = None):
        self.extracted = extracted
        self.error = error
 

def parse_filename_overrride(
    filename: str,
    mode: str,
    separator: str,
    group_number: int,
    start_char: int,
    end_char: int,
    time_format: str,
    offset: timedelta,
    regex: str,
    video_start_times: dict[str, str] = {},
    probe_cache: VideoProbeCache | None = None,
) -> ParseResult:
    """Resolve one video's preview timestamp from manual, metadata, or filename data.
 
    Manual ``video_start_times`` entries take precedence. Metadata mode uses
    the cached probe result; other modes delegate extraction and parsing to
    :func:`parse_filename`.
 
    Returns a ``ParseResult`` with extracted/converted values or an error for
    display in the preview table.
    """
    try:
        video_start_time = video_start_times.get(filename.name)
        if video_start_time is not None:
            try:
                _ = datetime.fromisoformat(video_start_time)
            except ValueError as exc:
                return ParseResult(extracted=video_start_time,
                    error=f"Invalid video_start_time for {filename.name}: {exc}"
                )
            return ParseResult(extracted=video_start_time, converted=video_start_time)
 
        elif mode == "metadata":
            parsed = probe_cache.extracted
            probe_error = probe_cache.error
            if probe_error:
                return ParseResult(error=probe_error)
            result = parsed.strftime("%Y-%m-%dT%H:%M:%SZ")
            return ParseResult(extracted=result, converted=result)
        
        else:
            result = parse_filename(filename.name, mode=mode, format=time_format, offset=offset,
                                  separator=separator, group_number=group_number, start_char=start_char,
                                  end_char=end_char, regex=regex)
            if result.error:
                return ParseResult(extracted=result.extracted, error=result.error)
            else:
                return ParseResult(extracted=result.extracted,
                                   converted=result.parsed.strftime(time_format))

    except Exception as exc:  # bad regex, group missing, ...
        return ParseResult(error=str(exc))

     
class ProbeWorker(QObject):
    """Probe a batch of videos in a separate thread and emit cached results."""

    finished = Signal(object)
 
    def __init__(self, files: list[Path]):
        super().__init__()
        self.files = files
 
    def _try_probe(self, path: Path) -> VideoProbeCache:
        try:
            return VideoProbeCache(probe_video(path).utc_start)
        except Exception as exc:
            return VideoProbeCache(error=str(exc))
 
    def run(self):
        results = [self._try_probe(path) for path in self.files]
        self.finished.emit(results)
 
  
class FilenameTimeSettings(QWidget):
    """Left panel: how to find and read the timestamp inside the filename."""

    settings_changed = Signal()
 
    def __init__(self, schedule_preview):
        super().__init__()
        main_layout = QVBoxLayout(self)
 
        # ---- extraction mode
        mode_group = QGroupBox("Timestamp extraction")
        mode_layout = QVBoxLayout(mode_group)
 
        self.metadata_radio = QRadioButton("Use video metadata (creation_time)")
        self.metadata_radio.setChecked(True)
        self.metadata_loading = QProgressBar()
        self.metadata_loading.setRange(0, 0)
        self.metadata_loading.setFixedHeight(3)
        self.metadata_loading.setVisible(False)
        sp = self.metadata_loading.sizePolicy()
        sp.setRetainSizeWhenHidden(True)
        self.metadata_loading.setSizePolicy(sp)
 
        self.separator_radio = QRadioButton("Split filename by separator")
        self.separator_widget = QWidget()
        sep_layout = QFormLayout(self.separator_widget)
        self.separator_edit = QLineEdit("_")
        self.separator_edit.setMaxLength(5)
        self.group_spin = QSpinBox()
        self.group_spin.setRange(1, 999)
        self.group_spin.setValue(2)
        sep_layout.addRow("Separator:", self.separator_edit)
        sep_layout.addRow("Time group:", self.group_spin)
 
        self.range_radio = QRadioButton("Use character range")
        self.range_widget = QWidget()
        range_layout = QFormLayout(self.range_widget)
        self.start_spin = QSpinBox()
        self.start_spin.setRange(1, 255)
        self.end_spin = QSpinBox()
        self.end_spin.setRange(2, 255)
        self.end_spin.setValue(15)
        range_layout.addRow("Start character:", self.start_spin)
        range_layout.addRow("End character:", self.end_spin)
 
        self.regex_radio = QRadioButton("Regex (advanced)")
        self.regex_widget = QWidget()
        regex_layout = QFormLayout(self.regex_widget)
        self.regex_edit = QLineEdit("")
        regex_layout.addRow("Regex:", self.regex_edit)
 
        for w in (
            self.metadata_radio, self.metadata_loading,
            self.separator_radio, self.separator_widget,
            self.range_radio, self.range_widget,
            self.regex_radio, self.regex_widget,
        ):
            mode_layout.addWidget(w)
        main_layout.addWidget(mode_group)
 
        # ---- timestamp format + offset
        self.time_group = QGroupBox("Timestamp settings")
        time_layout = QFormLayout(self.time_group)
        time_layout.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapAllRows)
        self.format_edit = QLineEdit("%Y%m%dT%H%M%S")
        self.format_edit.setToolTip("Python datetime format. Example: %Y%m%dT%H%M%S")
 
        offset_row = QHBoxLayout()
        self.offset_day = self._offset_spin(" d", "Days")
        self.offset_hour = self._offset_spin(" h", "Hours")
        self.offset_min = self._offset_spin(" m", "Minutes")
        self.offset_sec = self._offset_spin(" s", "Seconds")
        for sp in (self.offset_day, self.offset_hour, self.offset_min, self.offset_sec):
            offset_row.addWidget(sp)
        time_layout.addRow("Time format:", self.format_edit)
        time_layout.addRow("Time offset:", offset_row)
        main_layout.addWidget(self.time_group)
 
        help_label = QLabel(
            "<b>Format examples:</b><br>"
            "%Y%m%d_%H%M%S → 20261008_143025<br>"
            "%Y-%m-%dT%H%M%S → 2026-10-08T143025<br>"
            "%Y%m%d%H%M%S → 20261008143025<br><br>"
            "<b>Regex examples:</b><br>"
            "_(.*?)- → between underscores and hyphen<br>"
            "_(.*?_.*?)_ → between first and third underscores"
        )
        help_label.setWordWrap(True)
        main_layout.addWidget(help_label)
        main_layout.addStretch()
 
        self.video_start_times_dialog = VideoStartTimesDialog(self)
        self.video_start_times_dialog.mappings_changed.connect(schedule_preview)
        button_manual_times = button("Edit manual video start times", self._show_video_start_times_dialog)
        main_layout.addWidget(button_manual_times)
 
        # ---- signals
        for radio in (
            self.metadata_radio,
            self.separator_radio,
            self.range_radio,
            self.regex_radio,
        ):
            radio.toggled.connect(self._update_mode)
        for widget in (
            self.separator_edit, self.group_spin, self.start_spin, self.end_spin,
            self.format_edit, self.regex_edit,
            self.offset_day, self.offset_hour, self.offset_min, self.offset_sec,
        ):
            if isinstance(widget, QSpinBox):
                widget.valueChanged.connect(self.settings_changed)
            else:
                widget.textChanged.connect(self.settings_changed)
        self._update_mode()
 
    @staticmethod
    def _offset_spin(suffix, tip) -> QSpinBox:
        """Create one signed offset component with a shared numeric range."""
        sp = QSpinBox()
        sp.setRange(-172800, 172800)
        sp.setSuffix(suffix)
        sp.setToolTip(tip)
        return sp
 
    def _update_mode(self, *_):
        self.time_group.setEnabled(not self.metadata_radio.isChecked())
        self.separator_widget.setEnabled(self.separator_radio.isChecked())
        self.range_widget.setEnabled(self.range_radio.isChecked())
        self.regex_widget.setEnabled(self.regex_radio.isChecked())
        self.settings_changed.emit()
 
    def get_settings(self) -> dict:
        offset = timedelta(
            days=self.offset_day.value(),
            hours=self.offset_hour.value(),
            minutes=self.offset_min.value(),
            seconds=self.offset_sec.value(),
        )
        if self.metadata_radio.isChecked():
            mode = "metadata"
        elif self.separator_radio.isChecked():
            mode = "separator"
        elif self.range_radio.isChecked():
            mode = "range"
        else:
            mode = "regex"
        return {
            "mode": mode,
            "separator": self.separator_edit.text(),
            "group_number": self.group_spin.value(),
            "start_char": self.start_spin.value(),
            "end_char": self.end_spin.value(),
            "time_format": self.format_edit.text(),
            "offset": offset,
            "regex": self.regex_edit.text(),
        }
 
    def set_settings(self, mode, *, separator=None, group_number=None, start_char=None,
                     end_char=None, time_format=None, regex=None, offset=None):
        """Fill the panel (tab conventions: zero-based start, exclusive end).
        Arguments left as None are not touched."""
        {
            "metadata": self.metadata_radio,
            "separator": self.separator_radio,
            "range": self.range_radio,
            "regex": self.regex_radio,
        }[mode].setChecked(True)
        if separator is not None:
            self.separator_edit.setText(separator)
        if group_number is not None:
            self.group_spin.setValue(group_number)
        if start_char is not None:
            self.start_spin.setValue(start_char)
        if end_char is not None:
            self.end_spin.setValue(end_char)
        if time_format is not None:
            self.format_edit.setText(time_format)
        if regex is not None:
            self.regex_edit.setText(regex)
        if offset is not None:
            total = int(round(offset.total_seconds()))
            sign = -1 if total < 0 else 1
            h, rem = divmod(abs(total), 3600)
            m, sec = divmod(rem, 60)
            self.offset_day.setValue(0)
            self.offset_hour.setValue(sign * h)
            self.offset_min.setValue(sign * m)
            self.offset_sec.setValue(sign * sec)
 
    def get_video_start_times(self) -> dict[str, str]:
        return self.video_start_times_dialog.mappings()
 
    def _show_video_start_times_dialog(self):
        self.video_start_times_dialog.show()
        self.video_start_times_dialog.raise_()
        self.video_start_times_dialog.activateWindow()
 

class VideoStartTimesDialog(QDialog):
    """Separate dialog for editing manual UTC start times keyed by video basename."""

    mappings_changed = Signal()
 
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Manual video start times")
        self.resize(560, 300)
 
        layout = QVBoxLayout(self)
        info = QLabel("Enter a filename (basename only) and an ISO 8601 UTC start time, "
                    "for example 2025-11-15T10:00:00Z.\n Values listed here will override "
                    "the video metadata or timestamps from filenames.")
        layout.addWidget(info)
 
        self.video_start_times_table = QTableWidget(0, 2)
        self.video_start_times_table.setHorizontalHeaderLabels(
            ["Filename", "Video start time"]
        )
        self.video_start_times_table.verticalHeader().setVisible(False)
        self.video_start_times_table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        mapping_header = self.video_start_times_table.horizontalHeader()
        mapping_header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        mapping_header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.video_start_times_table.itemChanged.connect(
            lambda *_: self.mappings_changed.emit()
        )
        layout.addWidget(self.video_start_times_table)
 
        buttons = QHBoxLayout()
        buttons.addWidget(button("Add mapping", self.add_mapping))
        buttons.addWidget(button("Remove mapping", self.remove_mapping))
        buttons.addStretch()
        buttons.addWidget(button("Close", self.close))
        layout.addLayout(buttons)
 
    def mappings(self) -> dict[str, str]:
        mappings = {}
        for row in range(self.video_start_times_table.rowCount()):
            filename_item = self.video_start_times_table.item(row, 0)
            start_time_item = self.video_start_times_table.item(row, 1)
            filename = filename_item.text().strip() if filename_item else ""
            start_time = start_time_item.text().strip() if start_time_item else ""
            if filename and start_time:
                mappings[Path(filename).name] = start_time
        return mappings
 
    def rows(self) -> list[tuple[str, str]]:
        """Every row as typed (stripped), including incomplete ones."""
        out = []
        for row in range(self.video_start_times_table.rowCount()):
            f = self.video_start_times_table.item(row, 0)
            t = self.video_start_times_table.item(row, 1)
            out.append((f.text().strip() if f else "", t.text().strip() if t else ""))
        return out
 
    def set_mappings(self, mappings: dict[str, str]):
        table = self.video_start_times_table
        table.blockSignals(True)  # one preview refresh at the end, not one per cell
        table.setRowCount(0)
        for name, start_time in mappings.items():
            row = table.rowCount()
            table.insertRow(row)
            table.setItem(row, 0, QTableWidgetItem(name))
            table.setItem(row, 1, QTableWidgetItem(start_time))
        table.blockSignals(False)
        self.mappings_changed.emit()
 
    def add_mapping(self):
        row = self.video_start_times_table.rowCount()
        self.video_start_times_table.insertRow(row)
        self.video_start_times_table.setItem(row, 0, QTableWidgetItem(""))
        self.video_start_times_table.setItem(row, 1, QTableWidgetItem(""))
        self.video_start_times_table.setCurrentCell(row, 0)
        self.video_start_times_table.editItem(
            self.video_start_times_table.item(row, 0)
        )
 
    def remove_mapping(self):
        if remove_selected_row(self.video_start_times_table):
            self.mappings_changed.emit()
 

# --------------------------------------------------------------------------
# Start Time tab
# --------------------------------------------------------------------------
class StartTimeTab(QWidget):
    def __init__(self, source: str | None = None):
        super().__init__()
        self.video_files: list[Path] = []
        self._probe_cache: dict[str, str] = {}
        self._valid_count = 0
        self._preview_thread: QThread | None = None
        self._worker: ProbeWorker | None = None
        self._block_extra: dict = {}  # unknown keys of video_times_from_filename, kept verbatim
 
        self.source = source
 
        # Reused brushes (avoids creating a QColor per cell on every refresh).
        self._brush_error = QBrush(QColor("#b00020"))
        self._brush_ok = QBrush(QColor("#087f23"))
        self._brush_default = QBrush()  # NoBrush -> theme default colour
 
        # Debounce: wait for the user to stop typing before re-parsing every filename.
        self._preview_timer = QTimer(self)
        self._preview_timer.setSingleShot(True)
        self._preview_timer.setInterval(150)
        self._preview_timer.timeout.connect(self.refresh_preview)
 
        main_layout = QVBoxLayout(self)
 
        # ---- settings + table
        content_layout = QHBoxLayout()
        self.settings = FilenameTimeSettings(self.schedule_preview)
        self.settings.setMaximumWidth(360)
        self.settings.settings_changed.connect(self.schedule_preview)
        content_layout.addWidget(self.settings)
 
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(
            ["File", "Extracted timestamp", "New timestamp", "Status"]
        )
        header = self.table.horizontalHeader()
        for col in range(4):
            header.setSectionResizeMode(col, QHeaderView.ResizeMode.Interactive)
        header.resizeSection(0, 320)
        header.resizeSection(1, 170)
        header.resizeSection(2, 170)
        header.setStretchLastSection(True)
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        content_layout.addWidget(self.table, 1)
        main_layout.addLayout(content_layout, 1)
 
 
 
 
    # ---- folder / files ---------------------------------------------------------
    def refresh_files(self):
        folder_text = self.source.text().strip()
        if not folder_text:
            return
        folder = Path(folder_text)
        if not folder.is_dir():
            files_list = folder_text.split(",")
            self.video_files = [Path(p) for p in files_list]
        else:
            self.video_files = sorted(
                (p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in VIDEO_EXTENSIONS),
                key=lambda p: p.name.lower(),
            )
        self._probe_cache.clear()
        self.populate_table()
 
        self._preview_thread = QThread(self)
        self._preview_worker = ProbeWorker(self.video_files)
        self._preview_worker.moveToThread(self._preview_thread)
 
        self._preview_thread.started.connect(self._preview_worker.run)
        self._preview_worker.finished.connect(self._apply_probe_results)
        self._preview_worker.finished.connect(self._preview_thread.quit)
        self._preview_worker.finished.connect(self._preview_worker.deleteLater)
        self._preview_thread.finished.connect(self._preview_thread.deleteLater)
 
        self.settings.metadata_loading.setVisible(True)
        self._preview_thread.start()
 
 
    def _apply_probe_results(self, results):
        self.settings.metadata_loading.setVisible(False)
        self._probe_cache = results
        self.refresh_preview()
 
    def populate_table(self):
        self.table.setUpdatesEnabled(False)
        try:
            self.table.setRowCount(len(self.video_files))
            for row, path in enumerate(self.video_files):
                name_item = QTableWidgetItem(path.name)
                name_item.setData(Qt.ItemDataRole.UserRole, str(path))
                self.table.setItem(row, 0, name_item)
                for col in (1, 2, 3):
                    self.table.setItem(row, col, QTableWidgetItem(""))
        finally:
            self.table.setUpdatesEnabled(True)
 
    # ---- parsing -----------------------------------------------------------------
    def schedule_preview(self):
        """Restart the debounce timer; the real refresh happens on timeout."""
        self._preview_timer.start()
 
    def _manual_video_start_times(self) -> dict[str, str]:
        return self.settings.get_video_start_times()
 
    def _parse_settings(self) -> dict:
        settings = self.settings.get_settings()
        settings["video_start_times"] = self._manual_video_start_times()
        return settings
 
    def _parse_all(self) -> list[ParseResult]:
        settings = self._parse_settings()
        return [parse_filename_overrride(filename=f, probe_cache=p, **settings) for f, p in zip(self.video_files, self._probe_cache)]
 
    def refresh_preview(self):
        self._preview_timer.stop()
        if not self.video_files:
            self._valid_count = 0
            return
 
        results = self._parse_all()
        
        valid_count = 0
        self.table.setUpdatesEnabled(False)  # no repaints while filling
        try:
            for row, result in enumerate(results):
                extracted_item = self.table.item(row, 1)
                converted_item = self.table.item(row, 2)
                status_item = self.table.item(row, 3)
                extracted_item.setText(result.extracted)
                converted_item.setText(result.converted)
                if result.error:
                    status_item.setText(result.error)
                    status_item.setToolTip(result.error)
                    for it in (extracted_item, converted_item, status_item):
                        it.setForeground(self._brush_error)
                else:
                    status_item.setText("Ready")
                    status_item.setToolTip("")
                    extracted_item.setForeground(self._brush_default)
                    converted_item.setForeground(self._brush_default)
                    status_item.setForeground(self._brush_ok)
                    valid_count += 1
        finally:
            self.table.setUpdatesEnabled(True)
 
        self._valid_count = valid_count
 
    # ---- import / export / validation --------------------------------------------
    def from_dict(self, data: dict, warnings: list[str]) -> list[str]:
        """Load video timestamp settings from the complete spec mapping.
 
        Returns the top-level keys that could not be understood; the caller must
        keep those verbatim so saving does not lose them.
        """
        unread: list[str] = []
        self._block_extra = {}
 
        raw = data.get("video_start_times")
        mappings: dict[str, str] = {}
        if isinstance(raw, dict):
            mappings = {str(k): as_iso_utc(v) for k, v in raw.items()}
        elif raw is not None:
            warnings.append(
                "'video_start_times' must be a mapping of filename to ISO 8601 time; it was kept unchanged."
            )
            unread.append("video_start_times")
        self.settings.video_start_times_dialog.set_mappings(mappings)
 
        block = data.get("video_times_from_filename")
        if block is None or not self._load_block(block, warnings):
            # no block = the creation_time tag of each video is used
            self.settings.set_settings("metadata", offset = timedelta(0))
            if block is not None:
                unread.append("video_times_from_filename")
        return unread
 
    def _load_block(self, block, warnings: list[str]) -> bool:
        label = "video_times_from_filename"
        if not isinstance(block, dict):
            warnings.append(f"'{label}' must be a mapping; it was kept unchanged.")
            return False
        ui_mode = str(block.get("mode", "")).strip().lower()
        if ui_mode is None:
            warnings.append(f"'{label}': mode must be 'separator', 'range' or 'regex'; the block was kept unchanged.")
            return False
 
        known = {"mode", "format", "offset"}
        kw: dict = {"time_format": str(block.get("format", "") or "")}
        try:
            if ui_mode == "separator":
                known |= {"separator", "group_number"}
                kw["separator"] = str(block.get("separator", "") or "")
                kw["group_number"] = int(block.get("group_number", 1))
            elif ui_mode == "range":
                known |= {"start_char", "end_char"}
                start = int(block["start_char"])
                if start < 1:
                    warnings.append(
                        f"'{label}': start_char must be at least 1; it was set to the minimum."
                    )
                    start = 1
                kw["start_char"] = start
                kw["end_char"] = int(block["end_char"])
            else:
                known |= {"regex"}
                kw["regex"] = str(block.get("regex", "") or "")
        except (KeyError, TypeError, ValueError) as exc:
            warnings.append(f"'{label}': {exc!r} is missing or not a valid value; the block was kept unchanged.")
            return False
 
        if not kw["time_format"]:
            warnings.append(f"'{label}': format is missing.")
        if block.get("offset") not in (None, ""):
            off = parse_offset(block["offset"])
            if off is None:
                warnings.append(f"'{label}': offset must look like -01:30:00 (signed HH:MM:SS); it was ignored.")
            else:
                kw["offset"] = off
        else:
            kw["offset"] = timedelta(0)
 
        self.settings.set_settings(ui_mode, **kw)
        self._block_extra = {k: v for k, v in block.items() if k not in known}
        return True
 
    def to_dict(self) -> dict:
        """Top-level spec keys to write: video_start_times and/or video_times_from_filename."""
        out: dict = {}
        manual = self.settings.get_video_start_times()
        if manual:
            out["video_start_times"] = {name: Quoted(t) for name, t in manual.items()}
 
        s = self.settings.get_settings()
        if s["mode"] != "metadata":  # metadata mode = no block; the creation_time tags are used
            block = {"mode": Quoted(s["mode"]), "format": Quoted(s["time_format"])}
            if s["mode"] == "separator":
                block["separator"] = Quoted(s["separator"])
                block["group_number"] = s["group_number"]
            elif s["mode"] == "range":
                block["start_char"] = s["start_char"]
                block["end_char"] = s["end_char"]
            else:
                block["regex"] = Quoted(s["regex"])
            if s["offset"]:
                block["offset"] = Quoted(format_offset(s["offset"]))
            block.update(copy.deepcopy(self._block_extra))
            out["video_times_from_filename"] = block
        return out
 
    def validate(self) -> tuple[list[str], list[str]]:
        errors: list[str] = []
        warnings: list[str] = []
        tag = "Start time"
 
        # ---- manual start times
        seen: set[str] = set()
        for i, (name, value) in enumerate(self.settings.video_start_times_dialog.rows(), 1):
            if not name and not value:
                continue
            where = f"{tag}, manual start times, row {i}"
            if not name or not value:
                warnings.append(f"{where}: needs both a filename and a time; the row is ignored.")
                continue
            base = Path(name).name
            if base != name:
                warnings.append(f"{where}: only the filename '{base}' is used, not the folder.")
            if base in seen:
                errors.append(f"{where}: '{base}' is listed more than once.")
            seen.add(base)
            if to_qdt(value) is None:
                errors.append(f"{where}: '{value}' is not a valid ISO 8601 time (e.g. 2025-11-15T10:00:00Z).")
            elif not _TZ_RE.search(value):
                warnings.append(f"{where}: '{value}' has no Z / +00:00 suffix; the spec expects UTC.")
 
        # ---- extraction mode
        s = self.settings.get_settings()
        if s["mode"] == "metadata":
            if s["offset"]:
                warnings.append(
                    f"{tag}: the time offset only applies to timestamps taken from filenames; "
                    "it is not saved while 'Use video metadata' is selected."
                )
            return errors, warnings
 
        if not s["time_format"].strip():
            errors.append(f"{tag}: the time format is empty.")
        if s["mode"] == "separator":
            if not s["separator"]:
                errors.append(f"{tag}: the separator is empty.")
        elif s["mode"] == "range":
            if s["end_char"] <= s["start_char"]:
                errors.append(f"{tag}: the end character must be greater than the start character.")
        else:
            if not s["regex"]:
                errors.append(f"{tag}: the regex is empty.")
            else:
                try:
                    if re.compile(s["regex"]).groups < 1:
                        errors.append(f"{tag}: the regex needs one capture group, e.g. _(.*?)-")
                except re.error as exc:
                    errors.append(f"{tag}: invalid regex ({exc}).")
 
        probing = not self.settings.metadata_loading.isHidden()
        if not errors and self.video_files and not probing and self._valid_count == 0:
            warnings.append(
                f"{tag}: none of the {len(self.video_files)} videos in the source parse with these settings."
            )
        return errors, warnings
 