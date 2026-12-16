"""Editor tab for video start times: preview each video's creation_time and set
manual overrides (the spec's ``video_start_times``)."""

import re
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import (
    Qt,
    Signal,
    QThread,
    QObject,
)
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QProgressBar,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..extraction.video_reader import probe_video
from ..config.video_discovery import VIDEO_EXTENSIONS

from .helpers import (
    button,
    hint,
    to_qdt,
    remove_selected_row,
    Quoted,
    parse_iso,
    iso_utc,
    split_source,
)


# --------------------------------------------------------------------------
# Spec file helpers
# --------------------------------------------------------------------------

_TZ_RE = re.compile(r"(Z|[+-]\d{2}:?\d{2})$", re.IGNORECASE)


# --------------------------------------------------------------------------
# Start time resolution
# --------------------------------------------------------------------------

class ProbeResult:
    """What probing one video found: its creation_time, or why it failed."""

    def __init__(self, extracted: datetime | None = None, error: str | None = None) -> None:
        self.extracted = extracted
        self.error = error


class StartTimeResult:
    """One preview row: the start time a run will use, and where it came from."""

    def __init__(self, start: str = "", source: str = "", error: str | None = None) -> None:
        self.start = start
        self.source = source
        self.error = error


def resolve_start_time(
    filename: Path,
    video_start_times: dict[str, str],
    probe_result: ProbeResult | None,
) -> StartTimeResult:
    """Resolve one video's start time as a run would: a manual
    ``video_start_times`` entry wins, otherwise the creation_time tag."""
    manual = video_start_times.get(filename.name)
    if manual is not None:
        if to_qdt(manual) is None:
            return StartTimeResult(manual, "manual", f"'{manual}' is not a valid ISO 8601 time")
        return StartTimeResult(manual, "manual")
    if probe_result is None:
        return StartTimeResult(source="creation_time")  # probe still running
    if probe_result.error:
        return StartTimeResult(source="creation_time", error=probe_result.error)
    return StartTimeResult(probe_result.extracted.strftime("%Y-%m-%dT%H:%M:%SZ"), "creation_time")


class ProbeWorker(QObject):
    """Probes a batch of videos in a worker thread.

    Signals:
        finished: emitted with a list of ProbeResult, one per file, in order.
    """

    finished = Signal(object)

    def __init__(self, files: list[Path]) -> None:
        super().__init__()
        self.files = files

    def _try_probe(self, path: Path) -> ProbeResult:
        try:
            return ProbeResult(probe_video(path).utc_start)
        except Exception as exc:
            return ProbeResult(error=str(exc))

    def run(self) -> None:
        """Probe every file and emit finished with the results."""
        results = [self._try_probe(path) for path in self.files]
        self.finished.emit(results)


# --------------------------------------------------------------------------
# Manual start times dialog
# --------------------------------------------------------------------------

class VideoStartTimesDialog(QDialog):
    """Separate dialog for editing manual UTC start times keyed by video basename."""

    mappings_changed = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Manual video start times")
        self.resize(560, 300)

        layout = QVBoxLayout(self)
        info = QLabel("Enter a filename (basename only) and an ISO 8601 UTC start time, "
                      "for example 2025-11-15T10:00:00Z.\nValues listed here override "
                      "the video's creation_time tag.")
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
        """Complete rows as {video basename: start time}; incomplete rows are
        left out."""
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

    def set_mappings(self, mappings: dict[str, str]) -> None:
        """Replace the rows with mappings, then emit mappings_changed once."""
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

    def add_mapping(self) -> None:
        """Append an empty row and start editing its filename."""
        row = self.video_start_times_table.rowCount()
        self.video_start_times_table.insertRow(row)
        self.video_start_times_table.setItem(row, 0, QTableWidgetItem(""))
        self.video_start_times_table.setItem(row, 1, QTableWidgetItem(""))
        self.video_start_times_table.setCurrentCell(row, 0)
        self.video_start_times_table.editItem(
            self.video_start_times_table.item(row, 0)
        )

    def remove_mapping(self) -> None:
        """Remove the selected row."""
        if remove_selected_row(self.video_start_times_table):
            self.mappings_changed.emit()


# --------------------------------------------------------------------------
# Start Time tab
# --------------------------------------------------------------------------
class StartTimeTab(QWidget):
    """Shows the UTC start time a run will use for each Source video, and
    edits the spec's video_start_times overrides.

    Videos are probed for their creation_time tag in a worker thread; a
    manual time for a file wins over its tag.

    Args:
        source: the main window's Source field, read when refresh_files runs.
    """

    def __init__(self, source: QLineEdit) -> None:
        super().__init__()
        self.video_files: list[Path] = []
        self._probe_results: list[ProbeResult] = []
        self._preview_thread: QThread | None = None
        self._preview_worker: ProbeWorker | None = None

        self.source = source  # the main window's Source line edit

        # Reused brushes (avoids creating a QColor per cell on every refresh).
        self._brush_error = QBrush(QColor("#b00020"))
        self._brush_ok = QBrush(QColor("#087f23"))
        self._brush_default = QBrush()  # NoBrush -> theme default colour

        main_layout = QVBoxLayout(self)
        main_layout.addWidget(
            hint(
                "Each video's UTC start time is read from its creation_time tag. If a tag "
                "is missing or wrong, set the start time for that file by hand; manual "
                "times override the tag."
            )
        )

        bar = QHBoxLayout()
        self.dialog = VideoStartTimesDialog(self)
        self.dialog.mappings_changed.connect(self.refresh_preview)
        bar.addWidget(button("Edit manual video start times", self._show_dialog))
        self.loading = QProgressBar()
        self.loading.setRange(0, 0)
        self.loading.setFixedHeight(3)
        self.loading.setVisible(False)
        sp = self.loading.sizePolicy()
        sp.setRetainSizeWhenHidden(True)
        self.loading.setSizePolicy(sp)
        bar.addWidget(self.loading, 1)
        main_layout.addLayout(bar)

        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["File", "Start time (UTC)", "From", "Status"])
        header = self.table.horizontalHeader()
        for col in range(4):
            header.setSectionResizeMode(col, QHeaderView.ResizeMode.Interactive)
        header.resizeSection(0, 320)
        header.resizeSection(1, 220)
        header.resizeSection(2, 110)
        header.setStretchLastSection(True)
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        main_layout.addWidget(self.table, 1)

    def _show_dialog(self) -> None:
        self.dialog.show()
        self.dialog.raise_()
        self.dialog.activateWindow()

    # ---- folder / files ---------------------------------------------------------
    def refresh_files(self) -> None:
        """List the Source videos and start probing their creation_time."""
        paths = split_source(self.source.text())
        if not paths:
            return
        folder = Path(paths[0])
        if not folder.is_dir():
            self.video_files = [Path(p) for p in paths]
        else:
            self.video_files = sorted(
                (p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in VIDEO_EXTENSIONS),
                key=lambda p: p.name.lower(),
            )
        self._probe_results = []
        self.populate_table()
        self.refresh_preview()

        self._preview_thread = QThread(self)
        self._preview_worker = ProbeWorker(self.video_files)
        self._preview_worker.moveToThread(self._preview_thread)

        self._preview_thread.started.connect(self._preview_worker.run)
        self._preview_worker.finished.connect(self._apply_probe_results)
        self._preview_worker.finished.connect(self._preview_thread.quit)
        self._preview_worker.finished.connect(self._preview_worker.deleteLater)
        self._preview_thread.finished.connect(self._preview_thread.deleteLater)

        self.loading.setVisible(True)
        self._preview_thread.start()

    def _apply_probe_results(self, results) -> None:
        self.loading.setVisible(False)
        self._probe_results = results
        self.refresh_preview()

    def populate_table(self) -> None:
        """Fill the table with one empty row per video."""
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

    # ---- preview -------------------------------------------------------------------
    def refresh_preview(self) -> None:
        """Show each video's start time, where it comes from, and its status."""
        if not self.video_files:
            return
        manual = self.dialog.mappings()
        probing = len(self._probe_results) != len(self.video_files)
        self.table.setUpdatesEnabled(False)  # no repaints while filling
        try:
            for row, path in enumerate(self.video_files):
                cache = None if probing else self._probe_results[row]
                result = resolve_start_time(path, manual, cache)
                start_item = self.table.item(row, 1)
                source_item = self.table.item(row, 2)
                status_item = self.table.item(row, 3)
                start_item.setText(result.start)
                source_item.setText(result.source)
                if result.error:
                    status_item.setText(result.error)
                    status_item.setToolTip(result.error)
                    for it in (start_item, source_item, status_item):
                        it.setForeground(self._brush_error)
                elif not result.start:
                    status_item.setText("Reading…")
                    status_item.setToolTip("")
                    status_item.setForeground(self._brush_default)
                else:
                    status_item.setText("Ready")
                    status_item.setToolTip("")
                    start_item.setForeground(self._brush_default)
                    source_item.setForeground(self._brush_default)
                    status_item.setForeground(self._brush_ok)
        finally:
            self.table.setUpdatesEnabled(True)

    # ---- import / export / validation --------------------------------------------
    def from_dict(self, data: dict, warnings: list[str]) -> list[str]:
        """Load video_start_times from the complete spec mapping.

        Returns the top-level keys that could not be understood; the caller must
        keep those verbatim so saving does not lose them.
        """
        unread: list[str] = []
        raw = data.get("video_start_times")
        mappings: dict[str, str] = {}
        if isinstance(raw, dict):
            for name, value in raw.items():
                dt = parse_iso(value)
                if dt is None:
                    mappings[str(name)] = str(value)  # shown as invalid in the preview
                    continue
                if dt.tzinfo is None:
                    warnings.append(
                        f"video_start_times: the time for '{name}' has no timezone; it was "
                        "read as UTC and will be saved with Z."
                    )
                mappings[str(name)] = iso_utc(dt)
        elif raw is not None:
            warnings.append(
                "'video_start_times' must be a mapping of filename to ISO 8601 time; it was kept unchanged."
            )
            unread.append("video_start_times")
        self.dialog.set_mappings(mappings)
        return unread

    def to_dict(self) -> dict:
        """Top-level spec keys to write: video_start_times, if any are set."""
        manual = self.dialog.mappings()
        if manual:
            return {"video_start_times": {name: Quoted(t) for name, t in manual.items()}}
        return {}

    def validate(self) -> tuple[list[str], list[str]]:
        """Check the manual start times; returns (errors, warnings)."""
        errors: list[str] = []
        warnings: list[str] = []
        tag = "Start time"

        seen: set[str] = set()
        for i, (name, value) in enumerate(self.dialog.rows(), 1):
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
                errors.append(
                    f"{where}: '{value}' has no timezone; add Z (or +00:00) for UTC, "
                    "e.g. 2025-11-15T10:00:00Z."
                )

        if len(self._probe_results) == len(self.video_files):
            manual = self.dialog.mappings()
            missing = [
                p.name for p, c in zip(self.video_files, self._probe_results)
                if p.name not in manual and c.error
            ]
            if missing:
                warnings.append(
                    f"{tag}: no start time for {', '.join(missing)} (creation_time could not be "
                    "read); set one under 'Edit manual video start times'."
                )
        return errors, warnings
