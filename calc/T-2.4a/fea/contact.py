"""C3D10 quarter front plate, steel washer and special nut, N/mm/MPa."""

import argparse
from collections import defaultdict
from hashlib import sha256
import json
from math import fsum, hypot, pi
import os
from pathlib import Path
import re
from subprocess import run
from tempfile import TemporaryDirectory

import numpy as np

import plates


THICKNESS_MM = 155
CENTER_MM = 230
BORE_R_MM = 41
BREAK_MM = 2
WASHER_R_MM = 85
WASHER_T_MM = 25
NUT_BEARING_R_MM = 54.5
NUT_T_MM = 50
MU = .15
STABILIZER_N_MM = 100.
PRELOAD_N = 572_000
PHI = .35
# Face numbering of C3D10 in CalculiX.
FACES = ((0, 1, 2), (0, 3, 1), (1, 3, 2), (2, 3, 0))


def mesh_options(h_mm, bulk_mm):
    return f"""
General.NumThreads=1;
Mesh.MaxNumThreads3D=1;
Mesh.RandomSeed=1;
Mesh.Algorithm3D=1;
Mesh.MeshSizeMin={h_mm};
Mesh.MeshSizeMax={bulk_mm};
Mesh.ElementOrder=2;
Mesh.SecondOrderLinear=1;
Mesh.MshFileVersion=2.2;
"""


def plate_geometry(h_mm, cut_mm, bulk_mm):
    # Plate cut applies only to the non-adopted corner study.
    trim = ""
    if cut_mm:
        trim = f"""
Point(100) = {{340-{cut_mm},320, -1}};
Point(101) = {{340,320, -1}};
Point(102) = {{340,320-{cut_mm}, -1}};
Line(100) = {{100,101}}; Line(101) = {{101,102}}; Line(102) = {{102,100}};
Curve Loop(100) = {{100,101,102}}; Plane Surface(100) = {{100}};
trim() = Extrude{{0,0,157}}{{Surface{{100}};}};
p() = BooleanDifference{{Volume{{p()}}; Delete;}}{{Volume{{trim(1)}}; Delete;}};
"""
    load_field = f"""
Field[2] = Box; Field[2].VIn = 12; Field[2].VOut = {bulk_mm};
Field[2].Thickness = 12;
Field[2].XMin = -1; Field[2].XMax = 134;
Field[2].YMin = -1; Field[2].YMax = 134;
Field[2].ZMin = 140; Field[2].ZMax = 156;
Field[3] = Box; Field[3].VIn = {h_mm}; Field[3].VOut = {bulk_mm};
Field[3].Thickness = 12;
Field[3].XMin = 161; Field[3].XMax = 299;
Field[3].YMin = 161; Field[3].YMax = 299;
Field[3].ZMin = 140; Field[3].ZMax = 156;
Field[4] = Min; Field[4].FieldsList = {{1,2,3}};
Background Field = 4;
""" if bulk_mm > 22 else "Background Field = 1;"
    return f"""SetFactory("OpenCASCADE");
Box(1) = {{0,0,0,340,320,155}};
Box(2) = {{-79,-32.5,-1,158,65,157}};
Cylinder(3) = {{230,230,-1,0,0,157,41}};
Cone(4) = {{230,230,0,0,0,2,43,41}};
p() = BooleanDifference{{Volume{{1}}; Delete;}}{{Volume{{2,3,4}}; Delete;}};
{trim}
Cylinder(10) = {{0,0,0,0,0,155,90}};
Cylinder(11) = {{0,0,0,0,0,155,132.5}};
Cylinder(12) = {{230,230,0,0,0,155,66}};
Cylinder(13) = {{230,230,0,0,0,155,83}};
Cylinder(14) = {{230,230,0,0,0,155,87}};
patches() = BooleanIntersection{{Volume{{10:14}}; Delete;}}{{Volume{{p()}};}};
parts() = BooleanFragments{{Volume{{p()}}; Delete;}}{{Volume{{patches()}}; Delete;}};
Field[1] = Box; Field[1].VIn = {h_mm}; Field[1].VOut = {bulk_mm};
Field[1].Thickness = 20;
Field[1].XMin = 140; Field[1].XMax = 320;
Field[1].YMin = 140; Field[1].YMax = 320;
Field[1].ZMin = -1; Field[1].ZMax = 22;
{load_field}
""" + mesh_options(h_mm, bulk_mm)


def hardware_geometry(name, h_mm):
    if name == "washer":
        solid = """
Cylinder(1) = {230,230,-25,0,0,23,85};
Cone(2) = {230,230,-2,0,0,2,85,83};
w() = BooleanUnion{Volume{1}; Delete;}{Volume{2}; Delete;};
Cylinder(3) = {230,230,-26,0,0,27,41};
parts() = BooleanDifference{Volume{w()}; Delete;}{Volume{3}; Delete;};
"""
    else:
        solid = """
Cylinder(1) = {230,230,-75,0,0,50,54.5};
Cylinder(2) = {230,230,-76,0,0,52,36};
parts() = BooleanDifference{Volume{1}; Delete;}{Volume{2}; Delete;};
"""
    return 'SetFactory("OpenCASCADE");\n' + solid + mesh_options(h_mm, h_mm)


def mesh(directory, name, geometry, node_offset, element_offset):
    path = directory / name
    if geometry is not None:
        path.with_suffix(".geo").write_text(geometry, encoding="ascii")
        command = [str(plates.plate.front.TOOLS / "gmsh.exe"), "-3", f"{name}.geo",
                   "-format", "msh2", "-o", f"{name}.msh", "-nt", "1", "-v", "2"]
        result = run(command, cwd=directory, capture_output=True, text=True)
        if result.returncode or "Error" in result.stderr:
            raise RuntimeError(result.stdout + result.stderr)
    xyz, triangles, tets = plates.plate.read_mesh(path.with_suffix(".msh"))
    signature = sha256(path.with_suffix(".msh").read_bytes()).hexdigest()
    return ({n+node_offset: point for n, point in xyz.items()},
            [[n+node_offset for n in tri] for tri in triangles],
            {e+element_offset: [n+node_offset for n in conn] for e, conn in tets.items()}, signature)


def patch(nodes, triangles, z_mm, origin_mm, ring_mm):
    result = defaultdict(float)
    for tri in triangles:
        points = np.array([nodes[n] for n in tri])
        if not np.all(abs(points[:, 2]-z_mm) < 1e-8):
            continue
        x_mm, y_mm = points[:3, :2].mean(axis=0) - origin_mm
        if ring_mm[0] <= hypot(x_mm, y_mm) <= ring_mm[1]:
            for n, weight_mm2 in zip(tri, plates.plate.area_weights(points), strict=True):
                result[n] += weight_mm2
    return result


def face_surface(rows, name, nodes, tets, z_mm, origin_mm, ring_mm):
    sides = defaultdict(list)
    for number, conn in tets.items():
        if sum(abs(nodes[n][2]-z_mm) < 1e-8 for n in conn[:4]) != 3:
            continue
        for side, face in enumerate(FACES, 1):
            points = np.array([nodes[conn[index]] for index in face])
            if not np.all(abs(points[:, 2]-z_mm) < 1e-8):
                continue
            x_mm, y_mm = points[:, :2].mean(axis=0)-origin_mm
            if ring_mm[0] <= hypot(x_mm, y_mm) <= ring_mm[1]:
                sides[side].append(number)
    if not sides:
        raise ValueError(f"Empty surface: {name}")
    for side, elements in sorted(sides.items()):
        rows.append(f"*ELSET,ELSET={name}{side}")
        rows.extend(",".join(map(str, elements[i:i+12])) for i in range(0, len(elements), 12))
    rows.append(f"*SURFACE,TYPE=ELEMENT,NAME={name}")
    rows.extend(f"{name}{side},S{side}" for side in sorted(sides))


def constrain_planar(rows, nodes, z_mm):
    """Three scalar restraints remove in-plane rigid motion, allowing expansion."""
    face = {n: point for n, point in nodes.items() if abs(point[2]-z_mm) < 1e-8}
    east = min(face, key=lambda n: ((face[n][1]-230)**2, -face[n][0]))
    west = min(face, key=lambda n: ((face[n][1]-230)**2, face[n][0]))
    north = min(face, key=lambda n: ((face[n][0]-230)**2, -face[n][1]))
    if len({east, west, north}) != 3:
        raise ValueError("Planar support nodes are coincident")
    rows.extend((f"{east},2,2", f"{west},2,2", f"{north},1,1"))


def stabilization_nodes(nodes, z_mm, origin_mm):
    face = {n: p for n, p in nodes.items() if abs(p[2]-z_mm) < 1e-8}
    return [max(face, key=lambda n: (face[n][:2]-origin_mm) @ np.array((np.cos(a), np.sin(a))))
            for a in (0, 2*pi/3, 4*pi/3)]


def write_deck(directory, bodies, penalty_MPa_mm, method, linear_solver, recover):
    rows = ["*NODE"]
    nodes, tets = {}, {}
    for xyz, _, elements, _ in bodies.values():
        nodes.update(xyz)
        tets.update(elements)
    rows.extend(f"{n},{x:.12g},{y:.12g},{z:.12g}" for n, (x, y, z) in nodes.items())
    sym = []
    pn, pt, pe, _ = bodies["plate"]
    origin_mm = np.full(2, 230.)
    wn, _, we, _ = bodies["washer"]
    nn, _, ne, _ = bodies["nut"]
    # Stabilize floating translation and tilt at the start of contact. The
    # springs are verified to carry less than 0.1% of the applied reaction.
    stabilizers = stabilization_nodes(pn, 0, origin_mm) + stabilization_nodes(wn, -25, origin_mm)
    ground = {n: max(nodes)+i for i, n in enumerate(stabilizers, 1)}
    for n, g in ground.items():
        rows.append(f"{g},{nodes[n][0]:.10g},{nodes[n][1]:.10g},{nodes[n][2]+1:.10g}")
    for axis, name in ((0, "X0"), (1, "Y0")):
        ns = [n for n, xyz_mm in pn.items() if abs(xyz_mm[axis]) < 1e-8]
        rows.append(f"*NSET,NSET={name}")
        rows.extend(",".join(map(str, ns[k:k+12])) for k in range(0, len(ns), 12))
        sym.append(f"{name},{axis+1},{axis+1}")
    rows.append("*ELEMENT,TYPE=C3D10,ELSET=STEEL")
    rows.extend(",".join(map(str, (n, *conn))) for n, conn in tets.items())
    rows.extend(("*MATERIAL,NAME=STEEL", "*ELASTIC", "210000,.3", "*SOLID SECTION,ELSET=STEEL,MATERIAL=STEEL"))
    rows.append("*ELEMENT,TYPE=SPRINGA,ELSET=STABILIZERS")
    rows.extend(f"{i},{n},{g}" for i, (n, g) in enumerate(ground.items(), max(tets)+1))
    rows.extend(("*SPRING,ELSET=STABILIZERS", "", f"{STABILIZER_N_MM:.2f}"))
    support = [n for n, xyz_mm in nn.items() if abs(xyz_mm[2]+75) < 1e-8]
    rows.append("*NSET,NSET=NUTSUP")
    rows.extend(",".join(map(str, support[k:k+12])) for k in range(0, len(support), 12))
    for name, xyz, el, z_mm, ring in (
        ("PTOP", pn, pe, 0, (41, 87)), ("WBOT", wn, we, 0, (41, 83)),
        ("WTOP", wn, we, -25, (41, 85)), ("NBOT", nn, ne, -25, (36, 54.5)),
    ):
        face_surface(rows, name, xyz, el, z_mm, origin_mm, ring)
    pair = f"*CONTACT PAIR,INTERACTION=STEELONSTEEL,TYPE={method}"
    if method == "NODE TO SURFACE":
        pair += ",SMALL SLIDING"
    rows.extend(("*SURFACE INTERACTION,NAME=STEELONSTEEL", "*SURFACE BEHAVIOR,PRESSURE-OVERCLOSURE=LINEAR",
                 f"{penalty_MPa_mm:.8g},.01", "*FRICTION", f"{MU},{penalty_MPa_mm/10:.10g}",
                 pair, "WBOT,PTOP", pair, "NBOT,WTOP",
                 "*BOUNDARY", *sym, "NUTSUP,3,3"))
    rows.extend(f"{g},1,3" for g in ground.values())
    constrain_planar(rows, wn, -25)
    constrain_planar(rows, nn, -75)
    sleeve = patch(pn, pt, THICKNESS_MM, origin_mm, (41, 66))
    load = patch(pn, pt, THICKNESS_MM, np.zeros(2), (90, 132.5))
    for weights, target_mm2 in ((sleeve, pi*(66**2-41**2)), (load, pi*(132.5**2-90**2)/4)):
        if not np.isclose(fsum(weights.values()), target_mm2, rtol=.005):
            raise ValueError(f"Unresolved load patch: {fsum(weights.values()):.3f} versus {target_mm2:.3f} mm²")
    for force_N in (0., plates.WORK_FORCE_N, plates.PROOF_FORCE_N):
        axial_loads_N = plates.case_loads(sleeve, load, PRELOAD_N, PHI, force_N)
        rows.extend(("*STEP,INC=50", f"*STATIC,SOLVER={linear_solver}", "1,1,1e-3,1", "*CLOAD,OP=NEW"))
        rows.extend(f"{n},3,{force:.12g}" for n, force in sorted(axial_loads_N.items()))
        rows.extend(("*NODE FILE,FREQUENCY=999", "U", "*EL FILE,FREQUENCY=999", "S",
                     "*NODE PRINT,NSET=NUTSUP,TOTALS=ONLY,FREQUENCY=999", "RF", "*END STEP"))
    if not recover:
        (directory / "contact.inp").write_text("\n".join(rows)+"\n", encoding="ascii")
    plate_seat = patch(pn, pt, 0, origin_mm, (43,83))
    return nodes, load, support, plate_seat, stabilizers


def read_states(path, nodes, expected_states=3):
    states = []
    blocks, active = {}, None
    with path.open(encoding="ascii") as stream:
        for line in stream:
            if line.startswith(" -4"):
                name = line[4:13].strip()
                if name == "DISP" and "STRESS" in blocks:
                    states.append(blocks)
                    blocks = {}
                if name in ("DISP", "STRESS"):
                    active = blocks.setdefault(name, {})
            elif active is not None and line.startswith(" -1"):
                node = int(line[3:13])
                if node in nodes:
                    active[node] = [float(line[j:j+12]) for j in range(13, len(line.rstrip()), 12)]
            elif line.startswith(" -3"):
                active = None
    states.append(blocks)
    if len(states) != expected_states or any(block.keys() != nodes.keys() for state in states for block in state.values()):
        raise ValueError(f"Incomplete FRD states: {[(key, len(v)) for s in states for key, v in s.items()]}")
    return states


def solve(directory, h_mm, cut_mm, penalty_MPa_mm, method, bulk_mm, linear_solver, recover):
    bodies = {}
    node_offset = element_offset = 0
    for name in ("plate", "washer", "nut"):
        geometry = plate_geometry(h_mm, cut_mm, bulk_mm) if name == "plate" else hardware_geometry(name, h_mm)
        part = mesh(directory, name, None if recover else geometry, node_offset, element_offset)
        bodies[name] = part
        node_offset, element_offset = max(part[0]), max(part[2])
    print(f"front {h_mm} mm: {sum(len(b[2]) for b in bodies.values())} C3D10", flush=True)
    nodes, load, support, plate_seat, stabilizers = write_deck(directory, bodies, penalty_MPa_mm, method, linear_solver, recover)
    returncode = 0
    if not recover:
        with (directory/"ccx.log").open("w", encoding="utf-8") as log:
            execution = run([str(plates.plate.front.TOOLS / "ccx.exe"), "-i", "contact"], cwd=directory,
                            stdout=log, stderr=log, env=dict(os.environ, OMP_NUM_THREADS="1"), timeout=3600)
        returncode = execution.returncode
    output = (directory/"ccx.log").read_text(encoding="utf-8", errors="replace")
    if returncode or "Job finished" not in output or "*ERROR" in output:
        raise RuntimeError(output[-5500:])
    states = read_states(directory / "contact.frd", nodes)
    reaction_N = [float(v.split()[-1]) for v in re.findall(
        r"total force[^\n]*\n\s*([^\n]+)", (directory / "contact.dat").read_text(encoding="ascii"))]
    expected_N = [PRELOAD_N+PHI*f/4 for f in (0, plates.WORK_FORCE_N, plates.PROOF_FORCE_N)]
    stabilizer_N = [STABILIZER_N_MM*fsum(abs(s["DISP"][n][2]) for n in stabilizers) for s in states]
    if any(r > .001*f for r, f in zip(stabilizer_N, expected_N, strict=True)):
        raise ValueError(f"Excessive stabilizer reactions {stabilizer_N}")
    if len(reaction_N) != 3 or not np.allclose(reaction_N, expected_N, rtol=.002):
        raise ValueError(f"Reactions {reaction_N} versus {expected_N}")
    pn, _, pe, _ = bodies["plate"]
    origin_mm = np.full(2, CENTER_MM)
    stresses = [{n: state["STRESS"][n] for n in pn} for state in states]
    field = plates.round2.StressField(pn, pe, stresses[0], stresses[2])
    gauss, weights = np.polynomial.legendre.leggauss(64)
    xi = (gauss+1)/2
    lines = {}
    candidates = plates.critical_lines("front")
    candidates.pop("column_bore")  # Ø82 at depth, Ø86 at the surface.
    for radius_mm in (43.15, 50, 64, 75, 80, 83, 85):
        for angle_rad in (0, pi/4, pi/2):
            candidates[f"seat_r{radius_mm:g}_{angle_rad:.2f}"] = (
                230-radius_mm*np.cos(angle_rad), 230-radius_mm*np.sin(angle_rad))
    for name, xy in candidates.items():
        values = field.sample(xy, xi*THICKNESS_MM)
        membrane, bending = plates.round2.linearize(values, xi, weights/2)
        lines[name] = float(plates.round2.mises(np.stack((membrane-bending, membrane+bending))[:, 1]).max())
    ids = [n for n, (x_mm, y_mm, z_mm) in pn.items()
           if z_mm <= 22 and 40.9 <= hypot(x_mm-230, y_mm-230) <= 90]
    local = [plates.plate.tensor(stress, ids) for stress in stresses[:2]]
    amp_MPa = plates.round2.mises((local[1]-local[0])/2)
    mean_MPa = np.maximum(0, np.linalg.eigvalsh((local[1]+local[0])/2)[:, -1])
    size_factor = plates.technological_size_factor(THICKNESS_MM)
    fkm = {}
    for Rm_MPa in (450, 430):
        usage = amp_MPa + (.00035*Rm_MPa-.1)*mean_MPa
        index = int(np.argmax(usage))
        node = ids[index]
        margin = plates.fatigue_margin(np.stack(local, axis=1), Rm_MPa, size_factor)
        radial_mm = pn[node][:2]-origin_mm
        radius_mm = np.linalg.norm(radial_mm)
        section_xy_mm = origin_mm+radial_mm*max(1.,43.1/radius_mm)
        work_field = plates.round2.StressField(pn, pe, stresses[0], stresses[1])
        values = work_field.sample(section_xy_mm, xi*THICKNESS_MM)
        pm, pb = plates.round2.linearize(values, xi, weights/2)
        nominal_amp_MPa = float(plates.round2.mises(((pm-pb)[1]-(pm-pb)[0])/2))
        fkm[str(Rm_MPa)] = dict(margin=margin, node=node, coordinates_mm=pn[node].tolist(),
                                amp_MPa=float(amp_MPa[index]), mean_MPa=float(mean_MPa[index]),
                                allowed_usage_MPa=float(margin*usage[index]),
                                local_to_linearized_amp_ratio=float(amp_MPa[index])/nominal_amp_MPa)
    a, _, p = [s["DISP"] for s in states]
    displacement = {n: p[n][2]-a[n][2] for n in (*pn, *support)}
    nut_datum_mm = fsum(displacement[n] for n in support)/len(support)
    plate_datum_mm = fsum(displacement[n]*a for n, a in plate_seat.items())/fsum(plate_seat.values())
    loaded_face = [n for n,xyz_mm in pn.items() if abs(xyz_mm[2]-THICKNESS_MM) < 1e-8]
    farthest = max(loaded_face, key=lambda n: abs(displacement[n]-plate_datum_mm))
    return dict(side="front", mesh_mm=h_mm, corner_cut_mm=cut_mm, thickness_mm=THICKNESS_MM,
                contact_method=method, friction=MU, contact_penalty_MPa_mm=penalty_MPa_mm,
                bulk_mesh_mm=bulk_mm, linear_solver=linear_solver,
                washer_dimensions_mm=[2*BORE_R_MM, 2*WASHER_R_MM, WASHER_T_MM],
                notch_geometry_mm=BREAK_MM, preload_N=PRELOAD_N, reaction_N=reaction_N,
                stabilizer_N=stabilizer_N,
                mesh_sha256={k: v[3] for k, v in bodies.items()},
                elements={k: len(v[2]) for k, v in bodies.items()},
                patch_deflection_mm=max(abs(displacement[n]-plate_datum_mm) for n in load),
                contact_face_deflection_mm=abs(displacement[farthest]-plate_datum_mm),
                contact_face_deflection_xy_mm=pn[farthest][:2].tolist(),
                patch_deflection_relative_to_nut_mm=max(abs(displacement[n]-nut_datum_mm) for n in load),
                static_factor=265/max(lines.values()), linearized_MPa=lines, fatigue=fkm)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mesh", type=int, nargs="+", default=[8, 6, 5])
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--cut", type=int, choices=[0, 80], default=0)
    parser.add_argument("--penalty", type=float, default=100_000.)
    parser.add_argument("--method", choices=["SURFACE TO SURFACE", "MORTAR", "NODE TO SURFACE"], default="MORTAR")
    parser.add_argument("--bulk", type=float, default=22.)
    parser.add_argument("--solver", choices=["SPOOLES", "ITERATIVE CHOLESKY"], default="SPOOLES")
    parser.add_argument("--scratch", type=Path)
    parser.add_argument("--recover", action="store_true", help="postprocess a completed run in --scratch")
    args = parser.parse_args()
    if args.recover and args.scratch is None:
        parser.error("--recover requires --scratch")
    rows = []

    def series(parent):
        for h_mm in args.mesh:
            directory = parent / str(h_mm)
            directory.mkdir(parents=True, exist_ok=True)
            row = solve(directory, h_mm, args.cut, args.penalty, args.method, args.bulk, args.solver, args.recover)
            rows.append(row)
            args.out.write_text(json.dumps(rows, indent=2, allow_nan=False)+"\n", encoding="utf-8")
            print(f"{h_mm} mm: {row['patch_deflection_mm']:.5f} mm, FKM {row['fatigue']['450']['margin']:.3f}", flush=True)

    if args.scratch:
        series(args.scratch.resolve())
    else:
        with TemporaryDirectory(prefix="rev-t24a-contact-") as directory:
            series(Path(directory))


if __name__ == "__main__":
    main()
