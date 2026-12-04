"""Static and fatigue screens for the selected coaxial rapid drive."""

from math import log10, pi, sqrt

from stack import area_mm2


def strength(stack, base, proof_N):
    f = stack['fixed']
    p_MPa, Rp_MPa, Rm_MPa = 31.5, 650, 850
    E_MPa = 210000
    A_fast_mm2 = area_mm2(f['fast_bore_mm'])
    A_stem_mm2 = area_mm2(f['fast_stem_OD_mm'])
    A_return_mm2 = A_fast_mm2 - A_stem_mm2
    feed_d = f['fast_feed_bore_mm']
    feed_offset_mm = max(f['fast_feed_bore_centers_Y_mm'])
    stem_net_mm2 = A_stem_mm2-2*area_mm2(feed_d)
    wall_mm = f['fast_stem_OD_mm']/2-feed_offset_mm-feed_d/2
    ligament_ratio = (1+2*wall_mm/feed_d)**2
    # Lamé at the feed wall, added to Kt axial load for a conservative static screen.
    feed_hoop_MPa = p_MPa * (ligament_ratio+1)/(ligament_ratio-1)
    fast_proof_N = p_MPa*A_fast_mm2
    return_proof_N = p_MPa*A_return_mm2
    stem_axial_MPa = 3*fast_proof_N/stem_net_mm2
    surface = 1-.22*log10(25)*log10(2*Rm_MPa/400)
    endurance_MPa = .45*Rm_MPa*surface*10**(-1/15)/1.5
    factor_size = .85
    service_out_N = 112000 + 8000 + 350*5
    service_return_N = 40000 + 8000 + 350*5
    # Full stress range includes reversing service load plus cyclic pressure
    # in the drillings. Pressure upper-bounded by the opposite proof rating.
    service_a_MPa = (3*(service_out_N+service_return_N)/stem_net_mm2 + feed_hoop_MPa)/2
    service_m_MPa = (3*(service_out_N-service_return_N)/stem_net_mm2 + feed_hoop_MPa)/2
    sensitivity = .00035*Rm_MPa-.1

    # Main punch engaged in a retaining thread in the blind end of the rod;
    # the press force passes through the shoulder and the reverse force through the stem.
    # The M64 thread is an architectural size for the proof and the engagement budget.
    seat_mm2 = 149.6*59.6 - area_mm2(64)
    punch_contact_MPa = proof_N/seat_mm2
    punch_I_mm4 = 149.6*59.6**3/12
    euler_punch_N = pi**2*E_MPa*punch_I_mm4/(2*stack['punch_length_mm'])**2
    punch_thread_mm2 = area_mm2(64-.9382*4)
    punch_tensile_MPa = 1.15*return_proof_N/punch_thread_mm2
    shank_thread_shear_mm2 = pi*(64-1.08253*4)*stack["punch_joint_engagement_mm"]/2
    shank_shear_safety = Rp_MPa/(sqrt(3)*1.15*return_proof_N/shank_thread_shear_mm2)
    blind_floor_bending_MPa = .75*p_MPa*(32/stack["blind_floor_mm"])**2
    fatigue_thread_allow_MPa = .85*(150/64+45)
    punch_thread_amp_MPa = 1.15*service_return_N/(2*punch_thread_mm2)
    rod_net_mm2 = area_mm2(f['main_rod_OD_mm']) - A_fast_mm2
    outer_mm, bore_mm = f['neck_OD_mm'], f['main_bore_mm']
    beta = (outer_mm/bore_mm)**2
    hoop = p_MPa*(beta+1)/(beta-1)
    axial = p_MPa/(beta-1)
    barrel_vm_MPa = sqrt(((hoop-axial)**2+(axial+p_MPa)**2+(p_MPa+hoop)**2)/2)
    bore_root_gap_mm = f['main_bore_mm']/2-84-sqrt(2)*25
    stem_gap_mm = 84-sqrt(2)*25-f['fast_stem_OD_mm']/2
    cover = base['cylinders']['main_body']['values']
    pressure_bolts = cover['cover_bolts_quantity']
    bolt_d_mm, bolt_pitch_mm = 30, cover['cover_bolts_thread_M30_pitch_mm']
    bolt_area_mm2 = area_mm2(bolt_d_mm-.9382*bolt_pitch_mm)
    gross_force_N = area_mm2(bore_mm)*p_MPa
    bolt_preload_N, phi_cover, rated_MPa = 210_000,.30,30
    per_bolt_N = 1.15*gross_force_N/pressure_bolts
    service_each_N = per_bolt_N*rated_MPa/p_MPa
    bolt_allow_MPa = .85*(150/bolt_d_mm+45)
    cover_bolts = dict(number=pressure_bolts, thread_mm=[bolt_d_mm,bolt_pitch_mm], property_class='10.9',
                       preload_N=bolt_preload_N, phi_inherited=phi_cover, gross_bound_force_N=gross_force_N,
                       yield_safety=900*bolt_area_mm2/(1.1*bolt_preload_N+phi_cover*per_bolt_N),
                       clamp_residual_N=.9*bolt_preload_N-10000-.85*per_bolt_N,
                       fatigue_safety_screen=bolt_allow_MPa/(phi_cover*service_each_N/(2*bolt_area_mm2)),
                       max_phi_for_FKM=2*bolt_area_mm2*bolt_allow_MPa/service_each_N,
                       note='Расчёт стыка крышки по VDI 2230 на верхнюю оценку силы. Для серийного выпуска требуется реальное пятно и Phi. Болты не крепят ГЦ к раме.')
    return dict(
        proof_force_N=proof_N, fast_proof_N=fast_proof_N, fast_reverse_proof_N=return_proof_N,
        fast_cap_area_mm2=A_fast_mm2, fast_rod_area_mm2=A_stem_mm2, fast_return_area_mm2=A_return_mm2,
        effective_main_cap_area_mm2=area_mm2(f['main_bore_mm'])-A_stem_mm2,
        effective_main_annulus_area_mm2=area_mm2(f['main_bore_mm'])-area_mm2(f['main_rod_OD_mm']),
        rapid_stem=dict(net_mm2=stem_net_mm2, feed_wall_mm=wall_mm, ligament_between_feeds_mm=2*feed_offset_mm-feed_d,
                        axial_proof_MPa=stem_axial_MPa, local_hoop_proof_MPa=feed_hoop_MPa,
                        yield_safety=Rp_MPa/(stem_axial_MPa+feed_hoop_MPa),
                        FKM_screen=factor_size*endurance_MPa/(service_a_MPa+sensitivity*service_m_MPa),
                        cycles=10_000_000, Kt_screen=3, source='T-1.9d round2.py (FKM) + Lamé; 42CrMo4+QT Rp650/Rm850'),
        rod=dict(axial_proof_MPa=proof_N/rod_net_mm2, net_mm2=rod_net_mm2,
                 component_proof_pressures_MPa=dict(main_cap=p_MPa,nested=p_MPa),
                 FKM_notch_open='Корень глухой расточки, переход поршня, переток и разгрузка быстрых полостей через VR.'),
        barrel=dict(proof_vm_MPa=barrel_vm_MPa, yield_safety=355/barrel_vm_MPa, min_wall_mm=(outer_mm-bore_mm)/2),
        punch=dict(seat_mm2=seat_mm2, proof_contact_MPa=punch_contact_MPa,
                   yield_safety_min=min(Rp_MPa/punch_contact_MPa, euler_punch_N/proof_N),
                   euler_N=euler_punch_N, thread='M64×4, эскиз, глухая посадка в торце штока',
                   thread_proof_MPa=punch_tensile_MPa, thread_shear_safety=shank_shear_safety,
                   blind_floor_bending_MPa=blind_floor_bending_MPa, thread_FKM_screen=fatigue_thread_allow_MPa/punch_thread_amp_MPa),
        pressure_cover_bolts=cover_bolts,
        cap_holes=dict(radial_to_main_bore_mm=bore_root_gap_mm, radial_to_stem_mm=stem_gap_mm,
                       stress_and_FKM='Открыто: два отверстия Ø70,71, MA/MD и опора штока.'),
        qualification='Нет локальной верификации у выходов поперечных сверлений, уплотнений и переходов торца. Крышка потребует проверки отдельного узла.')
