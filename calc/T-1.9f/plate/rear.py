"""Rear plate trial on the T-2.10 geometry, with the T-1.9d contact model."""

from argparse import ArgumentParser
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from itertools import product
import json
from math import fsum, pi, sqrt
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

import numpy as np
import yaml

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT / "calc/T-1.9d/plate_fea"))
from round2 import fatigue, plate, solve

ORIGINAL_GEOMETRY = plate.geometry


def geometry(thickness_mm, mesh_mm, bulk_mm):
    deck = ORIGINAL_GEOMETRY(thickness_mm, mesh_mm, bulk_mm)
    lines = [line for line in deck.splitlines() if not line.startswith("Cylinder(3)")]
    return "\n".join(lines).replace("Volume{2:4};", "Volume{2,4};") + "\n"


def boundary_loads(nodes, triangles, thickness_mm):
    springs, sleeve, collar = (defaultdict(float) for _ in range(3))
    bore = set()
    center_mm = plate.WASHER_CENTER_MM
    support_mm = plate.front.SUPPORT_RADIUS_MM
    for triangle in triangles:
        xyz = np.array([nodes[node] for node in triangle])
        xy = xyz[:3, :2].mean(axis=0)
        face_z_mm = xyz[:, 2]
        washer = np.linalg.norm(xy - center_mm) < support_mm
        if washer and np.allclose(face_z_mm, 0, atol=1e-8, rtol=0):
            area_mm2 = plate.area_weights(xyz).sum()
            for node, fraction in zip(triangle, (1/12, 1/12, 1/12, 1/4, 1/4, 1/4), strict=True):
                springs[node] += area_mm2 * fraction
        if np.allclose(face_z_mm, thickness_mm, atol=1e-8, rtol=0):
            if washer:
                for node, area_mm2 in zip(triangle, plate.area_weights(xyz), strict=True):
                    sleeve[node] += area_mm2
            if np.linalg.norm(xy) < plate.COLLAR_RADIUS_MM:
                for node, area_mm2 in zip(triangle, plate.area_weights(xyz), strict=True):
                    collar[node] += area_mm2
        if np.allclose(np.linalg.norm(xyz[:, :2], axis=1), plate.BORE_RADIUS_MM, atol=1e-6, rtol=0):
            bore.update(triangle)
    seat_mm2 = pi * (support_mm**2 - plate.front.HOLE_RADIUS_MM**2)
    collar_mm2 = pi / 4 * (plate.COLLAR_RADIUS_MM**2 - plate.BORE_RADIUS_MM**2)
    for patch, target_mm2 in ((springs, seat_mm2), (sleeve, seat_mm2), (collar, collar_mm2)):
        if not np.isclose(fsum(patch.values()), target_mm2, rtol=.005):
            raise ValueError(f"Contact footprint {fsum(patch.values())} vs {target_mm2} mm²")
    if not bore:
        raise ValueError("Missing bore nodes")
    return springs, sleeve, collar, bore


def summary(row, preload_N, share):
    scl = row["scl"]
    # Apply Kt to the alternating linearized tensor at both ends of each line.
    washer = {}
    for name in ("washer_r66", "washer_r75"):
        states = scl[name]["states"]
        pm = np.array([state["Pm_tensor_MPa"] for state in states.values()])
        pb = np.array([state["Pb_at_z_t_tensor_MPa"] for state in states.values()])
        washer[name] = fatigue(np.stack((pm-pb, pm+pb)), kt=3.)["margin"]
    max_line = max(scl, key=lambda name: scl[name]["states"]["proof"]["Pm_plus_Pb_MPa"])
    max_MPa = scl[max_line]["states"]["proof"]["Pm_plus_Pb_MPa"]
    bearing = row["bearing"]["proof"]
    return dict(thickness_mm=row["thickness_mm"], mesh_mm=row["mesh_mm"], preload_N=preload_N,
                load_fraction=share, nodes=row["nodes"], elements=row["C3D10_elements"],
                flange_deflection_mm=row["flange_deflection_mm"],
                Pm_plus_Pb_MPa=max_MPa, governing_line=max_line, static_factor=plate.RP_MPA/max_MPa,
                washer_FKM_margin=washer, bore_FKM_margin=row["local_fatigue"]["bore"]["margin"],
                local_check_FKM_margin=row["local_fatigue"]["ligament"]["margin"],
                nut_mean_MPa=bearing["nut_mean_MPa"], plate_mean_MPa=bearing["plate_mean_MPa"],
                equilibrium_error_pct=100*(row["full_incremental_reaction_N"]/plate.DRIVE_PROOF_N-1),
                proof_force_N=plate.DRIVE_PROOF_N)


def run_case(job):
    work, mesh_mm, (preload_N, share) = job
    plate.geometry = geometry
    plate.boundary_loads = boundary_loads
    row = solve(185, mesh_mm, work / f"rear_{mesh_mm}_{preload_N:.0f}_{share}", preload_N, share, 22)
    result = summary(row, preload_N, share)
    print(json.dumps(result), flush=True)
    return result


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, default=HERE / 'rear.json')
    parser.add_argument('--workers', type=int, default=1)
    args = parser.parse_args()
    layout = yaml.safe_load((ROOT / "design/layout.a20.yaml").read_text(encoding="utf-8"))
    cad = layout["bodies"]["RearPlate"]["shape"]
    assert cad["stock"]["box_mm"][3:] == [200, plate.front.WIDTH_MM, plate.front.HEIGHT_MM]
    assert sorted(item["cylinder_mm"][3] for item in cad["voids"]) == [82] * 4 + [350]
    assert plate.front.HOLE_RADIUS_MM == 41
    # Screen reduced thickness as one variant, then run the full contact extremes.
    with TemporaryDirectory(dir=HERE, prefix="work_") as directory:
        work = Path(directory)
        cases = list(product((572000., 448000.), (.35, .18)))
        jobs = product((work,), (8, 6, 5), cases)
        if args.workers==1:
            rows = list(map(run_case,jobs))
        else:
            with ProcessPoolExecutor(max_workers=args.workers) as executor:
                rows = list(executor.map(run_case,jobs))
    args.out.write_text(json.dumps(rows, indent=2, allow_nan=False)+"\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
