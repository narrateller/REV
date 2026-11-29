"""Lossless method of characteristics with a prescribed valve-flow boundary."""

from math import ceil, pi


BAR_PA = 100_000


def wave_speed(density_kg_m3, bulk_Pa, bore_m, wall_m, steel_Pa=210e9):
    return (density_kg_m3 * (1 / bulk_Pa + bore_m / (steel_Pa * wall_m))) ** -0.5


def line_response(length_m, bore_m, wave_m_s, density_kg_m3, flow_m3_s,
                  flow_fraction, duration_s, start_Pa, cells,
                  gas_m3=None, makeup_fraction=0.0, initial_fraction=1.0, friction=None):
    """Adapt T-2.9b transient.stop to a supplied flow profile.

    Positive flow is toward the valve. A gas boundary models TF. Without
    gas, the far pressure is prescribed for an illustrative B-side case.
    """
    dt_s = length_m / (cells * wave_m_s)
    impedance = density_kg_m3 * wave_m_s / (pi * bore_m**2 / 4)
    gas_initial_m3 = gas_m3
    initial_m3_s = flow_m3_s * initial_fraction
    left_incoming_Pa = [start_Pa + impedance * initial_m3_s] * cells
    right_incoming_Pa = [start_Pa - impedance * initial_m3_s] * cells
    port_min_Pa = port_max_Pa = far_max_Pa = start_Pa
    end_s = duration_s + 8 * length_m / wave_m_s
    for step in range(1, ceil(end_s / dt_s) + 1):
        outlet_m3_s = flow_m3_s * flow_fraction(step * dt_s)
        port_Pa = left_incoming_Pa[-1] - impedance * outlet_m3_s
        far_Pa = start_Pa
        if gas_m3 is not None:
            far_Pa *= (gas_initial_m3 / gas_m3)**1.4
            tank_flow_m3_s = (far_Pa - right_incoming_Pa[0]) / impedance
            gas_m3 += (tank_flow_m3_s - makeup_fraction * outlet_m3_s) * dt_s
        # Each P ± ZQ characteristic propagates exactly one cell per step.
        left_incoming_Pa = [2 * far_Pa - right_incoming_Pa[0], *left_incoming_Pa[:-1]]
        right_incoming_Pa = [*right_incoming_Pa[1:], port_Pa - impedance * outlet_m3_s]
        local_Pa = port_Pa + (friction(outlet_m3_s) if friction else 0.0)
        port_min_Pa = min(port_min_Pa, local_Pa)
        port_max_Pa = max(port_max_Pa, local_Pa)
        far_max_Pa = max(far_max_Pa, far_Pa)
    return {
        "port_min_abs_bar": port_min_Pa / BAR_PA,
        "port_max_abs_bar": port_max_Pa / BAR_PA,
        "far_max_abs_bar": far_max_Pa / BAR_PA,
    }
