"""Physical G-CYCLE contract, conservation and physical sensitivity checks."""

import builtins
from copy import deepcopy
import json
from math import sqrt
from pathlib import Path

import pytest

from ops.gates import calc_gates as calc
from ops.gates.cycle_model.decompression import pressure_decay
from ops.gates.cycle_model.decompression_hp import check_high_pressure, integrate_release, summarize_release
from ops.gates.cycle_model.decompression_lp import check_low_pressure, flooded_line, line_properties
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
RELEASED_COVER = ROOT / "calc/T-2.9g/params/params.t29g_cover.yaml"
T04C = ROOT / "ops/calibration/cycle_t04c"
GLOBAL_TIMES = {
    ("process", "feed_s"), ("process", "hold_s"), ("process", "unload_s"),
    ("process", "valve_switch_s"), ("process", "handover_interlock_s"),
    ("pump", "destroke_s"), ("pump", "onstroke_s"), ("pump", "control_delay_s"),
    ("mp", "changeover_allowance_s"), ("pilot", "reservation_window_s"),
    ("pilot", "valve_response_s"), ("pilot", "idle_charge_reserve_s"),
    ("decompression", "discharge", "opening_s"), ("decompression", "discharge", "closing_s"),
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
    assert released["status"] == "FAIL"
    lp = released["details"]["decompression_lp"]
    assert not released["details"]["checks"]["decompression_lp_column"]
    power_loss = lp["scenarios"]["power_loss"]
    assert power_loss["converged"]
    assert [row["cells"] for row in power_loss["grids"]] == [64, 128, 256]
    for row in power_loss["grids"]:
        assert not row["p3_pass"]
        assert 10 <= row["P3_collapse_peak_gauge_bar"] <= 20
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
            decay["path"][0] | dict(name="auxiliary_orifice", flow_index=0, d_mm=25.),
            decay["path"][1] | dict(flow_index=1, Q_max_L_min=1100.,
                                   length_m=0., ID_mm=None, volume_L_after=0.),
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
        assert [row["exceeds_Q_max"] for row in (primary, line, second)] == [True, False, False]
        assert gate["details"]["checks"]["cycle_model_inputs_qualified"]
        hp = gate["details"]["decompression_hp"]
        assert hp["Q_max_L_min_by_element"]["path[0].MD"] == 400.
        assert hp["Q_max_L_min_by_element"]["second_stage.path[1].MD"] == 1100.
        assert hp["Q_L_min_by_element"]["path[0].MD"] > 400.
        assert hp["Q_L_min_by_element"]["second_stage.path[1].MD"] < 1100.
        assert not gate["details"]["checks"]["decompression_hp_flow"]
        assert gate["status"] == "FAIL"
    else:
        assert mutated["physical_min_unload_s"] > baseline["physical_min_unload_s"]


@pytest.mark.parametrize("field, value, expected", [
    ("compliance_multiplier", 1.9, "decompression.compliance_multiplier"),
    ("path", None, "decompression.path[0].cd"),
    ("second_stage", None, "decompression.second_stage.path[0].cd"),
    ("discharge_backpressure_bar", .19, "decompression.discharge_backpressure_bar"),
    ("release_guard_bar", 3.1, "decompression.release_guard_bar"),
    ("eject_entry_bar", .1, "decompression.eject_entry_bar"),
    ("eject_entry_bar", .20, "decompression.eject_entry_bar"),
    ("eject_entry_bar", .535, "decompression.eject_entry_bar"),
])
def test_decompression_input_qualification(criteria, monkeypatch, field, value, expected):
    params = read_params(RELEASED_PARAMS)
    discharge = params["cycle_model"]["decompression"]
    if field == "path":
        discharge["path"][0]["cd"] = .70
    elif field == "second_stage":
        second_orifice = discharge["path"][0] | dict(name="auxiliary", flow_index=0, cd=.70)
        second_md = discharge["path"][1] | dict(flow_index=1, volume_L_after=0.)
        discharge[field] = {"activate_at_bar": 20., "path": [second_orifice, second_md]}
    else:
        discharge[field] = value
    calc.validate_params(params)
    monkeypatch.setattr(calc, "run_reference_cycle", lambda *_: pytest.fail("unqualified model was simulated"))
    gate = calc.evaluate_cycle(params, criteria)
    assert gate["status"] == "FAIL"
    assert not gate["details"]["checks"]["cycle_model_inputs_qualified"]
    assert [row["field"] for row in gate["details"]["cycle_model_input_violations"]] == ["cycle_model." + expected]


@pytest.mark.parametrize("stage", ["path", "second_stage.path"])
@pytest.mark.parametrize("defect", ["renamed", "missing_limit", "null_limit", "line", "over_limit", "duplicate"])
def test_each_decompression_path_requires_one_rated_md(criteria, monkeypatch, stage, defect):
    params = read_params(RELEASED_COVER)
    decay = params["cycle_model"]["decompression"]
    path = decay["path"]
    md = next(row for row in path if row["name"] == "MD")
    if stage == "second_stage.path":
        md = md | dict(flow_index=0, volume_L_after=0.)
        path = [md]
        decay["second_stage"] = {"activate_at_bar": 20., "path": path}
    field = f"cycle_model.decompression.{stage}"
    md_field = f"{field}[{path.index(md)}]"
    if defect == "renamed":
        md["name"] = "other_valve"
    elif defect == "duplicate":
        path.append(md | dict(flow_index=len(path), volume_L_after=0.))
    elif defect == "line":
        md["component"] = "line"
        field = f"{md_field}.component"
    else:
        field = f"{md_field}.Q_max_L_min"
        if defect == "missing_limit":
            del md["Q_max_L_min"]
        elif defect == "null_limit":
            md["Q_max_L_min"] = None
        else:
            md["Q_max_L_min"] = 1101.
    calc.validate_params(params)
    monkeypatch.setattr(calc, "run_reference_cycle", lambda *_: pytest.fail("unqualified model was simulated"))
    gate = calc.evaluate_cycle(params, criteria)
    assert gate["status"] == "FAIL"
    assert not gate["details"]["checks"]["cycle_model_inputs_qualified"]
    assert [row["field"] for row in gate["details"]["cycle_model_input_violations"]] == [field]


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


@pytest.mark.parametrize("filename, group, fields", [
    (RELEASED_COVER, "pilot", "sections independent_unloaders charge_priority control_source consumers continuous_leaks"),
    (RELEASED_COVER, "pilot.sections", "PX PXA"),
    (RELEASED_COVER, "pilot.consumers.0", "name command volume_L source"),
    (RELEASED_COVER, "pilot.continuous_leaks.0", "name leak_L_min_at_100_bar source"),
    (RELEASED_COVER, "decompression", "discharge"),
    (RELEASED_COVER, "decompression.path.0", "kind name component flow_index length_m ID_mm volume_L_after K_after Q_max_L_min source"),
    (RELEASED_COVER, "decompression.path.2", "d_tol_plus_mm"),
    (RELEASED_COVER, "decompression.discharge",
     "topology source diffuser_length_m vented diffuser_submergence_mm BD_clearance_over_T0_max_mm"),
    (RELEASED_PARAMS, "decompression.discharge",
     "length_m ID_mm wall_mm wall_modulus_Pa darcy_factor outlet_gauge_bar vapour_abs_bar local_loss_dp_bar local_loss_Q_L_min opening_s closing_s post_close_transits"),
])
def test_missing_transient_fields_fail_qualification(criteria, monkeypatch, filename, group, fields):
    source = read_params(filename)
    monkeypatch.setattr(calc, "run_reference_cycle", lambda *_: pytest.fail("unqualified model was simulated"))
    for field in fields.split():
        params = deepcopy(source)
        row = params["cycle_model"]
        qualified_path = "cycle_model"
        for key in group.split("."):
            if key.isdigit():
                row = row[int(key)]
                qualified_path += f"[{key}]"
            else:
                row = row[key]
                qualified_path += f".{key}"
        del row[field]
        calc.validate_params(params)
        gate = calc.evaluate_cycle(params, criteria)
        assert gate["status"] == "FAIL"
        assert not gate["details"]["checks"]["cycle_model_inputs_qualified"]
        violation, = gate["details"]["cycle_model_input_violations"]
        assert violation["field"] == f"{qualified_path}.{field}"


@pytest.fixture(scope="module")
def t29g_cover(criteria):
    params = read_params(RELEASED_COVER)
    return params, calc.evaluate_cycle(params, criteria)


def test_cover_with_new_checks_keeps_cycle_and_power(t29g_cover):
    _, gate = t29g_cover
    details = gate["details"]
    assert gate["status"] == "PASS"
    assert gate["value"] == pytest.approx(5.945)
    assert details["rms_power_kW"] == pytest.approx(29.925, abs=.005)
    pilot = details["pilot_x150_replay"]
    assert 128 <= pilot["X150_min_bar"] <= 133
    assert pilot["X150_min_bar"] < min(row["replay_min_bar"] for row in pilot["grids"])
    assert [row["step_s"] for row in pilot["grids"]] == [.000625, .0003125]
    assert all(row["cycles_checked"] >= 600 or row["repeating_period_cycles"] for row in pilot["grids"])


@pytest.mark.parametrize("mutation", ["coupled_pilot", "XZV_exhaustion"])
def test_pilot_replay_fails_on_exhausted_inventory(t29g_cover, criteria, mutation):
    baseline, _ = t29g_cover
    if mutation == "coupled_pilot":
        params = read_params(T04C / "mutation_coupled_pilot.params.yaml")
    else:
        params = deepcopy(baseline)
        pilot = params["cycle_model"]["pilot"]
        next(row for row in pilot["consumers"] if row["name"] == "XZV")["volume_L"] = pilot["gas_volume_L"]
    gate = calc.evaluate_cycle(params, criteria)
    assert gate["status"] == "FAIL"
    assert not gate["details"]["checks"]["pilot_x150_replay"]
    pilot = gate["details"]["pilot_x150_replay"]
    assert pilot["model_floor_reached"] and pilot["X150_min_bar"] is None
    assert min(row["replay_minimum_inventory_L"] for row in pilot["grids"]) < 0


def test_hp_pressure_rate_increases_with_tolerance_and_decreases_with_cap_volume(t29g_cover, criteria):
    params, gate = t29g_cover
    model = params["cycle_model"]
    cfg, oil = model["decompression"], model["oil"]
    release = gate["details"]["decompression"]
    rates = []
    for tolerance_mm in (0., .02, .04):
        trial = deepcopy(cfg)
        next(row for row in trial["path"] if row["name"] == "OR8")["d_tol_plus_mm"] = tolerance_mm
        hp, _ = check_high_pressure(trial, oil, release)
        rates.append(hp["dp_dt_bar_ms"])
    assert rates[0] < rates[1] < rates[2]
    enlarged = deepcopy(params)
    enlarged["cycle_model"]["oil"]["cap_dead_L"] += 1
    details = calc.evaluate_cycle(enlarged, criteria)["details"]
    assert details["decompression"]["cap_volume_L"] == pytest.approx(release["cap_volume_L"] + 1)
    assert details["decompression_hp"]["dp_dt_bar_ms"] < rates[1]


def test_hp_flow_check_fails_without_flow_limits(t29g_cover):
    params, gate = t29g_cover
    model = params["cycle_model"]
    cfg = deepcopy(model["decompression"])
    for row in cfg["path"]:
        row.pop("Q_max_L_min", None)
    hp, _ = check_high_pressure(cfg, model["oil"], gate["details"]["decompression"])
    assert hp["Q_max_L_min_by_element"] == {}
    assert hp["dp_dt_pass"]
    assert hp["flow_pass"] is False


def test_hp_matches_analytic_spill_without_line_storage_or_inertia(t29g_cover):
    params, gate = t29g_cover
    cfg = deepcopy(params["cycle_model"]["decompression"])
    for element in cfg["path"]:
        element.update(volume_L_after=0., length_m=0.)
        if element["kind"] == "orifice":
            element["d_mm"] += element["d_tol_plus_mm"]
            element["d_tol_plus_mm"] = 0.
    oil = params["cycle_model"]["oil"]
    release = gate["details"]["decompression"]
    analytical = pressure_decay(cfg, density_kg_m3=oil["density_kg_m3"], cap_volume_m3=release["cap_volume_L"] / 1000,
                                bulk_modulus_Pa=oil["bulk_modulus_Pa"], p_start_bar=release["p_start_bar"])
    trace = integrate_release(cfg, oil, release)
    instantaneous = summarize_release(trace, 0)
    assert instantaneous["Q_L_min_by_element"]["MD"] == pytest.approx(analytical["Q_peak_L_min"], rel=.005)
    assert instantaneous["dp_dt_bar_ms"] == pytest.approx(analytical["max_dp_dt_bar_ms"], rel=.005)
    for target in ("release_guard", "eject_entry"):
        expected = analytical[f"t_to_{target}_s"]
        first = next(t for t, p in zip(trace["time_s"], trace["pressure_Pa"][0], strict=True)
                     if p <= cfg[f"{target}_bar"] * 1e5)
        assert first == pytest.approx(expected, rel=.005)


def test_hp_interstage_charge_increases_rate_and_md_flow(t29g_cover):
    params, gate = t29g_cover
    model = params["cycle_model"]
    cfg = deepcopy(model["decompression"])
    d1 = next(element for element in cfg["path"] if element["name"] == "D1")
    design_L = d1["volume_L_after"]
    ordered = []
    for volume_L in (0, design_L, .02, .08):
        d1["volume_L_after"] = volume_L
        hp, _ = check_high_pressure(cfg, model["oil"], gate["details"]["decompression"])
        ordered.append((hp["dp_dt_bar_ms"], hp["Q_L_min_by_element"]["MD"]))
    rates, flows = zip(*ordered, strict=True)
    assert rates == tuple(sorted(rates))
    assert flows == tuple(sorted(flows))
    assert ordered[0][0] < ordered[-1][0] and ordered[0][1] < ordered[-1][1]


def test_hp_long_d1_keeps_both_failures_when_inertia_is_varied(t29g_cover):
    _, gate = t29g_cover
    model = read_params(T04C / "t29f_D1.params.yaml")["cycle_model"]
    cfg = model["decompression"]
    d1 = next(element for element in cfg["path"] if element["name"] == "D1")
    nominal_length_m = d1["length_m"]
    rates = []
    for multiple in (.5, 1, 2):
        d1["length_m"] = nominal_length_m * multiple
        hp, _ = check_high_pressure(cfg, model["oil"], gate["details"]["decompression"])
        assert not hp["dp_dt_pass"] and not hp["flow_pass"]
        rates.append(hp["dp_dt_bar_ms"])
    assert rates[0] > rates[1] > rates[2]


@pytest.mark.parametrize("field, value", [
    ("diffuser_length_m", .31), ("vented", False),
    ("diffuser_submergence_mm", 9.9), ("BD_clearance_over_T0_max_mm", 299.),
])
def test_open_tank_fails_each_geometry_limit(t29g_cover, field, value):
    params, _ = t29g_cover
    cfg = params["cycle_model"]["decompression"]["discharge"] | {field: value}
    result = check_low_pressure(cfg, None, None, None, None)
    assert not result["passed"] and result["failed_fields"] == [field]


def test_short_wide_lp_line_reduces_the_peak(t29g_cover):
    _, gate = t29g_cover
    model = read_params(RELEASED_PARAMS)["cycle_model"]
    cfg = model["decompression"]
    oil, process = model["oil"], model["process"]
    _, trace = check_high_pressure(cfg, oil, gate["details"]["decompression"])
    line = cfg["discharge"]
    args = oil, model["tank"]["ambient_bar"], trace, process["unload_s"] - process["valve_switch_s"]
    baseline = check_low_pressure(line, *args, grids=(16, 32, 64))
    short_wide = check_low_pressure(line | {"length_m": .3, "ID_mm": 2 * line["ID_mm"]}, *args, grids=(16, 32, 64))
    assert short_wide["P1_peak_gauge_bar"] < baseline["P1_peak_gauge_bar"]
    assert (short_wide["P3_collapse_peak_gauge_bar"] or 0.) < baseline["P3_collapse_peak_gauge_bar"]


def test_moc_instantaneous_closure_matches_joukowsky():
    model = read_params(RELEASED_PARAMS)["cycle_model"]
    line = model["decompression"]["discharge"] | {"darcy_factor": 0., "local_loss_dp_bar": 0.}
    oil = model["oil"]
    area_m2, wave_m_s = line_properties(line, oil)
    velocity_m_s = 1.
    expected_rise_bar = oil["density_kg_m3"] * wave_m_s * velocity_m_s / 1e5
    for cells in (16, 32, 64):
        row = flooded_line(line, oil, model["tank"]["ambient_bar"], cells, lambda t: 0. * t,
                           line["length_m"] / wave_m_s / 2, initial_Q_m3_s=-area_m2 * velocity_m_s)
        assert row["P1_peak_gauge_bar"] - line["outlet_gauge_bar"] == pytest.approx(expected_rise_bar, rel=.02)


def test_main_accumulator_rails_can_be_omitted_independently():
    params = read_params(RELEASED_COVER)
    model = params["cycle_model"]
    lp = model.pop("lp")
    model.pop("mp")
    calc.validate_params(params)
    _, _, settings, _ = configure(params, 300)
    assert not settings["accumulator"]
    assert "mp_accumulator_kwargs" not in settings
    assert "hp_accumulator_kwargs" not in settings
    model["mp"] = (lp | dict(routes=["return"], cycle_budget_L=.5,
                            changeover_allowance_s=.05, pilot_shift_L=.01))
    del model["mp"]["charge_drop_bar"]
    model["hp"] = {name: lp[name] for name in
                   ("shell_L", "precharge_bar", "low_bar", "high_bar", "delivery_L_min", "exponent")}
    calc.validate_params(params)
    _, _, settings, _ = configure(params, 300)
    assert not settings["accumulator"]
    assert settings["mp_accumulator_kwargs"]["shell_L"] == lp["shell_L"]
    assert settings["hp_accumulator_kwargs"]["shell_L"] == lp["shell_L"]
