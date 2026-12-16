
"""Editor tab for frame-sampling rules, time periods, and sensor constraints."""

import copy
from collections.abc import Callable

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from .helpers import (
    button,
    hint,
    arrow_buttons,
    number_spin,
    make_table,
    to_qdt,
    utc_edit,
    now_utc_iso,
    remove_selected_row,
    OptionalNumber,
    refill_combo,
    Quoted,
    NoScrollComboBox,
    parse_iso,
    iso_utc,
    set_spin,
    spin_value,
    utc_text,
)

# Rule units: (spec key, interval suffix, label in the unit dropdown)
UNITS = {
    "s": ("interval_s", " s", "seconds of video (interval_s)"),
    "m": ("interval_m", " m", "metres travelled (interval_m)"),
}

def clean_num(x: float) -> float | int:
    """A whole-number float as an int (so YAML shows 1200, not 1200.0)."""
    return int(x) if isinstance(x, float) and x.is_integer() else x

# --------------------------------------------------------------------------
# Rules tab
# --------------------------------------------------------------------------
class RulesTab(QWidget):
    """Edits the spec's rules: an interval (seconds or metres), optional
    periods and optional sensor constraints for each.

    Each rule is held as a dict with keys unit ("s" or "m"), interval,
    periods ([{start, end}] as ISO 8601 UTC text) and constraints
    ([{column, min, max}]).

    Args:
        names_provider: returns the sensor names constraints may use.
    """

    def __init__(self, names_provider: Callable[[], list[str]]) -> None:
        super().__init__()
        self._names = names_provider
        self._rules: list[dict] = []
        self._row = -1
        self._loading = False

        # ---- left: list of rules
        self.list = QListWidget()
        self.list.currentRowChanged.connect(self._on_row)
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.addWidget(QLabel("<b>Rules</b>"))
        ll.addWidget(self.list, 1)
        btns = QHBoxLayout()
        btns.addWidget(button("+ Add", self.add_rule, "Add a rule"))
        btns.addWidget(button("Duplicate", self.duplicate_rule))
        btns.addWidget(button("Delete", self.delete_rule))
        btns.addStretch(1)
        for b in arrow_buttons(lambda: self.move(-1), lambda: self.move(1)):
            btns.addWidget(b)
        ll.addLayout(btns)

        # ---- right: editor
        self.editor = QWidget()
        el = QVBoxLayout(self.editor)
        el.addWidget(
            hint(
                "Inside one rule, the periods and all constraints must hold at the same "
                "time (AND). Different rules are combined (OR): each one adds its own "
                "frames and duplicates are removed."
            )
        )
        form = QFormLayout()
        irow = QHBoxLayout()
        self.interval = number_spin(3, 0.001, 1e6, " s", 10.0)
        self.interval.valueChanged.connect(self._changed)
        irow.addWidget(self.interval)
        self.unit = NoScrollComboBox()
        for key, (_spec, _suffix, label) in UNITS.items():
            self.unit.addItem(label, key)
        self.unit.currentIndexChanged.connect(self._unit_changed)
        irow.addWidget(self.unit, 1)
        form.addRow("One frame every:", irow)
        form.addRow(
            hint(
                "Metres sample by distance along the nav track, so frames stay evenly "
                "spaced when the vehicle slows down or holds station. It needs a sensor "
                "file that maps both latitude and longitude."
            )
        )
        el.addLayout(form)

        pg = QGroupBox("Periods (optional, UTC)")
        pl = QVBoxLayout(pg)
        self.periods = make_table(["start", "end"])
        pl.addWidget(self.periods)
        pb = QHBoxLayout()
        pb.addWidget(button("+ Add period", self._add_period_clicked))
        pb.addWidget(button("Remove", self._remove_period_clicked))
        pb.addStretch(1)
        pl.addLayout(pb)
        pl.addWidget(hint("No period = the rule applies to the whole session."))
        el.addWidget(pg)

        cg = QGroupBox("Constraints (optional)")
        cl = QVBoxLayout(cg)
        self.constraints = make_table(["column", "min", "max"])
        cl.addWidget(self.constraints)
        cb = QHBoxLayout()
        cb.addWidget(button("+ Add constraint", self._add_constraint_clicked))
        cb.addWidget(button("Remove", self._remove_constraint_clicked))
        cb.addStretch(1)
        cl.addLayout(cb)
        cl.addWidget(
            hint(
                "Columns are the names defined on the Sensors tab. Tick min and/or max "
                "to activate a bound (frames are kept where min ≤ value ≤ max)."
            )
        )
        el.addWidget(cg)
        el.addStretch(1)

        split = QSplitter(Qt.Orientation.Horizontal)
        split.addWidget(left)
        split.addWidget(self.editor)
        split.setStretchFactor(0, 1)
        split.setStretchFactor(1, 3)
        lay = QVBoxLayout(self)
        lay.addWidget(split)
        self._populate(None)

    # ---- model <-> list ------------------------------------------------
    @staticmethod
    def _new_rule() -> dict:
        return {"unit": "s", "interval": 10.0, "periods": [], "constraints": []}

    @staticmethod
    def _summary(rule: dict, i: int) -> str:
        txt = f"Rule {i + 1}: every {rule['interval']:g} {rule['unit']}"
        if rule["periods"]:
            txt += f" · {len(rule['periods'])} period(s)"
        if rule["constraints"]:
            txt += f" · {len(rule['constraints'])} constraint(s)"
        return txt

    def _refresh_items(self) -> None:
        for i, r in enumerate(self._rules):
            self.list.item(i).setText(self._summary(r, i))

    def add_rule(self) -> None:
        """Append a rule (one frame every 10 s) and select it."""
        self._rules.append(self._new_rule())
        self.list.addItem(self._summary(self._rules[-1], len(self._rules) - 1))
        self.list.setCurrentRow(len(self._rules) - 1)

    def duplicate_rule(self) -> None:
        """Insert a copy of the selected rule after it."""
        r = self.list.currentRow()
        if r < 0:
            return
        self._rules.insert(r + 1, copy.deepcopy(self._rules[r]))
        self.list.insertItem(r + 1, "")
        self._refresh_items()
        self.list.setCurrentRow(r + 1)

    def delete_rule(self) -> None:
        """Delete the selected rule."""
        r = self.list.currentRow()
        if r < 0:
            return
        del self._rules[r]
        self.list.takeItem(r)
        self._refresh_items()

    def move(self, delta: int) -> None:
        """Move the selected rule up (delta -1) or down (+1)."""
        r = self.list.currentRow()
        r2 = r + delta
        if r < 0 or not 0 <= r2 < len(self._rules):
            return
        self._rules[r], self._rules[r2] = self._rules[r2], self._rules[r]
        self._refresh_items()
        self.list.setCurrentRow(r2)

    # ---- editor <-> model ----------------------------------------------
    def _on_row(self, row) -> None:
        self._row = row
        self._populate(self._rules[row] if 0 <= row < len(self._rules) else None)

    def _populate(self, rule) -> None:
        self._loading = True
        self.periods.setRowCount(0)
        self.constraints.setRowCount(0)
        if rule is None:
            self.editor.setEnabled(False)
        else:
            self.editor.setEnabled(True)
            self.unit.setCurrentIndex(self.unit.findData(rule["unit"]))
            self.interval.setSuffix(UNITS[rule["unit"]][1])
            set_spin(self.interval, rule["interval"])
            for p in rule["periods"]:
                self._add_period_row(p["start"], p["end"])
            for c in rule["constraints"]:
                self._add_constraint_row(c["column"], c["min"], c["max"])
        self._loading = False

    def _collect(self) -> dict:
        periods = []
        for r in range(self.periods.rowCount()):
            s = self.periods.cellWidget(r, 0)
            e = self.periods.cellWidget(r, 1)
            periods.append({"start": utc_text(s), "end": utc_text(e)})
        constraints = []
        for r in range(self.constraints.rowCount()):
            constraints.append(
                {
                    "column": self.constraints.cellWidget(r, 0).currentText(),
                    "min": self.constraints.cellWidget(r, 1).value(),
                    "max": self.constraints.cellWidget(r, 2).value(),
                }
            )
        return {
            "unit": self.unit.currentData(),
            "interval": spin_value(self.interval),
            "periods": periods,
            "constraints": constraints,
        }

    def _unit_changed(self, *_) -> None:
        self.interval.setSuffix(UNITS[self.unit.currentData()][1])
        self._changed()

    def _changed(self, *_) -> None:
        if self._loading or not 0 <= self._row < len(self._rules):
            return
        self._rules[self._row] = self._collect()
        self.list.item(self._row).setText(self._summary(self._rules[self._row], self._row))

    # ---- periods ---------------------------------------------------------
    def _add_period_row(self, start=None, end=None) -> None:
        r = self.periods.rowCount()
        self.periods.insertRow(r)
        for col, iso in ((0, start or now_utc_iso()), (1, end or now_utc_iso(3600))):
            w = utc_edit(iso)
            w.dateTimeChanged.connect(self._changed)
            self.periods.setCellWidget(r, col, w)

    def _add_period_clicked(self) -> None:
        if self._row < 0:
            return
        self._add_period_row()
        self._changed()

    def _remove_period_clicked(self) -> None:
        if remove_selected_row(self.periods):
            self._changed()

    # ---- constraints -----------------------------------------------------
    def _add_constraint_row(self, column="", mn=None, mx=None) -> None:
        r = self.constraints.rowCount()
        self.constraints.insertRow(r)
        combo = NoScrollComboBox()
        names = list(self._names())
        if column and column not in names:
            names.append(column)
        combo.addItems(names)
        if column:
            combo.setCurrentText(column)
        combo.currentTextChanged.connect(self._changed)
        self.constraints.setCellWidget(r, 0, combo)
        for col, val in ((1, mn), (2, mx)):
            w = OptionalNumber(number_spin(3, -1e9, 1e9))
            w.set_value(val)
            w.changed.connect(self._changed)
            self.constraints.setCellWidget(r, col, w)

    def _add_constraint_clicked(self) -> None:
        if self._row < 0:
            return
        self._add_constraint_row()
        self._changed()

    def _remove_constraint_clicked(self) -> None:
        if remove_selected_row(self.constraints):
            self._changed()

    def refresh_columns(self) -> None:
        """Update the constraint column choices after sensor names change."""
        names = list(self._names())
        for r in range(self.constraints.rowCount()):
            refill_combo(self.constraints.cellWidget(r, 0), names)

    # ---- import / export / validation -------------------------------------
    def to_list(self) -> list[dict]:
        """The rules as the spec's 'rules' list."""
        out = []
        for r in self._rules:
            d = {UNITS[r["unit"]][0]: float(r["interval"])}
            if r["periods"]:
                d["periods"] = [{"start": Quoted(p["start"]), "end": Quoted(p["end"])} for p in r["periods"]]
            if r["constraints"]:
                cons = []
                for c in r["constraints"]:
                    item = {"column": c["column"]}
                    if c["min"] is not None:
                        item["min"] = clean_num(c["min"])
                    if c["max"] is not None:
                        item["max"] = clean_num(c["max"])
                    cons.append(item)
                d["constraints"] = cons
            out.append(d)
        return out

    def from_list(self, data: list | None, warnings: list[str]) -> None:
        """Load the spec's 'rules' list, replacing the current rules.

        Args:
            data:     the 'rules' value from the spec.
            warnings: problems found (skipped rules, unreadable values) are
                      appended here.
        """
        self._rules = []
        self._row = -1
        self.list.clear()
        for i, item in enumerate(data or [], 1):
            keys = [k for k in ("interval_s", "interval_m") if isinstance(item, dict) and k in item]
            if len(keys) != 1:
                warnings.append(
                    f"Rule {i} skipped: it must be a mapping with exactly one of "
                    "'interval_s' or 'interval_m'."
                )
                continue
            rule = self._new_rule()
            rule["unit"] = "m" if keys[0] == "interval_m" else "s"
            try:
                rule["interval"] = float(item[keys[0]])
            except (TypeError, ValueError):
                warnings.append(f"Rule {i} skipped: {keys[0]} is not a number.")
                continue
            for j, p in enumerate(item.get("periods") or [], 1):
                period = {}
                for key in ("start", "end"):
                    dt = parse_iso(p.get(key, "")) if isinstance(p, dict) else None
                    if dt is None:
                        break
                    if dt.tzinfo is None:
                        warnings.append(
                            f"Rule {i}, period {j}: {key} has no timezone; it was read as "
                            "UTC and will be saved with Z."
                        )
                    period[key] = iso_utc(dt)
                else:
                    rule["periods"].append(period)
                    continue
                warnings.append(f"Rule {i}: a period with an unreadable start/end was skipped.")
            for c in item.get("constraints") or []:
                if not isinstance(c, dict) or "column" not in c:
                    warnings.append(f"Rule {i}: a constraint without 'column' was skipped.")
                    continue
                constraint = {"column": str(c["column"]), "min": None, "max": None}
                for bound in ("min", "max"):
                    if c.get(bound) is None:
                        continue
                    try:
                        constraint[bound] = float(c[bound])
                    except (TypeError, ValueError):
                        warnings.append(
                            f"Rule {i}: constraint on '{c['column']}' has a {bound} of "
                            f"{c[bound]!r}, which is not a number; that bound was left unset."
                        )
                rule["constraints"].append(constraint)
            self._rules.append(rule)
            self.list.addItem(self._summary(rule, len(self._rules) - 1))
        if self._rules:
            self.list.setCurrentRow(0)
        else:
            self._populate(None)

    def has_distance_rule(self) -> bool:
        """True when some rule samples by distance (interval_m)."""
        return any(r["unit"] == "m" for r in self._rules)

    def validate(self, names: list[str]) -> tuple[list[str], list[str]]:
        """Check the rules; returns (errors, warnings).

        Args:
            names: the sensor names a run will have (for constraint columns).
        """
        # Whether interval_m rules have a position source is checked by the
        # library (spec_from_dict), which also knows about a top-level mappings block.
        errors, warnings = [], []
        if not self._rules:
            errors.append("Rules: add at least one rule (the 'rules' section is required).")
        for i, r in enumerate(self._rules, 1):
            for j, p in enumerate(r["periods"], 1):
                s, e = to_qdt(p["start"]), to_qdt(p["end"])
                if s and e and e.toMSecsSinceEpoch() <= s.toMSecsSinceEpoch():
                    errors.append(f"Rule {i}, period {j}: end must be after start.")
            for j, c in enumerate(r["constraints"], 1):
                if not c["column"]:
                    errors.append(f"Rule {i}, constraint {j}: choose a column.")
                elif c["column"] not in names:
                    warnings.append(
                        f"Rule {i}, constraint {j}: column '{c['column']}' is not defined on the Sensors tab."
                    )
                if c["min"] is None and c["max"] is None:
                    errors.append(f"Rule {i}, constraint {j}: set min and/or max.")
                elif c["min"] is not None and c["max"] is not None and c["min"] > c["max"]:
                    errors.append(f"Rule {i}, constraint {j}: min is greater than max.")
        return errors, warnings
