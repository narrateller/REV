"""Annular plate comparison (Roark 11.2, free inner / simply supported outer)."""

from math import hypot, log10, pi, sqrt

import numpy as np
from scipy.integrate import solve_ivp


def annulus(inner_mm, outer_mm):
    return pi*(outer_mm**2-inner_mm**2)


def ring(load_N, t_mm, loaded_mm):
    a_mm = hypot(230, 230)
    b_mm = 175
    E_MPa, nu = 210000, .30
    G_MPa = E_MPa/(2*(1+nu))
    D_N_mm = E_MPa*t_mm**3/(12*(1-nu**2))
    r0_mm, r1_mm = loaded_mm

    def derivatives(r_mm, u):
        theta, Mr, delta = u
        effective_load = max(0, min(1, (r_mm*r_mm-r0_mm*r0_mm)/(r1_mm*r1_mm-r0_mm*r0_mm)))
        Q_N_mm = -load_N*effective_load/(2*pi*r_mm)
        section_A, section_I = 1, 1
        D = D_N_mm*section_I
        return [-Mr/D-nu*theta/r_mm,
                Q_N_mm-(1-nu)*Mr/r_mm-D*(1-nu**2)*theta/r_mm**2,
                theta + Q_N_mm/(5/6*G_MPa*t_mm*section_A)]

    def solve(theta):
        return solve_ivp(derivatives, (b_mm,a_mm), (theta,0,0), max_step=.25,
                         rtol=2e-8, atol=1e-10, dense_output=True)

    m0, m1 = (solve(theta).y[1,-1] for theta in (0,1e-3))
    solution = solve(-m0/(m1-m0)*1e-3)
    r_mm = np.linspace(b_mm,a_mm,1001)
    theta, Mr, delta = solution.sol(r_mm)
    delta -= delta[-1]
    section_A, section_I = 1, 1
    Mt = nu*Mr-D_N_mm*section_I*(1-nu**2)*theta/r_mm
    stress_r_MPa = 6*Mr/(t_mm*t_mm*section_I)
    stress_t_MPa = 6*Mt/(t_mm*t_mm*section_I)
    q_N_mm = load_N*np.clip((r_mm*r_mm-r0_mm*r0_mm)/(r1_mm*r1_mm-r0_mm*r0_mm),0,1)/(2*pi*r_mm)
    shear_MPa = q_N_mm/(t_mm*section_A)
    vm_MPa = np.sqrt(stress_r_MPa**2+stress_t_MPa**2-stress_r_MPa*stress_t_MPa+3*shear_MPa**2)
    return dict(load_radii_mm=loaded_mm,support_radius_mm=a_mm,
                maximum_deflection_mm=float(max(abs(delta))), Pm_plus_Pb_MPa=float(vm_MPa.max()),
                bending_plus_average_shear_radius_mm=float(r_mm[np.argmax(vm_MPa)]), at_200_mm_MPa=float(np.interp(200,r_mm,vm_MPa)))


def plate_comparison(proof_N, base):
    rear = base['frame']['rear']['values']
    thickness_mm = rear['plate_mm'][2]
    # Two opposed shoulders capture an as-baseline rear plate. The ring
    # installs from the chamber side, and the gland flange seats at the rear.
    old = ring(proof_N, thickness_mm, [175, 220])
    new = ring(proof_N, thickness_mm, [175, 220])
    rapid = base['cylinders']['rapid']['values']
    reverse_N = 31.5 * rapid['count'] * annulus(rapid['rod_mm']/2, rapid['bore_mm']/2)
    outer_mm, root_mm, ID_mm, pitch_mm, engaged_mm = 345, 335, 250, 8, 64
    preload_N = 250_000
    p_bearing_MPa = (proof_N + preload_N) / (annulus(175,220) - 2 * 15 * 110)
    torque_Nm = preload_N * (.175 * pitch_mm + .577 * 341 * .12 + .12 * 395 / 2) / 1000
    # Bounding fraction for the first engaged flank in a steel ring. Joint
    # fatigue remains sensitive to the actual rolled/machined root geometry.
    first_fraction = .33
    root_area_mm2 = annulus(ID_mm/2, root_mm/2)
    first_flank_shear_area_mm2 = pi * root_mm * pitch_mm / 2
    flank_shear_MPa = (proof_N + preload_N) * first_fraction / first_flank_shear_area_mm2
    root_normal_MPa = 3 * (proof_N + preload_N) / root_area_mm2
    root_vm_MPa = hypot(root_normal_MPa, sqrt(3) * flank_shear_MPa)
    root_amp_MPa = hypot(3 * proof_N / root_area_mm2,
                         sqrt(3) * proof_N * first_fraction / first_flank_shear_area_mm2) / 2
    Rm_MPa = 850
    surface = 1 - .22 * log10(25) * log10(2 * Rm_MPa / 400)
    endurance_MPa = .45 * Rm_MPa * surface * 10**(-1/15) / 1.5
    mount = dict(reaction='сжатие в опорной паре бурт — передний торец задней плиты',
                 reverse_reaction='сжатие в опорной паре фланец буксы — задний торец задней плиты',
                 flange_bolts_count=0, vdi2230_mounting_bolts='не применимо: прижим резьбовым кольцом, две ответные опорные плоскости',
                 neck_thread_major_mm=outer_mm, neck_thread_root_mm=root_mm, neck_ID_mm=ID_mm,
                 pitch_mm=pitch_mm, engagement_mm=engaged_mm, preload_N=preload_N, torque_estimate_Nm=torque_Nm,
                 p_bearing_MPa=p_bearing_MPa, p_G_MPa=490,
                 reverse_N=reverse_N, neck_root_vm_MPa=root_vm_MPa, neck_yield_safety=650/root_vm_MPa,
                 neck_FKM_screen=endurance_MPa/(root_amp_MPa+(.00035*Rm_MPa-.1)*(root_vm_MPa-root_amp_MPa)),
                 collar_pressure_nominal_MPa=proof_N/annulus(175,220),
                 qualification='Эскизный расчёт корня. Форму резьбы, заход, монтажный ключ и фактическую долю нагрузки первого витка подтвердить. Исходный напорный крепёж крышек ГЦ отдельный.')
    return dict(old=old, new=new, deflection_ratio=new['maximum_deflection_mm']/old['maximum_deflection_mm'],
                Pm_plus_Pb_ratio=new['Pm_plus_Pb_MPa']/old['Pm_plus_Pb_MPa'], fea_required=False,
                scaled_rear_deflection_mm=rear['peak_deflection_mm'], scaled_rear_Pm_plus_Pb_MPa=106.3,
                scaled_yield_safety=265/106.3, inherited_FKM_min=1.06,
                mount=mount, reverse_N=reverse_N, limitation='Пятно, порты и плита T-1.9d сохранены. Перепроверить распределение контакта при деталировке резьбового бурта.')
