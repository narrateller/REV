"""Local axisymmetric M72 seating sensitivity. N/mm/MPa, concentric load transfer."""

import argparse
import json
from math import pi
import os
from pathlib import Path
import re
from subprocess import run
from tempfile import TemporaryDirectory

import numpy as np

from contact import MU, PHI, PRELOAD_N, read_states
from plates import PROOF_FORCE_N, WORK_FORCE_N, fatigue_margin, plate, round2, technological_size_factor


GEOMETRY = {
    "PLATE": [(43,0),(90,0),(90,155),(66,155),(41,155),(41,2)],
    "WASHER": [(41,-25),(54.5,-25),(85,-25),(85,-2),(83,0),(43,0),(41,0)],
    "NUT": [(36,-75),(54.5,-75),(54.5,-25),(41,-25),(36,-25)],
}
EDGES = ((0,1),(1,2),(2,0))
STABILIZER_N_MM = 5.


def mesh_part(directory, name, size_mm, node_offset, element_offset):
    points = GEOMETRY[name]
    count = len(points)
    rows = [f"Point({i}) = {{{r},{z},0,{size_mm}}};" for i,(r,z) in enumerate(points,1)]
    rows.extend(f"Line({i}) = {{{i},{i%count+1}}};" for i in range(1,count+1))
    rows.extend((f"Curve Loop(1) = {{{','.join(str(i) for i in range(1,count+1))}}};", "Plane Surface(1) = {1};",
                 "Mesh.ElementOrder=2; Mesh.SecondOrderLinear=1; Mesh.RandomSeed=1; General.NumThreads=1;"))
    (directory/f"{name}.geo").write_text("\n".join(rows), encoding="ascii")
    cmd = [str(plate.front.TOOLS/"gmsh.exe"), "-2", f"{name}.geo", "-format", "msh2", "-o", f"{name}.msh", "-nt", "1", "-v", "2"]
    gmsh = run(cmd, cwd=directory, capture_output=True, text=True, check=True)
    if "Error" in gmsh.stderr:
        raise RuntimeError(gmsh.stderr)
    msh = (directory/f"{name}.msh").read_text(encoding="ascii")
    nodes = {}
    for row in msh.split("$Nodes\n")[1].split("$EndNodes")[0].splitlines()[1:]:
        index,r,z,_ = row.split()
        nodes[int(index)+node_offset] = (float(r),float(z))
    elements = {}
    for row in msh.split("$Elements\n")[1].split("$EndElements")[0].splitlines()[1:]:
        number,kind,ntags,*tail = map(int,row.split())
        if kind == 9:
            elements[number+element_offset] = [n+node_offset for n in tail[ntags:]]
    return nodes,elements


def surface(rows,name,body,z_mm,r_span):
    nodes,elements = body
    found = {i:[] for i in range(1,4)}
    for number,conn in elements.items():
        for i,(v1,v2) in enumerate(EDGES,1):
            r1,z1 = nodes[conn[v1]]
            r2,z2 = nodes[conn[v2]]
            if max(abs(z1-z_mm),abs(z2-z_mm)) < 1e-8 and r_span[0] <= (r1+r2)/2 <= r_span[1]:
                found[i].append(number)
    if not any(found.values()):
        raise ValueError(f"Empty axisymmetric surface {name}")
    cards = []
    for side,ids in found.items():
        if ids:
            tag = f"{name}{side}"
            cards.append((tag,side))
            rows.append(f"*ELSET,ELSET={tag}")
            rows.extend(",".join(map(str,ids[i:i+12])) for i in range(0,len(ids),12))
    rows.append(f"*SURFACE,TYPE=ELEMENT,NAME={name}")
    rows.extend(f"{tag},S{side}" for tag,side in cards)
    return cards


def solve(directory,h_mm):
    bodies = {}
    node_offset = element_offset = 0
    for name in GEOMETRY:
        body = mesh_part(directory,name,h_mm,node_offset,element_offset)
        bodies[name] = body
        node_offset,element_offset = max(body[0]),max(body[1])
    nodes = {n: point for xyz,_ in bodies.values() for n,point in xyz.items()}
    tets = {i: conn for _,elements in bodies.values() for i,conn in elements.items()}
    stabilizers = [max(bodies[name][0], key=lambda n: bodies[name][0][n][0]) for name in ("PLATE","WASHER")]
    ground = {n: max(nodes)+i for i,n in enumerate(stabilizers,1)}
    rows = ["*NODE"] + [f"{n},{r:.12g},{z:.12g},0." for n,(r,z) in nodes.items()]
    rows.extend(f"{g},{nodes[n][0]:.10g},{nodes[n][1]+1:.10g},0." for n,g in ground.items())
    rows.append("*ELEMENT,TYPE=CAX6,ELSET=STEEL")
    rows.extend(",".join(map(str,(i,*conn))) for i,conn in tets.items())
    rows.extend(("*MATERIAL,NAME=STEEL","*ELASTIC","210000,.3","*SOLID SECTION,ELSET=STEEL,MATERIAL=STEEL"))
    rows.append("*ELEMENT,TYPE=SPRINGA,ELSET=STABILIZERS")
    rows.extend(f"{i},{n},{g}" for i,(n,g) in enumerate(ground.items(),max(tets)+1))
    rows.extend(("*SPRING,ELSET=STABILIZERS","",f"{STABILIZER_N_MM:.2f}"))
    p = bodies["PLATE"]
    w = bodies["WASHER"]
    nut = bodies["NUT"]
    for name,part,z_mm,r in (("POUT",p,0,(43,90)), ("WPLATE",w,0,(43,83)),
                             ("WNUT",w,-25,(41,85)), ("NWASHER",nut,-25,(41,54.5))):
        surface(rows,name,part,z_mm,r)
    sleeve = surface(rows,"SLEEVE",p,155,(41,66))
    load = surface(rows,"OUTER",p,155,(66,90))
    support = [n for n,(_,z) in nut[0].items() if abs(z+75) < 1e-8]
    rows.append("*NSET,NSET=NUTSUP")
    rows.extend(",".join(map(str,support[i:i+12])) for i in range(0,len(support),12))
    pair = "*CONTACT PAIR,INTERACTION=PRESS,TYPE=NODE TO SURFACE,SMALL SLIDING,ADJUST=.0001"
    rows.extend(("*SURFACE INTERACTION,NAME=PRESS", "*SURFACE BEHAVIOR,PRESSURE-OVERCLOSURE=LINEAR", "100000.,.01",
                 "*FRICTION",f"{MU},10000.",pair,"WPLATE,POUT",pair,"NWASHER,WNUT", "*BOUNDARY","NUTSUP,2,2"))
    rows.extend(f"{g},1,3" for g in ground.values())
    applied_N = []
    for force_N in (0.,WORK_FORCE_N,PROOF_FORCE_N):
        clamp_N = PRELOAD_N-(1-PHI)*force_N/4
        applied_N.append(clamp_N+force_N/4)
        rows.extend(("*STEP,INC=80","*STATIC",".25,1,1e-4,1","*DLOAD,OP=NEW"))
        for group,pressure_MPa in ((sleeve,clamp_N/(pi*(66**2-41**2))), (load,force_N/(4*pi*(90**2-66**2)))):
            rows.extend(f"{tag},P{side},{pressure_MPa:.12g}" for tag,side in group)
        rows.extend(("*NODE FILE,FREQUENCY=999,OUTPUT=2D","U", "*EL FILE,FREQUENCY=999","S", "*NODE PRINT,NSET=NUTSUP,TOTALS=ONLY,FREQUENCY=999","RF","*END STEP"))
    (directory/"seat.inp").write_text("\n".join(rows)+"\n",encoding="ascii")
    result = run([str(plate.front.TOOLS/"ccx.exe"),"-i","seat"],cwd=directory,capture_output=True,text=True,
                 env=dict(os.environ,OMP_NUM_THREADS="1"),timeout=600)
    if result.returncode or "Job finished" not in result.stdout or "*ERROR" in result.stdout:
        raise ValueError(result.stdout[-6400:]+result.stderr)
    states = read_states(directory/"seat.frd",nodes)
    reactions_N = [float(v.split()[1]) for v in re.findall(r"total force[^\n]*\n\s*([^\n]+)",
                  (directory/"seat.dat").read_text(encoding="ascii"))]
    # CalculiX expands an axisymmetric element into a 2° sector.
    if len(reactions_N)!=3 or not np.allclose(reactions_N,np.array(applied_N)/180,rtol=.002):
        raise ValueError(f"Axisymmetric reaction check: {reactions_N} versus {applied_N}")
    stabilization_N = [STABILIZER_N_MM*sum(abs(s["DISP"][n][1]) for n in stabilizers) for s in states]
    if any(n > .001*f for n,f in zip(stabilization_N,reactions_N,strict=True)):
        raise ValueError(f"Axisymmetric stabilization forces exceed 0.1%: {stabilization_N}")
    ids = [n for n,(r,z) in p[0].items() if 41 <= r < 89 and z <= 22]
    tensors = np.stack([plate.tensor(state["STRESS"],ids) for state in states[:2]],axis=1)
    amplitude = round2.mises((tensors[:,1]-tensors[:,0])/2)
    return dict(mesh_mm=h_mm, reference="Concentric annulus to r=90 mm; global bending and camera geometry omitted",
                friction=MU, reactions_N=reactions_N, stabilization_N=stabilization_N,
                reaction_sector_scale=reactions_N[0]/applied_N[0],
                fatigue_Rm450=fatigue_margin(tensors,450,technological_size_factor(155)),
                fatigue_Rm430=fatigue_margin(tensors,430,technological_size_factor(155)),
                peak_amplitude_MPa=float(amplitude.max()), peak_rz_mm=nodes[ids[int(np.argmax(amplitude))]])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out",type=Path,required=True)
    args = parser.parse_args()
    rows = []
    with TemporaryDirectory(prefix="rev-t24a-axisym-") as scratch:
        for mesh_mm in (8,6,5):
            directory = Path(scratch)/str(mesh_mm)
            directory.mkdir()
            rows.append(solve(directory,mesh_mm))
            args.out.write_text(json.dumps(rows,indent=2,allow_nan=False)+"\n",encoding="utf-8")


if __name__ == "__main__":
    main()
