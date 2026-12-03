"""Regenerate T-2.9g release and acceptance calculations."""
from copy import deepcopy
from math import ceil
import subprocess
import sys

from hydraulics import COVER_L, REFS, SOURCES, params_for, timing_cases
from pilot_close import closure_screen, opening_screen
from plant import layout, ledger, storage_and_drain
from release import (CIRCUIT, INTERLOCKS, STATION, build_circuit, build_interlocks,
                     build_station, model_inputs, save_yaml)
from round2_cycle import CycleStudy, HERE, ROOT, read_yaml, read_json, run_cli, thin_row, write_json
from draw_circuit import generate

DIAG = HERE / "release_checks"


def admissible(gate):
    return gate["status"] == "PASS" and gate["value"] <= 5.98 and gate["details"]["rms_power_kW"] <= 30.


def find_budget(lookup):
    lo, hi = 550, 630
    if not admissible(lookup(lo/100)[1]):
        lo = 381
    if admissible(lookup(hi/100)[1]):
        raise ValueError("budget search needs a higher nonpassing end point")
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if admissible(lookup(mid/100)[1]):
            lo = mid
        else:
            hi = mid
    return lo/100, hi/100


def legal_diff(base, trial):
    baseline, candidate = deepcopy(base), deepcopy(trial)
    dec, cfg = baseline["cycle_model"], candidate["cycle_model"]
    dec["decompression"] = cfg["decompression"]
    dec["oil"]["cap_dead_L"] = cfg["oil"]["cap_dead_L"]
    for key in ("oil_L", "gross_L"):
        dec["tank"][key] = cfg["tank"][key]
    assert cfg["process"]["unload_s"] >= dec["process"]["unload_s"]
    dec["process"]["unload_s"] = cfg["process"]["unload_s"]
    assert baseline == candidate


def adverse(study, inputs):
    params = deepcopy(inputs)
    model = params["cycle_model"]
    adverse_spec = read_yaml(REFS["adverse"])["round2"]
    combo = adverse_spec["adverse"]
    model["process"]["valve_switch_s"] = max(combo["valve_s"])
    model["process"]["unload_s"] = max(model["process"]["unload_s"], combo["unload_s"])
    model["pump"]["regulator_fraction"] = combo["regulator_fraction"]
    model["pump"]["motor_rpm"] = min(combo["rpm"])
    model["oil"]["temperature_C"] = adverse_spec["oil"]["hot_C"]
    gate = study.qualified(params)
    detail = gate["details"]
    phases_s = {key: detail["phases"][key]["end_s"] - detail["phases"][key]["start_s"]
                for key in ("prefill", "regen", "press", "gate_open", "eject", "return")}
    phases_s.update({key: detail["stages"][key][1] - detail["stages"][key][0]
                     for key in ("hold", "unload", "feed")})
    return dict(result=thin_row(gate, params), phases_s=phases_s)


def run_check(name, params_path, circuit_path, output_path, expected_code, interlocks=None):
    command = [sys.executable, "-B", "calc/T-2.9g/checks/" + name + "_check.py",
               "--params", params_path.relative_to(ROOT).as_posix(),
               "--circuit", circuit_path.relative_to(ROOT).as_posix(),
               "--out", output_path.relative_to(ROOT).as_posix()]
    if interlocks is not None:
        command.extend(["--interlocks", interlocks.relative_to(ROOT).as_posix()])
    completed = subprocess.run(command, cwd=ROOT, capture_output=True, encoding="utf-8")
    if completed.returncode != expected_code:
        raise RuntimeError((command, completed.returncode, completed.stderr, completed.stdout))
    return read_json(output_path), dict(command=command[2:], returncode=completed.returncode)


def main():
    DIAG.mkdir(exist_ok=True)
    study = CycleStudy()
    base = read_yaml(REFS["baseline_params"])
    cache = {}

    def lookup(cap_L):
        if cap_L not in cache:
            cache[cap_L] = params_for(study, base, cap_L)
        return cache[cap_L]

    lookup(COVER_L)
    budget_L, next_L = find_budget(lookup)
    print("G-CYCLE screen complete", budget_L, flush=True)
    inputs = {name: lookup(cap_L) for name, cap_L in (("cover", COVER_L), ("budget", budget_L))}
    releases = {name: gate["details"]["decompression"] for name, (_, gate) in inputs.items()}
    for params, _ in inputs.values():
        legal_diff(base, params)
    place = layout(SOURCES)
    candidate = build_circuit(SOURCES, place)
    logic = build_interlocks(SOURCES)
    storage = storage_and_drain(model_inputs(candidate, SOURCES), inputs["cover"][0]["cycle_model"], releases)
    candidate["elements"]["GDBD"]["Q_L_min"] = storage["drain_half_full_L_min"]
    for rail in ("BDG", "TBD"):
        candidate["lines"][rail]["Q_L_min"] = storage["drain_half_full_L_min"]
    save_yaml(CIRCUIT, candidate)
    save_yaml(INTERLOCKS, logic)
    station = ledger(SOURCES, place, storage)
    generate(candidate)
    timings = {}
    gates, calls, pilots = {}, {}, {}
    zsf = {}
    zsf_source = read_yaml("calc/T-2.9c/sources.yaml")
    for name, (params, gate) in inputs.items():
        cfg = params["cycle_model"]
        timings[name] = timing_cases(cfg, releases[name])
        max_ms = max(row["targets_ms"]["entry"] for row in timings[name])
        switch_s = cfg["process"]["valve_switch_s"]
        required_s = ceil((switch_s + max_ms/1000) * 1000) / 1000
        assert cfg["process"]["unload_s"] >= required_s, (name, max_ms, required_s)
        params_path = HERE / "params" / f"params.t29g_{name}.yaml"
        save_yaml(params_path, params)
        gate_path = ROOT / f"gates.t29g_{name}.json"
        command, rc = run_cli(params_path, gate_path)
        calls["gates_"+name] = dict(command=command, returncode=rc)
        report = read_json(gate_path)
        gates[name] = dict(thin_row(gate, params),
                           gate_status={row["id"]: row["status"] for row in report["gates"]},
                           t_entry_max_ms=max_ms, MOC_qualified_unload_s=required_s)
        pilots[name], calls["pilot_"+name] = run_check(
            "pilot", params_path, CIRCUIT, ROOT/f"checks.pilot.{name}.json", 0, INTERLOCKS)
        args = cfg, gate["details"], zsf_source["catalogs"]["zsf_2020"], zsf_source["engineering_screen"]
        zsf[name] = dict(opening=opening_screen(*args), closure=closure_screen(*args))
        print(name, "cycle", gate["value"], "entry", max_ms, "pilot", pilots[name]["X150_min_bar"], flush=True)

    cover_path = HERE / "params/params.t29g_cover.yaml"
    pilot_fault = deepcopy(logic)
    pilot_fault["pilot_reservation"]["independent_unloaders"] = False
    pilot_fault_path = DIAG / "mutation_coupled_pilot.yaml"
    save_yaml(pilot_fault_path, pilot_fault)
    mutant_pilot, calls["mutation_pilot"] = run_check(
        "pilot", cover_path, CIRCUIT, DIAG/"checks.pilot.mutation.json", 1, pilot_fault_path)

    # Check both volumes and use one sizing case, so head is based on the worst discharge.
    check_cfg_path = DIAG / "trf_cases.yaml"
    save_yaml(check_cfg_path, {name: params for name, (params, _) in inputs.items()})
    trf, calls["trf"] = run_check("trf", check_cfg_path, CIRCUIT, ROOT/"checks.trf.json", 0)
    print("P1 / P3", trf["P1_peak_gauge_bar"], trf["P3_collapse_peak_gauge_bar"], flush=True)

    low_BD = deepcopy(candidate)
    low_BD["elements"]["BD"]["bottom_z_mm"] -= 50
    low_BD_path = DIAG / "mutation_low_BD.yaml"
    save_yaml(low_BD_path, low_BD)
    low_result, calls["mutation_low_BD"] = run_check(
        "trf", check_cfg_path, low_BD_path, DIAG/"checks.trf.mutation_low_BD.json", 1)
    assert not low_result["criteria"]["BD_clearance"]

    no_BD = deepcopy(candidate)
    del no_BD["elements"]["BD"]
    del no_BD["elements"]["DFBD"]
    no_BD["lines"]["DLP"].update(length_m=2., ID_mm=100.)
    no_BD["elements"]["T0"]["ports"]["GD"] = "DLP"
    no_BD_path = DIAG / "mutation_no_BD.yaml"
    save_yaml(no_BD_path, no_BD)
    no_result, calls["mutation_no_BD"] = run_check(
        "trf", cover_path, no_BD_path, DIAG/"checks.trf.mutation_no_BD.json", 1)
    assert not no_result["criteria"]["BD_present"]
    assert not (no_result["criteria"]["p1"] and no_result["criteria"]["p3"])
    assert mutant_pilot["X150_min_bar"] is None or mutant_pilot["X150_min_bar"] < 120
    save_yaml(STATION, build_station(SOURCES, station, storage, gates, pilots))

    lp_cases = [(label, row) for label, rows in trf["scenarios"].items() for row in rows]
    adv_inputs = dict(t29c=base, t29e_budget=read_yaml("calc/T-2.9e/diagnostics/budget_t29e_b_TF_raised.yaml"))
    adv_inputs.update({name: params for name, (params, _) in inputs.items()})
    adverse_results = {name: adverse(study, params) for name, params in adv_inputs.items()}
    base_adverse = adverse_results["t29c"]
    for name, scenario in adverse_results.items():
        scenario["delta_cycle_s"] = scenario["result"]["cycle_s"] - base_adverse["result"]["cycle_s"]
        scenario["delta_phases_s"] = {phase: value - base_adverse["phases_s"][phase]
                                     for phase, value in scenario["phases_s"].items()}

    result = dict(status="DONE" if station["added_mass_kg"] <= 15 else "STOP", mounting=place, storage=storage,
                  station={k: v for k, v in station.items() if k != "mass_rows"},
                  mass_delta_kg_by_row={row["id"]: row["delta_kg"] for row in station["mass_rows"] if row["delta_kg"] or row["id"].startswith("T29G-")},
                  gate_commands=calls, gates=gates, cap_dead_budget_L=budget_L, cap_dead_next_L=next_L,
                  budget_scan={str(cap_L): thin_row(gate, params) for cap_L, (params, gate) in sorted(cache.items())},
                  q_MD_worst_L_min=max(row["Q_MD_peak_L_min"] for _, row in lp_cases),
                  cover_dp_dt_worst_bar_ms=max(row["dp_dt_bar_ms"] for row in trf["scenarios"]["cover"]),
                  D1_max_gauge_bar=max(row["D1"]["peak_bar"] for _, row in lp_cases),
                  q_OR8_worst_L_min=max(row["Q_OR8_peak_L_min"] for _, row in lp_cases),
                  timing=timings, pilot={name: {k: v for k, v in result.items() if k != "grids"}
                                       for name, result in pilots.items()},
                  trf={k: v for k, v in trf.items() if k not in ("scenarios", "convergence")},
                  convergence=trf["convergence"],
                  adverse=adverse_results, inherited_ZSF=zsf,
                  mutations=dict(coupled_pilot={k: v for k, v in mutant_pilot.items() if k != "grids"},
                                 no_BD={k: v for k, v in no_result.items() if k != "scenarios"},
                                 low_BD=dict(status=low_result["status"], criteria=low_result["criteria"],
                                             clearance_mm=low_result["BD_clearance_mm"])))
    write_json(HERE / "results.json", result)


if __name__ == "__main__":
    main()
