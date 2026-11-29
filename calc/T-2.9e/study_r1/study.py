"""Reproduce the T-2.9e stop study using the unmodified REV gates."""

from copy import deepcopy
from functools import lru_cache
from math import pi
from pathlib import Path
import json
import subprocess
import sys

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from cavitation import intake_screen
from cycle_checks import pilot_power_replay
from decompression import Chamber, integrate, optimal_step_bound, series, step_target_ms
from hydraulic_screen import Hydraulics
from pilot_close import closure_screen


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
DIAG = HERE / "diagnostics"
sys.path.insert(0, str(ROOT / "ops/gates"))
from calc_gates import evaluate_reference_cycle
from gate_report import read_criteria


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path, doc):
    path.write_text(json.dumps(doc, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
                    encoding="utf-8", newline="\n")


def read_yaml(path):
    return yaml.safe_load((ROOT / path).read_text(encoding="utf-8-sig"))


def check_diff(params, base):
    trial = deepcopy(params)
    cfg, original = trial["cycle_model"], base["cycle_model"]
    changes = []
    if cfg["decompression"] != original["decompression"]:
        changes.append("cycle_model.decompression")
        cfg["decompression"] = original["decompression"]
    if cfg["oil"]["cap_dead_L"] != original["oil"]["cap_dead_L"]:
        changes.append("cycle_model.oil.cap_dead_L")
        assert cfg["oil"]["cap_dead_L"] > original["oil"]["cap_dead_L"]
        cfg["oil"]["cap_dead_L"] = original["oil"]["cap_dead_L"]
    assert trial == base
    return changes


def params_for(base, volume_L, decompression=None):
    params = deepcopy(base)
    params["cycle_model"]["oil"]["cap_dead_L"] = volume_L
    if decompression is not None:
        params["cycle_model"]["decompression"] = decompression
    check_diff(params, base)
    return params


def gate_run(label, params, base, out=None):
    param_file = DIAG / (label + ".yaml")
    param_file.write_text("# Diagnostic only | " + label + "\n"
                          + yaml.safe_dump(params, allow_unicode=True, sort_keys=False),
                          encoding="utf-8", newline="\n")
    assert check_diff(read_yaml(param_file), base) == check_diff(params, base)
    out = out or DIAG / (label + ".json")
    command = [sys.executable, "-B", "ops/gates/calc_gates.py", "--params",
               param_file.relative_to(ROOT).as_posix(), "--criteria",
               "ops/criteria/design_criteria.yaml", "--out", out.relative_to(ROOT).as_posix()]
    run = subprocess.run(command, cwd=ROOT, check=False, capture_output=True, encoding="utf-8")
    doc = read_json(out)
    assert run.returncode in (0, 1), (doc, run.stderr)
    gates = {gate["id"]: gate for gate in doc["gates"]}
    assert set(gates) == {"G-PFACE", "G-DOSE", "G-CYCLE"} and all(
        gate["status"] in ("PASS", "FAIL") for gate in gates.values())
    return gates


def cycle_row(gates):
    cycle = gates["G-CYCLE"]
    details = cycle["details"]
    release = details["decompression"]
    return dict(gates={key: gate["status"] for key, gate in gates.items()},
                t_entry_ms=1000 * release["t_to_eject_entry_s"],
                physical_min_unload_s=release["physical_min_unload_s"], binding=release["binding"],
                cycle_s=cycle["value"], rms_kW=details.get("rms_power_kW"),
                p_start_bar=release["p_start_bar"], cap_volume_L=release["cap_volume_L"],
                checks_failed=[key for key, value in details["checks"].items() if not value],
                TF_buffer_min_L=details.get("fill", {}).get("buffer_min_L"))


def chamber_from(gates):
    row = gates["G-CYCLE"]["details"]["decompression"]
    return Chamber(row["p_start_bar"], row["discharge_backpressure_bar"], row["eject_entry_bar"],
                   row["release_guard_bar"], row["compliance_mL_bar"])


def ideal_config(hyd, cfg, sw, chamber):
    """Optimistic gate comparator: independent DN100 returns, re-limited pressure, no lag."""
    config = deepcopy(hyd.config)
    config["path"][0]["d_mm"] = cfg["d1_mm"]
    path2 = deepcopy(config["path"])
    path2[0]["d_mm"] = cfg["d2_mm"]
    path2[1]["Q_L_min"] = hyd.catalogue["rated_flow_L_min_by_ng"][cfg["ng2"]]
    parallel = hyd.network(**cfg)
    gate_g = parallel.conductance(0.) + series(parallel.secondary.conductance(), hyd.return_g)
    head = chamber.head(sw) * parallel.conductance(1.) / gate_g
    config["second_stage"] = dict(activate_at_bar=chamber.back_bar + head**2, path=path2)
    return config


def bracket(passes, lo, hi, tolerance):
    assert passes(lo) and not passes(hi), (lo, hi)
    while hi - lo > tolerance:
        mid = (lo + hi) / 2
        if passes(mid):
            lo = mid
        else:
            hi = mid
    return lo, hi


def volume_budgets(base, ideal, criteria, cover_L, upper_L, channel_L):
    @lru_cache
    def at_volume(cap_dead_L):
        gate = evaluate_reference_cycle(params_for(base, cap_dead_L, ideal), criteria)
        checks = gate["details"]["checks"]
        assert gate["details"]["feasible"] and all(
            value or name == "fill_routes_admissible" for name, value in checks.items())
        return gate["value"], checks["fill_routes_admissible"]

    cycle_bracket = bracket(lambda x: at_volume(x)[0] <= 5.95 + 1e-9, cover_L, upper_L, .005)
    fill_bracket = bracket(lambda x: at_volume(x)[1], cover_L, upper_L, .005)
    return dict(optimistic_fixed_unload_cycle_L_bracket=cycle_bracket,
                optimistic_cycle_s_bracket=[at_volume(x)[0] for x in cycle_bracket],
                optimistic_added_volume_over_cover_L=cycle_bracket[0] - cover_L,
                optimistic_fill_volume_L_bracket=fill_bracket,
                optimistic_fill_budget_over_cover_L=fill_bracket[0] - cover_L,
                optimistic_V_out_after_trial_gallery_L=cycle_bracket[0] - cover_L - channel_L,
                optimistic_V_out_after_fill_and_trial_gallery_L=fill_bracket[0] - cover_L - channel_L)


def replay_pilot(params, gate, catalog, old_replay, ng):
    cfg = deepcopy(params)
    pilot = cfg["cycle_model"]["pilot"]
    extra_leak = catalog["pilot_steady_max_at_100bar_L_min"]
    pilot["leak_L_min_at_100_bar"].append(["XMD2", extra_leak])
    pilot["rail_connections"]["unload"].append("XMD2")
    previous_cm3 = 1000 * old_replay["additional_shift_L"]
    original_leak = old_replay["extra_leak_L_min_at_100_bar"]
    one_stroke_mL = catalog["pilot_volume_mL_by_ng"][ng]
    shift_mL = previous_cm3 + 2 * one_stroke_mL
    details = gate["G-CYCLE"]["details"]
    return dict(one_stroke_mL=one_stroke_mL, two_strokes_mL=2 * one_stroke_mL,
                catalog_pilot_peak_L_min=catalog["pilot_flow_peak_L_min_by_ng"][ng],
                catalog_test_pressure_bar=catalog["pilot_test_bar"],
                required_pilot_bar=pilot["low_bar"],
                valve_stroke_energy_upper_kJ=2 * one_stroke_mL * pilot["high_bar"] / 10000,
                matched_reference=pilot_power_replay(params, details, previous_cm3, original_leak),
                unload_only=pilot_power_replay(cfg, details, shift_mL, original_leak),
                always_live=pilot_power_replay(params, details, shift_mL, original_leak + extra_leak))


def compare(hyd, chambers, baseline_gates, catalogue, common_limit_L_min):
    delays = {ng: catalogue["iso_response_ms_by_ng"][ng] + hyd.settings["extra_switch_delay_ms"]
              for ng in (32, 40, 50)}
    shape, switch_bar = hyd.optimise(chambers, delays[32], common_limit_L_min)
    last = chambers["5.0"]

    def large_orifice_time(d_mm):
        network = hyd.network(d_mm, tolerance_mm=hyd.tolerance_mm)
        return step_target_ms(last, network, None, 0., last.entry_bar)

    d_mm = next(step / 100 for step in range(850, 1101) if large_orifice_time(step / 100) <= hyd.window_ms)
    masses = catalogue["mass_kg_by_ng"]
    channel_L = pi / 4 * hyd.settings["ported_branch_d_mm"]**2 * hyd.settings["ported_branch_length_mm"] / 1e6
    variants = {}
    cases = (
        ("reference", dict(d1_mm=8.5), None, 0., 0., 0.),
        ("larger_orifice", dict(d1_mm=d_mm), None, 0., 0., 0.),
        ("parallel_NG32", shape, switch_bar, delays[32], masses[32] + 1.6 + 1.1, channel_L),
        ("MD_NG40", dict(d1_mm=8.5, ng1=40), None, 0., masses[40] - masses[32], None),
        ("MD_NG50", dict(d1_mm=8.5, ng1=50), None, 0., masses[50] - masses[32], None),
    )
    for name, sizes, sw, delay, mass_kg, added_A_L in cases:
        nominal = hyd.network(**sizes)
        slow = hyd.network(**sizes, tolerance_mm=hyd.tolerance_mm)
        data = {}
        for label, chamber in chambers.items():
            delayed = hyd.measure(chamber, nominal, sw, delay, moc=False)
            data[label] = dict(slow=hyd.measure(chamber, slow, sw, delay),
                               nominal_with_delay=delayed,
                               earliest=hyd.measure(chamber, nominal, sw, moc=bool(sw)))
            if name == "reference":
                assert abs(delayed["t_entry_ms"] - baseline_gates[label]["t_entry_ms"]) < .0001
        ng1, ng2 = sizes.get("ng1", 32), sizes.get("ng2")
        variants[name] = dict(geometry=sizes, p_sw_bar=sw, full_response_delay_ms=delay,
                              added_catalogue_kg=mass_kg, added_A_gallery_scenario_L=added_A_L,
                              Q_nominal_at_5bar_L_min={"MD": catalogue["rated_flow_L_min_by_ng"][ng1],
                                                      "MD2": catalogue["rated_flow_L_min_by_ng"].get(ng2)},
                              Q_max_by_element_L_min={"MD": None, "MD2": None,
                                                     "TRF_design": hyd.return_g * catalogue["reference_drop_bar"]**.5},
                              by_cap_dead=data)
    return variants, shape, switch_bar, channel_L, delays


def main():
    DIAG.mkdir(exist_ok=True)
    sources = read_yaml(HERE.parent / "sources.yaml")
    paths = sources["references"]
    catalogs = sources["catalogues"]
    base = read_yaml("calc/T-2.9c/params/params.t29c.yaml")
    circuit = read_yaml(paths["previous_scheme"]["path"])
    old_source = read_yaml(paths["previous_sources"]["path"])
    old = read_json(ROOT / "calc/T-2.9c/results.json")
    catalog = read_yaml(catalogs["rexroth_2wrce"]["path"])["catalogs"]["rexroth_2wrce"]
    mounting = read_yaml(catalogs["wrce_mounting"]["path"])
    criteria = read_criteria((ROOT / paths["criteria"]["path"]).read_bytes())["criteria"]
    screen = sources["screen"]
    hyd = Hydraulics(base, circuit, screen, catalog)
    cover_L = read_yaml(paths["cover"]["path"])["cycle_model"]["oil"]["cap_dead_L"]
    volumes = {"0.8": .8, "3.816": cover_L, "4.5": 4.5, "5.0": 5.}
    baseline_gates = {}
    for label, cap_L in volumes.items():
        relative = {"0.8": "gates.t29e.json", "3.816": "gates.t29e_cover.json"}.get(label)
        baseline_gates[label] = gate_run("T-2.9c_reference_cap_" + label.replace(".", "p"),
                                        params_for(base, cap_L), base, HERE / relative if relative else None)
    baseline = {label: cycle_row(gates) for label, gates in baseline_gates.items()}
    chambers = {label: chamber_from(gates) for label, gates in baseline_gates.items()}
    assert abs(cover_L - 3.8158659398618378) < 1e-12
    assert all(gate == "PASS" for gate in baseline["0.8"]["gates"].values())
    assert baseline["3.816"]["checks_failed"] == ["cycle_model_inputs_qualified"]
    initial, largest = chambers["0.8"], chambers["5.0"]
    dp_limit = screen["peak_dp_dt_bar_ms"]
    primary_L_min = min(screen["peak_first_stage_L_min"], dp_limit * 60 * initial.compliance_mL_bar)
    baseline_peak = baseline_gates["0.8"]["G-CYCLE"]["details"]["decompression"]["Q_peak_L_min"]
    total_limit = min(primary_L_min, baseline_peak)
    initial_root = initial.head(initial.start_bar)
    first_g_max = primary_L_min / initial_root
    first_at_5_L_min = first_g_max * largest.head(largest.start_bar)

    variants, shape, sw, added_L, delays = compare(hyd, chambers, baseline, catalog, total_limit)
    slow = hyd.network(**shape, tolerance_mm=hyd.tolerance_mm)
    lag_ms = screen["extra_switch_delay_ms"]
    rise_ms = catalog["iso_response_ms_by_ng"][32]
    early_ramp = hyd.measure(largest, slow, sw, lag_ms, rise_ms)
    refined_ms = integrate(largest, slow, sw, lag_ms, rise_ms, dt_ms=.0125)[0]["entry"]
    assert abs(refined_ms - early_ramp["t_entry_ms"]) < .0001

    def bound(delay_ms):
        return optimal_step_bound(largest, first_at_5_L_min, total_limit, delay_ms)

    latest_ms, _ = bracket(lambda delay: bound(delay)["t_entry_ms"] <= hyd.window_ms, 0., delays[32], .00001)
    step_bounds = {str(delay): bound(delay) for delay in (0., *delays.values())}
    ideal = ideal_config(hyd, shape, sw, initial)
    ideal_volumes = volumes | {"base_plus_channel": .8 + added_L, "cover_plus_channel": cover_L + added_L}
    ideal_gates = {label: gate_run("instant_diagnostic_cap_" + label.replace(".", "p"),
                                 params_for(base, volume, ideal), base) for label, volume in ideal_volumes.items()}
    pilot = {}
    for label in ("base_plus_channel", "cover_plus_channel"):
        gate = ideal_gates[label]
        chamber = chamber_from(gate)
        variants["parallel_NG32"]["by_cap_dead"][label] = dict(
            slow=hyd.measure(chamber, slow, sw, delays[32]),
            earliest=hyd.measure(chamber, hyd.network(**shape), sw))
        pilot[label] = replay_pilot(params_for(base, ideal_volumes[label], ideal), gate, catalog,
                                   old["pilot_replay"], shape["ng2"])

    engineering = old_source["engineering_screen"]
    zsf = closure_screen(base["cycle_model"], baseline_gates["0.8"]["G-CYCLE"]["details"],
                         old_source["catalogs"]["zsf_2020"], engineering)
    assert abs(zsf["surge_portA_bar"] - old["surge_portA_bar"]) < 1e-9
    approach = intake_screen(base["cycle_model"], engineering["physical_PF_length_m"],
                             engineering["return_flow_L_min"])
    mount_data = mounting["catalogue_parts"]
    assert mount_data["MD"]["mass_kg"] == catalog["mass_kg_by_ng"][32]
    assert mount_data["MP"]["mass_kg"] == catalog["mass_kg_by_ng"][40]
    envelopes = {ng: pi / 4 * mount_data[id]["bore_mm"]**2 * mount_data[id]["depth_mm"] / 1e6
                 for ng, id in ((32, "MD"), (40, "MP"))}
    compliance_per_L = 1e8 * hyd.config["compliance_multiplier"] / hyd.oil["bulk_modulus_Pa"]
    geometry_L = largest.compliance_mL_bar / compliance_per_L - 5.
    step_volume_budgets = {}
    for delay in (0., delays[32]):
        def fits(cap_dead_L):
            chamber = Chamber(largest.start_bar, largest.back_bar, largest.entry_bar,
                              largest.guard_bar, compliance_per_L * (geometry_L + cap_dead_L))
            return optimal_step_bound(chamber, first_at_5_L_min, total_limit, delay)["t_entry_ms"] <= hyd.window_ms
        step_volume_budgets[str(delay)] = bracket(fits, cover_L, 8., .00001)[0]

    results = dict(task="T-2.9e", status="STOP", chosen=None, diagnostic_candidate="parallel_NG32",
                   cap_dead_L=volumes, target_window_ms=hyd.window_ms, variants=variants,
                   gates_reference=baseline, gates_optimistic_instant={k: cycle_row(v) for k, v in ideal_gates.items()},
                   primary_limit_L_min=primary_L_min, total_no_increase_limit_L_min=total_limit,
                   single_stage_t_entry_lower_bound_5_L_ms=120 * largest.compliance_mL_bar
                       * (largest.head(largest.start_bar) - largest.head(largest.entry_bar)) / first_g_max,
                   step_bounds_at_5_L=step_bounds, maximum_step_delay_ms=latest_ms,
                   maximum_step_delay_less_10ms_ms=latest_ms - lag_ms,
                   step_volume_budgets_L=step_volume_budgets,
                   early_linear_aperture_ramp_5_L=early_ramp,
                   ramp_grid_delta_ms=abs(refined_ms - early_ramp["t_entry_ms"]),
                   volume_budget=volume_budgets(base, ideal, criteria, cover_L, 5., added_L),
                   added_gallery_L=added_L, catalogue_mount_bore_envelope_L=envelopes,
                   station_reference_kg=old["station_kg"], pilot_replay=pilot,
                   ZSF_reference=dict(closure=zsf, approach=approach, cavitation_min_abs_bar=old["cavitation_min_abs_bar"]),
                   T0_topology=dict(TRF_port=circuit["elements"]["T0"]["ports"]["E"],
                                    F2_ports=circuit["elements"]["F2"]["ports"],
                                    GL_ports=circuit["elements"]["GL"]["ports"],
                                    F2_body_rated_bar=circuit["elements"]["F2"]["p_rated_bar"],
                                    GL_oil_side_rated_bar=circuit["elements"]["GL"]["p_rated_bar"],
                                    TF_oil_L=base["cycle_model"]["tank"]["oil_L"]),
                   params_diff=dict(reference=[], reference_cover=check_diff(params_for(base, cover_L), base),
                                    ideal_cover=check_diff(params_for(base, cover_L + added_L, ideal), base)),
                   release_status="Diagnostics only. T-2.9e circuit and parameters are not approved for release.")
    write_json(HERE / "results.json", results)


if __name__ == "__main__":
    main()
