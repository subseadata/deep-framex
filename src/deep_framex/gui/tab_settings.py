
"""Editor tab for global output, sampling, performance, and XMP options."""

import copy
import csv
import os
import re
import string
import sys
from datetime import datetime, timezone
from pathlib import Path

import yaml
from PySide6.QtCore import (
    QDate,
    QDateTime,
    QRegularExpression,
    Qt,
    QTime,
    QTimeZone,
    Signal,
)
from PySide6.QtGui import QKeySequence, QRegularExpressionValidator, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDateTimeEdit,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSpinBox,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
    QProgressBar
)

from .helpers import (
    button,
    hint,
    arrow_buttons,
    number_spin,
    make_table,
    from_qdt,
    to_qdt,
    utc_edit,
    now_utc_iso,
    remove_selected_row,
    OptionalNumber,
    refill_combo,
    Quoted,
    editable_combo,
    set_spin,
    spin_value,
)

from ..output.output_frames import (
    _DEFAULT_TEMPLATE,
    _SUPPORTED_SUFFIXES,
    _UNSUPPORTED_IMAGE_SUFFIXES,
)

from .tab_metadata import FILENAME_BUILTINS

# Extensions the frame writer can save come from the library.  The dropdown
# offers the short spellings; .jpeg/.tiff are added only when a loaded spec
# already uses them.
OUTPUT_EXTENSIONS = _SUPPORTED_SUFFIXES
DROPDOWN_EXTENSIONS = (".jpg", ".tif")
_DEFAULT_STEM = os.path.splitext(_DEFAULT_TEMPLATE)[0]


# --------------------------------------------------------------------------
# Settings tab
# --------------------------------------------------------------------------
class SettingsTab(QWidget):
    def __init__(self):
        super().__init__()
        lay = QVBoxLayout(self)

        # output
        og = QGroupBox("Output")
        ol = QFormLayout(og)
        self.template = QLineEdit()
        self.template.setPlaceholderText(_DEFAULT_STEM + "  (default)")
        self.insert_var = QComboBox()
        self.insert_var.setToolTip("Insert a variable at the cursor position")
        self.insert_var.activated.connect(self._insert_variable)
        trow = QHBoxLayout()
        trow.addWidget(self.template, 1)
        trow.addWidget(self.insert_var)
        ol.addRow("filename_template:", trow)
        self.ext = QComboBox()
        self.ext.addItems(DROPDOWN_EXTENSIONS)
        self.ext.setToolTip("Image format of the extracted frames: JPEG or TIFF")
        erow = QHBoxLayout()
        erow.addWidget(self.ext)
        erow.addStretch(1)
        ol.addRow("file extension:", erow)
        self.template_warn = QLabel("")
        self.template_warn.setWordWrap(True)
        self.template_warn.setStyleSheet("color: #c0392b;")
        ol.addRow(self.template_warn)
        ol.addRow(
            hint(
                "Python format string, without the extension (pick that from the dropdown). "
                "Always include {utc}: it guarantees unique filenames, "
                "otherwise frames can be silently overwritten."
            )
        )
        self.template.textChanged.connect(self._template_changed)
        lay.addWidget(og)

        # sampling
        sg = QGroupBox("Sampling")
        sl = QFormLayout(sg)
        self.offset = OptionalNumber(number_spin(3, 0.0, 1e6, " s", 5.0), "set")
        self.offset.setToolTip("Shift the interval_s sampling grid from the start of the session; interval_m rules are not affected")
        sl.addRow("initial_offset_s:", self.offset)
        sl.addRow(
            hint(
                "Shifts the whole sampling grid. Recommended: a few seconds when the sensor "
                "log starts at the same moment as the first video, so the first frame is "
                "interpolated instead of extrapolated."
            )
        )
        iw = QSpinBox()
        iw.setRange(1, 1000)
        iw.setValue(2)
        self.window = OptionalNumber(iw, "set")
        sl.addRow("interpolation_window:", self.window)
        sl.addRow(hint("Sensor readings used on each side of a frame (default 2). Sensor files can override it."))
        lay.addWidget(sg)

        # performance
        pg = QGroupBox("Performance")
        pl = QFormLayout(pg)
        self.stream = QCheckBox("Write frames to disk one at a time (stream_output)")
        pl.addRow(self.stream)
        self.workers = QSpinBox()
        self.workers.setRange(1, 256)
        self.workers.valueChanged.connect(self._workers_changed)
        cores = os.cpu_count() or 1
        wrow = QHBoxLayout()
        wrow.addWidget(self.workers)
        wrow.addWidget(QLabel(f"(this machine has {cores} CPU cores)"))
        wrow.addStretch(1)
        pl.addRow("max_workers:", wrow)
        self.workers_note = QLabel("")
        self.workers_note.setWordWrap(True)
        pl.addRow(self.workers_note)
        pl.addRow(
            hint(
                "Without stream_output, each worker buffers a whole video's frames in memory "
                "(~14 GB for 4K at 1 s intervals on a 10-minute video). With several workers, "
                "keep stream_output on and include {utc} in the filename template."
            )
        )
        lay.addWidget(pg)

        # xmp
        xg = QGroupBox("XMP namespace")
        xl = QFormLayout(xg)
        self.xmp_uri = QLineEdit()
        self.xmp_uri.setPlaceholderText("https://deep-framex.org/xmp/v1/  (default)")
        self.xmp_prefix = QLineEdit()
        self.xmp_prefix.setPlaceholderText("dfx  (default)")
        xl.addRow("xmp_namespace_uri:", self.xmp_uri)
        xl.addRow("xmp_namespace_prefix:", self.xmp_prefix)
        lay.addWidget(xg)
        lay.addStretch(1)
        self.set_variable_choices([], [])

    # ---- behaviour -----------------------------------------------------------
    def set_variable_choices(self, sensor_names, meta_keys):
        self._known_vars = list(dict.fromkeys(FILENAME_BUILTINS + list(sensor_names) + [k for k in meta_keys if k]))
        self.insert_var.blockSignals(True)
        self.insert_var.clear()
        self.insert_var.addItem("Insert variable…")
        self.insert_var.addItems(self._known_vars)
        self.insert_var.blockSignals(False)

    def _insert_variable(self, index):
        if index > 0:
            self.template.insert("{" + self.insert_var.itemText(index) + "}")
            self.template.setFocus()
        self.insert_var.setCurrentIndex(0)

    def _set_ext(self, ext: str):
        """Select ext in the dropdown, adding it if it is a long spelling (.jpeg/.tiff)."""
        if self.ext.findText(ext) < 0:
            self.ext.addItem(ext)
        self.ext.setCurrentText(ext)

    @staticmethod
    def _split_ext(template: str) -> tuple[str, str | None]:
        """Split a supported extension off the end of template, if there is one."""
        for ext in OUTPUT_EXTENSIONS:
            if template.lower().endswith(ext):
                # Keep the spelling as written: .JPEG stays .JPEG, so output
                # file names don't change on case-sensitive filesystems.
                return template[: -len(ext)], template[-len(ext):]
        return template, None

    def _template_changed(self, text):
        # An extension typed into the field moves into the dropdown.
        stem, ext = self._split_ext(text)
        if ext is not None:
            self._set_ext(ext)
            self.template.setText(stem)  # re-enters this handler with the stem
            return
        if text.lower().endswith(_UNSUPPORTED_IMAGE_SUFFIXES):
            warn = "⚠ " + self._unsupported_ext_message(text)
        elif text.strip() and "{utc}" not in text:
            warn = "⚠ The template does not contain {utc}; frames may overwrite each other."
        else:
            warn = ""
        self.template_warn.setText(warn)

    def _unsupported_ext_message(self, text: str) -> str:
        ext = text[text.rfind("."):]
        return (
            f"'{ext}' files can't be written: frames would be {self.ext.currentText()} files "
            f"named …{ext}{self.ext.currentText()}. Remove '{ext}' and pick the format "
            "from the dropdown."
        )

    def _workers_changed(self, v):
        cores = os.cpu_count() or 1
        notes = []
        if v > 1 and not self.stream.isChecked():
            self.stream.setChecked(True)
            notes.append("stream_output was switched on (recommended with several workers).")
        if v > cores:
            notes.append(f"More workers than CPU cores ({cores}) gives no benefit.")
        self.workers_note.setText(" ".join(notes))

    # ---- import / export / validation --------------------------------------------
    def to_dict(self) -> dict:
        d = {}
        stem = self.template.text().strip()
        ext = self.ext.currentText()
        if stem or ext != ".jpg":
            d["filename_template"] = Quoted((stem or _DEFAULT_STEM) + ext)
        if self.offset.value() is not None:
            d["initial_offset_s"] = float(self.offset.value())
        if self.window.value() is not None:
            d["interpolation_window"] = int(self.window.value())
        if self.stream.isChecked():
            d["stream_output"] = True
        if spin_value(self.workers) > 1:
            d["max_workers"] = int(spin_value(self.workers))
        if self.xmp_uri.text().strip():
            d["xmp_namespace_uri"] = self.xmp_uri.text().strip()
        if self.xmp_prefix.text().strip():
            d["xmp_namespace_prefix"] = self.xmp_prefix.text().strip()
        return d

    def from_dict(self, data: dict, warnings: list[str]):
        def num(key, cast):
            if data.get(key) is None:
                return None
            try:
                return cast(data[key])
            except (TypeError, ValueError):
                warnings.append(f"'{key}' is not a valid number and was ignored.")
                return None

        stem, ext = self._split_ext(str(data.get("filename_template", "") or ""))
        if ext is None and stem.lower().endswith(_UNSUPPORTED_IMAGE_SUFFIXES):
            # Kept as-is, saving would write "{utc}.png.jpg": JPEG files with a
            # misleading name.  Drop the extension and say so.
            dropped = stem[stem.rfind("."):]
            stem = stem[: stem.rfind(".")]
            warnings.append(
                f"filename_template ends in '{dropped}', which deep-framex cannot write; "
                "it was removed and frames will be saved as .jpg (change it on the Settings tab)."
            )
        self._set_ext(ext or ".jpg")
        self.template.setText(stem)
        self.offset.set_value(num("initial_offset_s", float))
        self.window.set_value(num("interpolation_window", int))
        self.workers.blockSignals(True)
        set_spin(self.workers, num("max_workers", int) or 1)
        self.workers.blockSignals(False)
        self.stream.setChecked(self._read_bool(data, "stream_output", warnings))
        self.workers_note.setText("")
        self.xmp_uri.setText(str(data.get("xmp_namespace_uri", "") or ""))
        self.xmp_prefix.setText(str(data.get("xmp_namespace_prefix", "") or ""))

    @staticmethod
    def _read_bool(data: dict, key: str, warnings: list[str]) -> bool:
        """Read a true/false key the way the library does: a YAML bool, or the
        string "true"/"false" in any case.  bool("false") would be True."""
        value = data.get(key, False)
        if isinstance(value, bool):
            return value
        if isinstance(value, str) and value.strip().lower() in ("true", "false"):
            return value.strip().lower() == "true"
        warnings.append(f"'{key}' must be true or false, got {value!r}; it was turned off.")
        return False

    def validate(self):
        errors, warnings = [], []
        # Unknown variables and format errors are checked by the library's
        # validate_filename_template, in MainWindow.validate_all.
        tpl = self.template.text().strip()
        if tpl.lower().endswith(_UNSUPPORTED_IMAGE_SUFFIXES):
            warnings.append(f"filename_template: {self._unsupported_ext_message(tpl)}")
        if tpl and "{utc}" not in tpl:
            warnings.append("filename_template has no {utc}: frames may silently overwrite each other.")
        if self.workers.value() > 1 and not self.stream.isChecked():
            warnings.append("max_workers > 1 without stream_output can use a lot of memory.")
        return errors, warnings
