"""Screen damped ZSF opening and an independent external closing orifice."""

from dataclasses import dataclass
from math import pi, sqrt

from cavitation import port_a_envelope
from transient import BAR_PA, line_response


def aperture_m2(diameter_mm):
    return pi / 4 * (diameter_mm / 1000)**2


def opening_screen(model, gate, catalogue):
    """An ideal-nozzle screen with zero chamber pressure and zero actuator delay."""
    density = model["oil"]["density_kg_m3"]
    volume_m3 = catalogue["pilot_volume_cm3"] * 1e-6
    orifice_m2 = aperture_m2(catalogue["pilot_nozzle_mm"])
    motion_window_s = gate["phases"]["return"]["start_s"] - gate["phases"]["eject"]["end_s"]
    branch_slack_s = (gate["stages"]["eject+return+gate_close+pre_up"][1]
                      - gate["phases"]["return"]["end_s"])
    minimum_return_s = (gate["phases"]["return"]["travel_mm"] / 1000
                        / gate["phases"]["return"]["peak_speed_m_s"]
                        + gate["phases"]["return"]["peak_speed_m_s"]
                        / model["mechanics"]["crosshead_accel_m_s2"])
    optimistic_return_s = min(gate["phases"]["return"]["end_s"]
                              - gate["phases"]["return"]["start_s"], minimum_return_s)
    cycle_limit_s = 5.95

    def check_supply(supply_bar):
        max_flow_m3_s = orifice_m2 * sqrt(2 * supply_bar * BAR_PA / density)
        open_s = volume_m3 / max_flow_m3_s
        completion_s = gate["phases"]["eject"]["end_s"] + open_s + optimistic_return_s
        added_s = max(0., completion_s - gate["stages"]["eject+return+gate_close+pre_up"][1])
        return {
            "upstream_supply_bar": supply_bar,
            "ideal_flow_L_min": max_flow_m3_s * 60_000,
            "t_open_s_lower": open_s,
            "added_cycle_s_lower": added_s,
            "adjusted_cycle_s_lower": gate["cycle_s"] + added_s,
        }

    main = check_supply(catalogue["port_X_max_bar"])
    return main | {
        "pilot_valve_response_s": model["pilot"]["valve_response_s"],
        "phase_switch_budget_s": model["process"]["valve_switch_s"],
        "return_command_to_motion_s": motion_window_s,
        "return_group_slack_s": branch_slack_s,
        "max_open_s_for_cycle_limit": (motion_window_s + branch_slack_s
                                       + cycle_limit_s - gate["cycle_s"]),
        "needed_L_min_for_valve_response": volume_m3 * 60_000 / model["pilot"]["valve_response_s"],
        "needed_L_min_for_phase_switch": volume_m3 * 60_000 / model["process"]["valve_switch_s"],
        "upstream_relief_sensitivity": check_supply(model["pilot"]["max_load_bar"]),
    }


@dataclass(frozen=True)
class ClosingStroke:
    """Normalized remaining pilot displacement for a turbulent orifice.

    Pilot force is linear in remaining lift, with a constant hydraulic
    force for each load case. Flow fraction follows a diagnostic annular
    curtain at fixed driving head. The catalogue gives no lift-flow curve.
    """

    base_Pa: float
    spring_span_Pa: float
    coefficient_Pa_inv_half_s_inv: float

    @property
    def duration_s(self):
        return 2 / (self.coefficient_Pa_inv_half_s_inv
                    * (sqrt(self.base_Pa + self.spring_span_Pa) + sqrt(self.base_Pa)))

    def __call__(self, time_s):
        if time_s <= 0:
            return 1.0
        if time_s >= self.duration_s:
            return 0.0
        root_Pa_half = (sqrt(self.base_Pa + self.spring_span_Pa)
                        - .5 * self.spring_span_Pa * self.coefficient_Pa_inv_half_s_inv * time_s)
        return (root_Pa_half**2 - self.base_Pa) / self.spring_span_Pa

    def rescale(self, duration_s):
        return ClosingStroke(self.base_Pa, self.spring_span_Pa,
                             self.coefficient_Pa_inv_half_s_inv * self.duration_s / duration_s)


def closure_screen(model, gate, catalogue, engineering):
    density = model["oil"]["density_kg_m3"]
    ambient_bar = model["tank"]["ambient_bar"]
    piston_m2 = catalogue["pilot_spool_area_cm2"] * 1e-4
    seat_m2 = catalogue["main_poppet_area_cm2"] * 1e-4
    volume_m3 = catalogue["pilot_volume_cm3"] * 1e-6
    fs_min_N, fs_max_N = catalogue["pilot_spring_N"]
    fp_min_N, fp_max_N = catalogue["poppet_spring_N"]
    pilot_d_mm = engineering["trial_closing_orifice_mm"]
    test_flow_L_min = engineering["return_flow_L_min"]

    def stroke(load_bar, tank_bar, cd, contact):
        force_min_N = fs_min_N + contact * fp_min_N + load_bar * BAR_PA * seat_m2
        force_range_N = fs_max_N - fs_min_N + contact * (fp_max_N - fp_min_N)
        return ClosingStroke(
            force_min_N / piston_m2 - tank_bar * BAR_PA, force_range_N / piston_m2,
            cd * aperture_m2(pilot_d_mm) / volume_m3 * sqrt(2 / density),
        )

    fastest = stroke(engineering["B_instantaneous_reference_bar"], 0., 1., True)
    hot = stroke(engineering["return_hot_drop_bar"], 0., 1., True)
    cold = stroke(engineering["return_cold_drop_bar"], 0., 1., True)
    slowest = stroke(0., engineering["normal_discharge_backpressure_bar"],
                     engineering["trial_cd_min"], False)
    length_m = engineering["physical_PF_length_m"]

    def screen(profile, cells=64):
        return port_a_envelope(model, length_m, test_flow_L_min, profile.duration_s, profile, cells)

    def threshold(key, allowed):
        low_s, high_s = .0001, .086
        assert not allowed(screen(fastest.rescale(low_s), 32)[key])
        assert allowed(screen(fastest.rescale(high_s), 32)[key])
        for _ in range(14):
            trial_s = (low_s + high_s) / 2
            if allowed(screen(fastest.rescale(trial_s), 32)[key]):
                high_s = trial_s
            else:
                low_s = trial_s
        return high_s

    min_for_low_s = threshold("min_abs_portA_bar", lambda p: p >= model["tank"]["minimum_abs_bar"])
    min_for_peak_s = threshold("surge_portA_bar", lambda p: p <= catalogue["port_A_max_bar"])
    required_s = max(min_for_low_s, min_for_peak_s, engineering["r2_min_cutoff_s"])
    mesh_coarse = screen(fastest, 32)
    mesh_fine = screen(fastest)
    cases = {"fastest_assumed_load": fastest, "hot_full_flow": hot,
             "cold_full_flow": cold, "zero_flow_slow": slowest}
    return_end_s = gate["phases"]["return"]["end_s"]
    return_speed_m_s = gate["phases"]["return"]["peak_speed_m_s"]
    return_decel_s = return_speed_m_s / model["mechanics"]["crosshead_accel_m_s2"]
    braking = port_a_envelope(model, length_m, test_flow_L_min, return_decel_s,
                              lambda t: max(0., 1 - t / return_decel_s), 64)
    base_B_bar = max(gate["fill"]["cap_exhaust_bar"], engineering["r2_cold_cap_exhaust_bar"])
    fixed_chamber = line_response(
        engineering["B_path_estimate_m"], engineering["B_throat_mm"] / 1000,
        sqrt(model["oil"]["bulk_modulus_Pa"] / density), density, test_flow_L_min / 60_000,
        fastest, fastest.duration_s, (base_B_bar + ambient_bar) * BAR_PA, 64,
    )
    flow_cases = {name: screen(profile) for name, profile in cases.items() if profile is not slowest}
    return {
        "pilot_throttle_d_mm": pilot_d_mm,
        "t_close_s_min": fastest.duration_s,
        "t_close_s_max": slowest.duration_s,
        "t_min_required_s": required_s,
        "t_min_cavitation_for_profile_s": min_for_low_s,
        "t_min_surge_for_profile_s": min_for_peak_s,
        "t_close_s_required_with_margin": 2 * required_s,
        "piston_linear_decel_s": return_decel_s,
        "normal_braking_before_pilot_release": braking,
        "time_from_return_end_to_next_prefill_command_s": (gate["cycle_s"] - return_end_s
                                                          + gate["stages"]["prefill"][0]),
        "time_from_return_end_to_next_press_command_s": (gate["cycle_s"] - return_end_s
                                                         + gate["stages"]["press"][0]),
        "surge_portA_bar": max(case["surge_portA_bar"] for case in flow_cases.values()),
        "min_abs_portA_bar": min(case["min_abs_portA_bar"] for case in flow_cases.values()),
        "surge_sideB_bar_fixed_chamber_screen": fixed_chamber["port_max_abs_bar"] - ambient_bar,
        "surge_sideB_bar_instantaneous_reference": engineering["B_instantaneous_reference_bar"],
        "mesh_delta_bar": max(abs(mesh_fine[key] - mesh_coarse[key]) for key in mesh_fine),
        "cases": {
            name: {"t_close_s": profile.duration_s, "initial_drive_bar":
                   (profile.base_Pa + profile.spring_span_Pa) / BAR_PA,
                   "final_drive_bar": profile.base_Pa / BAR_PA,
                   "profile": [[fraction * profile.duration_s, profile(fraction * profile.duration_s)]
                               for fraction in (0., .25, .5, .75, 1.)]}
            | flow_cases.get(name, {}) for name, profile in cases.items()
        },
    }
