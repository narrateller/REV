"""Round-two sensitivities. Gate outputs are produced separately, with v5 inputs."""

from copy import deepcopy
from math import fsum, pi

from calculate import (
    APPROACH_MM, BORE_MM, DOSE_KG, EJECT_OVERTRAVEL_MM, ROOF_MM, WINDOW_MM,
    WORKING_STROKE_MM, catalog_section, load_yaml, make_params, pump_catalog_check,
)
from engineering import build_mass, cost_estimate
from ops.gates.cycle_model.hydraulics import periodic_run
from ops.gates.cycle_model.inputs import configure
from ops.gates.cycle_model.pilot import extra_shift_volume_L, shaft_balance
from ops.gates.cycle_model.pump_set import PumpSetDrive


COARSE_STEP_S = .000625
CORRECTIONS = ("D1", "D2", "D3", "return", "HP", "shoe")


def model_run(params, *, step_s=COARSE_STEP_S):
    cfg = params["cycle_model"]
    process, pump, pilot = (cfg[key] for key in ("process", "pump", "pilot"))
    model, cylinder, settings, fill = configure(params, 300)
    run = periodic_run(model, cylinder, process["bulk_density_kg_m3"], process["feed_s"], settings, step_s)
    if not run["feasible"]:
        raise RuntimeError(run)
    tolerance = (1 + pump["torque_tolerance"]) * pump["speed_ceiling_rpm"] / pump["rated_motor_rpm"]
    switch_s, handover_s = (process[key] for key in ("valve_switch_s", "handover_interlock_s"))
    power = shaft_balance(run, pilot, switch_s, handover_s, pump["combined_shaft_limit_kW"],
                          tolerance, extra_shift_volume_L(cfg))
    shaft_pilot_kJ = (power["shaft_energy_kJ"] / tolerance - run["shaft_energy_kJ"]
                     - handover_s * pump["combined_shaft_limit_kW"] + pilot["standby_kW"] * run["cycle_s"])
    return (dict(cycle_s=power["cycle_s"], rms_kW=power["rms_kW"], peak_kW=power["peak_kW"],
                 pilot_shaft_kJ=shaft_pilot_kJ), run, fill)


def metric_delta(after, before):
    return {key: after[key] - before[key] for key in after}


def dose_schedule(params, run):
    cfg = params["cycle_model"]
    event = run["motion_events"]
    stage = run["stage_events"]
    window_right_x_mm = APPROACH_MM + WINDOW_MM
    gate_x_mm = window_right_x_mm + ROOF_MM
    feed_s = cfg["process"]["feed_s"]
    return_inset_mm = cfg["mechanics"]["gate_close_inset_mm"]
    pre_travel_mm = cfg["mechanics"]["shoe_travel_mm"]
    freeboard_mm = 10.
    drop_freeboard_mm = 5.
    required_headspace_mm = pre_travel_mm - freeboard_mm + drop_freeboard_mm
    shoe_volume_clear_s = next(start_s + dt_s for start_s, dt_s, *_, travel_mm in run["motion_steps"]["pre_up"]
                               if travel_mm >= required_headspace_mm)
    punch_home_s = event["return"]["end_s"]
    earliest_drop_s = max(punch_home_s, shoe_volume_clear_s)
    feed_credit_s = min(feed_s, max(0., stage["feed"][0] - earliest_drop_s))
    # Earliest material release keeps the punch entirely out of the window
    # and begins only when the full loose dose can fit below the shoe.
    completed_feed_s = max(stage["feed"][0], earliest_drop_s + feed_s)
    dose_capacity_L = (60 + pre_travel_mm) * 150 * WINDOW_MM / 1e6
    pile_L = 1000 * DOSE_KG / cfg["process"]["bulk_density_kg_m3"]
    return dict(
        coordinate_system="x от торца пуансона в парковке, z от дна камеры",
        feed_window_x_mm=[APPROACH_MM, window_right_x_mm], gate_plane_x_mm=gate_x_mm,
        punch_eject_end_x_mm=WORKING_STROKE_MM,
        shoe_release_punch_x_mm=gate_x_mm, shoe_release_tip_to_window_mm=ROOF_MM,
        shoe_and_punch_vertical_separation="Башмак отходит вверх от z≈60 мм. Зазоры требуют проверки компоновкой.",
        gate_close_punch_x_mm=gate_x_mm - return_inset_mm,
        gate_close_punch_to_gate_mm=return_inset_mm,
        drop_punch_x_max_mm=0., drop_punch_to_window_mm=APPROACH_MM,
        drop_min_shoe_underside_z_mm=60 + required_headspace_mm,
        parked_shoe_underside_z_mm=60 + pre_travel_mm,
        parked_shoe_freeboard_mm=freeboard_mm, drop_freeboard_mm=drop_freeboard_mm,
        dose_volume_L=pile_L, parked_shoe_capacity_L=dose_capacity_L,
        dose_drop_earliest_s=earliest_drop_s, dose_drop_s=feed_s,
        dose_overlap_credit_s=feed_credit_s,
        hydraulic_end_s=stage["feed"][0], feed_complete_s=completed_feed_s,
        preparation_overlap_window_s=max(0., earliest_drop_s - event["eject"]["start_s"]),
        feed_drop_overlap_with_pre_up_s=max(0., event["pre_up"]["end_s"] - earliest_drop_s),
        feed_drop_overlap_with_gate_close_s=max(0., event["gate_close"]["end_s"] - earliest_drop_s),
        feed_drop_overlap_with_return_s=0.,
        sequence=[
            dict(command="prepare_dose", require=["дозатор отсечён от камеры", "прошлая доза выдана"],
                 parallel_with=["eject", "return", "pre_up", "gate_close"]),
            dict(command="pre_up", require=["торец пуансона x≥295 мм на выдаче"],
                 parallel_with=["eject", "return", "gate_close"]),
            dict(command="gate_close", require=["возврат", "торец пуансона x≤285 мм"]),
            dict(command="drop_dose", require=["торец пуансона x≤0 мм", "башмак z≥312,41 мм",
                                               "подъём подтверждён", "готова доза 0,83 кг"],
                 parallel_with=["pre_up", "gate_close"]),
            dict(command="pre_down", require=["дозатор закрыт", "подача окончена", "ГЦ в парковке",
                                               "башмак в парковке", "шибер закрыт"]),
        ],
    )


def shaft_at_30kW():
    cfg = load_yaml("calc/T-0.4d/params/params.pumponly_axial.yaml")["cycle_model"]
    pump = cfg["pump"]
    pump["pump_set"] = [pump["pump_set"][0]]
    catalog_section(pump["pump_set"][0], 180)
    pump.update(main_shaft_limit_kW=30, coupling_loss_kW=0.)
    drive = PumpSetDrive(pump, cfg["oil"], 0.)
    section = drive.sections[0]
    leak_L_min, full_kW = section.point(300)
    fraction = (30 - section.loss_kW) / full_kW
    flow_L_min = drive.capacity_L_min(300)
    return dict(flow_L_min=flow_L_min, power_kW=30., shaft_to_oil_efficiency=300 * flow_L_min / (600 * 30),
                volumetric_efficiency=flow_L_min / (section.geometric_L_min * fraction),
                displacement_fraction=fraction, leakage_L_min=leak_L_min, rpm=pump["motor_rpm"])


def study_variant(name, spec, final_params, gate):
    # One common mesh isolates the effects. Gate envelopes can differ by
    # a few ms because they report the slowest of several mesh sizes.
    steps = {}
    enabled = set()
    previous = None
    for stage in ("r1", *CORRECTIONS):
        if stage != "r1":
            enabled.add(stage)
        params = make_params(name, spec, corrections=enabled)
        if stage in ("D3",) or stage == "HP" and not spec.get("high_pressure_cm3_rev"):
            hydraulic = {key: previous[key] for key in ("cycle_s", "rms_kW", "peak_kW", "pilot_shaft_kJ")}
        else:
            hydraulic, _, _ = model_run(params)
        tree, _ = build_mass(params, spec, corrections=enabled)
        values = dict(**hydraulic, mass_kg=fsum(item["mass_kg"] for group in tree.values() for item in group.values()),
                      cost_EUR=cost_estimate(tree)["cost_EUR"])
        steps[stage] = dict(values=values, delta=metric_delta(values, previous) if previous else None)
        previous = values

    final_power, final_run, final_fill = model_run(final_params)
    sequence = dose_schedule(final_params, final_run)
    pilot = final_params["cycle_model"]["pilot"]
    no_timing_credit = dict(cycle_s=0., rms_kW=0., peak_kW=0., mass_kg=0., cost_EUR=0.)
    steps["baseline_overlap_already_enabled"] = dict(delta=no_timing_credit)
    cfg_50ms = deepcopy(final_params)
    cfg_50ms["cycle_model"]["process"]["valve_switch_s"] = .050
    power_50ms, run_50ms, _ = model_run(cfg_50ms)
    sequence_50ms = dose_schedule(cfg_50ms, run_50ms)
    upper_cfg = make_params(name, spec, standby_override_kW=8.)
    upper_power, _, _ = model_run(upper_cfg)
    cap_at_press_end_L = (final_params["cycle_model"]["oil"]["cap_dead_L"] +
                         (pi * BORE_MM**2 / 4) *
                         (APPROACH_MM + WINDOW_MM + ROOF_MM -
                          1e9 * DOSE_KG / (150 * 60 * final_params["chamber"]["in_die_density_kg_m3"])) / 1e6)
    p_bar = gate["max_pressure_bar"]
    bulk_Pa = final_params["cycle_model"]["oil"]["bulk_modulus_Pa"]
    compression_L = cap_at_press_end_L * p_bar * 1e5 / bulk_Pa
    soft_bulk_Pa = 1e9
    soft_compression_L = cap_at_press_end_L * p_bar * 1e5 / soft_bulk_Pa
    supply_L_min = gate["hydraulic_summary"]["supply_at_300_bar_L_min"]
    return dict(attribution=steps, sequence=sequence,
                sequence_comparison=dict(
                    switch_70ms=final_power,
                    switch_50ms=power_50ms,
                    switch_50ms_delta=metric_delta(power_50ms, final_power),
                    optimistic_drop_overlap_at_50ms_s=sequence_50ms["dose_overlap_credit_s"],
                    cycle_with_hypothetical_complete_feed_credit_s=power_50ms["cycle_s"] - .64,
                    switch_50ms_after_position_interlocks_s=power_50ms["cycle_s"] - sequence_50ms["dose_overlap_credit_s"],
                    switch_50ms_qualification="50 ms development estimate; G-CYCLE qualified input minimum 70 ms"),
                standby_8kW_sensitivity=dict(values=upper_power, delta=metric_delta(upper_power, final_power)),
                losses_and_volumes=dict(
                    cap_at_press_end_L=cap_at_press_end_L, bulk_modulus_Pa=bulk_Pa,
                    cap_oil_compression_L=compression_L, sensitivity_bulk_modulus_Pa=soft_bulk_Pa,
                    cap_oil_compression_at_sensitivity_L=soft_compression_L,
                    soft_oil_time_at_300bar_s=60 * (soft_compression_L-compression_L) / supply_L_min,
                    entry_compress_L=final_run["entry_fill"]["regen"]["compressed_oil_L"],
                    entry_compress_s=final_run["entry_fill"]["regen"]["time_s"],
                    prefill_cap_max_L_min=final_fill["cap_intake_max_L_min"],
                    return_peak_m_s=gate["phases"]["return"]["peak_speed_m_s"],
                    rapid_pair_return_flow_L_min=final_params["cycle_model"]["valves"]["rapid_back_metering_L_min"],
                    pilot_shaft_kJ=final_power["pilot_shaft_kJ"],
                    pilot_actuation_L=fsum(row["volume_L"] for row in pilot["consumers"]),
                    pilot_rail_leak_L_min=pilot["leak_L_min_at_100_bar"][0][1] *
                    pilot["high_bar"] / 100 * pilot["hot_leak_factor"]),
                )
