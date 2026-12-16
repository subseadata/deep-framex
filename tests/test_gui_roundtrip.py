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


# --------------------------------------------------------------------------
# Values the widgets would round, clamp or truncate are saved as loaded
# --------------------------------------------------------------------------
def test_numbers_beyond_widget_precision_and_range_are_kept(window):
    load(
        window,
        """
rules:
  - interval_s: 0.0333333
    constraints:
      - column: depth
        min: 1000.12345
initial_offset_s: 0.12345
interpolation_window: 5000
max_workers: 512
""",
    )
    window.rules.list.setCurrentRow(0)  # show the rule in the editor
    spec = saved(window)
    assert spec["rules"][0]["interval_s"] == 0.0333333
    assert spec["rules"][0]["constraints"][0]["min"] == 1000.12345
    assert spec["initial_offset_s"] == 0.12345
    assert spec["interpolation_window"] == 5000
    assert spec["max_workers"] == 512


def test_editing_one_field_keeps_the_other_loaded_values(window):
    load(
        window,
        """
rules:
  - interval_s: 0.0333333
    periods:
      - start: "2024-01-15T10:00:00.123456Z"
        end: "2024-01-15T10:30:00Z"
""",
    )
    window.rules.list.setCurrentRow(0)
    window.rules._add_period_clicked()  # an edit that re-reads every widget
    rule = saved(window)["rules"][0]
    assert rule["interval_s"] == 0.0333333
    assert rule["periods"][0]["start"] == "2024-01-15T10:00:00.123456Z"


def test_an_edited_number_saves_the_new_value(window):
    load(window, "rules:\n  - interval_s: 0.0333333\n")
    window.rules.list.setCurrentRow(0)
    window.rules.interval.setValue(2.5)
    assert saved(window)["rules"][0]["interval_s"] == 2.5


def test_sub_millisecond_times_are_kept(window):
    load(
        window,
        """
rules:
  - interval_s: 5
    periods:
      - start: "2024-01-15T10:00:00.000250Z"
        end: "2024-01-15T10:30:00.123456Z"
sensors:
  - file: nav.csv
    timestamp: ts
    latitude: lat
    start_time: "2024-01-15T09:59:59.999999Z"
video_start_times:
  a.mp4: "2024-01-15T10:00:00.000001Z"
""",
    )
    spec = saved(window)
    assert spec["rules"][0]["periods"][0] == {
        "start": "2024-01-15T10:00:00.000250Z",
        "end": "2024-01-15T10:30:00.123456Z",
    }
    assert spec["sensors"][0]["start_time"] == "2024-01-15T09:59:59.999999Z"
    assert spec["video_start_times"] == {"a.mp4": "2024-01-15T10:00:00.000001Z"}


def test_filename_extension_keeps_its_case(window):
    load(window, 'rules:\n  - interval_s: 5\nfilename_template: "{utc}_{video_stem}.JPEG"\n')
    assert saved(window)["filename_template"] == "{utc}_{video_stem}.JPEG"


def test_times_without_a_timezone_warn_when_read_as_utc(window, dialogs):
    load(
        window,
        """
rules:
  - interval_s: 5
    periods:
      - start: 2024-01-15 10:00:00
        end: "2024-01-15T10:30:00Z"
sensors:
  - file: nav.csv
    timestamp: ts
    latitude: lat
    start_time: "2024-01-15T09:00:00"
video_start_times:
  a.mp4: 2024-01-15 10:00:00
""",
    )
    spec = saved(window)
    assert spec["rules"][0]["periods"][0]["start"] == "2024-01-15T10:00:00Z"
    assert spec["sensors"][0]["start_time"] == "2024-01-15T09:00:00Z"
    assert spec["video_start_times"] == {"a.mp4": "2024-01-15T10:00:00Z"}
    text = " ".join(t for _kind, t in dialogs)
    assert text.count("has no timezone") == 3


def test_date_edits_show_and_return_utc_whatever_the_local_time_zone(app):
    from deep_framex.gui.helpers import utc_edit, utc_text

    edit = utc_edit("2024-01-15T10:00:00Z")
    assert edit.text() == "2024-01-15 10:00:00.000 UTC"
    edit.setDateTime(edit.dateTime().addSecs(60))  # a user edit
    assert utc_text(edit) == "2024-01-15T10:01:00Z"


# --------------------------------------------------------------------------
# Timestamp columns
# --------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("timestamp", "expected"),
    [
        ("ts", "ts"),
        ("[Date, Time]", ["Date", "Time"]),
        ("[Date, Time, Zone]", ["Date", "Time", "Zone"]),
        ("[ts]", "ts"),  # a one-item list means the same as the plain column
    ],
)
def test_any_number_of_timestamp_columns_round_trips(window, dialogs, timestamp, expected):
    load(
        window,
        f"""
rules:
  - interval_s: 5
sensors:
  - file: nav.csv
    timestamp: {timestamp}
    depth: z
""",
    )
    assert saved(window)["sensors"][0]["timestamp"] == expected
    errors, _warnings = window.validate_all()
    assert errors == []


def test_timestamp_columns_can_be_added_and_reordered(window):
    load(window, "rules:\n  - interval_s: 5\nsensors:\n  - file: nav.csv\n    timestamp: Time\n")
    tab = window.sensors
    tab._add_ts_clicked()
    tab.ts_table.cellWidget(1, 0).setEditText("Date")
    tab.ts_table.setCurrentCell(1, 0)
    tab._move_ts(-1)
    assert saved(window)["sensors"][0]["timestamp"] == ["Date", "Time"]


def test_an_empty_timestamp_row_is_an_error(window):
    load(window, "rules:\n  - interval_s: 5\nsensors:\n  - file: nav.csv\n    timestamp: ts\n")
    window.sensors._add_ts_clicked()
    errors, _warnings = window.validate_all()
    assert any("timestamp row" in e for e in errors)


# --------------------------------------------------------------------------
# Validation goes through the library
# --------------------------------------------------------------------------
def test_index_variables_are_accepted_in_the_filename_template(window):
    load(window, 'rules:\n  - interval_s: 5\nfilename_template: "{utc}_{index:05d}_{index1}.jpg"\n')
    errors, warnings = window.validate_all(for_run=True)
    assert errors == []
    assert warnings == []


def test_unknown_template_variable_blocks_a_run_but_not_a_save(window):
    load(window, 'rules:\n  - interval_s: 5\nfilename_template: "{utc}_{dpeth}.jpg"\n')
    errors, _ = window.validate_all(for_run=True)
    assert any("would reject" in e and "dpeth" in e for e in errors)
    errors, warnings = window.validate_all()
    assert errors == []
    assert any("would reject" in w and "dpeth" in w for w in warnings)


DISTANCE_WITH_TOP_LEVEL_MAPPINGS = """
rules:
  - interval_m: 5
mappings:
  timestamp: ts
  latitude: lat
  longitude: lon
"""


def test_distance_rule_with_top_level_mappings_can_be_saved(window):
    load(window, DISTANCE_WITH_TOP_LEVEL_MAPPINGS)
    errors, warnings = window.validate_all()
    assert errors == []
    assert not any("would reject" in w for w in warnings)


def test_distance_rule_with_top_level_mappings_cannot_run_from_the_gui(window):
    load(window, DISTANCE_WITH_TOP_LEVEL_MAPPINGS)
    errors, _ = window.validate_all(for_run=True)
    assert any("Sensors tab" in e for e in errors)


def test_library_rejections_are_numbered_like_the_tabs(window):
    load(window, "rules:\n  - interval_s: 5\n  - interval_m: 5\n")
    errors, _ = window.validate_all(for_run=True)
    assert any("Rule 2 uses 'interval_m'" in e for e in errors)


def test_keys_kept_verbatim_are_checked_by_the_library(window):
    load(
        window,
        """
rules:
  - interval_s: 5
sensor_time_shift: "01:00:00"
sensor_start_time: "2024-01-15T10:00:00Z"
""",
    )
    errors, _ = window.validate_all(for_run=True)
    assert any("mutually exclusive" in e for e in errors)


def test_library_warnings_are_shown(window):
    load(window, "rules:\n  - interval_s: 5\ninterpolation_window: 0\n")
    _, warnings = window.validate_all()
    assert any("interpolation_window" in w and "at least 1" in w for w in warnings)


def test_manual_start_time_without_timezone_is_an_error(window):
    load(window, "rules:\n  - interval_s: 5\n")
    window.start_times.dialog.set_mappings({"a.mp4": "2025-11-15T10:00:00"})
    errors, _ = window.validate_all()
    assert any("no timezone" in e for e in errors)


# --------------------------------------------------------------------------
# Output extension
# --------------------------------------------------------------------------
def test_loaded_unsupported_extension_is_dropped_with_a_warning(window, dialogs):
    load(window, 'rules:\n  - interval_s: 5\nfilename_template: "{utc}_{video_stem}.png"\n')
    assert saved(window)["filename_template"] == "{utc}_{video_stem}.jpg"
    assert any("'.png'" in text for _kind, text in dialogs)


def test_typed_unsupported_extension_warns(window):
    load(window, "rules:\n  - interval_s: 5\n")
    window.settings.template.setText("{utc}.png")
    assert "'.png'" in window.settings.template_warn.text()
    _, warnings = window.validate_all()
    assert any("'.png'" in w for w in warnings)


# --------------------------------------------------------------------------
# Save / Run share one validate-and-confirm step
# --------------------------------------------------------------------------
def test_save_writes_the_spec_when_it_is_valid(window, monkeypatch, tmp_path):
    target = tmp_path / "spec.yaml"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: (str(target), ""))
    load(window, 'rules:\n  - interval_s: 5\nfilename_template: "{utc}.jpg"\n')
    window.save()
    assert yaml.safe_load(target.read_text())["rules"] == [{"interval_s": 5.0}]


def test_save_stops_when_warnings_are_cancelled(window, monkeypatch, tmp_path, dialogs):
    target = tmp_path / "spec.yaml"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: (str(target), ""))
    load(window, 'rules:\n  - interval_s: 5\nfilename_template: "{video_stem}.jpg"\n')  # no {utc}
    window.save()  # the dialogs fixture answers Cancel
    assert not target.exists()
    assert any(kind == "question" and "Save anyway?" in text for kind, text in dialogs)


def test_run_stops_on_errors(window, monkeypatch, dialogs):
    started = []
    monkeypatch.setattr(
        "deep_framex.gui.spec_editor.ProcessOutputWindow.start", lambda *a: started.append(a)
    )
    load(window, "rules:\n  - interval_m: 5\n")  # no position source
    window.source.setText("/videos/dive1.mp4")
    window.run_deep_framex()
    assert started == []
    assert any(kind == "critical" for kind, _text in dialogs)


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------
def test_refill_combo_keeps_what_the_combo_shows(app):
    from deep_framex.gui.helpers import NoScrollComboBox, editable_combo, refill_combo

    editable = editable_combo(["a", "b"])
    editable.setEditText("typed")
    refill_combo(editable, ["x", "y"])
    assert editable.currentText() == "typed"
    assert [editable.itemText(i) for i in range(editable.count())] == ["x", "y"]

    fixed = NoScrollComboBox()
    fixed.addItems(["a", "b"])
    fixed.setCurrentText("b")
    refill_combo(fixed, ["x"])
    assert fixed.currentText() == "b"  # kept, and added back to the items
    assert [fixed.itemText(i) for i in range(fixed.count())] == ["x", "b"]


def test_split_source(tmp_path):
    from deep_framex.gui.helpers import split_source

    assert split_source("") == []
    assert split_source(f"  {tmp_path}  ") == [str(tmp_path)]
    assert split_source("/v/a.mp4, /v/b.mp4,") == ["/v/a.mp4", "/v/b.mp4"]
