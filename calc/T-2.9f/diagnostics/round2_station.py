"""Mechanical and station mass sensitivity for the round-two trial."""
from copy import deepcopy
from math import fsum, pi, sqrt
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from round2_cycle import DIAG, read_yaml, write_json, write_params

RHO_STEEL = 7850.
RHO_OIL = 870.


def annular_area_m2(od_mm, id_mm):
    return pi / 4 * (od_mm**2 - id_mm**2) * 1e-6


def pipe_mass(od_mm, id_mm, length_m):
    return (annular_area_m2(od_mm, id_mm) * length_m * RHO_STEEL,
            annular_area_m2(id_mm, 0) * length_m * RHO_OIL)


def strength(od_mm, wall_min_mm):
    outside_mm = od_mm / 2
    inside_mm = outside_mm - wall_min_mm
    p_static_MPa, p_cycle_MPa = 31.5, 26.8
    radius_ratio = inside_mm**2 / (outside_mm**2 - inside_mm**2)
    hoop_MPa = p_static_MPa * (1 + 2 * radius_ratio)
    axial_MPa = p_static_MPa * radius_ratio
    mises_MPa = sqrt(.5 * ((hoop_MPa - axial_MPa)**2 + (axial_MPa + p_static_MPa)**2
                           + (hoop_MPa + p_static_MPa)**2))
    allowable_MPa = 355 / 1.5
    # EN 13480-3 cylindrical formula, smooth seamless tube, z = 1.
    formula_wall_mm = p_static_MPa * od_mm / (2 * allowable_MPa + p_static_MPa)
    # FKM/IIW nominal-stress screening of the transverse full-penetration
    # joint. FAT100 is conditional on weld detail / workmanship / NDT.
    class_range_MPa = 100
    weld_factor = 1.35
    weld_range_MPa = class_range_MPa * (2e6 / 2e7)**(1 / 3) / weld_factor
    axial_range_MPa = p_cycle_MPa * radius_ratio
    return dict(OD_mm=od_mm, wall_min_mm=wall_min_mm, largest_bore_mm=2 * inside_mm,
                static_bar=315, indicative_Rp02_MPa=355, hoop_static_MPa=hoop_MPa, Mises_static_MPa=mises_MPa,
                stress_allowable_MPa=allowable_MPa, formula_wall_mm=formula_wall_mm, static_factor=allowable_MPa / mises_MPa,
                pressure_end_force_N=p_static_MPa * pi * inside_mm**2, cycle_pressure_range_bar=268,
                cycles=20_000_000, axial_range_MPa=axial_range_MPa, weld_class_at_2e6_MPa=class_range_MPa,
                weld_allowable_range_MPa=weld_range_MPa, weld_fatigue_factor=weld_range_MPa / axial_range_MPa,
                lower_class_FAT80_factor=.8 * weld_range_MPa / axial_range_MPa,
                conditional="FAT100 subject to circumferential butt weld detail, alignment and NDT. "
                            "Base-metal fatigue, flange/bolt/seal and local supports are not qualified here.")


def write_trial_ledger(base, tf_dry_kg, tf_oil_kg, trial):
    base_rows = base["mass_rows"]
    rows = deepcopy(base_rows)
    for row in rows:
        row.setdefault("source", "design/hydraulics/station.t29c.yaml#mass_rows")
        if row["id"] == "T25-TF_dry":
            row.update(part="TF 83.26 L, shell, separator, regulator", mass_kg=tf_dry_kg,
                       basis="T25-TF_dry scaled by 83.26/80; calc/T-2.6/inventory.csv")
        if row["id"] == "T25-TF_oil":
            row.update(part="TF oil 58.26 L", mass_kg=tf_oil_kg, basis="58.26 L x 0.870 kg/L")
    source = "calc/T-2.9f/diagnostics/round2_station.py"
    for row_id, kg in trial["mass_added_kg_by_row"].items():
        if row_id in ("T25-TF_dry", "T25-TF_oil"):
            continue
        rows.append(dict(id=row_id, mass_kg=kg, source=source,
                         basis=("Unverified baseline credit in T16-09/T16-03"
                                if row_id.startswith("TRF_") else "Round 2 candidate")))
    sum_base_kg = fsum(row["mass_kg"] for row in base_rows)
    sum_trial_kg = fsum(row["mass_kg"] for row in rows)
    # Carry any reconciliation already present in the published station.
    assert abs(sum_trial_kg - sum_base_kg - trial["delta_with_TRF_credit_kg"]) < 1e-8
    write_params("round2_station_trial", dict(task="T-2.9f", status="STOP_DIAGNOSTICS",
                 base="design/hydraulics/station.t29c.yaml", mass_kg=trial["station_with_TRF_credit_kg"],
                 mass_rows_sum_kg=sum_trial_kg, baseline_reconciliation_kg=base["mass_kg"] - sum_base_kg,
                 TRF_credits_verified=False, mass_rows=rows))


def main():
    base = read_yaml("design/hydraulics/station.t29c.yaml")
    base_mass_kg = base["mass_kg"]
    tf_dry_kg = next(row["mass_kg"] for row in base["mass_rows"] if row["id"] == "T25-TF_dry")
    tf_oil_kg = next(row["mass_kg"] for row in base["mass_rows"] if row["id"] == "T25-TF_oil")
    tf_new_dry_kg = tf_dry_kg * 83.26 / 80
    tf_new_oil_kg = 58.26 * RHO_OIL / 1000
    ledger = {}
    for length_m in (.5, 1., 2.):
        old_dry_kg, old_oil_kg = pipe_mass(108, 100, length_m)
        new_dry_kg, new_oil_kg = pipe_mass(60.3, 53.9, length_m)
        d1_dry_kg, d1_oil_kg = pipe_mass(54, 38, length_m)
        diffuser_dry_kg, diffuser_oil_kg = pipe_mass(208, 200, .05)
        flange_kg = 2 * annular_area_m2(95, 38) * .016 * RHO_STEEL
        or8_kg = (.065**2 * .040 - annular_area_m2(38, 0) * .020) * RHO_STEEL
        diffuser_lid_kg = annular_area_m2(208, 38) * .004 * RHO_STEEL
        rows = {"T25-TF_dry": tf_new_dry_kg - tf_dry_kg, "T25-TF_oil": tf_new_oil_kg - tf_oil_kg,
                "D1_pipe": d1_dry_kg, "D1_oil": d1_oil_kg, "D1_end_flange_envelopes": flange_kg,
                "OR8_block_envelope": or8_kg, "diffuser_body_and_end": diffuser_dry_kg + diffuser_lid_kg,
                "diffuser_oil": diffuser_oil_kg, "TRF_pipe_change_assumed": new_dry_kg - old_dry_kg,
                "TRF_oil_change_assumed": new_oil_kg - old_oil_kg, "XV_XVA_existing_hydraulic_hardware": 0.}
        delta_kg = sum(rows.values())
        no_credit_kg = delta_kg + old_dry_kg + old_oil_kg
        ledger[str(length_m)] = dict(mass_added_kg_by_row=rows, delta_with_TRF_credit_kg=delta_kg,
                                     station_with_TRF_credit_kg=base_mass_kg + delta_kg,
                                     delta_without_oil_credit_kg=delta_kg + old_oil_kg,
                                     delta_without_verified_TRF_credit_kg=no_credit_kg)
    write_trial_ledger(base, tf_new_dry_kg, tf_new_oil_kg, ledger["2.0"])
    trf_area_m2 = annular_area_m2(53.9, 0)
    trf_velocity_m_s = (265 / 60_000) / trf_area_m2
    trf_friction_bar = .035 * 2 / .0539 * RHO_OIL / 2 * trf_velocity_m_s**2 / 1e5
    t0 = base["reservoirs"]["T0"]
    outer_mm = t0["tank_dims_mm"]
    min_inventory_L = t0["low_trip_L"]
    min_level_mm = min_inventory_L * 1e6 / (outer_mm[0] * outer_mm[1])
    deaeration_level_mm = t0["deaeration"]["level_with_separate_cooling_path_L"] * 1e6 / (outer_mm[0] * outer_mm[1])
    design_velocity_m_s = (653 / 60_000) / annular_area_m2(38, 0)
    d1_volume_L = annular_area_m2(38, 0) * 2 * 1000
    d1_oil_compliance_mL_bar = d1_volume_L * 1e8 / 1.4e9
    write_json(DIAG / "round2_station.json", dict(
        base_kg=base_mass_kg, TF=dict(dry_kg=tf_new_dry_kg, oil_kg=tf_new_oil_kg, oil_L=58.26, gross_L=83.26),
        ledger_by_length_m=ledger, strength=[strength(54., 7.2), strength(54., 6.)],
        D1=dict(design_flow_L_min=653, design_velocity_m_s=design_velocity_m_s,
                length_m=2., oil_volume_L=d1_volume_L, oil_compliance_mL_bar=d1_oil_compliance_mL_bar),
        RV0_TRF=dict(bore_mm=53.9, flow_L_min=265, velocity_m_s=trf_velocity_m_s,
                     straight_pipe_drop_bar_at_2_m=trf_friction_bar),
        T0=dict(outer_dims_mm=outer_mm, low_trip_inventory_L=min_inventory_L,
                deaeration_reference_level_mm_above_bottom=deaeration_level_mm,
                minimum_flat_level_lower_bound_mm_above_bottom=min_level_mm,
                trial_diffuser_OD_mm=208, trial_diffuser_axial_mm=50,
                orientation="vertical axis, trial only", trial_top_mm_above_bottom=155,
                static_submergence_min_mm=min_level_mm - 155)))


if __name__ == "__main__":
    main()

