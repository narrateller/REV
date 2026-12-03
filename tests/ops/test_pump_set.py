"""T-0.4d analytic pump and CLI gate cases."""

from pathlib import Path

import pytest
import yaml

from ops.gates.cycle_model.drive import build_drive
from ops.gates.cycle_model.hydraulics import Cycle, Cylinder, Motion


ROOT = Path(__file__).resolve().parents[2]
FIXTURE = yaml.safe_load((ROOT / "ops/calibration/cycle_t04d/analytic.yaml").read_bytes())
OIL = dict(temperature_C=40, viscosity_C_mm2_s=[[40, 46], [100, 7]])
TOLERANCE = FIXTURE["tolerance_fraction"]


def fixed(name, displacement_cm3_rev, **extras):
    eta_v, eta_hm = (FIXTURE["single_fixed"][key] for key in ("eta_v", "eta_hm"))
    return dict(name=name, control="fixed", displacement_cm3_rev=displacement_cm3_rev,
                max_pressure_bar=315, standby_bar=7, zero_stroke_loss_kW=0,
                efficiency_maps=[{"points": [[0, eta_v, eta_hm], [315, eta_v, eta_hm]]}], **extras)


def drive(*sections, shaft_limit_kW=35):
    cfg = dict(type="pump_set", motor_rpm=FIXTURE["motor_rpm"], coupling_loss_kW=0,
               standby_bar=7, line_limit_L_min=300, main_shaft_limit_kW=shaft_limit_kW, pump_set=sections)
    return build_drive(cfg, OIL, 0.)


def test_no_load_motion_time_matches_volume_over_flow():
    fixture = FIXTURE["single_fixed"]
    data = fixture["unloaded"]
    pump = drive(fixed("one", fixture["displacement_cm3_rev"]))
    ram = Cylinder(100, 20, 200, 1)
    stroke_m = data["oil_L"] / (1000 * ram.cap_m2)
    motion = Motion("synthetic", "main_cylinder", ram, "extend", stroke_m, 1., lambda _: 0.,
                    losses_bar=(0., 0., 0.))
    cycle = Cycle(300, .000625, None, pump=pump, switch_s=0.)
    cycle.run_group([motion])
    assert pump.capacity_L_min(data["standby_bar"]) == pytest.approx(data["flow_L_min"], rel=TOLERANCE)
    assert cycle.pump_oil_L == pytest.approx(data["oil_L"], rel=TOLERANCE)
    assert cycle.time_s == pytest.approx(data["phase_s"], rel=TOLERANCE)
    assert cycle.boost_L == cycle.charge_L == 0


def test_shaft_power_torque_and_square_follow_efficiency():
    fixture = FIXTURE["single_fixed"]
    point = fixture["loaded"]
    pump = drive(fixed("one", fixture["displacement_cm3_rev"]))
    step = pump.step(pump.initial_state, point["pressure_bar"], 300, .01)
    expected_kW = point["pressure_bar"] * step.useful_L_min / (600 * fixture["eta_v"] * fixture["eta_hm"])
    assert step.shaft_kW == pytest.approx(expected_kW, rel=TOLERANCE)
    assert step.shaft_kW == pytest.approx(point["shaft_kW"], rel=TOLERANCE)
    assert step.mean_square_kW2 == pytest.approx(expected_kW**2, rel=TOLERANCE)
    _, (sample,) = step.sections[0]
    assert sample[2] == pytest.approx(point["shaft_torque_Nm"], rel=TOLERANCE)


def test_unloading_timers_and_hysteresis_change_flow_midstep():
    data = FIXTURE["high_low"]
    unloader = {key: data[key] for key in ("unload_bar", "reload_bar", "unload_delay_s", "reload_delay_s")}
    pump = drive(fixed("low", data["low_displacement_cm3_rev"], unloader=unloader),
                 fixed("high", data["high_displacement_cm3_rev"]))
    assert pump.capacity_L_min(60) == pytest.approx(data["loaded_flow_L_min"], rel=TOLERANCE)
    assert pump.capacity_L_min(100) == pytest.approx(data["unloaded_flow_L_min"], rel=TOLERANCE)
    dt_s = data["crossing_step_s"]
    first = pump.step(pump.initial_state, 70, 300, dt_s)
    assert first.interlocked and first.state[0].pending_s == pytest.approx(dt_s, rel=TOLERANCE)
    assert first.useful_L_min == 0
    assert {row[0] for _, points in first.sections for row in points} == {70}
    second = pump.step(first.state, 70, 300, dt_s)
    assert second.useful_L_min == pytest.approx(data["crossing_high_mean_L_min"], rel=TOLERANCE)
    assert not second.state[0].loaded
    band = pump.step(second.state, 60, 300, dt_s)
    assert not band.state[0].loaded
    low = pump.step(band.state, 55, 300, .04)
    assert low.useful_L_min == pytest.approx(data["crossing_low_mean_L_min"], rel=TOLERANCE)
    assert low.state[0].loaded


def test_three_sections_share_motor_with_independent_regulators():
    constant = fixed("fixed", 20)
    pressure = fixed("pressure", 40) | dict(control="pressure", pressure_cutoff_bar=150,
                                             onstroke_s=.1, destroke_s=.1)
    power = fixed("power", 40) | dict(control="power", power_limit_kW=10,
                                       onstroke_s=.2, destroke_s=.2)
    pump = drive(constant, pressure, power, shaft_limit_kW=20)
    at_200 = pump.step(pump.initial_state, 200, 300, .2)
    assert at_200.state[1].fraction == 0
    assert at_200.peak_kW == pytest.approx(20)
    assert at_200.state[2].fraction == pytest.approx(.3)
    assert at_200.useful_L_min < pump.capacity_L_min(200)
    assert at_200.mean_square_kW2 != pytest.approx(at_200.shaft_kW**2)
    assert pump.step(at_200.state, 100, 300, .3).state[1].fraction > 0


def test_viscosity_and_pressure_maps_interpolate():
    section = fixed("test", 40)
    section["efficiency_maps"] = [
        {"viscosity_mm2_s": 32, "points": [[0, .8, .8], [100, .6, .6]]},
        {"viscosity_mm2_s": 60, "points": [[0, 1., 1.], [100, .8, .8]]},
    ]
    pump = drive(section)
    step = pump.step(pump.initial_state, 50, 300, .01)
    assert step.useful_L_min == pytest.approx(48)
    assert step.peak_kW == pytest.approx(6.25)
