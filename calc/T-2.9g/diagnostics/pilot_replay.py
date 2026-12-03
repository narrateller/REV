"""Instrument the inherited replay, including deficits below precharge."""

from bisect import bisect_right
from copy import deepcopy
from math import fsum, inf, sqrt
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from cycle_checks import configure, periodic_run
from cycle_model.pilot import pilot_leaks
from round2_cycle import read_yaml


def pilot_replay(params, details, variants, cycles=200):
    cfg = params["cycle_model"]
    pilot = deepcopy(cfg["pilot"])
    zsf = read_yaml("calc/T-2.9c/sources.yaml")
    engineering = zsf["engineering_screen"]
    additional_cm3 = zsf["catalogs"]["zsf_2020"]["pilot_volume_cm3"] + engineering["opening_extra_volume_cm3"]
    pilot["leak_L_min_at_100_bar"].append(["XZV", engineering["extra_pilot_leak_L_min_at_100_bar"]])
    for rails in pilot["rail_connections"].values():
        rails.append("XZV")
    model, cylinder, settings, _ = configure(params, 300)
    pump, process, valves = cfg["pump"], cfg["process"], cfg["valves"]
    tolerance = (1 + pump["torque_tolerance"]) * pump["speed_ceiling_rpm"] / pump["rated_motor_rpm"]
    extra_shift_L = cfg["rapid_pair"]["regen_pilot_shift_L"] + valves["mf_extra_pilot_shift_L"] + additional_cm3 / 1000
    records = {label: [] for label in variants}
    for grid in details["integration"]["grids"]:
        dt_s = grid["step_s"]
        run = periodic_run(model, cylinder, process["bulk_density_kg_m3"], process["feed_s"], settings, dt_s)
        for label, change in variants.items():
            records[label].append(replay_mesh(run, dict(pilot, **change), settings["switch_s"],
                                              process["handover_interlock_s"], pump["combined_shaft_limit_kW"],
                                              tolerance, extra_shift_L, cycles))
    return records


def replay_mesh(run, cfg, switch_s, handover_s, combined_limit_kW, tolerance, extra_shift_L, cycles=200):
    ends, rates = zip(*pilot_leaks(run, cfg, switch_s))
    cycle_s = run["cycle_s"] + handover_s
    shift_L = cfg["valve_shift_budget_L"] + cfg["dfe1z_shift_budget_L"] + extra_shift_L
    shift_L_min = shift_L * 60 / cycle_s
    extra_leak_L = (max(rates) + shift_L_min) * handover_s / 60
    gross = [disp * cfg["tandem_rpm"] / 1000 for disp in cfg["tandem_displacement_cm3_rev"]]
    flow = [q * cfg["vol_efficiency"] for q in gross]
    power = [q * cfg["max_load_bar"] / (600 * cfg["mech_efficiency"])
             - cfg["standby_kW"] * q / fsum(gross) for q in gross]
    combinations = [(stages, fsum(power[i] for i in stages), fsum(flow[i] for i in stages))
                    for stages in ((0, 1), (1,), (0,), ())]
    absolute_precharge = cfg["precharge_bar"] + 1
    gas_L = cfg["gas_volume_L"]
    n = cfg["polytropic_exponent"]
    oil_at_low_L = gas_L * (1 - (absolute_precharge / (cfg["low_bar"] + 1)) ** (1 / n))
    oil_at_high_L = gas_L * (1 - (absolute_precharge / (cfg["high_bar"] + 1)) ** (1 / n))

    def pressure_bar(oil_L):
        if oil_L < 0:
            return None
        return absolute_precharge * (gas_L / (gas_L - oil_L)) ** n - 1

    staged = [(phase, *run["stage_events"][phase]) for phase in ("hold", "unload", "feed", "pilot_reserve")]
    blocks = []
    rows = run["power_steps"]
    rows_per_block = max(1, round(cfg["reservation_window_s"] / run["dt_s"]))
    for index in range(0, len(rows), rows_per_block):
        block = rows[index:index + rows_per_block]
        peak_kW = max(row[5] for row in block)
        stages, load_kW, delivery_L_min = next(
            item for item in combinations if not item[0]
            or peak_kW + item[1] + cfg["reserved_shaft_margin_kW"] <= combined_limit_kW)
        details = []
        elapsed_s = 0.
        for time_s, dt_s, phase, _, *_ in block:
            midpoint_s = time_s + dt_s / 2
            phase = next((name for name, begin_s, end_s in staged if begin_s <= midpoint_s < end_s), phase)
            rate_L_min = rates[min(bisect_right(ends, midpoint_s), len(rates) - 1)]
            charge_after_switch_s = max(0., elapsed_s + dt_s - cfg["valve_response_s"]) - max(
                0., elapsed_s - cfg["valve_response_s"])
            if details and details[-1][0] == phase:
                _, first_s, duration_s, leak_L, shift_debit_L, active_s = details.pop()
            else:
                first_s, duration_s, leak_L, shift_debit_L, active_s = time_s, 0., 0., 0., 0.
            details.append((phase, first_s, duration_s + dt_s, leak_L + dt_s * rate_L_min / 60,
                            shift_debit_L + dt_s * shift_L_min / 60, active_s + charge_after_switch_s))
            elapsed_s += dt_s
        duration_s = fsum(row[1] for row in block)
        blocks.append((duration_s, stages, load_kW, delivery_L_min,
                       fsum(part[3] + part[4] for part in details), details,
                       fsum(row[1] * row[4] for row in block), fsum(row[1] * row[6] for row in block)))

    inventory_L = oil_at_high_L
    previous = ()
    worst_rms_kW = 0.
    minimum_L = inf
    by_phase = {}
    at_minimum = ()
    last_starts = []
    first_below_120 = None
    first_below_precharge = None
    # Update using the (unconstrained) delivered-minus-demanded volume
    # even when the gas vessel would be empty. A negative virtual
    # balance indicates loss of service, so it is not converted to bar.
    exact_states = {}
    repeating_period_cycles = None
    for turn in range(cycles):
        state = (inventory_L, previous)
        if state in exact_states and repeating_period_cycles is None:
            repeating_period_cycles = turn - exact_states[state]
        exact_states[state] = turn
        last_starts.append(inventory_L)
        energy_kW2_s = 0.
        for duration_s, available, load_kW, delivery_L_min, demand_L, steps, base_kJ, base_kW2_s in blocks:
            active = available if oil_at_high_L - inventory_L >= cfg["charge_headroom_L"] else ()
            retained = tuple(i for i in active if i in previous) if cfg.get("independent_unloaders") else ()
            loss_time_s = cfg["valve_response_s"] if active != previous else 0.
            if not active:
                load_kW = delivery_L_min = 0.
            continuing_L_min = fsum(flow[i] for i in retained) if loss_time_s else delivery_L_min
            switched_L_min = delivery_L_min - continuing_L_min
            delivered_L = (duration_s * continuing_L_min + max(0., duration_s - loss_time_s)
                           * switched_L_min) / 60
            limit_L = min(delivered_L, oil_at_high_L - inventory_L + demand_L)
            fraction = limit_L / delivered_L if delivered_L else 0.
            oil_before_block_L = inventory_L
            for phase, time_s, dt_s, leak_L, spread_shift_L, charge_after_switch_s in steps:
                stats = by_phase.setdefault(phase, dict(min_oil_L=inf, delivery_L=0., leak_L=0., shift_L=0.))
                charge_s = charge_after_switch_s if loss_time_s else dt_s
                charge_L = fraction * (dt_s * continuing_L_min + charge_s * switched_L_min) / 60
                debit_L = leak_L + spread_shift_L
                lower_L = inventory_L - debit_L - shift_L
                if lower_L < minimum_L:
                    minimum_L, at_minimum = lower_L, (turn + 1, phase, time_s + dt_s)
                stats["min_oil_L"] = min(stats["min_oil_L"], lower_L)
                if turn == cycles - 1:
                    stats["delivery_L"] += charge_L
                    stats["leak_L"] += leak_L
                    stats["shift_L"] += spread_shift_L
                inventory_L += charge_L - debit_L
            worst_block_L = oil_before_block_L - demand_L - shift_L
            phase, time_s, dt_s, *_ = steps[-1]
            by_phase[phase]["min_oil_L"] = min(by_phase[phase]["min_oil_L"], worst_block_L)
            if worst_block_L < minimum_L:
                minimum_L, at_minimum = worst_block_L, (turn + 1, phase, time_s + dt_s)
            energy_kW2_s += base_kW2_s + 2 * base_kJ * load_kW + duration_s * load_kW**2
            previous = active
        inventory_L -= extra_leak_L
        lower_L = inventory_L - shift_L
        stats = by_phase.setdefault("handover", dict(min_oil_L=inf, delivery_L=0., leak_L=0., shift_L=0.))
        stats["min_oil_L"] = min(stats["min_oil_L"], lower_L)
        if turn == cycles - 1:
            stats["leak_L"] = (extra_leak_L - shift_L_min * handover_s / 60)
            stats["shift_L"] = shift_L_min * handover_s / 60
        if lower_L < minimum_L:
            minimum_L, at_minimum = lower_L, (turn + 1, "handover", run["cycle_s"])
        if minimum_L < oil_at_low_L and first_below_120 is None:
            first_below_120 = at_minimum
        if minimum_L < 0. and first_below_precharge is None:
            first_below_precharge = at_minimum
        rms_kW = tolerance * sqrt((energy_kW2_s + handover_s * combined_limit_kW**2) / cycle_s)
        worst_rms_kW = max(worst_rms_kW, rms_kW)
    for stats in by_phase.values():
        stats["min_bar"] = pressure_bar(stats["min_oil_L"])
        stats["min_margin_to_120_L"] = stats["min_oil_L"] - oil_at_low_L
        stats["net_L"] = stats["delivery_L"] - stats["leak_L"] - stats["shift_L"]
    late_deltas_L = [b - a for a, b in zip(last_starts[-20:], [*last_starts[-19:], inventory_L])]
    persistent_deficit = max(late_deltas_L) < -1e-8 and max(late_deltas_L) - min(late_deltas_L) < 1e-8
    return {"dt_s": run["dt_s"], "cycles_checked": cycles,
            "exact_repeating_period_cycles": repeating_period_cycles,
            "max_rms_kW": worst_rms_kW, "min_bar": pressure_bar(minimum_L),
            "min_inventory_L": minimum_L, "min_inventory_margin_to_120_L": minimum_L - oil_at_low_L,
            "minimum_at": at_minimum, "first_below_120": first_below_120,
            "first_below_precharge": first_below_precharge, "persistent_deficit": persistent_deficit, "by_phase": by_phase, "usable_volume_L": oil_at_high_L - oil_at_low_L,
            "shift_reserve_L": shift_L, "late_inventory_trend_L_cycle": (inventory_L - last_starts[-20]) / 20,
            "P2": "PASS" if minimum_L >= oil_at_low_L and worst_rms_kW <= 30 and not persistent_deficit else "FAIL"}

