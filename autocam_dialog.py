"""
Small window for the one-click workflow: load files or a ZIP, set the
tool, write the G-code.
"""
import math
import os
import tempfile
import traceback
import zipfile

from PyQt5 import QtWidgets

import autocam

DRILL_EXTENSIONS = ('.drl', '.xln')
TEMP_PREFIX = 'flatcam_zip_'

# "Reset to defaults" restores these: widget name and value.
DEFAULTS = {"tip": 0.1, "angle": 30, "depth": 0.07, "passes": 3,
            "feed": 120, "plunge": 60, "rpm": 10000, "drill_rpm": 10000,
            "travel": 5, "thickness": 1.6, "drill_feed": 100, "cutter": 2.0,
            "cut_feed": 120, "cut_plunge": 60}


def is_drill(name):
    return name.lower().endswith(DRILL_EXTENSIONS)


def unzip(path, folder):
    """
    Extracts copper, outline and drill files of a ZIP into the given
    folder. Folders inside the ZIP are ignored.

    :return: List of extracted files.
    """
    files = []
    with zipfile.ZipFile(path) as archive:
        for member in archive.namelist():
            name = os.path.basename(member)
            if name and (is_drill(name) or autocam.layer_of(name)):
                target = os.path.join(folder, name)
                with open(target, 'wb') as f:
                    f.write(archive.read(member))
                files.append(target)
    if not files:
        raise ValueError("No copper, outline or drill files in this ZIP.")
    return files


def width_of_v_bit(tip, angle, depth):
    """Width of the track a V bit cuts at the given depth."""
    return tip + 2 * depth * math.tan(math.radians(angle) / 2)


class AutoCamDialog(QtWidgets.QDialog):

    def __init__(self, app):
        super(AutoCamDialog, self).__init__(app.ui)
        self.app = app
        self.setWindowTitle("Mill PCB")
        d = dict(autocam.MACHINE, **app.defaults)
        outer = QtWidgets.QVBoxLayout(self)
        columns = QtWidgets.QHBoxLayout()

        load_btn = QtWidgets.QPushButton("1. Load ZIP or files ...")
        load_btn.clicked.connect(self.on_load)
        clear_btn = QtWidgets.QPushButton("Clear files")
        clear_btn.clicked.connect(self.on_clear)
        row = QtWidgets.QHBoxLayout()
        row.addWidget(load_btn, 1)
        row.addWidget(clear_btn)
        outer.addLayout(row)
        self.files_label = QtWidgets.QLabel()
        outer.addWidget(self.files_label)
        outer.addLayout(columns)
        left, right = QtWidgets.QVBoxLayout(), QtWidgets.QVBoxLayout()
        columns.addLayout(left)
        columns.addLayout(right)

        def group(title, layout):
            box = QtWidgets.QGroupBox(title)
            form = QtWidgets.QFormLayout(box)
            layout.addWidget(box)
            return form

        def number(form, label, value, low, high, step, suffix, decimals=2):
            spin = QtWidgets.QDoubleSpinBox()
            spin.setDecimals(decimals)
            spin.setRange(low, high)
            spin.setSingleStep(step)
            spin.setSuffix(suffix)
            spin.setValue(value)
            form.addRow(label, spin)
            return spin

        form = group("V-bit", left)
        self.tip = number(form, "Tip", d.get("autocam_vtip", 0.1), 0.01, 2, 0.05, " mm")
        self.angle = number(form, "Angle", d.get("autocam_vangle", 30), 5, 120, 5, " °", 0)
        self.depth = number(form, "Cut depth", -d["geometry_cutz"], 0.01, 1, 0.01, " mm")
        self.width = QtWidgets.QLabel()
        form.addRow("Cut width", self.width)
        self.passes = number(form, "Passes", d["gerber_isopasses"], 1, 10, 1, "", 0)
        self.feed = number(form, "Feed X/Y", d["geometry_feedrate"], 10, 3000, 10, " mm/min", 0)
        self.plunge = number(form, "Feed Z", d["autocam_plunge"], 5, 1000, 10, " mm/min", 0)

        form = group("Machine", left)
        self.rpm = number(form, "Spindle speed", d["autocam_rpm"],
                          0, 100000, 500, " rpm", 0)
        self.rpm.setSpecialValueText("not sent")
        self.same_rpm = QtWidgets.QCheckBox("Same speed for drilling")
        self.same_rpm.setChecked(d["autocam_same_rpm"])
        form.addRow(self.same_rpm)
        self.drill_rpm = number(form, "Drill speed", d["autocam_drill_rpm"],
                                0, 100000, 500, " rpm", 0)
        self.drill_rpm.setSpecialValueText("not sent")
        self.same_rpm.toggled.connect(self.drill_rpm.setDisabled)
        self.drill_rpm.setDisabled(self.same_rpm.isChecked())
        self.travel = number(form, "Safe height", d["autocam_travelz"],
                             1, 50, 1, " mm", 1)
        left.addStretch()

        form = group("Drilling and cutout", right)
        self.thickness = number(form, "Board thickness", d.get("autocam_thickness", 1.6),
                                0.2, 5, 0.1, " mm")
        self.drill_feed = number(form, "Drill feed Z", d["excellon_feedrate"],
                                 10, 1000, 10, " mm/min", 0)
        self.cutter = number(form, "Cutout tool", d["gerber_cutouttooldia"],
                             0.5, 6, 0.1, " mm")
        self.cut_feed = number(form, "Cutout feed X/Y", d["autocam_cut_feed"],
                               10, 3000, 10, " mm/min", 0)
        self.cut_plunge = number(form, "Cutout feed Z", d["autocam_cut_plunge"],
                                 5, 1000, 10, " mm/min", 0)

        form = group("Generate", right)
        self.parts = {}
        for key, label in (('top', "Top"), ('bottom', "Bottom (mirrored)"),
                           ('drill', "Drill"), ('outline', "Cutout")):
            self.parts[key] = QtWidgets.QCheckBox(label)
            self.parts[key].setChecked(True)
            form.addRow(self.parts[key])

        generate_btn = QtWidgets.QPushButton("2. GENERATE G-CODE")
        generate_btn.setDefault(True)
        generate_btn.clicked.connect(self.on_generate)
        reset_btn = QtWidgets.QPushButton("Reset to defaults")
        reset_btn.clicked.connect(self.on_reset)
        outer.addWidget(reset_btn)
        outer.addWidget(generate_btn)

        for spin in (self.tip, self.angle, self.depth):
            spin.valueChanged.connect(self.show_width)
        self.show_width()
        self.show_files()

    def on_clear(self):
        """Removes the loaded data. Files on disk are not touched."""
        self.app.on_file_new()
        self.show_files()

    def on_reset(self):
        """Restores the settings. They are saved when G-code is generated."""
        for name, value in DEFAULTS.items():
            getattr(self, name).setValue(value)
        self.same_rpm.setChecked(True)
        for check in self.parts.values():
            check.setChecked(True)

    def files(self):
        return [o for o in self.app.collection.get_list()
                if getattr(o, 'source_file', None)]

    def show_files(self):
        names = [o.options['name'] for o in self.files()]
        self.files_label.setText("\n".join(names) or "Nothing loaded yet.")

    def show_width(self):
        self.width.setText("%.3f mm" % width_of_v_bit(
            self.tip.value(), self.angle.value(), self.depth.value()))

    def error(self, e):
        self.app.log.error(traceback.format_exc())
        QtWidgets.QMessageBox.warning(self, "FlatCAM", str(e))

    def on_load(self):
        paths = QtWidgets.QFileDialog.getOpenFileNames(
            self, "Load ZIP or files", self.app.defaults.get("last_folder") or "")[0]
        if paths:
            try:
                self.load(paths)
            except Exception as e:
                self.error(e)
            self.show_files()

    def load(self, paths):
        """
        A ZIP replaces the project. Single files are added to it.
        """
        for path in paths:
            if path.lower().endswith('.zip'):
                # The extracted files are deleted again after loading.
                with tempfile.TemporaryDirectory(prefix=TEMP_PREFIX) as folder:
                    extracted = unzip(path, folder)
                    self.app.on_file_new()
                    for name in extracted:
                        obj = self.open(name)
                        # Write the G-code next to the ZIP.
                        obj.source_file = os.path.join(os.path.dirname(path),
                                                       os.path.basename(name))
                self.app.register_folder(path)
            else:
                self.open(path)

    def open(self, path):
        if is_drill(path):
            self.app.open_excellon(path)
        else:
            self.app.open_gerber(path)
        QtWidgets.QApplication.processEvents()
        return self.app.collection.get_list()[-1]

    def store_settings(self):
        values = {
            "autocam_vtip": self.tip.value(),
            "autocam_vangle": self.angle.value(),
            "autocam_thickness": self.thickness.value(),
            "gerber_isotooldia": round(width_of_v_bit(
                self.tip.value(), self.angle.value(), self.depth.value()), 4),
            "gerber_isopasses": int(self.passes.value()),
            "geometry_cutz": -self.depth.value(),
            "geometry_feedrate": self.feed.value(),
            "excellon_drillz": -round(self.thickness.value() + 0.2, 3),
            "excellon_feedrate": self.drill_feed.value(),
            "gerber_cutouttooldia": self.cutter.value(),
        }
        # Only known to this window, the preferences have no field for them.
        own = {
            "autocam_plunge": self.plunge.value(),
            "autocam_cut_feed": self.cut_feed.value(),
            "autocam_cut_plunge": self.cut_plunge.value(),
            "autocam_rpm": int(self.rpm.value()),
            "autocam_same_rpm": self.same_rpm.isChecked(),
            "autocam_drill_rpm": int(self.drill_rpm.value()),
            "autocam_travelz": self.travel.value(),
        }
        self.app.defaults.update(own)
        self.app.defaults.update(values)
        # Saving reads the preferences form, so it has to show the new values.
        for key in values:
            self.app.defaults_write_form_field(key)
        self.app.save_defaults(silent=True)

    def on_generate(self):
        try:
            if self.app.options["units"].upper() != "MM":
                raise ValueError("Set the units to MM first.")
            files = self.files()
            if not files:
                raise ValueError("Load Gerber and drill files first.")
            self.store_settings()

            source = files[0].source_file
            board = os.path.splitext(os.path.basename(source))[0].rsplit('-', 1)[0]
            folder = os.path.join(os.path.dirname(source), "gcode_" + board)
            parts = [k for k, check in self.parts.items() if check.isChecked()]
            written, ignored, warnings = autocam.export_all(
                files, self.app.defaults, folder, parts)
        except Exception as e:
            self.error(e)
            return

        text = "Saved to:\n%s\n\n%s" % (folder, "\n".join(written))
        if ignored:
            text += "\n\nNot used:\n" + "\n".join(ignored)
        if warnings:
            text += "\n\nWARNING:\n" + "\n".join(warnings)
        QtWidgets.QMessageBox.information(self, "FlatCAM", text)
