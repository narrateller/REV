"""Check eject with a floating main cap and replay the added pilot demand."""

from copy import deepcopy
from math import pi, sqrt
from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "ops/gates"))
from cycle_model.hydraulics import motions, periodic_run
from cycle_model.inputs import configure
from cycle_model.pilot import shaft_balance


def check_early_opening(params, gate, circuit, engineering):
    cfg = params["cycle_model"]
    model, main, settings, _ = configure(params, 300)
    process, oil = cfg["process"], cfg["oil"]
    command = {row["command"]: row["time_s"] for row in gate["switches"]}
    phase = gate["phases"]
    motion = motions(model, main, process["bulk_density_kg_m3"], settings["prefill"])["eject"]
    assert not model.eject_with_main_cylinder
    assert motion.mode == "extend" and not motion.oil_compliance and motion.cylinder.cap_m2 < main.cap_m2
    assert command["gate_open"] == gate["stages"]["unload"][1]
    assert command["eject"] == phase["gate_open"]["end_s"]
    rapid_flow_L_min = motion.cylinder.cap_m2 * phase["eject"]["peak_speed_m_s"] * 60_000
    zsf_fill_L_min = main.cap_m2 * phase["eject"]["peak_speed_m_s"] * 60_000

    # Use the inherited decompression model with the MD and return line loss
    # in series. Press header pressure is an upper bound on chamber pressure.
    cap_m3 = model.cap_dead_m3 + main.cap_m2 * model.press_end_m
    compliance_m3_Pa = cap_m3 / oil["bulk_modulus_Pa"] * engineering["decompression_compliance_multiplier"]
    elements = circuit["elements"]
    restrictor_m2 = pi / 4 * (elements["OR8"]["DN_mm"] / 1000)**2
    orifice_conductance = (engineering["decompression_orifice_cd"] * restrictor_m2
                          * sqrt(2 / oil["density_kg_m3"]))
    md_conductance = elements["MD"]["catalog_flow_at_5bar_L_min"] / 60_000 / sqrt(5e5)
    return_line = circuit["lines"]["TRF"]
    return_conductance = (return_line["Q_L_min"] / 60_000 / sqrt(1e5 * return_line["p_design_bar"]))
    conductance = (orifice_conductance**-2 + md_conductance**-2 + return_conductance**-2)**-.5
    backpressure_bar = engineering["decompression_discharge_backpressure_bar"]
    tank = cfg["tank"]
    static_TF_head_bar = oil["density_kg_m3"] * 9.81 * cfg["valves"]["fill_pipe"]["static_head_m"] / 1e5
    min_port_A_bar = tank["gauge_bar"] - tank["band_bar"] + static_TF_head_bar
    target_cap_bar = min_port_A_bar - engineering["decompression_proof_margin_bar"]
    start_bar = max(phase["press"]["peak_supply_bar"], gate["nominal_press_supply_bar"])
    start_sqrt_Pa = sqrt((start_bar - backpressure_bar) * 1e5)
    available_s = process["unload_s"] - process["valve_switch_s"]
    time_to_proof_s = (2 * compliance_m3_Pa / conductance
                       * (start_sqrt_Pa - sqrt((target_cap_bar - backpressure_bar) * 1e5)))
    residual_bar = backpressure_bar + max(0., start_sqrt_Pa - available_s * conductance /
                                         (2 * compliance_m3_Pa))**2 / 1e5
    return {
        "eject_cylinder": "CYR1+CYR2", "eject_rapid_cap_area_mm2": motion.cylinder.cap_m2 * 1e6,
        "eject_rapid_peak_flow_L_min": rapid_flow_L_min, "eject_ZSF_fill_peak_L_min": zsf_fill_L_min,
        "eject_rapid_supply_peak_bar": phase["eject"]["peak_supply_bar"],
        "eject_main_cap_charge_required": motion.oil_compliance,
        "gate_open_main_cap_displacement_mm": 0.,
        "gate_open_start_s": phase["gate_open"]["start_s"], "eject_start_s": phase["eject"]["start_s"],
        "eject_end_s": phase["eject"]["end_s"],
        "decompression_compliance_mL_bar": compliance_m3_Pa * 1e11,
        "time_to_proof_s": time_to_proof_s, "available_unload_flow_s": available_s,
        "p_cap_at_unload_end_bar": residual_bar,
        "tf_port_A_static_min_bar": min_port_A_bar, "eject_entry_cap_target_bar": target_cap_bar,
        "entry_proof_nominal_passed": residual_bar <= target_cap_bar,
        "where": "OR8, MD, TRF по T-2.9b. Модель держит пуансон неподвижным в gate_open. "
                 "На eject объём A ГЦ растёт, MP/MR/MD закрыты, штоковая полость сливает через MBT.",
    }


def pilot_power_replay(params, details, volume_cm3, extra_leak_L_min_at_100_bar):
    cfg = params["cycle_model"]
    pilot = deepcopy(cfg["pilot"])
    pilot["leak_L_min_at_100_bar"].append(["XZV", extra_leak_L_min_at_100_bar])
    for rails in pilot["rail_connections"].values():
        rails.append("XZV")
    model, cylinder, settings, _ = configure(params, 300)
    pump, process, valves = cfg["pump"], cfg["process"], cfg["valves"]
    torque_tolerance = (1 + pump["torque_tolerance"]) * pump["speed_ceiling_rpm"] / pump["rated_motor_rpm"]
    shift_L = cfg["rapid_pair"]["regen_pilot_shift_L"] + valves["mf_extra_pilot_shift_L"] + volume_cm3 / 1000
    rows = []
    for grid in details["integration"]["grids"]:
        dt_s = grid["step_s"]
        run = periodic_run(model, cylinder, process["bulk_density_kg_m3"], process["feed_s"], settings, dt_s)
        power = shaft_balance(run, pilot, settings["switch_s"], process["handover_interlock_s"],
                              pump["combined_shaft_limit_kW"], torque_tolerance, shift_L)
        rows.append({"dt_s": dt_s, **power})
    return {
        "rms_kW": max(row["rms_kW"] for row in rows),
        "min_X150_bar": min(row["minimum_pilot_bar"] for row in rows),
        "max_cycle_s": max(row["cycle_s"] for row in rows),
        "additional_shift_L": volume_cm3 / 1000, "extra_leak_L_min_at_100_bar": extra_leak_L_min_at_100_bar,
        "meshes": rows,
    }
