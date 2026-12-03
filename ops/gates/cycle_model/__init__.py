"""Self-contained G-CYCLE physical replay and numerical envelope."""

from math import fsum

from .hydraulics import PumpSupplyError, motions, periodic_run
from .inputs import configure
from .pilot import extra_shift_volume_L, shaft_balance
from .pilot_replay import check_pilot


# Common X-1 meshes. Compare adjacent halvings and retain the upper envelope
# across the evaluated meshes. The cap bounds the work on ill-conditioned input.
STEPS_S = (0.000625, 0.0003125, 0.00015625, 0.000078125)
CONVERGENCE_S = 0.005
PUMP_SET_STEPS_S = STEPS_S + tuple(STEPS_S[-1] / 2**n for n in range(1, 5))


def sequence_checks(run):
    event = run["motion_events"]
    stage = run["stage_events"]
    cmd = {row["command"]: row["time_s"] for row in run["switches"]}
    pairs = [
        (cmd["gate_open"], stage["unload"][1]),
        (cmd["eject"], event["gate_open"]["end_s"]),
        (cmd["return"], event["eject"]["end_s"]),
        (cmd["gate_close"], event["return"]["gate_clear_s"]),
        (cmd["pre_up"], event["eject"]["unlock_clear_s"]),
    ]
    tail_ready_s = max(event[name]["end_s"] for name in ("return", "gate_close", "pre_up"))
    if "feed_overlap" in run:
        dosing = run["feed_overlap"]
        pairs.extend(((stage["feed"][0], dosing["inlet_clear_s"]),
                      (dosing["precompaction_ready_s"], stage["feed"][1]),
                      (dosing["precompaction_ready_s"], tail_ready_s),
                      (run["cycle_s"], dosing["precompaction_ready_s"])))
    else:
        pairs.append((stage["feed"][0], tail_ready_s))
    return all(command + 1e-9 >= condition for command, condition in pairs)


def axis_travel(run, sequence):
    axes = {motion.actuator for motion in sequence.values()}
    # Every motion is monotone. Its last integrated displacement closes its
    # contribution to the axis position, with stationary pressure entry omitted.
    traces = run["motion_steps"]
    travel_mm = {}
    residual_mm = {}
    for axis in sorted(axes):
        forward_mm, backward_mm = [], []
        for name, motion in sequence.items():
            if motion.actuator == axis and name in traces:
                outputs = backward_mm if motion.mode == "retract" else forward_mm
                outputs.append(traces[name][-1][-1])
        travel_mm[axis] = max(fsum(forward_mm), fsum(backward_mm))
        residual_mm[axis] = fsum(forward_mm) - fsum(backward_mm)
    return travel_mm, residual_mm


def hydraulic_summary(run, power, drive, cycle_s, handover_s):
    energy = run["energy"]
    release = run["decompression"]
    decompression_kJ = 0.
    if release:
        back_bar = release["discharge_backpressure_bar"]
        start_bar = max(0., release["p_start_bar"] - back_bar)
        end_bar = min(start_bar, max(0., min(release["eject_entry_bar"], release["release_guard_bar"]) - back_bar))
        decompression_kJ = .5e-4 * release["compliance_mL_bar"] * (start_bar**2 - end_bar**2)
    losses_kJ = dict(
        pump_and_coupling=run["shaft_energy_kJ"] - energy["header_kJ"] - energy["bypass_kJ"],
        bypass=energy["bypass_kJ"], metering_and_backpressure=energy["valves_kJ"],
        sharing=energy["sharing_kJ"], cylinder_friction=energy["cylinder_friction_kJ"],
        accumulator=(energy["charge_kJ"] - energy["boost_kJ"]
                     + energy["mp_charge_kJ"] - energy["mp_delivery_kJ"]
                     + energy["hp_charge_kJ"] - energy["hp_boost_kJ"]),
        decompression=decompression_kJ, prefill_and_float=energy["prefill_float_kJ"],
        ramp_damping=run["damping_heat_kJ"],
        pilot_charging_handover_and_shaft_tolerance=power["shaft_energy_kJ"] - run["shaft_energy_kJ"],
    )
    threshold_bar = 180.
    press = run["motion_steps"]["press"]
    high_pressure = [row for row in press if row[3] >= threshold_bar]
    supply_L_min = drive.capacity_L_min(300.)
    stages_s = {name: end - start for name, (start, end) in run["stage_events"].items()}
    stages_s["recharge_after_feed"] = run["extra_recharge_s"]
    stages_s["handover_interlock"] = handover_s
    return dict(
        oil_heat_kW=fsum(losses_kJ.values()) / cycle_s, heat_terms_kJ=losses_kJ, stage_durations_s=stages_s,
        press_oil_L=fsum(row[2] for row in press), high_pressure_threshold_bar=threshold_bar,
        press_high_pressure_oil_L=fsum(row[2] for row in high_pressure),
        pump_oil_during_high_pressure_press_L=fsum(
            dt_s * flow_L_min / 60 for _, dt_s, phase, header_bar, _, _, _, _, flow_L_min, _ in run["power_steps"]
            if phase.removesuffix("/interlock") == "press" and header_bar >= threshold_bar),
        supply_at_300_bar_L_min=supply_L_min, supply_at_300_bar_over_6_s_L=supply_L_min * 6 / 60,
        press_high_pressure_time_s=fsum(row[1] for row in high_pressure),
        peak_base_shaft_kW=run["peak_shaft_kW"],
    )


def evaluate(params, max_working_bar, *, include_hydraulic_summary=False):
    cfg = params["cycle_model"]
    model, cylinder, settings, fill = configure(params, max_working_bar)
    process, pump, pilot = (cfg[name] for name in ("process", "pump", "pilot"))
    sequence = motions(model, cylinder, process["bulk_density_kg_m3"], settings["prefill"])
    lp, mp, hp = (cfg.get(name) for name in ("lp", "mp", "hp"))
    pump_set = pump.get("type") == "pump_set"
    # T-1.6 handover adds the interlock-only portion of the nominal valve
    # budget. With a slower valve the same interlock overhead still applies.
    handover_s = process["handover_interlock_s"]
    tolerance = (1 + pump["torque_tolerance"]) * pump["speed_ceiling_rpm"] / pump["rated_motor_rpm"]
    extra_shift_L = extra_shift_volume_L(cfg)
    runs, power, grid_reports = [], [], []
    unload_rejected = False
    delta_s = None
    for step_s in PUMP_SET_STEPS_S if pump_set else STEPS_S:
        try:
            run = periodic_run(model, cylinder, process["bulk_density_kg_m3"],
                               process["feed_s"], settings, step_s)
        except PumpSupplyError as exc:
            phase, pressure_bar = exc.args
            return dict(feasible=False, reason="pump_insufficient_pressure_or_shaft_power",
                        phase=phase, required_pump_pressure_bar=pressure_bar,
                        pump_pressure_available=False, required_peak_working_bar=None)
        except RuntimeError as exc:
            return dict(feasible=False, reason=str(exc), required_peak_working_bar=None)
        if not run["feasible"] and "decompression" not in run:
            return run
        runs.append(run)
        unload_rejected |= not run["feasible"]
        if unload_rejected:
            # The press trace remains available on rejected inputs. Compare
            # both meshes even when advancing to gate_open was disallowed.
            if len(runs) > 1:
                previous_s, current_s = (row["decompression"]["physical_min_unload_s"] for row in runs[-2:])
                if abs(current_s - previous_s) <= CONVERGENCE_S:
                    break
            continue
        power.append(shaft_balance(run, pilot, settings["switch_s"], handover_s,
                                   pump["combined_shaft_limit_kW"], tolerance, extra_shift_L))
        grid_reports.append({"step_s": step_s, **power[-1]})
        if pump_set and len(runs) > 2:
            del runs[0], power[0]
        if len(runs) > 1:
            prior_delta_s = delta_s
            delta_s = abs(runs[-1]["cycle_s"] - runs[-2]["cycle_s"])
            # Confirm a pump set that needed refinement on another
            # independent halving before selecting the final pair.
            if delta_s <= CONVERGENCE_S and (
                not pump_set or prior_delta_s is None or prior_delta_s <= CONVERGENCE_S
            ):
                break
    if unload_rejected:
        return max((run for run in runs if not run["feasible"]),
                   key=lambda row: row["decompression"]["physical_min_unload_s"])

    slowest, slowest_power = max(zip(runs, power), key=lambda pair: pair[1]["cycle_s"])
    # Qualify against the largest physical minimum across the evaluated grids.
    release = slowest["decompression"]
    if release is not None:
        release = max((run["decompression"] for run in runs), key=lambda row: row["physical_min_unload_s"])
    cycle_s = max(row["cycle_s"] for row in power)
    # Envelope average and RMS independently. Express the corresponding
    # first and second energy integrals over the reported conservative cycle.
    avg_kW = max(row["average_kW"] for row in power)
    rms_kW = max(row["rms_kW"] for row in power)
    peak_kW = max(row["peak_kW"] for row in power)
    pilot_bar = min(row["minimum_pilot_bar"] for row in power)
    phases = {name: event | {"travel_mm": slowest["motion_steps"][name][-1][-1]}
              for name, event in slowest["motion_events"].items()}
    travel_mm, residual_mm = axis_travel(slowest, sequence)
    result = dict(
        feasible=True, cycle_s=cycle_s, average_power_kW=avg_kW, rms_power_kW=rms_kW,
        total_motor_energy_kJ=avg_kW * cycle_s, squared_power_time_kW2_s=rms_kW**2 * cycle_s,
        peak_drive_power_kW=peak_kW, max_pressure_bar=max(
            max(run["peak_working_bar"] for run in runs), pilot["max_load_bar"],
            *(rail["high_bar"] + settings["charge_drop_bar"] for rail in (lp, mp, hp) if rail)),
        peak_hydraulic_power_kW=max(row[3] * row[8] / 600 for run in runs for row in run["power_steps"]),
        minimum_pilot_bar=pilot_bar, minimum_pilot_setpoint_bar=pilot["low_bar"],
        nominal_press_supply_bar=slowest["nominal_setpoint_bar"],
        press_force_N=model.axial_force_N(model.press_end_m, process["bulk_density_kg_m3"]),
        press_configuration_valid=sequence["press"].mode == "extend",
        fill=fill, interlocks_met=all(sequence_checks(run) for run in runs),
        accumulator_pressure_covered=all(
            abs(run["net_lp_oil_balance_L"]) <= 1e-5
            and abs(run["mp_boost_L"] - run["mp_recharged_L"]) <= 1e-5
            and abs(run["hp_boost_L"] - run["hp_recharged_L"]) <= 1e-5
            and (lp is None or run["min_lp_gas_bar"] >= lp["low_bar"] - 1e-8) for run in runs),
        lp_assist_L=slowest["boost_L"], mp_assist_L=slowest["mp_boost_L"],
        switch_count=slowest["switch_count"], total_pump_oil_L=slowest["pump_oil_L"],
        phases=phases, stages=slowest["stage_events"], switches=slowest["switches"], handover_interlock_s=handover_s,
        pilot_x150_replay=check_pilot(runs[:2], pilot, settings["switch_s"], handover_s,
                                    pump["combined_shaft_limit_kW"], extra_shift_L),
        decompression=release,
        actuator_travel_mm=travel_mm, actuator_residual_mm=residual_mm,
        integration=dict(adjacent_delta_s=delta_s, limit_s=CONVERGENCE_S, converged=delta_s <= CONVERGENCE_S,
                         grids=grid_reports),
    )
    if "feed_overlap" in slowest:
        result["feed_overlap"] = slowest["feed_overlap"]
    if "tail_oil_priority" in slowest:
        result["tail_oil_priority"] = slowest["tail_oil_priority"]
    if pump_set or include_hydraulic_summary:
        result["hydraulic_summary"] = hydraulic_summary(slowest, slowest_power, settings["pump"],
                                                        cycle_s, handover_s)
    if pump_set:
        result["hydraulic_summary"]["pump_guard_block_s"] = slowest["guard_block_s"]
        sections = {}
        for section in pump["pump_set"]:
            name = section["name"]
            pressure_bar, flow_L_min, torque_Nm, power_kW = map(max, zip(
                *(run["pump_section_peaks"][name] for run in runs)))
            sections[name] = dict(
                peak_pressure_bar=pressure_bar, peak_delivery_L_min=flow_L_min,
                peak_torque_Nm=torque_Nm, peak_shaft_kW=power_kW,
                mean_pressure_bar=max(run["pump_section_pressure_bar_s"][name] / run["cycle_s"] for run in runs),
                continuous_limit_bar=section.get("continuous_pressure_bar", section["max_pressure_bar"]),
            )
        result.update(
            pump_pressure_available=True, pump_sections=sections,
            pump_continuous_pressure_covered=all(
                row["mean_pressure_bar"] <= row["continuous_limit_bar"] for row in sections.values()),
        )
    return result

