"""Physical G-CYCLE contract, conservation and physical sensitivity checks."""

import builtins
from copy import deepcopy
import json
from math import sqrt
from pathlib import Path

import pytest

from ops.gates import calc_gates as calc
from ops.gates.cycle_model.decompression import pressure_decay
from ops.gates.cycle_model.inputs import configure
from ops.gates.cycle_model.qualification import input_violations
from ops.gates.gate_report import InputError, load_yaml, read_criteria

ROOT = Path(__file__).resolve().parents[2]
CRITERIA = ROOT / "ops/criteria/design_criteria.yaml"
PARAMS = {
    "T-2.2d": ROOT / "design/params.t22d.yaml",
    "A": ROOT / "calc/T-2.6/params/params.t26a.yaml",
}
COVER_PARAMS = ROOT / "calc/T-2.2k/params/params.t22k.yaml"
RELEASED_PARAMS = ROOT / "calc/T-2.9c/params/params.t29c.yaml"
GLOBAL_TIMES = {
    ("process", "feed_s"), ("process", "hold_s"), ("process", "unload_s"),
    ("process", "valve_switch_s"), ("process", "handover_interlock_s"),
    ("pump", "destroke_s"), ("pump", "onstroke_s"), ("pump", "control_delay_s"),
    ("mp", "changeover_allowance_s"), ("pilot", "reservation_window_s"),
    ("pilot", "valve_response_s"), ("pilot", "idle_charge_reserve_s"),
}


def read_params(path):
    params = load_yaml(path.read_bytes(), path)
    calc.validate_params(params)
    return params


@pytest.fixture(scope="module")
def criteria():
    return read_criteria(CRITERIA.read_bytes())["criteria"]


@pytest.fixture(scope="module")
def calibration():
    return json.loads((ROOT / "ops/calibration/cycle_t04.json").read_bytes())


@pytest.fixture(scope="module")
def nominal(criteria):
    cases = {name: read_params(path) for name, path in PARAMS.items()}
    # The calculation has all its inputs in memory by this point.
    def deny_calc(original):
        def checked(file, *args, **kwargs):
            if isinstance(file, (str, Path)):
                assert not Path(file).resolve().is_relative_to(ROOT / "calc"), file
            return original(file, *args, **kwargs)
        return checked

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(Path, "open", deny_calc(Path.open))
        patch.setattr(builtins, "open", deny_calc(builtins.open))
        gates = {name: calc.evaluate_cycle(params, criteria) for name, params in cases.items()}
    return cases, gates


@pytest.mark.parametrize("name", list(PARAMS))
def test_reference_contract(nominal, calibration, name):
    _, gates = nominal
    gate = gates[name]
    details = gate["details"]
    ref = calibration["nominal"][name]["ref"]
    assert details["method"] == "reference_model"
    assert details["legacy_cycle_ignored"]
    assert details["checks"]["cycle_model_inputs_qualified"]
    assert details["cycle_model_input_violations"] == []
    assert details["decompression"]["binding"] == "allowance"
    assert gate["value"] == pytest.approx({"T-2.2d": 5.62375, "A": 5.905}[name], abs=.005)
    assert 0 <= gate["value"] - ref["cycle_s"] <= .10
    assert details["total_motor_energy_kJ"] >= ref["shaft_energy_kJ"] - .10
    assert details["rms_power_kW"] >= ref["rms_kW"] - .01
    assert details["peak_drive_power_kW"] == pytest.approx(ref["peak_kW"])
    assert details["total_motor_energy_kJ"] == pytest.approx(details["average_power_kW"] * gate["value"])
    assert details["squared_power_time_kW2_s"] == pytest.approx(details["rms_power_kW"]**2 * gate["value"])
    assert details["integration"]["adjacent_delta_s"] <= .005
    assert details["checks"]["sequence_interlocks"]
    assert details["checks"]["actuator_travel_limits"]
    assert details["checks"]["actuators_return_to_start"]
    assert details["checks"]["accumulator_pressure_covered"]


def test_reference_dispatch_can_omit_legacy_cycle(nominal, criteria, monkeypatch):
    cases, gates = nominal
    params = deepcopy(cases["A"])
    before = params.pop("cycle")
    calc.validate_params(params)
    monkeypatch.setattr(calc, "evaluate_legacy_cycle", lambda *_: pytest.fail("unexpected legacy dispatch"))
    # The adapter exports a fresh report from physical results even when a
    # completely different legacy cycle is present alongside the model.
    recorded = gates["A"]["details"]
    adapter_fields = {"method", "legacy_cycle_ignored", "checks", "warnings", "cycle_model_input_violations"}
    output = {k: v for k, v in recorded.items() if k not in adapter_fields}
    monkeypatch.setattr(calc, "run_reference_cycle", lambda *_: output)
    assert calc.evaluate_cycle(params, criteria)["value"] == gates["A"]["value"]
    assert not calc.evaluate_cycle(params, criteria)["details"]["legacy_cycle_ignored"]
    params["cycle"] = [before[-1]]
    assert calc.evaluate_cycle(params, criteria)["value"] == gates["A"]["value"]


def physical_keys(value, path=()):
    if isinstance(value, dict):
        for name, child in value.items():
            yield (*path, name)
            yield from physical_keys(child, (*path, name))
    elif isinstance(value, list):
        for child in value:
            yield from physical_keys(child, path)


def test_params_only_accept_physical_inputs():
    paths = [*PARAMS.values(), *sorted((ROOT / "ops/calibration/cycle_t04").glob("*.params.yaml"))]
    assert len(paths) >= 10
    for path in paths:
        model = read_params(path)["cycle_model"]
        for key_path in physical_keys(model):
            field = key_path[-1]
            if field.endswith("_s") and not field.endswith("_mm2_s"):
                assert key_path in GLOBAL_TIMES
            assert not any(word in field for word in
                           ("duration", "start_delay", "command_time", "speed_mm", "speed_m_s",
                            "energy", "phase_table", "motion_events", "start_s", "end_s"))
    params = read_params(PARAMS["A"])
    for bad_field in ("press_duration_s", "press_speed_mm_s", "press_start_s", "press_pressure_bar", "energy_kJ"):
        params["cycle_model"]["process"][bad_field] = 1.
        with pytest.raises(InputError, match=bad_field):
            calc.validate_params(params)
        del params["cycle_model"]["process"][bad_field]


@pytest.mark.parametrize("scope, key, factor, increment, lower_s, upper_s", [
    ("main_cylinder", "stroke_mm", 1.10, 0, .08, .8),
    ("pump", "delivery_fraction", .90, 0, .03, .9),
    ("pump", "main_shaft_limit_kW", 1, -2, .03, .9),
    ("process", "valve_switch_s", 1, .01, .06, .20),
])
def test_physical_mutations_increase_cycle(nominal, criteria, scope, key, factor, increment, lower_s, upper_s):
    cases, gates = nominal
    # T-2.2d has room for a longer switch inside its original unload window.
    name = "T-2.2d" if scope == "process" else "A"
    mutated = deepcopy(cases[name])
    row = mutated[scope] if scope == "main_cylinder" else mutated["cycle_model"][scope]
    row[key] = factor * row[key] + increment
    calc.validate_params(mutated)
    changed = calc.evaluate_cycle(mutated, criteria)
    assert changed["details"]["feasible"]
    assert lower_s <= changed["value"] - gates[name]["value"] <= upper_s
    if key == "stroke_mm":
        assert not changed["details"]["checks"]["actuator_travel_limits"]


@pytest.mark.parametrize("section, changes, direction", [
    ("process", {"valve_switch_s": .03}, ">="),
    ("process", {"hold_s": .10, "unload_s": .10}, ">="),
    ("process", {"hold_s": .05}, ">="),
    ("oil", {"bulk_modulus_Pa": 2.8e9}, "<="),
    ("mechanics", {"cam_resistance_N": 31672.44772222222 / 2, "pre_return_resistance_N": 6182.73192948 / 2,
                   "die_ejection_N": 50_000}, ">="),
    ("material", {"scale_MPa": 56.89401598364152 / 2, "lateral_K": .225, "wall_mu": .125}, ">="),
    ("outlet", {"crumbs_N": 2500}, ">="),
    ("lp", {"delivery_L_min": 360}, "<="),
    ("valves", {"main_metering_L_min": 886.6831105491832 * 1.3}, "<="),
    ("valves", {"line_loss_bar": [2, 1.5, 2]}, ">="),
    ("pump", {"delivery_fraction": 1.1, "regulator_fraction": 1.1}, "<="),
    ("pump", {"motor_rpm": 1490, "main_shaft_limit_kW": 37}, "<="),
    ("pump", {"rated_motor_rpm": 1490, "nominal_regulator_kW": 34}, "<="),
])
def test_unqualified_reference_inputs_fail(criteria, monkeypatch, section, changes, direction):
    params = read_params(PARAMS["A"])
    params["cycle_model"][section].update(changes)
    calc.validate_params(params)
    monkeypatch.setattr(calc, "run_reference_cycle", lambda *_: pytest.fail("unqualified model was simulated"))
    gate = calc.evaluate_cycle(params, criteria)
    details = gate["details"]
    assert gate["status"] == "FAIL"
    assert gate["value"] is None
    assert not details["checks"]["cycle_model_inputs_qualified"]
    violations = details["cycle_model_input_violations"]
    assert {row["field"].split("[")[0] for row in violations} == {
        f"cycle_model.{section}.{key}" for key in changes
    }
    assert all(row["operator"] == direction and row["source"] and row["field"] in row["message"]
               for row in violations)
    if "main_metering_L_min" in changes:
        assert violations[0]["actual"] == pytest.approx(.24 * 1.3)
        assert "m/s" in violations[0]["message"]


def test_metering_limits_use_geometry_and_regeneration():
    params = read_params(PARAMS["A"])
    params["drive"]["slide_gate_cylinder"]["bore_mm"] = 80
    assert [row["field"] for row in input_violations(params)] == ["cycle_model.valves.gate_metering_L_min"]
    params = read_params(PARAMS["T-2.2d"])
    params["cycle_model"]["rapid_pair"]["rapid_regeneration"] = True
    assert [row["field"] for row in input_violations(params)] == ["cycle_model.valves.rapid_feed_metering_L_min"]


def test_pump_curve_checks_intermediate_knots_and_absorbed_power():
    params = read_params(PARAMS["A"])
    curve = params["cycle_model"]["pump"]["curve"]
    curve.insert(2, [75, 267, 36, 3.5])
    curve[3][3] = 3.9
    assert [row["field"] for row in input_violations(params)] == [
        "cycle_model.pump.curve@75bar.full_flow_L_min", "cycle_model.pump.curve@100bar.zero_swash_kW",
    ]
    curve[2][1] = 266
    curve[3][3] = 4.1
    assert input_violations(params) == []


def test_conservative_inputs_and_holdouts_are_qualified(criteria, nominal):
    cases, _ = nominal
    params = deepcopy(cases["A"])
    params["cycle_model"]["process"]["valve_switch_s"] = .085
    params["cycle_model"]["process"]["unload_s"] = .211
    gate = calc.evaluate_cycle(params, criteria)
    assert gate["details"]["checks"]["cycle_model_inputs_qualified"]
    assert gate["details"]["cycle_model_input_violations"] == []
    paths = sorted((ROOT / "ops/calibration/cycle_t04").glob("*.params.yaml"))
    assert len(paths) >= 8
    for path in paths:
        assert input_violations(read_params(path)) == [], path


def test_reference_rejects_required_pressure_above_criterion(criteria):
    params = read_params(PARAMS["A"])
    limits = deepcopy(criteria)
    limits["C-HYD-01"]["max_working_bar"] = 200.
    gate = calc.evaluate_cycle(params, limits)
    assert gate["status"] == "FAIL"
    assert gate["value"] is None
    details = gate["details"]
    assert details["limit_working_bar"] == 200.
    assert details["required_peak_working_bar"] > 200.
    assert not details["checks"]["working_pressure_limit"]


@pytest.fixture(scope="module")
def cover(criteria):
    params = read_params(COVER_PARAMS)
    gate = calc.evaluate_cycle(params, criteria)
    return params, gate


def test_released_unload_matches_both_pressure_targets(cover, criteria):
    _, cover_gate = cover
    released = calc.evaluate_cycle(read_params(RELEASED_PARAMS), criteria)
    assert released["status"] == "PASS"
    assert released["value"] == pytest.approx(5.910, abs=.005)
    assert released["details"]["rms_power_kW"] == pytest.approx(29.790, abs=.01)
    saved = json.loads((ROOT / "calc/T-2.2k/results.json").read_bytes())
    for gate, reference in (
        (released, saved["reference_unload_T29c"]),
        (cover_gate, saved["cycle_cases"]["cover_only"]["unload"]),
    ):
        replay = reference["T29c_replay"]
        decay = gate["details"]["decompression"]
        assert decay["t_to_release_guard_s"] == pytest.approx(replay["flow_time_to_guard_s"], rel=.01)
        assert decay["t_to_eject_entry_s"] == pytest.approx(replay["flow_time_to_eject_proof_s"], rel=.01)
        assert decay["eject_entry_bar"] == pytest.approx(replay["proof_target_bar"])
    assert released["details"]["decompression"]["binding"] == "allowance"
    details = cover_gate["details"]
    assert cover_gate["status"] == "FAIL" and cover_gate["value"] is None
    assert not details["checks"]["cycle_model_inputs_qualified"]
    decay = details["decompression"]
    assert .140 <= decay["t_to_release_guard_s"] <= .151
    assert decay["t_to_release_guard_s"] < decay["t_to_eject_entry_s"]
    assert decay["t_to_eject_entry_s"] == pytest.approx(.1508, rel=.01)
    assert decay["physical_min_unload_s"] == pytest.approx(.070 + decay["t_to_eject_entry_s"])
    assert decay["binding"] == "physics"
    violation, = details["cycle_model_input_violations"]
    assert violation["field"] == "cycle_model.process.unload_s"
    assert violation["limit"] == decay["physical_min_unload_s"]


@pytest.mark.parametrize("time_s, relative, qualified", [
    (-.001, True, False), (0., True, True), (.220, False, False), (.221, False, True),
])
def test_cover_unload_qualification_boundary(cover, criteria, time_s, relative, qualified):
    params, original = cover
    params = deepcopy(params)
    minimum_s = original["details"]["decompression"]["physical_min_unload_s"]
    unload_s = minimum_s + time_s if relative else time_s
    params["cycle_model"]["process"]["unload_s"] = unload_s
    gate = calc.evaluate_cycle(params, criteria)
    details = gate["details"]
    assert details["checks"]["cycle_model_inputs_qualified"] is qualified
    assert details["decompression"]["physical_min_unload_s"] == pytest.approx(minimum_s)
    assert "eject_wait_s" not in details["decompression"]
    if qualified:
        commands = {row["command"]: row["time_s"] for row in details["switches"]}
        start_s, end_s = details["stages"]["unload"]
        assert end_s - start_s == pytest.approx(unload_s)
        assert commands["gate_open"] == end_s
        assert commands["eject"] == details["phases"]["gate_open"]["end_s"]
        assert "eject_wait" not in details["stages"]
    else:
        assert gate["status"] == "FAIL"


@pytest.mark.parametrize("change", ["extra_liter", "smaller_orifice", "more_compliance", "second_stage"])
def test_decompression_path_and_volume_sensitivity(cover, criteria, change):
    params, original = cover
    params = deepcopy(params)
    model = params["cycle_model"]
    decay = model["decompression"]
    if change == "extra_liter":
        model["oil"]["cap_dead_L"] += 1.
    elif change == "smaller_orifice":
        decay["path"][0]["d_mm"] *= .9
    elif change == "more_compliance":
        decay["compliance_multiplier"] = 2.5
    else:
        decay["path"][1]["Q_max_L_min"] = 400.
        decay["path"][2]["Q_max_L_min"] = 1100.
        decay["second_stage"] = {"activate_at_bar": 20., "path": [
            {"kind": "orifice", "d_mm": 25., "cd": .62},
            {"kind": "rated", "Q_L_min": 1100., "dp_bar": 5.},
        ]}
    calc.validate_params(params)
    gate = calc.evaluate_cycle(params, criteria)
    mutated = gate["details"]["decompression"]
    baseline = original["details"]["decompression"]
    if change == "second_stage":
        assert mutated["physical_min_unload_s"] < baseline["physical_min_unload_s"]
        assert mutated["conductance_with_second_stage"] > mutated["conductance"]
        primary, line, second = mutated["rated_element_flows"]
        assert [row["element"] for row in (primary, line, second)] == [
            "path[1]", "path[2]", "second_stage.path[1]",
        ]
        assert primary["Q_peak_L_min"] == line["Q_peak_L_min"] == baseline["Q_peak_L_min"]
        assert second["Q_peak_L_min"] == pytest.approx(
            (mutated["conductance_with_second_stage"] - mutated["conductance"]) * sqrt((20 - .20) * 1e5) * 60_000)
        assert [row["exceeds_Q_max"] for row in (primary, line, second)] == [True, False, None]
        assert gate["details"]["checks"]["cycle_model_inputs_qualified"]
        assert gate["status"] == "PASS"
    else:
        assert mutated["physical_min_unload_s"] > baseline["physical_min_unload_s"]


@pytest.mark.parametrize("field, value, expected", [
    ("compliance_multiplier", 1.9, "decompression.compliance_multiplier"),
    ("path", [{"kind": "orifice", "d_mm": 8.5, "cd": .70}], "decompression.path[0].cd"),
    ("second_stage", {"activate_at_bar": 20., "path": [{"kind": "orifice", "d_mm": 8.5, "cd": .70}]},
     "decompression.second_stage.path[0].cd"),
    ("discharge_backpressure_bar", .19, "decompression.discharge_backpressure_bar"),
    ("release_guard_bar", 3.1, "decompression.release_guard_bar"),
    ("eject_entry_bar", .1, "decompression.eject_entry_bar"),
    ("eject_entry_bar", .20, "decompression.eject_entry_bar"),
    ("eject_entry_bar", .535, "decompression.eject_entry_bar"),
])
def test_decompression_input_qualification(criteria, monkeypatch, field, value, expected):
    params = read_params(RELEASED_PARAMS)
    params["cycle_model"]["decompression"][field] = value
    calc.validate_params(params)
    monkeypatch.setattr(calc, "run_reference_cycle", lambda *_: pytest.fail("unqualified model was simulated"))
    gate = calc.evaluate_cycle(params, criteria)
    assert gate["status"] == "FAIL"
    assert not gate["details"]["checks"]["cycle_model_inputs_qualified"]
    assert [row["field"] for row in gate["details"]["cycle_model_input_violations"]] == ["cycle_model." + expected]


def test_reference_label_cannot_relax_limits(criteria):
    params = read_params(RELEASED_PARAMS)
    cfg = params["cycle_model"]["decompression"]
    cfg.update(reference="T-2.6", release_guard_bar=5., discharge_backpressure_bar=0.)
    calc.validate_params(params)
    gate = calc.evaluate_cycle(params, criteria)
    assert gate["status"] == "FAIL" and not gate["details"]["checks"]["cycle_model_inputs_qualified"]
    assert {row["field"]: row["limit"] for row in gate["details"]["cycle_model_input_violations"]} == {
        "cycle_model.decompression.discharge_backpressure_bar": .20,
        "cycle_model.decompression.release_guard_bar": 3.,
    }


def test_entry_limit_uses_current_tf_and_oil_inputs(criteria):
    params = read_params(RELEASED_PARAMS)
    model = params["cycle_model"]
    model["tank"].update(gauge_bar=.62, band_bar=.10)
    model["oil"]["density_kg_m3"] = 850.
    model["valves"]["fill_pipe"]["static_head_m"] = .30
    model["decompression"].pop("reference")
    calc.validate_params(params)
    gate = calc.evaluate_cycle(params, criteria)
    assert gate["status"] == "FAIL" and not gate["details"]["checks"]["cycle_model_inputs_qualified"]
    violation, = gate["details"]["cycle_model_input_violations"]
    assert violation["operator"] == "<="
    assert violation["field"] == "cycle_model.decompression.eject_entry_bar"
    assert violation["limit"] == pytest.approx(.62 - .10 + 850 * 9.81 * .30 / 1e5 - .05)


def test_decompression_time_increases_monotonically_on_volume_grid(cover):
    params, gate = cover
    model, cylinder, _, _ = configure(params, 300.)
    cfg = params["cycle_model"]
    press_bar = gate["details"]["decompression"]["p_start_bar"]
    times = [
        pressure_decay(
            cfg["decompression"], density_kg_m3=cfg["oil"]["density_kg_m3"],
            cap_volume_m3=dead_L / 1000 + cylinder.cap_m2 * model.press_end_m,
            bulk_modulus_Pa=cfg["oil"]["bulk_modulus_Pa"], p_start_bar=press_bar,
        )["t_to_eject_entry_s"]
        for dead_L in [0.8, *range(1, 9)]
    ]
    assert all(a < b for a, b in zip(times, times[1:]))


@pytest.mark.parametrize("target", ["release_guard", "eject_entry"])
def test_analytic_decompression_matches_numerical_integration(cover, target):
    _, gate = cover
    decay = gate["details"]["decompression"]
    p_Pa = decay["p_start_bar"] * 1e5
    p_target_Pa = decay[f"{target}_bar"] * 1e5
    p_back_Pa = decay["discharge_backpressure_bar"] * 1e5
    compliance_m3_Pa = decay["compliance_mL_bar"] / 1e11
    conductance = decay["conductance"]
    step_s = .00005
    elapsed_s = 0.
    while p_Pa > p_target_Pa:
        slope_Pa_s = -(conductance / compliance_m3_Pa) * sqrt(p_Pa - p_back_Pa)
        step = min(step_s, (p_target_Pa - p_Pa) / slope_Pa_s)
        if step < step_s:
            elapsed_s += step
            break
        p_Pa += slope_Pa_s * step_s
        elapsed_s += step_s
    assert decay[f"t_to_{target}_s"] == pytest.approx(elapsed_s, rel=.005)


def test_a_tighter_gate_guard_is_also_required_at_unload_end(criteria, cover):
    params, _ = cover
    params = deepcopy(params)
    cfg = params["cycle_model"]
    cfg["decompression"]["release_guard_bar"] = .4
    cfg["process"]["unload_s"] = .221
    gate = calc.evaluate_cycle(params, criteria)
    details = gate["details"]
    decay = details["decompression"]
    assert gate["status"] == "FAIL" and not details["checks"]["cycle_model_inputs_qualified"]
    assert .070 + decay["t_to_eject_entry_s"] < .221 < decay["physical_min_unload_s"]
    assert decay["physical_min_unload_s"] == pytest.approx(.070 + decay["t_to_release_guard_s"])
