"""
deep-framex GUI
=======================
A small PySide6 GUI to build (and load) the extraction_spec.yaml used by
deep-framex.

Tabs:  Rules | Sensors | Metadata | Start Times | Settings

    uv run deep-framex                 # no arguments opens the GUI
    uv run deep-framex-gui [spec.yaml] # same, optionally loading a spec
"""

import copy
import re
import sys
import tempfile
import warnings as pywarnings
from pathlib import Path

import yaml
from PySide6.QtCore import (
    QProcess,
    Qt,
    Signal,
)
from PySide6.QtGui import QCloseEvent, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
    QProgressBar,
    QPlainTextEdit,
)

from ..config.spec_parser import spec_from_dict
from ..config.video_discovery import VIDEO_EXTENSIONS
from ..models.core import DISTANCE_COLUMN
from ..output.output_frames import validate_filename_template

from .helpers import (
    button,
    dump_spec,
    split_source,
)

from .tab_rules import RulesTab
from .tab_sensors import SensorsTab
from .tab_metadata import MetadataTab
from .tab_start_times import StartTimeTab
from .tab_settings import SettingsTab

HANDLED_TOP_LEVEL = {
    "rules",
    "sensors",
    "metadata",
    "video_start_times",
    "filename_template",
    "initial_offset_s",
    "interpolation_window",
    "stream_output",
    "max_workers",
    "xmp_namespace_uri",
    "xmp_namespace_prefix",
}


class ProcessOutputWindow(QDialog):
    """Runs deep-framex as a subprocess and shows its output as it arrives.

    The window owns the temporary spec file the run reads, and deletes it
    when the process ends or the window closes.

    Signals:
        process_completed: emitted once, when the process finishes or fails
                           to start.
    """

    process_completed = Signal()

    def __init__(self, spec_path: Path, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("deep-framex output")
        self.resize(760, 500)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)

        self._spec_path = spec_path
        self._completion_notified = False

        layout = QVBoxLayout(self)
        self.output = QPlainTextEdit()
        self.output.setReadOnly(True)
        layout.addWidget(self.output, 1)

        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 0)
        self.progress_bar.setTextVisible(False)
        layout.addWidget(self.progress_bar)

        bottom = QHBoxLayout()
        self.status = QLabel("Running deep-framex…")
        bottom.addWidget(self.status, 1)
        self.close_button = button("Close", self.close)
        bottom.addWidget(self.close_button)
        layout.addLayout(bottom)

        self.process = QProcess(self)
        self.process.setProcessChannelMode(
            QProcess.ProcessChannelMode.MergedChannels
        )
        self.process.readyReadStandardOutput.connect(self._read_output)
        self.process.finished.connect(self._on_finished)
        self.process.errorOccurred.connect(self._on_error)

    def start(self, program: str, arguments: list[str]) -> None:
        """Start program with arguments; output appears in the window."""
        self.process.start(program, arguments)

    def _read_output(self) -> None:
        output = bytes(self.process.readAllStandardOutput()).decode(
            "utf-8", errors="replace"
        )
        if output:
            self.output.insertPlainText(output)
            scrollbar = self.output.verticalScrollBar()
            scrollbar.setValue(scrollbar.maximum())

    def _on_finished(self, exit_code: int, exit_status: QProcess.ExitStatus) -> None:
        self._read_output()
        if exit_status == QProcess.ExitStatus.NormalExit and exit_code == 0:
            self.status.setText("Finished successfully.")
        else:
            self.status.setText(f"Process exited with code {exit_code}.")
        self.progress_bar.setVisible(False)
        self._cleanup_spec()
        self._notify_completed()

    def _on_error(self, error: QProcess.ProcessError) -> None:
        message = self.process.errorString()
        self.output.appendPlainText(f"\nProcess error: {message}")
        if error == QProcess.ProcessError.FailedToStart:
            self.status.setText("Failed to start deep-framex.")
            self.progress_bar.setVisible(False)
            self._cleanup_spec()
            self._notify_completed()

    def _notify_completed(self) -> None:
        if not self._completion_notified:
            self._completion_notified = True
            self.process_completed.emit()

    def _cleanup_spec(self) -> None:
        try:
            self._spec_path.unlink(missing_ok=True)
        except OSError as exc:
            self.output.appendPlainText(
                f"\nCould not remove temporary spec {self._spec_path}: {exc}"
            )

    def closeEvent(self, event: QCloseEvent) -> None:
        """Ask before closing while the process runs; closing stops it."""
        if self.process.state() != QProcess.ProcessState.NotRunning:
            answer = QMessageBox.question(
                self,
                "Stop deep-framex?",
                "Deep-framex is still running. Stop the process and close this window?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
            self.status.setText("Stopping deep-framex…")
            self.close_button.setEnabled(False)
            self.process.kill()
        self._cleanup_spec()
        event.accept()


# --------------------------------------------------------------------------
# Main window
# --------------------------------------------------------------------------
class MainWindow(QMainWindow):
    """The spec editor: one tab per part of the spec, plus Source, output
    folder, Save/Load and Run.

    Top-level keys the tabs do not edit are kept in _extra and written back
    unchanged.

    Args:
        path: a spec file to load at start, if any.
    """

    def __init__(self, path: str | None = None) -> None:
        super().__init__()
        self.resize(1200, 850)
        self._path: str | None = None
        self._extra: dict = {}  # top-level keys the editor does not handle (kept verbatim)
        self._run_window: ProcessOutputWindow | None = None

        top = QHBoxLayout()
        top.addWidget(button("New", self.new_spec))
        top.addWidget(button("Load YAML…", self.load))
        top.addSpacing(10)
        top.addWidget(button("Save", self.save))
        top.addWidget(button("Save as…", lambda: self.save(save_as=True)))
        top.addSpacing(10)
        top.addWidget(QLabel("Source:"))
        self.source = QLineEdit()
        self.source.setPlaceholderText("one or more video file paths, or a single directory path")
        top.addWidget(self.source, 1)
        top.addWidget(button("Videos", self.select_files))
        top.addWidget(button("Folder", self.select_folder))


        self.sensors = SensorsTab()
        self.rules = RulesTab(self.available_names)
        self.metadata = MetadataTab()
        self.start_times = StartTimeTab(self.source)
        self.settings = SettingsTab()

        self.tabs = QTabWidget()
        self.tabs.addTab(self.rules, "Rules")
        self.tabs.addTab(self.sensors, "Sensors")
        self.tabs.addTab(self.metadata, "Metadata")
        self.tabs.addTab(self.start_times, "Start Times")
        self.tabs.addTab(self.settings, "Settings")
        self.tabs.currentChanged.connect(lambda *_: self._refresh_dependents())


        bottom = QHBoxLayout()
        bottom.addWidget(QLabel("Output folder:"))
        self.output_dir = QLineEdit("frames")
        bottom.addWidget(self.output_dir, 1)
        bottom.addWidget(button("Browse…", self.browse_output_folder))
        bottom.addSpacing(200)
        self.plan_only = QCheckBox("plan")
        self.plan_only.setToolTip("dry-run: plan extraction without decoding frames")
        bottom.addWidget(self.plan_only)
        self.run_button = button("Run Deep-Framex", self.run_deep_framex)
        bottom.addWidget(self.run_button)

        central = QWidget()
        lay = QVBoxLayout(central)
        lay.addLayout(top)
        lay.addWidget(self.tabs, 1)
        lay.addLayout(bottom)
        self.setCentralWidget(central)

        QShortcut(QKeySequence("Ctrl+O"), self).activated.connect(self.load)
        QShortcut(QKeySequence("Ctrl+S"), self).activated.connect(self.save)

        self.rules.add_rule()
        self._update_title()
        if path:
            self.load_path(path)

    # ---- cross-tab helpers --------------------------------------------------------
    def available_names(self) -> list[str]:
        """Sensor names a run will have: for constraints and filename templates.

        Sensors tab names, a top-level mappings block's names when it applies,
        and distance_along when some source maps latitude and longitude.
        """
        names = list(self.sensors.names())
        if self._mappings_in_use():
            names += [str(k) for k in self._extra["mappings"] if k not in ("timestamp", "timestamp_format")]
        if self.sensors.has_position() or self._mappings_have_position():
            names.append(DISTANCE_COLUMN)  # derived by the library from latitude + longitude
        return list(dict.fromkeys(names))

    def _mappings_in_use(self) -> bool:
        """A top-level mappings block applies (with --data) only when there are
        no sensors entries; the pipeline ignores it otherwise."""
        return isinstance(self._extra.get("mappings"), dict) and not self.sensors.to_list()

    def _mappings_have_position(self) -> bool:
        m = self._extra.get("mappings")
        return self._mappings_in_use() and bool(m.get("latitude")) and bool(m.get("longitude"))

    def _refresh_dependents(self) -> None:
        self.rules.refresh_columns()
        self.settings.set_variable_choices(self.available_names(), self.metadata.keys())

    def _unused_mappings_warning(self) -> str | None:
        """A spec's top-level mappings block only takes effect with --data, which
        the GUI never passes, so without a Sensors entry it reads no sensor data."""
        if "mappings" in self._extra and not self.sensors.to_list():
            return (
                "This spec has a 'mappings' block, which only applies with the "
                "command line's --data option. Runs from the GUI will read no sensor "
                "data, and constraints on those columns will fail. Add the CSV on "
                "the Sensors tab instead."
            )
        return None

    def _update_title(self) -> None:
        self.setWindowTitle(f"deep-framex — {self._path or 'untitled'}")

    # ---- build / apply -------------------------------------------------------------
    def build_spec(self, for_run: bool = False) -> dict:
        """The spec as edited.  for_run makes sensor CSV paths absolute: the run
        starts in the GUI's launch directory, not the spec's folder."""
        spec = {"rules": self.rules.to_list()}
        spec.update(copy.deepcopy(self._extra))
        sensors = self.sensors.to_list(absolute_paths=for_run)
        if sensors:
            spec["sensors"] = sensors
        meta = self.metadata.to_dict()
        if meta:
            spec["metadata"] = meta
        spec.update(self.settings.to_dict())
        spec.update(self.start_times.to_dict())
        return spec

    def apply_spec(self, data: dict, path: str | None) -> None:
        """Load a parsed spec into the tabs, replacing what they show.

        Problems found while loading are collected and shown in one message.

        Args:
            data: the spec as read from YAML.
            path: the file it came from, used to resolve relative sensor CSV
                  paths; None for a new spec.
        """
        warnings: list[str] = []
        self._path = path
        self.sensors.base_dir = str(Path(path).parent) if path else None
        self._extra = {k: v for k, v in data.items() if k not in HANDLED_TOP_LEVEL}
        self.sensors.from_list(data.get("sensors"), warnings)
        self.rules.from_list(data.get("rules"), warnings)
        self.metadata.from_dict(data.get("metadata"), warnings)
        self.settings.from_dict(data, warnings)
        for key in self.start_times.from_dict(data, warnings):
            self._extra[key] = data[key]  # malformed; kept verbatim
        if w := self._unused_mappings_warning():
            warnings.append(w)

        self._refresh_dependents()
        self._update_title()
        msg = "Loaded."
        if self._extra:
            msg = f"Loaded. Kept unchanged (not editable here): {', '.join(self._extra)}."
        self.statusBar().showMessage(msg, 8000)
        if warnings:
            QMessageBox.warning(self, "Loaded with warnings", "\n".join(f"• {w}" for w in warnings))

    # ---- actions ---------------------------------------------------------------------
    def new_spec(self) -> None:
        """Clear every tab and start an untitled spec with one rule."""
        self.apply_spec({}, None)
        self.rules.add_rule()

    def load(self) -> None:
        """Ask for a spec file and load it."""
        start = str(Path(self._path).parent) if self._path else ""
        path, _ = QFileDialog.getOpenFileName(self, "Load spec", start, "YAML (*.yaml *.yml);;All files (*)")
        if path:
            self.load_path(path)

    def load_path(self, path: str) -> None:
        """Read the spec at path and load it; errors are shown in a dialog."""
        try:
            data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
        except (OSError, yaml.YAMLError) as exc:
            QMessageBox.critical(self, "Cannot load file", f"{path}\n\n{exc}")
            return
        if not isinstance(data, dict):
            QMessageBox.critical(self, "Cannot load file", "The file is not a YAML mapping (no 'rules' section found).")
            return
        self.apply_spec(data, path)

    def validate_all(self, for_run: bool = False) -> tuple[list[str], list[str]]:
        """Check the spec; returns (errors, warnings).

        Each tab checks its own fields first, with messages that point at the
        tab.  If those pass, the spec is parsed the way a run reads it: dumped
        to YAML, loaded back, and given to the library's spec_from_dict and
        validate_filename_template.  What the library rejects is an error for
        a run.  For a save it is a warning, since it can come from a key the
        GUI keeps verbatim and cannot edit, which must not block saving.
        """
        names = self.available_names()
        errors, warnings = [], []
        for e, w in (
            self.rules.validate(names),
            self.sensors.validate(),
            self.metadata.validate(),
            self.settings.validate(),
            self.start_times.validate(),
        ):
            errors += e
            warnings += w
        if errors:
            return errors, warnings

        rejected, library_warnings = self._library_check(names)
        warnings += library_warnings
        (errors if for_run else warnings).extend(rejected)
        if for_run:
            if self.rules.has_distance_rule() and not self.sensors.has_position():
                errors.append(
                    "Sampling by metres needs a sensor file that maps both latitude and "
                    "longitude on the Sensors tab. Runs from the GUI do not use the "
                    "spec's 'mappings' block."
                )
            elif w := self._unused_mappings_warning():
                warnings.append(w)
        return errors, warnings

    def _library_check(self, names: list[str]) -> tuple[list[str], list[str]]:
        """Parse the spec with the library; returns (rejections, warnings)."""
        raw = yaml.safe_load(dump_spec(self.build_spec()))
        rejected = []
        with pywarnings.catch_warnings(record=True) as caught:
            pywarnings.simplefilter("always")
            try:
                spec = spec_from_dict(raw)
                if spec.filename_template is not None:
                    validate_filename_template(
                        spec.filename_template, names, list(spec.project_metadata)
                    )
            except ValueError as exc:
                rejected.append(f"deep-framex would reject this spec: {_count_from_one(str(exc))}")
        return rejected, [str(w.message) for w in caught]

    def _confirm_valid(self, action: str) -> bool:
        """Validate for action ("Save" or "Run"); False if it should not go ahead.

        Errors are shown and stop the action.  Warnings are shown with a
        choice to go ahead anyway.
        """
        self._refresh_dependents()
        errors, warnings = self.validate_all(for_run=action == "Run")
        if errors:
            QMessageBox.critical(
                self, "Fix these problems first", "\n".join(f"• {e}" for e in errors)
            )
            return False
        if warnings:
            answer = QMessageBox.question(
                self,
                "Warnings",
                "\n".join(f"• {w}" for w in warnings) + f"\n\n{action} anyway?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return False
        return True

    def save(self, save_as: bool = False) -> None:
        """Validate and save the spec to its file.

        Args:
            save_as: ask for a file name even when the spec already has one.
        """
        if not self._confirm_valid("Save"):
            return
        path = self._path
        if save_as or not path:
            path, _ = QFileDialog.getSaveFileName(
                self, "Save spec", path or "extraction_spec.yaml", "YAML (*.yaml *.yml)"
            )
            if not path:
                return
            if not Path(path).suffix:
                path += ".yaml"
        try:
            Path(path).write_text(dump_spec(self.build_spec()), encoding="utf-8")
        except OSError as exc:
            QMessageBox.critical(self, "Cannot save file", f"{path}\n\n{exc}")
            return
        self._path = path
        self.sensors.base_dir = str(Path(path).parent)
        self._update_title()
        self.statusBar().showMessage(f"Saved {path}", 8000)

    def browse_output_folder(self) -> None:
        """Ask for the folder extracted frames are written to."""
        folder = QFileDialog.getExistingDirectory(
            self,
            "Select output folder",
            self.output_dir.text().strip() or "frames",
        )
        if folder:
            self.output_dir.setText(folder)

    def run_deep_framex(self) -> None:
        """Validate the spec and run deep-framex on the Source videos.

        The spec is written to a temporary file with absolute sensor CSV
        paths, and the CLI runs as a subprocess (with --plan when the plan
        box is ticked).  If a run is already going, its window is shown.
        """
        if (
            self._run_window is not None
            and self._run_window.process.state() != QProcess.ProcessState.NotRunning
        ):
            self._run_window.show()
            self._run_window.raise_()
            self._run_window.activateWindow()
            return

        source_args = split_source(self.source.text())
        if not source_args:
            QMessageBox.critical(self, "Cannot run", "Select a video source first.")
            return

        output_dir = self.output_dir.text().strip()
        if not output_dir:
            QMessageBox.critical(self, "Cannot run", "Choose an output folder.")
            return

        if not self._confirm_valid("Run"):
            return

        spec_path = None
        try:
            spec_text = dump_spec(self.build_spec(for_run=True))
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                suffix=".yaml",
                prefix="deep-framex-",
                delete=False,
            ) as spec_file:
                spec_path = Path(spec_file.name)
                spec_file.write(spec_text)
        except (OSError, TypeError, ValueError, yaml.YAMLError) as exc:
            if spec_path is not None:
                try:
                    spec_path.unlink(missing_ok=True)
                except OSError as cleanup_error:
                    exc.add_note(f"Could not remove partial spec file: {cleanup_error}")
            QMessageBox.critical(self, "Cannot create temporary spec", str(exc))
            return
        if spec_path is None:
            QMessageBox.critical(
                self, "Cannot create temporary spec", "No temporary spec file was created."
            )
            return

        arguments = [
            "-u",
            "-m",
            "deep_framex",
            *source_args,
            "--spec",
            str(spec_path),
            "--output",
            output_dir,
        ]
        if self.plan_only.isChecked():
            arguments.append("--plan")

        output_window = ProcessOutputWindow(spec_path, self)
        self._run_window = output_window
        output_window.process_completed.connect(
            lambda: self.run_button.setEnabled(True)
        )
        output_window.destroyed.connect(
            lambda *_: self._clear_run_window(output_window)
        )
        self.run_button.setEnabled(False)
        output_window.show()
        output_window.start(sys.executable, arguments)

    def _clear_run_window(self, window: ProcessOutputWindow) -> None:
        if self._run_window is window:
            self._run_window = None

    def select_folder(self) -> None:
        """Ask for a folder of videos and use it as the Source."""
        start = str(Path(self._path).parent) if self._path else ""
        folder = QFileDialog.getExistingDirectory(
            self,
            "Select video folder",
            start
        )

        if folder:
            self.source.setText(folder)
            self.start_times.refresh_files()

    def select_files(self) -> None:
        """Ask for video files and use them as the Source."""
        start = str(Path(self._path).parent) if self._path else ""
        patterns = " ".join(f"*{ext}" for ext in sorted(VIDEO_EXTENSIONS))
        # getOpenFileNames returns (files, filter); files is empty on Cancel.
        files, _ = QFileDialog.getOpenFileNames(
            self,
            "Select video files",
            start,
            f"Video files ({patterns});;All files (*)"
        )

        if files:
            self.source.setText(','.join(files))
            self.start_times.refresh_files()


def _count_from_one(message: str) -> str:
    """The library numbers rules, sensors, periods and constraints from 0; the
    tabs number them from 1.  Renumber a library message to match the tabs."""
    return re.sub(
        r"\b(Rule|Sensor|period|constraint) (\d+)",
        lambda m: f"{m[1]} {int(m[2]) + 1}",
        message,
    )


def main() -> None:
    """Open the GUI; a spec path may be given as the first argument."""
    app = QApplication(sys.argv)
    win = MainWindow(sys.argv[1] if len(sys.argv) > 1 else None)
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
