"""Reproducible mass and static screens, referenced to the existing A2-0 ledger."""

import json
from math import fsum, pi, sqrt

from phase_check import calculate
from prepare import BASE, HERE, ROOT, area_mm2, load, params


STEEL_KG_MM3 = 7.85e-6
OIL_KG_L = 0.87
BP500_KG = 3050
ALLOWANCE_YIELD_MPA = 355


def ring_kg(outer_mm, inner_mm, length_mm):
    return (area_mm2(outer_mm) - area_mm2(inner_mm)) * length_mm * STEEL_KG_MM3


def read_json(path):
    return json.loads((ROOT / path).read_text(encoding="utf-8"))


def hollow_rod(stock, rod_mm, effective_mm, force_N, pressure_MPa):
    """Minimum installed steel section from listed tubes, with machining stock.

    Maximum axial compression is combined conservatively with full external
    pressure and a dry bore. The end transitions need a separate detail check.
    """
    options = []
    for outer_mm, walls_mm in stock.items():
        if not rod_mm + 6 <= outer_mm <= rod_mm + 30:
            continue
        for wall_mm in walls_mm:
            inner_mm = outer_mm - 2 * wall_mm
            # ГОСТ 8732 table 2/3: use a conservative envelope of the
            # ordinary grade, OD +1.25%, wall -15% across these rows.
            worst_inner_mm = outer_mm * 1.0125 - 2 * wall_mm * 0.85
            if not 0 < inner_mm <= worst_inner_mm < rod_mm:
                continue
            area = area_mm2(rod_mm) - area_mm2(inner_mm)
            minimum_area = area_mm2(rod_mm) - area_mm2(worst_inner_mm)
            euler_N = pi**3 * 210000 * (rod_mm**4 - worst_inner_mm**4) / (64 * effective_mm**2)
            axial_MPa = force_N / minimum_area
            hoop_MPa = 2 * pressure_MPa / (1 - (worst_inner_mm / rod_mm)**2)
            combined_MPa = sqrt(axial_MPa**2 + hoop_MPa**2 - axial_MPa * hoop_MPa)
            safety = min(ALLOWANCE_YIELD_MPA / axial_MPa, ALLOWANCE_YIELD_MPA / combined_MPa)
            if euler_N >= 3.5 * force_N and safety >= 1.5:
                options.append((area, outer_mm, wall_mm, inner_mm, worst_inner_mm, euler_N, axial_MPa, combined_MPa, safety))
    area, outer, wall, inner, worst_inner, euler, axial, combined, safety = min(options)
    return dict(stock_OD_mm=outer, stock_wall_mm=wall, cavity_ID_mm=inner, area_mm2=area,
                cavity_ID_upper_mm=worst_inner, euler_N=euler, axial_MPa=axial, combined_MPa=combined,
                static_safety=safety)


def estimate(variant, rod_mm=200, motor_kW=37):
    stack = load(ROOT / "calc/T-1.9e/stack.yaml")
    f = stack["fixed"]
    case = params(variant, 90, rod_mm)
    geometry = case["physical_main_cylinder"]
    a = variant.startswith("a")
    bore_mm, rod_mm = (geometry[k] for k in ("bore_mm", "rod_mm"))
    stem_mm = geometry.get("fixed_rod_mm", 0)
    fast_mm = geometry.get("fast_bore_mm", 0)
    source = "calc/T-2.10/results.json"
    baseline = read_json(source)
    rows = baseline["mass"]["rows"]
    ref = lambda key: rows[key]["cad_kg"]
    mass_budget = load(ROOT / "design/mass_budget.a20.yaml")
    budget = mass_budget["nodes"]
    frame = read_json("calc/T-2.4a/results.json")
    tank = baseline["vessel"]
    p_MPa = 31.5
    inner_mm = bore_mm / 2
    lame_min_OD_mm = 2 * inner_mm / sqrt(1 - sqrt(3) * p_MPa * 1.5 / ALLOWANCE_YIELD_MPA)
    barrel_OD_mm = f["neck_OD_mm"]
    vm_MPa = sqrt(3) * p_MPa / (1 - (bore_mm / barrel_OD_mm)**2)
    tube_stock = load(ROOT / "ops/gates/standards/gost_8732.yaml")["combinations"]["rows"]
    stock_OD_mm = min(x for x in tube_stock if x > barrel_OD_mm)
    # Three mm radial machining allowance on the rough bore, including
    # allowance for supplier tolerance. Keep the existing mounting envelope.
    stock_wall_mm = min(w for w in tube_stock[stock_OD_mm] if stock_OD_mm - 2*w <= bore_mm - 6)
    liner_length_mm = f["main_bore_X_mm"][1] - f["main_bore_X_mm"][0]
    collar_length_mm = f["main_collar_X_mm"][1] - f["main_collar_X_mm"][0]
    recorded_rod_mm = f["main_rod_OD_mm"]
    rod_length_mm = stack["main_rod_length_mm"]
    blind_length_mm = (stack["poses"]["home"]["fast_advance_oil_X_mm"][1]
                       - stack["poses"]["home"]["piston_X_mm"][0])
    stem_length_mm = f["fast_stem_X_mm"][1] - f["main_bottom_cover_X_mm"][0]
    piston_mm = stack["poses"]["home"]["piston_X_mm"][1] - stack["poses"]["home"]["piston_X_mm"][0]
    gland_length_mm = f["main_gland_X_mm"][1] - f["main_gland_X_mm"][0]

    def moving_kg(bore, rod, cavity):
        return (ring_kg(rod, 0, rod_length_mm) + ring_kg(bore-1, rod, piston_mm)
                - ring_kg(cavity, 0, blind_length_mm))

    def rapid_kg(fast, stem):
        return (ring_kg(stem, 0, stem_length_mm) - 2 * ring_kg(f["fast_feed_bore_mm"], 0, stem_length_mm)
                + ring_kg(fast, stem, 30) + ring_kg(fast, stem, 25))

    return_length_mm = liner_length_mm - piston_mm - 15
    column_effective_mm = 2 * (rod_length_mm + geometry["stroke_mm"])
    proof_N = p_MPa * (area_mm2(bore_mm) - area_mm2(stem_mm))
    rod_tube = None if a else hollow_rod(tube_stock, rod_mm, column_effective_mm, proof_N, p_MPa)
    # Keep steel at both load introductions for the screening estimate.
    # Preserve the inherited piston and guide bearing engagement lengths.
    hollow_length_mm = rod_length_mm - piston_mm - gland_length_mm
    hollow_saving_kg = ring_kg(rod_tube["cavity_ID_mm"], 0, hollow_length_mm) if rod_tube else 0.
    columns_kg_per_mm = 4 * ring_kg(76, 0, 1)
    sleeves_kg_per_mm = 4 * ring_kg(132, 82, 1)
    # Main cavity has a 15-mm rear clearance and a 10-mm forward clearance at
    # the installed limit. The neck and collar retain their original faces.
    required_bore_length_mm = geometry["stroke_mm"] + piston_mm + 15 + 10
    frame_length_delta_mm = max(0, required_bore_length_mm - liner_length_mm)
    reserve_delta_kg = (columns_kg_per_mm + sleeves_kg_per_mm) * frame_length_delta_mm
    rear_cover_mm = f["main_bottom_cover_X_mm"][1] - f["main_bottom_cover_X_mm"][0]
    # Simply supported plate, uniform pressure, gives a bending screen only.
    cover_min_mm = inner_mm * sqrt(3 * (3 + 0.3) * p_MPa * 1.5 / (8 * ALLOWANCE_YIELD_MPA))
    # Exposed cap lies aft of the rear plate. Neither the cap nor the
    # removed stem changes the distance between the front and rear plates.
    cap_and_collar_envelope_mm = f["main_collar_X_mm"][1] - f["main_bottom_cover_X_mm"][0]
    gland_drill_delta_kg = -ring_kg(rod_mm+4, recorded_rod_mm+4, gland_length_mm)
    changed_head_kg = ref("main_cylinder.two_heads") + gland_drill_delta_kg
    if not a:
        # Keep the as-modelled head and all base holes as a mass lower bound.
        # Removing the feed galleries can only add stock to this line.
        changed_head_kg += 2 * ring_kg(f["fast_feed_bore_mm"], 0, 95)
    main_rows = {
        "Гильза": (ring_kg(barrel_OD_mm, bore_mm, liner_length_mm), "T-1.9e stack.yaml, Ламе, Ø345 чистовой"),
        "Крышки": (changed_head_kg, "T-2.10 two_heads, размер расточки +4 мм, 2 канала Ø24 для A"),
        "Шток и поршень": (ref("main_cylinder.rod_and_piston") + moving_kg(bore_mm, rod_mm, fast_mm)
                          - moving_kg(f["main_bore_mm"], recorded_rod_mm, f["fast_bore_mm"]) - hollow_saving_kg,
                          "T-2.10 rod_and_piston и полый шток B по ГОСТ 8732"),
        "Бурт и шейка": (ref("main_cylinder.mounting_collar") + ref("main_cylinder.compression_neck"), "T-1.9e stack.yaml, опорные плоскости T-2.4a"),
        "Элементы быстрого хода": (rapid_kg(fast_mm, stem_mm) if a else 0., "T-1.9e stack.yaml и mass.py"),
        "Крепёж и уплотнения": (ref("main_cylinder.fasteners_seals_and_small_parts"), "Квота T-2.10"),
        "Клапан наполнения": (ref("station.prefill"), "Bell SVF-100, 12,3 кг, из station.prefill"),
    }
    vented_oil_L = next(row["mass_kg"] for row in rows["station.plant_oil"]["bodies"] if row["name"] == "PlantOil") / OIL_KG_L
    station_contract = load(ROOT / "calc/T-1.9e/estimate.yaml")["station"]
    gross_reference_L = station_contract["vented_tank_gross_L"]
    net_draw_L = area_mm2(rod_mm) * (geometry["stroke_mm"] - 25) / 1e6
    pre = case["precompaction"]["cylinder"]
    slide = case["drive"]["slide_gate_cylinder"]
    pre_sweep_L = area_mm2(pre["rod_mm"]) * case["independent_cycle" if not a else "cycle_model"]["mechanics"]["shoe_travel_mm"] / 1e6
    gate_sweep_L = area_mm2(slide["rod_mm"]) * case["independent_cycle" if not a else "cycle_model"]["mechanics"]["gate_travel_mm"] / 1e6
    net_draw_L += pre_sweep_L + gate_sweep_L
    station_model = load(ROOT / "design/hydraulics/station.t29g.yaml")
    # Use the existing station's 30 s sizing target with separate cooling.
    tank_data = station_model["reservoirs"]["T0"]
    residence_s = tank_data["deaeration"]["target_s"]
    turnover_L_min = None
    if not a:
        tandem = case["independent_cycle"]["tandem"]
        base_pump = load(BASE)["cycle_model"]["pump"]
        turnover_L_min = max(
            calculate(params(variant, density, rod_mm), tandem, motor_kW, base_pump=base_pump)
            ["reservoir_turnover_mean_L_min"] for density in (90, 160)
        )
    tank_oil_L = 65 if a else turnover_L_min * residence_s / 60 + net_draw_L
    # Retain the existing atmospheric tank's fill fraction including
    # freeboard and hot expansion allowance.
    gross_b_L = tank_oil_L * gross_reference_L / vented_oil_L
    # Surface-area scaling at unchanged plate thickness and retained baffles;
    # A's vessel length is varied at existing diameter and wall thickness.
    t = tank["envelope"]
    length_delta_mm = (85 - tank["gross_L"]) * 1e6 / area_mm2(t["ID_mm"])
    vessel_kg = (ref("station.prefill_vessel") + ring_kg(t["OD_mm"], t["ID_mm"], length_delta_mm)) if a else 0.
    vented_tank_kg = ref("station.vented_tank")
    if not a:
        vented_tank_kg *= (gross_b_L / gross_reference_L)**(2/3)
    unloading_cover_kg = 0. if a else 6.8  # L-LFA32 DB/DBW, Hengli pressure catalogue p.32
    check_cover_kg = 0. if a else 5.5  # L-LFA32 H, Hengli directional catalogue p.13
    detail_margin_kg = budget["station"]["detailing_kg"]
    station_rows = {
        "Электродвигатель": (ref("station.main_motor") if motor_kW == 37 else 260,
                            "Каталог Aikon, YE3-225S-4 / YE3-200L-4"),
        "Насосы главного контура": (ref("station.main_pump") if a else 60 + 68.5,
                                    "T-2.10 AH180 либо Huade NG140 60 кг и PV2R4 68,5 кг"),
        "Колокол, муфта": (ref("station.pump_combination_drive"),
                          "T-2.10 и детализация v2, масса переходника тандема открыта"),
        "Пилот и охлаждение": (ref("station.pilot_and_cooling_pumps") + ref("station.pilot_accumulator_and_block"),
                               "Квоты T-2.10 с пилотным ГА"),
        "Блоки, защита, арматура": (ref("station.metering_and_decompression") + ref("station.pilot_checks_and_protection")
                                    + unloading_cover_kg + check_cover_kg, "T-2.10 и крышки DN32 Hengli DBW/H, вставки в резерве"),
        "Сосуд наполнения": (vessel_kg, "T-2.10 vessel.envelope и 85 л по params A"),
        "Атмосферный бак": (vented_tank_kg, "T-2.10, подобие площади. B по качанию, расходу и 30 с деаэрации T-2.9g"),
        "Охладитель": (ref("station.cooler_circuit"), "Квота T-2.10 до проверки рабочей точки"),
        "Основание станции и детализация": (ref("station.base") + detail_margin_kg,
                                            "T-2.10, design/mass_budget.a20.yaml v2"),
    }
    pipe_rows = {"Трубы, РВД, фланцы, коллекторы": (budget["pipes_hoses"]["budget_kg"],
                 "Бюджет v2. Разбивка на заменяемые линии внутри 160,98 кг T-2.10 не подтверждена")}
    # Oil accounting at home: buffer tanks, oil in lines, and the change in
    # cylinder chambers relative to the inherited charge (no swept liters
    # counted twice as a new oil fill).
    old_cap_eff_mm2 = area_mm2(f["effective_main_bore_mm"])
    old_ann_mm2 = old_cap_eff_mm2 - area_mm2(f["effective_main_rod_mm"])
    new_cap_mm2 = area_mm2(bore_mm) - area_mm2(stem_mm)
    new_ann_mm2 = area_mm2(bore_mm) - area_mm2(rod_mm)
    old_rapid_home_L = ((area_mm2(f["fast_bore_mm"])-area_mm2(f["fast_stem_OD_mm"]))*426
                        + area_mm2(f["fast_bore_mm"])*40) / 1e6
    new_rapid_home_L = ((area_mm2(fast_mm)-area_mm2(stem_mm))*426 + area_mm2(fast_mm)*40) / 1e6
    cylinder_oil_kg = (ref("main_cylinder.oil") + OIL_KG_L *
                       ((new_ann_mm2-old_ann_mm2)*return_length_mm/1e6
                        + (new_cap_mm2-old_cap_eff_mm2)*15/1e6
                        + new_rapid_home_L - old_rapid_home_L))
    pipe_oil_kg = next(row["mass_kg"] for row in rows["station.plant_oil"]["bodies"] if row["name"] == "PipeOil")
    oil_kg = cylinder_oil_kg + pipe_oil_kg + OIL_KG_L * (tank_oil_L + (vented_oil_L if a else 0))
    oil_main_exhaust_L = area_mm2(bore_mm) * (geometry["stroke_mm"]-25) / 1e6
    oil_aux_exhaust_L = (area_mm2(90) * 257.407 + area_mm2(81) * 100) / 1e6
    # In A cap exhaust returns through the filling valve to TF. In B it
    # enters the vented reservoir. Report separate turnover on each tank.
    mean_return_L_min = oil_aux_exhaust_L * 60 / 5.95 if a else turnover_L_min
    frame_kg = frame["metrics"]["frame_mass_kg"] + reserve_delta_kg
    other_kg = sum(row["budget_kg"] for key, row in budget.items()
                   if key not in {"main_cylinder","station","oil","pipes_hoses","frame"})
    main_kg = fsum(x[0] for x in main_rows.values())
    station_kg = fsum(x[0] for x in station_rows.values())
    pipes_kg = fsum(x[0] for x in pipe_rows.values())
    # Conservative cantilever over the full inherited rod/punch reach at
    # extension. Euler and squash separately bound the static conclusion.
    cavity_mm = fast_mm if a else rod_tube["cavity_ID_upper_mm"]
    inertia_mm4 = pi / 64 * (rod_mm**4 - cavity_mm**4)
    buckling_N = pi*pi * 210000 * inertia_mm4 / column_effective_mm**2
    axial_yield_N = ALLOWANCE_YIELD_MPA * (area_mm2(rod_mm)-area_mm2(cavity_mm))
    return dict(main_cylinder_kg=main_kg, station_kg=station_kg, oil_kg=oil_kg, frame_kg=frame_kg,
                frame_delta_kg=reserve_delta_kg, frame_length_delta_mm=frame_length_delta_mm,
                pipes_hoses_kg=pipes_kg, machine_kg=fsum((main_kg, station_kg, oil_kg, frame_kg, pipes_kg, other_kg)),
                main_rows=main_rows, station_rows=station_rows, pipe_rows=pipe_rows,
                oil_rows={"tank_kg": oil_kg - cylinder_oil_kg - pipe_oil_kg,
                          "cylinder_kg": cylinder_oil_kg, "pipe_kg": pipe_oil_kg},
                rod_mm=rod_mm, motor_kW=motor_kW, hollow_rod=rod_tube,
                hollow_rod_saving_kg=hollow_saving_kg,
                tank=dict(prefill_gross_L=85 if a else 0, atmospheric_gross_L=gross_reference_L if a else gross_b_L,
                          atmospheric_oil_L=vented_oil_L if a else tank_oil_L,
                          mean_return_L_min=mean_return_L_min,
                          conservative_swing_L=None if a else net_draw_L,
                          target_deaeration_s=residence_s,
                          residence_at_min_level_s=None if a else 60 * (tank_oil_L-net_draw_L) / mean_return_L_min,
                          prefill_oil_L=tank_oil_L if a else 0,
                          prefill_turnover_upper_bound_s=5.95*tank_oil_L/oil_main_exhaust_L if a else None,
                          min_prefill_oil_L=(1.5*(new_cap_mm2*geometry["stroke_mm"]/1e6
                                                   + params(variant,90)["cycle_model"]["oil"]["cap_dead_L"])
                                              + (new_cap_mm2-new_ann_mm2)*geometry["stroke_mm"]/1e6) if a else None),
                strength=dict(barrel_lame_min_OD_mm=lame_min_OD_mm, barrel_OD_mm=barrel_OD_mm,
                              barrel_stock_OD_mm=stock_OD_mm, barrel_stock_wall_mm=stock_wall_mm,
                              barrel_vm_MPa=vm_MPa, barrel_safety=ALLOWANCE_YIELD_MPA/vm_MPa,
                              effective_rod_buckling_length_mm=column_effective_mm, proof_force_N=proof_N,
                              euler_load_N=buckling_N, euler_ratio=buckling_N/proof_N,
                              rod_squash_ratio=axial_yield_N/proof_N),
                machine_at_frame_budget_kg=fsum((main_kg, station_kg, oil_kg, budget["frame"]["budget_kg"],
                                                     reserve_delta_kg, pipes_kg, other_kg)),
                length=dict(barrel_mm=liner_length_mm, required_mm=required_bore_length_mm,
                            collar_mm=collar_length_mm, rear_cover_mm=rear_cover_mm,
                            rear_cover_plate_bending_min_mm=cover_min_mm,
                            nominal_envelope_cap_to_collar_mm=cap_and_collar_envelope_mm,
                            column_kg_per_mm=columns_kg_per_mm,
                            sleeve_kg_per_mm=sleeves_kg_per_mm),
                budget_kg={k: a["budget_kg"] for k, a in budget.items()},
                bp500_kg={"machine":BP500_KG,"frame":1115,"main_cylinder":340,"station_and_pipes":610,"oil":220})


def main():
    a = {variant: estimate(variant) for variant in ("a_std", "a_std.125")}
    tandem = load(HERE / "tandem.yaml")
    b = {power: {rod: estimate("b", rod, power) for rod in tandem["rod_candidates_mm"]}
         for power in tandem["motor_candidates_kW"]}
    for row in (*a.values(), *(case for by_rod in b.values() for case in by_rod.values())):
        row["total_delta_kg_vs_A"] = row["machine_kg"] - a["a_std.125"]["machine_kg"]
    print(json.dumps({"a": a, "b": b}, ensure_ascii=False, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()

