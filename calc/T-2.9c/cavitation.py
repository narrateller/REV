"""ZSF.A rarefaction and reflection with the TF gas compliance."""

from math import log10, pi

from transient import BAR_PA, line_response, wave_speed


def intake_screen(model, length_m, flow_L_min):
    """Replay the inherited T-2.9b pressure allowance on the physical tube."""
    oil, tank, valves = model["oil"], model["tank"], model["valves"]
    pipe = valves["fill_pipe"]
    bore_m = pipe["cap_ID_mm"] / 1000
    density = oil["density_kg_m3"]
    velocity_m_s = flow_L_min / 60_000 / (pi * bore_m**2 / 4)
    boost_bar = tank["gauge_bar"] - tank["band_bar"]
    static_bar = density * 9.81 * pipe["static_head_m"] / BAR_PA
    accel_bar = (density * model["mechanics"]["crosshead_accel_m_s2"] * length_m *
                 (.280 / bore_m)**2 / BAR_PA)
    valve_intercept_bar = valves["zsf_curve_L_min_bar"][0][1]
    reference_L_min, reference_bar = valves["zsf_curve_L_min_bar"][1]
    dynamic_bar = (reference_bar - valve_intercept_bar) * flow_L_min / reference_L_min
    anchors = [(log10(temperature + 273.15), log10(log10(viscosity + .7)))
               for temperature, viscosity in oil["viscosity_C_mm2_s"]]
    (x0, y0), (x1, y1) = anchors
    rows = []
    for temperature_C in (30, 50, 55):
        weight = (log10(temperature_C + 273.15) - x0) / (x1 - x0)
        viscosity_mm2_s = 10**(10**(y0 + weight * (y1 - y0))) - .7
        reynolds = velocity_m_s * bore_m / (viscosity_mm2_s * 1e-6)
        darcy = max(pipe["darcy_factor"], 64 / reynolds)
        pipe_bar = ((pipe["local_K"] + darcy * length_m / bore_m) *
                    density * velocity_m_s**2 / (2 * BAR_PA))
        port_bar = tank["ambient_bar"] + boost_bar + static_bar - pipe_bar - accel_bar
        valve_bar = valve_intercept_bar + dynamic_bar * max(1., viscosity_mm2_s / 46)
        rows.append({"temperature_C": temperature_C, "viscosity_mm2_s": viscosity_mm2_s,
                     "port_A_abs_bar": port_bar, "chamber_A_abs_bar": port_bar - valve_bar})
    return rows


def port_a_envelope(model, length_m, flow_L_min, duration_s, profile, cells):
    oil = model["oil"]
    tank = model["tank"]
    pipe = model["valves"]["fill_pipe"]
    bore_m = pipe["cap_ID_mm"] / 1000
    density_kg_m3 = oil["density_kg_m3"]
    acoustic_m_s = wave_speed(density_kg_m3, oil["bulk_modulus_Pa"], bore_m, .004)
    flow_m3_s = flow_L_min / 60_000
    velocity_m_s = flow_m3_s / (pi * bore_m**2 / 4)
    head_bar = density_kg_m3 * 9.81 * pipe["static_head_m"] / BAR_PA
    # Take no steady line loss credit for the minimum. Add initial full
    # flow loss to the computed peak as a conservative pressure offset.
    full_flow_loss_bar = ((pipe["local_K"] + pipe["darcy_factor"] * length_m / bore_m)
                          * density_kg_m3 * velocity_m_s**2 / (2 * BAR_PA))
    gas_m3 = (tank["gross_L"] - tank["oil_L"]) / 1000
    ambient_bar = tank["ambient_bar"]
    makeup_fraction = 1 - (200 / 280)**2  # CYM Ø280/200, T-2.9b
    rows = [
        line_response(
            length_m, bore_m, acoustic_m_s, density_kg_m3, -flow_m3_s,
            profile, duration_s, (ambient_bar + gauge_bar) * BAR_PA, cells,
            gas_m3=gas_m3, makeup_fraction=share,
        )
        for gauge_bar in (tank["gauge_bar"] - tank["band_bar"],
                          tank["gauge_bar"] + tank["band_bar"])
        for share in (0., makeup_fraction)
    ]
    return {
        "min_abs_portA_bar": min(row["port_min_abs_bar"] for row in rows) + head_bar,
        "surge_portA_bar": (max(row["port_max_abs_bar"] for row in rows)
                            - ambient_bar + head_bar + full_flow_loss_bar),
        "surge_TF_bar": max(row["far_max_abs_bar"] for row in rows) - ambient_bar,
    }
