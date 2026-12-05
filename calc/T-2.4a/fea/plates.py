"""A2-0 quarter plates with unilateral washer support, N/mm/MPa.

Run from any directory with Python 3.13 and the installed FreeCAD solvers.
Mesh size 8/6/5 mm at the washer edges and 22 mm in bulk, as in T-1.9d.
"""

import argparse
from collections import defaultdict
from itertools import product
import json
from math import fsum, log10, pi, sqrt
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT / "calc/T-1.9d/plate_fea"))
import round2

plate = round2.plate
PROOF_FORCE_N = 1_737_000.0
WORK_FORCE_N = PROOF_FORCE_N * 300 / 315
NUT_BEARING_OD_MM = 109.0
WASHER_ID_MM = 82.0
WASHER_CONTACT_RADIUS_MM = 64.0  # KД 3: 2 mm plate-side outer chamfer.
REVERSE_FORCE_N = 192_972.32874675305  # design/layout.a20.yaml, I02


def geometry(side, mesh_mm, thickness_mm, seat_radius_mm=WASHER_CONTACT_RADIUS_MM, cut_mm=0):
    half_width_mm, half_height_mm = plate.front.WIDTH_MM / 2, plate.front.HEIGHT_MM / 2
    pitch_radius_mm = plate.WASHER_CENTER_MM
    if side == "rear":
        opening = f"Cylinder(2) = {{0,0,-1,0,0,{thickness_mm+2},175}};"
        load_radii_mm = (220,)
    else:
        opening = f"Box(2) = {{-79,-32.5,-1,158,65,{thickness_mm+2}}};"
        load_radii_mm = (90, 132.5)
    rows = ['SetFactory("OpenCASCADE");',
            f"Box(1) = {{0,0,0,{half_width_mm},{half_height_mm},{thickness_mm}}};", opening,
            f"Cylinder(3) = {{{pitch_radius_mm},{pitch_radius_mm},-1,0,0,{thickness_mm+2},41}};"]
    rows.append("plate() = BooleanDifference{ Volume{1}; Delete; }{ Volume{2:3}; Delete; };")
    if cut_mm:
        rows.extend((f"Point(100) = {{{half_width_mm-cut_mm},{half_height_mm},0}};",
                     f"Point(101) = {{{half_width_mm},{half_height_mm},0}};",
                     f"Point(102) = {{{half_width_mm},{half_height_mm-cut_mm},0}};",
                     "Line(100) = {100,101}; Line(101) = {101,102}; Line(102) = {102,100};",
                     "Curve Loop(100) = {100,101,102}; Plane Surface(100) = {100};",
                     f"cut() = Extrude{{0,0,{thickness_mm}}}{{Surface{{100}};}};",
                     "plate() = BooleanDifference{ Volume{plate()}; Delete; }{ Volume{cut(1)}; Delete; };"))
    radii = [(pitch_radius_mm, pitch_radius_mm, radius) for radius in (seat_radius_mm, 66)]
    radii += [(0, 0, radius_mm) for radius_mm in load_radii_mm]
    for index, (x_mm, y_mm, radius_mm) in enumerate(radii, 10):
        rows.append(f"Cylinder({index}) = {{{x_mm},{y_mm},0,0,0,{thickness_mm},{radius_mm}}};")
    rows += [f"tools() = BooleanIntersection{{ Volume{{10:{9+len(radii)}}}; Delete; }}{{ Volume{{plate()}}; }};",
             "parts() = BooleanFragments{ Volume{plate()}; Delete; }{ Volume{tools()}; Delete; };",
             f"Mesh.MeshSizeMin={mesh_mm};", "Mesh.MeshSizeMax=22;", "Mesh.ElementOrder=2;",
             "Mesh.SecondOrderLinear=1;", "Mesh.MshFileVersion=2.2;",
             "General.NumThreads=1; Mesh.MaxNumThreads3D=1; Mesh.RandomSeed=1; Mesh.Algorithm3D=1;"]
    rows += ["Field[1] = Box;", f"Field[1].VIn = {mesh_mm};", "Field[1].VOut = 22;", "Field[1].Thickness = 22;"]
    for key, value in zip(("XMin", "XMax", "YMin", "YMax", "ZMin", "ZMax"),
                          (145,307,145,307,-1,36),strict=True):
        rows.append(f"Field[1].{key} = {value};")
    rows.append("Background Field = 1;")
    return "\n".join(rows) + "\n"


def footprints(side, nodes, triangles, thickness_mm, seat_radius_mm=WASHER_CONTACT_RADIUS_MM, reverse=False):
    washer, sleeve, load = (defaultdict(float) for _ in range(3))
    inner_mm, outer_mm = (175, 220) if side == "rear" else (90, 132.5)
    for triangle in triangles:
        xyz_mm = np.array([nodes[node] for node in triangle])
        xy_mm = xyz_mm[:3, :2].mean(axis=0)
        column_r_mm = np.linalg.norm(xy_mm - plate.WASHER_CENTER_MM)
        center_r_mm = np.linalg.norm(xy_mm)
        if column_r_mm < seat_radius_mm and np.allclose(xyz_mm[:, 2], 0, atol=1e-8):
            area_mm2 = fsum(plate.area_weights(xyz_mm))
            for node, fraction in zip(triangle, (1/12, 1/12, 1/12, 1/4, 1/4, 1/4), strict=True):
                washer[node] += area_mm2 * fraction
        if np.allclose(xyz_mm[:, 2], thickness_mm, atol=1e-8, rtol=0):
            if column_r_mm < 66:
                for node, area_mm2 in zip(triangle, plate.area_weights(xyz_mm), strict=True):
                    sleeve[node] += area_mm2
        if inner_mm < center_r_mm < outer_mm and np.allclose(xyz_mm[:, 2], 0 if reverse else thickness_mm, atol=1e-8, rtol=0):
            for node, area_mm2 in zip(triangle, plate.area_weights(xyz_mm), strict=True):
                load[node] += area_mm2
    for patch, exact_mm2 in ((washer, pi*(seat_radius_mm**2-41**2)),
                             (sleeve, pi*(66**2-41**2)), (load, pi*(outer_mm**2-inner_mm**2)/4)):
        if not np.isclose(fsum(patch.values()), exact_mm2, rtol=.005):
            raise ValueError(f"Contact area {fsum(patch.values()):.3f} mm² vs {exact_mm2:.3f} mm²")
    return washer, sleeve, load


def fatigue_margin(tensors_MPa, Rm_MPa, size_factor, notch=1.0):
    initial_MPa, working_MPa = np.moveaxis(tensors_MPa, -3, 0)
    amplitude_MPa = notch * round2.mises((working_MPa-initial_MPa)/2)
    tensile_mean_MPa = np.maximum(0, np.linalg.eigvalsh((working_MPa+initial_MPa)/2)[..., -1])
    surface = 1 - .22*log10(round2.ROUGHNESS_RZ_UM)*log10(2*Rm_MPa/400)
    limit_MPa = .45*Rm_MPa*surface*size_factor*10**(-1/15)/round2.FATIGUE_JD
    usage_MPa = amplitude_MPa + (.00035*Rm_MPa-.1)*tensile_mean_MPa
    return float(limit_MPa / np.max(usage_MPa))


def technological_size_factor(thickness_mm):
    # FKM Quickcheck §3.2.1.4 p. 25–26. Use the lower value of EN 10025
    # structural steel and fine grain DIN 17102 until grade is certified.
    return min((1-.7686*coefficient*log10(thickness_mm/7.5)) /
               (1-.7686*coefficient*log10(reference_mm/7.5))
               for coefficient, reference_mm in ((.15, 40.), (.2, 70.)))


def critical_lines(side):
    center_mm = plate.WASHER_CENTER_MM
    lines = {f"washer_r{r}": (center_mm-r/sqrt(2), center_mm-r/sqrt(2)) for r in (64, 66, 75)}
    lines.update({"column_bore": (center_mm-41.1/sqrt(2), center_mm-41.1/sqrt(2)),
                  "span_mid_y": (0., center_mm), "span_mid_x": (center_mm, 0.)})
    if side == "rear":
        for angle in np.radians(np.arange(0, 91, 5)):
            lines[f"bore_{np.degrees(angle):.0f}"] = (175.1*np.cos(angle), 175.1*np.sin(angle))
    else:
        lines.update({"window_above": (0., 32.6), "window_side": (79.1, 0.),
                      "window_corner_offset": (79.8, 33.3)})
    return lines


def case_loads(sleeve, load, preload_N, share, drive_N):
    clamp_N = preload_N - (1-share)*drive_N/4
    if clamp_N <= 0:
        raise ValueError("Sleeve contact opens")
    result = defaultdict(float)
    for patch, force_N in ((sleeve, clamp_N), (load, drive_N/4)):
        area_mm2 = fsum(patch.values())
        for node, weight_mm2 in patch.items():
            result[node] -= force_N*weight_mm2 / area_mm2
    return result


def solve(job):
    from subprocess import run

    work, side, mesh_mm, solver, wide_washer, cut_mm, reverse = job
    thickness_mm = 200 if side == "rear" else 155
    washer_radius_mm, washer_thickness_mm = (83.,25.) if side == "front" and wide_washer else (64.,12.)
    directory = work / f"{side}_{mesh_mm}"
    directory.mkdir()
    (directory / "plate.geo").write_text(geometry(side, mesh_mm, thickness_mm, washer_radius_mm, cut_mm), encoding="utf-8")
    mesh = run([str(plate.front.TOOLS / "gmsh.exe"), "-3", "plate.geo", "-format", "msh2",
                "-o", "plate.msh", "-nt", "1", "-v", "2"], cwd=directory, capture_output=True,
               text=True, check=True)
    if "Error" in mesh.stderr:
        raise RuntimeError(mesh.stderr)
    nodes, triangles, tets = plate.read_mesh(directory / "plate.msh")
    washer, sleeve, load = footprints(side, nodes, triangles, thickness_mm, washer_radius_mm, reverse)
    print(f"{side} {mesh_mm} mm: {len(tets)} C3D10", flush=True)
    stiffness_N_mm = {node:area*plate.front.E_MPA/washer_thickness_mm for node, area in washer.items()}
    preload_N, share = 572_000., .35  # upper analytical window of T-1.9, §VDI_2230_screen.
    deck = plate.deck_mesh(nodes,tets)

    def load_state(force_N, active):
        loads_N = case_loads(sleeve,load,preload_N,share,force_N)
        state = plate.solve_contact(directory,nodes,tets,deck,stiffness_N_mm,loads_N,active)
        print(f"{side} {mesh_mm} mm: {force_N:.0f} N, {state[4]} contact iterations", flush=True)
        return state

    assembly = load_state(0., set(washer))
    proof_force_N = -REVERSE_FORCE_N if reverse else PROOF_FORCE_N
    work_force_N = proof_force_N*300/315
    proof = load_state(proof_force_N, assembly[2])
    # For an unchanged active set, stiffness is constant and the gap of each
    # spring is affine in force. Endpoint signs prove admissibility in between.
    factor = work_force_N/proof_force_N
    if assembly[2] == proof[2]:
        working_stress = {node:[a+(b-a)*factor for a,b in zip(assembly[1][node],proof[1][node],strict=True)]
                          for node in nodes}
        working_iterations = 0
    else:
        work_state = load_state(work_force_N, proof[2])
        working_stress, working_iterations = work_state[1], work_state[4]
    fields = [round2.StressField(nodes, tets, assembly[1], stress) for stress in (working_stress, proof[1])]
    size_factor = technological_size_factor(thickness_mm)
    lines = {}
    gauss, weights = np.polynomial.legendre.leggauss(64)
    xi = (gauss+1)/2
    locations = critical_lines(side)
    if wide_washer and side == "front":
        locations["washer_r83"] = (230-83/sqrt(2), 230-83/sqrt(2))
    for name, xy_mm in locations.items():
        ends = []
        for field in fields:
            values = field.sample(xy_mm, xi*thickness_mm)
            pm, pb = round2.linearize(values, xi, weights/2)
            ends.append(np.stack((pm-pb, pm+pb)))
        notch = 3. if name.startswith("washer") else 1.
        lines[name] = dict(xy_mm=xy_mm, Pm_plus_Pb_MPa=float(round2.mises(ends[1][:, 1]).max()),
                           FKM_Rm450=fatigue_margin(ends[0], 450., size_factor, notch),
                           FKM_Rm430=fatigue_margin(ends[0], 430., size_factor, notch), kt=notch)
    increment_mm = {n:proof[0][n][2]-assembly[0][n][2] for n in nodes}
    datum_mm = fsum(increment_mm[n]*area for n, area in washer.items()) / fsum(washer.values())
    loaded_face = [n for n, xyz in nodes.items() if abs(xyz[2]-thickness_mm) < 1e-8]
    ring_area_mm2 = pi/4 * (NUT_BEARING_OD_MM**2-WASHER_ID_MM**2)
    result = dict(side=side, mesh_mm=mesh_mm, bulk_mesh_mm=22, thickness_mm=thickness_mm,
                  mesh_shape="C3D10 with straight geometry edges", linear_solver=solver,
                  contact_iterations=dict(assembly=assembly[4], working=working_iterations, proof=proof[4]),
                  nodes=len(nodes), C3D10_elements=len(tets), proof_force_N=proof_force_N,
                  working_force_N=work_force_N, preload_N=preload_N, phi_en=share,
                  axial_reaction_N=proof[3], load_patch_mm2=4*fsum(load.values()),
                  pressure_MPa=abs(proof_force_N)/(4*fsum(load.values())), size_factor=size_factor,
                  patch_deflection_mm=max(abs(increment_mm[n]-datum_mm) for n in load),
                  contact_face_deflection_mm=max(abs(increment_mm[n]-datum_mm) for n in loaded_face),
                  static_factor=265/max(line["Pm_plus_Pb_MPa"] for line in lines.values()),
                  nut_mean_bearing_MPa=proof[3]/ring_area_mm2,
                  washer_mean_bearing_MPa=proof[3]/fsum(washer.values()), lines=lines)
    if wide_washer or cut_mm:
        result.update(washer_contact_radius_mm=washer_radius_mm, washer_t_mm=washer_thickness_mm,
                      corner_cut_leg_mm=cut_mm, qualification="Осевые пружины, четверть плиты без основания")
    print(side, mesh_mm, result["patch_deflection_mm"], result["static_factor"], flush=True)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--side", nargs="+", choices=("rear", "front"), default=["rear", "front"])
    parser.add_argument("--mesh", nargs="+", type=int, default=[8, 6, 5])
    parser.add_argument("--solver", choices=["direct"], default="direct")
    parser.add_argument("--wide-washer", action="store_true", help="Ø170 × 25 spring-support sensitivity")
    parser.add_argument("--corner-cut", choices=[0,80], type=int, default=0)
    parser.add_argument("--reverse", action="store_true", help="rear-flange load at the washer-side face")
    args = parser.parse_args()
    if args.reverse and args.side != ["rear"]:
        parser.error("--reverse requires --side rear")
    with TemporaryDirectory(prefix="rev-t24a-fea-") as temporary:
        jobs = product((Path(temporary),), args.side, args.mesh, (args.solver,), (args.wide_washer,),
                       (args.corner_cut,), (args.reverse,))
        rows = []
        for job in jobs:
            rows.append(solve(job))
            args.out.write_text(json.dumps(rows, indent=2, allow_nan=False)+"\n", encoding="utf-8", newline="\n")
    args.out.write_text(json.dumps(rows, indent=2, allow_nan=False)+"\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
