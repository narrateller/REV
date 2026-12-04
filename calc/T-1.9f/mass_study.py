"""Reconcile the skeleton and calculate detailing and mass candidates."""

from collections import Counter
from math import dist, fsum, pi, sqrt


STEEL_KG_MM3 = 7850 / 1e9
OIL_KG_L = .87
GRAVITY_M_S2 = 9.81
E_MPA = 210_000
GROUPS = {
    'Рама': 'frame.', 'ГЦ': 'main_cylinder.', 'Камера': 'tooling. wear. new.punch_guide',
    'Станция': 'station. new.prefill_vessel_shell_change', 'Трубы и рукава': '',
    'Подача и бункер': 'periphery.feed periphery.outlet_and_reserve',
    'Ограждения': 'periphery.guards', 'Электрика': 'periphery.electrical',
    'Краска и грунт': '', 'Масло': '',
}
PAINTED = {
    'Рама': ('RearPlate', 'FrontPlate', 'BaseFrame'),
    'ГЦ': ('MainTube', 'RearHead', 'RodHead', 'CylinderCollar'),
    'Камера': ('ChamberAndRoof', 'ShoeMount', 'PunchGuide', 'ShoeCylinder', 'GateCylinder'),
    'Станция': ('VentedTank', 'StationBase', 'PrefillVessel', 'PrefillBlock', 'PressureBlock'),
    'Подача и бункер': ('HopperAndDoser', 'FeedChuteCasing', 'BriquetteOutlet'),
    'Ограждения': ('GuardsClosed',),
}


def plate_stock_kg(width_mm, height_mm, thickness_mm):
    return width_mm * height_mm * thickness_mm * STEEL_KG_MM3


def annulus_mm2(outer_mm, inner_mm):
    return pi / 4 * (outer_mm**2 - inner_mm**2)


def group_for(key):
    if key in {'main_cylinder.oil', 'station.plant_oil', 'new.prefill_vessel_oil_change'}:
        return 'Масло'
    if key == 'station.headers_filter_and_tubes':
        return 'Трубы и рукава'
    return next(group for group, prefixes in GROUPS.items() if key.startswith(tuple(prefixes.split())))


def inventory(cad, layout, areas, cable_length_m):
    mass = cad['mass']
    ledger = mass['rows'] | mass['additions']
    group_kg = dict.fromkeys(GROUPS, 0.)
    accounted = []
    for key, row in ledger.items():
        group = group_for(key)
        group_kg[group] += row['cad_kg']
        accounted.append(dict(ledger_row=key, node=group, mass_kg=row['cad_kg'], bodies=row['bodies']))
    assert abs(fsum(group_kg.values()) - mass['mass_skeleton_kg']) < 1e-8

    # Lengths are estimating envelopes from released CAD, including the actual moving strokes.
    route_rows = layout['hydraulics']['routes']
    main_envelope_m = max(areas['GuardsClosed']['envelope_mm']) / 1000
    wiring_height_m = areas['GuardsClosed']['envelope_mm'][2] / 1000
    internal_run_m = main_envelope_m + wiring_height_m
    sensor_circuits = {'ГЦ': 2, 'Камера': 4, 'Станция': 5, 'Подача и бункер': 2, 'Ограждения': 2}
    main_base_kg = 10.882  # base 4x16, 10 m in the paired T-1.9d budget
    main_new_kg = 16.181
    upgrade_kg = main_new_kg - main_base_kg
    assert abs(ledger['periphery.electrical']['cad_kg'] - 75 - upgrade_kg) < 1e-8

    growth = []

    def add(node, item, kg, method, *sources, **basis):
        growth.append(dict(node=node, item=item, growth_kg=kg, method=method, sources=list(sources), inputs=basis))

    add('Рама', 'Такелажные рымы машины', 4 * 1.65,
        'Массовый ориентир по каталогу на 4 места крепления. Рымы оснастки уже в wear. Проверить углы, ЦТ и местную прочность.',
        'lift', count=4, unit_kg=1.65, single_WLL_kg=4500)
    # Interface allowances use solid shank/head proxies and are kept away from ledger head and column fasteners.
    bolt_M12_kg = (pi/4*12**2*40 + (sqrt(3)/2)*18**2*8 + annulus_mm2(24, 13)*2.5)*STEEL_KG_MM3
    bolt_M8_kg = (pi/4*8**2*25 + (sqrt(3)/2)*13**2*5.3 + annulus_mm2(16, 8.4)*1.6)*STEEL_KG_MM3
    bracket_kg = .103  # GN 970-STB-30-30-60-B, catalogue mass analogy.
    for node, sessions in {'Камера': 2, 'Станция': 4, 'Подача и бункер': 2}.items():
        add(node, 'Наружный монтажный крепёж', sessions * 4 * bolt_M12_kg,
            'Четыре крепежа на монтажное сопряжение. Геометрия М12×40, головки и шайбы. Крепёж крышек/колонн/вкладышей исключён.',
            'layout', 'fastener', 'washer_standard', n_interfaces=sessions, per_interface=4, unit_kg=bolt_M12_kg)
    for node, count in sensor_circuits.items():
        add(node, 'Датчики и наружные монтажные планки', count * (bolt_M8_kg*2 + bracket_kg + .15),
            'Количество каналов по положению штоков, межблокировкам и контролю станции. Массы датчика и планки по каталогам.',
            'layout', 'kd', 'sensor', 'bracket', 'fastener', 'washer_standard', count=count, bracket_unit_kg=bracket_kg, sensor_cap_kg=.15)

    count_tray = 2
    tray_kg_m = .8
    field_cable_m = sum(sensor_circuits.values()) * internal_run_m
    add('Электрика', 'Полевой контрольный кабель', field_cable_m*.183,
        'На канал прямоугольная огибающая вдоль машины + подъём. Силовой 4×25 уже в 80,299 кг.',
        'layout', 'control_cable', 'main_cable', length_m=field_cable_m, kg_m=.183,
        installed_main_cable_m=cable_length_m, accounted_main_cable_kg=main_new_kg)
    add('Электрика', 'Лотки полевой проводки', count_tray*3*tray_kg_m,
        'Два каталожных отрезка по 3 м для основной трассы и ответвлений.', 'dkc', count=count_tray,
        unit_length_m=3, kg_m=tray_kg_m)

    by_name = {line['element']: line for line in route_rows if line['element'] in {'P_supply', 'PF_A', 'MB'}}
    route_length_m = {name: fsum(dist(a, b) for a, b in zip(row['points_mm'], row['points_mm'][1:]))/1000
                      for name, row in by_name.items()}
    assert len(route_length_m) == 3
    # Retain the rigid pipe/header quota. Reserve flexible tails for the two port pairs outside the released routes.
    hose_length_m = 2 * fsum((max(areas[name]['envelope_mm'])/1000 + pi*.135)
                             for name in ('ShoeCylinder', 'GateCylinder'))
    added_ports = 8
    added_oil_L = pi/4*.019**2 * hose_length_m * 1000
    adapter_wrench_mm, adapter_length_mm = 30, 87.1
    adapter_kg = pi/4*(2*adapter_wrench_mm/sqrt(3))**2*adapter_length_mm*STEEL_KG_MM3
    add('Трубы и рукава', 'Гибкие хвосты подпрессовки и шибера с наконечниками',
        hose_length_m*1.16 + added_ports*adapter_kg,
        'По паре портов на ГЦ башмака и шибера. Длина огибающей ГЦ плюс полукруг минимального радиуса. РВД 420 бар как массовый аналог. Наконечник по сплошной цилиндрической огибающей каталога.',
        'layout', 'hose', 'hose_fittings', length_m=hose_length_m, kg_m=1.16, fittings=added_ports, adapter_kg=adapter_kg,
        adapter_wrench_mm=adapter_wrench_mm, adapter_length_mm=adapter_length_mm,
        accounted_rigid_route_lengths_m=route_length_m)
    count_clamps = sum(len(line['points_mm']) for line in by_name.values())
    add('Трубы и рукава', 'Крепления магистралей и опоры', count_clamps * (2*bracket_kg + 2*bolt_M12_kg),
        'Одна опора на конец или поворот трассы. Пара каталожных планок и М12 на опору.',
        'layout', 'bracket', 'fastener', 'washer_standard', count=count_clamps, length_m=route_length_m, bracket_unit_kg=bracket_kg)
    add('Масло', 'Заправка дополнительных гибких хвостов', added_oil_L*OIL_KG_L,
        'Цилиндрический объём нового РВД. В исходной строке 15,376 кг линий и арматуры сохранены.',
        'layout', 'hose', inner_mm=19, length_m=hose_length_m, added_oil_L=added_oil_L)

    guard_components = layout['bodies']['GuardsClosed']['shape']['compound']
    guard_skins_m2 = 0.
    for item in guard_components:
        shell = item.get('stock', item)['box_mm'][3:]
        area_mm2 = max(shell[i]*shell[j] for i, j in ((0, 1), (0, 2), (1, 2)))
        for hole in item.get('voids', []):
            dims = hole['box_mm'][3:]
            area_mm2 -= max(dims[i]*dims[j] for i, j in ((0, 1), (0, 2), (1, 2)))
        guard_skins_m2 += area_mm2 / 1e6
    # At sketch level the 90 kg allowance covers the skins and hinges as an assembly.
    # Low-carbon 0.7 mm sheet is a check of the allowance, not a released guard thickness.
    guard_skin_example_kg = guard_skins_m2 * .7e-3 * 7850
    label_mm = [38,77,.5]
    label_kg = label_mm[0]*label_mm[1]*label_mm[2]*2700/1e9
    add('Ограждения', 'Опоры защитных панелей и таблички', 8*(bracket_kg + 2*bolt_M8_kg) + 6*label_kg,
        'Две наружные опоры на сторону. Каталожные таблички для четырёх сторон, щита и паспорта машины. Листы и дверная фурнитура под квотой 90 кг.',
        'layout', 'kd', 'bracket', 'nameplate', 'fastener', 'washer_standard', mount_count=8, label_count=6, label_mm=label_mm, guard_skins_m2=guard_skins_m2,
        example_0_7mm_sheet_kg=guard_skin_example_kg, example_1mm_sheet_kg=guard_skins_m2*.001*7850)

    painted_m2 = {node: fsum(areas[name]['total_surface_m2'] for name in names) for node, names in PAINTED.items()}
    # Add a deliberately conservative film mass to the full measured stock areas, including hidden faces.
    wet_L_m2 = 2*.080/.63
    add('Краска и грунт', 'Эпоксидный грунт и верхний слой', fsum(painted_m2.values())*wet_L_m2*1.3*.79,
        'Полные поверхности выбранных тел FreeCAD × два сухих слоя 80 мкм × верхняя масса сухого остатка и нижняя доля твёрдых по объёму. Геометрический верх для перечисленных тел.',
        'layout', 'paint_film', painted_surface_m2=painted_m2, wet_L_m2=wet_L_m2,
        wet_density_kg_L=1.3, weight_solids_fraction=.79, dry_volume_solids_fraction=.63)
    coverage = {
        'Крепёж и уплотнения силового узла': ['frame.nuts_and_washers', 'main_cylinder.fasteners_seals_and_small_parts', 'wear.retaining_strips_fasteners_and_lift_eyes'],
        'Трубы, арматура и фильтры': ['station.headers_filter_and_tubes'],
        'Ограждения и двери': ['periphery.guards'], 'Бункер, дозатор, кожух и лоток': ['periphery.feed', 'periphery.outlet_and_reserve'],
        'Шкаф и учёт кабеля': ['periphery.electrical'],
        'Заправка': ['main_cylinder.oil', 'station.plant_oil', 'new.prefill_vessel_oil_change'],
        'Мелкие детали арматуры и опоры сосудов': ['station.pilot_checks_and_protection', 'station.prefill_vessel', 'new.prefill_vessel_shell_change'],
        'Такелаж оснастки': ['wear.retaining_strips_fasteners_and_lift_eyes'],
        'Краска и грунт': [],
    }
    return dict(accounted=accounted, coverage={label: [dict(row=k, kg=ledger[k]['cad_kg']) for k in keys]
                                               for label, keys in coverage.items()}, growth=growth, grouped_skeleton_kg=group_kg)


def strip(p_MPa, span_mm, t_mm):
    """Independent simply supported unit strip, uniform transverse pressure."""
    return dict(stress_MPa=.75*p_MPa*(span_mm/t_mm)**2,
                deflection_mm=5*p_MPa*span_mm**4/(32*E_MPA*t_mm**3))


def beam(mid_load_N, span_mm, I_mm4, section_depth_mm, mass_kg):
    stiffness_N_mm = 48*E_MPA*I_mm4/span_mm**3
    return dict(stress_MPa=mid_load_N*span_mm/4/(I_mm4/(section_depth_mm/2)),
                deflection_mm=mid_load_N/stiffness_N_mm,
                loaded_frequency_Hz=sqrt(stiffness_N_mm*1000/mass_kg)/(2*pi))


def reservoirs(cad, layout, estimate, params):
    tank = layout['bodies']['VentedTank']['shape']
    _, _, _, _, length_mm, height_mm = tank['stock']['box_mm']
    _, _, oil_bottom_mm, inner_width_mm, inner_length_mm, inner_height_mm = tank['voids'][0]['box_mm']
    thermal = estimate['station']
    hydro_proof_MPa = 1.5 * OIL_KG_L*1000*GRAVITY_M_S2*inner_height_mm/1e9
    sides = strip(hydro_proof_MPa, inner_height_mm, 3.)
    saved_kg = 2*plate_stock_kg(length_mm, inner_height_mm, 1.)
    weld_shear_MPa = hydro_proof_MPa*length_mm*inner_height_mm/(2*length_mm*3*.707)
    assert sides['stress_MPa'] < 235/1.5

    # Full static tank and content allocated as a midspan strip, with a separate substrate/mode check still needed.
    tank_and_oil_kg = thermal['tank_kg'] + thermal['vented_oil_L']*OIL_KG_L
    stance = layout['bodies']['StationBase']['shape']['compound'][1]['box_mm'][3:]
    stance_width_mm, stance_span_mm, stance_mm = stance
    stance_kg = plate_stock_kg(stance_width_mm, stance_span_mm, stance_mm - 10)
    mount = beam(tank_and_oil_kg*GRAVITY_M_S2, stance_span_mm, stance_width_mm*10**3/12, 10, tank_and_oil_kg)
    rotational_Hz = params['cycle_model']['pump']['motor_rpm'] / 60
    mount.update(rotational_Hz=rotational_Hz, mains_Hz=50, support_geometry='Пролёт по полной огибающей, геометрия рёбер и опор не задана')

    suction_peak_L_min = params['drive']['pump_max_flow_L_min']
    diffuser = next(line for line in layout['hydraulics']['routes'] if line['element'] == 'DFBD')
    diffuser_z_mm = diffuser['points_mm'][-1][2]
    oil_checks = []
    for drain_L in (0, 20):
        fill_L = thermal['vented_oil_L'] - drain_L
        min_L = fill_L - thermal['rod_sweep_L']
        min_level_mm = min_L * 1e6/(inner_width_mm*inner_length_mm)
        submerged_mm = oil_bottom_mm + min_level_mm - diffuser_z_mm
        # Cp follows the base temperature drop at the declared cooling flow.
        cp_kJ_kg_K = thermal['design_heat_kW']/(thermal['oil_flow_L_min']/60*OIL_KG_L*thermal['oil_drop_K'])
        oil_checks.append(dict(drain_L=drain_L, working_min_L=min_L, min_level_mm=min_level_mm,
                               diffuser_submergence_mm=submerged_mm, residence_at_cooling_flow_s=60*min_L/thermal['oil_flow_L_min'],
                               residence_at_peak_suction_s=60*min_L/suction_peak_L_min,
                               tank_only_no_cooling_K_min=60*thermal['design_heat_kW']/(fill_L*OIL_KG_L*cp_kJ_kg_K),
                               suction_port_height_mm=None, cp_kJ_kg_K=cp_kJ_kg_K,
                               minimum_level_for_baseline_submerged_diffuser_mm=diffuser_z_mm+10-oil_bottom_mm,
                               max_suction_center_mm_if_required_head_mm={head: min_level_mm-head for head in (50,100)}))

    vessel = cad['vessel']
    partition_mm = vessel['envelope']['end_wall_mm']
    partition_kg = plate_stock_kg(length_mm, height_mm, partition_mm)
    removed_kg = cad['mass']['rows']['station.prefill_vessel']['cad_kg'] + cad['mass']['additions']['new.prefill_vessel_shell_change']['cad_kg']
    no_pressure_abs_bar = vessel['suction_at_control_min_abs_bar']-vessel['control_min_gauge_bar']
    shared = dict(partition_mm=[length_mm, height_mm, partition_mm], partition_kg=partition_kg,
                  removed_vessel_with_mounts_kg=removed_kg, savings_upper_kg=removed_kg-partition_kg,
                  required_total_gross_L=thermal['vented_tank_gross_L']+vessel['gross_L'],
                  minimum_gauge_bar=vessel['suction_min_abs_bar']-no_pressure_abs_bar,
                  control_min_gauge_bar=vessel['control_min_gauge_bar'], atmospheric_suction_abs_bar=no_pressure_abs_bar,
                  required_suction_abs_bar=vessel['suction_min_abs_bar'], at_regulator_min_abs_bar=vessel['suction_at_control_min_abs_bar'],
                  gas_headspace_L=vessel['gas_reserve_L'], closed_gas_min_p_abs_bar=
                  (params['cycle_model']['tank']['ambient_bar']+vessel['control_min_gauge_bar'])*
                  (vessel['gas_reserve_L']/(vessel['gas_reserve_L']+vessel['working_sweep_L']))**1.4,
                  partition_screen=strip(vessel['limit_gauge_bar']*.1, height_mm, partition_mm))
    return dict(side_panels=dict(proof_uniform_MPa=hydro_proof_MPa, saved_kg=saved_kg, span_mm=inner_height_mm,
                                 sides=sides, edge_weld_shear_MPa=weld_shear_MPa,
                                 kept=['дно 4 мм', 'крышка 4 мм', 'торцы 4 мм', 'перегородки', 'узлы креплений']),
                mount=dict(saved_kg=stance_kg, **mount), oil=oil_checks, common_divider=shared)


def frame_base_screen(cad, layout, params):
    # T-1.9 frame_screen: 2 web plates, 1280×200×12. Centred windows keep symmetry of the section.
    count, t_mm, h_mm, win_height_mm, win_length_mm = 2, 12, 200, 65, 250
    I_mm4 = count*t_mm*(h_mm**3-win_height_mm**3)/12
    cg_span_mm = 1280
    feet = layout['bodies']['BaseFrame']['shape']['compound'][-2:]
    narrow_support_mm = abs((feet[1]['box_mm'][1]+feet[1]['box_mm'][4]/2)-
                            (feet[0]['box_mm'][1]+feet[0]['box_mm'][4]/2))
    total_kg = cad['mass']['mass_skeleton_kg']
    drive = params['cycle_model']['mechanics']
    accel_load_N = drive['crosshead_mass_kg']*drive['crosshead_accel_m_s2'] + drive['gate_mass_kg']*drive['gate_accel_m_s2']
    envelope_z_mm = 1790  # G-ENV T-2.10
    indicator = beam(total_kg*GRAVITY_M_S2, cg_span_mm, I_mm4, h_mm, total_kg)
    return dict(saved_kg=count*4*plate_stock_kg(win_length_mm, win_height_mm, t_mm), section_I_mm4=I_mm4,
                span_mm=cg_span_mm, gravity_service=indicator, lumped_acceleration_N=accel_load_N,
                gravity_CG_offset_limit_from_center_mm=narrow_support_mm/2-accel_load_N*envelope_z_mm/(total_kg*GRAVITY_M_S2),
                limitations='Нет сварных соединений, раскладки опор, эксцентриситета и мод системы. Локальная модальность и передача изгиба от ГЦ открыты.')


def reserve_study(cad, layout, estimate, inherited, params, criteria, plate):
    rate = estimate['rates']
    thin_rate = rate['steel_RUB_kg']['thin']*(1+rate['stock_waste_fraction']['thin'])
    plate_rate = rate['steel_RUB_kg']['plate']*(1+rate['stock_waste_fraction']['plate'])
    tanks = reservoirs(cad, layout, estimate, params)
    base = frame_base_screen(cad, layout, params)
    rows = []

    def candidate(node, name, kg, rub, status, complexity, verification, sources):
        rows.append(dict(node=node, item=name, delta_kg=-kg, delta_RUB=rub, status=status,
                         applied=status == 'подтверждено', kg_per_RUB=kg/abs(rub) if rub else None,
                         complexity=complexity, verification=verification, sources=sources))

    candidate('Станция', 'Две длинные стенки сливного бака 4→3 мм', tanks['side_panels']['saved_kg'],
              -tanks['side_panels']['saved_kg']*thin_rate, 'подтверждено',
              'Тот же раскрой и швы, 0 новых деталей, без мехобработки и ТО. Сменить режим сварки тонкого листа.',
              tanks['side_panels'], ['layout', 'estimate_base', 'beam_method'])
    candidate('Станция', 'Плита под сливной бак 15→10 мм', tanks['mount']['saved_kg'],
              -tanks['mount']['saved_kg']*plate_rate, 'оценка', 'Замена заготовки, прежние швы и число деталей. Подрамник мотора исключён.',
              tanks['mount'], ['layout', 'estimate_base', 'beam_method'])
    candidate('Рама', 'Окна в двух продольных щеках основания', base['saved_kg'], 2*rate['shop_RUB_h'], 'оценка',
              'Вырезы при прежнем раскрое, сварка и число деталей прежние.', base, ['layout', 'frame_base'])

    rear_t_mm = 185
    rear = cad['mass']['rows']['frame.rear_plate']['cad_kg']
    rear_kg = rear*(200-rear_t_mm)/200
    raw_rear_kg = plate_stock_kg(680, 640, 200-rear_t_mm)
    mesh_count = len(plate)
    plate_ok = mesh_count == 12 and all(row['flange_deflection_mm'] <= .15 and
        row['static_factor'] >= criteria['C-STR-01']['min_safety_factor_yield'] and
        min(row['bore_FKM_margin'], row['local_check_FKM_margin'], *row['washer_FKM_margin'].values()) >= 1 and
        max(row['nut_mean_MPa'], row['plate_mean_MPa']) <= 490 and abs(row['equilibrium_error_pct']) < .5 for row in plate)
    thread_end_mm = layout['bodies']['Column1']['shape']['fuse'][0]['cylinder_mm'][4]
    relocation_mm = 200-rear_t_mm
    bore_mm = params['main_cylinder']['bore_mm']
    proof_force_N = pi/4*bore_mm**2*params['main_cylinder']['p_relief_bar']*.1
    thread_stress_area_mm2 = pi/4*(72-.9382*4)**2  # M72×4, ISO metric stress diameter (D-GK-46).
    upper_preload_N, load_share = 572000, .35
    incremental_force_N = proof_force_N/4*load_share
    metrics = dict(case_count=mesh_count, all_FEA_limits_pass=plate_ok, existing_rear_thread_engagement_mm=thread_end_mm,
                   required_position_shift_mm=relocation_mm, remaining_full_engagement_on_existing_stem_mm=thread_end_mm-relocation_mm,
                   nominal_thread_proof_MPa=(upper_preload_N+incremental_force_N)/thread_stress_area_mm2,
                   nominal_thread_amplitude_MPa=incremental_force_N/(2*thread_stress_area_mm2),
                   thread_stress_area_mm2=thread_stress_area_mm2, pressure_proof_bar=params['main_cylinder']['p_relief_bar'],
                   fatigue_cycles=int(float(criteria['C-FAT-01']['min_cycles'])), min_stock_Rp_MPa=265, min_stock_Rm_MPa=450,
                   design_surface_Rz_um=25,
                   limitation='Для полного зацепления 50 мм сместить границу М72 четырёх колонн. Нужен повторный расчёт резьбы по VDI 2230/C-FAT-01 и проектное решение вместо D-GK-46.')
    candidate('Рама', 'Задняя плита CAD 200→185 мм', rear_kg, -raw_rear_kg*rate['steel_RUB_kg']['plate'],
              'требует D, инженерный' if plate_ok else 'оценка',
              'Та же обработка плиты, перемещение накатанной резьбы четырёх колонн с тем же числом операций. Сертификат Rp≥265 / Rm≥450 на 185 мм.',
              metrics, ['layout', 'fem_method', 'rear_fea'])

    shoe = layout['bodies']['PrepressShoe']['shape']['box_mm'][3:]
    stock_kg = plate_stock_kg(*shoe)
    load_N = pi/4*params['precompaction']['cylinder']['bore_mm']**2*params['main_cylinder']['p_relief_bar']*.1
    candidate('Камера', 'Массовая квота башмака против его плиты', 64-2*stock_kg, 0, 'оценка',
              'Сначала разложить квоту, сопоставить узлы башмака и крепления.',
              dict(stock_kg=stock_kg, envelope_kg=2*stock_kg, proof_cylinder_force_N=load_N,
                   strip=strip(load_N/(shoe[0]*shoe[1]), shoe[1], shoe[2]), unresolved='Передача силы через пятно штока, направляющие и ресурс.'),
              ['layout', 'kd'])
    shoe_mount = layout['bodies']['ShoeMount']
    upright, flange = (item['box_mm'] for item in shoe_mount['shape']['stock']['fuse'])
    bore = shoe_mount['shape']['voids'][0]['cylinder_mm']
    assert upright[2]+upright[-1]==flange[2] and bore[2]==flange[2] and bore[4]==flange[-1]
    mount_metal_kg = plate_stock_kg(*upright[3:])+plate_stock_kg(*flange[3:])-pi/4*bore[3]**2*bore[4]*STEEL_KG_MM3
    mount_allowance_kg = shoe_mount['equivalent_mass_kg']
    mount_upper_kg = mount_allowance_kg-mount_metal_kg
    candidate('Камера', 'Опора цилиндра подпрессовки по габаритным телам CAD', mount_upper_kg, 0, 'оценка',
              'Две сварные заготовки. Действительная толщина и число косынок открыты. Ценовой кредит до деталировки отсутствует.',
              dict(baseline_allowance_kg=mount_allowance_kg, drawing_stock_kg=mount_metal_kg,
                   proof_cylinder_force_N=load_N, limitation='Расхождение квоты с телами CAD. Нужны КЭ кронштейна, опорной плиты и зоны крепления крыши.'),
              ['layout', 'kd'])
    cylinder_head_kg = next(b['mass_kg'] for b in cad['mass']['rows']['main_cylinder.two_heads']['bodies'] if b['name']=='RodHead')
    for row in inherited['rows']:
        name = row['node']
        if 'крышка 95' in name:
            kg = min(-row['delta_kg'], cylinder_head_kg*(10/95))
            rub = row['delta_RUB']*kg/(-row['delta_kg'])
            candidate('ГЦ', name, kg, rub, 'оценка', row['complexity'], row['verification'], ['old_reserves', 'layout'])
        elif any(token in name for token in ('внешние углы', 'коллекторы и трубопровод', 'общая плита')):
            candidate('Рама' if 'плит' in name and 'Рама' in name else 'Станция', name, -row['delta_kg'],
                      row['delta_RUB'], 'оценка', row['complexity'], row['verification'], ['old_reserves', 'layout'])
        elif any(token in name for token in ('симметричная выборка', 'периферия вне')):
            candidate('Камера' if 'Крыша' in name else 'ГЦ', name, -row['delta_kg'], row['delta_RUB'],
                      'отклонён C-MASS-01', row['complexity'], row['verification'], ['old_reserves', 'criteria'])

    shared = tanks['common_divider']
    common_build_RUB = 16*rate['shop_RUB_h']  # 16 shop hours in T-1.9e mass.reserve_study, before material.
    candidate('Станция', 'Сосуд наполнения с общей перегородкой', shared['savings_upper_kg'],
              common_build_RUB - shared['savings_upper_kg']*plate_rate, 'требует D, инженерный',
              'Один общий сварной корпус, остаются две герметичные по отношению друг к другу камеры. Нужны газовая арматура, проверка швов и доливки.',
              shared | {'integration_allowance_RUB': common_build_RUB, 'price_basis': 'Квота работ T-1.9e, отдельно вычтен металл. Открыта цена дополнительных наружных стенок.'},
              ['old_reserve_cost', 'layout', 'kd'])
    candidate('Масло', 'Слив 20 л из атмосферного бака', 20*OIL_KG_L, 0, 'требует D, инженерный',
              '0 деталей. Первая закупка остаётся одной бочкой.',
              {'cases': tanks['oil'], 'consumable_saving_RUB': [20*OIL_KG_L*197,20*OIL_KG_L*394],
               'risk': 'Диффузор открывается над уровнем, сокращается время отделения воздуха. Проверить перенос всаса, уровень при цикле и холодный пуск.'},
              ['estimate_base', 'layout', 'reservoir_handbook', 'oil'])
    status_order = ('подтверждено', 'оценка', 'требует D, инженерный', 'отклонён C-MASS-01')
    rows.sort(key=lambda r: (status_order.index(r['status']), r['kg_per_RUB'] is not None, -(r['kg_per_RUB'] or 0)))
    return dict(rows=rows, counts=dict(Counter(r['status'] for r in rows)),
                totals_kg_by_status={status: -fsum(r['delta_kg'] for r in rows if r['status']==status) for status in status_order},
                overlap='Оценки и инженерные D не складывать с бюджетом. Углы плит пересекаются с уменьшением толщины. Сосуд и слив масла проверяются раздельно.',
                tanks=tanks, base=base)
