"""T-2.2 joint method applied to the oblique MA and dry rim pockets."""
import argparse
import hashlib
import json
import os
from math import cos, pi, sin
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
CALC = Path(os.environ["REV_T22_INPUT_ROOT"])/"calc" if "REV_T22_INPUT_ROOT" in os.environ else HERE.parents[1]
sys.path.insert(0, str(CALC / "T-1.7b"))

import numpy as np
from scipy.spatial import cKDTree
import yaml

sys.path.insert(0, str(HERE.parent))
from geometry import candidate_geo, screen, with_dry_flutes
import cap_pressure as old_cap
from frame_analytic import E_MPa, RHO_kg_mm3, STUD_HOLE_RADIUS_mm
from frame_fea import (BIN, fkm_parameters, mises, normal_gradient, notch_support, patch_loads,
                       plane_triangles, quadrature, read_mesh, results_frd, ring, run_tool,
                       stress_tensors, surface_normals, write_json, write_mesh_include)

INPUTS = yaml.safe_load((HERE.parent / "sources.yaml").read_bytes())["screen_inputs"]
COVER = yaml.safe_load((CALC.parent / "design/main_cylinder_rear.t22.yaml").read_bytes())["cover"]
MA = screen(INPUTS["ma_channels"], COVER, INPUTS)
POCKET = INPUTS["dry_pockets"]
ROUND_2 = True
CASE = "recessed_taps"
SECTOR_COUNT = 16
SECTOR_ANGLE_RAD = 2*pi/SECTOR_COUNT
MESH_SIZES_MM = ((24., 3.5), (20., 2.4), (17., 1.85))
VALVE_PRELOAD_EACH_N = 172500.
PREFILL_R_MM, SEAL_R_MM = 62., 94.
TAP_R_MM, TAP_DEPTH_MM = 12., 55.
VALVE_PHI = 0.31
STUD_POSITIONS = [(225*cos(pi/16+i*pi/8),225*sin(pi/16+i*pi/8)) for i in range(16)]
STUD_AS_MM2 = pi/4*(36.-0.938194*4.)**2
STUD_EFFECTIVE_MM = 398.+105.+144.
STUD_K_N_MM = 16*E_MPa*STUD_AS_MM2/STUD_EFFECTIVE_MM
BARREL_K_N_MM = E_MPa*pi/4*(352.**2-280.**2)/398.
SLOPE = (MA["rear_r_mm"]-MA["front_r_mm"])/COVER["thickness_mm"]


def ma_axis_distance(xyz):
    return np.hypot((xyz[..., 0]-MA["front_r_mm"]-SLOPE*xyz[..., 2])
                    / np.hypot(1, SLOPE), xyz[..., 1])


def geometry(level, thick_mm, blend_mm):
    reference = CALC / "T-2.2/cap_fea/r2_s16_ma8_recessed_taps_t144_r1.2_3.geo"
    full = with_dry_flutes(candidate_geo(reference.read_text(encoding="utf-8"), MA, thick_mm,
                                          blend_mm), POCKET, COVER)
    sector = reference.read_text(encoding="utf-8").split("Point(4170)", 1)[1]
    sector = ("Point(4170)" + sector.split("Field[1]", 1)[0]).replace("Volume{cap[]}", "Volume{dry_cap[]}")
    far, near = MESH_SIZES_MM[level]
    sector = re.sub(r"Mesh.MeshSizeMax=[\d.]+", f"Mesh.MeshSizeMax={far}", sector)
    sector = sector.replace("Mesh.MeshSizeFromCurvature=10", "Mesh.MeshSizeFromCurvature=12")
    radius = "Sqrt(x*x+y*y)"
    ma = f"Abs(Sqrt(((x-{MA['front_r_mm']}-{SLOPE}*z)/{np.hypot(1,SLOPE)})^2+y*y)-{MA['d_mm']/2})"
    c = POCKET["center_r_mm"]
    d = POCKET["cutter_r_mm"]
    floor = POCKET["floor_z_mm"]
    a, b = c*cos(SECTOR_ANGLE_RAD), c*sin(SECTOR_ANGLE_RAD)
    scallops = (f"Max(Min(Abs(Sqrt((x-{c})^2+y*y)-{d}),"
                f"Abs(Sqrt((x-{a})^2+(y-{b})^2)-{d})),Abs(z-{floor+4})/3)")
    dist = f"Min(Min({ma},Max(Abs({radius}-120),{thick_mm}-z)),{scallops})"
    field = f'Field[1] = MathEval; Field[1].F = "{near}+({far}-{near})*Min(1,Max(0,({dist}-4)/16))"; Background Field = 1;'
    return full + sector + field + "\n"


def face_weights(coords, faces, z_mm, mask):
    return patch_loads(coords,plane_triangles(coords,faces,2,z_mm),mask,"cover patch")[0]


def symmetry_normals():
    return np.array([[0.,1.],[-sin(SECTOR_ANGLE_RAD),cos(SECTOR_ANGLE_RAD)]])


def physical_face_ids(coords, faces):
    distances_mm = coords[faces[:,:3],:2] @ symmetry_normals().T
    return ~((abs(distances_mm)<1e-5).all(axis=1).any(axis=1))


def pressure_load(coords, faces, normals, thick_mm):
    xyz = coords[faces]
    z = xyz[:,:,2]
    radius = np.linalg.norm(xyz[:,:,:2],axis=2)
    is_front = (abs(z)<1e-5).all(axis=1)
    is_rear = (abs(z-thick_mm)<1e-5).all(axis=1)
    is_flat = is_front | is_rear
    is_outer = (radius>259.9).all(axis=1)
    is_sym = ~physical_face_ids(coords,faces)
    normal = np.cross(xyz[:,1]-xyz[:,0], xyz[:,2]-xyz[:,0])
    nodal_direction = normals[faces].sum(axis=1)
    sign = np.where(np.einsum("ij,ij->i", normal, nodal_direction)<0., -1., 1.)
    normal *= (sign/np.maximum(np.linalg.norm(normal,axis=1),1e-20))[:,None]
    load_N_MPa = np.zeros_like(coords)
    for shape, centers, area_mm2 in quadrature(xyz):
        r = np.linalg.norm(centers[:,:2],axis=1)
        ma = abs(ma_axis_distance(centers) - MA["d_mm"]/2) < 2.1
        wet = (is_front & (r<=140.)) | (is_rear & (r<=SEAL_R_MM))
        wet |= (~is_flat & ~is_outer & ~is_sym & ((r<=PREFILL_R_MM+4.001) | ma))
        traction = -(area_mm2*wet)[:,None]*normal
        np.add.at(load_N_MPa, faces.ravel(), (traction[:,None,:]*shape[None,:,None]).reshape(-1,3))
    return load_N_MPa


def positive_patch_weights(weights):
    # A Winkler spring coefficient must be nonnegative. Positive consistent
    # quadratic load weights give a lumped nodal representation of stiffness.
    values = np.maximum(weights,0.)
    return values/values.sum()


def joint(coords, faces, normals, thick_mm):
    bore_N_MPa = pressure_load(coords, faces, normals, thick_mm)
    hydrostatic_N_MPa = pi*140.**2/SECTOR_COUNT
    valve_N_MPa = pi*SEAL_R_MM**2/SECTOR_COUNT
    # B port pressure thrust closes through ZSF. Keep and report the raw
    # integrated resultant before reconciling projected area quadrature.
    # Local projected outlet thrust transferred by an idealized MA mounting ring.
    # The blocked-flow envelope here has the bore's projected area. A block with
    # larger loaded seal footprint, bolts or asymmetric load transfer needs a joint model.
    ma_projection_mm2 = pi*MA["d_mm"]**2/4*np.hypot(1,SLOPE)*MA["n"]/SECTOR_COUNT
    ma_support = face_weights(coords, faces, thick_mm,
                              lambda x,y:ring(x,y,MA["rear_r_mm"],0.,21.,26.,1.))
    bore_N_MPa[:,2] += ma_projection_mm2*ma_support
    pressure_integral_error = (bore_N_MPa[:,2].sum()+valve_N_MPa-hydrostatic_N_MPa)/hydrostatic_N_MPa
    correction_N_MPa = hydrostatic_N_MPa - valve_N_MPa - bore_N_MPa[:,2].sum()
    barrel = face_weights(coords,faces,0.,lambda x,y:ring(x,y,0.,0.,141.,175.,3.))
    studs = face_weights(coords,faces,thick_mm,lambda x,y:sum(
        ring(x,y,a,b,STUD_HOLE_RADIUS_mm,33.,2.) for a,b in STUD_POSITIONS))
    def valve_seat(x,y):
        if CASE == "paired":
            return ring(x,y,0.,0.,70.,104.,2.)
        mount = ring(x,y,0.,0.,max(70., SEAL_R_MM),146.,2.)
        cone = sum(ring(x,y,a,b,12.,34.,3.) for a,b in old_cap.VALVE_TAPS)
        return mount * (0.4 + 0.6*cone)
    valve = face_weights(coords,faces,thick_mm,valve_seat)
    # Idealized tap traction spread over the first loaded threads.
    # Integrate the half tap at the oblique symmetry plane.
    taps = np.zeros(len(coords))
    tap_positions = [(a,b) for a,b in old_cap.VALVE_TAPS
                     if b >= -1e-8 and (-a*sin(SECTOR_ANGLE_RAD)+b*cos(SECTOR_ANGLE_RAD)) <= 1e-8]
    for a,b in tap_positions:
        xyz = coords[faces]
        radius = np.linalg.norm(xyz[:,:,:2]-[a,b],axis=2)
        selected = faces[(np.max(abs(radius[:,:3]-TAP_R_MM),axis=1)<0.12)
                         & (xyz[:,:,2].mean(axis=1)<thick_mm-5)
                         & (xyz[:,:,2].mean(axis=1)>thick_mm-36)]
        local = np.zeros(len(coords))
        for shape, centers, da in quadrature(coords[selected]):
            depth_mm = thick_mm-centers[:,2]
            weights = np.ones(len(selected))
            if CASE == "recessed_taps":
                weights = np.clip((depth_mm-10)/7,0,1)*np.clip((36-depth_mm)/8,0,1)
            np.add.at(local, selected.ravel(), ((da*weights)[:,None]*shape[None,:]).ravel())
        if local.sum() <= 0:
            raise RuntimeError(f"No active tap faces at {(a,b)} mm")
        taps += local/local.sum()/len(tap_positions)
    assert np.isclose(taps.sum(),1.)
    bore_N_MPa[:,2] += correction_N_MPa*valve
    bore_N_MPa[:,2] += valve_N_MPa*(VALVE_PHI*taps+(1-VALVE_PHI)*valve)
    return bore_N_MPa, barrel, studs, valve, taps, pressure_integral_error


def symmetry_layout(coords, active):
    distances_mm = coords[active,:2] @ symmetry_normals().T
    return tuple(active[abs(distances_mm[:,i])<1e-5] for i in range(2))


def case_deck(path, sym_nodes, stiffness_N_mm, forces_N):
    lines = ["*HEADING","T-2.2 separate CY-MAIN rear cap, N mm MPa","*INCLUDE,INPUT=cap_mesh.inp"]
    for name,tags in zip(("SYM_START","SYM_END"),sym_nodes):
        lines += [f"*NSET,NSET={name}"]
        lines += [",".join(map(str,tags[i:i+16])) for i in range(0,len(tags),16)]
    start_nodes, end_nodes = sym_nodes
    assert len(start_nodes) and len(end_nodes) and not set(start_nodes).intersection(end_nodes)
    if ROUND_2:
        # The first DOF listed is eliminated. Leave in-plane radial and axial
        # displacement free, including at the through-hole and ZSF half tap.
        sy = cos(SECTOR_ANGLE_RAD)
        sx = -sin(SECTOR_ANGLE_RAD)
        for node in end_nodes:
            lines += ["*EQUATION","2",f"{node},2,{sy:.14g},{node},1,{sx:.14g}"]
    lines += ["*MATERIAL,NAME=FORGED","*ELASTIC","210000.,0.3",
              "*SOLID SECTION,ELSET=TRAVERSE,MATERIAL=FORGED"]
    # Group approximately equal stiffness to keep a small deck.
    existing = path.parent/"cap_mesh.inp"
    total_tets = sum(1 for line in existing.open(encoding="ascii") if line.count(",")==10)
    rounded = np.round(stiffness_N_mm,1)
    for i,k_N_mm in enumerate(np.unique(rounded[rounded>0.]),1):
        nodes = np.flatnonzero(rounded==k_N_mm)
        name = f"ELASTIC_{i}"
        lines += [f"*ELEMENT,TYPE=SPRING1,ELSET={name}"]
        for node in nodes:
            total_tets += 1
            lines.append(f"{total_tets},{node}")
        lines += [f"*SPRING,ELSET={name}","3",f"{k_N_mm:.1f}"]
    lines += ["*BOUNDARY","SYM_START,2,2"]
    if not ROUND_2:
        lines += ["SYM_END,1,1"]
    lines += ["*STEP","*STATIC","*CLOAD"]
    for node,axis in zip(*np.nonzero(abs(forces_N)>1e-10)):
        lines.append(f"{node},{axis+1},{forces_N[node,axis]:.12g}")
    lines += ["*NODE FILE,GLOBAL=YES","U,RF","*EL FILE","S","*END STEP"]
    path.write_text("\n".join(lines)+"\n",encoding="ascii",newline="\n")
    return rounded


def control_zones(coords, active, thick_mm):
    radial = np.linalg.norm(coords[:,:2],axis=1)
    z_mm = coords[:,2]
    r, z = radial[active], z_mm[active]
    near_ma = abs(ma_axis_distance(coords[active])-MA["d_mm"]/2) < 6.
    return {
        "global": active,
        "T22_MA_junction_region": active[(r<74)&(abs(z-51)<30)],
        "T22_MA_stud_ligament_region": active[(r>195)&(abs(z-51)<30)],
        "ZSF_taps": active[(abs(r-120)<18)&(z>thick_mm-TAP_DEPTH_MM-3)],
        "MA_A_blend": active[near_ma & (z<7.)],
        "MA_rear_blend": active[near_ma & (z>thick_mm-7.)],
        "MA_bore": active[near_ma & (z>=7.) & (z<=thick_mm-7.)],
        "rim_pocket_roots": active[(r>230.) & (abs(z-POCKET["floor_z_mm"]-4.)<10.)],
    }


def interior_probes(coords, tets, fields):
    """Recover nodal stress at fixed interior positions on straight C3D10 elements."""
    points_mm = {
        "ZSF_loaded_wall": (99.9, 38.9, 131.1),
        "ZSF_recess": (98.3, 40.1, 135.0),
        "MA_stud_ligament": (218.0, 23.0, 51.5),
        "MA_junction": (63.5, 2.0, 74.5),
        "MA_A_near_blend": (124.0, 3.0, 0.8),
        "MA_rear_near_blend": (144.5, 2.0, 143.0),
        "rim_pocket_near_root": (240.0, 3.0, 61.0),
    }
    vertices = coords[tets[:, :4]]
    index = cKDTree(vertices.mean(axis=1))
    result = {}
    for name, xyz_mm in points_mm.items():
        _, candidates = index.query(xyz_mm, k=96)
        v = vertices[candidates]
        local = np.linalg.solve(
            (v[:, 1:] - v[:, :1]).transpose(0, 2, 1),
            (xyz_mm - v[:, 0])[..., None],
        )[..., 0]
        bary = np.column_stack((1 - local.sum(axis=1), local))
        i = np.argmax(bary.min(axis=1))
        if bary[i].min() < -1e-8:
            result[name] = {"xyz_mm": xyz_mm, "status": "OUTSIDE_MESH"}
            continue
        l = bary[i]
        shape = np.concatenate((l*(2*l-1), [4*l[a]*l[b] for a,b in
                              ((0,1),(1,2),(2,0),(0,3),(1,3),(2,3))]))
        nodes = tets[candidates[i]]
        zero, relief, cyclic, unclamped = (shape @ fields[key][nodes]
                                           for key in ("zero", "relief", "cyclic", "unclamped"))
        result[name] = dict(
            xyz_mm=xyz_mm,
            peak_VM_MPa=float(max(mises(zero[None, :])[0], mises(relief[None, :])[0])),
            cyclic_range_VM_MPa=float(mises((cyclic-zero)[None, :])[0]),
            unclamped_VM_MPa=float(mises(unclamped[None, :])[0]),
        )
    return result


def solve(level, thick_mm, radius_mm):
    stem = f"oblique_fluted_{level}"
    summary_path = HERE/(stem+".json")
    with TemporaryDirectory(prefix="t22_cap_",dir=HERE.parent) as scratch:
        folder = Path(scratch)
        geo = folder/(stem+".geo")
        geo.write_text(geometry(level, thick_mm, radius_mm),encoding="ascii")
        (HERE/geo.name).write_bytes(geo.read_bytes())
        mesh = geo.with_suffix(".msh")
        print(stem, "meshing", flush=True)
        log = run_tool([BIN/"gmsh.exe",geo.name,"-3","-order","2","-format","msh2","-o",mesh.name,
                        "-nt","1","-nopopup"],folder,marker="Done writing")
        volume_mm3 = float(re.search(r"^VOL ([\d.eE+-]+)$",log,re.MULTILINE)[1])
        if not all(key in log for key in ("MA_EDGE_COUNT 16", "FINISHED_COUNT 1", "FLUTE_EDGE_COUNT 16")):
            raise RuntimeError("MA and pocket blends did not select all expected edges")
        mesh_digest = hashlib.sha256(mesh.read_bytes()).hexdigest()
        coords,tets,active,faces = read_mesh(mesh)
        normals = surface_normals(coords,tets,faces[physical_face_ids(coords,faces)] if ROUND_2 else faces)
        write_mesh_include(folder/"cap_mesh.inp",coords,tets,active)
        f, barrel, studs, valve, taps, pressure_error = joint(coords,faces,normals,thick_mm)
        stud_springs = STUD_K_N_MM/SECTOR_COUNT*positive_patch_weights(studs)
        barrel_springs = BARREL_K_N_MM/SECTOR_COUNT*positive_patch_weights(barrel)
        f_preload = np.zeros_like(coords)
        barrel_preload_N = old_cap.CYLINDER_PRELOAD_N/SECTOR_COUNT
        valve_preload_N = 8*VALVE_PRELOAD_EACH_N/SECTOR_COUNT
        f_preload[:,2] = barrel_preload_N*(barrel-studs)+valve_preload_N*(taps-valve)
        # Preloaded contact is linearized closed at the barrel. The no-preload
        # branch models a lifted barrel/cover seat and no ZSF prestress.
        cases = (("zero",0.,True),("relief",31.5,True),("cyclic",30.,True),("unclamped",31.5,False))
        sym_nodes = symmetry_layout(coords,active)
        sym_normals = symmetry_normals()
        responses = {}
        balance = {}
        for name,p_MPa,preloaded in cases:
            path = folder/f"{stem}_{name}.inp"
            springs = stud_springs+barrel_springs if preloaded else stud_springs
            load = f*p_MPa + f_preload*preloaded
            if not preloaded:
                # An unpreloaded ZSF interface carries no unloading reaction
                # on the seat. Transfer the complete pressure thrust to taps.
                load[:,2] += p_MPa*pi*SEAL_R_MM**2/SECTOR_COUNT*(1-VALVE_PHI)*(taps-valve)
            solver_load_N = load.copy()
            for nodes,normal in zip(sym_nodes,sym_normals):
                tangential_N = solver_load_N[nodes,:2]@normal
                solver_load_N[nodes,:2] -= tangential_N[:,None]*normal
            springs = case_deck(path,sym_nodes,springs,solver_load_N)
            print(stem, name, len(tets), flush=True)
            run_tool([BIN/"ccx.exe","-i",path.stem],folder,marker="Job finished")
            response = results_frd(path.with_suffix(".frd"),len(coords))
            spring_reactions_N = -springs*response["DISP"][:,2]
            reactions_xy_N = np.zeros(2)
            for nodes,normal in zip(sym_nodes,sym_normals):
                reactions_xy_N += normal*np.sum(response["FORC"][nodes,:2]@normal)
            reactions_N = np.append(reactions_xy_N,spring_reactions_N.sum())
            residual_N = np.linalg.norm(reactions_N+solver_load_N.sum(axis=0))
            balance[name] = dict(applied_axial_N=float(load[:,2].sum()),
                                 elastic_reaction_axial_N=float(spring_reactions_N.sum()),
                                 solver_applied_force_N=solver_load_N.sum(axis=0).tolist(),
                                 solver_reactions_N=reactions_N.tolist(),
                                 residual_fraction=float(residual_N/(31.5*pi*140**2/SECTOR_COUNT)))
            responses[name] = response
    zones = control_zones(coords,active,thick_mm)

    zero = responses["zero"]["STRESS"]
    relief = responses["relief"]["STRESS"]
    cyclic = responses["cyclic"]["STRESS"]
    unclamped = responses["unclamped"]["STRESS"]
    cyclic_delta = cyclic-zero
    static_vm = np.maximum(mises(zero),mises(relief))
    static_unclamped_vm = mises(unclamped)
    rp_MPa, rm_MPa = (650., 850.) if ROUND_2 else (500., 750.)
    live_factor, factored_MPa = old_cap.elastic_proof(zero, relief, rp_MPa)
    stress_range_vm = mises(cyclic_delta)
    max_principal_MPa = np.linalg.eigvalsh(stress_tensors(cyclic_delta))
    gradient = normal_gradient(coords,tets,normals,np.abs(max_principal_MPa).max(axis=1))
    n_sigma = notch_support(gradient,rm_MPa,False)
    allow, kR, jG, M = fkm_parameters(rm_MPa,6.3,False,forging=True)
    mean_MPa = np.maximum(0.,np.linalg.eigvalsh(stress_tensors((cyclic+zero)/2))[:,-1])
    util = (stress_range_vm/2 + M*mean_MPa)/(allow*n_sigma)
    rows = {}
    for name,ids in zones.items():
        i = ids[np.argmax(static_vm[ids])]
        j = ids[np.argmax(util[ids])]
        rows[name] = dict(static_yield_factor=float(rp_MPa/static_vm[i]),
                          static_VM_MPa=float(static_vm[i]), static_xyz_mm=coords[i].tolist(),
                          fixed_preload_load_to_yield_factor=float(np.min(live_factor[ids])),
                          factored_with_preload_VM_MPa=float(np.max(factored_MPa[ids])),
                          static_yield_factor_without_preload=float(rp_MPa/max(static_unclamped_vm[ids])),
                          fkm_factor=float(1/util[j]), fkm_xyz_mm=coords[j].tolist(),
                          stress_range_VM_MPa=float(stress_range_vm[j]), fkm_G_per_mm=float(gradient[j]),
                          fkm_n_sigma=float(n_sigma[j]))
        if ROUND_2:
            table_live, _ = old_cap.elastic_proof(zero[ids], relief[ids], 600.)
            rows[name].update(
                static_yield_factor_Rp600=float(600./static_vm[i]),
                fixed_preload_load_to_yield_factor_Rp600=float(table_live.min()),
                static_without_preload_Rp600=float(600./max(static_unclamped_vm[ids])),
                unclamped_VM_MPa=float(max(static_unclamped_vm[ids])),
                fkm_mean_MPa=float(mean_MPa[j]),
            )
    displacement_z = responses["relief"]["DISP"][:,2]-responses["zero"]["DISP"][:,2]
    barrel_comp_N = barrel_preload_N*positive_patch_weights(barrel)-barrel_springs*displacement_z
    min_barrel_comp_N = barrel_comp_N[barrel_springs>0].min()
    out = dict(status="DIAGNOSTIC", layout=CASE, mesh_level=level, nodes=len(active), elements=len(tets),
               cap_thickness_mm=thick_mm, MA_count=MA["n"], MA_ID_mm=MA["d_mm"], MA_blend_mm=radius_mm,
               projected_pressure_resultant_error_fraction=float(pressure_error), mass_kg=volume_mm3*RHO_kg_mm3,
               mass_scope="finished cover with all bolt, pressure and dry pockets", mesh_sha256=mesh_digest, modelled_valve_preload_each_N=VALVE_PRELOAD_EACH_N,
               minimum_barrel_nodal_contact_at_315_bar_N=float(min_barrel_comp_N),
               barrel_nodes_open_in_linear_solution=int(np.count_nonzero(barrel_comp_N<0)),
               balances=balance,
               fkm=dict(Rp02_MPa=rp_MPa,Rm_MPa=rm_MPa,kR=kR,jG=jG,M_sigma=M,kD=15,jD=1.5), regions=rows)
    if ROUND_2:
        out.update(physical_surface_normals_only=True, sector_angle_deg=360/SECTOR_COUNT, sector_count=SECTOR_COUNT,
                   mesh_far_mm=MESH_SIZES_MM[level][0], mesh_near_mm=MESH_SIZES_MM[level][1],
                   pressure_seal_diameter_mm=2*SEAL_R_MM, valve_pressure_load_fraction=VALVE_PHI,
                   interior_probes=interior_probes(coords, tets,
                       dict(zero=zero, relief=relief, cyclic=cyclic, unclamped=unclamped)))
    write_json(summary_path,out)
    print(stem,rows["global"],flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("levels", nargs="+", type=int, choices=range(len(MESH_SIZES_MM)))
    parser.add_argument("--verify", action="store_true",
                        help="Replay all three existing meshes and compare meshes and results")
    args = parser.parse_args()
    if args.verify and args.levels != [0, 1, 2]:
        parser.error("Replay requires levels 0 1 2")
    paths = [HERE/f"oblique_fluted_{level}.json" for level in args.levels]
    before = [path.read_bytes() for path in paths] if args.verify else []
    for level in args.levels:
        solve(level, COVER["thickness_mm"], INPUTS["fillet_mm"])
    if args.verify:
        after = [path.read_bytes() for path in paths]
        assert before == after, "The FEA result files from the two runs differ"
        write_json(HERE/"replay.json", {
            "mesh_seed": 42,
            "mesh_and_result_files_match": True,
            "levels": args.levels,
            "mesh_sha256": [json.loads(data)["mesh_sha256"] for data in after],
            "result_sha256": {path.name: hashlib.sha256(data).hexdigest()
                              for path, data in zip(paths, after)},
        })
