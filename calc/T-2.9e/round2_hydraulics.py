"""Pressure decay, TRF pressure and cavitation screening for a single OR8."""

from copy import deepcopy
from math import pi

from round2_cycle import read_yaml
from cycle_model.decompression import pressure_decay
from decompression import Chamber, integrate
from hydraulic_screen import Hydraulics


def path_from(circuit):
    orifice = circuit["elements"]["OR8"]
    md = circuit["elements"]["MD"]
    trf = circuit["lines"]["TRF"]
    return [
        {"kind": "orifice", "d_mm": round(orifice["DN_mm"] - orifice["d_tol_mm"]["minus"], 6),
         "cd": orifice["Cd"]},
        {"kind": "rated", "Q_L_min": md["catalog_flow_at_5bar_L_min"], "dp_bar": md["catalog_dp_bar"],
         "Q_max_L_min": md["Q_limit_pending_confirmation_L_min"]},
        {"kind": "rated", "Q_L_min": trf["Q_L_min"], "dp_bar": trf["resistance_point_bar"]},
    ]


def candidate_model(base, nominal_mm, data, circuit):
    draft = deepcopy(circuit)
    orifice = draft["elements"]["OR8"]
    orifice.update(DN_mm=nominal_mm, d_tol_mm=data["orifice"]["tolerance_mm"],
                   Cd=data["orifice"]["Cd"], size=f"Ø{nominal_mm:g} мм")
    md = draft["elements"]["MD"]
    md_source = data["drain"]["MD.A"]
    assert md["catalog_flow_at_5bar_L_min"] == md_source["rated_flow_L_min"]
    md.update(catalog_dp_bar=md_source["rated_drop_bar"],
              Q_limit_pending_confirmation_L_min=md_source["rated_flow_L_min"])
    trf = draft["lines"]["TRF"]
    trf["resistance_point_bar"] = data["drain"]["TRF"]["loss_point_bar"]
    assert trf["Q_L_min"] == data["drain"]["TRF"]["loss_point_L_min"]
    result = deepcopy(base["cycle_model"]["decompression"])
    # The schema source label stays T-2.9c (the inherited hydraulic model).
    result["path"] = path_from(draft)
    return draft, result


def trace_screen(cfg, initial_release, volume_L, base_volume_L, hyd, diameter_mm):
    """Use the press envelope, analytic gate and an independent pressure RK4."""
    oil = hyd.oil
    cap_volume_L = initial_release["cap_volume_L"] - base_volume_L + volume_L
    gate_cfg = deepcopy(cfg)
    gate_cfg["path"][0]["d_mm"] = diameter_mm
    row = pressure_decay(gate_cfg, density_kg_m3=oil["density_kg_m3"],
                         cap_volume_m3=cap_volume_L / 1000, bulk_modulus_Pa=oil["bulk_modulus_Pa"],
                         p_start_bar=initial_release["p_start_bar"])
    chamber = Chamber(row["p_start_bar"], row["discharge_backpressure_bar"], row["eject_entry_bar"],
                      row["release_guard_bar"], row["compliance_mL_bar"])
    network = hyd.network(diameter_mm)
    integrated, trace = integrate(chamber, network)
    for event, field in (("entry", "t_to_eject_entry_s"), ("guard", "t_to_release_guard_s")):
        analytic_ms = row[field] * 1000
        deviation = abs(integrated[event] / analytic_ms - 1)
        assert deviation <= .01
        row[f"t_{event}_ms"] = analytic_ms
        row[f"rk4_{event}_ms"] = integrated[event]
        row[f"error_{event}_pct"] = 100 * deviation
    assert abs(row["Q_peak_L_min"] - max(point[2] for point in trace)) < 1e-8
    return row, chamber, network, trace


def transient_screen(trace_case, hyd, vapour_abs_bar):
    row, chamber, network, trace = trace_case
    response = hyd.return_screen(chamber, trace)
    q_peak = row["Q_peak_L_min"]
    md_conductance = network.primary.valve_L_min_sqrt_bar
    md_drop_bar = (q_peak / md_conductance)**2
    orifice_g = network.primary.orifice_L_min_sqrt_bar
    ret_g = network.return_L_min_sqrt_bar
    drop_orifice_bar = (q_peak / orifice_g)**2
    trf_peak_bar = max(point["peak_TRF_gauge_bar"] for point in response)
    trf_min_abs_bar = min(point["min_bulk_abs_bar"] for point in response)
    recovered_initial_abs_bar = hyd.ambient_bar + chamber.back_bar + (q_peak / ret_g)**2
    recovered_minimum_abs_bar = hyd.ambient_bar + chamber.back_bar + (trace[-1][2] / ret_g)**2
    # Comparison screen at the same p0, and a pessimistic estimate that
    # combines extrema of the unsteady pressure and orifice drop.
    sigma = (recovered_initial_abs_bar - vapour_abs_bar) / drop_orifice_bar
    sigma_lower_bound = (trf_min_abs_bar - vapour_abs_bar) / drop_orifice_bar
    assert row["eject_entry_bar"] + hyd.ambient_bar > vapour_abs_bar
    return {
        "return_MOC": response,
        "peak_TRF_bar": trf_peak_bar,
        "minimum_TRF_abs_bar": trf_min_abs_bar,
        "minimum_cap_abs_bar": row["eject_entry_bar"] + hyd.ambient_bar,
        "minimum_recovered_abs_bar": recovered_minimum_abs_bar,
        "initial_recovered_abs_bar": recovered_initial_abs_bar,
        "drop_orifice_bar": drop_orifice_bar,
        "drop_MD_bar": md_drop_bar,
        "sigma": sigma,
        "sigma_lower_bound": sigma_lower_bound,
        "MD_A_steady_peak_bar": row["p_start_bar"] - md_drop_bar,
        "MD_A_quasisteady_upper_bar": row["p_start_bar"],
    }


def study_diameters(base, circuit, sources, volume_cases, initial_release):
    data = sources["round_2"]
    catalogue = read_yaml(sources["catalogues"]["rexroth_2wrce"]["path"])["catalogs"]["rexroth_2wrce"]
    hyd = Hydraulics(base, circuit, sources["screen"], catalogue)
    assert catalogue["iso_response_ms_by_ng"][32] == data["drain"]["MD.A"]["opening_front"]["typical_ms"]
    base_volume_L = base["cycle_model"]["oil"]["cap_dead_L"]
    tolerance = data["orifice"]["tolerance_mm"]
    vapour_abs_bar = data["vapour_pressure_screen"]["upper_abs_bar"]
    trials = {}
    for diameter_mm in data["orifice"]["nominal_candidates_mm"]:
        draft, config = candidate_model(base, diameter_mm, data, circuit)
        lower_mm = round(diameter_mm - tolerance["minus"], 6)
        upper_mm = round(diameter_mm + tolerance["plus"], 6)
        low = {label: trace_screen(config, initial_release, volume_L, base_volume_L, hyd, lower_mm)[0]
               for label, volume_L in volume_cases.items()}
        high = {label: trace_screen(config, initial_release, volume_cases[label], base_volume_L, hyd, upper_mm)
                for label in ("0.8", "3.816")}
        transient = transient_screen(high["3.816"], hyd, vapour_abs_bar)
        cover = high["3.816"][0]
        trials[diameter_mm] = {
            "timing": low,
            "upper_tolerance": {label: row[0] for label, row in high.items()},
            "transient": transient,
            "timing_shock_flow_pass": low["3.816"]["t_entry_ms"] <= 130
            and cover["max_dp_dt_bar_ms"] <= 4.40
            and cover["Q_peak_L_min"] <= draft["elements"]["MD"]["Q_limit_pending_confirmation_L_min"],
        }
    reference_cfg = base["cycle_model"]["decompression"]
    reference_trace = trace_screen(reference_cfg, initial_release, volume_cases["3.816"],
                                   base_volume_L, hyd, reference_cfg["path"][0]["d_mm"])
    reference = transient_screen(reference_trace, hyd, vapour_abs_bar)
    return trials, reference


def drain_inventory(circuit, source, transient, peak_flow_L_min, density_kg_m3):
    def connected(net):
        return sorted(f"{unit}.{port}" for unit, element in circuit["elements"].items()
                      for port, connection in element["ports"].items() if connection == net)

    md_net = circuit["elements"]["MD"]["ports"]["A"]
    return_net = circuit["elements"]["OR8"]["ports"]["T"]
    md_ports, return_ports = connected(md_net), connected(return_net)
    assert md_ports == ["MD.A", "OR8.A"], md_ports
    assert {"OR8.T", "T0.E"} <= set(return_ports), return_ports
    assert all(port.split(".")[0] not in {"F2", "GL"} for port in return_ports)
    peak_bar = transient["peak_TRF_bar"]
    cc = source["TRF"]["wall_scenario"]
    r_outer_mm = cc["od_mm"] / 2
    r_inner_mm = r_outer_mm - cc["assumed_minimum_wall_mm"]
    radius_ratio = r_outer_mm**2 / (r_outer_mm**2 - r_inner_mm**2)
    # Closed-end cylinder, inner-surface von Mises from Lamé stresses.
    equiv_MPa = peak_bar / 10 * 3**.5 * radius_ratio
    yield_bar = cc["indicative_yield_MPa"] * 10 / (3**.5 * radius_ratio)
    reference_port = circuit["elements"]["T0"]["port_rated_bar"]["E"]
    assert reference_port == source["T0.E"]["pressure_bar"]
    def rating(peak, nominal, evidence):
        return {"peak_bar": peak, "nominal_bar": nominal, "source": evidence,
                "within_nominal": None if nominal is None else peak <= nominal}
    velocity_m_s = peak_flow_L_min / 60_000 / (pi / 4 * (circuit["lines"][md_net]["DN_mm"] / 1000)**2)
    elements = {
        "MD.A": rating(transient["MD_A_quasisteady_upper_bar"], source["MD.A"]["pressure_bar"],
                       source["MD.A"]["document"] + " (верхняя оценка стационарной модели)"),
        "D1 / OR8.A": rating(transient["MD_A_quasisteady_upper_bar"], circuit["lines"][md_net]["p_design_bar"],
                             "Проект T-2.9c. Номинал D1, геометрия и присоединения подлежат уточнению."),
        "OR8.T": rating(peak_bar, circuit["elements"]["OR8"]["p_rated_bar"], "Проект T-2.9c, корпус OR8"),
        "TRF, труба": rating(peak_bar, circuit["lines"][return_net]["p_design_bar"],
                             "Проект T-2.9c. Расчёт прочности ниже условный, по аналогу 108×4."),
        "TRF, фитинги и уплотнения": rating(peak_bar, None, source["TRF"]["fittings_and_seals"]["request"]),
        "D1, присоединения и уплотнения": rating(transient["MD_A_quasisteady_upper_bar"], None,
                                                source["TRF"]["fittings_and_seals"]["request"]),
        "T0.E, патрубок и диффузор": rating(peak_bar, reference_port, source["T0.E"]["basis"]),
        "T0.E, сварной ввод": rating(peak_bar, None, source["T0.E"]["request"]),
        "T0, граница у свободного уровня": rating(0., circuit["elements"]["T0"]["p_rated_bar"],
                                                  "Вентилируемый бак. 0 бар изб. у свободного уровня."),
    }
    # Any component sharing the TRF net is exposed even with its valve shut.
    for port in set(return_ports) - {"OR8.T", "T0.E"}:
        excerpt = source[port]
        elements[port] = rating(peak_bar, excerpt["pressure_bar"], excerpt["document"] + ". " + excerpt["request"])
    return {
        "elements": elements, "D1_connected": md_ports, "TRF_connected": return_ports,
        "F2_ports": circuit["elements"]["F2"]["ports"], "GL_ports": circuit["elements"]["GL"]["ports"],
        "D1_peak_velocity_m_s_at_nominal_DN": velocity_m_s,
        "D1_inherited_design_flow_L_min": circuit["lines"][md_net]["Q_L_min"],
        "D1_velocity_head_bar": density_kg_m3 * velocity_m_s**2 / 200_000,
        "static_strength_scenario": {
            "source": cc["basis"], "standard": cc["standard"], "von_mises_peak_MPa": equiv_MPa,
            "factor_to_yield": yield_bar / peak_bar,
            "allowable_bar": yield_bar / cc["required_static_factor"],
            "end_force_N": peak_bar * 1e5 * pi * (r_inner_mm / 1000)**2,
        },
        "peak_scope": "Envelope at TRF inlet used for downline screening. Tee geometry and local reflections unknown.",
    }
