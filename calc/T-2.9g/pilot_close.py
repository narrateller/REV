"""Screen damped ZSF opening and an independent external closing orifice."""

from dataclasses import dataclass
from bisect import bisect_right
from math import ceil, pi, sqrt

from cavitation import port_a_envelope
from transient import BAR_PA, line_response


def aperture_m2(diameter_mm):
    return pi / 4 * (diameter_mm / 1000)**2


def opening_screen(model, gate, catalogue, engineering):
    """Bound command-to-open time with D00, both springs and max residual pB."""
    density_kg_m3 = model["oil"]["density_kg_m3"]
    pilot_area_m2 = catalogue["pilot_spool_area_cm2"] * 1e-4
    spring_force_N = sum(catalogue[key][1] for key in ("pilot_spring_N", "poppet_spring_N"))
    chamber_ceiling_bar = (engineering["cap_release_bar"] * catalogue["unchecking_ratio_pX_to_pB"]
                           + spring_force_N / pilot_area_m2 / BAR_PA)
    supply_floor_bar = model["pilot"]["low_bar"]
    drop_bar = supply_floor_bar - chamber_ceiling_bar - engineering["opening_other_losses_bar"]
    cd = engineering["trial_cd_min"]
    response_s = model["pilot"]["valve_response_s"]
    volume_m3 = (catalogue["pilot_volume_cm3"] + engineering["opening_extra_volume_cm3"]) * 1e-6
    orifice_m2 = aperture_m2(catalogue["pilot_nozzle_mm"])
    flow_m3_s = cd * orifice_m2 * sqrt(2 * drop_bar * BAR_PA / density_kg_m3)
    unload_end_s = gate["stages"]["unload"][1]
    return_start_s = gate["phases"]["return"]["start_s"]
    window_s = return_start_s - unload_end_s
    upper_s = response_s + volume_m3 / flow_m3_s
    ideal_s = catalogue["pilot_volume_cm3"] * 1e-6 / (
        orifice_m2 * sqrt(2 * catalogue["port_X_max_bar"] * BAR_PA / density_kg_m3))
    return {
        "unload_end_s": unload_end_s,
        "return_motion_start_s": return_start_s,
        "opening_window_s": window_s,
        "opening_budget_s": window_s / 2,
        "pilot_valve_and_feedback_response_s": response_s,
        "pilot_supply_floor_bar": supply_floor_bar,
        "pilot_chamber_ceiling_bar": chamber_ceiling_bar,
        "d00_min_drop_bar": drop_bar,
        "d00_min_flow_L_min": flow_m3_s * 60_000,
        "d00_min_cd_for_window": cd * (upper_s - response_s) / (window_s / 2 - response_s),
        "pilot_fill_volume_cm3": volume_m3 * 1e6,
        "t_open_s_lower": ideal_s,
        "t_open_s_upper": upper_s,
        "latest_full_open_s": unload_end_s + upper_s,
        "half_window_margin_s": window_s / 2 - upper_s,
        "added_cycle_s": max(0., upper_s - window_s),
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


def closing_stroke(model, catalogue, diameter_mm, load_bar, tank_bar, cd, contact):
    pilot_area_m2 = catalogue["pilot_spool_area_cm2"] * 1e-4
    poppet_area_m2 = catalogue["main_poppet_area_cm2"] * 1e-4
    volume_m3 = catalogue["pilot_volume_cm3"] * 1e-6
    spool_min_N, spool_max_N = catalogue["pilot_spring_N"]
    poppet_min_N, poppet_max_N = catalogue["poppet_spring_N"]
    force_min_N = spool_min_N + contact * poppet_min_N + load_bar * BAR_PA * poppet_area_m2
    span_N = spool_max_N - spool_min_N + contact * (poppet_max_N - poppet_min_N)
    return ClosingStroke(
        force_min_N / pilot_area_m2 - tank_bar * BAR_PA, span_N / pilot_area_m2,
        cd * aperture_m2(diameter_mm) / volume_m3 * sqrt(2 / model["oil"]["density_kg_m3"]),
    )


def fastest_closing_s(model, catalogue, engineering, diameter_mm):
    return closing_stroke(model, catalogue, diameter_mm, engineering["B_instantaneous_reference_bar"],
                          0., 1., True).duration_s


def chamber_stop(model, catalogue, engineering, drop_bar, port_A_bar, dt_s):
    """Couple oil compression, decelerating piston and a closing curtain at B."""
    flow_m3_s = engineering["return_flow_L_min"] / 60_000
    area_m2 = aperture_m2(280)
    speed_m_s = flow_m3_s / area_m2
    return_delay_s = engineering["return_stop_response_s"]
    accel_m_s2 = model["mechanics"]["crosshead_accel_m_s2"]
    brake_s = speed_m_s / accel_m_s2
    # Use the smallest chamber in which this complete stopping stroke fits.
    remaining_m = speed_m_s * (return_delay_s + brake_s / 2)
    dead_m3 = model["oil"]["cap_dead_L"] / 1000
    bulk_Pa = model["oil"]["bulk_modulus_Pa"]
    drive = closing_stroke(model, catalogue, engineering["trial_closing_orifice_mm"], 0., 0., 1., True)
    area_ratio = catalogue["main_poppet_area_cm2"] / catalogue["pilot_spool_area_cm2"]
    open_conductance = flow_m3_s / sqrt(drop_bar * BAR_PA)
    head_Pa = peak_head_Pa = drop_bar * BAR_PA
    lift = 1.
    times_s, volume_fractions = [0.], [1.]
    peak_X_Pa = 0.
    for index in range(ceil(1.2 / dt_s)):
        middle_s = (index + .5) * dt_s
        fraction = max(0., 1 - max(0., middle_s - return_delay_s) / brake_s)
        piston_flow_m3_s = flow_m3_s * fraction
        remaining_m = max(0., remaining_m - speed_m_s * fraction * dt_s)
        compliance_m3_Pa = (dead_m3 + area_m2 * remaining_m) / bulk_Pa
        X_Pa = drive.base_Pa + drive.spring_span_Pa * lift + area_ratio * head_Pa
        if lift > 0:
            peak_X_Pa = max(peak_X_Pa, X_Pa)
        lift = max(0., lift - dt_s * drive.coefficient_Pa_inv_half_s_inv * sqrt(X_Pa))
        conductance = open_conductance * lift
        # Backward Euler: solve p + a sqrt(p) = p_old + dt * Q_piston / C.
        a = conductance * dt_s / compliance_m3_Pa
        rhs_Pa = head_Pa + piston_flow_m3_s * dt_s / compliance_m3_Pa
        root_Pa_half = 2 * rhs_Pa / (a + sqrt(a * a + 4 * rhs_Pa)) if rhs_Pa else 0.
        head_Pa = root_Pa_half**2
        peak_head_Pa = max(peak_head_Pa, head_Pa)
        times_s.append((index + 1) * dt_s)
        volume_fractions.append(conductance * root_Pa_half / flow_m3_s)
        if lift == 0. and fraction == 0.:
            break

    def profile(time_s):
        index = bisect_right(times_s, time_s)
        if index == len(times_s):
            return 0.
        blend = (time_s - times_s[index - 1]) / dt_s
        return volume_fractions[index - 1] + blend * (volume_fractions[index] - volume_fractions[index - 1])

    duration_s = times_s[-1]
    assert volume_fractions[-1] == 0.
    a_response = port_a_envelope(model, engineering["physical_PF_length_m"],
                                 engineering["return_flow_L_min"], duration_s, profile, 32)
    return {
        "brake_complete_s": return_delay_s + brake_s,
        "t_close_s": duration_s,
        "peak_pilot_force_equivalent_bar": peak_X_Pa / BAR_PA,
        "chamber_B_peak_bar": port_A_bar + peak_head_Pa / BAR_PA,
        **a_response,
    }


def closure_screen(model, gate, catalogue, engineering):
    density = model["oil"]["density_kg_m3"]
    ambient_bar = model["tank"]["ambient_bar"]
    pilot_d_mm = engineering["trial_closing_orifice_mm"]
    diameter_tolerance_mm = engineering["closing_diameter_tolerance_mm"]
    test_flow_L_min = engineering["return_flow_L_min"]

    def stroke(load_bar, tank_bar, cd, contact):
        return closing_stroke(model, catalogue, pilot_d_mm, load_bar, tank_bar, cd, contact)

    fastest = stroke(engineering["B_instantaneous_reference_bar"], 0., 1., True)
    hot = stroke(engineering["return_hot_drop_bar"], 0., 1., True)
    cold = stroke(engineering["return_cold_drop_bar"], 0., 1., True)
    slowest = stroke(0., engineering["normal_discharge_backpressure_bar"],
                     engineering["trial_cd_min"], False)
    fast_tolerance = fastest_closing_s(model, catalogue, engineering, pilot_d_mm + diameter_tolerance_mm)
    slow_tolerance = closing_stroke(
        model, catalogue, pilot_d_mm - diameter_tolerance_mm, 0.,
        engineering["normal_discharge_backpressure_bar"], engineering["trial_cd_min"], False,
    ).duration_s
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
    coupled = {}
    for temperature, drop_bar, base_B in (
        ("hot", engineering["return_hot_drop_bar"], gate["fill"]["cap_exhaust_bar"]),
        ("cold", engineering["return_cold_drop_bar"], engineering["r2_cold_cap_exhaust_bar"]),
    ):
        coupled[temperature] = chamber_stop(model, catalogue, engineering, drop_bar, base_B - drop_bar, .00005)
    return {
        "pilot_throttle_d_mm": pilot_d_mm,
        "t_close_s_min": fastest.duration_s,
        "t_close_s_max": slowest.duration_s,
        "t_min_required_s": required_s,
        "t_min_cavitation_for_profile_s": min_for_low_s,
        "t_min_surge_for_profile_s": min_for_peak_s,
        "t_close_s_required_with_margin": 2 * required_s,
        "t_close_s_min_at_diameter_tolerance": fast_tolerance,
        "t_close_s_max_at_diameter_tolerance": slow_tolerance,
        "piston_linear_decel_s": return_decel_s,
        "normal_from_stop_to_seat_upper_s": (slowest.duration_s + engineering["pilot_close_command_response_s"]),
        "normal_braking_before_pilot_release": braking,
        "time_from_return_end_to_next_prefill_command_s": (gate["cycle_s"] - return_end_s
                                                          + gate["stages"]["prefill"][0]),
        "time_from_return_end_to_next_press_command_s": (gate["cycle_s"] - return_end_s
                                                         + gate["stages"]["press"][0]),
        "surge_portA_bar": max(case["surge_portA_bar"] for case in [*flow_cases.values(), *coupled.values()]),
        "min_abs_portA_bar": min(case["min_abs_portA_bar"] for case in [*flow_cases.values(), *coupled.values()]),
        "surge_sideB_bar_fixed_chamber_screen": fixed_chamber["port_max_abs_bar"] - ambient_bar,
        "chamber_B_peak_bar": max(case["chamber_B_peak_bar"] for case in coupled.values()),
        "coupled_return_stop": coupled,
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
