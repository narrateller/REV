"""Welded base solid FE screen. Four floor patches, N/mm/MPa and tonnes."""

import argparse
from collections import defaultdict
import json
from math import fsum, pi
import os
from pathlib import Path
import re
from subprocess import run
from tempfile import TemporaryDirectory

import numpy as np

from contact import mesh, mesh_options, read_states
from joints import G_M_S2, HERE, ROOT
from plates import PROOF_FORCE_N, WORK_FORCE_N, plate, round2


STEEL_KG_MM3 = 7850e-9
WEB_MM = 12  # calc/T-1.9/engineering.py, longitudinal cheek stock
SEAT_MM = 24  # same source, 640 × 180 seat stock
SEAT_LENGTH_MM = 180
CHEEK_H_MM = 105  # continuous base envelope in design/layout.a20.yaml
FOOT_T_MM = 10  # height of the shoe envelope in design/layout.a20.yaml
FOOT_W_MM = 60  # allows M16 clearance and socket access beside the web
CUT_LENGTH_MM = 80  # mass-reserve geometry: four 80 × 80 triangles per plate
MOTOR_RPM = 1480


def geometry(closed=True):
    bodies = json.loads((ROOT / "cad/T-2.10/bodies.json").read_text(encoding="utf-8"))
    trace = {row["name"]: row for row in bodies}
    bx, _, _, ex, _, _ = trace["BaseFrame"]["bbox_mm"]
    _, sy, seat_z, _, ey, _ = trace["RearPlate"]["bbox_mm"]
    if seat_z != trace["FrontPlate"]["bbox_mm"][2]:
        raise ValueError("The plates have different support planes")
    # 640 mm retained T-2.10 bearing width, centred beneath the 680 mm plate.
    y0, y1 = sy+20, ey-20
    cheek_centres = (y0+WEB_MM/2, y1-WEB_MM/2)
    planes = {key: (trace[key]["bbox_mm"][0]+trace[key]["bbox_mm"][3])/2
              for key in ("RearPlate", "FrontPlate")}
    solids = {}
    anchors = {}

    def add(name, x_mm, y_mm, z_mm, lx_mm, ly_mm, lz_mm):
        solids[name] = [x_mm, y_mm, z_mm, lx_mm, ly_mm, lz_mm]

    for i, y_mm in enumerate(cheek_centres, 1):
        add(f"cheek_{i}", bx, y_mm-WEB_MM/2, FOOT_T_MM, ex-bx, WEB_MM, CHEEK_H_MM)
    top_z = seat_z-SEAT_MM
    for name, x_mm in planes.items():
        plate_bounds = trace[name]["bbox_mm"]
        seat_length_mm = min(SEAT_LENGTH_MM, plate_bounds[3]-plate_bounds[0])
        left_mm = x_mm-seat_length_mm/2
        add(f"seat_{name}", left_mm, y0, top_z, seat_length_mm, y1-y0, SEAT_MM)
        # Two transverse web plates and the closed bottom of the seat box.
        for side, x_web_mm in (("near", left_mm), ("far", left_mm+seat_length_mm-WEB_MM)):
            add(f"web_{name}_{side}", x_web_mm, y0, FOOT_T_MM, WEB_MM, y1-y0, top_z-FOOT_T_MM)
        add(f"closure_{name}", left_mm, y0, FOOT_T_MM, seat_length_mm, y1-y0, WEB_MM)
        if closed:
            for side, y_end_mm in (("left", y0), ("right", y1-WEB_MM)):
                add(f"cap_{name}_{side}", left_mm+WEB_MM, y_end_mm, FOOT_T_MM+WEB_MM,
                    seat_length_mm-2*WEB_MM, WEB_MM, top_z-FOOT_T_MM-WEB_MM)
        for i, y_mm in enumerate(cheek_centres, 1):
            side = -1 if i == 1 else 1
            foot = f"foot_{name}_{i}"
            add(foot, left_mm, y_mm+side*WEB_MM-FOOT_W_MM/2, 0, seat_length_mm, FOOT_W_MM, FOOT_T_MM)
            anchors[foot] = [x_mm, y_mm+side*2*WEB_MM, 18]

    split_mm = fsum(planes.values())/len(planes)
    loaded = {"RearPlate": 0., "FrontPlate": 0.}
    for name, row in trace.items():
        if row.get("role") != ["machine"] or name in ("BaseFrame", "BaseWelds"):
            continue
        # Independent station and automation assemblies maintain their T-2.10 mounts.
        if row.get("mass_row", "").startswith(("station.", "periphery.")):
            continue
        bb = row["bbox_mm"]
        loaded["RearPlate" if (bb[0]+bb[3])/2 < split_mm else "FrontPlate"] += row["mass_kg"]

    equipment = {}
    for name in ("MainMotor", "MainPump"):
        lo_x, lo_y, lo_z, hi_x, hi_y, _ = trace[name]["bbox_mm"]
        equipment[name] = dict(mass_kg=trace[name]["mass_kg"],
                               station_mount_mm=[(lo_x+hi_x)/2, (lo_y+hi_y)/2, lo_z])

    # One opening in the free bay of each cheek. A through-height opening is
    # physically inadmissible and cannot be passed to the pocket FE option.
    rear = solids["seat_RearPlate"]
    front = solids["seat_FrontPlate"]
    pocket_x_mm = rear[0]+rear[3]+WEB_MM
    clear_mm = front[0]-WEB_MM-pocket_x_mm
    target_kg = 12.246
    pocket_h_mm = target_kg / (2*clear_mm*WEB_MM*STEEL_KG_MM3)
    pockets = [[pocket_x_mm, y_mm-WEB_MM/2-1,
                FOOT_T_MM+(CHEEK_H_MM-pocket_h_mm)/2, clear_mm, WEB_MM+2, pocket_h_mm]
               for y_mm in cheek_centres]
    return dict(boxes_mm=solids, anchor_XY_OD_mm=anchors, plate_centers_X_mm=planes, saddle_mass_lumps_kg=loaded,
                station_lumps=equipment, pocket_test_boxes_mm=pockets,
                bearing_width_mm=y1-y0, bearing_width_after_plate_corner_cuts_mm=y1-y0-2*(CUT_LENGTH_MM-20),
                pocket_height_required_mm=pocket_h_mm, cheek_height_mm=CHEEK_H_MM,
                pocket_max_theoretical_kg=2*clear_mm*WEB_MM*CHEEK_H_MM*STEEL_KG_MM3,
                welded_end_caps=closed)


def weld_sections(model):
    boxes = model["boxes_mm"]
    rear, front = boxes["seat_RearPlate"], boxes["seat_FrontPlate"]
    for cheek in ("cheek_1", "cheek_2"):
        _, y, z, _, width, height = boxes[cheek]
        yield (rear[0]+rear[3], y+width/2, z+height), 1
        yield (front[0], y+width/2, z+height), -1


def geo(model, h_mm, pocket, weld_mesh_mm):
    solids = model["boxes_mm"]
    if pocket and model["pocket_height_required_mm"] >= model["cheek_height_mm"]:
        raise ValueError("The requested cheek pocket would sever the load path")
    rows = ['SetFactory("OpenCASCADE");']
    for i, box in enumerate(solids.values(), 1):
        rows.append(f"Box({i}) = {{{','.join(map(str, box))}}};")
    rows.append(f"joined() = BooleanUnion{{Volume{{1}}; Delete;}}{{Volume{{2:{len(solids)}}}; Delete;}};")
    for i, (x, y, d) in enumerate(model["anchor_XY_OD_mm"].values(), 51):
        rows.append(f"Cylinder({i}) = {{{x},{y},-1,0,0,{FOOT_T_MM+2},{d/2}}};")
    rows.append("joined() = BooleanDifference{Volume{joined()}; Delete;}{Volume{51:54}; Delete;};")
    if pocket:
        for i, box in enumerate(model["pocket_test_boxes_mm"], 101):
            rows.append(f"Box({i}) = {{{','.join(map(str, box))}}};")
        rows.append("opened() = BooleanDifference{Volume{joined()}; Delete;}{Volume{101:102}; Delete;};")
    if weld_mesh_mm:
        for i, ((x,y,z), _) in enumerate(weld_sections(model), 1):
            rows.extend((f"Field[{i}] = Box; Field[{i}].VIn = {weld_mesh_mm}; Field[{i}].VOut = {h_mm};",
                         f"Field[{i}].XMin = {x-20}; Field[{i}].XMax = {x+20};",
                         f"Field[{i}].YMin = {y-10}; Field[{i}].YMax = {y+10};",
                         f"Field[{i}].ZMin = {z-16}; Field[{i}].ZMax = {z+8};"))
        rows.append("Field[5] = Min; Field[5].FieldsList = {1,2,3,4}; Background Field = 5;")
    return "\n".join(rows)+mesh_options(weld_mesh_mm or h_mm, h_mm)


def write_deck(directory, h_mm, model, pocket, ballast, locked_seats, weld_mesh_mm):
    nodes, triangles, tets, signature = mesh(directory, "base", geo(model, h_mm, pocket, weld_mesh_mm), 0, 0)
    foot_groups = {}
    for name, (x, y, z, lx, ly, lz) in model["boxes_mm"].items():
        if not name.startswith("foot_"):
            continue
        foot_groups[name] = [n for n, (px, py, pz) in nodes.items() if abs(pz-z) < 1e-8
                             and x-1e-8 <= px <= x+lx+1e-8 and y-1e-8 <= py <= y+ly+1e-8]
    if len(foot_groups) != 4 or any(not values for values in foot_groups.values()):
        raise ValueError(f"Unresolved support patches: {list(foot_groups)}")
    loads = {}
    saddles = {}
    for name, mass_kg in model["saddle_mass_lumps_kg"].items():
        x, y, z, lx, ly, lz = model["boxes_mm"][f"seat_{name}"]
        weights = {}
        for tri in triangles:
            p = np.array([nodes[n] for n in tri])
            if not (np.all(abs(p[:, 2]-z-lz) < 1e-8) and x <= p[:, 0].mean() <= x+lx):
                continue
            area_mm2 = fsum(plate.area_weights(p))
            for n, fraction in zip(tri, (1/12, 1/12, 1/12, 1/4, 1/4, 1/4), strict=True):
                weights[n] = weights.get(n, 0)+area_mm2*fraction
        surface_mm2 = fsum(weights.values())
        if not np.isclose(surface_mm2, lx*ly, rtol=.002):
            raise ValueError(f"Saddle surface {name}: {surface_mm2:.2f} versus {lx*ly:.2f} mm²")
        loads.update({n: mass_kg*a/surface_mm2 for n, a in weights.items()})
        saddles[name] = list(weights)

    projection = {}
    station_nodes = {}
    if ballast:
        # T-2.10 puts the station on separate feet. Transfer its full moving
        # mass to the nearest rear saddle as a translational coupling sensitivity.
        for i, (name, row) in enumerate(model["station_lumps"].items(), max(nodes)+1):
            coordinate = np.array(row["station_mount_mm"])
            saddle = min(saddles["RearPlate"], key=lambda n: (np.linalg.norm(nodes[n]-coordinate), n))
            station_nodes[i] = coordinate
            loads[i] = row["mass_kg"]
            projection[name] = dict(node=i, saddle=saddle, station_mount_mm=coordinate.tolist(),
                                    saddle_node_mm=nodes[saddle].tolist())

    rows = ["*NODE"]
    rows.extend(f"{n},{x:.12g},{y:.12g},{z:.12g}" for n, (x, y, z) in (nodes | station_nodes).items())
    rows.append("*ELEMENT,TYPE=C3D10,ELSET=WELDED")
    rows.extend(",".join(map(str, (n, *conn))) for n, conn in tets.items())
    # CCX truncates long numeric fields. Keep the exponent inside the field.
    rows.extend(("*MATERIAL,NAME=STEEL", "*ELASTIC", "210000,.3", "*DENSITY", f"{STEEL_KG_MM3/1000:.8E}",
                 "*SOLID SECTION,ELSET=WELDED,MATERIAL=STEEL"))
    for i, (n, m_kg) in enumerate(loads.items(), max(tets)+1):
        rows.extend((f"*ELEMENT,TYPE=MASS,ELSET=M{i}", f"{i},{n}", f"*MASS,ELSET=M{i}", f"{m_kg/1000:.12g}"))
    for row in projection.values():
        for dof in (1, 2, 3):
            rows.extend(("*EQUATION", "2", f"{row['node']},{dof},1.,{row['saddle']},{dof},-1."))
    for name, members in foot_groups.items():
        rows.append(f"*NSET,NSET={name}")
        rows.extend(",".join(map(str, members[i:i+12])) for i in range(0, len(members), 12))
    for name, members in saddles.items():
        rows.append(f"*NSET,NSET={name}")
        rows.extend(",".join(map(str, members[i:i+12])) for i in range(0, len(members), 12))
    rows.append("*BOUNDARY")
    rows.extend(f"{name},1,3" for name in foot_groups)
    # Use the consistent body force of the straight-sided quadratic tets.
    steel_nodal_kg = defaultdict(float)
    for conn in tets.values():
        e_kg = abs(np.linalg.det(np.array([nodes[n] for n in conn[1:4]])-nodes[conn[0]]))/6*STEEL_KG_MM3
        for i, n in enumerate(conn):
            steel_nodal_kg[n] += e_kg*(-.05 if i < 4 else .2)
    rows.extend(("*STEP", "*FREQUENCY", "6", "*END STEP"))
    opening_mm = 0.
    static_nodal_kg = dict(steel_nodal_kg)
    for n, m_kg in loads.items():
        static_nodal_kg[n] = static_nodal_kg.get(n, 0)+m_kg
    sleeve_mm2 = pi*(132**2-82**2)/4
    cases = (0., PROOF_FORCE_N) if locked_seats else (0.,)
    for drive_N in cases:
        rows.extend(("*STEP", "*STATIC"))
        if drive_N:
            opening_mm = (1-.18)*drive_N/4*561/(210000*sleeve_mm2)
            rows.extend(("*BOUNDARY", f"RearPlate,1,1,{-opening_mm/2:.10g}",
                         f"FrontPlate,1,1,{opening_mm/2:.10g}"))
        rows.append("*CLOAD,OP=NEW")
        rows.extend(f"{n},3,{-G_M_S2*m_kg:.12g}" for n, m_kg in static_nodal_kg.items())
        rows.extend(("*NODE FILE", "U", "*EL FILE", "S"))
        for name in foot_groups:
            rows.extend((f"*NODE PRINT,NSET={name},TOTALS=ONLY", "RF"))
        rows.append("*END STEP")
    (directory / "base.inp").write_text("\n".join(rows)+"\n", encoding="ascii")
    mass_kg = fsum(steel_nodal_kg.values())
    return nodes, tets, mass_kg, signature, fsum(loads.values()), projection, opening_mm


def hot_spot_screen(model, nodes, tets, states):
    field = round2.StressField(nodes, tets, states[0]["STRESS"], states[1]["STRESS"])
    samples = []
    limit_range_MPa = 90*(2e6/1e7)**(1/3)/1.25
    cheek_mid_z_mm = FOOT_T_MM+CHEEK_H_MM/2
    q, weights = np.polynomial.legendre.leggauss(8)
    y_local_mm, z_local_mm = q*WEB_MM/2, q*CHEEK_H_MM/2
    area_weight_mm2 = np.outer(weights,weights)*WEB_MM*CHEEK_H_MM/4
    for (x,y,z), direction in weld_sections(model):
        positions_mm = [x+direction*offset*WEB_MM for offset in (.4,1.)]
        sxx_MPa = [field.sample((px,y), np.array([z-.001]))[0,:,0,0] for px in positions_mm]
        delta = np.diff(sxx_MPa, axis=1).ravel()*WORK_FORCE_N/PROOF_FORCE_N
        stress_range_MPa = abs(float(np.dot([5/3,-2/3], delta)))
        sections = np.array([field.sample((positions_mm[0],y+dy), cheek_mid_z_mm+z_local_mm)
                             for dy in y_local_mm])
        proof_traction = sections[:,:,1,:,0]
        delta_traction = (proof_traction-sections[:,:,0,:,0])*WORK_FORCE_N/PROOF_FORCE_N
        static_throat_mm = weld_nominal_at_unit_throat(proof_traction, area_weight_mm2, y_local_mm, z_local_mm)/(235/1.5)
        fatigue_throat_mm = weld_nominal_at_unit_throat(delta_traction, area_weight_mm2, y_local_mm, z_local_mm)/(
            36*(2e6/1e7)**(1/3)/1.25)
        samples.append(dict(toe_mm=[x,y,z], samples_X_mm=positions_mm, range_MPa=stress_range_MPa,
                            IIW_FAT90_screen=limit_range_MPa/stress_range_MPa,
                            required_static_throat_mm=static_throat_mm, required_FAT36_throat_mm=fatigue_throat_mm))
    return dict(allowable_range_MPa=limit_range_MPa, toes=samples,
                scope="IIW 2.7 и табл. 3.3-1, σxx у носка. Для горла — два сплошных вертикальных шва и интеграл усилий в щеке. Фактический профиль и горло подлежат КД.")


def weld_nominal_at_unit_throat(traction_MPa, area_weight_mm2, y_mm, z_mm):
    # Transfer the section resultants to a two-line weld group with unit throat.
    traction_N = traction_MPa*area_weight_mm2[:,:,None]
    nx, vy, vz = np.sum(traction_N, axis=(0,1))
    my = np.sum(traction_N[:,:,0]*z_mm[None,:])
    mz = -np.sum(traction_N[:,:,0]*y_mm[:,None])
    mx = np.sum(traction_N[:,:,2]*y_mm[:,None] - traction_N[:,:,1]*z_mm[None,:])
    weld_area_mm2 = 2*CHEEK_H_MM
    iy_mm4 = weld_area_mm2*CHEEK_H_MM**2/12
    iz_mm4 = weld_area_mm2*WEB_MM**2/4
    equivalent_MPa = []
    for y in (-WEB_MM/2, WEB_MM/2):
        for z in (-CHEEK_H_MM/2, CHEEK_H_MM/2):
            sigma = nx/weld_area_mm2+my*z/iy_mm4-mz*y/iz_mm4
            tau_y = 1.5*vy/weld_area_mm2-mx*z/(iy_mm4+iz_mm4)
            tau_z = 1.5*vz/weld_area_mm2+mx*y/(iy_mm4+iz_mm4)
            equivalent_MPa.append(float(np.sqrt(sigma**2+3*(tau_y**2+tau_z**2))))
    return max(equivalent_MPa)


def analyze(directory, h_mm, model, pocket, ballast, locked_seats, weld_mesh_mm):
    nodes, tets, mass_kg, signature, lump_kg, projection, opening_mm = write_deck(
        directory, h_mm, model, pocket, ballast, locked_seats, weld_mesh_mm)
    command = [str(plate.front.TOOLS / "ccx.exe"), "-i", "base"]
    with (directory/"ccx.log").open("w", encoding="utf-8") as log:
        execution = run(command, cwd=directory, stdout=log, stderr=log, env=dict(os.environ, OMP_NUM_THREADS="1"))
    output = (directory/"ccx.log").read_text(encoding="utf-8", errors="replace")
    if execution.returncode or "*ERROR" in output or "Job finished" not in output:
        raise RuntimeError(output[-4000:])
    report = (directory/"base.dat").read_text(encoding="ascii")
    table = re.findall(r"^\s*[1-6]\s+[-\d.E+]+\s+[-\d.E+]+\s+([-\d.E+]+)\s+[-\d.E+]+\s*$",
                       report.split("P A R T I C I P A T I O N")[0], re.M)
    frequencies_Hz = [float(value) for value in table[:6]]
    mass_table = report.split("T O T A L   E F F E C T I V E   M A S S")[1].splitlines()
    modal_total_t = float(next(line.split()[0] for line in mass_table if re.match(r"^\s*[-+.\d]+E", line)))
    if not np.isclose(modal_total_t, (mass_kg+lump_kg)/1000, rtol=.01):
        raise ValueError(f"Modal mass {modal_total_t} t versus {(mass_kg+lump_kg)/1000:.6f} t")
    reaction_vectors_N = [[float(v) for v in row.split()]
                          for row in re.findall(r"total force[^\n]*\n\s*([^\n]+)", report)]
    if len(reaction_vectors_N) != (8 if locked_seats else 4):
        raise ValueError(f"Incomplete support reactions: {reaction_vectors_N}")
    reaction_vectors_N = reaction_vectors_N[-4:]
    reactions_N = [v[2] for v in reaction_vectors_N]
    if len(frequencies_Hz) != 6 or len(reactions_N) != 4:
        raise ValueError(f"Incomplete modal or static output: {frequencies_Hz}, {reactions_N}")
    if not np.isclose(fsum(reactions_N), (mass_kg+lump_kg)*G_M_S2, rtol=.002):
        raise ValueError(f"Gravity equilibrium: {reactions_N}, {mass_kg+lump_kg:.3f} kg")
    states = read_states(directory/"base.frd", nodes, expected_states=2 if locked_seats else 1)
    displacement, stress = states[-1]["DISP"], states[-1]["STRESS"]
    bulk = [n for n, xyz in nodes.items() if xyz[2] > 2*FOOT_T_MM and xyz[2] < 300]
    peak_MPa = float(plate.von_mises(plate.tensor(stress, bulk)).max())
    fatigue = None
    if locked_seats:
        delta_MPa = (plate.tensor(stress, bulk)-plate.tensor(states[0]["STRESS"], bulk))*WORK_FORCE_N/PROOF_FORCE_N
        stress_range = plate.von_mises(delta_MPa)
        hotspot = int(np.argmax(stress_range))
        stress_range_MPa = float(stress_range[hotspot])
        limit_range_MPa = 36*(2e6/1e7)**(1/3)/1.25
        fatigue = dict(class_FAT_MPa=36, safety_factor=1.25, peak_bulk_equivalent_range_MPa=stress_range_MPa,
                       allowable_range_MPa=limit_range_MPa, screening_ratio=limit_range_MPa/stress_range_MPa,
                       peak_coordinates_mm=nodes[bulk[hotspot]].tolist(),
                       required_FAT_MPa=36*stress_range_MPa/limit_range_MPa,
                       scope="Граница по объёмному упругому полю вне пола. Допуск шва требует номинального напряжения или экстраполяции у носка и расчёта горла.")
    limit_low_Hz, limit_high_Hz = .75*MOTOR_RPM/60, 1.25*MOTOR_RPM/60
    return dict(mesh_mm=h_mm, mesh_sha256=signature, welded_steel_kg=mass_kg, lumped_kg=lump_kg, modal_total_t=modal_total_t,
                modes_Hz=frequencies_Hz, projected_station_masses=projection, foot_reactions_N=reactions_N,
                foot_reaction_vectors_N=reaction_vectors_N, imposed_plate_opening_at_315_bar_mm=opening_mm,
                static_case="gravity plus locked axial seat motion" if locked_seats else "gravity",
                gravity_z_max_mm=max(abs(v[2]) for v in displacement.values()), bulk_von_mises_MPa=peak_MPa,
                static_factor=235/peak_MPa, fatigue_screen=fatigue, frequency_limits_Hz=[limit_low_Hz, limit_high_Hz],
                weld_mesh_mm=weld_mesh_mm,
                weld_hot_spot=hot_spot_screen(model,nodes,tets,states) if weld_mesh_mm else None,
                outside_motor_1x_band=all(not limit_low_Hz < f < limit_high_Hz for f in frequencies_Hz),
                pocket_test=pocket, boundary="Четыре жёсткие пятки, сплошные швы. Податливость пола и контакт пяток открыты.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=HERE / "base_r2.json")
    parser.add_argument("--mesh", type=float, nargs="+", default=[27.,20.])
    parser.add_argument("--scratch", type=Path)
    parser.add_argument("--geometry-only", action="store_true")
    parser.add_argument("--pocket", action="store_true")
    parser.add_argument("--ballast", action="store_true")
    parser.add_argument("--open-box", action="store_true")
    parser.add_argument("--locked-seats", action="store_true")
    parser.add_argument("--weld-mesh", type=float, choices=[4., 3.])
    args = parser.parse_args()
    if args.weld_mesh and (not args.locked_seats or args.pocket or args.open_box):
        parser.error("--weld-mesh requires the locked-seat case of the closed base")
    model = geometry(closed=not args.open_box)
    model["analyses"] = []

    def write():
        args.out.write_text(json.dumps(model, indent=2, allow_nan=False, ensure_ascii=False)+"\n", encoding="utf-8")

    write()
    if args.geometry_only:
        return

    def execute(parent):
        for h_mm in args.mesh:
            directory = parent / str(h_mm)
            directory.mkdir(parents=True, exist_ok=True)
            row = analyze(directory, h_mm, model, args.pocket, args.ballast, args.locked_seats, args.weld_mesh)
            model["analyses"].append(row)
            write()
            print(f"{h_mm:g} mm: {row['modes_Hz'][0]:.3f} Hz / {row['welded_steel_kg']:.3f} kg", flush=True)

    if args.scratch:
        execute(args.scratch.resolve())
    else:
        with TemporaryDirectory(prefix="rev-t24a-base-") as directory:
            execute(Path(directory))


if __name__ == "__main__":
    main()
