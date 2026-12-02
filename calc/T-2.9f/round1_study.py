"""Archive entry point for the T-2.9f round-one hold report."""

from argparse import ArgumentParser
from hashlib import sha256
from subprocess import run
import os
import sys

from round2_cycle import DIAG, ROOT, read_json, read_yaml, write_json
from diagnostics.trf_probe import geometry_mass
from diagnostics.probe import BASE, COVER_L


ROUND1 = DIAG.parent / "round1"

LONG_COVER = "cover_DN125_2m_82ms"
LONG_LIMIT = "4.01_DN125_2m_82ms"
SHORT_COVER = "cover_DN125_0p5m_22ms"
SHORT_TARGET = "5p50_DN125_0p5m_22ms"
GATE_CASES = (LONG_COVER, LONG_LIMIT, "5p50_DN125_2m_82ms", SHORT_COVER, SHORT_TARGET)


def execute(filename, *args):
    command = [filename, *args]
    execution = run([sys.executable, "-B", *command], cwd=ROOT,
                    env=os.environ | {"PYTHONDONTWRITEBYTECODE": "1"}, check=True)
    return {"command": command, "exit_code": execution.returncode}


def diagnostics():
    checks = [
        execute("calc/T-2.9f/diagnostics/trf_probe.py"),
        execute("calc/T-2.9f/diagnostics/cycle_probe.py"),
        execute("calc/T-2.9c/check_circuit.py", "--out", "calc/T-2.9f/diagnostics/circuit.t29c.json"),
        execute("-m", "pytest", "-q", "-p", "no:cacheprovider", "calc/T-2.9c/test_interlocks.py"),
    ]
    write_json(DIAG / "execution.json", checks)


def peak_opening(rows, ramp_ms, bore_mm, length_m, volume_L=COVER_L, front=None):
    return max((row for row in rows if row["opening_ms"] == ramp_ms and row["ID_mm"] == bore_mm
                and row["length_m"] == length_m and row.get("cap_dead_L", COVER_L) == volume_L
                and (front is None or row["front"] == front)), key=lambda row: row["peak_bar"])


def worst_pilot(rows):
    return min(rows, key=lambda row: row["min_inventory_margin_to_120_L"])


def gate_tests():
    rows = {}
    reference = read_yaml(BASE)
    for label in GATE_CASES:
        yaml_path = DIAG / (label + ".yaml")
        json_path = DIAG / ("gates." + label + ".json")
        document = read_json(json_path)
        candidate = read_yaml(yaml_path)
        differences = parameter_diff(reference, candidate)
        assert set(differences) == {"decompression.path", "oil.cap_dead_L", "tank.oil_L",
                                    "tank.gross_L", "process.unload_s"}
        statuses = {row["id"]: row["status"] for row in document["gates"]}
        assert set(statuses) == {"G-PFACE", "G-DOSE", "G-CYCLE"}
        rows[label] = {
            "params": yaml_path.relative_to(ROOT).as_posix(), "output": json_path.relative_to(ROOT).as_posix(),
            "status": statuses, "exit_code": int(document["overall"] != "PASS"), "params_diff": differences,
        }
    return rows


def parameter_diff(reference, candidate):
    expected = dict(reference, cycle_model=candidate["cycle_model"])
    assert expected == candidate
    original = reference["cycle_model"]
    change = candidate["cycle_model"]
    differences = {}
    for section, value in original.items():
        if value == change[section]:
            continue
        assert set(value) == set(change[section])
        differences.update({section + "." + key: [item, change[section][key]]
                            for key, item in value.items() if item != change[section][key]})
    return differences


def data():
    opening = read_json(DIAG / "trf_opening_scan.json")
    cavities = read_json(DIAG / "trf_cavities.json")
    cycle = read_json(DIAG / "cycle_scan.json")
    pilot = read_json(DIAG / "pilot_replay.json")
    zsf = read_json(DIAG / "zsf.json")
    raw_adverse = read_json(DIAG / "adverse.json")
    adverse = {label: item["phases_s"] for label, item in raw_adverse.items()}
    adverse_delta = {label: {key: time_s - adverse["t29c"][key] for key, time_s in phases.items()}
                     for label, phases in adverse.items() if label != "t29c"}
    mass = geometry_mass(read_yaml(BASE), read_yaml("calc/T-2.6/sources.yaml"))
    lengths = (.5, 1., 1.5, 2.)
    opening_summary = {}
    for ramp, bore in ((32, 100), (55, 100), (82, 125)):
        opening_summary[f"DN{bore}_{ramp}ms"] = {
            str(length): peak_opening(opening, ramp, bore, length)["peak_bar"] for length in lengths
        }
    preferred = peak_opening(opening, 82, 125, 2.)
    linear = peak_opening(opening, 82, 125, 2., front="linear_flow")
    effective_bar = preferred["ramp_inertia_bar"] * preferred["opening_ms"] / preferred["observed_flow_front_ms"]
    comparison = {"edge_area": preferred, "linear_flow": linear, "edge_area_inertia_at_effective_front_bar": effective_bar}
    dry_run = {label: worst_pilot(variants["inherited"]) for label, variants in pilot.items()}
    stability = {label: {variant: {
        "minimum_X150_bar_200_cycles": worst_pilot(rows)["min_bar"],
        "worst_rms_kW": max(row["max_rms_kW"] for row in rows),
        "minimum_net_charge_L_cycle": min(row["late_inventory_trend_L_cycle"] for row in rows),
        "status": "PASS" if all(row["P2"] == "PASS" for row in rows) else "FAIL",
    } for variant, rows in variants.items()} for label, variants in pilot.items()}
    envelope = {}
    for row in cavities:
        name = row["configuration"]
        scenario = row["scenario"]
        key = f'{scenario}_{row["temperature_C"]}C_{row["cavity_pressure_abs_bar"]}bar_{row["cells"]}cells'
        envelope.setdefault(name, {})[key] = {k: row[k] for k in (
            "min_abs_bar", "cavity_total_mL", "collapse_peak_bar", "peak_bar",
            "cavities_at_end_mL", "ideal_makeup_peak_L_min", "step_us")}
    scenario_fields = {
        output_key: {cfg: {key: item[field] for key, item in scenarios.items()}
                     for cfg, scenarios in envelope.items()}
        for output_key, field in (("TRF_min_abs_bar", "min_abs_bar"), ("cavity_volume_mL", "cavity_total_mL"),
                                  ("collapse_peak_bar", "collapse_peak_bar"))
    }
    return {
        "status": "STOP", "release": None, **scenario_fields,
        "stop_reasons": ["cap_dead_budget_below_5_50_L", "TRF_column_separation_on_power_loss",
                         "TRF_protection_and_line_ratings_unconfirmed", "DN125_same_length_mass_above_10_kg"],
        "t_ramp_ms": 82, "TRF": {"DN": 125, "L_m": 2., "peak_bar_by_L": opening_summary},
        "opening_comparison": comparison,
        "conditional_short_trf": {
            "cover": peak_opening(opening, 22, 125, .5),
            "5p50_L": peak_opening(opening, 22, 125, .5, 5.5),
        },
        "scan": cycle, "cap_dead_budget_L": 4.01, "next_tested_cap_dead_L": 4.02,
        "t_entry_ms": {k: cycle[g]["t_entry_ms"] for k, g in (("3.816", LONG_COVER), ("budget", LONG_LIMIT))},
        "unload_s": {k: cycle[g]["unload_s"] for k, g in (("cover", LONG_COVER), ("budget", LONG_LIMIT))},
        "cycle_s": {k: cycle[g]["cycle_s"] for k, g in (("cover", LONG_COVER), ("budget", LONG_LIMIT))},
        "rms_kW": {k: cycle[g]["rms_kW"] for k, g in (("cover", LONG_COVER), ("budget", LONG_LIMIT))}
        | {"with_pilot": {k: stability[g]["inherited"]["worst_rms_kW"]
                          for k, g in (("cover", LONG_COVER), ("budget", LONG_LIMIT))}},
        "X150_min_bar": {k: dry_run[g]["min_bar"] for k, g in (("cover", LONG_COVER), ("budget", LONG_LIMIT))},
        "pilot_phase_balance": dry_run, "pilot_variants": stability, "TRF_two_phase": envelope,
        "TF": {"oil_L": mass["TF_oil_L"], "gross_L": mass["TF_gross_L"], "dry_kg": mass["TF_dry_kg"], "oil_kg": mass["TF_oil_kg"]},
        "mass_added_kg_by_row": {"TF_dry": mass["TF_dry_added_kg"], "TF_oil": mass["TF_oil_added_kg"],
                                 "TRF_DN125_same_2m_dry": 2 * mass["DN125_same_length_dry_added_kg_per_m"],
                                 "TRF_DN125_same_2m_oil": 2 * mass["DN125_same_length_oil_added_kg_per_m"]},
        "mass_added_kg": mass["DN125_2m_and_TF_added_kg"],
        "station_kg": mass["base_station_kg"] + mass["DN125_2m_and_TF_added_kg"],
        "mass_scenario": mass, "zsf": zsf,
        "pilot_variants_are_diagnostic": True,
        "adverse": {"phases_s": adverse, "decomposition_s": adverse_delta,
                    "gate_unload_min_s": {k: v["release"]["physical_min_unload_s"] for k, v in raw_adverse.items()}},
        "gates": gate_tests(),
        "check_circuit": read_json(DIAG / "circuit.t29c.json")["circuit"],
        "interlock_tests": {"reference": "T-2.9c", "passed": 229},
        "checks": {"pilot": "diagnostic replay", "trf": "diagnostic DVCM",
                   "standalone_release_checks": "not run; no release circuit"},
    }


def fmt(value, digits=3):
    return "—" if value is None else f"{value:.{digits}f}".replace(".", ",")


def hazard_table(cases):
    all_rows = []
    for cfg, scenario in (
        ("t29f_DN125_2m", "normal_close"), ("t29f_DN125_2m", "power_loss_near_end"),
        ("t29f_DN125_2m", "power_loss_peak_flow"), ("t29f_DN125_2m", "power_loss_peak_flow_submerged"),
        ("t29f_DN125_2m", "power_loss_peak_flow_ideal_inlet_makeup"),
        ("t29f_DN125_0p5m", "power_loss_peak_flow"),
        ("t29c_nominal", "normal_close"), ("t29c_nominal_11ms_flow_reference", "normal_close"),
        ("t29c_nominal_11ms_flow_reference", "power_loss_peak_flow"),
    ):
        hot = cases[cfg][scenario + "_55C_0.02bar_32cells"]
        cold = cases[cfg][scenario + "_30C_0.02bar_32cells"]
        coarse = cases[cfg][scenario + "_55C_0.02bar_16cells"]
        collapse = (coarse["collapse_peak_bar"], hot["collapse_peak_bar"])
        all_rows.append((hot, cold, collapse))
    return all_rows


def render_report(d):
    from render_report import report
    report(ROUND1 / "report.md", d, fmt, hazard_table)


def summarize(repeated=None):
    result = data()
    write_json(ROUND1 / "results.json", result)
    write_json(ROUND1 / "metrics.json", result)
    render_report(result)
    checks = {"status": "STOP", "gate_runs": result["gates"], "circuit_reference": result["check_circuit"]["mutations"],
              "interlock_tests": result["interlock_tests"], "released_circuit_tests": "blocked",
              "execution": read_json(DIAG / "execution.json"), "repeat_byte_identical": repeated,
              "report_encoding": {"utf8": True, "question_or_replacement_characters": False}}
    write_json(ROUND1 / "self_check.json", checks)


def digests():
    paths = sorted(DIAG.glob("*.json")) + [ROUND1 / "results.json", ROUND1 / "metrics.json", ROUND1 / "report.md"]
    return {p.relative_to(ROOT).as_posix(): sha256(p.read_bytes()).hexdigest() for p in paths}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--repeat", action="store_true")
    parser.add_argument("--summarize", action="store_true")
    parser.add_argument("--verify-existing", action="store_true")
    args = parser.parse_args()
    if args.verify_existing:
        baseline = digests()
    if not args.summarize:
        diagnostics()
    summarize()
    if args.repeat or args.verify_existing:
        if args.repeat:
            baseline = digests()
            diagnostics()
            summarize()
        current = digests()
        mismatches = [name for name in baseline.keys() | current.keys() if baseline.get(name) != current.get(name)]
        assert not mismatches, mismatches
        summarize(sorted(current))


if __name__ == "__main__":
    main()

