"""Analytical and gate-level tests for dosing and the tail controls."""

from dataclasses import replace
from pathlib import Path

import pytest
import yaml

from ops.gates.calc_gates import evaluate_cycle, validate_params
from ops.gates.cycle_model.qualification import input_violations
from ops.gates.cycle_model.pump_set import PumpSetDrive, SectionState
from ops.gates.cycle_model.sequence import Prechamber
from ops.gates.gate_report import read_criteria


ROOT = Path(__file__).resolve().parents[2]
CALIBRATION = yaml.safe_load((ROOT / "ops/calibration/cycle_t04e/analytic.yaml").read_bytes())
CRITERIA = read_criteria((ROOT / "ops/criteria/design_criteria.yaml").read_bytes())["criteria"]


@pytest.fixture
def overlap():
    path = ROOT / "calc/T-0.4e/params/params.a2-0_overlap.yaml"
    return yaml.safe_load(path.read_bytes())


@pytest.mark.parametrize("case", CALIBRATION["feed"]["cases"], ids=lambda case: case["name"])
def test_feed_from_analytic_tail(case):
    data = CALIBRATION["feed"]
    geometry = Prechamber(**{key: data[key] for key in Prechamber.__dataclass_fields__})
    shoe = [list(row) for row in data["shoe_steps"]]
    shoe[-1][-1] = case["shoe_travel_mm"]
    retract = [list(row) for row in data["return_steps"]]
    # The final millimetres of return complete before tail_end_s.
    retract[-1][1] = min(1., case["tail_end_s"] - retract[-1][0])
    schedule = replace(geometry, park_z_mm=case["park_z_mm"]).schedule(
        {"pre_up": shoe, "return": retract}, case["tail_end_s"], data["main_travel_mm"],
        case["dose_kg"], data["bulk_kg_m3"], case["feed_s"])
    assert schedule["feed_start_s"] == pytest.approx(2.)
    assert schedule["window_clear_s"] == pytest.approx(case["window_clear_s"])
    assert schedule["fed_before_window_clear_L"] == pytest.approx(case["before_clear_L"])
    assert schedule["feed_end_s"] == pytest.approx(case["feed_end_s"])
    assert schedule["precompaction_ready_s"] == pytest.approx(case["ready_s"])


@pytest.mark.parametrize("mutation, field, expected", [
    ("missing_justification", "feed_overlap.justification", "required"),
    ("missing_main_home", "feed_overlap.interlocks.main_home", "required"),
    ("zero_capacity", "feed_overlap", "nonpositive_usable_prechamber_capacity"),
    ("inlet_above_park", "feed_overlap", "shoe_below_feed_inlet"),
    ("punch_above_window", "feed_overlap", "punch_sweep_above_window"),
    ("priority_without_device", "tail_oil_priority.hardware", "required"),
    ("priority_repeated_branch", "tail_oil_priority.order", "permutation"),
])
def test_unqualified_sequence_is_a_gate_failure(overlap, mutation, field, expected):
    sequence = overlap["cycle_model"]["sequence"]
    feed = sequence["feed_overlap"]
    match mutation:
        case "missing_justification":
            del feed["justification"]
        case "missing_main_home":
            del feed["interlocks"]["main_home"]
        case "zero_capacity":
            feed["freeboard_mm"] = 300
        case "inlet_above_park":
            feed["feed_inlet_top_z_mm"] = 400
        case "punch_above_window":
            feed["punch_top_z_mm"] += 1
        case "priority_without_device":
            sequence["tail_oil_priority"] = {"order": ["pre", "main", "gate"]}
        case "priority_repeated_branch":
            sequence["tail_oil_priority"] = {"order": ["pre", "main", "pre"]}
    validate_params(overlap)
    result = evaluate_cycle(overlap, CRITERIA)
    assert result["status"] == "FAIL"
    row, = result["details"]["cycle_model_input_violations"]
    assert row["field"] == f"cycle_model.sequence.{field}"
    assert expected in row.get("reason", row.get("operator"))


def test_selected_event_can_release_feed_before_shoe_clears_inlet(overlap):
    overlap["cycle_model"]["sequence"]["feed_overlap"]["feed_start_after"] = "return_window_clear"
    result = evaluate_cycle(overlap, CRITERIA)
    assert result["status"] == "FAIL"
    assert result["details"]["reason"] == "feed_starts_with_shoe_below_inlet"


def test_explicit_default_controls_match_absent_controls():
    params = yaml.safe_load((ROOT / "calc/T-2.9g/params/params.t29g_cover.yaml").read_bytes())
    before = evaluate_cycle(params, CRITERIA)
    params["cycle_model"]["sequence"] = {
        "feed_overlap": False,
        "tail_oil_priority": {"order": ["main", "gate", "pre"]},
    }
    assert evaluate_cycle(params, CRITERIA) == before


def test_cam_qualification_applies_only_when_cam_moves(overlap):
    cfg = overlap["cycle_model"]
    cfg["valves"]["cam_metering_L_min"] *= 2
    cfg["mechanics"]["cam_resistance_N"] = 0.
    assert input_violations(overlap) == []
    cfg["mechanics"]["cam_stroke_mm"] = 12.
    assert {row["field"] for row in input_violations(overlap)} == {
        "cycle_model.valves.cam_metering_L_min", "cycle_model.mechanics.cam_resistance_N"}


def test_power_guard_reopens_inside_the_step():
    data = CALIBRATION["power_guard"]
    oil = dict(temperature_C=40., viscosity_C_mm2_s=[[40, 46], [100, 7]])
    cfg = dict(motor_rpm=data["rpm"], standby_bar=7., main_shaft_limit_kW=data["power_limit_kW"],
               line_limit_L_min=100., coupling_loss_kW=0., pump_set=[dict(
                   name="power", control="power", displacement_cm3_rev=data["displacement_cm3_rev"],
                   destroke_s=data["destroke_s"], max_pressure_bar=315., standby_bar=7.,
                   zero_stroke_loss_kW=0., efficiency_maps=[{"points": [[0, 1., 1.], [315, 1., 1.]]}])])
    pump = PumpSetDrive(cfg, oil, 0.)
    state = (SectionState(data["initial_fraction"]),)
    nominal_flow_L_min = cfg["pump_set"][0]["displacement_cm3_rev"] * cfg["motor_rpm"] / 1000
    dt_s = data["window_s"]
    whole = pump.step(state, data["pressure_bar"], nominal_flow_L_min, dt_s)
    assert whole.blocked_s == pytest.approx(data["lock_s"], abs=1e-8)
    assert whole.useful_L_min == pytest.approx(data["mean_flow_L_min"], abs=1e-5)
    assert whole.peak_kW <= data["power_limit_kW"] + 1e-6
    parts = []
    for _ in range(4):
        parts.append(pump.step(state, data["pressure_bar"], nominal_flow_L_min, dt_s / 4))
        state = parts[-1].state
    assert sum(part.blocked_s for part in parts) == pytest.approx(whole.blocked_s)
    assert sum(part.useful_L_min for part in parts) / 4 == pytest.approx(whole.useful_L_min)
    assert sum(part.shaft_kW for part in parts) / 4 == pytest.approx(whole.shaft_kW)
    restarted = pump.step((SectionState(data["initial_fraction"]),), data["pressure_bar"],
                          nominal_flow_L_min, dt_s, restart_L_min_s=data["restart_L_min_s"])
    assert restarted.useful_L_min == pytest.approx(data["restarted_mean_flow_L_min"], abs=1e-5)
