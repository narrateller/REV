"""Build the A2-0 skeleton from the master YAML using freecadcmd."""

import json
import math
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

import FreeCAD as App
import Part
import yaml


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
AXES = {"X": App.Vector(1, 0, 0), "Y": App.Vector(0, 1, 0), "Z": App.Vector(0, 0, 1)}


def load_layout():
    return yaml.safe_load((ROOT / "design/layout.a20.yaml").read_text(encoding="utf-8"))


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
                    encoding="utf-8", newline="\n")


def save_fcstd(doc, destination):
    with TemporaryDirectory(prefix="rev-t210-fcstd-") as directory:
        temporary = Path(directory) / destination.name
        doc.recompute()
        doc.saveAs(str(temporary))
        destination.write_bytes(temporary.read_bytes())


def make_shape(data):
    if "box_mm" in data:
        x, y, z, dx, dy, dz = data["box_mm"]
        return Part.makeBox(dx, dy, dz, App.Vector(x, y, z))
    if "cylinder_mm" in data:
        x, y, z, outer, length, inner = data["cylinder_mm"]
        point = App.Vector(x, y, z)
        direction = AXES[data["axis"]]
        stock = Part.makeCylinder(outer/2, length, point, direction)
        return stock.cut(Part.makeCylinder(inner/2, length, point, direction)) if inner else stock
    if "partial_cylinder_mm" in data:
        x, y, z, diameter, length, fraction = data["partial_cylinder_mm"]
        radius = diameter/2
        low, high = -1.0, 1.0
        for _ in range(56):
            level = (low+high)/2
            segment = .5+(math.asin(level)+level*math.sqrt(1-level**2))/math.pi
            if segment < fraction:
                low = level
            else:
                high = level
        cylinder = Part.makeCylinder(radius, length, App.Vector(x,y,z), AXES["X"])
        liquid = Part.makeBox(length, diameter, radius*(1+level), App.Vector(x,y-radius,z-radius))
        return cylinder.common(liquid)
    if "rounded_x_mm" in data:
        x, y, z, length, width, height, radius = data["rounded_x_mm"]
        stock = Part.makeBox(length, width, height, App.Vector(x, y-width/2, z-height/2))
        edges = [edge for edge in stock.Edges if edge.BoundBox.XLength > 0]
        return stock.makeFillet(radius, edges)
    if "washer_mm" in data:
        x,y,z,od,length,bore,chamfer = data["washer_mm"]
        direction = AXES["X"] if data["plate_face"] == "start" else -AXES["X"]
        origin = App.Vector(x if data["plate_face"] == "start" else x+length,y,z)
        bevel = Part.makeCone(od/2-chamfer, od/2, chamfer, origin, direction)
        ring = Part.makeCylinder(od/2, length-chamfer, origin+direction*chamfer, direction)
        return bevel.fuse(ring).cut(Part.makeCylinder(bore/2, length, origin, direction)).removeSplitter()
    if "loft_y_mm" in data:
        loft = data["loft_y_mm"]
        x0, x1 = loft["x_limits_mm"]
        sections = []
        for y, z0, z1 in loft["sections_y_z0_z1_mm"]:
            vertices = [App.Vector(x, y, z) for x, z in ((x0,z0), (x1,z0), (x1,z1), (x0,z1), (x0,z0))]
            sections.append(Part.makePolygon(vertices))
        return Part.makeLoft(sections, True, True)
    if "stock" in data:
        return make_shape(data["stock"]).cut([make_shape(v) for v in data["voids"]]).removeSplitter()
    if "fuse" in data:
        first, *rest = [make_shape(piece) for piece in data["fuse"]]
        return first.fuse(rest).removeSplitter()
    if "compound" in data:
        return Part.makeCompound([make_shape(piece) for piece in data["compound"]])
    raise ValueError(f"Unknown solid specification: {data}")


def tag(obj, field, kind, value):
    obj.addProperty(kind, field, "REV")
    setattr(obj, field, value)


def bounds(shape):
    bb = shape.BoundBox
    return [getattr(bb, f"{axis}{edge}") for edge in ("Min", "Max") for axis in "XYZ"]


def moving_clearances(layout, shapes):
    pairs = layout["motion_pairs"]
    result = {}
    for pose, shifts in layout["poses"].items():
        placed = {}
        for name in {name for pair in pairs for name in pair}:
            shape = shapes[name].copy()
            group = layout["bodies"][name]["group"]
            if group in shifts:
                shape.translate(App.Vector(*shifts[group]))
            placed[name] = shape
        measurements = {}
        for first, second in pairs:
            a, b = placed[first], placed[second]
            volume_mm3 = a.common(b).Volume if a.BoundBox.intersect(b.BoundBox) else 0
            measurements[first+"/"+second] = {
                "free_clearance_mm": 0.0 if volume_mm3 > 0 else a.distToShape(b)[0],
                "overlap_mm3": volume_mm3,
            }
        result[pose] = measurements
    return result


def check_fill_passage(layout, shapes):
    probe = make_shape(layout["geometry_checks"]["fill_passage_probe"])
    measured = {}
    for name, original in shapes.items():
        spec = layout["bodies"][name]
        if "feed_path" in spec["roles"]:
            continue
        shape = original.copy()
        shift = layout["poses"]["fill"].get(spec["group"], [0,0,0])
        shape.translate(App.Vector(*shift))
        if probe.BoundBox.intersect(shape.BoundBox):
            overlap = probe.common(shape).Volume
            if overlap > 0:
                measured[name] = overlap
    return {"pose":"fill", "profile_area_mm2":probe.BoundBox.XLength*probe.BoundBox.YLength,
            "intersections_mm3":measured}


def build():
    layout = load_layout()
    doc = App.newDocument("Skeleton_A20")
    translations = layout["coordinates"]["translations_mm"]
    parts = {}
    for name, shift in translations.items():
        group = doc.addObject("App::Part", name)
        group.Placement.Base = App.Vector(*shift)
        parts[name] = group

    records, roles, shapes = [], {}, {}
    for name, spec in layout["bodies"].items():
        shape = make_shape(spec["shape"])
        if not shape.Solids or not shape.isValid() or shape.Volume <= 0:
            raise ValueError(f"{name}: invalid or empty shape")
        role = spec["roles"]
        virtual = role == ["feed_path"]
        material = spec.get("material", "virtual:feed")
        density = spec.get("density_kg_m3")
        if density is None:
            total_kg = 0 if virtual else spec["equivalent_mass_kg"]+spec.get("nose", {}).get("mass_kg",0)
            density = 1.0 if virtual else total_kg/(shape.Volume*1e-9)
        row = dict(name=name, role=role, material=material, density_kg_m3=density,
                   volume_mm3=shape.Volume, bbox_mm=bounds(shape),
                   mass_kg=0.0 if virtual else density*shape.Volume*1e-9)
        if not virtual:
            row.update(mass_row=spec["mass_row"], base_share=spec["base_share"])
            if "nose" in spec:
                row["nose"] = spec["nose"]
        records.append(row)
        roles[name] = dict(role=role, material=material, density_kg_m3=density)

        shapes[name] = shape.copy()
        obj = doc.addObject("Part::Feature", name)
        group = spec["group"]
        parts[group].addObject(obj)
        shape.translate(-App.Vector(*translations[group]))
        obj.Shape = shape
        tag(obj, "RevRole", "App::PropertyStringList", role)
        tag(obj, "RevMaterial", "App::PropertyString", material)
        tag(obj, "RevDensity_kg_m3", "App::PropertyFloat", density)
        if not virtual:
            tag(obj, "RevMassRow", "App::PropertyString", spec["mass_row"])
        if "pair" in spec:
            tag(obj, "RevPair", "App::PropertyString", spec["pair"])
            tag(obj, "RevStrokeAxis", "App::PropertyVector", App.Vector(*spec["stroke_axis"]))
        if obj.ViewObject is not None:
            obj.ViewObject.ShapeColor = {
                "Frame": (0.32, .39, .46), "Ram": (.8, .38, .20), "MainCylinder": (.42, .47, .54),
                "Station": (.21, .46, .56), "Chamber": (.49, .49, .53), "Feed": (.33,.57,.45),
            }.get(group, (.66,.69,.72))
            if group == "Guards" or virtual:
                obj.ViewObject.Transparency = 78

    save_fcstd(doc, HERE / "skeleton_A20.FCStd")
    write_json(HERE / "bodies.json", records)
    for name, data in (("roles", roles), ("poses", layout["poses"])):
        (HERE / f"{name}.yaml").write_text(
            yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8", newline="\n")
    if path := os.environ.get("REV_T210_MOVE_JSON"):
        write_json(Path(path), {"clearances":moving_clearances(layout, shapes),
                                "fill_passage":check_fill_passage(layout, shapes)})
    App.closeDocument(doc.Name)


if __name__ == "__main__" or any(Path(arg).resolve() == Path(__file__).resolve() for arg in sys.argv[1:]):
    try:
        build()
    except Exception:
        import traceback

        traceback.print_exc()
        os._exit(1)
    os._exit(0)
