"""Analytical force path, volume budget and manufacturing estimate, without CAD."""

from math import expm1, fsum, pi, prod, sqrt

from calculate import (
    APPROACH_MM, BORE_MM, DOSE_KG, EJECT_OVERTRAVEL_MM, HERE, INSTALLED_STROKE_MM,
    NOMINAL_FORCE_N, RELIEF_BAR, ROD_MM, ROOF_MM, WINDOW_MM, WORKING_STROKE_MM,
    area_mm2, load_yaml,
)
from ops.gates.cycle_model.hydraulics import motions
from ops.gates.cycle_model.inputs import configure


STEEL_KG_PER_MM3 = 7.85e-6
E_MPA = 210_000
PROOF_FORCE_N = 0.1 * RELIEF_BAR * area_mm2(BORE_MM)
CLEAR_SPAN_MM = 175 + APPROACH_MM + WINDOW_MM + ROOF_MM
PITCH_MM = 460
PLATE_WIDTH_MM, PLATE_HEIGHT_MM = 680, 640


def steel_kg(volume_mm3):
    return STEEL_KG_PER_MM3 * volume_mm3


def ring_kg(outer_mm, inner_mm, length_mm):
    return steel_kg((area_mm2(outer_mm) - area_mm2(inner_mm)) * length_mm)


def beam_screen(thickness_mm, strip_width_mm, *, include_shear=True):
    # The entire axial load is split between two simply supported strips.
    # No reduction for the finite contact footprint or two-way load spreading.
    inertia_mm4 = strip_width_mm * thickness_mm**3 / 12
    modulus_mm3 = inertia_mm4 / (thickness_mm / 2)
    proof_MPa = PROOF_FORCE_N / 2 * PITCH_MM / (4 * modulus_mm3)
    nominal_range_MPa = proof_MPa * NOMINAL_FORCE_N / PROOF_FORCE_N
    alternating_limit_MPa = .35 * 450 * .70
    fatigue_usage = (1.4 * nominal_range_MPa / 2 / alternating_limit_MPa
                     + nominal_range_MPa / 2 / 450)
    shear_modulus_MPa = E_MPA / (2 * (1 + .3))
    bending_mm = PROOF_FORCE_N / 2 * PITCH_MM**3 / (48 * E_MPA * inertia_mm4)
    shear_mm = PROOF_FORCE_N / 2 * PITCH_MM / (4 * (5 / 6) * shear_modulus_MPa
                                             * strip_width_mm * thickness_mm)
    return dict(thickness_mm=thickness_mm, strip_width_mm=strip_width_mm, proof_MPa=proof_MPa,
                nominal_range_MPa=nominal_range_MPa, yield_safety=285 / proof_MPa,
                bending_mm=bending_mm, shear_mm=shear_mm,
                axial_deflection_at_proof_mm=bending_mm + (shear_mm if include_shear else 0.),
                screening_axial_deflection_limit_mm=.15,
                goodman_screen_safety=1 / fatigue_usage)


def frame_screen(frame, *, corrected=True):
    diameter_mm, pitch_mm, preload_N = 76., 4., 520_000.
    column_thread_mm = 72.
    thread_area_mm2 = area_mm2(column_thread_mm - .9382 * pitch_mm)
    thickness_mm = 200 if corrected else (195 if frame == "columns" else 190)
    minimum_front_ligament_mm = PLATE_HEIGHT_MM - 65
    front_thickness_mm = 170 if corrected else thickness_mm
    mount_holes_mm2 = 4 * area_mm2(82) if frame == "columns" else 0
    rear_openings_mm2 = area_mm2(350) + 2 * area_mm2(110)
    front_opening_mm2 = 158 * 65
    frame_mass = {
        "rear_plate": (steel_kg((PLATE_WIDTH_MM * PLATE_HEIGHT_MM - rear_openings_mm2 - mount_holes_mm2)
                               * thickness_mm), [PLATE_WIDTH_MM, PLATE_HEIGHT_MM, thickness_mm]),
        "front_plate": (steel_kg((PLATE_WIDTH_MM * PLATE_HEIGHT_MM - front_opening_mm2 - mount_holes_mm2)
                                * front_thickness_mm), [PLATE_WIDTH_MM, PLATE_HEIGHT_MM, front_thickness_mm]),
    }
    # The two front ligaments are 287.5 mm each at the window centre.
    details = dict(rear=beam_screen(thickness_mm, 140, include_shear=corrected),
                   front=beam_screen(front_thickness_mm, minimum_front_ligament_mm / 2 if corrected else 170,
                                     include_shear=corrected),
                   vertical_horizontal_pitch_mm=PITCH_MM, clear_support_span_mm=CLEAR_SPAN_MM,
                   side_rapid_ports_min_ligament_mm=260 - (350 + 110) / 2)
    if frame == "columns":
        rod_length_mm = CLEAR_SPAN_MM + thickness_mm + front_thickness_mm + 2 * 62
        frame_mass.update(
            columns=(4 * ring_kg(diameter_mm, 0, rod_length_mm), [4, diameter_mm, rod_length_mm]),
            sleeves=(4 * ring_kg(132, 82, CLEAR_SPAN_MM), [4, 132, 82, CLEAR_SPAN_MM]),
            nuts_and_washers=(8 * (ring_kg(109, 72, 50) + ring_kg(132, 78, 12)), [8, 109, 50, 132, 12]),
        )
        phi_min, phi_max = .18, .35
        proof_per_N = 1.15 * PROOF_FORCE_N / 4
        max_N = preload_N * 1.10 + phi_max * proof_per_N
        alternating_MPa = phi_max * 1.15 * NOMINAL_FORCE_N / (8 * thread_area_mm2)
        sizes = []
        for nominal_mm, thread_pitch_mm in ((48, 5.), (52, 5.), (56, 5.5), (64, 6.), (72, 4.)):
            net_mm2 = area_mm2(nominal_mm - .9382 * thread_pitch_mm)
            amplitude_MPa = phi_max * 1.15 * NOMINAL_FORCE_N / (8 * net_mm2)
            # VDI screen for rolling before heat treatment. Factor 1.5
            # reserves uncertainty in fatigue class and load introduction.
            permissible_MPa = .85 * (150 / nominal_mm + 45) / 1.5
            sizes.append(dict(nominal_mm=nominal_mm, pitch_mm=thread_pitch_mm,
                              yield_safety=650 * net_mm2 / max_N,
                              assembly_preload_stress_MPa=1.1 * preload_N / net_mm2,
                              stress_amplitude_MPa=amplitude_MPa, permissible_amplitude_MPa=permissible_MPa,
                              fatigue_screen_safety=permissible_MPa / amplitude_MPa))
        allowable_MPa = sizes[-1]["permissible_amplitude_MPa"] if corrected else 35.
        details["VDI_2230_screen"] = dict(
            nonseparation_preload_at_assembly_N=(20_000 + (1 - phi_min) * proof_per_N) / .90,
            candidate_sizes=sizes,
            thread_M72_pitch_mm=pitch_mm, thread_area_mm2=thread_area_mm2, preload_per_rod_N=preload_N,
            load_fraction_range=[phi_min, phi_max], redistribution_factor=1.15,
            residual_clamp_N=.90 * preload_N - 20_000 - (1 - phi_min) * proof_per_N,
            thread_max_MPa=max_N / thread_area_mm2, yield_safety=650 * thread_area_mm2 / max_N,
            sleeve_compression_at_max_preload_MPa=1.10*preload_N / (area_mm2(132)-area_mm2(82)),
            thread_alternating_MPa=alternating_MPa, thread_amplitude_allowance_MPa=allowable_MPa,
            fatigue_screen_safety=allowable_MPa / alternating_MPa,
            free_span_axial_extension_at_proof_mm=PROOF_FORCE_N * CLEAR_SPAN_MM / (4 * E_MPA * area_mm2(diameter_mm)),
        )
    else:
        side_thickness_mm = 80
        side_length_mm = CLEAR_SPAN_MM + 2 * 150
        opening_mm = [270, 245]
        frame_mass["side_window_plates"] = (2 * steel_kg(side_thickness_mm * (
            side_length_mm * PLATE_HEIGHT_MM - prod(opening_mm))),
            [2, side_length_mm, PLATE_HEIGHT_MM, side_thickness_mm, *opening_mm])
        frame_mass["local_corbels"] = (steel_kg(8 * 160 * 130 * 40), [8, 160, 130, 40])
        net_mm2 = 2 * side_thickness_mm * (PLATE_HEIGHT_MM - opening_mm[1])
        edge_MPa = 2 * PROOF_FORCE_N / net_mm2
        joint_area_mm2 = 2 * side_thickness_mm * 540
        weld_range_MPa = 1.35 * NOMINAL_FORCE_N / joint_area_mm2
        weld_allowable_MPa = 71 * (25 / side_thickness_mm)**.2 * (2e6 / 1e7)**(1 / 3) / 1.15
        details["window_IIW_screen"] = dict(window_mm=opening_mm, window_radius_mm=90, net_area_mm2=net_mm2,
                                            window_estimated_Kt=2, window_proof_MPa=edge_MPa,
                                            window_yield_safety=315 / edge_MPa,
                                            required_full_penetration_seam_length_each_mm=540,
                                            assumed_FAT_MPa=71, thickness_exponent=.2, weld_gamma=1.15,
                                            weld_range_MPa=weld_range_MPa, weld_allowable_MPa=weld_allowable_MPa,
                                            weld_safety=weld_allowable_MPa / weld_range_MPa)
    frame_mass["base_and_mounts"] = (steel_kg(2 * 1280 * 200 * 12 + 6 * 250 * 240 * 30 + 2 * 640 * 180 * 24),
                                    [1280, 640, 200])
    return frame_mass, details


def cylinder_screen():
    barrel_mm = INSTALLED_STROKE_MM + 90
    outer_mm = 345
    caps_OD_mm, caps_depth_mm = 440, 95
    rod_length_mm = INSTALLED_STROKE_MM + 215
    collar_kg = ring_kg(caps_OD_mm, outer_mm, 70)
    dry = {
        "barrel": ring_kg(outer_mm, BORE_MM, barrel_mm),
        "two_heads": ring_kg(caps_OD_mm, 0, caps_depth_mm) + ring_kg(caps_OD_mm, 183, caps_depth_mm),
        "rod_and_piston": ring_kg(ROD_MM, 0, rod_length_mm) + ring_kg(BORE_MM - 1, ROD_MM, 65),
        "mounting_collar": collar_kg,
        "fasteners_seals_and_small_parts": 27.,
    }
    p_MPa = RELIEF_BAR / 10
    radii_ratio = (outer_mm / BORE_MM)**2
    hoop_MPa = p_MPa * (radii_ratio + 1) / (radii_ratio - 1)
    axial_MPa = p_MPa / (radii_ratio - 1)
    mises_MPa = sqrt(((hoop_MPa - axial_MPa)**2 + (axial_MPa + p_MPa)**2
                     + (p_MPa + hoop_MPa)**2) / 2)
    cover_PCD_mm = 365
    cover_MPa = 3 * (3 + .3) / 8 * p_MPa * (cover_PCD_mm / 2 / caps_depth_mm)**2
    rod_proof_MPa = PROOF_FORCE_N / area_mm2(ROD_MM)
    buckling_N = pi**2 * E_MPA * (pi * ROD_MM**4 / 64) / (2 * 500)**2
    cap_thread_area_mm2 = area_mm2(30 - .9382 * 3.5)
    bolt_proof_load_N = 1.15 * PROOF_FORCE_N / 12
    head_preload_N = 210_000.
    return dry, dict(barrel_dimensions_mm=[outer_mm, BORE_MM, barrel_mm], rod_dimensions_mm=[ROD_MM, rod_length_mm],
                     head_OD_depth_PCD_mm=[caps_OD_mm, caps_depth_mm, cover_PCD_mm],
                     barrel_proof_VM_MPa=mises_MPa, barrel_Rp_min_MPa=355, barrel_yield_safety=355 / mises_MPa,
                     cover_proof_bending_MPa=cover_MPa, cover_Rp_min_MPa=650, cover_yield_safety=650 / cover_MPa,
                     cover_bolt_hole_to_OD_ligament_mm=(caps_OD_mm - cover_PCD_mm - 33) / 2,
                     cover_bolt_hole_to_bore_ligament_mm=(cover_PCD_mm - BORE_MM - 33) / 2,
                     cover_bolts_quantity=12, cover_bolts_thread_M30_pitch_mm=3.5,
                     cover_bolt_yield_safety=900 * cap_thread_area_mm2 / (1.1 * head_preload_N + .3 * bolt_proof_load_N),
                     cover_bolt_residual_clamp_N=.9 * head_preload_N - 10_000 - .85 * bolt_proof_load_N,
                     rod_proof_MPa=rod_proof_MPa, rod_euler_N=buckling_N,
                     rod_buckling_safety=buckling_N / PROOF_FORCE_N)


def die_pressure_screen():
    # Janssen integrated over the longest loaded product. Independent of a
    # reduction in mass or strength of the inherited die/cassette allowance.
    hydraulic_diameter_mm = 2 * 150 * 60 / (150 + 60)
    length_mm = 89.4
    def roof_force_N(force_N, lateral_K, mu):
        a_mm_inv = 4 * lateral_K * mu / hydraulic_diameter_mm
        length_eff_mm = -expm1(-a_mm_inv * length_mm) / a_mm_inv
        return lateral_K * force_N / (150 * 60) * 150 * length_eff_mm

    return dict(long_product_loaded_mm=length_mm, lateral_K_range=[.35, .60], wall_mu_range=[.20, .30],
                max_roof_proof_N=roof_force_N(PROOF_FORCE_N, .60, .20),
                max_roof_nominal_N=roof_force_N(NOMINAL_FORCE_N, .60, .20),
                alternate_K_mu_product=.20, alternate_roof_proof_N=roof_force_N(PROOF_FORCE_N, .60, .20 / .60))


def envelope_screen():
    # Longitudinal stack includes access/prefill package inside the guards.
    x_mm = sum((INSTALLED_STROKE_MM + 90 + 2 * 95, 175, APPROACH_MM, WINDOW_MM, ROOF_MM, 205, 235))
    # Head height is limited by the press and overhead hopper, not by oil station.
    y_mm = 800 + 650 + 200
    z_mm = max(560 + 428 + 150 + 600 + 170, 1220 + 500 + 160)
    return dict(estimated_mm=[x_mm, y_mm, z_mm], limit_mm=[2100, 1900, 2200],
                loading_opening_mm=1220, drawing_status="stack budget only; no fit or service-space verification")


def build_mass(params, spec, *, corrections=None):
    if corrections is None:
        corrections = {"D1", "D2", "D3", "return", "HP", "shoe"}
    frame, frame_checks = frame_screen(spec["frame"], corrected="D3" in corrections)
    cyl, cyl_checks = cylinder_screen()
    tree = {}

    def add(group, item, mass_kg, driver, cost_class):
        tree.setdefault(group, {})[item] = dict(mass_kg=mass_kg, driver=driver, cost_class=cost_class)

    for item, (mass, dims) in frame.items():
        cost_class = "plain_weldment" if item == "base_and_mounts" else "machined_plate"
        if item == "side_window_plates" or item == "local_corbels":
            cost_class = "welded_window_frame"
        if item in ("columns", "nuts_and_washers", "sleeves"):
            cost_class = "precision_steel"
        add("frame", item, mass, {"dimensions_mm_or_quantity": dims}, cost_class)
    for item, mass in cyl.items():
        add("main_cylinder", item, mass, cyl_checks, "honed_and_forged")
    # Average concurrent oil inventory, in addition to the normal service fill in the tanks.
    add("main_cylinder", "oil", .87 * (params["cycle_model"]["oil"]["cap_dead_L"] + .4
        + (area_mm2(BORE_MM) + area_mm2(BORE_MM) - area_mm2(ROD_MM)) * INSTALLED_STROKE_MM / 2e6),
        "среднее положение главного ГЦ", "oil")
    add("tooling", "chamber_roof_shoe", 320., "T-1.8 верхняя масса 319,68 кг, полный бюджет крыши сохранён", "tool_steel")
    add("tooling", "punch_and_carriage", 195., "T-1.8 225 кг; расчётная квота: 55 кг пуансон/связь, 140 кг траверса/ползун; проверка направляющих открыта", "tool_steel")
    add("tooling", "gate_and_drive", 64., "T-1.8 узел 63,79 кг, шибер и Ø81/45 сохранены", "hydraulic_cylinders")
    pre_bore_mm = params["precompaction"]["cylinder"]["bore_mm"]
    add("tooling", "precompaction_cylinder", 84., f"Ø{pre_bore_mm}/55 × 392 мм; сохранена квота Ø100 по T-1.8", "hydraulic_cylinders")
    add("tooling", "rapid_cylinders", 79., "T-1.8 96,81 кг Ø90/50; Ø80/50 с учётом неизменного штока и хода", "hydraulic_cylinders")
    add("periphery", "feed", 180., "T-1.8 бункер и дозатор", "plain_weldment")
    add("periphery", "guards", 90., "T-1.8 ограждения и блокировки", "plain_weldment")
    add("periphery", "electrical", 75., "T-1.8 шкаф и управление", "electrical")
    add("periphery", "outlet_and_reserve", 38., "T-1.8 выход, крепёж, порты и резерв H2", "plain_weldment")
    add("station", "main_motor", 246., "ABB 3GAA202410-BDK, D-GK-21", "motor_30kW")
    if spec.get("high_pressure_cm3_rev"):
        add("station", "low_pressure_pump", 88., "RE 92050 NG125, без проходного вала", "pump125")
        if "HP" in corrections:
            add("station", "high_pressure_pump", 53., "RE 92050 NG71, без проходного вала", "pump71")
        else:
            add("station", "high_pressure_pump", 39., "RE 92050 NG40, без проходного вала", "pump40")
        add("station", "pump_combination_drive", 16., "фланец, проходной вал, муфта и опора, расчётная квота", "plain_weldment")
        add("station", "unloading_assembly", 22., "разгрузка и отсечной клапан, NG25 и блок", "unloader")
    else:
        add("station", "main_pump", 102., "RE 92050 NG180, без проходного вала", "pump180")
        add("station", "pump_combination_drive", 8., "муфта с колоколом и крепление тандема, расчётная квота", "plain_weldment")
    if "D2" in corrections:
        add("station", "pilot_and_cooling_pumps", 36., "Циркуляция 28 кг, PLP10/10 и обвязка 8 кг по оценке", "compact_auxiliary")
        add("station", "pilot_accumulator_and_block", 24., "HYDAC SB330 6 л, 15 кг, блок и опора 9 кг", "compact_pilot_acc")
    else:
        add("station", "pilot_and_cooling_pumps", 45., "2 пилотные секции 4+8 см³/об, масляный насос охлаждения с мотором 1,5 кВт", "auxiliary_pumps")
        add("station", "pilot_accumulator_and_block", 40., "AX 9,3 л и обвязка", "pilot_acc")
    if "return" in corrections:
        add("station", "prefill", 26., "ZSF NG125, RE 20478 с. 6", "prefill125")
    else:
        add("station", "prefill", 15., "ZSF NG100, T-1.8 и RE 20478", "prefill")
    add("station", "metering_and_decompression", 105., "3 распределителя NG25 (пара, башмак, шибер), 1 NG25 ГЦ, декомпрессор NG32 и 2 вставки NG25", "large_valves")
    add("station", "pilot_checks_and_protection", 45., "пилотные блоки, relief, малая арматура и ответственные интерфейсы", "small_valves")

    add("station", "prefill_vessel", ring_kg(408, 400, 680) + 2 * ring_kg(408, 0, 12) + 10.,
        "цилиндр Ø400×680, стенка 4, днища 12, 85 л брутто и 65 л масла", "plain_weldment")
    add("station", "vented_tank", steel_kg(2 * (760 * 530 + 760 * 400 + 530 * 400) * 4) + 14.,
        "бак 760×530×400, стенка 4 мм, 120 л масла", "plain_weldment")
    lp_oil_L = 4. if spec.get("lp_L") else 0.
    add("station", "plant_oil", .87 * (65 + 120 + 18 + lp_oil_L),
        "л: подпитка 65, сливной бак 120, прочие цилиндры/разводка 18 и ГА НД при наличии", "oil")
    add("station", "cooler_circuit", 55., "25 кВт грязная точка T-2.5b, Bowman GL180-1428-3 и водяная обвязка", "cooler")
    add("station", "headers_filter_and_tubes", 118., "наполнение DN125, подпитка штока DN100, HP блок ≤1 л совместно с портами", "hydraulic_distribution")
    add("station", "base", 48., "лоток и рама насосов, ориентир T-1.8 42,35 кг", "plain_weldment")
    if spec.get("lp_L"):
        add("station", "work_accumulator", 35., "Parker EHV 10-330/90, 9,2 л газ, 34,98 кг по карточке поставщика", "work_acc")
        add("station", "work_accumulator_block", 20., "НД, отсечение NG25, разряд, обратный клапан и крепление", "work_acc_block")
    return tree, dict(frame=frame_checks, cylinder=cyl_checks, chamber=die_pressure_screen(), envelope=envelope_screen())


def cost_estimate(tree):
    cost_cfg = load_yaml("calc/T-1.9/cost_inputs.yaml")
    labor_EUR_h = cost_cfg["labor"]["EU_2025_EUR_h"] * cost_cfg["labor"]["shop_rate_multiplier"]
    rows = []
    for group, items in tree.items():
        for item, data in items.items():
            label = data["cost_class"]
            if label in cost_cfg["fabricated"]:
                rule = cost_cfg["fabricated"][label]
                material_EUR_kg = cost_cfg["plate_EUR_kg"] * rule["material_multiplier"]
                cost_EUR_kg = material_EUR_kg + labor_EUR_h * rule["shop_h_kg"]
                source = dict(method="оценка: метод — материал + норма времени по классу",
                              material_EUR_kg=material_EUR_kg, shop_h_kg=rule["shop_h_kg"],
                              cost_EUR_kg=cost_EUR_kg, source_ids=["steel_market", "labor"])
                cost_EUR = data["mass_kg"] * cost_EUR_kg
            else:
                source = cost_cfg["purchased"][label]
                cost_EUR = (source["cost_EUR_kg"] * data["mass_kg"]
                            if "cost_EUR_kg" in source else source["cost_EUR"])
            rows.append(dict(group=group, item=item, method=source, cost_EUR=cost_EUR))
    integration_EUR = cost_cfg["labor"]["assembly_h"] * labor_EUR_h
    direct_EUR = fsum(row["cost_EUR"] for row in rows) + integration_EUR
    total_EUR = direct_EUR * (1 + cost_cfg["manufacturing_overhead_fraction"])
    bounds = [total_EUR * factor for factor in cost_cfg["sensitivity_factors"]]
    return dict(items=rows, shop_rate_EUR_h=labor_EUR_h, integration_EUR=integration_EUR, direct_EUR=direct_EUR,
                overhead_EUR=total_EUR-direct_EUR, cost_EUR=total_EUR, sensitivity_EUR=bounds)


def cycle_budget(params, gate):
    cfg = params["cycle_model"]
    model, cylinder, settings, fill = configure(params, 300)
    sequence = motions(model, cylinder, cfg["process"]["bulk_density_kg_m3"], settings["prefill"])
    phases = {}
    ideal_times = {}
    n = 1200
    for name, motion in sequence.items():
        event = gate["phases"][name]
        duration_s = event["end_s"] - event["start_s"]
        dx_m = motion.stroke_m / n
        positions_m = [(i + .5) * dx_m for i in range(n)]
        areas_m2 = [motion.flow_area_m2 + motion.storage_area_m2(x) for x in positions_m]
        storage_and_swept_L = 1000 * (fsum(areas_m2) * dx_m + motion.entry_compress_m3)
        avg_delivery_L_min = 60 * storage_and_swept_L / duration_s
        # Quasi-static lower estimate for the specified pumps and paths. No
        # ramps or switching, and simultaneous tail motions each get full Q.
        # It deliberately does not claim feasibility or count charging time.
        ideal_flow_s = fsum(
            dx_m / min(motion.speed_at_m_s(x), settings["pump"].capacity_L_min(motion.pressure_bar(x)) / (60_000 * area))
            for x, area in zip(positions_m, areas_m2, strict=True))
        ideal_times[name] = ideal_flow_s
        phases[name] = dict(travel_mm=motion.stroke_m * 1000, demand_oil_L=storage_and_swept_L,
                            mean_delivery_L_min=avg_delivery_L_min, elapsed_s=duration_s,
                            peak_supply_bar=event["peak_supply_bar"], start_s=event["start_s"], end_s=event["end_s"],
                            ideal_flow_only_s=ideal_flow_s)
    p = cfg["process"]
    ideal_cycle_s = (fsum(ideal_times[x] for x in ("pre_down", "prefill", "regen", "press", "gate_open"))
                     + max(ideal_times["eject"] + ideal_times["return"], ideal_times["pre_up"], ideal_times["gate_close"])
                     + p["hold_s"] + p["unload_s"] + p["feed_s"])
    lp = cfg.get("lp")
    lp_available_L = 0.
    if lp:
        exponent = 1 / lp["exponent"]
        precharge_abs_bar = lp["precharge_bar"] + 1
        gas_fraction_low = (precharge_abs_bar / (lp["low_bar"] + 1))**exponent
        gas_fraction_high = (precharge_abs_bar / (lp["high_bar"] + 1))**exponent
        lp_available_L = lp["shell_L"] * (gas_fraction_low - gas_fraction_high)
    return dict(phases=phases, critical_path_s=gate["hydraulic_summary"]["stage_durations_s"],
                ideal_no_work_acc_no_ramp_cycle_s=ideal_cycle_s,
                actual_total_pump_oil_L=gate["total_pump_oil_L"],
                press_oil_at_or_above_180_bar_L=gate["hydraulic_summary"]["press_high_pressure_oil_L"],
                pressure_supply_300_bar_L_min=gate["hydraulic_summary"]["supply_at_300_bar_L_min"],
                average_bus_oil_heat_kW=gate["hydraulic_summary"]["oil_heat_kW"],
                lp_available_L=lp_available_L, lp_used_L=gate["lp_assist_L"],
                passive_fill=fill,
                geometry=dict(approach_mm=APPROACH_MM, feed_window_mm=[150, WINDOW_MM],
                              post_precompaction_max_kg_m3=model.dose_kg / (model.pre_section_m2 * model.height_m),
                              transfer_under_roof_mm=ROOF_MM, loaded_length_mm=1000 * model.die_length_m,
                              compression_mm=WINDOW_MM-1000 * model.die_length_m,
                              ejection_mm=EJECT_OVERTRAVEL_MM+1000 * model.die_length_m,
                              nominal_working_stroke_mm=WORKING_STROKE_MM, installed_stroke_mm=INSTALLED_STROKE_MM,
                              main_cap_swept_oil_L=area_mm2(BORE_MM)*WORKING_STROKE_MM/1e6,
                              main_annular_swept_oil_L=(area_mm2(BORE_MM)-area_mm2(ROD_MM))*WORKING_STROKE_MM/1e6,
                              shoe_travel_mm=model.pre_travel_m * 1000,
                              nominal_freeboard_mm=10.))

