"""Independent chamber ODE and bounds for a fixed pressure-switched second branch."""

from bisect import bisect_right
from dataclasses import dataclass
from math import hypot, inf, sqrt


@dataclass(frozen=True)
class Chamber:
    start_bar: float
    back_bar: float
    entry_bar: float
    guard_bar: float
    compliance_mL_bar: float

    def head(self, pressure_bar):
        return sqrt(max(0., pressure_bar - self.back_bar))


def series(*conductances):
    return 1 / hypot(*(1 / value for value in conductances))


def nameplate_conductance_L_min_sqrt_bar(flow_L_min, drop_bar):
    return flow_L_min / sqrt(drop_bar)


@dataclass(frozen=True)
class Path:
    orifice_L_min_sqrt_bar: float
    valve_L_min_sqrt_bar: float

    def conductance(self, valve_fraction=1.):
        if not valve_fraction:
            return 0.
        return series(self.orifice_L_min_sqrt_bar, self.valve_L_min_sqrt_bar * valve_fraction)


@dataclass(frozen=True)
class Network:
    primary: Path
    return_L_min_sqrt_bar: float
    secondary: Path | None = None

    def flows(self, head_sqrt_bar, fraction):
        first = self.primary.conductance()
        second = self.secondary.conductance(fraction) if self.secondary else 0.
        # The two valve/orifice branches see one pressure at the common TRF junction.
        total = series(first + second, self.return_L_min_sqrt_bar) * head_sqrt_bar
        return total * first / (first + second), total * second / (first + second)

    def conductance(self, fraction):
        return sum(self.flows(1., fraction))


def command_time_ms(chamber, network, switch_bar):
    if switch_bar is None:
        return inf
    roots = chamber.head(chamber.start_bar) - chamber.head(switch_bar)
    return max(0., 120 * chamber.compliance_mL_bar * roots / network.conductance(0.))


def step_target_ms(chamber, network, switch_bar, delay_ms, target_bar):
    """Closed form with an abrupt full stroke after the specified latency."""
    before = network.conductance(0.)
    after = network.conductance(1.)
    scale = 120 * chamber.compliance_mL_bar
    start = chamber.head(chamber.start_bar)
    target = chamber.head(target_bar)
    active = max(target, start - (command_time_ms(chamber, network, switch_bar) + delay_ms) * before / scale)
    return scale * ((start - active) / before + (active - target) / after)


def optimal_step_bound(chamber, start_flow_L_min, full_flow_ceiling_L_min, delay_ms):
    """Optimize over all positive second-branch conductances with a common p_sw.

    Enforce the full-flow ceiling already at p_sw, so an earlier-than-typical
    valve cannot exceed it. The first branch is given the maximum initial
    flow and zero manufacturing tolerance. The second has no Qmax or volume.
    """
    start = chamber.head(chamber.start_bar)
    target = chamber.head(chamber.entry_bar)
    scale = 120 * chamber.compliance_mL_bar * start / start_flow_L_min
    root_limit = full_flow_ceiling_L_min * start / start_flow_L_min
    ratio = min(1., (1 + (target + delay_ms / scale) / root_limit) / 2)
    switch_root = root_limit * ratio
    savings_ms = (1 - ratio) * max(0., scale * (switch_root - target) - delay_ms)
    return dict(t_entry_ms=scale * (start - target) - savings_ms,
                p_sw_bar=chamber.back_bar + switch_root**2,
                primary_to_total_conductance_ratio=ratio)


def integrate(chamber, network, switch_bar=None, delay_ms=0., rise_ms=0., dt_ms=.025):
    """Integrate pressure directly with RK4 and split the grid at valve events."""
    command_ms = command_time_ms(chamber, network, switch_bar)
    opens_ms = command_ms + delay_ms
    full_ms = opens_ms + rise_ms
    scale = 60 * chamber.compliance_mL_bar

    def stroke(time_ms):
        if time_ms < opens_ms:
            return 0.
        if time_ms >= full_ms:
            return 1.
        return (time_ms - opens_ms) / rise_ms

    def source(pressure_bar, fraction):
        return network.flows(chamber.head(pressure_bar), fraction)

    time_ms, pressure_bar = 0., chamber.start_bar
    trace = [(time_ms, pressure_bar, *source(pressure_bar, stroke(time_ms)))]
    targets = {"guard": chamber.guard_bar, "entry": chamber.entry_bar}
    crossings = {}
    while pressure_bar > chamber.entry_bar:
        end_ms = min((time_ms + dt_ms, *(event for event in (command_ms, opens_ms, full_ms) if event > time_ms)))
        step_ms = end_ms - time_ms
        fractions = (stroke(time_ms), stroke((time_ms + end_ms) / 2),
                     stroke(time_ms) if not rise_ms and end_ms == opens_ms else stroke(end_ms))
        k1 = -sum(source(pressure_bar, fractions[0])) / scale
        k2 = -sum(source(pressure_bar + step_ms / 2 * k1, fractions[1])) / scale
        k3 = -sum(source(pressure_bar + step_ms / 2 * k2, fractions[1])) / scale
        k4 = -sum(source(pressure_bar + step_ms * k3, fractions[2])) / scale
        end_bar = pressure_bar + step_ms / 6 * (k1 + 2 * k2 + 2 * k3 + k4)
        for name, target in targets.items():
            if name not in crossings and end_bar <= target:
                crossings[name] = time_ms + step_ms * (pressure_bar - target) / (pressure_bar - end_bar)
        trace.append((end_ms, end_bar, *source(end_bar, stroke(end_ms))))
        time_ms, pressure_bar = end_ms, end_bar
    return crossings, trace


def trace_value(trace, time_ms, column):
    index = bisect_right(trace, time_ms, key=lambda row: row[0])
    if index == 0:
        return trace[0][column]
    if index == len(trace):
        return trace[-1][column]
    left, right = trace[index - 1:index + 1]
    return left[column] + (right[column] - left[column]) * (time_ms - left[0]) / (right[0] - left[0])
