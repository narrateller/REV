"""Round 2 postprocessing of the T-1.9d solid plate in mm, N and MPa."""

import argparse
from itertools import product
import json
from math import cos, fsum, log10, pi, sin, sqrt
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

import numpy as np
from scipy.optimize import brentq

sys.path.insert(0, str(Path.cwd() / "calc/T-1.9d/plate_fea"))
import plate

EDGES = np.array(((0, 1), (1, 2), (2, 0), (0, 3), (1, 3), (2, 3)))
BARY_GRAD = np.array(((-1., -1., -1.), (1., 0., 0.), (0., 1., 0.), (0., 0., 1.)))
RP_MPA = plate.RP_MPA
RM_MPA = plate.RM_MPA
NUT_OD_MM, WASHER_ID_MM = 109., 78.
WASHER_LIMIT_MPA = 265.  # provisional check with no indentation/surface-strength credit
ROUGHNESS_RZ_UM = 25.  # required maximum on every checked surface
FATIGUE_JD = 1.5
SURFACE_FACTOR = 1 - .22 * log10(ROUGHNESS_RZ_UM) * log10(2 * RM_MPA/400)
FATIGUE_AMPLITUDE_MPA = .45 * RM_MPA * SURFACE_FACTOR * 10**(-1/15) / FATIGUE_JD
MEAN_SENSITIVITY = .00035 * RM_MPA - .1
CYCLIC_TO_PROOF = 1.0


def mises(stress):
    return plate.von_mises(np.reshape(stress, (-1, 3, 3))).reshape(np.shape(stress)[:-2])


def shape_data(bary):
    first, second = EDGES.T
    weights = np.concatenate((bary * (2*bary-1), 4*bary[:, first]*bary[:, second]), axis=1)
    gradients = np.concatenate(
        ((4*bary-1)[:, :, None]*BARY_GRAD,
         4*(bary[:, first, None]*BARY_GRAD[second] + bary[:, second, None]*BARY_GRAD[first])), axis=1)
    return weights, gradients


class StressField:
    def __init__(self, nodes, tets, stress0, stress1):
        ids = list(nodes)
        self.index = {node: i for i, node in enumerate(ids)}
        self.conn = np.array([[self.index[node] for node in tet] for tet in tets.values()])
        self.xyz = np.array(list(nodes.values()))[self.conn]
        self.lo = self.xyz.min(axis=1)
        self.hi = self.xyz.max(axis=1)
        self.states = np.stack([plate.tensor(stress, ids) for stress in (stress0, stress1)], axis=1)

    def sample(self, xy_mm, z_mm):
        x, y = xy_mm
        points = np.column_stack((np.full(len(z_mm), x), np.full(len(z_mm), y), z_mm))
        # Quadratic faces lie inside an analytic cylinder to within tessellation error.
        # Tolerance covers the inversion of the ideal bore/mesh boundary only.
        tolerance_mm = .05
        candidates = np.flatnonzero(np.all((self.lo[:, :2]-tolerance_mm <= (x, y))
                                           & ((x, y) <= self.hi[:, :2]+tolerance_mm), axis=1))
        p, e = np.nonzero((self.lo[candidates, 2] - tolerance_mm <= z_mm[:, None])
                          & (z_mm[:, None] <= self.hi[candidates, 2] + tolerance_mm))
        e = candidates[e]
        xyz = self.xyz[e]
        transform = (xyz[:, 1:4] - xyz[:, :1]).transpose(0, 2, 1)
        rst = np.linalg.solve(transform, (points[p] - xyz[:, 0])[:, :, None])[:, :, 0]
        for _ in range(5):
            bary = np.column_stack((1-rst.sum(axis=1), rst))
            weights, gradients = shape_data(bary)
            residual = np.einsum("ni,nij->nj", weights, xyz) - points[p]
            jac = np.einsum("nki,nkj->nij", xyz, gradients)
            usable = np.abs(np.linalg.det(jac)) > 1e-10
            rst[usable] -= np.linalg.solve(jac[usable], residual[usable, :, None])[:, :, 0]
        bary = np.column_stack((1-rst.sum(axis=1), rst))
        weights, _ = shape_data(bary)
        residual_mm = np.linalg.norm(np.einsum("ni,nij->nj", weights, xyz)-points[p], axis=1)
        quality = np.where(residual_mm < 1e-6, bary.min(axis=1), -np.inf)
        chosen = []
        for point_index in range(len(points)):
            options = np.flatnonzero(p == point_index)
            if not len(options):
                raise ValueError(f"No candidate tetrahedron at {points[point_index]}")
            best = options[np.argmax(quality[options])]
            if quality[best] < -.005:
                raise ValueError(f"Outside quadratic mesh at {points[point_index]}: {quality[best]}")
            chosen.append(best)
        return np.einsum("ni,nisjk->nsjk", weights[chosen], self.states[self.conn[e[chosen]]])

    def nodeset(self, nodes):
        return self.states[[self.index[node] for node in sorted(nodes)]]


def linearize(values, xi, unit_weights):
    # xi runs from 0 to 1 through thickness. Tensor integration precedes von Mises.
    pm = np.einsum("n,nsij->sij", unit_weights, values)
    pb = 3*np.einsum("n,n,nsij->sij", unit_weights, 2*xi-1, values)
    return pm, pb


def fatigue(values, kt=1.):
    start, proof = np.moveaxis(values, -3, 0)
    amplitude = CYCLIC_TO_PROOF*(proof-start)/2
    mean = start + amplitude
    tensile_mean_MPa = np.maximum(0., np.linalg.eigvalsh(mean)[..., -1])
    amplitude_MPa = kt*mises(amplitude)
    usage = (amplitude_MPa + MEAN_SENSITIVITY*tensile_mean_MPa)/FATIGUE_AMPLITUDE_MPA
    index = np.argmax(usage)
    return dict(margin=float(1/usage.flat[index]), amplitude_MPa=float(amplitude_MPa.flat[index]),
                tensile_mean_MPa=float(tensile_mean_MPa.flat[index]), kt=kt)


def scl(field, xy, thickness_mm, order=96):
    x, w = np.polynomial.legendre.leggauss(order)
    xi = np.r_[0., (x+1)/2, 1.]
    weights = np.r_[0., w/2, 0.]
    values = field.sample(xy, xi*thickness_mm)
    pm, pb = linearize(values, xi, weights)
    ends = np.stack((pm-pb, pm+pb))
    residual = values - pm - (2*xi-1)[:, None, None, None]*pb
    stats = {}
    for i, case in enumerate(("assembly", "proof")):
        stats[case] = dict(Pm_MPa=float(mises(pm[i])), Pb_MPa=float(mises(pb[i])),
                           Pm_plus_Pb_MPa=float(mises(ends[:, i]).max()),
                           F_peak_MPa=float(mises(residual[:, i]).max()),
                           Pm_tensor_MPa=pm[i].tolist(), Pb_at_z_t_tensor_MPa=pb[i].tolist())
    return dict(xy_mm=xy, states=stats, linearized_cycle=fatigue(ends))


def pressure(nodes, disp, springs, reaction_N):
    center = plate.WASHER_CENTER_MM
    displacements = np.array([disp[node][2] for node in springs])
    area = np.array(list(springs.values()))
    p_MPa = np.maximum(0., -displacements)*plate.front.E_MPA/plate.WASHER_THICKNESS_MM
    force = p_MPa*area
    xy = np.array([nodes[node][:2] for node in springs]) - center
    eccentricity_mm = np.linalg.norm(force @ xy) / force.sum()
    # R11: F/A. Also transfer the model's eccentricity to a rigid annular
    # nut seat, with linear pressure in compression and lift-off in tension.
    q, weights = np.polynomial.legendre.leggauss(40)
    ri, ro = WASHER_ID_MM/2, NUT_OD_MM/2
    r = ((ro-ri)*q+ro+ri)/2
    angles = 2*pi*np.arange(360)/360
    x = (r[:, None]*np.cos(angles)).ravel()
    da = np.broadcast_to((weights*r*(ro-ri)/2*2*pi/360)[:, None], (len(r),len(angles))).ravel()
    nut_area_mm2 = pi*(ro**2-ri**2)
    if eccentricity_mm >= x.max():
        raise ValueError("Reaction moves outside nut face")
    if eccentricity_mm == 0:
        nut_peak_MPa = reaction_N/nut_area_mm2
    else:
        def eccentricity(zero_x):
            shape = np.maximum(x-zero_x, 0)
            return np.sum(shape*da*x)/np.sum(shape*da)
        zero_x = brentq(lambda z: eccentricity(z)-eccentricity_mm, -1e8, x.max()-1e-8)
        nut_peak_MPa = reaction_N * (ro-zero_x) / np.sum(np.maximum(x-zero_x, 0)*da)
    return dict(force_N=reaction_N, eccentricity_mm=float(eccentricity_mm),
                plate_mean_MPa=reaction_N/area.sum(),
                plate_active_mean_MPa=reaction_N/area[p_MPa > 0].sum(),
                plate_peak_MPa=float(p_MPa.max()), nut_area_mm2=nut_area_mm2,
                nut_mean_MPa=reaction_N/nut_area_mm2, nut_peak_MPa=float(nut_peak_MPa))


def solve(thickness, size, work, preload, share, global_mesh_mm=None):
    original_contact = plate.solve_contact
    original_mesh = plate.read_mesh
    original_boundary = plate.boundary_loads
    contact = []
    mesh = []
    boundaries = []

    def capture_contact(*args):
        row = original_contact(*args)
        contact.append(row)
        return row

    def capture_mesh(*args):
        row = original_mesh(*args)
        mesh.append(row)
        return row

    def capture_boundary(*args):
        row = original_boundary(*args)
        boundaries.append(row)
        return row

    plate.solve_contact = capture_contact
    plate.read_mesh = capture_mesh
    plate.boundary_loads = capture_boundary
    try:
        row = plate.solve_rear(thickness, size, work, assembly_preload_N=preload, load_fraction=share, global_mesh_mm=global_mesh_mm)
    finally:
        plate.solve_contact = original_contact
        plate.read_mesh = original_mesh
        plate.boundary_loads = original_boundary

    (nodes, triangles, tets), = mesh
    (springs, _, _, bore), = boundaries
    (u0, s0, _, f0, _), (u1, s1, _, f1, _) = contact
    field = StressField(nodes, tets, s0, s1)
    c = plate.WASHER_CENTER_MM
    radial = lambda r: (c-r/sqrt(2), c-r/sqrt(2))
    lig = {n for n, (x, y, _) in nodes.items() if 175-1e-6 <= x <= 205+1e-6 and y <= 30}
    lines = {"ligament_mid": (190., 0.), "washer_r66": radial(66.), "washer_r75": radial(75.),
             "span_mid": (0., c), "span_mid_x": (c, 55.+5.)}
    for angle_deg in range(0, 91, 5):
        angle = angle_deg*pi/180
        lines[f"bore_deg_{angle_deg:02}"] = (175*cos(angle), 175*sin(angle))
    row["scl"] = {name: scl(field, xy, thickness) for name, xy in lines.items()}
    row["local_fatigue"] = {"bore": fatigue(field.nodeset(bore)), "ligament": fatigue(field.nodeset(lig))}

    row["bearing"] = dict(assembly=pressure(nodes, u0, springs, f0), proof=pressure(nodes, u1, springs, f1))
    row["fkm_parameters"] = dict(Rz_um=ROUGHNESS_RZ_UM, surface_factor=SURFACE_FACTOR,
                                 jD=FATIGUE_JD, endurance_amplitude_MPa=FATIGUE_AMPLITUDE_MPA,
                                 mean_sensitivity=MEAN_SENSITIVITY)
    return row


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rear", type=int, nargs="+", required=True)
    parser.add_argument("--mesh", type=int, nargs="+", required=True)
    parser.add_argument("--cases", choices=("upper", "lower", "both", "corners"), default="upper")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--global-mesh", type=int)
    parser.add_argument("--front", action="store_true")
    args = parser.parse_args()
    cases = {"upper": [(572000., .35)], "lower": [(448000., .18)],
             "both": [(572000., .35), (448000., .18)],
             "corners": list(product((572000., 448000.), (.35, .18)))}[args.cases]
    rear, front = [], []
    with TemporaryDirectory() as name:
        work = Path(name)
        for t, h, (preload, share) in product(args.rear, args.mesh, cases):
            row = solve(t, h, work/f"rear_{t}_{h}_{preload:.0f}_{share:.2f}", preload, share, args.global_mesh)
            rear.append(row)
            governing_line = max(row["scl"], key=lambda line: row["scl"][line]["states"]["proof"]["Pm_plus_Pb_MPa"])
            print(t, h, preload, share, row["flange_deflection_mm"], governing_line,
                  row["scl"][governing_line]["states"]["proof"]["Pm_plus_Pb_MPa"],
                  row["local_fatigue"], row["bearing"], flush=True)
            args.out.write_text(json.dumps(dict(rear=rear, front=front), indent=2, allow_nan=False)+"\n", encoding="utf-8")
        if args.front:
            for h in (22, 15):
                front.append(plate.front.solve(155, h, work/f"front_155_{h}", (90., 132.5)))
            args.out.write_text(json.dumps(dict(rear=rear, front=front), indent=2, allow_nan=False)+"\n", encoding="utf-8")


if __name__ == "__main__":
    main()


