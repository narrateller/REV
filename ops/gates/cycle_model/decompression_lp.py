"""Screen the outlet geometry or solve a flooded return line with cavities."""

from math import ceil, pi, sqrt

import numpy as np

from .decompression import L_MIN_PER_M3_S, PA_PER_BAR
from .drive import viscosity_mm2_s


DIFFUSER_MAX_M = 0.3  # T-2.9g_circuit requirements.T-2.3.maximum_diffuser_length_m / D-GK-37
DIFFUSER_SUBMERGENCE_MIN_MM = 10.0  # T-2.9g_circuit requirements.T-2.3.minimum_diffuser_submergence_mm
BD_CLEARANCE_MIN_MM = 300.0  # T-2.9g_circuit requirements.T-2.3.minimum_BD_bottom_above_T0_max_mm
LP_PEAK_LIMIT_GAUGE_BAR = 4.65  # D-OP-30 / D-GK-35
LP_COLUMN_MIN_ABS_BAR = 0.3  # TASK method 3 / D-OP-30
MOC_ACCURACY_FRACTION = 0.02  # TASK method 3
MOC_MIN_COARSE_CELLS = 16  # TASK method 3, at least two refinements
MOC_COARSE_CELL_MAX_M = 2. / 64  # TASK round 3 R2, 64 coarse cells for the 2 m TRF


def line_properties(line, oil):
    diameter_m = line["ID_mm"] / 1000
    thickness_m = line["wall_mm"] / 1000
    rho = oil["density_kg_m3"]
    wave_m_s = 1 / sqrt(rho * (1 / oil["bulk_modulus_Pa"]
                              + diameter_m / (line["wall_modulus_Pa"] * thickness_m)))
    return pi / 4 * diameter_m**2, wave_m_s


def flooded_line(line, oil, ambient_bar, cells, inlet, duration_s, *, initial_Q_m3_s=0.):
    """March along both characteristics at Courant number one.

    Vapor occupies a discrete node. The two liquid-column flows at that
    node remain independent while its pressure is the vapor pressure.
    """
    area_m2, wave_m_s = line_properties(line, oil)
    rho = oil["density_kg_m3"]
    impedance = rho * wave_m_s / area_m2
    dx_m = line["length_m"] / cells
    dt_s = dx_m / wave_m_s
    count = ceil(duration_s / dt_s)
    dt_flow = inlet(np.arange(1, count + 1) * dt_s)
    ambient_Pa = ambient_bar * PA_PER_BAR
    tank_Pa = ambient_Pa + line["outlet_gauge_bar"] * PA_PER_BAR
    vapour_Pa = line["vapour_abs_bar"] * PA_PER_BAR
    nu = viscosity_mm2_s(oil["temperature_C"], oil["viscosity_C_mm2_s"]) * 1e-6
    diameter_m = line["ID_mm"] / 1000
    linear_loss = 64 * nu / diameter_m
    turbulent_loss = line["darcy_factor"] / area_m2
    loss_scale = rho * dx_m / (2 * diameter_m * area_m2)
    local_resistance = max(0., line["local_loss_dp_bar"] * PA_PER_BAR /
                           (line["local_loss_Q_L_min"] / L_MIN_PER_M3_S)**2
                           - loss_scale * turbulent_loss * cells)

    pressure = np.full(cells + 1, tank_Pa)
    incoming = np.full(cells + 1, initial_Q_m3_s)
    outgoing = incoming.copy()
    cavity = np.zeros(cells)
    free_Pa = np.empty(cells)
    floor_incoming = np.empty(cells)
    lowest_Pa = highest_Pa = collapsed_Pa = tank_Pa
    collapse_count = 0
    cavity_peak_m3 = 0.
    for boundary_Q in dt_flow:
        q_plus, q_minus = outgoing[:-1], incoming[1:]
        plus = (pressure[:-1] + impedance * q_plus
                - loss_scale * np.maximum(linear_loss, turbulent_loss * np.abs(q_plus)) * q_plus)
        minus = (pressure[1:] - impedance * q_minus
                 + loss_scale * np.maximum(linear_loss, turbulent_loss * np.abs(q_minus)) * q_minus)
        free_Pa[0] = minus[0] + impedance * boundary_Q
        free_Pa[1:] = (plus[:-1] + minus[1:]) / 2
        initial_cavity = cavity > 0
        floor_outgoing = (vapour_Pa - minus) / impedance
        floor_incoming[0] = boundary_Q
        floor_incoming[1:] = (plus[:-1] - vapour_Pa) / impedance
        updated_volume = cavity + dt_s * (floor_outgoing - floor_incoming)
        cavitating = (initial_cavity | (free_Pa < vapour_Pa)) & (updated_volume > 0)
        collapsed = initial_cavity & ~cavitating
        if np.any(collapsed):
            collapse_count += int(np.count_nonzero(collapsed))
            collapsed_Pa = max(collapsed_Pa, float(np.max(free_Pa[collapsed])))
        cavity = np.where(cavitating, updated_volume, 0.)
        pressure[:-1] = np.where(cavitating, vapour_Pa, free_Pa)
        outgoing[:-1] = (pressure[:-1] - minus) / impedance
        incoming[1:] = (plus - pressure[1:]) / impedance
        # The local fitting loss at the inlet is upstream of the pipe tap.
        inlet_Pa = pressure[0] + local_resistance * boundary_Q * abs(boundary_Q)
        highest_Pa = max(highest_Pa, float(np.max(pressure)), inlet_Pa)
        lowest_Pa = min(lowest_Pa, float(np.min(pressure)))
        cavity_peak_m3 = max(cavity_peak_m3, float(np.sum(cavity)))
    return dict(cells=cells, dt_s=dt_s, wave_m_s=wave_m_s,
                P1_peak_gauge_bar=float((highest_Pa - ambient_Pa) / PA_PER_BAR),
                P3_min_abs_bar=lowest_Pa / PA_PER_BAR, cavity_peak_mL=cavity_peak_m3 * 1e6,
                cavity_at_end_mL=float(np.sum(cavity)) * 1e6, collapse_count=collapse_count,
                P3_collapse_peak_gauge_bar=(collapsed_Pa - ambient_Pa) / PA_PER_BAR if collapse_count else None)


def outlet_boundary(trace, rise_s, close_s, fall_s):
    """Scale the open-path flow by the opening front and its integrated time."""
    times, flow = trace["time_s"], trace["terminal_Q_m3_s"]

    def boundary(t):
        if rise_s:
            opening = np.minimum(1., t / rise_s)
            effective_s = np.where(t < rise_s, t**2 / (2 * rise_s), t - rise_s / 2)
        else:
            opening, effective_s = 1., t
        closing = np.clip(1 - (t - close_s) / fall_s, 0., 1.) if fall_s else (t < close_s)
        return opening * closing * np.interp(effective_s, times, flow, right=0.)

    return boundary


def pressure_checks(row):
    p1_pass = row["P1_peak_gauge_bar"] <= LP_PEAK_LIMIT_GAUGE_BAR
    collapse_bar = row["P3_collapse_peak_gauge_bar"]
    p3_pass = row["P3_min_abs_bar"] >= LP_COLUMN_MIN_ABS_BAR or (
        collapse_bar is not None and collapse_bar <= LP_PEAK_LIMIT_GAUGE_BAR
        and row["cavity_at_end_mL"] <= 1e-6)
    return dict(p1_pass=p1_pass, p3_pass=p3_pass)


def check_low_pressure(discharge, oil, ambient_bar, trace, open_duration_s, *, grids=None):
    if discharge["topology"] == "open_tank":
        checks = dict(
            diffuser_length_m=discharge["diffuser_length_m"] <= DIFFUSER_MAX_M,
            vented=discharge["vented"],
            diffuser_submergence_mm=discharge["diffuser_submergence_mm"] >= DIFFUSER_SUBMERGENCE_MIN_MM,
            BD_clearance_over_T0_max_mm=discharge["BD_clearance_over_T0_max_mm"] >= BD_CLEARANCE_MIN_MM,
        )
        return dict(topology="open_tank", passed=all(checks.values()), checks=checks,
                    failed_fields=[key for key, passed in checks.items() if not passed],
                    geometry=discharge, limits=dict(diffuser_length_m=DIFFUSER_MAX_M, vented=True,
                        diffuser_submergence_mm=DIFFUSER_SUBMERGENCE_MIN_MM,
                        BD_clearance_over_T0_max_mm=BD_CLEARANCE_MIN_MM))

    rise_s, fall_s = discharge["opening_s"], discharge["closing_s"]
    _, wave_m_s = line_properties(discharge, oil)
    if grids is None:
        coarse = max(MOC_MIN_COARSE_CELLS, ceil(discharge["length_m"] / MOC_COARSE_CELL_MAX_M))
        grids = (coarse, 2 * coarse, 4 * coarse)
    time_s = trace["time_s"]
    full_opening = outlet_boundary(trace, rise_s, open_duration_s, fall_s)
    peak_time_s = float(time_s[np.argmax(full_opening(time_s))])
    setups = dict(normal=(rise_s, open_duration_s, fall_s),
                  power_loss=(rise_s, peak_time_s, 0.),
                  instant_open=(0., open_duration_s, fall_s))
    scenarios = {}
    for name, (rise, close, fall) in setups.items():
        inlet = outlet_boundary(trace, rise, close, fall)
        duration_s = close + fall + discharge["post_close_transits"] * discharge["length_m"] / wave_m_s
        rows = [flooded_line(discharge, oil, ambient_bar, cells, inlet, duration_s) for cells in grids]
        for row in rows:
            row.update(pressure_checks(row))
        adjacent_changes = [
            max(abs(b[field] - a[field]) / max(abs(a[field]), abs(b[field]), 1e-10)
                if a[field] is not None and b[field] is not None else float(a[field] != b[field])
                for field in ("P1_peak_gauge_bar", "P3_min_abs_bar", "P3_collapse_peak_gauge_bar"))
            for a, b in zip(rows, rows[1:])
        ]
        scenarios[name] = dict(opening_s=rise, close_at_s=close, closing_s=fall, grids=rows,
                               adjacent_changes=adjacent_changes,
                               converged=adjacent_changes[-1] <= MOC_ACCURACY_FRACTION)
    resolved = [row for scenario in scenarios.values() for row in scenario["grids"]]
    P1 = max(row["P1_peak_gauge_bar"] for row in resolved)
    P3 = min(row["P3_min_abs_bar"] for row in resolved)
    collapse = max((row["P3_collapse_peak_gauge_bar"] for row in resolved
                    if row["P3_collapse_peak_gauge_bar"] is not None), default=None)
    p1_pass = all(row["p1_pass"] for row in resolved)
    p3_pass = all(row["p3_pass"] for row in resolved)
    converged = all(scenario["converged"] for scenario in scenarios.values())
    return dict(topology="lp_line", passed=p1_pass and p3_pass and converged, p1_pass=p1_pass,
                p3_pass=p3_pass, P1_peak_gauge_bar=P1, P3_min_abs_bar=P3,
                P3_collapse_peak_gauge_bar=collapse, convergence_limit_fraction=MOC_ACCURACY_FRACTION,
                converged=converged, lp_model_not_converged=p1_pass and p3_pass and not converged,
                scenarios=scenarios, P1_limit_gauge_bar=LP_PEAK_LIMIT_GAUGE_BAR,
                P3_limit_abs_bar=LP_COLUMN_MIN_ABS_BAR)
