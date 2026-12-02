"""Coupled chamber and TRF MOC with discrete cavities, in SI.

Positive flow is toward T0. The DVCM node has independent inlet and
outlet liquid flows when a cavity is present.
"""

from math import ceil, copysign, log10, pi, sqrt

BAR_PA = 100_000


def viscosity_m2_s(anchors, temperature_C):
    x = log10(temperature_C + 273.15)
    (x0, y0), (x1, y1) = [
        (log10(temp_C + 273.15), log10(log10(nu_mm2_s + .7)))
        for temp_C, nu_mm2_s in anchors
    ]
    return (10 ** (10 ** (y0 + (y1 - y0) * (x - x0) / (x1 - x0))) - .7) * 1e-6


def quadratic_flow(delta_Pa, impedance, resistance):
    """Solve dP = ZQ + RQ|Q| for signed flow."""
    return 2 * delta_Pa / (impedance + sqrt(impedance**2 + 4 * resistance * abs(delta_Pa)))


def simulate(cfg, release, case):
    oil, tank, dec = (cfg[field] for field in ("oil", "tank", "decompression"))
    orifice, md, trf = dec["path"]
    rho = oil["density_kg_m3"]
    ambient_Pa = tank["ambient_bar"] * BAR_PA
    static_Pa = (ambient_Pa + BAR_PA * dec["discharge_backpressure_bar"]
                 + rho * 9.81 * case.get("added_head_m", 0.))
    p_chamber_Pa = ambient_Pa + release["p_start_bar"] * BAR_PA
    initial_Pa = p_chamber_Pa
    compliance_m3_Pa = (release["cap_volume_L"] * 1e-3 / oil["bulk_modulus_Pa"]
                        * dec["compliance_multiplier"])
    targets_Pa = {key: ambient_Pa + BAR_PA * dec[field] for key, field in
                  (("guard", "release_guard_bar"), ("entry", "eject_entry_bar"))}
    d_m, length_m, cells = case["ID_mm"] * .001, case["length_m"], case["cells"]
    area_m2 = pi * d_m**2 / 4
    wave_m_s = 1 / sqrt(rho * (1 / oil["bulk_modulus_Pa"] + d_m / (210e9 * .004)))
    impedance = rho * wave_m_s / area_m2
    dt_s = length_m / (cells * wave_m_s)
    nu_m2_s = viscosity_m2_s(oil["viscosity_C_mm2_s"], case["temperature_C"])
    resistance_or8 = rho / (2 * (orifice["cd"] * pi * (case["diameter_mm"] * .001)**2 / 4)**2)
    resistance_md = md["dp_bar"] * BAR_PA / (md["Q_L_min"] / 60_000)**2
    ref_m3_s = trf["Q_L_min"] / 60_000
    # Keep the inherited loss point. Its unlocated local component is
    # lumped at the entrance. The pump relief branch is closed in this run.
    resistance_local = max(0., trf["dp_bar"] * BAR_PA / ref_m3_s**2 -
                           rho * .035 * length_m / (2 * d_m * area_m2**2))
    floor_Pa = BAR_PA * case["cavity_pressure_abs_bar"]
    makeup_Pa = ambient_Pa - .10 * BAR_PA if case.get("ideal_makeup", False) else None
    pressure = [static_Pa] * (cells + 1)
    left_flow = [0.] * (cells + 1)
    right_flow = left_flow.copy()
    cavity = left_flow.copy()

    rise_s = case["opening_ms"] * .001
    close_s = case.get("close_at_ms", 175.) * .001
    falling_s = case.get("closing_ms", 0.) * .001
    finish_s = close_s + falling_s + max(.045, 24 * length_m / wave_m_s)
    min_Pa = max_Pa = static_Pa
    peak_pipe_Pa = min_uncapped_Pa = static_Pa
    peak_m3_s = peak_fill_m3_s = peak_volume_m3 = largest_cavity_m3 = max_dQ_m3_s2 = 0.
    peak_time_s = min_time_s = q_peak_time_s = 0.
    previous_flow_m3_s = 0.
    collapse_max_Pa = None
    collapse_count = 0
    timing_ms = {}

    def characteristic_loss(q_m3_s):
        velocity_m_s = abs(q_m3_s) / area_m2
        friction = max(64 * nu_m2_s / d_m, .035 * velocity_m_s)
        return rho * length_m / cells / (2 * d_m) * friction * q_m3_s / area_m2

    for step in range(1, ceil(finish_s / dt_s) + 1):
        time_s = step * dt_s
        fraction = min(1., time_s / rise_s) if rise_s else 1.
        if time_s >= close_s:
            fraction *= max(0., 1 - (time_s - close_s) / falling_s) if falling_s else 0.
        if fraction and case["front"] == "edge_area":
            resistance = resistance_or8 + resistance_md / fraction**2 + resistance_local
        elif fraction:
            resistance = (resistance_or8 + resistance_md + resistance_local) / fraction**2
        else:
            resistance = 0.

        def inlet_flow(line_Pa):
            delta_Pa = p_chamber_Pa - line_Pa
            return copysign(sqrt(abs(delta_Pa) / resistance), delta_Pa) if fraction else 0.

        plus = [pressure[i] + impedance * right_flow[i] - characteristic_loss(right_flow[i])
                for i in range(cells)]
        minus = [pressure[i] - impedance * left_flow[i] + characteristic_loss(left_flow[i])
                 for i in range(1, cells + 1)]
        source_flow = (quadratic_flow(p_chamber_Pa - minus[0], impedance, resistance)
                       if fraction else 0.)
        inlet_Pa = minus[0] + impedance * source_flow
        fill_m3_s = 0.
        if makeup_Pa is not None and inlet_Pa < makeup_Pa:
            inlet_Pa = makeup_Pa
            source_flow = inlet_flow(inlet_Pa)
            fill_m3_s = max(0., (inlet_Pa - minus[0]) / impedance - source_flow)
        peak_fill_m3_s = max(peak_fill_m3_s, fill_m3_s)
        for i in range(cells):
            if i == 0:
                single_Pa = inlet_Pa
                left = source_flow + fill_m3_s
                right = (single_Pa - minus[0]) / impedance
            else:
                single_Pa = .5 * (plus[i - 1] + minus[i])
                left = right = .5 * (plus[i - 1] - minus[i]) / impedance
            min_uncapped_Pa = min(min_uncapped_Pa, single_Pa)
            node_Pa = single_Pa
            if single_Pa < floor_Pa or cavity[i] > 0:
                left_floor = inlet_flow(floor_Pa) if i == 0 else (plus[i - 1] - floor_Pa) / impedance
                right_floor = (floor_Pa - minus[i]) / impedance
                volume_m3 = cavity[i] + dt_s * (right_floor - left_floor)
                if volume_m3 > 0:
                    cavity[i] = volume_m3
                    node_Pa, left, right = floor_Pa, left_floor, right_floor
                elif cavity[i] > 0:
                    cavity[i] = 0.
                    collapse_count += 1
                    node_Pa = max(floor_Pa, single_Pa)
                    collapse_max_Pa = max(node_Pa, collapse_max_Pa or node_Pa)
            pressure[i], left_flow[i], right_flow[i] = node_Pa, left, right
        pressure[-1], left_flow[-1] = static_Pa, (plus[-1] - static_Pa) / impedance
        if cavity[0] > 0:
            source_flow = inlet_flow(floor_Pa)
        old_Pa = p_chamber_Pa
        p_chamber_Pa -= dt_s * source_flow / compliance_m3_Pa
        for key, target_Pa in targets_Pa.items():
            if key not in timing_ms and p_chamber_Pa <= target_Pa < old_Pa:
                timing_ms[key] = (time_s - dt_s * (target_Pa - p_chamber_Pa)
                                  / (old_Pa - p_chamber_Pa)) * 1000
        peak_volume_m3 = max(peak_volume_m3, sum(cavity))
        largest_cavity_m3 = max(largest_cavity_m3, max(cavity))
        # Include the OR8 outlet immediately upstream of the local losses.
        tap_Pa = pressure[0] + resistance_local * source_flow * abs(source_flow)
        current_max_Pa, current_min_Pa = max(max(pressure), tap_Pa), min(pressure)
        if current_max_Pa > max_Pa:
            max_Pa, peak_time_s = current_max_Pa, time_s
        if current_min_Pa < min_Pa:
            min_Pa, min_time_s = current_min_Pa, time_s
        peak_pipe_Pa = max(peak_pipe_Pa, max(pressure))
        if source_flow > peak_m3_s:
            peak_m3_s, q_peak_time_s = source_flow, time_s
        if time_s < close_s:
            max_dQ_m3_s2 = max(max_dQ_m3_s2, (source_flow - previous_flow_m3_s) / dt_s)
        previous_flow_m3_s = source_flow

    inertia_bar = 2 * rho * length_m * peak_m3_s / area_m2 / rise_s / BAR_PA if rise_s else None
    return {
        **case, "step_us": dt_s * 1e6, "wave_m_s": wave_m_s, "viscosity_mm2_s": nu_m2_s * 1e6,
        "peak_bar": (max_Pa - ambient_Pa) / BAR_PA, "peak_time_ms": peak_time_s * 1000,
        "min_abs_bar": min_Pa / BAR_PA, "min_time_ms": min_time_s * 1000,
        "min_uncapped_characteristic_abs_bar": min_uncapped_Pa / BAR_PA,
        "cavity_total_mL": peak_volume_m3 * 1e6, "largest_cavity_mL": largest_cavity_m3 * 1e6,
        "cavities_at_end_mL": sum(cavity) * 1e6, "collapse_count": collapse_count,
        "collapse_peak_bar": None if collapse_max_Pa is None else (collapse_max_Pa - ambient_Pa) / BAR_PA,
        "Q_peak_L_min": peak_m3_s * 60_000, "Q_peak_at_ms": q_peak_time_s * 1000,
        "ideal_makeup_peak_L_min": peak_fill_m3_s * 60_000,
        "downstroke_ms": timing_ms, "max_dp_dt_bar_ms": peak_m3_s / compliance_m3_Pa / 1e8,
        "static_bar": (static_Pa - ambient_Pa) / BAR_PA,
        "dynamic_peak_bar": (peak_pipe_Pa - static_Pa) / BAR_PA,
        "local_full_peak_loss_bar": resistance_local * peak_m3_s**2 / BAR_PA,
        "ramp_inertia_bar": inertia_bar,
        "observed_flow_front_ms": 1000 * peak_m3_s / max_dQ_m3_s2 if max_dQ_m3_s2 else None,
        "released_oil_L": (initial_Pa - p_chamber_Pa) * compliance_m3_Pa * 1000,
    }
