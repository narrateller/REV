"""Elastic solid washer check with one-sided frictionless bearing on the plate."""

import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

import numpy as np

from round2 import NUT_OD_MM, WASHER_ID_MM, StressField, plate

TOOLS = plate.front.TOOLS
C_MM = plate.WASHER_CENTER_MM
T_WASHER_MM = plate.WASHER_THICKNESS_MM


def gmsh(directory, name, geometry):
    (directory/f"{name}.geo").write_text(geometry, encoding="utf-8")
    result = subprocess.run([str(TOOLS/"gmsh.exe"), "-3", f"{name}.geo", "-format", "msh2",
                             "-o", f"{name}.msh", "-nt", "1", "-v", "2"], cwd=directory,
                            capture_output=True, text=True, check=True)
    if "Error" in result.stderr:
        raise RuntimeError(result.stderr)
    return plate.read_mesh(directory/f"{name}.msh")


def washer_geometry(mesh_mm):
    return f"""
SetFactory("OpenCASCADE");
Cylinder(1)={{{C_MM},{C_MM},{-T_WASHER_MM},0,0,{T_WASHER_MM},66}};
Cylinder(2)={{{C_MM},{C_MM},{-T_WASHER_MM-1},0,0,{T_WASHER_MM+2},{WASHER_ID_MM/2}}};
washer()=BooleanDifference{{Volume{{1}}; Delete;}}{{Volume{{2}}; Delete;}};
Cylinder(3)={{{C_MM},{C_MM},{-T_WASHER_MM},0,0,{T_WASHER_MM},{NUT_OD_MM/2}}};
split()=BooleanIntersection{{Volume{{3}}; Delete;}}{{Volume{{washer()}};}};
parts()=BooleanFragments{{Volume{{washer()}}; Delete;}}{{Volume{{split()}}; Delete;}};
Mesh.MeshSizeMin={mesh_mm};
Mesh.MeshSizeMax={mesh_mm};
Mesh.ElementOrder=2;
Mesh.SecondOrderLinear=0;
Mesh.MshFileVersion=2.2;
"""


def bearing_faces(nodes, triangles, tets, z_mm, maximum_radius_mm):
    faces = {}
    local_faces = ((0,1,2), (0,1,3), (1,2,3), (0,2,3))
    for element, conn in tets.items():
        for face, local in enumerate(local_faces, 1):
            ids = sorted(conn[i] for i in local)
            if all(abs(nodes[i][2]-z_mm) < 1e-8 for i in ids):
                faces[tuple(ids)] = (element, face)
    selected = []
    for tri in triangles:
        xyz = np.array([nodes[n] for n in tri])
        if np.max(np.abs(xyz[:, 2]-z_mm)) > 1e-8:
            continue
        if np.linalg.norm(xyz[:3, :2].mean(axis=0) - C_MM) < maximum_radius_mm:
            selected.append((faces[tuple(sorted(tri[:3]))], tri))
    if not selected:
        raise ValueError(f"No contact faces at {z_mm} mm")
    return selected


def make_deck(nodes, tets, plate_contact, washer_contact, nut_nodes, load_N, slope_MPa_mm):
    rows = ["*NODE"]
    rows.extend(f"{i},{x:.10g},{y:.10g},{z:.10g}" for i, (x, y, z) in nodes.items())
    rows += plate.deck_mesh(nodes, tets)
    for name, faces in (("SEAT", plate_contact), ("TOP_WASHER", washer_contact)):
        rows.append(f"*SURFACE,NAME={name},TYPE=ELEMENT")
        rows.extend(f"{element},S{side}" for (element,side), _ in faces)
    rows += ["*CONTACT PAIR,INTERACTION=BEARING,TYPE=SURFACE TO SURFACE", "TOP_WASHER,SEAT",
             "*SURFACE INTERACTION,NAME=BEARING", "*SURFACE BEHAVIOR,PRESSURE-OVERCLOSURE=LINEAR",
             str(slope_MPa_mm), "*NSET,NSET=NUT"]
    rows.extend(",".join(map(str,nut_nodes[i:i+10])) for i in range(0,len(nut_nodes),10))
    anchor = min(nut_nodes)
    anchor2 = max(nut_nodes, key=lambda n: abs(nodes[n][0]-nodes[anchor][0]))
    rows += ["*BOUNDARY","X0,1,1","Y0,2,2","NUT,3,3",f"{anchor},1,2",f"{anchor2},2,2",
             "*STEP,INC=100","*STATIC",".20,1.,.00005,.25","*CLOAD"]
    rows.extend(f"{node},3,{force:.11g}" for node, force in sorted(load_N.items()))
    rows += ["*NODE FILE", "U", "*EL FILE", "S", "*CONTACT FILE", "CDIS,CSTR",
             "*NODE PRINT,NSET=NUT,TOTALS=YES","RF",
             "*CONTACT PRINT,MASTER=SEAT,SLAVE=TOP_WASHER","CF,CFN,CFS","*END STEP"]
    return "\n".join(rows)+"\n"


def solve(directory, load, nodes, tets, plate_surface, washer_surface, nut_surface, slope):
    nut_nodes = sorted({n for _, tri in nut_surface for n in tri})
    (directory/"bearing.inp").write_text(make_deck(nodes, tets, plate_surface, washer_surface,
                                                nut_nodes, load, slope), encoding="ascii")
    run = subprocess.run([str(TOOLS/"ccx.exe"), "-i", "bearing"], cwd=directory,
                         capture_output=True, text=True, env=dict(os.environ, OMP_NUM_THREADS="1"))
    (directory/"solver.log").write_text(run.stdout+run.stderr, encoding="utf-8")
    if run.returncode or "*ERROR" in run.stdout or "Job finished" not in run.stdout:
        raise RuntimeError(run.stdout[-5000:]+run.stderr[-2000:])
    disp, stress = plate.read_frd(directory/"bearing.frd", nodes)
    blocks = {}
    active = None
    with (directory/"bearing.frd").open(encoding="ascii") as stream:
        for line in stream:
            if line.startswith(" -4"):
                label = line[4:13].strip()
                if label not in ("DISP","STRESS"):
                    active = blocks[label] = []
            if active is not None and line.startswith(" -1"):
                active.append([float(line[j:j+12]) for j in range(13, len(line.rstrip()), 12)])
            if line.startswith(" -3"):
                active = None
    washer_top = {n for _, tri in washer_surface for n in tri}
    return dict(nut_surface_Szz_extrema_MPa=[min(stress[n][2] for n in nut_nodes),
                                              max(stress[n][2] for n in nut_nodes)],
                washer_top_Szz_extrema_MPa=[min(stress[n][2] for n in washer_top),
                                              max(stress[n][2] for n in washer_top)],
                frd_contact={name:dict(count=len(values), column_max=np.max(values,axis=0).tolist(),
                                       column_min=np.min(values,axis=0).tolist())
                             for name,values in blocks.items() if values}), disp, stress


def main():
    directory = Path(sys.argv[1])
    directory.mkdir(exist_ok=True)
    t = 205
    plate_nodes, plate_tri, plate_tets = gmsh(directory, "plate", plate.geometry(t, 22, 22))
    washer_nodes, washer_tri, washer_tets = gmsh(directory, "washer", washer_geometry(6))
    node_offset, elem_offset = max(plate_nodes), max(plate_tets)
    w_nodes = {i+node_offset: v for i, v in washer_nodes.items()}
    w_tri = [[i+node_offset for i in tri] for tri in washer_tri]
    w_tets = {i+elem_offset: [n+node_offset for n in tet] for i,tet in washer_tets.items()}
    plate_surface = bearing_faces(plate_nodes, plate_tri, plate_tets, 0., 66.)
    washer_surface = bearing_faces(w_nodes, w_tri, w_tets, 0., 66.)
    nut_surface = bearing_faces(w_nodes, w_tri, w_tets, -T_WASHER_MM, NUT_OD_MM/2)
    _, sleeve, collar, _ = plate.boundary_loads(plate_nodes, plate_tri, t)
    preload = plate.ASSEMBLY_PRELOAD_N
    flanged = plate.DRIVE_PROOF_N/4
    sleeve_prev = preload - (1-plate.COLUMN_LOAD_FRACTION)*flanged
    def load(values, force):
        area = sum(values.values())
        return {node:-force*w/area for node,w in values.items()}
    results = {}
    only_case = sys.argv[2] if len(sys.argv)>2 else None
    for case, values in (("assembly", load(sleeve,preload)),
                         ("proof", load(sleeve,sleeve_prev)|load(collar,flanged))):
        if only_case is not None and case != only_case:
            continue
        work = directory/case
        work.mkdir(exist_ok=True)
        results[case], _, _ = solve(work, values, plate_nodes|w_nodes, plate_tets|w_tets,
                                    plate_surface, washer_surface, nut_surface, 1e6)
        (directory/"solid_washer.json").write_text(json.dumps(results,indent=2)+"\n", encoding="utf-8")
        print(case, results[case], flush=True)


if __name__ == "__main__":
    main()

