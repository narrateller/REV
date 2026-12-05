"""Reproducible joint, base-beam and lifting checks on the released dimensions."""

import argparse
import json
from math import cos, pi, radians, sqrt
from pathlib import Path

import numpy as np
from scipy.linalg import eigh
from scipy.optimize import brentq
from scipy.integrate import quad
import yaml

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
E_MPa = 210_000.
G_M_S2 = 9.80665


def area_mm2(outer_d_mm, inner_d_mm=0.):
    return pi/4 * (outer_d_mm**2 - inner_d_mm**2)


def groove_kt(shoulder_mm, root_mm, radius_mm):
    # Roark, table 6-1, case I-7a, axial tension.
    depth_ratio = (shoulder_mm-root_mm)/(2*radius_mm)
    root_ratio = sqrt(depth_ratio)
    if not 0.1 <= depth_ratio <= 50:
        raise ValueError("Roark I-7a validity interval exceeded")
    if depth_ratio < 2:
        coefficients = [.89+2.208*root_ratio-.094*depth_ratio,
                        -.923-6.678*root_ratio+1.638*depth_ratio,
                        2.893+6.448*root_ratio-2.516*depth_ratio,
                        -1.912-1.944*root_ratio+.963*depth_ratio]
    else:
        coefficients = [1.037+1.967*root_ratio+.002*depth_ratio,
                        -2.679-2.980*root_ratio-.053*depth_ratio,
                        3.090+2.124*root_ratio+.165*depth_ratio,
                        -.424-1.153*root_ratio-.106*depth_ratio]
    return float(np.polynomial.polynomial.polyval(1-root_mm/shoulder_mm, coefficients))


def groove_screen(shoulder_mm, thread_mm, max_tension_N, fatigue_amp_N, mean_tension_N):
    # DIN 76-1:2016 table 1 for P=4 fine thread, applied as a trial geometry.
    root_mm, radius_mm = thread_mm-5.7, 2.
    kt = groove_kt(shoulder_mm, root_mm, radius_mm)
    root_area_mm2 = area_mm2(root_mm)
    peak_MPa = kt*max_tension_N/root_area_mm2
    max_kt = 650*root_area_mm2/(1.5*max_tension_N)
    minimum_radius_mm = brentq(lambda r: groove_kt(shoulder_mm, root_mm, r)-max_kt,
                              radius_mm, (shoulder_mm-root_mm)/(2*.101))
    axial_runs_mm = []
    relief_volume_mm3 = 0.
    for outer_mm in (thread_mm, shoulder_mm):
        depth_mm = (outer_mm-root_mm)/2
        axial_run_mm = sqrt(2*minimum_radius_mm*depth_mm-depth_mm**2)
        axial_runs_mm.append(axial_run_mm)

        def removed_area_mm2(x_mm):
            radius = root_mm/2+minimum_radius_mm-sqrt(minimum_radius_mm**2-x_mm**2)
            return area_mm2(outer_mm,2*radius)

        relief_volume_mm3 += quad(removed_area_mm2, 0, axial_run_mm)[0]
    # FKM conservative nominal-stress screen with no notch support or residual
    # stress credit. Rm=800 MPa is a material requirement for this trial.
    Rm_MPa = 800.
    size_factor = 1-.7686*.30*np.log10(shoulder_mm/16)/(1-.7686*.30*np.log10(16/7.5))
    roughness_factor = 1-.22*np.log10(25)*np.log10(2*Rm_MPa/400)
    endurance_MPa = .45*Rm_MPa*size_factor*roughness_factor*10**(-1/15)/1.5
    amp_MPa = kt*fatigue_amp_N/root_area_mm2
    mean_MPa = kt*mean_tension_N/root_area_mm2
    return dict(root_mm=root_mm, DIN76_reference_radius_mm=radius_mm,
                shoulder_mm=shoulder_mm, kt=kt, static_screen=650/peak_MPa, peak_MPa=peak_MPa,
                max_kt_at_required_static=max_kt, minimum_radius_for_static_mm=minimum_radius_mm,
                minimum_radius_arc_length_axial_mm=sum(axial_runs_mm),
                equivalent_delta_kg_for_eight_smooth_reliefs=-8*relief_volume_mm3*7850e-9,
                FKM_Rm_MPa=Rm_MPa, FKM_size_factor=float(size_factor), FKM_amp_MPa=amp_MPa,
                FKM_mean_MPa=mean_MPa,
                FKM_screen=float(endurance_MPa/(amp_MPa+(.00035*Rm_MPa-.1)*mean_MPa)),
                scope="Осесимметричный эквивалент проточки. Требуется согласование перехода и сбега с изготовителем М72.")


def joints(column, drive_proof_N, return_N):
    n_columns = column["quantity"]
    nominal_mm, pitch_mm = column["thread_diameter_mm"], column["thread_pitch_mm"]
    shaft_mm, length_mm = column["nominal_body_diameter_mm"], column["stock_length_mm"]
    sleeve_od_mm, sleeve_id_mm = column["sleeve_OD_ID_mm"]
    span_mm = column["clear_support_span_mm"]
    nut_od_mm = column["nut_calculation_OD_mm"]
    nut_height_mm = column["nut_depth_mm"]
    preload_N = column["preload_per_N"]
    washer_id_mm = 82.  # released KD item 3 overrides old nominal washer ID 78.
    nut_face_mm2 = area_mm2(nut_od_mm, washer_id_mm)
    sleeve_mm2 = area_mm2(sleeve_od_mm, sleeve_id_mm)
    thread_mm2 = area_mm2(nominal_mm - .9382*pitch_mm)
    basic_pitch_diameter_mm = nominal_mm - .649519*pitch_mm
    basic_root_diameter_mm = nominal_mm - 1.226869*pitch_mm
    shaft_mm2 = area_mm2(shaft_mm)
    washer_t_mm = column["washer_OD_ID_thickness_mm"][2]
    plate_span_mm = length_mm-span_mm-2*(nut_height_mm+washer_t_mm)
    thread_length_mm = 2*nut_height_mm
    bolt_compliance_mm_N = ((length_mm-thread_length_mm)/shaft_mm2+thread_length_mm/thread_mm2)/E_MPa
    # Uniform sleeve ring; stress cone in each washer expands up to the sleeve OD.
    # Truncating the spread at Ø132 through both plates overstates their compliance.
    washer_compliance_mm_N = 2*washer_t_mm / (E_MPa*nut_face_mm2)
    clamp_compliance_mm_N = (span_mm+plate_span_mm)/(E_MPa*sleeve_mm2) + washer_compliance_mm_N
    phi_axial = clamp_compliance_mm_N/(bolt_compliance_mm_N+clamp_compliance_mm_N)
    phi_min, phi_max = .18, .35  # T-1.9 engineering.VDI_2230_screen, after eccentricity allowance.
    redistribution = 1.15
    settle_N = 20_000.
    per_column_N = drive_proof_N * redistribution / n_columns
    return_per_column_N = return_N * redistribution / n_columns
    max_tension_N = 1.1*preload_N + phi_max*per_column_N
    min_clamp_N = .9*preload_N - settle_N - (1-phi_min)*per_column_N
    fatigue_amp_N = phi_max * (per_column_N*300/315 + return_per_column_N) / 2
    thread_amp_MPa = fatigue_amp_N / thread_mm2
    # R9, rolling before heat treatment as in T-1.9. M72 requires test or supplier support.
    vdi_amp_MPa = .85*(150/nominal_mm + 45)/1.5
    thread_static = 650 * area_mm2(basic_root_diameter_mm)/max_tension_N
    # Thread form screening: allow one pitch lost at each end and take only
    # half a pitch of shear section per engaged turn. Load distribution is open.
    effective_engagement_mm = nut_height_mm-2*pitch_mm
    shear_mm2 = pi*basic_pitch_diameter_mm*effective_engagement_mm/2
    min_nut_yield_MPa = 1.5*sqrt(3)*max_tension_N/shear_mm2
    sleeve_compression_max_N = 1.1*preload_N+(1-phi_min)*return_per_column_N
    sleeve_stress_MPa = sleeve_compression_max_N/sleeve_mm2
    sleeve_I_mm4 = pi/64*(sleeve_od_mm**4-sleeve_id_mm**4)
    euler_N = pi**2*E_MPa*sleeve_I_mm4/span_mm**2
    sleeve_stress_range_MPa = (1-phi_min)*(per_column_N*300/315+return_per_column_N)/sleeve_mm2
    # Force path allocation on return is intentionally bounded on the safe side.
    mean_tension_N = 1.1*preload_N + phi_max*(per_column_N*300/315-return_per_column_N)/2
    return dict(phi_axial=phi_axial, phi_en_interval=[phi_min,phi_max],
                bolt_compliance_mm_N=bolt_compliance_mm_N, clamp_compliance_mm_N=clamp_compliance_mm_N,
                preload_nominal_N=preload_N, max_tension_N=max_tension_N, residual_clamp_N=min_clamp_N,
                thread_stress_area_mm2=thread_mm2, thread_basic_root_mm=basic_root_diameter_mm,
                thread_static_screen=thread_static, thread_amp_MPa=thread_amp_MPa,
                thread_amp_limit_MPa=vdi_amp_MPa, thread_fatigue_screen=vdi_amp_MPa/thread_amp_MPa,
                groove_trial=groove_screen(shaft_mm, nominal_mm, max_tension_N, fatigue_amp_N, mean_tension_N),
                groove_qualification="open",
                effective_engagement_mm=effective_engagement_mm, shear_area_screen_mm2=shear_mm2,
                nut_required_Rp0_2_MPa=min_nut_yield_MPa,
                nut_bearing_MPa=max_tension_N/nut_face_mm2, bearing_limit_MPa=490,
                nut_bearing_screen=490/(max_tension_N/nut_face_mm2),
                sleeve_stress_MPa=sleeve_stress_MPa, sleeve_static_screen=265/sleeve_stress_MPa,
                sleeve_euler_N=euler_N, sleeve_euler_screen=euler_N/sleeve_compression_max_N,
                sleeve_stress_range_MPa=sleeve_stress_range_MPa,
                sleeve_bearing_ID_OD_mm=[sleeve_id_mm, sleeve_od_mm],
                reverse_load_N=return_N, reverse_annular_bearing_MPa=return_N/area_mm2(440.,350.))


def beam_screen(mass_kg, span_mm, h_mm, t_mm, n_elements=16):
    # Two identical longitudinal cheeks, pin/roller at their end supports.
    # The full wet mass is lumped at midspan for a conservative vertical
    # bending screen of these members. It is not a 3D foundation mode.
    length_mm = span_mm/n_elements
    inertia_mm4 = 2*t_mm*h_mm**3/12
    stiffness = np.zeros((2*(n_elements+1),)*2)
    mass = np.zeros_like(stiffness)
    l_mm = length_mm
    ke = E_MPa*inertia_mm4/l_mm**3 * np.array([
        [12, 6*l_mm, -12, 6*l_mm], [6*l_mm, 4*l_mm**2, -6*l_mm, 2*l_mm**2],
        [-12, -6*l_mm, 12, -6*l_mm], [6*l_mm, 2*l_mm**2, -6*l_mm, 4*l_mm**2]])
    me = 2*t_mm*h_mm*7850e-9*l_mm/420 * np.array([
        [156, 22*l_mm, 54, -13*l_mm], [22*l_mm, 4*l_mm**2, 13*l_mm, -3*l_mm**2],
        [54, 13*l_mm, 156, -22*l_mm], [-13*l_mm, -3*l_mm**2, -22*l_mm, 4*l_mm**2]])
    for element in range(n_elements):
        block = slice(2*element,2*element+4)
        stiffness[block,block] += ke
        mass[block,block] += me
    middle = n_elements
    mass[middle,middle] += mass_kg
    free = np.delete(np.arange(stiffness.shape[0]), [0, 2*n_elements])
    k_free = stiffness[np.ix_(free,free)]
    eigenvalue = eigh(k_free, mass[np.ix_(free,free)]/1000,
                      subset_by_index=(0,0), eigvals_only=True)[0]
    load_N = np.zeros(len(free))
    load_N[middle-1] = -mass_kg*G_M_S2
    displacement = np.zeros(stiffness.shape[0])
    displacement[free] = np.linalg.solve(k_free,load_N)
    reaction_N = stiffness @ displacement
    stress_MPa = mass_kg*G_M_S2*span_mm/4*h_mm/2/inertia_mm4
    return dict(assumed_load_kg=mass_kg, span_mm=span_mm, cheek_section_mm=[h_mm,t_mm],
                n_elements=n_elements, support_reaction_N=[reaction_N[0]/2,reaction_N[-2]/2],
                beam_vertical_mode_Hz=sqrt(eigenvalue)/(2*pi), midspan_deflection_mm=abs(displacement[middle]),
                bending_MPa=stress_MPa, bending_yield_screen=235/stress_MPa,
                motor_1x_Hz=1480/60, motor_2x_Hz=2*1480/60, base_f1_Hz=None,
                limitations="Проектный запас массы на двух щеках из T-1.9. Эксцентриситеты, анкеры, поперечная податливость, швы и пульсации насоса требуют геометрии и спектра.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=HERE/"joints.json")
    args = parser.parse_args()
    extract = lambda path: yaml.safe_load((ROOT/path).read_text(encoding="utf-8"))
    reference = extract("calc/T-1.9e/a2-0_base.yaml")
    layout = extract("design/layout.a20.yaml")
    limits = extract("ops/criteria/design_criteria.yaml")["criteria"]
    limit_kg = limits["C-MASS-01"]["max_kg"]
    loads = layout["interfaces"]["I02"]["loads_at_315_bar_N"]
    result = joints(reference["frame"]["columns"]["values"], loads["press_in_compression"], loads["reverse_at_gland_flange"])
    base = beam_screen(limit_kg, 1280., 200., 12.)  # Original stock: calc/T-1.9/engineering.py.
    angle_deg = 45.
    result["base_vertical_screen"] = base
    result["lifting_screen"] = dict(reference_eye="GN 581-M30-A", working_mass_limit_kg=limit_kg,
        angle_from_vertical_deg=angle_deg, equal_tension_four_N=limit_kg*G_M_S2/(4*cos(radians(angle_deg))),
        two_leg_tension_N=limit_kg*G_M_S2/(2*cos(radians(angle_deg))),
        WLL_single_N=45_000., WLL_set_symmetric_at_45_deg_kg=9_500., WLL_set_asymmetric_kg=4_500.,
        asymmetry_WLL_margin=4_500/limit_kg, mount_qualification="open")
    args.out.write_text(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False)+"\n",
                        encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
