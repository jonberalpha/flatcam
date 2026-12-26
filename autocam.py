"""
One-click milling files: writes G-code for everything that was loaded
from Gerber/Excellon files, using the application defaults (mm).
"""
import os
import re

from shapely.geometry import Polygon, box
from shapely.ops import unary_union

from camlib import Geometry, CNCjob

# File name patterns of KiCad / Protel exports.
LAYERS = (('top', r'F[_.]Cu|\.gtl$'),
          ('bottom', r'B[_.]Cu|\.gbl$'),
          ('outline', r'Edge[_.]Cuts|\.gko$|\.gm1$'))

OWN_FILES = r'^(1_top|2_drill_.*|3_bottom|4_cutout)\.nc$'
CUTOUT_DEPTH_PER_PASS = 0.6

# Used until other values are set in the dialog.
MACHINE = {"autocam_travelz": 5.0,      # mm above the copper
           "autocam_rpm": 10000,        # 0: send no speed
           "autocam_same_rpm": True,    # drill with the milling speed
           "autocam_drill_rpm": 10000,
           "autocam_plunge": 60.0,      # V-bit, mm/min
           "autocam_cut_feed": 120.0,   # cutout X/Y, mm/min
           "autocam_cut_plunge": 60.0}  # cutout Z, mm/min


def layer_of(filename):
    for layer, pattern in LAYERS:
        if re.search(pattern, filename, re.IGNORECASE):
            return layer
    return None


def polygons(geo):
    """All polygons in a (nested) list or multi-geometry."""
    if isinstance(geo, Polygon):
        return [geo]
    parts = geo if isinstance(geo, list) else getattr(geo, 'geoms', [])
    return [p for part in parts for p in polygons(part)]


def set_plunge_feed(gcode, plunge, feed):
    """
    Uses another feed rate for moving into the material than for cutting.
    F stays active, so it is set again on the next X/Y cut.
    """
    lines, plunged = [], False
    for line in gcode.split('\n'):
        if line.startswith('G01 Z'):
            line += " F%.2f" % plunge
            plunged = True
        elif plunged and line.startswith('G01 X'):
            line += " F%.2f" % feed
            plunged = False
        lines.append(line)
    return '\n'.join(lines)


def write(path, gcode):
    # Give the spindle two seconds to spin up.
    gcode = re.sub(r'^(M03.*)$', r'\1\nG4 P2', gcode, flags=re.MULTILINE)
    with open(path, 'w') as f:
        f.write(gcode)


def mill(paths, path, d, tooldia, z_cut, feedrate, plunge, depth_per_pass=None):
    geo = Geometry()
    geo.solid_geometry = paths
    job = CNCjob(units="MM", z_move=d["autocam_travelz"], feedrate=feedrate,
                 z_cut=z_cut, tooldia=tooldia,
                 spindlespeed=d["autocam_rpm"] or None)
    job.generate_from_geometry_2(geo, tooldia=tooldia, tolerance=0.0005,
                                 multidepth=depth_per_pass is not None,
                                 depthpercut=depth_per_pass)
    write(path, set_plunge_feed(job.gcode, plunge, feedrate))


def isolation(source, mirror_x, d):
    dia = d["gerber_isotooldia"]
    overlap = d["gerber_isooverlap"]
    copper = Geometry()
    copper.solid_geometry = unary_union(polygons(source.solid_geometry))
    if mirror_x is not None:
        copper.mirror("Y", (mirror_x, 0))
    return [copper.isolation_geometry((2 * i + 1) / 2.0 * dia - i * overlap * dia)
            for i in range(int(d["gerber_isopasses"]))]


def cutout(source, d):
    """Path around the board with four holding tabs."""
    radius = d["gerber_cutouttooldia"] / 2.0
    drawn = unary_union(polygons(source.solid_geometry))
    board = unary_union([Polygon(p.exterior) for p in polygons(drawn)])
    ring = unary_union([p.exterior for p in polygons(board.buffer(radius))])

    xmin, ymin, xmax, ymax = ring.bounds
    xmid, ymid = (xmin + xmax) / 2.0, (ymin + ymax) / 2.0
    half = d["gerber_cutoutgapsize"] / 2.0 + radius
    tabs = unary_union([box(xmid - half, ymin - 1, xmid + half, ymax + 1),
                        box(xmin - 1, ymid - half, xmax + 1, ymid + half)])
    paths = ring.difference(tabs)
    return list(getattr(paths, 'geoms', [paths]))


def drill_rpm(d):
    return d["autocam_rpm"] if d["autocam_same_rpm"] else d["autocam_drill_rpm"]


def spindle_command(rpm):
    return "M03 S%d" % rpm if rpm else "M03 without a speed"


def readme(files, d, warnings):
    """Text of the README.txt: what to run, in which order, with which tool."""
    vbit = "V-bit, %s mm tip, %s deg" % (d.get("autocam_vtip", 0.1),
                                        d.get("autocam_vangle", 30))
    lines = ["MILLING ORDER", "",
             "Before you start",
             "  - X/Y zero: lower left corner of the board.",
             "  - Z zero: copper surface. Set it again after every tool change.",
             "  - Leave spare material around the board and use a spoilboard.",
             "  - The tool moves between cuts %s mm above the copper."
             % d["autocam_travelz"],
             "    Clamps and screws must be lower than that.",
             "  - Spindle: milling %s, drilling %s."
             % (spindle_command(d["autocam_rpm"]), spindle_command(drill_rpm(d))),
             "    Check that it is running before the first cut.",
             "  - First time: run a file in the air to check direction and size.",
             ""]
    step = 0
    for name in files:
        if name == '1_top.nc':
            text = "%s, cut depth %s mm" % (vbit, -d["geometry_cutz"])
        elif name.startswith('2_drill'):
            text = "drill %s mm, depth %s mm. Do not move the board." % (
                name.split('_')[2].split('mm')[0], -d["excellon_drillz"])
        elif name == '3_bottom.nc':
            step += 1
            lines += ["%d. FLIP the board LEFT to RIGHT. Set X/Y zero on the new"
                      % step,
                      "   lower left corner and check it against the drilled holes."]
            text = "%s, cut depth %s mm (already mirrored)" % (vbit, -d["geometry_cutz"])
        else:
            text = "end mill %s mm, depth %s mm, holding tabs stay" % (
                d["gerber_cutouttooldia"], -d["excellon_drillz"])
        step += 1
        lines += ["%d. %s" % (step, name), "   " + text]
    if warnings:
        lines += ["", "WARNING"] + warnings
    return "\n".join(lines) + "\n"


def export_all(objects, d, folder, parts):
    """
    :param objects: Objects of the project.
    :param d: Application defaults, in mm.
    :param folder: Output folder.
    :param parts: Any of 'top', 'bottom', 'drill', 'outline'.
    :return: (written file names, names of ignored files, warnings)
    """
    d = dict(MACHINE, **d)
    gerbers, drills, ignored = {}, [], []
    for obj in objects:
        if not getattr(obj, 'from_file', False):
            continue
        name = obj.options['name']
        if obj.kind == 'excellon':
            if obj.drills:
                drills.append(obj)
        elif layer_of(name) is None:
            ignored.append(name)
        elif layer_of(name) in gerbers:
            raise ValueError("Two files for the same layer: " + name)
        else:
            gerbers[layer_of(name)] = obj

    if not gerbers and not drills:
        raise ValueError("Load Gerber and drill files first.")

    if not os.path.isdir(folder):
        os.makedirs(folder)

    # Files of an earlier run must not end up on the machine by mistake.
    for name in os.listdir(folder):
        if re.match(OWN_FILES, name):
            os.remove(os.path.join(folder, name))

    written, warnings = [], []

    def target(name):
        written.append(name)
        return os.path.join(folder, name)

    # The bottom side is mirrored about the middle of the board, so that
    # (0, 0) is again the lower left corner after flipping it left to right.
    reference = [gerbers['outline']] if 'outline' in gerbers else \
        list(gerbers.values()) + drills
    bounds = [o.bounds() for o in reference]
    mirror_x = (min(b[0] for b in bounds) + max(b[2] for b in bounds)) / 2.0

    for number, side in (('1', 'top'), ('3', 'bottom')):
        if side in gerbers and side in parts:
            copper = unary_union(polygons(gerbers[side].solid_geometry))
            grown = copper.buffer(d["gerber_isotooldia"] / 2.0)
            merged = len(polygons(copper)) - len(polygons(grown))
            if merged > 0:
                warnings.append("%s: cut too wide, %d copper areas will not be "
                                "separated." % (side, merged))
            paths = isolation(gerbers[side], mirror_x if side == 'bottom' else None, d)
            mill(paths, target("%s_%s.nc" % (number, side)), d,
                 d["gerber_isotooldia"], d["geometry_cutz"], d["geometry_feedrate"],
                 d["autocam_plunge"])

    # One file per drill size, so no tool change support is needed.
    for obj in (drills if 'drill' in parts else []):
        for tool in sorted(obj.tools, key=lambda t: obj.tools[t]["C"]):
            if not any(hole['tool'] == tool for hole in obj.drills):
                continue
            job = CNCjob(units="MM", z_move=d["autocam_travelz"],
                         feedrate=d["excellon_feedrate"], z_cut=d["excellon_drillz"],
                         spindlespeed=drill_rpm(d) or None)
            job.generate_from_excellon_by_tool(obj, tools=tool)
            name = "2_drill_%.2fmm.nc" % obj.tools[tool]["C"]
            if name in written:
                name = name[:-3] + "_" + str(len(written)) + ".nc"
            write(target(name), job.gcode)

    if 'outline' in gerbers and 'outline' in parts:
        mill(cutout(gerbers['outline'], d), target("4_cutout.nc"), d,
             d["gerber_cutouttooldia"], d["excellon_drillz"], d["autocam_cut_feed"],
             d["autocam_cut_plunge"], CUTOUT_DEPTH_PER_PASS)

    written.sort()
    with open(os.path.join(folder, "README.txt"), 'w') as f:
        f.write(readme(written, d, warnings))

    return written + ["README.txt"], ignored, warnings
