"""Gmsh / CalculiX elastic solid check of the column-frame front plate.

Units are N, mm and MPa. Model files and solver logs use a temporary folder.
The cylinder collar footprint is used as the equivalent front-plate load patch.
"""

import argparse
from collections import defaultdict
import json
from math import fsum, hypot, pi
import os
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory

import numpy as np

HERE = Path(__file__).resolve().parent
TOOLS = Path("E:/Tools/FreeCAD-1.1/bin")
WIDTH_MM, HEIGHT_MM = 680, 640
WINDOW_WIDTH_MM, WINDOW_HEIGHT_MM = 158, 65
PITCH_MM = 460
HOLE_RADIUS_MM, SUPPORT_RADIUS_MM = 41, 66
LOAD_INNER_RADIUS_MM, LOAD_OUTER_RADIUS_MM = 172.5, 220
LOAD_N = 1_737_000
E_MPA, POISSON = 210_000, 0.30
BASE_THICKNESS_MM, LIMIT_MM = 155, 0.15
STEEL_KG_PER_MM3 = 7.85e-6
SUPPORTS = [(i * PITCH_MM / 2, j * PITCH_MM / 2) for i in (-1, 1) for j in (-1, 1)]


def geometry(thickness_mm, mesh_mm, radii_mm):
    load_inner_mm, load_outer_mm = radii_mm
    out = ['SetFactory("OpenCASCADE");',
           f"Box(1) = {{{-WIDTH_MM/2}, {-HEIGHT_MM/2}, 0, {WIDTH_MM}, {HEIGHT_MM}, {thickness_mm}}};",
           f"Box(2) = {{{-WINDOW_WIDTH_MM/2}, {-WINDOW_HEIGHT_MM/2}, -1, "
           f"{WINDOW_WIDTH_MM}, {WINDOW_HEIGHT_MM}, {thickness_mm+2}}};"]
    for number, (x, y) in enumerate(SUPPORTS, start=3):
        out.append(f"Cylinder({number}) = {{{x},{y},-1,0,0,{thickness_mm+2},{HOLE_RADIUS_MM}}};")
    out.append("plate() = BooleanDifference{ Volume{1}; Delete; }{ Volume{2:6}; Delete; };")
    for number, (x, y, radius) in enumerate(
        [(x, y, SUPPORT_RADIUS_MM) for x, y in SUPPORTS] +
        [(0, 0, load_inner_mm), (0, 0, load_outer_mm)], start=10
    ):
        out.append(f"Cylinder({number}) = {{{x},{y},0,0,0,{thickness_mm},{radius}}};")
    # Keep only plate material while imprinting the annular contact boundaries.
    out.append("tools() = BooleanIntersection{ Volume{10:15}; Delete; }{ Volume{plate()}; };")
    out.append("parts() = BooleanFragments{ Volume{plate()}; Delete; }{ Volume{tools()}; Delete; };")
    out += [f"Mesh.MeshSizeMin = {mesh_mm};", f"Mesh.MeshSizeMax = {mesh_mm};",
            "Mesh.ElementOrder = 2;", "Mesh.SecondOrderLinear = 0;", "Mesh.MshFileVersion = 2.2;"]
    return "\n".join(out) + "\n"


def solve(thickness_mm, mesh_mm, directory, radii_mm):
    load_inner_mm, load_outer_mm = radii_mm
    directory.mkdir()
    geo = directory / "plate.geo"
    geo.write_text(geometry(thickness_mm, mesh_mm, radii_mm), encoding="utf-8")
    gmsh = subprocess.run([str(TOOLS / "gmsh.exe"), "-3", geo.name, "-format", "msh2",
                           "-o", "plate.msh", "-nt", "1", "-v", "2"], cwd=directory,
                          capture_output=True, text=True)
    if gmsh.returncode or "Error" in gmsh.stderr:
        raise RuntimeError(gmsh.stderr)
    lines = (directory / "plate.msh").read_text(encoding="utf-8").splitlines()
    node_begin = lines.index("$Nodes") + 2
    elem_begin = lines.index("$Elements") + 2
    nodes = {}
    for line in lines[node_begin:lines.index("$EndNodes")]:
        node, *coords = line.split()
        nodes[int(node)] = np.array(coords, dtype=float)
    tris = []
    tets = {}
    for line in lines[elem_begin:lines.index("$EndElements")]:
        number, kind, ntags, *values = map(int, line.split())
        conn = values[ntags:]
        if kind == 9:
            tris.append(conn)
        if kind == 11:
            # Gmsh and CalculiX swap the last two midside nodes.
            tets[number] = conn[:8] + conn[8:][::-1]
    supports, forces = set(), defaultdict(float)
    area_mm2 = []
    # Degree-5 triangle rule. Integrate the quadratic shape functions against
    # a uniform pressure on the triangulated annulus, including curved edges.
    gauss = [(1/3, 1/3, .225)]
    for a, b, weight in ((.059715871789770, .470142064105115, .132394152788506),
                         (.797426985353087, .101286507323456, .125939180544827)):
        gauss.extend(((a, b, weight), (b, a, weight), (b, b, weight)))
    for tri in tris:
        xyz = np.array([nodes[n] for n in tri])
        x, y, z = xyz[:3].mean(axis=0)
        if np.allclose(xyz[:, 2], 0, atol=1e-8):
            if min(hypot(x - cx, y - cy) for cx, cy in SUPPORTS) < SUPPORT_RADIUS_MM:
                supports.update(tri)
        if np.allclose(xyz[:, 2], thickness_mm, atol=1e-8) and load_inner_mm < hypot(x, y) < load_outer_mm:
            for r, s, w in gauss:
                t = 1-r-s
                shape = np.array([t*(2*t-1), r*(2*r-1), s*(2*s-1), 4*t*r, 4*r*s, 4*s*t])
                dr = np.array([1-4*t, 4*r-1, 0, 4*(t-r), 4*s, -4*s])
                ds = np.array([1-4*t, 0, 4*s-1, -4*r, 4*r, 4*(t-s)])
                da = np.linalg.norm(np.cross(dr @ xyz, ds @ xyz)) * w / 2
                area_mm2.append(da)
                for n, value in zip(tri, shape, strict=True):
                    forces[n] += value * da
    expected_area_mm2 = pi * (load_outer_mm**2 - load_inner_mm**2)
    if abs(fsum(area_mm2) / expected_area_mm2 - 1) > .005 or not supports or not tets:
        raise ValueError(f"Unresolved footprints: area={fsum(area_mm2)}, supports={len(supports)}, tets={len(tets)}")
    a = min(supports, key=lambda n: np.linalg.norm(nodes[n][:2] - [-230, -285]))
    b = min(supports, key=lambda n: np.linalg.norm(nodes[n][:2] - [230, -285]))
    pressure_MPa = LOAD_N / fsum(forces.values())
    inp = ["*NODE"]
    inp.extend(f"{n},{x:.10g},{y:.10g},{z:.10g}" for n, (x, y, z) in nodes.items())
    inp.append("*ELEMENT,TYPE=C3D10,ELSET=STEEL")
    inp.extend(",".join(map(str, (n, *conn))) for n, conn in tets.items())
    inp += ["*MATERIAL,NAME=STEEL", "*ELASTIC", f"{E_MPA},{POISSON}",
            "*SOLID SECTION,ELSET=STEEL,MATERIAL=STEEL", "*NSET,NSET=SUPPORTS"]
    support_nodes = sorted(supports)
    inp.extend(",".join(map(str, support_nodes[i:i+12])) for i in range(0, len(support_nodes), 12))
    inp += ["*BOUNDARY", "SUPPORTS,3,3", f"{a},1,2", f"{b},2,2", "*STEP", "*STATIC", "*CLOAD"]
    inp.extend(f"{n},3,{-f * pressure_MPa:.12g}" for n, f in sorted(forces.items()))
    inp += ["*NODE FILE", "U", "*NODE PRINT,NSET=SUPPORTS,TOTALS=ONLY", "RF", "*END STEP"]
    (directory / "plate.inp").write_text("\n".join(inp) + "\n", encoding="ascii")
    env = dict(os.environ, OMP_NUM_THREADS="1")
    ccx = subprocess.run([str(TOOLS / "ccx.exe"), "-i", "plate"], cwd=directory,
                         capture_output=True, text=True, env=env, check=True)
    if "Job finished" not in ccx.stdout:
        raise RuntimeError(ccx.stdout + ccx.stderr)
    disp = {}
    active = False
    for line in (directory / "plate.frd").read_text(encoding="ascii").splitlines():
        if line.startswith(" -4") and "DISP" in line:
            active = True
        if active and line.startswith(" -1"):
            disp[int(line[3:13])] = float(line[37:49])
        if active and line.startswith(" -3"):
            break
    if len(disp) != len(nodes):
        raise ValueError(f"{len(disp)} displacements for {len(nodes)} nodes")
    node = max(disp, key=lambda n: abs(disp[n]))
    dat = (directory / "plate.dat").read_text(encoding="ascii")
    forces_match = re.search(r"total force[^\n]*\n\s*([^\n]+)", dat)
    reaction_N = float(forces_match.group(1).split()[-1])
    if not np.isclose(reaction_N, LOAD_N, rtol=1e-5):
        raise ValueError(f"Axial reaction {reaction_N} N for {LOAD_N} N applied")
    return dict(thickness_mm=thickness_mm, mesh_mm=mesh_mm, nodes=len(nodes), load_radii_mm=list(radii_mm),
                C3D10_elements=len(tets), load_area_mm2=fsum(area_mm2),
                contact_pressure_MPa=pressure_MPa, deflection_mm=abs(disp[node]),
                axial_reaction_N=reaction_N, hotspot_xyz_mm=nodes[node].tolist())


def study(thicknesses_mm, sizes_mm, radii_mm):
    rows = []
    with TemporaryDirectory(dir=HERE) as temp:
        for thickness in thicknesses_mm:
            for size in sizes_mm:
                row = solve(thickness, size, Path(temp) / f"t{thickness}_h{size}", radii_mm)
                rows.append(row)
                print(json.dumps(row), flush=True)
    return rows


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--thickness", nargs="+", type=int, default=[155])
    parser.add_argument("--mesh", nargs="+", type=int, default=[32, 22, 15])
    parser.add_argument("--out", default="mesh_results.json")
    parser.add_argument("--load-radii", nargs=2, type=float, default=[LOAD_INNER_RADIUS_MM, LOAD_OUTER_RADIUS_MM])
    args = parser.parse_args()
    rows = study(args.thickness, args.mesh, args.load_radii)
    (HERE / args.out).write_text(json.dumps(rows, indent=2) + "\n", encoding="utf-8")

