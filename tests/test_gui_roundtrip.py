"""Headless tests for the GUI spec editor.

Each test loads a spec into the editor and checks what it would save, so a
spec that round-trips through the GUI keeps its meaning.  Qt runs with the
offscreen platform, so no display is needed.
"""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
import yaml

pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox  # noqa: E402

from deep_framex.gui.spec_editor import MainWindow  # noqa: E402


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def dialogs(monkeypatch):
    """Record message boxes instead of opening them (they would block)."""
    shown: list[tuple[str, str]] = []

    def record(kind):
        def box(_parent, title, text, *args, **kwargs):
            shown.append((kind, f"{title}: {text}"))
            return QMessageBox.StandardButton.Cancel

        return box

    for kind in ("warning", "critical", "question", "information"):
        monkeypatch.setattr(QMessageBox, kind, record(kind))
    return shown


@pytest.fixture
def window(app, dialogs):
    win = MainWindow()
    yield win
    win.close()
    win.deleteLater()


def load(window: MainWindow, text: str) -> None:
    window.apply_spec(yaml.safe_load(text), None)


def saved(window: MainWindow) -> dict:
    """The spec as Save would write it, parsed back from YAML."""
    from deep_framex.gui.helpers import dump_spec

    return yaml.safe_load(dump_spec(window.build_spec()))


# --------------------------------------------------------------------------
# Main window
# --------------------------------------------------------------------------
def test_cancelling_the_video_picker_keeps_the_source(window, monkeypatch):
    window.source.setText("/videos/dive1.mp4")
    monkeypatch.setattr(QFileDialog, "getOpenFileNames", lambda *a, **k: ([], ""))
    window.select_files()
    assert window.source.text() == "/videos/dive1.mp4"


def test_video_picker_offers_the_library_extensions(window, monkeypatch):
    from deep_framex.config.video_discovery import VIDEO_EXTENSIONS

    seen = {}

    def picker(_parent, _caption, _start, filters):
        seen["filters"] = filters
        return [], ""

    monkeypatch.setattr(QFileDialog, "getOpenFileNames", picker)
    window.select_files()
    for ext in VIDEO_EXTENSIONS:
        assert f"*{ext}" in seen["filters"]
    assert "*.avi" not in seen["filters"]


# --------------------------------------------------------------------------
# Loading values the library reads differently from Python's bool()/float()
# --------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("value", "expected"),
    [("true", True), ('"false"', None), ('"False"', None), ('"TRUE"', True), ("false", None)],
)
def test_stream_output_is_read_like_the_library(window, value, expected):
    load(window, f"rules:\n  - interval_s: 5\nstream_output: {value}\n")
    assert saved(window).get("stream_output") is expected


def test_non_numeric_constraint_bound_does_not_abort_loading(window, dialogs):
    load(
        window,
        """
rules:
  - interval_s: 5
    constraints:
      - column: depth
        min: abc
        max: 1200
  - interval_s: 10
metadata:
  cruise_id: FK250101
""",
    )
    spec = saved(window)
    assert spec["rules"][0]["constraints"] == [{"column": "depth", "max": 1200}]
    assert spec["rules"][1] == {"interval_s": 10.0}
    assert spec["metadata"] == {"cruise_id": "FK250101"}  # loading carried on
    assert any("not a number" in text for _kind, text in dialogs)
