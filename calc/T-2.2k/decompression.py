"""Replay the released unload proof and bound the best possible MA block."""

from math import pi, sqrt

from cycle_checks import check_early_opening


def screen_unload(params, gate, circuit, basis, pressure_guard_bar, press_force_N):
    replay = check_early_opening(params, gate, circuit, basis)
    cylinder = params["main_cylinder"]
    oil = params["cycle_model"]["oil"]
    start_bar = max(gate["phases"]["press"]["peak_supply_bar"], gate["nominal_press_supply_bar"])
    minimum_force_pressure_bar = press_force_N / (pi / 4 * (cylinder["bore_mm"] / 1000)**2) / 1e5
    available_s = replay["available_unload_flow_s"]
    compliance_m3_Pa = replay["decompression_compliance_mL_bar"] / 1e11
    d_mm = circuit["elements"]["OR8"]["DN_mm"]
    cd = basis["decompression_orifice_cd"]
    conductance = cd * pi / 4 * (d_mm / 1000)**2 * sqrt(2 / oil["density_kg_m3"])
    reference_backpressure_bar = basis["decompression_discharge_backpressure_bar"]

    def ideal_orifice(initial_bar, backpressure_bar):
        # Retain OR8 and remove the hydraulic resistance of all other elements.
        pressure_root_Pa_sqrt = sqrt((initial_bar - backpressure_bar) * 1e5)
        pressure_step_Pa_sqrt = (pressure_root_Pa_sqrt
                                 - sqrt((pressure_guard_bar - backpressure_bar) * 1e5))
        remaining_root_Pa_sqrt = max(0.0, pressure_root_Pa_sqrt
                                     - available_s * conductance / (2 * compliance_m3_Pa))
        time_s = 2 * compliance_m3_Pa / conductance * pressure_step_Pa_sqrt
        max_compliance_m3_Pa = conductance * available_s / (2 * pressure_step_Pa_sqrt)
        extra_oil_budget_L = ((max_compliance_m3_Pa - compliance_m3_Pa)
                              * oil["bulk_modulus_Pa"]
                              / basis["decompression_compliance_multiplier"] * 1000)
        return {
            "start_bar": initial_bar,
            "backpressure_bar": backpressure_bar,
            "pressure_at_unload_end_bar": backpressure_bar + remaining_root_Pa_sqrt**2 / 1e5,
            "flow_time_to_guard_s": time_s,
            "guard_pass": time_s <= available_s,
            "wait_past_unload_s": max(0.0, time_s - available_s),
            "cap_dead_upper_bound_L": oil["cap_dead_L"] + extra_oil_budget_L,
            "Q_OR8_at_start_L_min": conductance * pressure_root_Pa_sqrt * 60_000,
        }

    ideal = ideal_orifice(start_bar, reference_backpressure_bar)
    optimistic = ideal_orifice(minimum_force_pressure_bar, 0.0)
    md_nominal_flow_L_min = circuit["elements"]["MD"]["catalog_flow_at_5bar_L_min"]
    trf = circuit["lines"]["TRF"]
    # The three pressure drops add in the released quadratic-loss model.
    inverse_conductance_sq = (conductance**-2
                              + (60_000 / md_nominal_flow_L_min)**2 * 5e5
                              + (60_000 / trf["Q_L_min"])**2 * 1e5 * trf["p_design_bar"])
    time_to_guard_s = ideal["flow_time_to_guard_s"] * conductance * sqrt(inverse_conductance_sq)
    return {
        "OR8_d_mm": d_mm,
        "OR8_Cd": cd,
        "pressure_guard_bar": pressure_guard_bar,
        "available_unload_flow_s": available_s,
        "T29c_replay": {
            "compliance_mL_bar": replay["decompression_compliance_mL_bar"],
            "pressure_at_unload_end_bar": replay["p_cap_at_unload_end_bar"],
            "flow_time_to_guard_s": time_to_guard_s,
            "guard_pass": replay["p_cap_at_unload_end_bar"] <= pressure_guard_bar,
            "proof_target_bar": replay["eject_entry_cap_target_bar"],
            "flow_time_to_eject_proof_s": replay["time_to_proof_s"],
            "eject_proof_pass": replay["entry_proof_nominal_passed"],
        },
        "OR8_only_released_start": ideal,
        "OR8_only_minimum_force_zero_backpressure": optimistic,
    }
