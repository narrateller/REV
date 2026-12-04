"""Plate qualification in N, mm and MPa with the T-1.9c Gmsh/CalculiX tools."""

import argparse
from collections import defaultdict
from importlib.util import module_from_spec, spec_from_file_location
import json
from math import acos, fsum, pi, sqrt
import os
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory

import numpy as np

HERE = Path(__file__).resolve().parent
FRONT_DIR = HERE.parents[1] / "T-1.9c" / "plate_fea"
spec = spec_from_file_location("front_plate", FRONT_DIR / "plate.py")
front = module_from_spec(spec)
spec.loader.exec_module(front)

# TASK.md; T-1.9 engineering.frame_screen and cylinder_screen.
BORE_RADIUS_MM, COLLAR_RADIUS_MM = 175., 220.
RAPID_CENTER_MM, RAPID_RADIUS_MM = 260., 55.
WASHER_CENTER_MM = front.PITCH_MM/2
WASHER_THICKNESS_MM = 12.
ASSEMBLY_PRELOAD_N = 520_000. * 1.10
COLUMN_LOAD_FRACTION = .35  # upper end of T-1.9 VDI_2230_screen, conservative nut load
# T-1.9b frame.py and T-1.9 engineering.beam_screen.
RP_MPA, RM_MPA = 265., 450.
FATIGUE_LIMIT_MPA = .35 * RM_MPA * .70
DRIVE_PROOF_N = front.LOAD_N
GAUSS = [(1/3, 1/3, .225)]
for a, b, weight in ((.059715871789770, .470142064105115, .132394152788506),
                     (.797426985353087, .101286507323456, .125939180544827)):
    GAUSS.extend(((a, b, weight), (b, a, weight), (b, b, weight)))


def geometry(thickness_mm, mesh_mm, global_mesh_mm):
    # Both symmetry planes are exact for the prescribed load and support pattern.
    rows = ['SetFactory("OpenCASCADE");',
            f"Box(1) = {{0,0,0,{front.WIDTH_MM/2},{front.HEIGHT_MM/2},{thickness_mm}}};"]
    holes = ((0., 0., BORE_RADIUS_MM),
             (RAPID_CENTER_MM, 0., RAPID_RADIUS_MM),
             (WASHER_CENTER_MM, WASHER_CENTER_MM, front.HOLE_RADIUS_MM))
    for number, (x, y, radius) in enumerate(holes, 2):
        rows.append(f"Cylinder({number}) = {{{x},{y},-1,0,0,{thickness_mm+2},{radius}}};")
    rows.append("plate() = BooleanDifference{ Volume{1}; Delete; }{ Volume{2:4}; Delete; };")
    # The collar Ø345 inner edge overhangs the Ø350 hole. Imprint only the
    # bearing OD, which also intersects the rapid port.
    regions = ((0., 0., COLLAR_RADIUS_MM),
               (WASHER_CENTER_MM, WASHER_CENTER_MM, front.SUPPORT_RADIUS_MM))
    for number, (x, y, radius) in enumerate(regions, 10):
        rows.append(f"Cylinder({number}) = {{{x},{y},0,0,0,{thickness_mm},{radius}}};")
    rows.extend(["tools() = BooleanIntersection{ Volume{10:11}; Delete; }{ Volume{plate()}; };",
                 "parts() = BooleanFragments{ Volume{plate()}; Delete; }{ Volume{tools()}; Delete; };",
                 f"Mesh.MeshSizeMin = {mesh_mm};", f"Mesh.MeshSizeMax = {global_mesh_mm};",
                 "Mesh.ElementOrder = 2;", "Mesh.SecondOrderLinear = 0;", "Mesh.MshFileVersion = 2.2;"])
    if global_mesh_mm != mesh_mm:
        # Refine the washer bearing edge and the subsurface peak. Preserve a
        # smooth transition to the bulk plate and the same analytic geometry.
        lo = WASHER_CENTER_MM - front.SUPPORT_RADIUS_MM - 8
        hi = WASHER_CENTER_MM + front.SUPPORT_RADIUS_MM + 8
        rows.extend(["Field[1] = Box;", f"Field[1].VIn = {mesh_mm};",
                     f"Field[1].VOut = {global_mesh_mm};",
                     f"Field[1].XMin = {lo};", f"Field[1].XMax = {hi};",
                     f"Field[1].YMin = {lo};", f"Field[1].YMax = {hi};",
                     "Field[1].ZMin = -1;", "Field[1].ZMax = 30;",
                     "Field[1].Thickness = 20;", "Background Field = 1;"])
    return "\n".join(rows) + "\n"


def read_mesh(path):
    lines = path.read_text(encoding="utf-8").splitlines()
    nodes, triangles, tets = {}, [], {}
    for line in lines[lines.index("$Nodes")+2:lines.index("$EndNodes")]:
        node, *coords = line.split()
        nodes[int(node)] = np.array(coords, dtype=float)
    for line in lines[lines.index("$Elements")+2:lines.index("$EndElements")]:
        number, kind, ntags, *values = map(int, line.split())
        conn = values[ntags:]
        if kind == 9:
            triangles.append(conn)
        if kind == 11:
            # Gmsh and CalculiX use different ordering of the last two midside nodes.
            tets[number] = conn[:8] + conn[8:][::-1]
    return nodes, triangles, tets


def area_weights(xyz):
    """Integrate unit pressure with quadratic shape functions and curved edges."""
    nodal_area_mm2 = np.zeros(6)
    for r, s, w in GAUSS:
        t = 1-r-s
        shape = np.array([t*(2*t-1), r*(2*r-1), s*(2*s-1), 4*t*r, 4*r*s, 4*s*t])
        dr = np.array([1-4*t, 4*r-1, 0, 4*(t-r), 4*s, -4*s])
        ds = np.array([1-4*t, 0, 4*s-1, -4*r, 4*r, 4*(t-s)])
        nodal_area_mm2 += shape * np.linalg.norm(np.cross(dr @ xyz, ds @ xyz)) * w / 2
    return nodal_area_mm2


def boundary_loads(nodes, triangles, thickness_mm):
    springs, sleeve, collar = (defaultdict(float) for _ in range(3))
    bore_wall = set()
    for tri in triangles:
        xyz = np.array([nodes[n] for n in tri])
        x, y = xyz[:3, :2].mean(axis=0)
        z_mm = xyz[:, 2]
        is_bottom = np.all(np.abs(z_mm) < 1e-8)
        is_top = np.all(np.abs(z_mm-thickness_mm) < 1e-8)
        washer_radius_mm = np.hypot(x-WASHER_CENTER_MM, y-WASHER_CENTER_MM)
        if is_bottom and washer_radius_mm < front.SUPPORT_RADIUS_MM:
            # Positive nodal tributaries from four linear subtriangles on each face.
            area_mm2 = area_weights(xyz).sum()
            for node, fraction in zip(tri, (1/12, 1/12, 1/12, 1/4, 1/4, 1/4), strict=True):
                springs[node] += area_mm2 * fraction
        if is_top:
            if washer_radius_mm < front.SUPPORT_RADIUS_MM:
                for node, area_mm2 in zip(tri, area_weights(xyz), strict=True):
                    sleeve[node] += area_mm2
            if np.hypot(x, y) < COLLAR_RADIUS_MM:
                for node, area_mm2 in zip(tri, area_weights(xyz), strict=True):
                    collar[node] += area_mm2
        if np.allclose(np.linalg.norm(xyz[:, :2], axis=1), BORE_RADIUS_MM, rtol=0, atol=1e-6):
            bore_wall.update(tri)
    r, s, d = COLLAR_RADIUS_MM, RAPID_RADIUS_MM, RAPID_CENTER_MM
    hole_overlap_mm2 = (r*r*acos((d*d+r*r-s*s)/(2*d*r)) + s*s*acos((d*d+s*s-r*r)/(2*d*s))
                        - .5*sqrt((-d+r+s)*(d+r-s)*(d-r+s)*(d+r+s)))
    expected_collar_mm2 = (pi * (r*r - BORE_RADIUS_MM**2) - 2*hole_overlap_mm2) / 4
    expected_washer_mm2 = pi * (front.SUPPORT_RADIUS_MM**2 - front.HOLE_RADIUS_MM**2)
    for patch, expected_mm2 in ((springs, expected_washer_mm2), (sleeve, expected_washer_mm2),
                                (collar, expected_collar_mm2)):
        if not np.isclose(fsum(patch.values()), expected_mm2, rtol=.005):
            raise ValueError(f"Unresolved footprint: {fsum(patch.values())} vs {expected_mm2} mm2")
    if not bore_wall:
        raise ValueError("No bore-wall nodes")
    return springs, sleeve, collar, bore_wall


def deck_mesh(nodes, tets):
    mesh_rows = ["*NSET,NSET=X0"]
    for axis, name in ((0, "X0"), (1, "Y0")):
        if axis:
            mesh_rows.append(f"*NSET,NSET={name}")
        values = [n for n, xyz in nodes.items() if abs(xyz[axis]) < 1e-8]
        mesh_rows.extend(",".join(map(str, values[k:k+12])) for k in range(0, len(values), 12))
    mesh_rows.append("*ELEMENT,TYPE=C3D10,ELSET=STEEL")
    mesh_rows.extend(",".join(map(str, (n, *conn))) for n, conn in tets.items())
    mesh_rows += ["*MATERIAL,NAME=STEEL", "*ELASTIC", f"{front.E_MPA},{front.POISSON}",
                  "*SOLID SECTION,ELSET=STEEL,MATERIAL=STEEL"]
    return mesh_rows


def write_deck(path, nodes, tets, mesh_rows, stiffness_N_mm, active, axial_loads_N):
    inp = ["*NODE"]
    inp.extend(f"{n},{x:.10g},{y:.10g},{z:.10g}" for n, (x, y, z) in nodes.items())
    ground = {n: max(nodes) + 1 + i for i, n in enumerate(sorted(active))}
    inp.extend(f"{g},{nodes[n][0]:.10g},{nodes[n][1]:.10g},{-WASHER_THICKNESS_MM}" for n, g in ground.items())
    inp += mesh_rows
    for i, (n, g) in enumerate(ground.items(), max(tets)+1):
        inp += [f"*ELEMENT,TYPE=SPRINGA,ELSET=K{i}", f"{i},{n},{g}",
                f"*SPRING,ELSET=K{i}", "", f"{stiffness_N_mm[n]:.12g}"]
    for n, g in ground.items():
        # Keep each spring axial and transfer no tangential traction to the washer.
        for dof in (1, 2):
            inp += ["*EQUATION", "2", f"{g},{dof},1.,{n},{dof},-1."]
    inp.append("*NSET,NSET=WASHER")
    values = list(ground.values())
    inp.extend(",".join(map(str, values[k:k+12])) for k in range(0, len(values), 12))
    inp += ["*BOUNDARY", "X0,1,1", "Y0,2,2", "WASHER,3,3", "*STEP", "*STATIC", "*CLOAD"]
    inp.extend(f"{n},3,{force_N:.12g}" for n, force_N in sorted(axial_loads_N.items()))
    inp += ["*NODE FILE", "U", "*EL FILE", "S", "*NODE PRINT,NSET=WASHER,TOTALS=ONLY", "RF", "*END STEP"]
    path.write_text("\n".join(inp) + "\n", encoding="ascii")


def read_frd(path, nodes):
    blocks = {"DISP": {}, "STRESS": {}}
    active = None
    with path.open(encoding="ascii") as stream:
        for line in stream:
            if line.startswith(" -4"):
                active = blocks.get(line[4:13].strip())
            if active is not None and line.startswith(" -1"):
                node = int(line[3:13])
                if node in nodes:
                    active[node] = [float(line[j:j+12]) for j in range(13, len(line.rstrip()), 12)]
            if line.startswith(" -3"):
                active = None
    disp, stress = blocks["DISP"], blocks["STRESS"]
    if disp.keys() != nodes.keys() or stress.keys() != nodes.keys():
        raise ValueError(f"FRD records: {len(disp)} U, {len(stress)} S for {len(nodes)} plate nodes")
    return disp, stress


def solve_contact(directory, nodes, tets, mesh_rows, stiffness_N_mm, loads_N, active):
    """Unilateral frictionless washer, iterating the linear spring active set."""
    script = directory / "plate.inp"
    seen = set()
    for iteration in range(1, 21):
        signature = frozenset(active)
        if not signature or signature in seen:
            raise ValueError("Washer contact active set did not settle")
        seen.add(signature)
        write_deck(script, nodes, tets, mesh_rows, stiffness_N_mm, active, loads_N)
        ccx = subprocess.run([str(front.TOOLS / "ccx.exe"), "-i", "plate"], cwd=directory,
                             capture_output=True, text=True,
                             env=dict(os.environ, OMP_NUM_THREADS="1"))
        if ccx.returncode or "Job finished" not in ccx.stdout or "*ERROR" in ccx.stdout:
            raise RuntimeError(ccx.stdout[-4000:] + ccx.stderr[-4000:])
        disp, stress = read_frd(directory / "plate.frd", nodes)
        new_active = {n for n in stiffness_N_mm if disp[n][2] < -1e-8}
        if new_active != active:
            active = new_active
            continue
        reaction = re.search(r"total force[^\n]*\n\s*([^\n]+)", (directory / "plate.dat").read_text(encoding="ascii"))
        reaction_N = float(reaction.group(1).split()[-1])
        spring_sum_N = -fsum(stiffness_N_mm[n]*disp[n][2] for n in active)
        if not np.isclose(reaction_N, -fsum(loads_N.values()), rtol=1e-5):
            raise ValueError(f"Washer reaction {reaction_N} N vs applied {-fsum(loads_N.values())} N")
        if not np.isclose(reaction_N, spring_sum_N, rtol=1e-5):
            raise ValueError(f"Washer reaction {reaction_N} N vs reconstructed {spring_sum_N} N")
        return disp, stress, active, reaction_N, iteration
    raise ValueError("Washer contact active set exceeded 20 iterations")


def tensor(stresses, ids):
    # CalculiX FRD list order is SXX, SYY, SZZ, SXY, SYZ, SZX.
    values = np.array([stresses[n] for n in ids])
    return values[:, [0, 3, 5, 3, 1, 4, 5, 4, 2]].reshape(-1, 3, 3)


def von_mises(stress):
    mean = np.trace(stress, axis1=1, axis2=2) / 3
    deviator = stress - mean[:, None, None] * np.eye(3)
    return np.sqrt(1.5 * (deviator**2).sum(axis=(1, 2)))


def stress_summary(final, initial, nodes, groups):
    ids = list(nodes)
    end, start = tensor(final, ids), tensor(initial, ids)
    principal = np.linalg.eigvalsh(end)
    mises = np.maximum(von_mises(end), von_mises(start))
    amplitude_MPa = von_mises((end-start) / 2)
    # Use tensile principal mean or equivalent amplitude, whichever is larger.
    # This modified Goodman screen gives no credit for mean compression.
    mean_MPa = np.maximum(np.linalg.eigvalsh((end+start)/2)[:, 2], amplitude_MPa)
    usage = amplitude_MPa/FATIGUE_LIMIT_MPA + mean_MPa/RM_MPA
    output = {}
    for name, group in groups.items():
        indices = [i for i, node in enumerate(ids) if node in group]
        peak = max(indices, key=mises.__getitem__)
        fatigue_peak = max(indices, key=usage.__getitem__)
        output[name] = dict(nodes=len(indices), sigma_1_max_MPa=float(principal[indices, 2].max()),
                            sigma_3_min_MPa=float(principal[indices, 0].min()),
                            von_mises_max_MPa=float(mises[peak]), hotspot_xyz_mm=nodes[ids[peak]].tolist(),
                            static_margin=RP_MPA/float(mises[peak]), fatigue_margin=1/float(usage[fatigue_peak]),
                            fatigue_amplitude_MPa=float(amplitude_MPa[fatigue_peak]),
                            fatigue_mean_MPa=float(mean_MPa[fatigue_peak]),
                            fatigue_hotspot_xyz_mm=nodes[ids[fatigue_peak]].tolist())
    return output


def solve_rear(thickness_mm, mesh_mm, directory, *, load_fraction=COLUMN_LOAD_FRACTION,
               assembly_preload_N=ASSEMBLY_PRELOAD_N, global_mesh_mm=None):
    directory.mkdir()
    bulk_mesh_mm = global_mesh_mm or mesh_mm
    (directory / "plate.geo").write_text(geometry(thickness_mm, mesh_mm, bulk_mesh_mm), encoding="utf-8")
    gmsh = subprocess.run([str(front.TOOLS / "gmsh.exe"), "-3", "plate.geo", "-format", "msh2",
                           "-o", "plate.msh", "-nt", "1", "-v", "2"], cwd=directory,
                          capture_output=True, text=True, check=True)
    if "Error" in gmsh.stderr:
        raise RuntimeError(gmsh.stderr)
    nodes, triangles, tets = read_mesh(directory / "plate.msh")
    springs, sleeve, collar, bore_wall = boundary_loads(nodes, triangles, thickness_mm)
    washer_area_mm2 = fsum(springs.values())
    pressure_MPa = DRIVE_PROOF_N / (4*fsum(collar.values()))
    stiffness_N_mm = {n: area*front.E_MPA/WASHER_THICKNESS_MM for n, area in springs.items()}
    mesh_rows = deck_mesh(nodes, tets)
    sleeve_area_mm2 = fsum(sleeve.values())
    preload_N = {n: -assembly_preload_N*area/sleeve_area_mm2 for n, area in sleeve.items()}
    sleeve_proof_N = assembly_preload_N - (1-load_fraction)*DRIVE_PROOF_N/4
    if sleeve_proof_N <= 0:
        raise ValueError("Loss of sleeve compression invalidates this joint model")
    proof_N = {n: -sleeve_proof_N*area/sleeve_area_mm2 for n, area in sleeve.items()}
    proof_N.update({n: -pressure_MPa*area for n, area in collar.items()})
    if set(collar) & set(sleeve):
        raise ValueError("Cylinder and column load patches overlap")
    disp0, stress0, active0, reaction0_N, n0 = solve_contact(directory, nodes, tets, mesh_rows, stiffness_N_mm,
                                                            preload_N, set(springs))
    disp1, stress1, active1, reaction1_N, n1 = solve_contact(directory, nodes, tets, mesh_rows, stiffness_N_mm,
                                                            proof_N, active0)
    axial_mm = {n: disp1[n][2]-disp0[n][2] for n in nodes}
    support_mean_mm = fsum(axial_mm[n]*area for n, area in springs.items()) / washer_area_mm2
    relative_mm = {n: u_z-support_mean_mm for n, u_z in axial_mm.items()}
    nose = max(sorted(collar), key=lambda n: abs(relative_mm[n]))
    ligament_mm = RAPID_CENTER_MM - BORE_RADIUS_MM - RAPID_RADIUS_MM
    ligament = {n for n, (x, y, _) in nodes.items()
                if BORE_RADIUS_MM-1e-6 <= x <= RAPID_CENTER_MM-RAPID_RADIUS_MM+1e-6 and y <= ligament_mm}
    active_fraction = {name: fsum(springs[n] for n in active)/washer_area_mm2
                       for name, active in (("assembly", active0), ("proof", active1))}
    result = dict(thickness_mm=thickness_mm, mesh_mm=mesh_mm, modeled_fraction=0.25,
                nodes=len(nodes), C3D10_elements=len(tets), load_area_mm2=4*fsum(collar.values()),
                contact_pressure_MPa=pressure_MPa, washer_area_mm2=washer_area_mm2,
                washer_preload_reaction_N=reaction0_N, washer_proof_reaction_N=reaction1_N,
                column_load_fraction=load_fraction, washer_contact_fraction=active_fraction,
                sleeve_assembly_N=assembly_preload_N, sleeve_proof_N=sleeve_proof_N,
                full_incremental_reaction_N=4*((reaction1_N-reaction0_N)+(assembly_preload_N-sleeve_proof_N)),
                contact_iterations=[n0, n1], support_mean_increment_mm=support_mean_mm,
                flange_deflection_mm=abs(relative_mm[nose]),
                max_plate_deflection_mm=max(abs(v) for v in relative_mm.values()),
                flange_hotspot_xyz_mm=nodes[nose].tolist(),
                flange_weighted_mean_deflection_mm=abs(fsum(collar[n]*relative_mm[n] for n in collar)/fsum(collar.values())),
                stress=stress_summary(stress1, stress0, nodes, dict(whole_plate=set(nodes), bore_wall=bore_wall,
                                                                  rapid_ligament_pair=ligament)))
    if global_mesh_mm is not None:
        result["global_mesh_mm"] = global_mesh_mm
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rear", type=int, nargs="*", default=[200])
    parser.add_argument("--mesh", type=int, nargs="+", default=[32, 22, 15])
    parser.add_argument("--global-mesh", type=int, help="Local washer refinement uses --mesh, bulk length uses this value")
    parser.add_argument("--load-fraction", type=float, default=COLUMN_LOAD_FRACTION)
    parser.add_argument("--assembly-preload-N", type=float, default=ASSEMBLY_PRELOAD_N)
    parser.add_argument("--include-front", action="store_true")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if args.global_mesh is not None and args.global_mesh < max(args.mesh):
        parser.error("--global-mesh must be at least as large as --mesh")
    results = {"rear": [], "front": []}
    with TemporaryDirectory(dir=HERE) as name:
        temp = Path(name)
        for thickness in args.rear:
            for size in args.mesh:
                row = solve_rear(thickness, size, temp / f"rear_{thickness}_{size}",
                                 load_fraction=args.load_fraction, assembly_preload_N=args.assembly_preload_N,
                                 global_mesh_mm=args.global_mesh)
                results["rear"].append(row)
                print(json.dumps(row), flush=True)
        if args.include_front:
            for size in (22, 15):
                row = front.solve(155, size, temp / f"front_155_{size}", (90., 132.5))
                results["front"].append(row)
                print(json.dumps(row), flush=True)
    args.out.write_text(json.dumps(results, indent=2, allow_nan=False) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
