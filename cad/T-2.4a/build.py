"""Build the round-two screening frame from the released assembly and FE dimensions."""

from hashlib import sha256
import json
from math import cos, fsum, pi, sin, sqrt
from pathlib import Path
from tempfile import TemporaryDirectory

import FreeCAD as App
import Part
import yaml


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
BASE = ROOT / "cad/T-2.10"
CALC = ROOT / "calc/T-2.4a"
X = App.Vector(1, 0, 0)
Z = App.Vector(0, 0, 1)
STEEL_KG_M3 = 7850
FRONT_WASHER_T_MM = 25
FRONT_WASHER_OD_MM = 170
WASHER_ID_MM = 82
LIFT_KG = 2.3  # H-Lift 50202830035


def save(doc, path):
    doc.recompute()
    with TemporaryDirectory(prefix="rev-t24a-cad-") as directory:
        scratch = Path(directory) / path.name
        if not doc.saveAs(str(scratch)):
            if not scratch.is_file():
                raise OSError(f"Unable to save {path}")
        path.write_bytes(scratch.read_bytes())


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False) + "\n",
                    encoding="utf-8", newline="\n")


def cyl(radius_mm, length_mm, xyz, direction=X):
    return Part.makeCylinder(radius_mm, length_mm, App.Vector(*xyz), direction)


def thread_markers(shape, transition):
    bb = shape.BoundBox
    y = (bb.YMin+bb.YMax)/2
    z = (bb.ZMin+bb.ZMax)/2
    length_mm = 50-transition["travel_on_thread_blank_mm"]
    wires = []
    for x in (bb.XMin, bb.XMax-length_mm):
        helix = Part.makeHelix(4, length_mm, 36)
        helix.rotate(App.Vector(), App.Vector(0,1,0), 90)
        helix.translate(App.Vector(x,y,z))
        wires.append(helix)
    return Part.makeCompound(wires)


def revolved_column(shape, transition):
    """Revolve the M72 envelopes and the r8 runouts for the solid assembly."""
    bb = shape.BoundBox
    y = (bb.YMin+bb.YMax)/2
    z = (bb.ZMin+bb.ZMax)/2
    radius = transition["radius_mm"]
    bottom = transition["diameter_mm"]/2

    def point(x, r):
        return App.Vector(x, y+r, z)

    def arc(x, run_from, run_to):
        def on_arc(dx):
            return point(x+dx, bottom+radius-sqrt(radius**2-dx**2))
        return Part.Arc(on_arc(run_from), on_arc((run_from+run_to)/2), on_arc(run_to)).toShape()

    rear, front = bb.XMin+50, bb.XMax-50
    u = transition["travel_on_thread_blank_mm"]
    v = transition["travel_on_shoulder_mm"]
    edges = [Part.makeLine(point(bb.XMin, 0), point(bb.XMin, 36)),
             Part.makeLine(point(bb.XMin, 36), point(rear-u, 36)),
             arc(rear, -u, 0), arc(rear, 0, v),
             Part.makeLine(point(rear+v, 38), point(front-v, 38)),
             arc(front, -v, 0), arc(front, 0, u),
             Part.makeLine(point(front+u, 36), point(bb.XMax, 36)),
             Part.makeLine(point(bb.XMax, 36), point(bb.XMax, 0)),
             Part.makeLine(point(bb.XMax, 0), point(bb.XMin, 0))]
    return Part.Face(Part.Wire(edges)).revolve(point(bb.XMin, 0), X, 360)


def base_shape(data):
    boxes = list(data["boxes_mm"].values())
    steel = [Part.makeBox(lx, ly, lz, App.Vector(x, y, z)) for x, y, z, lx, ly, lz in boxes]
    shape = steel[0].multiFuse(steel[1:]).removeSplitter()
    for x, y, d in data["anchor_XY_OD_mm"].values():
        shape = shape.cut(cyl(d/2, 10, (x, y, 0), Z))
    return shape.removeSplitter()


def lift_envelope(x, y, z):
    """Catalog mounting flange and parked eye envelope, mass from datasheet."""
    # Separate actual mounting face from the parked eye clearance body.
    mount = cyl(33, 16, (x, y, z), Z)
    eye = cyl(42.5, 20, (x, y-10, z+54), App.Vector(0, 1, 0)).cut(
        cyl(22.5, 20, (x, y-10, z+54), App.Vector(0, 1, 0)))
    return Part.makeCompound([mount, eye])


def translate(shape, offset):
    shape.translate(offset)
    return shape


def add_frame_body(skeleton, roles, name, label, shape, row, material, density):
    obj = skeleton.addObject("Part::Feature", name)
    skeleton.Frame.addObject(obj)
    obj.Label = label
    obj.Shape = shape
    for kind, prop, value in (("App::PropertyFloat", "RevDensity_kg_m3", density),
                              ("App::PropertyString", "RevMassRow", row),
                              ("App::PropertyString", "RevMaterial", material)):
        obj.addProperty(kind, prop, "REV")
        setattr(obj, prop, value)
    roles[obj.Name] = dict(role=["machine"], material=material, density_kg_m3=density)


def anchor_exposed_shape(x, y):
    # M16 WAM II, 10 mm foot, SW24 nut and Ø30 washer. The anchor in the
    # concrete is represented in the purchasing list and foundation interface.
    stem = cyl(8, 140-98, (x,y,0), Z)
    radius = 24/sqrt(3)
    vertices = [App.Vector(x+radius*cos(i*pi/3), y+radius*sin(i*pi/3), 13) for i in range(6)]
    nut = Part.Face(Part.makePolygon(vertices+[vertices[0]])).extrude(App.Vector(0,0,13))
    washer = cyl(15, 3, (x,y,10), Z)
    return stem.fuse(washer).fuse(nut).removeSplitter()


def replace_frame(skeleton, roles, base, column):
    origin = skeleton.Frame.Placement.Base
    rear = skeleton.RearPlate.Shape.BoundBox
    front = skeleton.FrontPlate.Shape.BoundBox
    first = skeleton.Column1.Shape.BoundBox
    first_column = revolved_column(skeleton.Column1.Shape, column["transition"])
    for index in range(1, 5):
        stem = skeleton.getObject(f"Column{index}")
        bounds = stem.Shape.BoundBox
        stem.Shape = translate(first_column.copy(), App.Vector(0,bounds.YMin-first.YMin,bounds.ZMin-first.ZMin))
        stem.addProperty("App::PropertyString", "RevThread", "REV")
        stem.RevThread = "M72×4 pitch and runout; Ø66.3 r8 relief; major-diameter envelope"
        washer = skeleton.getObject(f"FrontWasher{index}")
        bb = washer.Shape.BoundBox
        x, y, z = bb.XMin, (bb.YMax+bb.YMin)/2, (bb.ZMax+bb.ZMin)/2
        seat = (x, y, z)
        ring = Part.makeCone(83, FRONT_WASHER_OD_MM/2, 2, App.Vector(*seat), X).fuse(
            cyl(FRONT_WASHER_OD_MM/2, FRONT_WASHER_T_MM-2, (x+2, y, z)))
        washer.Shape = ring.cut(cyl(WASHER_ID_MM/2, FRONT_WASHER_T_MM, seat)).removeSplitter()
        nut = skeleton.getObject(f"FrontNut{index}")
        nut.Shape = translate(nut.Shape.copy(), App.Vector(FRONT_WASHER_T_MM-12, 0, 0))
        cone = Part.makeCone(43, 41, 2, App.Vector(front.XMax, y, z), -X)
        skeleton.FrontPlate.Shape = skeleton.FrontPlate.Shape.cut(cone).removeSplitter()

    base_obj = skeleton.BaseFrame
    base_obj.Shape = translate(base_shape(base), -origin)
    base_obj.RevDensity_kg_m3 = STEEL_KG_M3
    base_obj.RevMaterial = "Ст3; листовая сварная рама"
    roles[base_obj.Name].update(material=base_obj.RevMaterial, density_kg_m3=STEEL_KG_M3)
    for i, (x,y,_) in enumerate(base["anchor_XY_OD_mm"].values(), 1):
        shape = translate(anchor_exposed_shape(x,y), -origin)
        add_frame_body(skeleton, roles, f"FloorAnchor{i}", f"GRAF WAM II M16 {i}",
                       shape, "frame.floor_anchors", "steel", STEEL_KG_M3)
    # The released allowance for deposited wire is retained in the mass balance.
    # Its envelope is clear of the replacement shell and other components.
    for name in ("RearPlate", "FrontPlate"):
        plate = skeleton.getObject(name)
        plate.RevMaterial = "Q355D, Rp0.2 ≥ 265 MPa / Rm ≥ 450 MPa, RFQ"
        roles[name]["material"] = plate.RevMaterial

    for name, bb in (("Rear", rear), ("Front", front)):
        target = skeleton.getObject(f"{name}Plate")
        x = (bb.XMin+bb.XMax)/2
        for i, y in enumerate((bb.YMin+110, bb.YMax-110), 1):
            z = bb.ZMax
            pilot = cyl(13.25, 40, (x, y, z), -Z)
            target.Shape = target.Shape.cut(pilot).removeSplitter()
            shape = lift_envelope(x, y, z)
            density = LIFT_KG/(shape.Volume*1e-9)
            add_frame_body(skeleton, roles, f"{name}Lift{i}", f"H-Lift LTS M30 {name} {i}",
                           shape, "frame.lifting_eyes", "equiv:H-Lift LTS M30", density)


def build():
    source = BASE / "skeleton_A20.FCStd"
    skeleton = App.openDocument(str(source))
    frame = App.newDocument("A20_Frame_Check")
    frame.Label = "A2-0 — эскиз рамы, T-2.4a круг 2"
    group = frame.addObject("App::Part", "Frame")
    group.Placement = skeleton.Frame.Placement
    roles = yaml.safe_load((BASE / "roles.yaml").read_text(encoding="utf-8"))
    base = json.loads((CALC / "fea/base_geometry.json").read_text(encoding="utf-8"))
    column = json.loads((CALC / "fea/column_r2.json").read_text(encoding="utf-8"))
    replace_frame(skeleton, roles, base, column)
    mass_rows = {}
    for item in skeleton.Frame.Group:
        if not item.Shape.Solids or not item.Shape.isValid() or item.Shape.Volume <= 0:
            raise ValueError(f"Invalid baseline frame body {item.Name}")
        part = frame.addObject("Part::Feature", item.Name)
        group.addObject(part)
        part.Label = item.Label
        part.Shape = item.Shape.copy()
        role = roles[item.Name]
        if role["role"] != ["machine"] or role["density_kg_m3"] != item.RevDensity_kg_m3:
            raise ValueError(f"Inconsistent role or density for {item.Name}")
        for name, kind, value in (("RevDensity_kg_m3", "App::PropertyFloat", item.RevDensity_kg_m3),
                                  ("RevMassRow", "App::PropertyString", item.RevMassRow),
                                  ("RevMaterial", "App::PropertyString", role["material"])):
            part.addProperty(kind, name, "REV")
            setattr(part, name, value)
        if hasattr(item, "RevThread"):
            part.addProperty("App::PropertyString", "RevThread", "REV")
            part.RevThread = item.RevThread
            helix = frame.addObject("Part::Feature", f"{item.Name}ThreadMarking")
            group.addObject(helix)
            helix.Label = f"{item.Name} M72×4"
            helix.Shape = thread_markers(item.Shape, column["transition"])
        bb = part.Shape.BoundBox
        mass_kg = part.Shape.Volume * 1e-9 * item.RevDensity_kg_m3
        mass_rows[item.Name] = dict(mass_row=item.RevMassRow, mass_kg=mass_kg, volume_mm3=part.Shape.Volume,
                                     bbox_local_mm=[bb.XMin, bb.YMin, bb.ZMin, bb.XMax, bb.YMax, bb.ZMax],
                                     equivalent=role["material"].startswith("equiv:"))
    reference_bodies = json.loads((BASE / "bodies.json").read_text(encoding="utf-8"))
    mass_skeleton_kg = fsum(item["mass_kg"] for item in reference_bodies)
    frame_mass_kg = fsum(row["mass_kg"] for row in mass_rows.values())
    grouped = {}
    for row in mass_rows.values():
        grouped.setdefault(row["mass_row"], []).append(row["mass_kg"])
    rows = {}
    for key, values in sorted(grouped.items()):
        cad_kg = fsum(values)
        reference_kg = fsum(body["mass_kg"] for body in reference_bodies if body.get("mass_row") == key)
        rows[key] = dict(reference_kg=reference_kg, cad_kg=cad_kg, delta_kg=cad_kg-reference_kg)
    reference_frame_kg = fsum(x["reference_kg"] for x in rows.values())
    write_json(CALC / "mass.json", dict(basis="round two diagnostic CAD", source_sha256=sha256(source.read_bytes()).hexdigest(),
               frame_mass_kg=frame_mass_kg, frame_budget_kg=1500, skeleton_frame_kg=reference_frame_kg,
               skeleton_mass_kg=mass_skeleton_kg, machine_mass_kg=mass_skeleton_kg-reference_frame_kg+frame_mass_kg,
               rows=rows, bodies=mass_rows))
    save(frame, HERE / "frame.FCStd")
    skeleton.Label = "A2-0 — скелет с эскизной рамой T-2.4a"
    save(skeleton, HERE / "skeleton_frame.FCStd")
    (HERE / "roles.yaml").write_text(yaml.safe_dump(roles, allow_unicode=True, sort_keys=False),
                                     encoding="utf-8", newline="\n")
    (HERE / "poses.yaml").write_bytes((BASE / "poses.yaml").read_bytes())
    App.closeDocument(frame.Name)
    App.closeDocument(skeleton.Name)


build()
