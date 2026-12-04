"""Pressure inventory and incremental compliance of the round 2 stack."""

from math import dist, fsum, pi, sqrt

from scipy.integrate import quad


def area_mm2(d_mm):
    return pi * d_mm ** 2 / 4


def channel_geometry(stack, layout):
    depth_mm = stack['fixed']['main_bottom_cover_X_mm'][1] - stack['fixed']['main_bottom_cover_X_mm'][0]
    ids = {k: v['ID_mm'] for k, v in layout['hydraulics']['routes'].items()}
    # Local X=0 at the cap wet face. The vertical valve bolts onto a
    # cross-drilled block in contact with the rear head, without a remote elbow.
    branch_mm = sqrt(2) * 50
    header_x_mm = -depth_mm-70

    def line(name, a, b, d=None, **tags):
        return dict(element=name, A_mm=a, B_mm=b, diameter_mm=d or ids[name], **tags)

    return [
        line('P0', [-155, 54, -220], [-105, 54, -220]),
        line('HP', [-105, 54, -220], [-105, 54, -150]),
        line('MH', [-105, 54, -150], [-105, 54, -90]),
        line('MA', [-105, 54, -90], [0, 54, -90], 40),
        line('MD_A', [-95, -54, -90], [0, -54, -90]),
        line('MD_A', [-95, -54, -90], [-95, -54, -175]),
        line('MD_A', [-95, -54, -175], [-95, -54, -202], 40, source='Huade LC40: 27 mm to seat'),
        line('PF_B', [header_x_mm, -84, 0], [0, -84, 0], branch_mm, source='Split of D100, branch 1'),
        line('PF_B', [header_x_mm, 84, 0], [0, 84, 0], branch_mm, source='Split of D100, branch 2'),
        line('PF_B', [header_x_mm, -84, 0], [header_x_mm, 84, 0], branch_mm, source='Transverse header'),
        line('PF_B', [header_x_mm, 0, 0], [header_x_mm, 0, 55], 100, source='Vertical Bell mounting'),
        line('PF_B', [header_x_mm, 0, 55], [header_x_mm, 0, 77], 130,
             source='Estimate seat-side cup: 130 mm wet envelope, 22 mm (half 44 mm catalog F)'),
    ]

def volume(channels, stack, plate, params, layout, base):
    rows = {}
    for channel in channels:
        length_mm = dist(channel['A_mm'], channel['B_mm'])
        row = rows.setdefault(channel['element'], dict(length_mm=0, gross_L=0, intersection_correction_L=0))
        row['length_mm'] += length_mm
        row['gross_L'] += area_mm2(channel['diameter_mm']) * length_mm / 1e6

    # Terminating bores meet at centreline in the two equal-diameter elbows.
    rows['MD_A']['intersection_correction_L'] = (40 / 2)**3 * 4 / 3e6
    rows['HP']['intersection_correction_L'] = (50 / 2)**3 * 4 / 3e6
    rows['MA']['intersection_correction_L'] = (40 / 2)**3 * 4 / 3e6
    R_mm, r_mm = 50, sqrt(2)*25
    feed_joint_mm3 = quad(lambda y: 4 * sqrt((R_mm**2 - y*y) * (r_mm**2 - y*y)), 0, r_mm)[0]
    rows['PF_B']['intersection_correction_L'] = (2 * r_mm**3 * 4 / 3 + feed_joint_mm3) / 1e6
    for row in rows.values():
        row['analytical_L'] = row['gross_L'] - row['intersection_correction_L']
    V_out_L = fsum(r['analytical_L'] for r in rows.values())

    cfg = layout['hydraulics']['axial_compliance_inputs']
    p_MPa = params['main_cylinder']['p_relief_bar'] / 10
    A_mm2 = area_mm2(params['main_cylinder']['bore_mm'])
    force_N = A_mm2 * p_MPa
    E_MPa = cfg['E_MPa']
    sleeve_outer_mm, sleeve_inner_mm = base['frame']['columns']['values']['sleeve_OD_ID_mm']
    bolt_body_mm = cfg['column_body_length_mm'] + stack['column_extension_mm']
    effective_thread_d_mm = cfg['column_thread_diameter_mm'] - cfg['thread_stress_diameter_coefficient'] * cfg['column_thread_pitch_mm']
    C_b_mm_N = (bolt_body_mm / area_mm2(cfg['column_body_diameter_mm']) +
                cfg['column_thread_length_total_mm'] / area_mm2(effective_thread_d_mm)) / E_MPa
    C_s_mm_N = stack['clear_span_mm'] / (E_MPa * (area_mm2(sleeve_outer_mm) - area_mm2(sleeve_inner_mm)))
    force_each_N = force_N / cfg['column_count']
    preload_N = base['frame']['columns']['values']['preload_per_N'] * .90 - 20_000
    phi = C_s_mm_N / (C_s_mm_N + C_b_mm_N)
    extension_mm = force_each_N / (1 / C_b_mm_N + 1 / C_s_mm_N)
    residual_N = preload_N - (1 - phi) * 1.15 * force_each_N
    assert residual_N > 0, 'Sleeves separate at the relief setting'

    f = stack['fixed']
    neck_ext_mm = force_N * (f['neck_X_mm'][1] - f['neck_X_mm'][0]) / (
        E_MPa * (area_mm2(plate["mount"]["neck_thread_root_mm"]) - area_mm2(f['neck_ID_mm'])))
    deformations_mm = dict(columns_with_sleeves=extension_mm, rear_plate=plate['scaled_rear_deflection_mm'],
                           front_plate=cfg['front_deflection_mm'], compression_mount_neck=neck_ext_mm)
    K_eff_Pa = params['cycle_model']['oil']['bulk_modulus_Pa']
    V_comp_L = K_eff_Pa / (p_MPa * 1e6) * A_mm2 * fsum(deformations_mm.values()) / 1e6
    home = stack['poses']['home']
    A_stem_mm2, A_rapid_mm2 = map(area_mm2, (f['fast_stem_OD_mm'], f['fast_bore_mm']))
    cylinder_dead_L = (area_mm2(f["main_bore_mm"]) - A_stem_mm2) * layout['hydraulics']['dead_bore_mm'] / 1e6
    stem_feed_length_mm = f['fast_piston_X_mm'][1] - f['main_bottom_cover_X_mm'][0]
    nested_L = dict(advance=A_rapid_mm2 * dist_1d(home['fast_advance_oil_X_mm']) / 1e6,
                    return_chamber=(A_rapid_mm2 - A_stem_mm2) * dist_1d(home['fast_return_oil_X_mm']) / 1e6,
                    stem_feeds=2 * area_mm2(f['fast_feed_bore_mm']) * stem_feed_length_mm / 1e6)
    # Main cap and annulus preserve their legacy areas through the physical
    # Ø274.27 / Ø193.39 cylinder. During pressing the nested chambers float
    # at tank pressure and are isolated from the cap circuit.
    fixed_dead_L = cylinder_dead_L
    return dict(V_out_L=V_out_L, V_comp_L=V_comp_L, cap_dead_L=fixed_dead_L + V_out_L + V_comp_L,
                cylinder_dead_L=cylinder_dead_L, nested_dead_L=nested_L, fixed_dead_L=fixed_dead_L,
                parts=rows, channels=channels, force_N=force_N, pressure_MPa=p_MPa, K_eff_Pa=K_eff_Pa,
                incremental_deflections_mm=deformations_mm, column_stiffness_N_mm=1 / C_b_mm_N,
                sleeve_stiffness_N_mm=1 / C_s_mm_N, bolt_load_share=phi, sleeve_residual_N=residual_N,
                prefill_block_envelope_mm=[140,270,120], measurement_limitations='Сверления PF на эскизе; полость SVF под седлом по огибающей. Быстрые полости в плавающем режиме на рабочем ходе, в V_out не входят.',
                physical_min_cap_dead_L=fixed_dead_L + V_comp_L)


def dist_1d(interval):
    return interval[1] - interval[0]
