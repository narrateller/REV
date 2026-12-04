"""Round 2 axial geometry, with X measured from the inside of the rear plate."""

from math import pi, sqrt


def area_mm2(diameter_mm):
    return pi * diameter_mm ** 2 / 4


def stack(layout, base):
    body = base['cylinders']['main_body']['values']
    rear = base['frame']['rear']['values']
    front = base['frame']['front']['values']
    columns = base['frame']['columns']['values']
    rapid = base['cylinders']['rapid']['values']
    barrel_OD_mm, bore_mm, barrel_length_mm = body['barrel_dimensions_mm']
    cap_OD_mm, cap_depth_mm, _ = body['head_OD_depth_PCD_mm']
    rod_OD_mm = body['rod_dimensions_mm'][0]
    fast_bore_mm = sqrt(rapid['count']) * rapid['bore_mm']
    fast_stem_mm = sqrt(rapid['count']) * rapid['rod_mm']
    effective_bore_mm, effective_rod_mm = bore_mm, rod_OD_mm
    bore_mm = sqrt(effective_bore_mm**2 + fast_stem_mm**2)
    rod_OD_mm = sqrt(effective_rod_mm**2 + fast_stem_mm**2)
    rear_mm = -rear['plate_mm'][2]
    collar_depth_mm = rear['main_collar_axial_mm']
    gland_inner_mm = rear_mm - cap_depth_mm
    bore_bottom_mm = gland_inner_mm - barrel_length_mm
    dead_mm = layout['hydraulics']['dead_bore_mm']
    strokes = layout['strokes']['main']
    chamber_length_mm = base['gate_params']['values']['chamber']['length_mm']
    gate_depth_mm = layout['interfaces']['I03']['clearances']['gate_stack_mm']
    piston_length_mm = layout['bodies']['MainRodAndPiston']['shape']['fuse'][1]['cylinder_mm'][4]
    # Preserve the accepted round 1 chamber and home datums. The new load path
    # is inside the rod and the stationary neck extends through the rear plate.
    nose_home_mm = rear_mm + dead_mm
    chamber_start_mm = nose_home_mm + strokes['installed_end_mm'] + 2 * dead_mm
    gate_start_mm = chamber_start_mm + chamber_length_mm
    front_mm = gate_start_mm + gate_depth_mm
    main_piston_home_mm = bore_bottom_mm + dead_mm
    nested_gland_length_mm = 25
    punch_joint_engagement_mm, blind_floor_mm = 40, 20
    blind_end_home_mm = nose_home_mm - punch_joint_engagement_mm - blind_floor_mm
    nested_piston_length_mm = 2*8 + 8 + 6
    nested_piston_front_mm = blind_end_home_mm - 40
    nested_piston_rear_mm = nested_piston_front_mm - nested_piston_length_mm
    guide_id_mm = rod_OD_mm + 4
    neck_ID_mm = 250
    old_span_mm = columns['clear_support_span_mm']
    # Studies below evaluate the unsupported crosshead with generous dimensions.
    # It cannot pass through the solid chamber or the rear plate/collar.
    poses = {}
    for pose, label in [('home', 'home_mm'), ('press_end', 'press_mm'),
                        ('eject', 'eject_mm'), ('installed_end', 'installed_end_mm')]:
        travel = strokes[label]
        piston_rear = main_piston_home_mm + travel
        nose = nose_home_mm + travel
        blind = blind_end_home_mm + travel
        gland_front = piston_rear + nested_gland_length_mm
        poses[pose] = dict(
            travel_mm=travel, piston_X_mm=[piston_rear, piston_rear + piston_length_mm],
            rod_head_X_mm=nose, punch_body_X_mm=[nose, chamber_start_mm + travel],
            punch_face_X_mm=chamber_start_mm + travel, fast_gland_X_mm=[piston_rear, gland_front],
            fast_return_oil_X_mm=[gland_front, nested_piston_rear_mm],
            fast_advance_oil_X_mm=[nested_piston_front_mm, blind],
            rod_to_chamber_axial_mm=chamber_start_mm - nose, rod_to_front_axial_mm=front_mm - nose,
            fast_piston_to_gland_axial_mm=nested_piston_rear_mm - gland_front,
            fast_piston_to_blind_axial_mm=blind - nested_piston_front_mm,
            main_piston_to_gland_axial_mm=gland_inner_mm - piston_rear - piston_length_mm)
    return dict(
        datum='X=0 внутренняя плоскость задней плиты; X к выдаче, Y/Z от оси ГЦ.',
        fixed=dict(rear_plate_X_mm=[rear_mm, 0], front_plate_X_mm=[front_mm, front_mm + front['plate_mm'][2]],
                   chamber_X_mm=[chamber_start_mm, gate_start_mm], gate_X_mm=[gate_start_mm, front_mm],
                   main_bottom_cover_X_mm=[bore_bottom_mm - cap_depth_mm, bore_bottom_mm],
                   main_bore_X_mm=[bore_bottom_mm, gland_inner_mm], main_gland_X_mm=[gland_inner_mm, rear_mm],
                   main_collar_X_mm=[0, collar_depth_mm], main_collar_OD_mm=rear['main_collar_ID_OD_mm'][1],
                   neck_X_mm=[rear_mm, collar_depth_mm], neck_OD_mm=barrel_OD_mm, neck_ID_mm=neck_ID_mm,
                   rear_plate_bore_mm=rear['bore_mm'], main_cap_OD_mm=cap_OD_mm, main_bore_mm=bore_mm,
                   main_rod_OD_mm=rod_OD_mm, nose_guide_ID_mm=guide_id_mm,
                   effective_main_bore_mm=effective_bore_mm, effective_main_rod_mm=effective_rod_mm,
                   fast_stem_OD_mm=fast_stem_mm, fast_stem_X_mm=[bore_bottom_mm, nested_piston_front_mm],
                   fast_piston_X_mm=[nested_piston_rear_mm, nested_piston_front_mm], fast_bore_mm=fast_bore_mm,
                   fast_feed_bore_mm=24, fast_feed_bore_centers_Y_mm=[-16, 16]),
        poses=poses, clear_span_before_mm=old_span_mm, clear_span_mm=front_mm,
        column_extension_mm=front_mm - old_span_mm, sleeve_extension_mm=front_mm - old_span_mm,
        stack_shortfall_mm={'before':40 + strokes['eject_mm'] - (old_span_mm - chamber_length_mm),
                            'after':max(0, -min(p['rod_to_chamber_axial_mm'] for p in poses.values()))},
        main_rod_length_mm=nose_home_mm - main_piston_home_mm,
        punch_length_mm=chamber_start_mm - nose_home_mm,
        punch_joint_engagement_mm=punch_joint_engagement_mm, blind_floor_mm=blind_floor_mm,
        gaps_mm=dict(fast_piston_to_gland_axial=min(p['fast_piston_to_gland_axial_mm'] for p in poses.values()),
                     fast_piston_to_blind_axial=min(p['fast_piston_to_blind_axial_mm'] for p in poses.values()),
                     external_fast_shell_count=0, rod_in_neck_radial=(neck_ID_mm - rod_OD_mm)/2,
                     neck_in_plate_radial=(rear['bore_mm'] - barrel_OD_mm)/2),
        sources=dict(plate_and_barrel='calc/T-1.9d/a2-0_base.yaml#frame, #cylinders.main_body',
                     strokes='design/layout.a20.yaml#strokes',
                     chamber='calc/T-1.9d/params/params.a2-0_base.yaml#chamber; design/layout.a20.yaml#interfaces.I03',
                     home='T-1.9e круг 1: X головки = тыл задней плиты + донный зазор; вход камеры через 396 + 30 от головки.',
                     mount='Круг 2: несущая втулка Ø345/250 проходит сквозь Ø350, бурт Ø440×70 на внутренней плоскости.',
                     nested='Площади 2×Ø80/50. Букса 25 = 10 мм под направляющую + 10 уплотнение + 5 монтаж. Поршень 30 = 2×8 направляющие + 8 уплотнение + 6 перемычки. Home 40 мм назначен с запасом. Торец штока 40 мм резьбы + 20 мм до масла. Пакеты до привязки каталогов.'))
