"""Run and summarize the T-2.9f round-two diagnostics."""
from argparse import ArgumentParser
from hashlib import sha256
from subprocess import run
import sys

from diagnostics.probe import BASE, COVER_L
from round2_cycle import DIAG, ROOT, read_json, read_yaml, write_json

SCRIPTS = ("round2_transient_audit", "round2_boundary_probe", "round2_cycle_probe", "round2_front_sensitivity",
           "round2_station", "round2_refs")
OUTPUTS = (
    "round2_transient_audit.json", "round2_boundary_probe.json", "round2_cycle_pilot.json",
    "round2_front_sensitivity.json",
    "round2_station.json", "round2_station_trial.yaml", "round2_reference.json", "round2_circuit_t29c.json",
    "gates.round2_trial_cover.json", "gates.round2_trial_budget.json", "round2_trial_cover.yaml",
    "round2_trial_budget.yaml",
)


def run_diagnostics():
    for script in SCRIPTS:
        path = (DIAG / f"{script}.py").relative_to(ROOT).as_posix()
        print(path, flush=True)
        run([sys.executable, "-B", path], cwd=ROOT, check=True)


def maximum_collapse(rows):
    return max((row["collapse_peak_bar"] for row in rows if row["collapse_peak_bar"] is not None), default=None)


def pipe_summary(rows):
    return {
        "peak_bar": max(row["peak_bar"] for row in rows),
        "min_abs_bar": min(row["min_abs_bar"] for row in rows),
        "cavity_max_mL": max(row["cavity_max_mL"] for row in rows),
        "collapse_peak_bar": maximum_collapse(rows),
        "cavity_at_end_max_mL": max(row["cavity_at_end_mL"] for row in rows),
    }


def transient_summary(rows):
    worst_d1 = max(rows, key=lambda row: row["D1"]["peak_bar"])
    return {
        "D1": pipe_summary([row["D1"] for row in rows]),
        "LP": pipe_summary([row["LP"] for row in rows]),
        "worst_D1": worst_d1["case"],
        "worst_D1_peak_ms": worst_d1["D1"]["peak_ms"],
        "Q_MD_peak_L_min": max(row["Q_MD_peak_L_min"] for row in rows),
        "Q_OR8_peak_L_min": max(row["Q_OR8_peak_L_min"] for row in rows),
        "dp_dt_bar_ms": max(row["dp_dt_bar_ms"] for row in rows),
        "failed_cases": {key: sum(not row["checks"][key] for row in rows) for key in rows[0]["checks"]},
        "cases": len(rows),
    }


def legacy_summary(rows):
    keys = sorted({(row["opening_ms"], row["scenario"]) for row in rows})
    result = {}
    for open_ms, scenario in keys:
        case = f"{open_ms:g}ms_{scenario}"
        subset = [row for row in rows if row["opening_ms"] == open_ms and row["scenario"] == scenario
                  and row["cavity_pressure_abs_bar"] == .02]
        representative = [row for row in subset if row["cells"] == 32]
        result[case] = dict(
            min_abs_bar=min(row["min_abs_bar"] for row in representative),
            cavity_max_mL=max(row["cavity_total_mL"] for row in representative),
            collapse_peak_bar=maximum_collapse(representative),
            peak_bar=max(row["peak_bar"] for row in representative),
            collapse_by_cells_bar={str(cells): maximum_collapse([row for row in subset if row["cells"] == cells])
                                   for cells in (16, 32, 64)},
        )
    return result


def param_diff(params):
    baseline = read_yaml(BASE)
    assert baseline | {"cycle_model": params["cycle_model"]} == params
    before, after = baseline["cycle_model"], params["cycle_model"]
    assert before.keys() == after.keys()
    changes = {}
    for section in before:
        if before[section] == after[section]:
            continue
        assert before[section].keys() == after[section].keys()
        for key in before[section]:
            if before[section][key] != after[section][key]:
                changes[f"{section}.{key}"] = [before[section][key], after[section][key]]
    supported = {"oil.cap_dead_L", "tank.oil_L", "tank.gross_L", "decompression.path", "process.unload_s"}
    assert changes.keys() <= supported
    assert params["cycle_model"]["decompression"]["path"][2] == {"kind": "orifice", "d_mm": 9.5, "cd": .62}
    assert params["cycle_model"]["decompression"]["path"][0]["Q_max_L_min"] == 1100
    return changes


def adverse_summary(data):
    phases = {name: case["phases_s"] for name, case in data.items()}
    detailed_phases = {name: case["stages"] for name, case in data.items()}
    reference = phases["T-2.9c"]
    reference_regen = detailed_phases["T-2.9c"]["regen"]
    baseline_regen_stage_s = reference_regen[1] - reference_regen[0]
    deltas = {}
    for name, row in phases.items():
        delta = {key: value - reference[key] for key, value in row.items()}
        start_s, end_s = detailed_phases[name]["regen"]
        regen_stage_delta_s = end_s - start_s - baseline_regen_stage_s
        # The gate's regen stage includes closed-port compression before the
        # motion recorded separately under details.phases.regen.
        delta["close_prefill_and_compress"] = regen_stage_delta_s - delta["regen"]
        delta["remaining_s"] = delta["cycle_s"] - sum(value for key, value in delta.items() if key != "cycle_s")
        assert abs(delta["remaining_s"]) < 1e-8
        deltas[name] = delta
    return dict(phases_s=phases, decomposition_s=deltas, stages=detailed_phases)


def pilot_summary(pilot):
    return {name: {variant: {
        "status": "PASS" if all(row["P2"] == "PASS" for row in grids) else "FAIL",
        "min_bar": None if any(row["min_bar"] is None for row in grids) else min(row["min_bar"] for row in grids),
        "unload_min_bar": None if any(row["by_phase"]["unload"]["min_bar"] is None for row in grids)
        else min(row["by_phase"]["unload"]["min_bar"] for row in grids),
        "worst_rms_kW": max(row["max_rms_kW"] for row in grids),
        "grids": grids,
    } for variant, grids in variants.items()} for name, variants in pilot.items()}


def load_results():
    audit = read_json(DIAG / "round2_transient_audit.json")
    critical = read_json(DIAG / "round2_boundary_probe.json")
    cycle = read_json(DIAG / "round2_cycle_pilot.json")
    refs = read_json(DIAG / "round2_reference.json")
    station = read_json(DIAG / "round2_station.json")
    mass = station["ledger_by_length_m"]["2.0"]
    cases = audit["scenarios"]
    auditable_cases = {case["case"]["cap_dead_L"] for case in cases}
    assert auditable_cases == {COVER_L, cycle["budget_L"]}
    envelope = transient_summary(cases)
    lengths = sorted({item["case"]["D1"][0] for item in cases})
    by_length = {str(length_m): transient_summary([item for item in cases if item["case"]["D1"][0] == length_m])
                 for length_m in lengths}
    by_event = {event: transient_summary([item for item in cases if item["case"]["scenario"] == event])
                for event in dict.fromkeys(item["case"]["scenario"] for item in cases)}
    by_grid = {str(dx_m): transient_summary([item for item in cases if item["case"]["dx_m"] == dx_m
                                            and item["case"]["D1"] == [2., 38., 8.]
                                            and item["case"]["floor_abs_bar"] == .02])
               for dx_m in (.025, .0125, .00625)}
    legacy = legacy_summary(refs["legacy_trf"])
    mutations = {
        "OR8_upstream_2m": {"peak_bar": max(row["peak_bar"] for row in refs["OR8_upstream_mutation"]),
                            "collapse_peak_bar": maximum_collapse(refs["OR8_upstream_mutation"])},
        "D1_wall_6mm": {"weld_fatigue_factor": station["strength"][1]["weld_fatigue_factor"]},
    }
    mutations["OR8_upstream_2m"]["status"] = (
        "FAIL" if mutations["OR8_upstream_2m"]["peak_bar"] > audit["limits"]["LP_peak_bar"] else "PASS")
    mutations["D1_wall_6mm"]["status"] = (
        "FAIL" if mutations["D1_wall_6mm"]["weld_fatigue_factor"] < 1 else "PASS")
    pilot = pilot_summary(cycle["pilot"])
    mutations["coupled_XV_XVA"] = {name: rows["inherited"]["status"] for name, rows in pilot.items()}
    assert mutations["OR8_upstream_2m"]["status"] == mutations["D1_wall_6mm"]["status"] == "FAIL"
    assert set(mutations["coupled_XV_XVA"].values()) == {"FAIL"}
    nominated = {label: cycle["volume"][str(volume)] for label, volume in
                 (("cover", COVER_L), ("budget", cycle["budget_L"]))}
    gate_runs = {}
    for label, invocation in cycle["gate_runs"].items():
        gate_file = DIAG / f"gates.round2_trial_{label}.json"
        params_file = DIAG / f"round2_trial_{label}.yaml"
        gate = read_json(gate_file)
        statuses = {row["id"]: row["status"] for row in gate["gates"]}
        assert statuses == dict.fromkeys(("G-PFACE", "G-DOSE", "G-CYCLE"), "PASS")
        params = read_yaml(params_file)
        cfg = params["cycle_model"]
        assert cfg["tank"]["oil_L"] == station["TF"]["oil_L"]
        assert cfg["tank"]["gross_L"] == station["TF"]["gross_L"]
        assert cfg["process"]["unload_s"] == nominated[label]["unload_s"]
        assert cfg["oil"]["cap_dead_L"] == nominated[label]["cap_dead_L"]
        gate_runs[label] = invocation | dict(gates=statuses, params_diff=param_diff(params), station_TF_match=True)
    check_circuit = read_json(DIAG / "round2_circuit_t29c.json")["circuit"]
    assert check_circuit["defects"] == 0 and check_circuit["passed"]
    assert envelope["failed_cases"]["D_GK_33"] > 0
    assert envelope["failed_cases"]["R2_D1"] > 0
    result = {
        "round": 2, "status": "STOP", "release": None,
        "stop_reasons": ["R2_D1_unqualified", "D_GK_33_dp_dt_exceeded", "MD_transient_flow_above_1100_L_min",
                         "baseline_TRF_mass_credit_unverified"],
        "t_ramp_ms": 0, "MD_response_ms": 11,
        "t_entry_ms": {name: row["t_entry_ms"] for name, row in nominated.items()}
        | {"3.816": nominated["cover"]["t_entry_ms"]},
        "t_guard_ms": {name: row["t_guard_ms"] for name, row in nominated.items()},
        "unload_s": {name: row["unload_s"] for name, row in nominated.items()},
        "cycle_s": {name: row["cycle_s"] for name, row in nominated.items()},
        "rms_kW": {name: row["rms_kW"] for name, row in nominated.items()}
        | {"with_pilot": {name: v["sections"]["worst_rms_kW"] for name, v in pilot.items()}},
        "X150_min_bar": {name: v["sections"]["min_bar"] for name, v in pilot.items()},
        "X150_unload_min_bar": {name: v["sections"]["unload_min_bar"] for name, v in pilot.items()},
        "TRF": {"function": "RV0 only", "DN": 50, "L_m": 2., "peak_bar_by_L": None,
                "post_OR8_peak_bar_by_D1_L": {length: row["LP"]["peak_bar"] for length, row in by_length.items()},
                **station["RV0_TRF"]},
        "decompression_pressure": {"limits": audit["limits"], "envelope": envelope, "by_length": by_length,
                                   "by_event": by_event, "nominal_2m_by_dx_m": by_grid,
                                   "incoming_front": audit["incoming_front"], "critical_boundary_sensitivity": critical,
                                   "T-2.9c": legacy},
        "diagnostic_timing": {name: {key: row[key] for key in ("gate_t_entry_initial_ms", "t_entry_ms", "lumped_ms",
                                                             "d1_effect_ms", "independent_close_reserve")}
                              for name, row in nominated.items()},
        "cap_dead_budget_L": cycle["budget_L"], "cap_dead_budget_qualified_for_release": False,
        "cycle_scan": {k: {field: value for field, value in row.items() if field != "moc"}
                       for k, row in cycle["volume"].items()},
        "front_sensitivity": read_json(DIAG / "round2_front_sensitivity.json")["table"],
        "TF": station["TF"],
        "mass_added_kg_by_row": mass["mass_added_kg_by_row"], "mass_added_kg": mass["delta_with_TRF_credit_kg"],
        "station_kg": mass["station_with_TRF_credit_kg"], "mass_credits_verified": False,
        "mass_added_without_verified_TRF_credit_kg": mass["delta_without_verified_TRF_credit_kg"],
        "station_screen": station,
        "pilot": pilot, "pilot_baseline_T29c": cycle["baseline_pilot"],
        "adverse": adverse_summary(cycle["adverse"]), "zsf": cycle["zsf"],
        "gates": gate_runs, "check_circuit": check_circuit, "interlock_tests": refs["interlocks"],
        "checks": {"pilot": {name: row["sections"]["status"] for name, row in pilot.items()},
                   "trf": {"status": "FAIL", "failed_cases": envelope["failed_cases"]},
                   "scope": "diagnostic calculations; release CLI checks not run",
                   "mutations": mutations},
    }
    for field in ("min_abs_bar", "cavity_max_mL", "collapse_peak_bar"):
        output_key = {"min_abs_bar": "TRF_min_abs_bar", "cavity_max_mL": "cavity_volume_mL"}.get(field, field)
        result[output_key] = {
            "T-2.9c": {label: row[field] for label, row in legacy.items()},
            "T-2.9f": {label: {line: row[line][field] for line in ("D1", "LP")} for label, row in by_event.items()},
        }
    return result


def summarize():
    from render_round2_report import render

    results = load_results()
    write_json(DIAG.parent / "results.json", results)
    write_json(ROOT / "metrics.json", results)
    report = render(results)
    assert "?" not in report and "\ufffd" not in report
    (ROOT / "report.md").write_text(report, encoding="utf-8", newline="\n")
    return results


def fingerprints():
    paths = [DIAG / name for name in OUTPUTS]
    paths.extend((DIAG.parent / "results.json", ROOT / "metrics.json", ROOT / "report.md"))
    return {p.relative_to(ROOT).as_posix(): sha256(p.read_bytes()).hexdigest() for p in paths}


def main():
    parser = ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--summarize", action="store_true", help="use existing round-two data")
    mode.add_argument("--repeat", action="store_true", help="compare regenerated data to a completed run")
    args = parser.parse_args()
    prior = fingerprints() if args.repeat else None
    if not args.summarize:
        run_diagnostics()
    result = summarize()
    hashes = fingerprints()
    comparison = None if prior is None else hashes == prior
    write_json(ROOT / "self_check.json", dict(
        status="STOP", round=2, gate_runs=result["gates"], interlocks=result["interlock_tests"],
        circuit={"baseline_defects": result["check_circuit"]["defects"],
                 "baseline_mutations": result["check_circuit"]["mutations"]["rejected"]},
        diagnostic_checks=result["checks"], release_tests="blocked by R2 and D-GK-33",
        reproducibility=dict(byte_identical_on_repeat=comparison, sha256=hashes),
        report_encoding=dict(utf8=True, question_marks=0, replacement_characters=0),
    ))
    if comparison is False:
        raise RuntimeError([key for key, val in hashes.items() if prior.get(key) != val])


if __name__ == "__main__":
    main()
