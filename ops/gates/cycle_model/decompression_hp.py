"""Transient pressure and flow in the release path with liquid inertia."""

from dataclasses import dataclass
from math import pi

import numpy as np
from scipy.integrate import solve_ivp

from .decompression import L_MIN_PER_M3_S, PA_PER_BAR, series_conductance


DP_DT_LIMIT_BAR_MS = 4.40  # D-GK-33, cylinder pressure rate
GATE_WINDOW_MS = 1.0  # D-GK-38 / TASK round 2 D1
WINDOWS_MS = (0.5, GATE_WINDOW_MS, 2.0)  # TASK round 2 D1
HP_ACCURACY_FRACTION = 0.005  # TASK method 2
HP_SAMPLE_S = 0.00001  # TASK method 2
ZERO_HEAD_LINEAR_PA = 1.0  # Regularize the zero-flow limit, below the reported pressure accuracy.


@dataclass(frozen=True)
class Leg:
    upstream: int
    downstream: int
    elements: tuple
    resistance: float
    inertia: float
    branch: int


def release_network(cfg, rho_kg_m3, bulk_Pa, cap_volume_L):
    """Eliminate series junctions with no storage or external branches."""
    compliance = [cap_volume_L / 1000 / bulk_Pa * cfg["compliance_multiplier"]]
    paths = [cfg["path"]]
    if "second_stage" in cfg:
        paths.append(cfg["second_stage"]["path"])
    legs = []
    for branch, path in enumerate(paths):
        path = sorted(path, key=lambda row: row["flow_index"])
        upstream = 0
        series = []
        for index, element in enumerate(path):
            series.append(element)
            volume_L = element["volume_L_after"]
            if not volume_L and index < len(path) - 1:
                continue
            downstream = -1
            if volume_L:
                downstream = len(compliance)
                compliance.append(volume_L / 1000 / bulk_Pa * element["K_after"])
            effective_path = [
                row | {"d_mm": row["d_mm"] + row["d_tol_plus_mm"]}
                if row["kind"] == "orifice" else row for row in series
            ]
            resistance = series_conductance(effective_path, rho_kg_m3)**-2
            inertia = sum(
                rho_kg_m3 * row["length_m"] / (pi / 4 * (row["ID_mm"] / 1000)**2)
                for row in series if row.get("length_m", 0)
            )
            legs.append(Leg(upstream, downstream, tuple(series), resistance, inertia, branch))
            upstream, series = downstream, []
    return legs, np.array(compliance)


def integrate_release(cfg, oil, release, *, sample_s=HP_SAMPLE_S, rtol=2e-7, time_stop_s=None):
    """Solve the pressure (Pa), inertial flow (m³/s) and transfer (m³) states."""
    legs, compliance = release_network(cfg, oil["density_kg_m3"], oil["bulk_modulus_Pa"],
                                       release["cap_volume_L"])
    nodes, count = len(compliance), len(legs)
    upstream = [leg.upstream for leg in legs]
    downstream = [leg.downstream for leg in legs]
    inc = np.zeros((nodes, count))
    for i, leg in enumerate(legs):
        inc[leg.upstream, i] = -1
        if leg.downstream >= 0:
            inc[leg.downstream, i] = 1
    inertial = np.array([i for i, leg in enumerate(legs) if leg.inertia], dtype=int)
    inertance = np.array([legs[i].inertia for i in inertial])
    resistance = np.array([leg.resistance for leg in legs])
    secondary = [i for i, leg in enumerate(legs) if leg.branch]
    back_Pa = cfg["discharge_backpressure_bar"] * PA_PER_BAR
    start_Pa = release["p_start_bar"] * PA_PER_BAR
    expected_end_s = 2 * compliance[0] * np.sqrt(max(0., start_Pa - back_Pa) *
                                                 sum(leg.resistance for leg in legs))
    end_s = time_stop_s if time_stop_s is not None else max(expected_end_s * 1.25, 0.003)
    state = np.r_[start_Pa, np.full(nodes - 1, back_Pa), np.zeros(len(inertial) + count)]
    use_secondary = None
    if secondary:
        activate_Pa = cfg["second_stage"]["activate_at_bar"] * PA_PER_BAR
        use_secondary = start_Pa <= activate_Pa

    def rates(y, enabled):
        y = y.reshape(len(state), -1)
        pressure = np.vstack((y[:nodes], np.full(y.shape[1], back_Pa)))
        head = pressure[upstream] - pressure[downstream]
        q = head / np.sqrt(np.maximum(np.abs(head), ZERO_HEAD_LINEAR_PA) * resistance[:, None])
        q[inertial] = y[nodes:nodes + len(inertial)]
        if enabled is False:
            q[secondary] = 0.
        acceleration = (head[inertial] - resistance[inertial, None] * q[inertial] *
                        np.abs(q[inertial])) / inertance[:, None]
        if enabled is False and len(inertial):
            acceleration[np.isin(inertial, secondary)] = 0.
        return q, acceleration

    def ode(t, y):
        q, acceleration = rates(y, use_secondary)
        return np.r_[inc @ q / compliance[:, None], acceleration, q].ravel()

    def jacobian(t, y):
        size = len(y)
        p_Pa = np.r_[y[:nodes], back_Pa]
        head_Pa = np.abs(p_Pa[upstream] - p_Pa[downstream])
        slope = (np.where(head_Pa > ZERO_HEAD_LINEAR_PA, .5, 1.) /
                 np.sqrt(np.maximum(head_Pa, ZERO_HEAD_LINEAR_PA) * resistance))
        flow_derivative = np.zeros((count, size))
        flow_derivative[:, :nodes] = -slope[:, None] * inc.T
        flow_derivative[inertial, :nodes] = 0.
        inertial_columns = nodes + np.arange(len(inertial))
        flow_derivative[inertial, inertial_columns] = 1.
        acceleration_derivative = np.zeros((len(inertial), size))
        acceleration_derivative[:, :nodes] = -inc[:, inertial].T / inertance[:, None]
        acceleration_derivative[np.arange(len(inertial)), inertial_columns] = (
            -2 * resistance[inertial] * np.abs(y[inertial_columns]) / inertance)
        if use_secondary is False:
            flow_derivative[secondary] = 0.
            acceleration_derivative[np.isin(inertial, secondary)] = 0.
        return np.vstack((inc @ flow_derivative / compliance[:, None],
                          acceleration_derivative, flow_derivative))

    def switch_branch(t, y):
        return y[0] - activate_Pa

    switch_branch.terminal = True
    switch_branch.direction = -1
    phases = []
    start_s = 0.
    while start_s < end_s:
        solution = solve_ivp(
            ode, (start_s, end_s), state, method="Radau", jac=jacobian, dense_output=True, rtol=rtol,
            atol=np.r_[np.full(nodes, 0.002), np.full(len(inertial), 2e-11), np.full(count, 2e-13)],
            events=switch_branch if use_secondary is False else None,
        )
        if not solution.success:
            raise ValueError(f"cycle_model.decompression.path: {solution.message}")
        phases.append((solution, use_secondary))
        start_s = solution.t[-1]
        state = solution.y[:, -1]
        use_secondary = True

    times_s = np.arange(0., end_s + sample_s / 4, sample_s)
    pressure_Pa, flow_m3_s, transport_m3, instant, instant_cap = [], [], [], [], []
    for index, (solution, use_secondary) in enumerate(phases):
        lo, hi = solution.t[0], solution.t[-1]
        times = times_s[(times_s >= lo) & (times_s < hi if index < len(phases) - 1 else times_s <= hi)]
        y = solution.sol(times) if times.size else np.empty((len(state), 0))
        # Include adaptive solver knots for short transients between reporting points.
        adaptive = (solution.t[:-1] + solution.t[1:]) / 2
        probe = np.unique(np.r_[times, solution.t, adaptive])
        flows = rates(solution.sol(probe), use_secondary)[0]
        instant.append(np.max(np.abs(flows), axis=1))
        instant_cap.append(np.max(np.abs(inc[0] @ flows)))
        pressure_Pa.append(y[:nodes])
        transport_m3.append(y[-count:])
        flow_m3_s.append(flows[:, np.searchsorted(probe, times)])

    pressure_Pa = np.concatenate(pressure_Pa, axis=1)
    transport_m3 = np.concatenate(transport_m3, axis=1)
    flow_m3_s = np.concatenate(flow_m3_s, axis=1)
    return dict(
        legs=legs, compliance=compliance, time_s=times_s[:pressure_Pa.shape[1]],
        pressure_Pa=pressure_Pa, transport_m3=transport_m3, flow_m3_s=flow_m3_s,
        instant_Q_m3_s=np.max(instant, axis=0),
        instant_dp_dt_bar_ms=max(instant_cap) / compliance[0] / (PA_PER_BAR * 1000),
        terminal_Q_m3_s=sum(flow_m3_s[i] for i, leg in enumerate(legs) if leg.downstream == -1),
    )


def flow_element_name(leg, element, staged):
    if staged:
        # Both paths require an MD. Keep the two flow peaks and ratings separate.
        path = "second_stage.path" if leg.branch else "path"
        return f"{path}[{element['flow_index']}].{element['name']}"
    return element["name"]


def summarize_release(trace, window_ms):
    staged = bool(trace["legs"][-1].branch)
    if window_ms == 0:
        dp_dt = trace["instant_dp_dt_bar_ms"]
        flows = trace["instant_Q_m3_s"]
    else:
        duration_s = window_ms / 1000
        steps = round(duration_s / trace["time_s"][1])
        cap_Pa = trace["pressure_Pa"][0]
        dp_dt = np.max(cap_Pa[:-steps] - cap_Pa[steps:]) / (PA_PER_BAR * window_ms)
        volume_m3 = trace["transport_m3"]
        flows = np.max(volume_m3[:, steps:] - volume_m3[:, :-steps], axis=1) / duration_s
    return dict(dp_dt_bar_ms=float(dp_dt), Q_L_min_by_element={
        flow_element_name(leg, element, staged): float(q * L_MIN_PER_M3_S)
        for leg, q in zip(trace["legs"], flows, strict=True) for element in leg.elements
    })


def check_high_pressure(cfg, oil, release):
    coarse = integrate_release(cfg, oil, release, rtol=2e-6)
    fine = integrate_release(cfg, oil, release, sample_s=HP_SAMPLE_S / 2)
    windows = {str(ms): summarize_release(fine, ms) for ms in WINDOWS_MS}
    gated = windows[str(GATE_WINDOW_MS)]
    other = summarize_release(coarse, GATE_WINDOW_MS)
    pairs = [(gated["dp_dt_bar_ms"], other["dp_dt_bar_ms"])]
    pairs.extend((value, other["Q_L_min_by_element"][name])
                 for name, value in gated["Q_L_min_by_element"].items())
    delta = max(abs(a - b) / max(abs(a), abs(b), 1e-10) for a, b in pairs)
    flow_limits = {
        flow_element_name(leg, element, "second_stage" in cfg): limit
        for leg in fine["legs"] for element in leg.elements
        if (limit := element.get("Q_max_L_min")) is not None
    }
    charge_Pa = (fine["compliance"][1:] @
                 (fine["pressure_Pa"][1:] - cfg["discharge_backpressure_bar"] * PA_PER_BAR))
    result = dict(
        **gated, gate_window_ms=GATE_WINDOW_MS, dp_dt_limit_bar_ms=DP_DT_LIMIT_BAR_MS,
        Q_max_L_min_by_element=flow_limits, windows_ms=windows, instantaneous=summarize_release(fine, 0),
        charge_step_bar=float(max(charge_Pa) / fine["compliance"][0] / PA_PER_BAR),
        convergence_fraction=float(delta), convergence_limit_fraction=HP_ACCURACY_FRACTION,
        dp_dt_pass=bool(delta <= HP_ACCURACY_FRACTION and gated["dp_dt_bar_ms"] <= DP_DT_LIMIT_BAR_MS),
        flow_pass=bool(flow_limits and delta <= HP_ACCURACY_FRACTION and all(
            gated["Q_L_min_by_element"][name] <= limit for name, limit in flow_limits.items())),
    )
    return result, fine
