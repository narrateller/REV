"""Periodic X150 inventory on the unchanged G-CYCLE command trace."""

from bisect import bisect_right
from itertools import pairwise
from math import fsum, inf

from .pilot import pilot_leaks


MIN_X150_BAR = 120.0  # D-OP-30 p. 2
REPLAY_CYCLES = 600  # TASK method 1
ATMOSPHERIC_BAR = 1.0  # Inherited X150 gauge-to-absolute convention, pilot.shaft_balance
VOLUME_TOL_L = 1e-8  # Resolution for cycle-to-cycle inventory comparisons
TREND_CYCLES = 20  # Late-window diagnostic across reservation blocks
PRIORITY_GROUPS = {"PX+PXA": ("PX", "PXA"), "PXA": ("PXA",), "PX": ("PX",)}


def command_times(run):
    times = {row["command"]: row["time_s"] for row in run["switches"]}
    times.update({name: run["stage_events"][name][0] for name in ("hold", "unload", "feed")})
    return times


def reservation_schedule(run, cfg, switch_s, combined_limit_kW):
    """Pre-integrate piecewise constant leakage and locate discrete debit events."""
    times = command_times(run)
    shifts = {}
    for row in cfg["consumers"]:
        when_s = times[row["command"]]
        shifts[when_s] = shifts.get(when_s, 0.) + row["volume_L"]
    leak_ends, leak_rates = zip(*pilot_leaks(run, cfg, switch_s))
    continuous_L_min = fsum(row["leak_L_min_at_100_bar"] for row in cfg["continuous_leaks"])
    continuous_L_min *= cfg["high_bar"] / 100 * cfg["hot_leak_factor"]
    rows = run["power_steps"]
    samples = max(1, round(cfg["reservation_window_s"] / run["dt_s"]))
    displacement = dict(zip(("PX", "PXA"), cfg["tandem_displacement_cm3_rev"], strict=True))
    gross = {key: value * cfg["tandem_rpm"] / 1000 for key, value in displacement.items()}
    delivery_L_s = {key: rate * cfg["vol_efficiency"] / 60 for key, rate in gross.items()}
    total_gross = fsum(gross.values())
    power_kW = {key: rate * (cfg["max_load_bar"] / (600 * cfg["mech_efficiency"])
                             - cfg["standby_kW"] / total_gross) for key, rate in gross.items()}
    priority = [PRIORITY_GROUPS[name] for name in cfg["charge_priority"]]
    loads = [(group, fsum(power_kW[key] for key in group)) for group in priority]
    edge_set = set(leak_ends) | shifts.keys()
    schedule = []
    for i in range(0, len(rows), samples):
        block = rows[i:i + samples]
        start_s = block[0][0]
        stop_s = rows[i + samples][0] if i + samples < len(rows) else run["cycle_s"]
        peak_kW = max(row[5] for row in block)
        headroom_kW = combined_limit_kW - peak_kW - cfg["reserved_shaft_margin_kW"]
        eligible = frozenset(next((group for group, load in loads if load <= headroom_kW), ()))
        edges = sorted({start_s, stop_s, *(s for s in edge_set if start_s < s < stop_s)})
        response_s = start_s + cfg["valve_response_s"]
        intervals = []
        for start, stop in pairwise(edges):
            cursor = min(bisect_right(leak_ends, (start + stop) / 2), len(leak_rates) - 1)
            rate_L_s = (leak_rates[cursor] + continuous_L_min) / 60
            intervals.append((start, stop - start, max(0., stop - max(start, response_s)),
                              rate_L_s, shifts.get(start, 0.)))
        schedule.append((eligible, intervals))
    return schedule, delivery_L_s, (max(leak_rates) + continuous_L_min) / 60


def replay_mesh(run, cfg, switch_s, handover_s, combined_limit_kW, reserve_L):
    schedule, flow_L_s, handover_leak_L_s = reservation_schedule(run, cfg, switch_s, combined_limit_kW)
    gas_L = cfg["gas_volume_L"]
    pre_abs_bar = cfg["precharge_bar"] + ATMOSPHERIC_BAR
    exponent = cfg["polytropic_exponent"]
    charged_L = gas_L * (1 - (pre_abs_bar / (cfg["high_bar"] + ATMOSPHERIC_BAR))**(1 / exponent))
    oil_L = charged_L
    previous = frozenset()
    starts_L = []
    seen = {}
    repeating = None
    minimum_L = inf
    minimum_at = None
    for cycle in range(REPLAY_CYCLES):
        state = (oil_L, previous)
        if state in seen:
            repeating = cycle - seen[state]
            break
        seen[state] = cycle
        starts_L.append(oil_L)
        for eligible, intervals in schedule:
            active = eligible if charged_L - oil_L >= cfg["charge_headroom_L"] else frozenset()
            retained = previous & active if cfg["independent_unloaders"] or active == previous else frozenset()
            kept_L_s = fsum(flow_L_s[key] for key in ("PX", "PXA") if key in retained)
            started_L_s = fsum(flow_L_s[key] for key in ("PX", "PXA") if key in active - retained)
            for time_s, dt_s, enabled_s, leak_L_s, shift_L in intervals:
                oil_L -= shift_L
                before_response_L = min(charged_L, oil_L + (dt_s - enabled_s) * (kept_L_s - leak_L_s))
                end_L = min(charged_L, before_response_L + enabled_s * (kept_L_s + started_L_s - leak_L_s))
                trough_L, time_at_s = min((oil_L, time_s), (before_response_L, time_s + dt_s - enabled_s),
                                           (end_L, time_s + dt_s))
                if trough_L < minimum_L:
                    minimum_L, minimum_at = trough_L, (cycle + 1, time_at_s)
                oil_L = end_L
            previous = active
        oil_L -= handover_s * handover_leak_L_s
        if oil_L < minimum_L:
            minimum_L, minimum_at = oil_L, (cycle + 1, run["cycle_s"] + handover_s)

    late_deltas = [b - a for a, b in pairwise([*starts_L[-TREND_CYCLES:], oil_L])]
    persistent_deficit = (repeating is None and len(late_deltas) == TREND_CYCLES
                          and max(late_deltas) < -VOLUME_TOL_L)

    def pressure_bar(volume_L):
        if volume_L <= 0.:
            return None
        return pre_abs_bar * (gas_L / (gas_L - volume_L))**exponent - ATMOSPHERIC_BAR

    # TASK round 3 R1: reserve all legacy shift budgets again for worst overlap.
    minimum_with_reserve_L = minimum_L - reserve_L
    floor = minimum_with_reserve_L <= 0.
    return dict(step_s=run["dt_s"], cycles_checked=len(starts_L), repeating_period_cycles=repeating,
                X150_min_bar=pressure_bar(minimum_with_reserve_L),
                replay_min_bar=pressure_bar(minimum_L), replay_minimum_inventory_L=minimum_L,
                minimum_inventory_L=minimum_with_reserve_L, minimum_at=minimum_at,
                model_floor_reached=floor, persistent_deficit=persistent_deficit,
                late_trend_L_cycle=fsum(late_deltas) / len(late_deltas))


def check_pilot(runs, cfg, switch_s, handover_s, combined_limit_kW, extra_shift_L):
    reserve_L = fsum((cfg["valve_shift_budget_L"], cfg["dfe1z_shift_budget_L"], extra_shift_L))
    grids = [replay_mesh(run, cfg, switch_s, handover_s, combined_limit_kW, reserve_L) for run in runs]
    floor = any(row["model_floor_reached"] for row in grids)
    deficit = any(row["persistent_deficit"] for row in grids)
    minimum = None if floor else min(row["X150_min_bar"] for row in grids)
    limit = max(MIN_X150_BAR, cfg["low_bar"])
    return dict(X150_min_bar=minimum, minimum_bar=limit, worst_overlap_reserve_L=reserve_L,
                sections=cfg["sections"], model_floor_reached=floor,
                persistent_deficit=deficit, independent_unloaders=cfg["independent_unloaders"],
                grids=grids, passed=not (floor or deficit) and minimum >= limit)
