"""Reproduce the T-2.9d engineering release and gate reports."""

import json
import os
import re
import subprocess
import sys
from math import pi, sin
from pathlib import Path
from runpy import run_path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree

import yaml

from build_scheme import DESIGN, generate as generate_scheme
from cavitation import intake_screen
from check_circuit import evaluate as check_candidate
from cycle_checks import check_early_opening, pilot_power_replay
from draw_circuit import generate as draw
from ma_interface import calculate as ma_interface
from mass import generate as generate_mass
from pilot_close import closure_screen, opening_screen
from report import render
from transient import BAR_PA, line_response, wave_speed


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
BASELINE = ROOT / "calc/T-2.9b"
PARAMS = BASELINE / "params/params.t29b.yaml"
GATES = ("G-PFACE", "G-DOSE", "G-CYCLE")
DIAGNOSTIC_PARAMS = HERE / "params/params.t29c.yaml"


def read_yaml(path):
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
                    encoding="utf-8", newline="\n")


def run_python(*args):
    result = subprocess.run(
        [sys.executable, "-B", *args], cwd=ROOT, capture_output=True, text=True,
        encoding="utf-8", env=os.environ | {
            "PYTHONDONTWRITEBYTECODE": "1", "PYTHONIOENCODING": "utf-8",
            "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
        },
    )
    if result.returncode:
        raise RuntimeError(result.stdout + result.stderr)
    return result.stdout


def run_gates(params, out):
    run_python("ops/gates/calc_gates.py", "--params", str(params.relative_to(ROOT)),
               "--criteria", "ops/criteria/design_criteria.yaml",
               "--gates", ",".join(GATES), "--out", str(out))
    return {row["id"]: row for row in read_json(out)["gates"]}


def check_baseline(directory):
    gate_path = directory / "gates.json"
    circuit_path = directory / "circuit.json"
    gate_rows = run_gates(PARAMS, gate_path)
    run_python("calc/T-2.9b/check_circuit.py", "--out", str(circuit_path))
    # Run the complete frozen test suite with only its temporary output redirected.
    baseline_test = (BASELINE / "test_interlocks.py").read_text(encoding="utf-8")
    test_path = directory / "test_interlocks.py"
    fixture_dir = 'TemporaryDirectory(prefix="test_interlocks_", dir=HERE)'
    assert baseline_test.count(fixture_dir) == 1
    test_path.write_text(f"import sys\nsys.path.insert(0, {str(BASELINE)!r})\n" + baseline_test.replace(
        fixture_dir, 'TemporaryDirectory(prefix="test_interlocks_", dir=Path(__file__).parent)'),
        encoding="utf-8")
    test_output = run_python("-m", "pytest", "-q", "-p", "no:cacheprovider",
                             "--basetemp", str(directory / "pytest"),
                             str(test_path))
    circuit = read_json(circuit_path)["circuit"]
    passed = int(re.search(r"(\d+) passed", test_output)[1])
    return gate_rows, circuit, passed


def qualify_params():
    baseline = read_yaml(PARAMS)
    candidate = read_yaml(DIAGNOSTIC_PARAMS)
    valves = candidate["cycle_model"]["valves"]
    changed = {}
    for name in ("mf_rated_L_min", "mf_rated_drop_bar"):
        original = baseline["cycle_model"]["valves"][name]
        changed[name] = {"before": original, "after": valves[name]}
        valves[name] = original
    assert candidate == baseline
    assert valves["fill_pipe"]["length_m"] == 1.0
    return changed


def verify_characteristics(model, engineering):
    baseline_stop = run_path(str(BASELINE / "transient.py"))["stop"]
    length_m = engineering["physical_PF_length_m"]
    bore_m = model["valves"]["fill_pipe"]["cap_ID_mm"] / 1000
    density = model["oil"]["density_kg_m3"]
    speed_m_s = wave_speed(density, model["oil"]["bulk_modulus_Pa"], bore_m, .004)
    flow_m3_s = -engineering["return_flow_L_min"] / 60_000
    duration_s = .086
    makeup_share = 1 - (200 / 280)**2
    tank = model["tank"]
    gas_m3 = (tank["gross_L"] - tank["oil_L"]) / 1000
    ambient_bar = tank["ambient_bar"]
    initial_Pa = (ambient_bar + tank["gauge_bar"] - tank["band_bar"]) * BAR_PA

    def sine_profile(time_s):
        return 1 - sin(pi / 2 * time_s / duration_s) if time_s < duration_s else 0.

    old = baseline_stop(length_m, pi * bore_m**2 / 4, speed_m_s, density,
                        flow_m3_s, duration_s, makeup_share, gas_m3, initial_Pa,
                        1.4, ambient_bar * BAR_PA, 64)
    new = line_response(length_m, bore_m, speed_m_s, density, flow_m3_s, sine_profile,
                        duration_s, initial_Pa, 64, gas_m3=gas_m3, makeup_fraction=makeup_share)
    expected = {"port_min_abs_bar": old["port_min_abs_bar"],
                "port_max_abs_bar": old["port_peak_gauge_bar"] + ambient_bar,
                "far_max_abs_bar": old["tf_peak_gauge_bar"] + ambient_bar}
    difference_bar = max(abs(new[key] - expected[key]) for key in expected)
    assert difference_bar < 1e-10
    return difference_bar


def compact_gates(rows):
    return {name: {field: rows[name][field] for field in ("status", "value", "unit")}
            for name in GATES}


def phase_comparison(baseline, candidate):
    return {
        name: {
            tag: {"duration_s": row["end_s"] - row["start_s"],
                  "peak_speed_m_s": row["peak_speed_m_s"]}
            for tag, gate in (("t29b", baseline), ("t29c", candidate))
            for row in (gate["phases"][name],)
        }
        for name in ("return", "gate_close", "pre_up")
    }


def run_interlocks(directory):
    stdout = run_python("-m", "pytest", "-q", "-p", "no:cacheprovider",
                        "--basetemp", str(directory / "pytest-t29c"),
                        "calc/T-2.9c/test_interlocks.py")
    return int(re.search(r"(\d+) passed", stdout)[1])


def check_svg():
    svg = (DESIGN / "T-2.9c_circuit.svg").read_text(encoding="utf-8")
    root = ElementTree.fromstring(svg)
    ids = [element.attrib["id"] for element in root.iter() if "id" in element.attrib]
    targets = [element.attrib["href"][1:] for element in root.iter() if element.get("href", "").startswith("#")]
    assert len(ids) == len(set(ids)) and set(targets) <= set(ids)
    assert "?" not in svg
    return len(targets)


def generate():
    changes = qualify_params()
    params = read_yaml(DIAGNOSTIC_PARAMS)
    sources = read_yaml(HERE / "sources.yaml")
    catalogue = sources["catalogs"]["zsf_2020"]
    engineering = sources["engineering_screen"]
    cm = params["cycle_model"]
    r2 = read_json(ROOT / "ops/reports/T-2.9c/r2/metrics.json")
    gates = run_gates(DIAGNOSTIC_PARAMS, ROOT / "gates.t29c.json")
    reference = gates["G-CYCLE"]["details"]
    assert all(row["status"] == "PASS" for row in gates.values())
    assert reference["cycle_s"] <= 5.95 and reference["rms_power_kW"] <= 30.
    assert reference["fill"]["cap_exhaust_bar"] <= cm["valves"]["mf_exhaust_budget_bar"]
    assert r2["zsf_return_flow_L_min"] <= r2["zsf_max_L_min"]
    assert r2["zsf_dp_hot_bar"] <= sources["catalogs"]["zsf_ng125_reverse"]["hot_limit_bar"]
    assert cm["oil"]["bulk_modulus_Pa"] <= 1.4e9
    hot_fit = [{"flow_L_min": row["flow_L_min"], "r2_drop_bar": row["design_dp_bar"],
                "gate_fit_bar": cm["valves"]["mf_rated_drop_bar"] *
                (row["flow_L_min"] / cm["valves"]["mf_rated_L_min"])**2}
               for row in r2["zsf_reverse_estimate"]["conditions"] if row["temperature_C"] == 50]
    assert all(row["gate_fit_bar"] >= row["r2_drop_bar"] for row in hot_fit)

    opening = opening_screen(cm, reference, catalogue, engineering)
    assert opening["t_open_s_upper"] <= opening["opening_budget_s"], opening
    t29b_circuit = read_yaml(DESIGN / "T-2.9b_circuit.yaml")
    ejection = check_early_opening(params, reference, t29b_circuit, engineering)
    assert ejection["entry_proof_nominal_passed"], ejection
    closure = closure_screen(cm, reference, catalogue, engineering)
    assert closure["t_close_s_min"] >= closure["t_close_s_required_with_margin"], closure
    assert closure["t_close_s_min_at_diameter_tolerance"] >= closure["t_close_s_required_with_margin"]
    assert closure["t_close_s_max_at_diameter_tolerance"] + engineering["pilot_close_command_response_s"] <= 1.05
    assert closure["normal_from_stop_to_seat_upper_s"] <= closure["time_from_return_end_to_next_prefill_command_s"]
    assert closure["surge_portA_bar"] <= catalogue["port_A_max_bar"], closure
    assert closure["min_abs_portA_bar"] >= cm["tank"]["minimum_abs_bar"], closure
    supply = intake_screen(cm, engineering["physical_PF_length_m"], reference["fill"]["cap_intake_max_L_min"])
    assert min(row["chamber_A_abs_bar"] for row in supply) >= cm["tank"]["minimum_abs_bar"]
    pilot = pilot_power_replay(
        params, reference, opening["pilot_fill_volume_cm3"], engineering["extra_pilot_leak_L_min_at_100_bar"])
    assert pilot["rms_kW"] <= 30 and pilot["min_X150_bar"] >= opening["pilot_supply_floor_bar"], pilot
    assert pilot["max_cycle_s"] == reference["cycle_s"] and opening["added_cycle_s"] == 0.
    replay_delta_bar = verify_characteristics(cm, engineering)

    ma = ma_interface(t29b_circuit, read_json(ROOT / "calc/T-2.2j/results.json"))
    assert ma["candidate_average_coincidence_velocity_m_s"] <= ma["pressure_velocity_m_s"]
    generate_scheme(ma, opening["opening_budget_s"])
    station, mass, added_kW = generate_mass(sources)
    assert mass["station_delta_pass"], mass
    assert station["cooling"]["installed_with_air_option_kW"] <= 35.1
    installed_with_pilot_kW = reference["installed_kW"] + added_kW
    assert installed_with_pilot_kW <= 34.2

    checker = check_candidate()
    assert checker["passed"], {key: checker[key] for key in (
        "safety_errors", "route_errors", "rating_errors", "unknown_sensor_references", "errors",
    )}
    draw()
    svg_cross_references = check_svg()
    with TemporaryDirectory(prefix="zsf-verification-", dir=HERE) as directory:
        directory = Path(directory)
        baseline, base_checker, baseline_tests_passed = check_baseline(directory)
        tests_passed = run_interlocks(directory)
    original = baseline["G-CYCLE"]["details"]
    phases = phase_comparison(original, reference)
    assert phases["return"]["t29c"]["duration_s"] <= phases["return"]["t29b"]["duration_s"] + 1e-9
    assert reference["cycle_s"] <= original["cycle_s"]
    mutation_ids = {row["name"] for row in checker["mutations"]["cases"]}
    base_ids = {row["name"] for row in base_checker["mutations"]["cases"]}
    retired = checker["mutations"]["retired_MF_only"]
    assert base_ids - mutation_ids == set(retired), {
        "uncovered": sorted((base_ids - mutation_ids) - set(retired)),
        "wrongly_retired": sorted(set(retired) - (base_ids - mutation_ids)),
    }
    metrics = {key: r2[key] for key in (
        "zsf_return_flow_L_min", "zsf_max_L_min", "zsf_margin_pct", "zsf_dp_hot_bar",
        "zsf_dp_cold_bar", "zsf_reverse_catalog_limit_L_min", "mf_catalogue_kg", "mf_fit_L_min_bar",
    )}
    metrics.update({key: closure[key] for key in (
        "pilot_throttle_d_mm", "t_close_s_min", "t_close_s_max", "t_min_required_s",
        "surge_portA_bar", "min_abs_portA_bar", "chamber_B_peak_bar",
    )})
    metrics.update(
        task="T-2.9d", status="PASS", release="PROJECT_CALCULATION",
        params_changes=changes,
        fill_pipe_length_m=cm["valves"]["fill_pipe"]["length_m"],
        gates=compact_gates(gates), cycle_gate_s=reference["cycle_s"],
        rms_kW=reference["rms_power_kW"], rms_with_pilot_kW=pilot["rms_kW"],
        t_open_s=opening["t_open_s_upper"],
        cycle_with_pilot_delay_s=reference["cycle_s"] + opening["added_cycle_s"],
        cap_exhaust_bar=reference["fill"]["cap_exhaust_bar"],
        cap_exhaust_bar_t29b=original["fill"]["cap_exhaust_bar"],
        zsf_reverse_fit_checks=hot_fit,
        return_phase_s_t29b=phases["return"]["t29b"]["duration_s"],
        return_phase_s_t29c=phases["return"]["t29c"]["duration_s"],
        phase_comparison=phases, opening_screen=opening, closure_screen=closure, ejection_check=ejection,
        zsf_pilot=r2["zsf_pilot"] | {
            "pilot_supply_design_flow_L_min": opening["d00_min_flow_L_min"],
            "estimated_close_s_min": closure["t_close_s_min"], "estimated_close_s_max": closure["t_close_s_max"],
        },
        pilot_replay=pilot, approach_pressure_by_temperature=supply,
        cavitation_min_abs_bar=min(reference["fill"]["cap_intake_min_abs_bar"], reference["fill"]["annulus_intake_min_abs_bar"],
                                  closure["min_abs_portA_bar"], *(row["chamber_A_abs_bar"] for row in supply)),
        surge_sideB_bar=max(closure["surge_sideB_bar_fixed_chamber_screen"], closure["chamber_B_peak_bar"]),
        circuit_defects=checker["defects"], mutations_total=checker["mutations"]["total"],
        mutations_rejected=checker["mutations"]["rejected"], ma_interface=ma,
        ma_design_flow_L_min=ma["design_flow_L_min"],
        ma_flows_by_phase={name: row["flow_L_min"] for name, row in ma["flows_by_phase"].items()},
        station_kg=mass["station_kg"], station_delta_vs_t29b_kg=mass["station_delta_vs_t29b_kg"],
        station_mass_changes=mass["changes"], machine_A_kg_range=mass["machine_A_kg_range"],
        machine_A_variants=mass["machine_A_variants"],
        installed_kW=station["cooling"]["installed_base_kW"],
        installed_power={"gate_base_kW": reference["installed_kW"], "gate_with_new_electrical_load_kW": installed_with_pilot_kW,
                         "station_base_kW": station["cooling"]["installed_base_kW"],
                         "station_air_option_kW": station["cooling"]["installed_with_air_option_kW"]},
        inherited_MOC_replay_delta_bar=replay_delta_bar,
        svg_cross_references=svg_cross_references,
        baseline_t29b={
            "gates": compact_gates(baseline), "cycle_gate_s": original["cycle_s"], "rms_kW": original["rms_power_kW"],
            "circuit_defects": base_checker["defects"], "mutations_total": base_checker["mutations"]["total"],
            "mutations_rejected": base_checker["mutations"]["rejected"], "test_interlocks_passed": baseline_tests_passed,
        },
    )
    write_json(HERE / "results.json", metrics | {"circuit": checker, "test_interlocks_passed": tests_passed})
    write_json(ROOT / "metrics.json", metrics)
    report_text = render(metrics, retired, tests_passed)
    assert "?" not in report_text
    (ROOT / "report.md").write_text(report_text, encoding="utf-8", newline="\n")
    return metrics, tests_passed


def main():
    metrics, tests_passed = generate()
    repeated = {}
    if "--verify" in sys.argv[1:]:
        paths = [HERE / "results.json", ROOT / "metrics.json", ROOT / "report.md", DIAGNOSTIC_PARAMS,
                 ROOT / "gates.t29c.json", DESIGN / "T-2.9c_circuit.yaml", DESIGN / "T-2.9c_circuit.svg",
                 DESIGN / "T-2.9c_interlocks.yaml", DESIGN / "station.t29c.yaml"]
        original = {path: path.read_bytes() for path in paths}
        generate()
        repeated = {path.relative_to(ROOT).as_posix(): original[path] == path.read_bytes() for path in paths}
        assert all(repeated.values()), repeated
    size_bytes = sum(path.stat().st_size for path in HERE.rglob("*") if path.is_file())
    assert size_bytes <= 5_000_000
    write_json(ROOT / "self_check.json", {
        "task": metrics["task"], "status": metrics["status"],
        "gate_command": "ops/gates/calc_gates.py --params calc/T-2.9c/params/params.t29c.yaml "
                        "--criteria ops/criteria/design_criteria.yaml --gates G-PFACE,G-DOSE,G-CYCLE --out gates.t29c.json",
        "gates": metrics["gates"], "gate_method": "reference_model", "params_diff_verified": metrics["params_changes"],
        "cycle_with_pilot": {"status": "PASS", "cycle_s": metrics["cycle_with_pilot_delay_s"],
                             "rms_kW": metrics["rms_with_pilot_kW"]},
        "zsf_open_delay": "PASS", "zsf_close_margin_and_pressure": "PASS", "eject_function": "PASS",
        "station_delta": "PASS", "ma_velocity": "PASS",
        "inherited_moc_replay_delta_bar": metrics["inherited_MOC_replay_delta_bar"],
        "check_circuit": {"status": "PASS", "defects": metrics["circuit_defects"],
                          "mutations_total": metrics["mutations_total"], "mutations_rejected": metrics["mutations_rejected"]},
        "test_interlocks": {"status": "PASS", "passed": tests_passed},
        "svg": {"status": "PASS", "internal_references": metrics["svg_cross_references"]},
        "baseline_t29b": metrics["baseline_t29b"], "non_MF_baseline_mutations_preserved": True,
        "double_run_byte_identical": repeated, "report_utf8_no_question_marks": True, "calc_size_bytes": size_bytes,
    })
    print(f"{metrics['status']}: {metrics['cycle_gate_s']:.3f} s, {metrics['rms_with_pilot_kW']:.3f} kW with pilot, "
          f"{metrics['mutations_rejected']}/{metrics['mutations_total']} mutations, {tests_passed} tests", flush=True)


if __name__ == "__main__":
    main()
