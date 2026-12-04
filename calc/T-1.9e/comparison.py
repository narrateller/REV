"""Architecture comparison and filling checks from fixed source inputs."""

from math import sqrt

from mass import STEEL_KG_PER_MM3
from stack import area_mm2


def prefill(params, previous_gate, cap_dead_L):
    setup = params['cycle_model']
    rapid = setup['rapid_pair']
    valves = setup['valves']
    tank = setup['tank']
    amain_mm2 = area_mm2(params['main_cylinder']['bore_mm'])
    extend_mm2 = rapid['count']*area_mm2(rapid['bore_mm'])
    rod_mm2 = rapid['count']*area_mm2(rapid['rod_mm'])
    vmax_m_s = max(valves['rapid_feed_metering_L_min'] / rod_mm2,
                   valves['rapid_out_metering_L_min'] / extend_mm2) / .06
    Q_L_min = amain_mm2 * vmax_m_s * .06
    Q_return_L_min = amain_mm2 * valves['rapid_back_metering_L_min'] / (extend_mm2 - rod_mm2)
    drop_catalog_bar = .3
    drop_legacy_bar = .135+(.3-.135)*Q_L_min/1600
    channel_v_m_s = Q_L_min / (.06*area_mm2(100))
    rho_kg_m3 = setup['oil']['density_kg_m3']
    dynamic_bar = rho_kg_m3*channel_v_m_s**2/2e5
    k = 2.0 + .035*(.234/(sqrt(2)*.05)+.055/.1)
    loss_head_bar = k*dynamic_bar
    cap_abs_nominal_bar = previous_gate['cap_intake_min_abs_bar'] - (drop_catalog_bar-drop_legacy_bar) - loss_head_bar
    return_drop_screen_bar = k*rho_kg_m3*(Q_return_L_min/(.06*area_mm2(100)))**2/2e5
    buffer_min_L = 1.5*(amain_mm2*params['main_cylinder']['stroke_mm']/1e6+cap_dead_L)+(
        area_mm2(params['main_cylinder']['rod_mm'])*params['main_cylinder']['stroke_mm']/1e6)
    stem_oil_speed_m_s = valves['rapid_out_metering_L_min']/(.06*area_mm2(24))
    stem_line_dp_bar = (2+.035*.591/.024)*rho_kg_m3*stem_oil_speed_m_s**2/2e5
    return dict(stem_oil_speed_m_s=stem_oil_speed_m_s, stem_line_dp_bar=stem_line_dp_bar, model='Bell SVF-100-21C', supplier='Bell Fluidtechnics, Mumbai, India',
                manufacturer_url='https://bellhyd.com/products/pre-fill-valve/pre-fill-valves-svfsvf/',
                pressure_rating_bar=400, operating_rating_scope='со стальным SVF и обоймой на 400 бар',
                max_flow_L_min=1600, smaller_DN80_flow_L_min=1000, mass_kg=12.3, design_fill_speed_m_s=vmax_m_s,
                intake_Q_L_min=Q_L_min, return_Q_L_min=Q_return_L_min,
                throat_velocity_m_s=channel_v_m_s, valve_dp_screen_bar=drop_catalog_bar,
                extra_header_drop_bar=loss_head_bar, cap_intake_abs_bar=cap_abs_nominal_bar,
                cap_intake_min_abs_bar=tank['minimum_abs_bar'],
                capacity_and_intake_pass=(Q_L_min<=1600 and Q_return_L_min<=1600
                                          and cap_abs_nominal_bar>=tank['minimum_abs_bar']),
                return_outlet_bar=previous_gate['cap_exhaust_bar']+return_drop_screen_bar,
                exhaust_max_bar=valves['mf_exhaust_budget_bar'],
                cap_intake_without_pressurised_vessel_abs_bar=cap_abs_nominal_bar-(tank['gauge_bar']-tank['band_bar']),
                vessel_oil_L=tank['oil_L'], buffer_min_L=buffer_min_L,
                budget_FOB_analog_RUB=321*82.838, supplier_quote_RUB=None, supplier_lead_days=None,
                installation='Вертикально на угловом сверлёном блоке, A сверху, B вниз, X сбоку; держатель и фланец на 400 бар.',
                open='Характеристика Δp–Q и объём пилота Bell для масла базы; цена и срок Bell. Расчёт потерь с Δp ≤0,3 бар по SVF-100 класса.')


def compare(tree, estimate, stack, strength, gate):
    # Allow the transverse option only its blocking thickness. It has a
    # horizontal load plane through the cylinder axes and a solid bridge,
    # so the bridge cannot enter the chamber.
    f = stack['fixed']
    pp_mm = stack['clear_span_before_mm']
    rapid_axis_mm = 280
    bridge_height_mm = 160
    Rp_MPa = 355
    fast_N = strength['fast_proof_N']/2
    moment_N_mm = fast_N*(rapid_axis_mm-75)
    bridge_t_mm = sqrt(6*moment_N_mm/(bridge_height_mm*(Rp_MPa/1.5)))
    cap_body_r_mm = f['main_cap_OD_mm']/2
    rapid_body_r_mm = 102/2
    clearance_radial_mm = rapid_axis_mm-cap_body_r_mm-rapid_body_r_mm
    margin_mm = 5
    min_span_mm = (f['main_collar_X_mm'][1]+margin_mm+bridge_t_mm+
                   stack['poses']['installed_end']['travel_mm']+margin_mm +
                   f['front_plate_X_mm'][0]-f['chamber_X_mm'][0])
    bridge_mass_kg = (2*rapid_axis_mm)*bridge_height_mm*bridge_t_mm*STEEL_KG_PER_MM3
    new_extension = min_span_mm-pp_mm
    delta_columns_sleeves_kg = new_extension * (
        tree['changes']['frame.columns']['delta_kg']+tree['changes']['frame.sleeves']['delta_kg']) / stack['column_extension_mm']
    stock_rates = estimate['rates']['steel_RUB_kg']
    delta_cost_RUB = (bridge_mass_kg+delta_columns_sleeves_kg)*stock_rates['plate']
    punch_delta = tree['changes']['tooling.punch_and_carriage']
    service_out_n = 121750 / 2
    service_reverse_n = 49750 / 2
    bending_proof_MPa = moment_N_mm/(bridge_height_mm*bridge_t_mm**2/6)
    service_alt_MPa = bending_proof_MPa*(service_out_n+service_reverse_n)/(2*fast_N)
    service_mean_MPa = bending_proof_MPa*(service_out_n-service_reverse_n)/(2*fast_N)
    fkm_allow_MPa = .45*450*.75*10**(-1/15)/1.5
    bridge_fkm = fkm_allow_MPa/(2*(service_alt_MPa+(.00035*450-.1)*service_mean_MPa))

    # AHP180 at idle synchronous speed and 100% volumetric efficiency
    # provides an optimistic lower bound for a main-only regenerative system.
    Q_pump_upper_L_min = 180*1500/1000
    old_main_bore_mm = f['effective_main_bore_mm']
    old_rod_mm = f['effective_main_rod_mm']
    area_rod_mm2 = area_mm2(old_rod_mm)
    area_ann_mm2 = area_mm2(old_main_bore_mm)-area_rod_mm2
    phases = gate['phases']
    reference = gate['cycle_s']
    replacements = {}
    for phase, area in [('prefill', area_rod_mm2), ('eject', area_rod_mm2), ('return', area_ann_mm2)]:
        phase_info = phases[phase]
        replacements[phase] = dict(min_s=phase_info['travel_mm']*area*60/(Q_pump_upper_L_min*1e6),
                                   measured_s=phase_info['end_s']-phase_info['start_s'])
    critical_gain_s = fsum_phase_time(replacements)
    steel_saving_kg = -tree['changes']['tooling.rapid_cylinders']['delta_kg']
    budget_saving_RUB = -tree['changes']['tooling.rapid_cylinders']['delta_RUB']
    return dict(
        coaxial=dict(choice=True, extension_mm=stack['column_extension_mm'], mass_delta_kg=tree['delta_kg'],
                     cost_delta_RUB=estimate['known_delta_RUB'],
                     static_safety_min=min(strength['rapid_stem']['yield_safety'],strength['punch']['yield_safety_min']),
                     FKM_screen=strength['rapid_stem']['FKM_screen'],
                     phases='Площади 10 053 / 3927 / 6126 мм² как у пары. Фактические потери Ø24 и утечки требуют подтверждения.',
                     complexity='Один спец-ГЦ, нет пары покупных ГЦ и траверсы. Хон, сверление, шлифовка у подрядчика, арматура A2-0.',
                     source='US2516924A, рис. 1; JP2655102B2, fig. 1'),
        transversal=dict(choice=False, extension_min_mm=new_extension, mass_of_bridge_kg=bridge_mass_kg,
                         added_columns_and_bridge_kg=delta_columns_sleeves_kg+bridge_mass_kg,
                         added_columns_and_bridge_RUB=delta_cost_RUB,
                         net_accounted_delta_kg=delta_columns_sleeves_kg+bridge_mass_kg+punch_delta["delta_kg"],
                         net_accounted_delta_RUB=delta_cost_RUB+punch_delta["delta_RUB"],
                         connector_radial_gap_mm=clearance_radial_mm, yield_safety_screen=Rp_MPa/bending_proof_MPa,
                         FKM_screen=bridge_fkm, bridge_thickness_min_mm=bridge_t_mm,
                         phases='Площади и лимиты прежние. Движущаяся масса при эскизе растёт.',
                         complexity='Два серийных или заказных ГЦ, траверса и увеличенные колонны. Объёмы и цены прямых добавок от T-1.9d.',
                         source='US3172261A с. 3 и US3888168A рис. 1'),
        regenerative=dict(choice=False, extension_mm=stack['column_extension_mm'],
                          removed_fast_cylinders_kg=steel_saving_kg, removed_fast_cylinders_RUB=budget_saving_RUB,
                          disjoint_hydraulic_time_penalty_s=critical_gain_s,
                          indicative_cycle_s=reference+critical_gain_s, min_phase_times=replacements,
                          fast_feed_area_mm2=area_rod_mm2, return_area_mm2=area_ann_mm2,
                          static_safety_main_body_ref=2.67, FKM_frame_ref=1.06,
                          complexity='Один обычный ГЦ и регенеративная арматура; упрощение, но площади и лимиты фаз меняются.',
                          source='EP0501596A2, раздел Differential circuit; D-GK-46 / T-1.9d'),
    )


def fsum_phase_time(phases):
    return sum(row['min_s'] - row['measured_s'] for row in phases.values())
