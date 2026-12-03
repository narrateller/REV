"""Parallel pump sections on a common constant-speed shaft and supply header."""

from dataclasses import dataclass
from functools import lru_cache
from math import pi

from .drive import DriveStep, linear_value, viscosity_mm2_s


POWER_EPS_KW = 1e-7


@dataclass(frozen=True)
class SectionState:
    fraction: float
    loaded: bool = True
    pending_s: float = 0.


class PumpSection:
    def __init__(self, cfg, rpm, viscosity):
        self.name = cfg["name"]
        self.kind = cfg["control"]
        self.geometric_L_min = cfg["displacement_cm3_rev"] * rpm / 1000
        self.max_bar = min(cfg["max_pressure_bar"], cfg.get("pressure_cutoff_bar", float("inf")))
        self.standby_bar = cfg["standby_bar"]
        self.loss_kW = cfg["zero_stroke_loss_kW"]
        self.power_limit_kW = cfg.get("power_limit_kW", float("inf"))
        self.on_s = cfg.get("onstroke_s", 0.)
        self.off_s = cfg.get("destroke_s", 0.)
        self.unloader = cfg.get("unloader")
        self.maps = tuple((row.get("viscosity_mm2_s", 0.), row["points"]) for row in cfg["efficiency_maps"])
        self.viscosity = viscosity
        self.point = lru_cache(maxsize=8192)(self.point)

    def point(self, pressure_bar):
        """Return full-displacement leakage and pressure-dependent shaft demand."""
        efficiencies = []
        for viscosity, curve in self.maps:
            pressure = min(max(pressure_bar, curve[0][0]), curve[-1][0])
            efficiencies.append((viscosity, *(linear_value(
                pressure, [(row[0], row[column]) for row in curve]) for column in (1, 2))))
        viscosity = min(max(self.viscosity, efficiencies[0][0]), efficiencies[-1][0])
        eta_v, eta_hm = (efficiencies[0][1:] if len(efficiencies) == 1 else
                        tuple(linear_value(viscosity, [(row[0], row[i]) for row in efficiencies]) for i in (1, 2)))
        return (self.geometric_L_min * (1 - eta_v),
                pressure_bar * self.geometric_L_min / (600 * eta_hm))

    def wants_load(self, header_bar, loaded):
        if not self.unloader:
            return True
        threshold = self.unloader["unload_bar" if loaded else "reload_bar"]
        return header_bar < threshold if loaded else header_bar <= threshold

    def sample(self, pressure_bar, fraction):
        leak_L_min, full_kW = self.point(pressure_bar)
        return max(0., self.geometric_L_min * fraction - leak_L_min), self.loss_kW + full_kW * fraction


class PumpSetDrive:
    anticipation = False
    record_power_steps = True

    def __init__(self, cfg, oil, pilot_standby_kW):
        rpm = cfg["motor_rpm"]
        viscosity = viscosity_mm2_s(oil["temperature_C"], oil["viscosity_C_mm2_s"])
        self.sections = tuple(PumpSection(row, rpm, viscosity) for row in cfg["pump_set"])
        self.names = tuple(section.name for section in self.sections)
        self.initial_state = tuple(SectionState(float(section.kind == "fixed")) for section in self.sections)
        self.loss_kW = cfg["coupling_loss_kW"] + pilot_standby_kW
        self.limit_kW = cfg["main_shaft_limit_kW"]
        self.standby_bar = cfg["standby_bar"]
        self.line_limit_L_min = cfg["line_limit_L_min"]
        self.rad_s = rpm * 2 * pi / 60
        self.capacity_L_min = lru_cache(maxsize=8192)(self.capacity_L_min)

    def closure(self, prior, final, step_s):
        errors, tolerances = [], []
        for section, a, b in zip(self.sections, prior, final):
            full_stroke_s = max(section.on_s, section.off_s)
            tolerance = min(1., step_s / full_stroke_s) if full_stroke_s else 0.
            error = abs(a.fraction - b.fraction)
            if a.loaded != b.loaded or abs(a.pending_s - b.pending_s) > 1e-12 or error > tolerance:
                return float("inf"), tolerance
            errors.append(error)
            tolerances.append(tolerance)
        return max(errors), max(tolerances)

    def connected(self, header_bar, loaded):
        return tuple(bool(header_bar and active and header_bar <= section.max_bar + 1e-9)
                     for section, active in zip(self.sections, loaded))

    def targets(self, outlet_bar, connected, requested_L_min):
        points = [section.point(pressure) for section, pressure in zip(self.sections, outlet_bar)]
        goals = [float(section.kind == "fixed") for section in self.sections]
        # Fixed pumps take shaft torque first, even when their delivery is bypassed.
        remaining_kW = self.limit_kW - self.loss_kW - sum(
            section.loss_kW + full_kW * goal
            for section, (_, full_kW), goal in zip(self.sections, points, goals))
        remaining_L_min = requested_L_min - sum(
            max(0., section.geometric_L_min - leak_L_min)
            for section, active, goal, (leak_L_min, _) in zip(self.sections, connected, goals, points)
            if active and goal)
        for index, (section, active, (leak_L_min, full_kW)) in enumerate(zip(self.sections, connected, points)):
            if section.kind == "fixed" or not active or remaining_L_min <= 0. or remaining_kW <= 0.:
                continue
            budget_kW = min(remaining_kW, section.power_limit_kW - section.loss_kW)
            affordable = max(0., budget_kW) / full_kW if full_kW else 1.
            goal = min(1., (remaining_L_min + leak_L_min) / section.geometric_L_min, affordable)
            if goal * section.geometric_L_min > leak_L_min:
                goals[index] = goal
                remaining_kW -= goal * full_kW
                remaining_L_min -= goal * section.geometric_L_min - leak_L_min
        return goals, remaining_kW

    def outlet_pressures(self, header_bar, connected):
        return tuple(header_bar if active else section.standby_bar
                     for section, active in zip(self.sections, connected))

    def fixed_pressure_available(self, header_bar):
        return all(header_bar <= section.max_bar + 1e-9 or section.unloader
                   for section in self.sections if section.kind == "fixed")

    def capacity_L_min(self, pressure_bar):
        if not self.fixed_pressure_available(pressure_bar):
            return 0.
        connected = self.connected(pressure_bar, (s.wants_load(pressure_bar, True) for s in self.sections))
        outlet_bar = self.outlet_pressures(pressure_bar, connected)
        goals, remaining_kW = self.targets(outlet_bar, connected, float("inf"))
        if remaining_kW < -1e-9:
            return 0.
        return min(self.line_limit_L_min, sum(
            section.sample(pressure, goal)[0]
            for section, pressure, goal, active in zip(self.sections, outlet_bar, goals, connected) if active))

    def step(self, previous, header_bar, requested_L_min, step_s, *, restart_L_min_s=None):
        # After a pressure-entry interruption, an inertial load starts again
        # from rest. The caller supplies its ramp in flow units.
        requested_L_min = min(requested_L_min, self.line_limit_L_min)
        remaining_s = step_s
        state = previous
        energy_kJ = square_kW2_s = bypass_kJ = useful_L_s_min = bypass_L_s_min = 0.
        peak_kW = 0.
        locked = False
        blocked_s = 0.
        restarted_s = 0.
        section_steps = []
        while remaining_s > 1e-14:
            targets = tuple(s.wants_load(header_bar, x.loaded) for s, x in zip(self.sections, state))
            timers_s = tuple(
                max(0., s.unloader["reload_delay_s" if goal else "unload_delay_s"] - x.pending_s)
                if goal != x.loaded else 0.
                for s, x, goal in zip(self.sections, state, targets))
            interval_s = min((remaining_s, *(t for t in timers_s if t > 1e-14)))
            loaded = tuple(x.loaded if t > 1e-14 else goal for x, goal, t in zip(state, targets, timers_s))
            waiting = tuple(active and not goal and header_bar > 0. for active, goal in zip(loaded, targets))
            connected = self.connected(header_bar, loaded)
            outlet_bar = self.outlet_pressures(header_bar, connected)
            goals, headroom_kW = self.targets(outlet_bar, connected, requested_L_min)
            trigger_bar = min((s.unloader["unload_bar"] for s, wait in zip(self.sections, waiting) if wait),
                              default=0.)
            admitted = not any(waiting) and self.fixed_pressure_available(header_bar) and headroom_kW >= -1e-9
            if admitted:
                points = tuple(s.point(p)[1] for s, p in zip(self.sections, outlet_bar))
                base_kW = self.loss_kW + sum(s.loss_kW for s in self.sections)
                ramps = self.ramps(state, goals)
                start_kW = base_kW + sum(kW * self.fraction_at(ramp, 0.) for kW, ramp in zip(points, ramps))
                if start_kW > self.limit_kW + POWER_EPS_KW:
                    goals = [min(goal, x.fraction) for goal, x in zip(goals, state)]
                    ramps = self.ramps(state, goals)
                    start_kW = base_kW + sum(kW * self.fraction_at(ramp, 0.) for kW, ramp in zip(points, ramps))
                    admitted = start_kW <= self.limit_kW + POWER_EPS_KW
                    if admitted:
                        # An instantaneous increase would overlap a decrease.
                        interval_s = min((interval_s, *(t for _, _, t in ramps if t > 1e-14)))
                    else:
                        # Reopen at the actual torque crossing, on this step.
                        interval_s = self.power_crossing_s(ramps, points, start_kW, interval_s, decreasing=True)
                elif any(a != b for a, b, _ in ramps):
                    safe_s = self.power_crossing_s(ramps, points, start_kW, interval_s, decreasing=False)
                    if safe_s > 1e-14:
                        interval_s = safe_s
                    else:
                        # At the limit, defer increases until a decreasing
                        # section reaches its target.
                        goals = [min(goal, x.fraction) for goal, x in zip(goals, state)]
                        reducing = self.ramps(state, goals)
                        interval_s = min((interval_s, *(t for _, _, t in reducing if t > 1e-14)))
            if not admitted:
                locked = True
                blocked_s += interval_s
                # Until the LP check closes, the unloading path limits the
                # common pump outlet and the consumer remains isolated.
                outlet_bar = tuple(max(s.standby_bar, trigger_bar) if active or wait else s.standby_bar
                                   for s, active, wait in zip(self.sections, connected, waiting))
                connected = (False,) * len(self.sections)

            ramps = self.ramps(state, goals)
            edges_s = {0., interval_s}
            if admitted and locked and restart_L_min_s is not None and restart_L_min_s > 0.:
                capped_s = requested_L_min / restart_L_min_s - restarted_s
                if 0. < capped_s < interval_s:
                    edges_s.add(capped_s)
            for s, pressure, (start, goal, ramp_s) in zip(self.sections, outlet_bar, ramps):
                if 0. < ramp_s < interval_s:
                    edges_s.add(ramp_s)
                leak_fraction = s.point(pressure)[0] / s.geometric_L_min
                if min(start, goal) < leak_fraction < max(start, goal):
                    cross_s = ramp_s * (leak_fraction - start) / (goal - start)
                    if 0. < cross_s < interval_s:
                        edges_s.add(cross_s)
            edges_s = sorted(edges_s)
            for a_s, b_s in zip(edges_s, edges_s[1:]):
                points = [tuple(s.sample(p, self.fraction_at(ramp, time_s))
                                for s, p, ramp in zip(self.sections, outlet_bar, ramps)) for time_s in (a_s, b_s)]
                dt_s = b_s - a_s
                power = [self.loss_kW + sum(kW for _, kW in row) for row in points]
                raw_L_min = [sum(q for (q, _), active in zip(row, connected) if active) for row in points]
                if admitted and locked and restart_L_min_s is not None:
                    demand = [min(requested_L_min, restart_L_min_s * (restarted_s + t)) for t in (a_s, b_s)]
                    mean_useful = sum(min(q, d) for q, d in zip(raw_L_min, demand)) / 2
                    low, high = sorted(q - d for q, d in zip(raw_L_min, demand))
                    if low < 0. < high:
                        mean_useful = sum(demand) / 2 - low**2 / (2 * (high - low))
                else:
                    mean_useful = sum(min(q, requested_L_min) for q in raw_L_min) / 2
                    low, high = sorted(raw_L_min)
                    if low < requested_L_min < high:
                        drained = requested_L_min - low
                        mean_useful = requested_L_min - drained**2 / (2 * (high - low))
                useful_L_s_min += dt_s * mean_useful
                energy_kJ += dt_s * sum(power) / 2
                square_kW2_s += dt_s * (power[0]**2 + power[0] * power[1] + power[1]**2) / 3
                peak_kW = max(peak_kW, *power)
                mean_flows = [(a[0] + b[0]) / 2 for a, b in zip(*points)]
                bypass_L_s_min += dt_s * (sum(mean_flows) - mean_useful)
                bypass_kJ += dt_s * (sum(p * q for p, q in zip(outlet_bar, mean_flows))
                                     - header_bar * mean_useful) / 600
                section_steps.append((dt_s, tuple(
                    (p, max(a[0], b[0]), max(a[1], b[1]) * 1000 / self.rad_s, max(a[1], b[1]))
                    for p, a, b in zip(outlet_bar, *points))))
            state = tuple(SectionState(
                self.fraction_at(ramp, interval_s),
                goal if timer <= interval_s + 1e-14 else active,
                x.pending_s + interval_s if timer > interval_s + 1e-14 else 0.)
                for ramp, goal, timer, active, x in zip(ramps, targets, timers_s, loaded, state))
            remaining_s -= interval_s
            restarted_s = restarted_s + interval_s if admitted else 0.
        return DriveStep(state, header_bar if useful_L_s_min or not locked else 0.,
                         useful_L_s_min / step_s, energy_kJ / step_s, peak_kW, square_kW2_s / step_s,
                         bypass_kJ / step_s, bypass_L_s_min / step_s, max(x.fraction for x in previous + state),
                         interlocked=locked, sections=tuple(section_steps), blocked_s=blocked_s)

    def ramps(self, state, goals):
        return tuple((x.fraction, goal, abs(goal - x.fraction) * (s.on_s if goal > x.fraction else s.off_s))
                     for s, x, goal in zip(self.sections, state, goals))

    def power_crossing_s(self, ramps, points, start_kW, interval_s, *, decreasing):
        """Find the first crossing on piecewise linear displacement ramps."""
        limit_kW = self.limit_kW + POWER_EPS_KW
        start_s = 0.
        for stop_s in sorted({min(t, interval_s) for _, _, t in ramps if t > 0.} | {interval_s}):
            stop_kW = start_kW + sum(
                kW * (self.fraction_at(ramp, stop_s) - self.fraction_at(ramp, start_s))
                for kW, ramp in zip(points, ramps))
            if (stop_kW <= limit_kW if decreasing else stop_kW > limit_kW):
                return start_s + (stop_s - start_s) * (limit_kW - start_kW) / (stop_kW - start_kW)
            start_s, start_kW = stop_s, stop_kW
        return interval_s

    @staticmethod
    def fraction_at(ramp, elapsed_s):
        start, goal, ramp_s = ramp
        return goal if elapsed_s >= ramp_s else start + (goal - start) * elapsed_s / ramp_s
