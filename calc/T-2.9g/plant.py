"""Mounting envelopes, bath storage, gravity flow and station ledger."""
from copy import deepcopy
from math import fsum, hypot, pi, sqrt

from diagnostics.trf_model import viscosity_m2_s
from round2_cycle import read_yaml


def annulus_m2(outer_mm, inner_mm):
    return pi / 4 * (outer_mm**2 - inner_mm**2) / 1e6


def layout(sources):
    refs, g = sources["references"], sources["geometry"]
    station = read_yaml(refs["station"])
    frame = read_yaml(refs["frame"])["interfaces"]["layout"]
    cover = read_yaml(refs["cover"])["cover"]
    t0 = station["reservoirs"]["T0"]
    x_mm, y_mm, height_mm = t0["tank_dims_mm"]
    t0_min_relative_mm = t0["low_trip_L"] * 1e6 / (x_mm * y_mm)
    # Use the roof as an upper bound even if internals displace oil.
    t0_max_relative_mm = height_mm
    t0_bottom_mm = g["T0_assumed_bottom_z_mm"]
    bd_bottom_mm = g["BD_assumed_bottom_z_mm"]
    drain_drop_mm = g["drain_sloping_length_m"] * 1000 * g["drain_pitch"] / hypot(1, g["drain_pitch"])
    terminal_z_mm = t0_bottom_mm + g["T0_delivery_top_above_bottom_mm"]
    drain_tail_m = (bd_bottom_mm - drain_drop_mm - terminal_z_mm) / 1000
    cup_mouth_z_mm = (bd_bottom_mm + g["cup_bottom_above_floor_mm"] +
                      g["cup_retained_depth_mm"] - g["diffuser_min_head_mm"])
    return {
        "verified_relative_geometry": {
            "frame_upper_height_mm": frame["frame_height_with_feet_upper_mm"],
            "rear_cover_projection_from_mount_mm":
                read_yaml(refs["cover"])["integration"]["rear_cylinder_projection_to_mount_mm"],
            "cover_OD_mm": cover["OD_mm"],
            "T0_outer_dimensions_mm": t0["tank_dims_mm"],
            "T0_nominal_level_flat_mm": t0["nominal_oil_L"] * 1e6 / (x_mm * y_mm),
            "T0_high_trip_level_flat_mm": t0["high_trip_L"] * 1e6 / (x_mm * y_mm),
            "T0_min_level_lower_bound_mm": t0_min_relative_mm,
            "T0_max_level_upper_bound_mm": t0_max_relative_mm,
        },
        "assumed_floor_datum": {
            "GC_axis_z_mm": g["GC_axis_assumed_z_mm"],
            "cover_crown_z_mm": g["GC_axis_assumed_z_mm"] + cover["OD_mm"] / 2,
            "T0_bottom_z_mm": t0_bottom_mm,
            "T0_max_z_mm": t0_bottom_mm + t0_max_relative_mm,
            "BD_bottom_z_mm": bd_bottom_mm,
            "BD_clearance_over_T0_max_mm": bd_bottom_mm - t0_bottom_mm - t0_max_relative_mm,
            "BD_top_z_mm": bd_bottom_mm + g["vessel_inner_XYZ_mm"][2],
            "required_OR8_outlet_z_mm": cup_mouth_z_mm + 1000 * g["diffuser_length_m"],
            "T0_delivery_top_z_mm": terminal_z_mm,
            "T0_delivery_submergence_min_mm": t0_bottom_mm + t0_min_relative_mm - terminal_z_mm,
            "drain_sloping_drop_mm": drain_drop_mm,
            "drain_vented_tail_m": drain_tail_m,
            "drain_tail_vent_z_mm": bd_bottom_mm - drain_drop_mm,
            "drain_tail_vent_above_T0_max_mm": bd_bottom_mm - drain_drop_mm - t0_bottom_mm - height_mm,
        },
        "confirmed": False,
        "missing_mounting_data": [
            "Floor datum and rear-cover/MD block location, elevation and installation clearances",
            "Station skid and T0 3D location, bottom elevation, baffles and inlet envelope",
            "BD support envelope, common datum, RV0 and gravity line routed lengths",
        ],
    }


def storage_and_drain(sources, cfg, releases):
    g, a = sources["geometry"], sources["assumptions"]
    x_m, y_m, h_m = (value / 1000 for value in g["vessel_inner_XYZ_mm"])
    slope = g["floor_slope"]
    rise_m = slope * x_m

    def depth_m(volume_m3):
        triangle_m3 = y_m * rise_m**2 / (2 * slope)
        if volume_m3 <= triangle_m3:
            return sqrt(2 * slope * volume_m3 / y_m)
        return rise_m + (volume_m3 - triangle_m3) / (x_m * y_m)

    discharges_L = {key: release["compliance_mL_bar"] * release["p_start_bar"] / 1000
                    for key, release in releases.items()}
    cycle_m3 = max(discharges_L.values()) / 1000
    blocked_cycles = a["detected_blocked_cycles"] + a["additional_cycle_during_fault_response"]
    standby_m3 = a["low_level_threshold_cm3"] / 1e6
    fault_m3 = standby_m3 + blocked_cycles * cycle_m3
    foam_m3 = a["foam_multiple"] * blocked_cycles * cycle_m3
    cup_m3 = annulus_m2(g["cup_inside_diameter_mm"], 0) * g["cup_retained_depth_mm"] / 1000
    plate_volume_m3 = 0.0004  # Baffle, cup walls and inlet displacement, geometric allowance.
    high_m = depth_m(fault_m3 + foam_m3 + cup_m3 + plate_volume_m3)
    bore_m = g["drain_ID_mm"] / 1000
    area_half_m2 = pi * bore_m**2 / 8
    oil = cfg["oil"]
    nu_m2_s = viscosity_m2_s(oil["viscosity_C_mm2_s"], 30)
    length_m = g["drain_sloping_length_m"]
    sin_pitch = g["drain_pitch"] / hypot(1, g["drain_pitch"])
    # Half-full circular flow has hydraulic diameter equal to the bore.
    # Include a 20 percent laminar resistance allowance for the shape and
    # local losses K=3 in the vented gravity tract.
    lin = 1.2 * 64 * nu_m2_s / bore_m * length_m / bore_m
    turbulent = .05 * length_m / bore_m
    available = 2 * 9.81 * length_m * sin_pitch
    v_laminar_m_s = 2 * available / (lin + sqrt(lin**2 + 12 * available))
    v_turbulent_m_s = sqrt(available / (3 + turbulent))
    flow_m3_s = area_half_m2 * min(v_laminar_m_s, v_turbulent_m_s)
    coeff = a["prototype_weir_coefficient"] * (2 / 3) * y_m * sqrt(2 * 9.81)
    peak_head_m = depth_m(cycle_m3 + standby_m3)
    # Integrate dV/Q with a triangular sloping floor and a broad free
    # outlet, capped at half-full pipe capacity. Transform h = u^2 to
    # remove the shallow-end singularity. Entire pulse is applied at t=0.
    steps = 4000
    du = sqrt(peak_head_m) / steps
    integrand = [2 * u * y_m * min(x_m, u**2 / slope) / min(flow_m3_s, coeff * u**3)
                 for u in ((index + 0.5) * du for index in range(steps))]
    free_outlet_time_s = fsum(integrand) * du
    # Include the cold-oil laminar floor-film capacity down to 10 mL. A
    # wetted residual film is compatible with the 100 mL low-level proof.
    residual_m3 = .01 / 1000
    low_u = sqrt(depth_m(residual_m3))
    du = (sqrt(peak_head_m) - low_u) / steps
    film_coeff = 9.81 * slope * y_m / (3 * nu_m2_s * hypot(1, slope))
    film_integrand = [2 * u * y_m * min(x_m, u**2 / slope)
                      / min(flow_m3_s, coeff * u**3, film_coeff * u**6)
                      for u in (low_u + (index + .5) * du for index in range(steps))]
    viscous_drain_s = fsum(film_integrand) * du
    net_capacity_L = (x_m * y_m * (h_m - rise_m / 2) - cup_m3 - plate_volume_m3) * 1000
    design_air_m3_s = a["design_inflow_L_min"] / 60000  # Conservative displacement rate.

    # Atmospheric break at the end of the sloping reach. At maximum T0 level
    # the submerged tail can discharge into T0 with the available vertical head.
    # Use full bore, all of the tail length, the cold-oil loss and K=3.
    z = layout(sources)["assumed_floor_datum"]
    tail_head_m = z["drain_tail_vent_above_T0_max_mm"] / 1000
    tail_length_m = z["drain_vented_tail_m"]
    tail_lin = 1.2 * 64 * nu_m2_s * tail_length_m / bore_m**2
    tail_available = 2 * 9.81 * max(0, tail_head_m)
    tail_v_laminar_m_s = 2 * tail_available / (tail_lin + sqrt(tail_lin**2 + 12 * tail_available))
    tail_v_turbulent_m_s = sqrt(tail_available / (3 + .05 * tail_length_m / bore_m))
    tail_capacity_m3_s = 2 * area_half_m2 * min(tail_v_laminar_m_s, tail_v_turbulent_m_s)

    # Thin-plate equivalent free area, before selection of a filter.
    vent_m2 = design_air_m3_s / (.6 * sqrt(2 * a["breather_max_gauge_bar"] * 100000 / 1.2))
    return dict(
        discharge_L=discharges_L, gross_box_L=x_m * y_m * h_m * 1000,
        usable_active_capacity_L=net_capacity_L, mirror_max_m2=x_m * y_m,
        retained_cup_L=cup_m3 * 1000, blocked_cycles=blocked_cycles, blocked_oil_L=fault_m3 * 1000,
        standby_low_threshold_L=a["low_level_threshold_cm3"] / 1000,
        blocked_oil_level_mm=1000 * depth_m(fault_m3), foam_reserved_L=foam_m3 * 1000,
        oil_foam_and_internals_envelope_mm=1000 * high_m, freeboard_mm=1000 * (h_m - high_m),
        drain_ID_mm=g["drain_ID_mm"], drain_pitch_pct=100 * g["drain_pitch"],
        HLP46_nu_at_30C_mm2_s=nu_m2_s * 1e6, drain_half_full_L_min=flow_m3_s * 60000,
        ideal_free_outlet_empty_s=free_outlet_time_s,
        emptying_residual_L=residual_m3 * 1000, cold_film_drain_s=viscous_drain_s,
        discharge_duration_allowance_s=.15, drain_screen_s=max(free_outlet_time_s, viscous_drain_s) + .15,
        submerged_tail_capacity_L_min=tail_capacity_m3_s * 60000,
        tail_vent_above_T0_max_mm=tail_head_m * 1000,
        minimum_delivery_submergence_mm=z["T0_delivery_submergence_min_mm"],
        mounting_confirmed=False,
        minimum_vent_air_L_min=design_air_m3_s*60000, minimum_clean_vent_equivalent_ID_mm=2000*sqrt(vent_m2/pi),
    )


def ledger(sources, placement, storage):
    g, a = sources["geometry"], sources["assumptions"]
    base = read_yaml(sources["references"]["station"])
    rho_s, rho_o = a["steel_density_kg_m3"], a["oil_density_kg_m3"]
    x_m, y_m, h_m = (value / 1000 for value in g["vessel_inner_XYZ_mm"])
    wall_m = g["vessel_wall_mm"] / 1000
    bd_shell_kg = rho_s * wall_m * 2 * (x_m*y_m + x_m*h_m + y_m*h_m)
    cup_area_m2 = annulus_m2(g["cup_inside_diameter_mm"], 0)
    cup_kg = rho_s * wall_m * (cup_area_m2 +
                               pi*g["cup_inside_diameter_mm"]*g["cup_retained_depth_mm"]/1e6)
    d_id = g["diffuser_ID_mm"]
    d_od = d_id + 2*g["diffuser_wall_mm"]
    diffuser_casing_kg = rho_s * annulus_m2(d_od, d_id) * g["diffuser_length_m"]
    diffuser_plate_kg = rho_s * g["diffuser_wall_mm"]/1000 * annulus_m2(d_od, 9.5)
    baffle_kg = rho_s * wall_m * .12 * .12
    drain_len_m = g["drain_sloping_length_m"] + placement["assumed_floor_datum"]["drain_vented_tail_m"]
    drain_area_m2 = annulus_m2(g["drain_OD_mm"], g["drain_ID_mm"])
    drain_standby_oil_kg = rho_o * annulus_m2(g["drain_ID_mm"], 0) * (
        placement["assumed_floor_datum"]["T0_max_z_mm"] -
        placement["assumed_floor_datum"]["T0_delivery_top_z_mm"]) / 1000
    trf_area_m2 = annulus_m2(g["trf_ID_mm"], 0)
    trf_v_m_s = a["peak_RV0_L_min"] / 60000 / trf_area_m2
    additions = [
        ("T29G-BD-shell", "БД, листовой корпус с крышкой", bd_shell_kg, "Площадь 6 граней × 1,5 мм"),
        ("T29G-BD-cup", "Карман с погружённым выходом, отбойник", cup_kg + baffle_kg, "Круглый карман и пластина 120 × 120 × 1,5 мм"),
        ("T29G-BD-oil", "Доливка БД и затопленного участка диффузора", storage["retained_cup_L"]*rho_o/1000, "Стояночная заправка, рабочий сброс из ГЦ не дублируется"),
        ("T29G-BD-mounts", "Опоры, швы и сигнализация БД", a["weld_and_mount_allowance_kg"], "Проектный резерв"),
        ("T29G-diffuser", "Диффузор, стенка и входная плита", diffuser_casing_kg + diffuser_plate_kg, "Геометрическая масса, прочность подлежит проверке"),
        ("T29G-gravity", "Самотёк, труба и концевой участок", rho_s*drain_area_m2*drain_len_m, f"E235 {g['drain_OD_mm']:g} × {(g['drain_OD_mm']-g['drain_ID_mm'])/2:g} мм, {drain_len_m:.4f} м по расчётной трассе, до подтверждения"),
        ("T29G-gravity-oil", "Масло в погружённом конце самотёка", drain_standby_oil_kg, "Полностью заполненная часть до максимального уровня T0"),
        ("T29G-gravity-mount", "Переход, ввод и опоры самотёка", a["drain_entry_and_support_allowance_kg"], "Проектный резерв"),
        ("T29G-vent", "Сапун с воздушным фильтром", a["vent_and_filter_allowance_kg"], "Массовый резерв до подбора"),
        ("T29G-TRF-tube", "TRF RV0 DN50, замена трубы", 0., "Замена в резерве T16-09 по D-OP-31 M1. Кредит DN100 равен 0, прежняя труба отдельно не выделена."),
        ("T29G-TRF-oil", "Заправка TRF RV0 DN50", 0., "Замена в исходной заправке T16-03 по D-OP-31 M1. Кредит за масло DN100 равен 0."),
        ("T29G-TRF-mount", "Ввод и опоры TRF RV0 DN50", 0., "Замена в резерве T16-09 по D-OP-31 M1. Кредит за прежние ввод и опоры равен 0."),
        ("T29G-XV-XVA", "Независимые XV/XVA", 0., "Существующие гидравлические элементы"),
        ("T29G-OR8-D1", "Доработка существующего блока MD", 0., "Канал и отверстие в существующем блоке, пригодность заготовки уточнить"),
    ]
    rows = deepcopy(base["mass_rows"])
    baseline = {row["id"]: row["mass_kg"] for row in rows}
    for row in rows:
        if row["id"] == "T25-TF_dry":
            row.update(part="TF 83,26 л, разделитель и регулятор",
                       mass_kg=row["mass_kg"] * 83.26/80, basis="Масштабирование исходной сухой массы 83,26/80")
        if row["id"] == "T25-TF_oil":
            row.update(part="Масло TF 58,26 л", mass_kg=58.26*rho_o/1000, basis="58,26 л × 0,870 кг/л")
    for row_id, part, mass_kg, basis in additions:
        rows.append(dict(id=row_id, part=part, mass_kg=mass_kg, basis=basis, source=(sources["references"]["station"] + " + TASK.md round_2 M1"
                                                                     if row_id.startswith("T29G-TRF-") else "calc/T-2.9g/sources.yaml + calc/T-2.9g/plant.py")))
    for row in rows:
        row["base_t29c_kg"] = baseline.get(row["id"], 0)
        row["delta_kg"] = row["mass_kg"] - row["base_t29c_kg"]
    delta_kg = fsum(row["delta_kg"] for row in rows)
    reconciliation_kg = base["mass_kg"] - fsum(baseline.values())
    assert abs(fsum(row["mass_kg"] for row in rows) + reconciliation_kg - base["mass_kg"] - delta_kg) < 1e-8
    rv0_dp_bar = .035*g["trf_length_m"]/(g["trf_ID_mm"]/1000)*rho_o/2*trf_v_m_s**2/1e5
    return dict(task="T-2.9g", status="ENGINEERING_RELEASE_T29G",
                base=sources["references"]["station"], base_mass_kg=base["mass_kg"],
                mass_kg=base["mass_kg"]+delta_kg, added_mass_kg=delta_kg, baseline_reconciliation_kg=reconciliation_kg,
                TF_oil_L=58.26, TF_gross_L=83.26, no_credit_for_TRF=True,
                added_mass_limit_kg=15., added_mass_reserve_kg=15.-delta_kg,
                gravity_tube_length_m=drain_len_m, gravity_tube_mass_kg_per_m=rho_s*drain_area_m2,
                TRF_velocity_at_265_L_min_m_s=trf_v_m_s,
                TRF_straight_pipe_drop_at_265_L_min_bar=rv0_dp_bar, mass_rows=rows)

