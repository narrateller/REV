"""Screen shortening, upsizing and protection on the depot return line."""

from itertools import product
from pathlib import Path
from math import pi
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from round2_cycle import CycleStudy, ROOT, read_yaml, write_json
from diagnostics.probe import BASE, COVER_L, make_params
from diagnostics.trf_model import simulate


def geometry_mass(base, sources):
    station = read_yaml("design/hydraulics/station.t29c.yaml")
    ledger = {row["id"]: row for row in station["mass_rows"]}
    rho = base["cycle_model"]["oil"]["density_kg_m3"]
    dry_delta_kg = ledger["T25-TF_dry"]["mass_kg"] * (83.26 / 80 - 1)
    oil_delta_kg = (58.26 - 55) * rho / 1000
    pipes = sources["round2"]["inventory"]["parts"]
    # Different parts of the station ledger group the inherited TRF within
    # a reserve instead of listing its as-built length and wall separately.
    dry_step_kg_m = pipes["cap_fill_pipe"]["kg_per_m"] - pipes["annular_fill_pipe"]["kg_per_m"]
    wet_step_kg_m = pi / 4 * (.125**2 - .100**2) * rho
    return {
        "base_station_kg": station["mass_kg"], "TF_dry_kg": ledger["T25-TF_dry"]["mass_kg"] + dry_delta_kg,
        "TF_oil_kg": ledger["T25-TF_oil"]["mass_kg"] + oil_delta_kg,
        "TF_dry_added_kg": dry_delta_kg, "TF_oil_added_kg": oil_delta_kg,
        "TF_oil_L": 58.26, "TF_gross_L": 83.26, "remaining_before_TRF_and_pilot_kg": 10 - dry_delta_kg - oil_delta_kg,
        "DN125_same_length_dry_added_kg_per_m": dry_step_kg_m,
        "DN125_same_length_oil_added_kg_per_m": wet_step_kg_m,
        "DN125_2m_and_TF_added_kg": dry_delta_kg + oil_delta_kg + 2 * (dry_step_kg_m + wet_step_kg_m),
        "HYDAC_SB330_20L_dry_added_kg": 63 - ledger["T25-AX"]["mass_kg"],
    }


def main():
    base = read_yaml(BASE)
    study = CycleStudy()
    prior_gate = study.qualified(base)["details"]["decompression"]
    cfg = make_params(base, COVER_L)["cycle_model"]
    release = dict(prior_gate, cap_volume_L=prior_gate["cap_volume_L"] + COVER_L - .8)
    out = ROOT / "calc/T-2.9f/diagnostics"
    scans = []
    for (ramp_ms, diameter, lengths), temperature_C, front in product(
        [(20., 125, (.5,)), (21., 125, (.5,)), (22., 125, (.5,)), (25., 125, (.5,)), (32., 100, (.5, 1., 1.5, 2.)), (55., 100, (.5, 1., 1.5, 2.)),
         (82., 125, (.5, 1., 1.5, 2.)), (85., 125, (2.,)), (90., 125, (2.,)),
         (125., 100, (2.,)), (0., 100, (2.,))],
        (30, 55), ("edge_area", "linear_flow"),
    ):
        for length_m in lengths:
            case = dict(opening_ms=ramp_ms, diameter_mm=9.52, length_m=length_m, ID_mm=diameter,
                        front=front, temperature_C=temperature_C, cells=16, closing_ms=11.,
                        cavity_pressure_abs_bar=.02, close_at_ms=230.)
            scans.append(simulate(cfg, release, case))
    for (ramp_ms, length_m, volume_L), temperature_C, front in product(
            [(82., 2., 4.01), (85., 2., 4.01), (21., .5, 5.5), (22., .5, 5.5)],
            (30, 55), ("edge_area", "linear_flow")):
        case = dict(opening_ms=ramp_ms, diameter_mm=9.52, length_m=length_m, ID_mm=125,
                    front=front, temperature_C=temperature_C, cells=16, closing_ms=11.,
                    cavity_pressure_abs_bar=.02, close_at_ms=230.)
        envelope = dict(prior_gate, cap_volume_L=prior_gate["cap_volume_L"] + volume_L - .8)
        scans.append(dict(cap_dead_L=volume_L, **simulate(cfg, envelope, case)))
    write_json(out / "trf_opening_scan.json", scans)
    print("Opening scan completed", flush=True)
    scenarios = []
    for (name, cfg_now, release_now, diameter_mm, bore_mm, length_m, ramp_ms, close_ms), temp in product(
        [("t29c_nominal", base["cycle_model"], prior_gate, 8.5, 100, 2., 0., 130.),
         ("t29c_nominal_11ms_flow_reference", base["cycle_model"], prior_gate, 8.5, 100, 2., 11., 130.),
         ("t29c_cover", base["cycle_model"], release, 8.5, 100, 2., 0., 151.),
         ("t29f_DN125_2m", cfg, release, 9.52, 125, 2., 82., 162.),
         ("t29f_DN125_0p5m", cfg, release, 9.52, 125, .5, 22., 138.)],
        (30, 55),
    ):
        front = "linear_flow" if "reference" in name else "edge_area"
        setup = dict(opening_ms=ramp_ms, diameter_mm=diameter_mm, ID_mm=bore_mm, length_m=length_m,
                     front=front, temperature_C=temp, cavity_pressure_abs_bar=.02)
        opening = simulate(cfg_now, release_now, dict(setup, cells=32, close_at_ms=close_ms,
                                                     closing_ms=11.))
        fault_ms = opening["Q_peak_at_ms"] + opening["step_us"] * .001
        for (scenario, close_at_ms, closing_ms, added_head_m, ideal), cavity_bar, cells in product(
            [("normal_close", close_ms, 11., 0., False),
             ("power_loss_near_end", close_ms, 0., 0., False),
             ("power_loss_peak_flow", fault_ms, 0., 0., False),
             ("power_loss_peak_flow_submerged", fault_ms, 0., .3, False),
             ("power_loss_peak_flow_ideal_inlet_makeup", fault_ms, 0., 0., True)],
            (.02, .30), (16, 32),
        ):
            args = dict(setup, cells=cells, cavity_pressure_abs_bar=cavity_bar, close_at_ms=close_at_ms,
                        closing_ms=closing_ms, added_head_m=added_head_m, ideal_makeup=ideal)
            scenarios.append(dict(configuration=name, scenario=scenario, **simulate(cfg_now, release_now, args)))
        print(name, temp, hazard_summary(scenarios, name, temp), flush=True)
    write_json(out / "trf_cavities.json", scenarios)


def hazard_summary(rows, name, temp):
    results = {}
    for row in rows:
        if row["configuration"] == name and row["temperature_C"] == temp and row["cells"] == 32 \
                and row["cavity_pressure_abs_bar"] == .02:
            results[row["scenario"]] = tuple(round(row[k], 3) if row[k] is not None else None
                                              for k in ("min_abs_bar", "cavity_total_mL", "collapse_peak_bar",
                                                        "peak_bar", "ideal_makeup_peak_L_min"))
    return results


if __name__ == "__main__":
    main()
