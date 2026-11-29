"""Reproduce the second-round decompression study without publishing a circuit."""

from copy import deepcopy

from cavitation import intake_screen
from cycle_checks import pilot_power_replay
from pilot_close import closure_screen, opening_screen
from round2_cycle import (
    CycleStudy, HERE, ROOT, make_params, qualification_diff, read_json, read_yaml, run_cli,
    thin_row, write_json, write_params,
)
from round2_hydraulics import candidate_model, drain_inventory, study_diameters


BASE_PATH = "calc/T-2.9c/params/params.t29c.yaml"
LEGACY = ROOT / "calc/T-2.9c"


def gate_file(input_path, output_path):
    command, exit_code = run_cli(input_path, output_path)
    results = read_json(output_path)
    assert results["overall"] == "PASS"
    gates = {row["id"]: row for row in results["gates"]}
    assert set(gates) == {"G-PFACE", "G-DOSE", "G-CYCLE"}
    return gates, {"command": command, "exit_code": exit_code,
                   "results": {name: row["status"] for name, row in gates.items()}}


def pilot_checks(params, gates, old_sources):
    model = params["cycle_model"]
    details = gates["details"]
    engineering = old_sources["engineering_screen"]
    zsf_cat = old_sources["catalogs"]["zsf_2020"]
    closing = closure_screen(model, details, zsf_cat, engineering)
    opening = opening_screen(model, details, zsf_cat, engineering)
    approach = intake_screen(model, engineering["physical_PF_length_m"], engineering["return_flow_L_min"])
    shift_cm3 = zsf_cat["pilot_volume_cm3"] + engineering["opening_extra_volume_cm3"]
    pilot = pilot_power_replay(params, details, shift_cm3, engineering["extra_pilot_leak_L_min_at_100_bar"])
    checks = {
        "zsf_closing_margin": closing["t_close_s_min_at_diameter_tolerance"] >= closing["t_close_s_required_with_margin"],
        "zsf_closes_before_prefill": closing["normal_from_stop_to_seat_upper_s"] <= closing["time_from_return_end_to_next_prefill_command_s"],
        "zsf_A_surge": closing["surge_portA_bar"] <= zsf_cat["port_A_max_bar"],
        "zsf_opening_budget": opening["t_open_s_upper"] <= opening["opening_budget_s"],
        "pilot_pressure": pilot["min_X150_bar"] >= model["pilot"]["low_bar"],
        "pilot_included_rms": pilot["rms_kW"] <= 30.,
    }
    return {"closing": closing, "opening": opening, "approach": approach, "replay": pilot,
            "checks": checks, "pressure_reserve_bar": pilot["min_X150_bar"] - model["pilot"]["low_bar"],
            "extra_pilot_volume_candidate_cm3": 0., "extra_pilot_energy_candidate_kJ": 0.}


def main():
    sources = read_yaml(HERE / "sources.yaml")
    data = sources["round_2"]
    base, circuit, cover = (read_yaml(p) for p in (
        BASE_PATH, sources["references"]["previous_scheme"]["path"], sources["references"]["cover"]["path"]))
    base_L = base["cycle_model"]["oil"]["cap_dead_L"]
    cover_L = cover["cycle_model"]["oil"]["cap_dead_L"]
    assert cover_L == 3.8158659398618378
    cycle = CycleStudy(base)
    initial = cycle.evaluate(base)["details"]["decompression"]
    volumes = {"0.8": base_L, "3.816": cover_L, "4.5": 4.5, "5.0": 5., "5.5": 5.5, "6.0": 6.}
    trials, transient_ref = study_diameters(base, circuit, sources, volumes, initial)
    # Round 2 targets Ø9.5. Use the closest value that passes the numerical
    # timing, shock and flow screens. The drain evidence is checked separately.
    target_mm = 9.5
    candidate_mm = min((d for d, row in trials.items() if row["timing_shock_flow_pass"]),
                       key=lambda d: (abs(d - target_mm), d))
    chosen = trials[candidate_mm]
    draft, cfg = candidate_model(base, candidate_mm, data, circuit)
    peak_L_min = chosen["upper_tolerance"]["3.816"]["Q_peak_L_min"]
    drain = drain_inventory(circuit, data["drain"], chosen["transient"], peak_L_min,
                            base["cycle_model"]["oil"]["density_kg_m3"])

    print(f"OR8 {candidate_mm:.2f} mm: {peak_L_min:.2f} L/min; drain {chosen['transient']['peak_TRF_bar']:.3f} bar",
          flush=True)
    nominal = make_params(base, base_L, cfg)
    with_cover = make_params(base, cover_L, cfg)
    param_cases = {"t29e": nominal, "cover": with_cover}
    gate_docs, gate_commands, param_diffs = {}, {}, {}
    for label, params in param_cases.items():
        input_path = write_params("t29e_candidate" + ("" if label == "t29e" else "_cover"), params)
        output_path = ROOT / ("gates.t29e" + ("" if label == "t29e" else "_cover") + ".json")
        gate_docs[label], gate_commands[label] = gate_file(input_path, output_path)
        param_diffs[label] = qualification_diff(base, read_yaml(input_path))
        envelope = gate_docs[label]["G-CYCLE"]["details"]["decompression"]
        trial = chosen["timing"]["0.8" if label == "t29e" else "3.816"]
        assert abs(envelope["t_to_eject_entry_s"] * 1000 - trial["t_entry_ms"]) < .01, envelope
    gate_rows = {label: thin_row(gate_docs[label]["G-CYCLE"], params) for label, params in param_cases.items()}
    assert gate_rows["t29e"]["cycle_s"] <= 5.915 and gate_rows["cover"]["cycle_s"] <= 5.98
    assert gate_rows["cover"]["binding"] == "allowance"

    print("G-CYCLE volume scans and budget refinement", flush=True)
    scan_volumes = [cover_L, 4., 4.5, 5., 5.5, 6., 6.5]
    scan = [cycle.case(nominal, volume_L)[0] for volume_L in scan_volumes]
    budgets = {}
    for label, model in (("t29e", nominal), ("t29c_ref", base)):
        for scenario, raised in (("a_TF55", False), ("b_TF_raised", True)):
            key = f"{label}_{scenario}"
            budgets[key] = cycle.budget(model, scan_volumes, key, tf_raised=raised)
    budget_b = budgets["t29e_b_TF_raised"]
    budget_params = read_yaml(budget_b["input"])
    adverse_source = read_yaml("calc/T-2.6/sources.yaml")["round2"]
    adverse = {name: cycle.adverse(params, adverse_source, name) for name, params in (
        ("t29c", base), ("t29c_matched_cover", make_params(base, cover_L)),
        ("cover", with_cover), ("budget_b", budget_params))}

    old_sources = read_yaml(LEGACY / "sources.yaml")
    accepted = read_json(LEGACY / "results.json")
    pilot = {label: pilot_checks(params, gate_docs[label]["G-CYCLE"], old_sources)
             for label, params in param_cases.items()}
    matched_ref = cycle.case(base, cover_L)[1]
    pilot["t29c_matched_cover"] = pilot_checks(matched_ref, cycle.evaluate(matched_ref), old_sources)
    for label in ("t29e", "cover", "t29c_matched_cover"):
        assert abs(pilot[label]["closing"]["surge_portA_bar"] - accepted["surge_portA_bar"]) < 1e-8
    pilot["comparison"] = {label: pilot[label]["replay"]["min_X150_bar"] - comparison
                           for label, comparison in (
                               ("t29e", accepted["pilot_replay"]["min_X150_bar"]),
                               ("cover", pilot["t29c_matched_cover"]["replay"]["min_X150_bar"]))}

    line_unqualified = [name for name, row in drain["elements"].items() if row["within_nominal"] is not True]
    assert line_unqualified
    result = {
        "task": "T-2.9e", "round": 2, "status": "STOP", "chosen": None,
        "diagnostic_candidate_mm": candidate_mm, "d_tol_mm": data["orifice"]["tolerance_mm"],
        "press_envelope": initial, "volume_cases_L": volumes, "diameters": trials,
        "transient_reference": transient_ref, "drain": drain, "line_unqualified": line_unqualified,
        "pilot": pilot, "gate_rows": gate_rows, "gate_commands": gate_commands, "params_diff": param_diffs,
        "scan": scan, "budgets": budgets, "adverse": adverse,
        "mass_added_kg": 0., "station_kg": accepted["station_kg"],
        "release": "Withheld by D-OP-29 and D-GK-33. Diagnostic candidate only.",
    }
    write_json(HERE / "results.json", result)


if __name__ == "__main__":
    main()
