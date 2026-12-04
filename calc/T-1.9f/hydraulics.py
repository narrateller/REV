"""Evaluate cycle and installed-power margins without changing the released gates."""

from copy import deepcopy
from math import fsum, pi

from ops.gates.cycle_model.decompression import pressure_decay
from ops.gates.cycle_model.decompression_hp import check_high_pressure
from ops.gates.cycle_model.decompression_lp import check_low_pressure

from mass_study import OIL_KG_L, plate_stock_kg
from prepare import TRIAL_ORIFICE_MM, TRIAL_UNLOAD_S


def gate_details(report):
    cycle, = [gate for gate in report['gates'] if gate['id']=='G-CYCLE']
    return cycle['details']


def by_density(report, density):
    row, = [entry for entry in gate_details(report)['feed_overlap_by_density'] if entry['bulk_density_kg_m3']==density]
    return row


def gate_summary(report, density):
    details = gate_details(report)
    row = by_density(report, density)
    return dict(criteria_version=report['criteria_version'], status={gate['id']:gate['status'] for gate in report['gates']},
                cycle_s=row['cycle_s'], conservative_cycle_s=details['cycle_s'], per_density_status=row['status'],
                installed_kW=details['installed_kW'], rms_envelope_kW=details['rms_power_kW'],
                peak_envelope_kW=details['peak_drive_power_kW'],
                X150_min_bar=details['pilot_x150_replay']['X150_min_bar'],
                maximum_physical_unload_ms=1000*details['decompression']['physical_min_unload_s'],
                dp_dt_bar_ms=details['decompression_hp']['dp_dt_bar_ms'],
                heat_kW=details['hydraulic_summary']['oil_heat_kW'],
                integration_delta_ms=1000*details['integration']['adjacent_delta_s'])


def hydraulic_study(cad, layout, params, criteria, estimate, bom, base, candidate):
    model = params['cycle_model']
    oil = model['oil']
    base_details = gate_details(base[90])
    cap_stats = base_details['decompression']
    geometry = layout['hydraulics']['routes']
    base_gate = {rho:gate_summary(data,rho) for rho,data in base.items()}
    candidate_gate = {rho:gate_summary(data,rho) for rho,data in candidate.items()}
    initial_press_bar = cap_stats['p_start_bar']
    proof_bar = params['main_cylinder']['p_relief_bar']
    extra_compliance_L = .09  # Appendix 16 in KD requirements, alternate head boundary
    rho_kg_m3 = oil['density_kg_m3']
    pressure_Pa = initial_press_bar*1e5
    release_curve = deepcopy(model['decompression'])
    orifice, = [row for row in release_curve['path'] if row['name']=='OR8']
    diameter_tolerance_mm = orifice['d_tol_plus_mm']

    def release(d_mm, cap_L, p_start_bar):
        orifice['d_mm'] = d_mm
        return pressure_decay(release_curve, density_kg_m3=rho_kg_m3, cap_volume_m3=cap_L/1000,
                              bulk_modulus_Pa=oil['bulk_modulus_Pa'], p_start_bar=p_start_bar)

    fill = base_details['fill']
    trial_shortening_mm = 10
    # Shorten the constant Ø100 mm leg. Leave diameters and crossover fixed in the sensitivity.
    bore, = [row for row in geometry if row['element']=='PF_B' and row['ID_mm']==100]
    bore_L_mm = abs(bore['points_mm'][1][2]-bore['points_mm'][0][2])
    volume_saving_L = pi/4*bore['ID_mm']**2*trial_shortening_mm/1e6
    fill_flow_L_min = fill['cap_intake_max_L_min']
    velocity_m_s = (fill_flow_L_min/60000)/(pi/4*(bore['ID_mm']/1000)**2)
    velocity_head_bar = rho_kg_m3*velocity_m_s**2/2e5
    axial_loss_saved_bar = model['valves']['fill_pipe']['darcy_factor']*trial_shortening_mm/bore['ID_mm']*velocity_head_bar
    clamp_width_mm, clamp_height_mm = layout['bodies']['PrefillBlock']['shape']['stock']['box_mm'][3:5]
    net_removed_steel_kg = plate_stock_kg(clamp_width_mm, clamp_height_mm, trial_shortening_mm) - volume_saving_L*7.85
    flow_at_high_pressure_L_min = base_details['hydraulic_summary']['supply_at_300_bar_L_min']
    delta_fill_ms = 60_000*volume_saving_L*(pressure_Pa/oil['bulk_modulus_Pa'])/flow_at_high_pressure_L_min
    release_delta_ms = 1000*(cap_stats['t_to_eject_entry_s']-release(orifice['d_mm'],cap_stats['cap_volume_L']-volume_saving_L,initial_press_bar)['t_to_eject_entry_s'])
    pf_block = dict(bore_mm=bore['ID_mm'], original_leg_length_mm=bore_L_mm, length_decrease_mm=trial_shortening_mm,
                    V_out_CAD_L=cad['volume']['V_out_L'], PF_B_CAD_L=cad['volume']['lines']['PF_B']['analytical_L'],
                    V_out_delta_L=-volume_saving_L, equivalent_dead_delta_L=-volume_saving_L,
                    oil_delta_kg=-volume_saving_L*OIL_KG_L, steel_delta_kg=-net_removed_steel_kg,
                    compression_time_delta_ms=-delta_fill_ms, physical_decompression_delta_ms=-release_delta_ms,
                    axial_loss_delta_bar=-axial_loss_saved_bar, local_loss_per_K_bar=velocity_head_bar,
                    K_reduction_sensitivity=.1, K_loss_delta_bar=-.1*velocity_head_bar,
                    unmodified_gate_minimum_line_losses_bar=model['valves']['line_loss_bar'],
                    limitation='Перемычка к Ø70,71 уменьшается с 19,64 до 9,64 мм. Не проверены порт, крепёж, расточка и жёсткость; геометрия только чувствительность.')

    worst_min_dia = release(TRIAL_ORIFICE_MM-diameter_tolerance_mm, cap_stats['cap_volume_L']+extra_compliance_L, proof_bar)
    # For impact, the smaller actual volume and upper diameter tolerance are the conservative combination.
    impact_case = release(TRIAL_ORIFICE_MM, cap_stats['cap_volume_L'], proof_bar)
    hp, trace = check_high_pressure(release_curve, oil, impact_case)
    free_s = TRIAL_UNLOAD_S-model['process']['valve_switch_s']
    lp = check_low_pressure(release_curve['discharge'],oil,model['tank']['ambient_bar'],trace,free_s)
    worst_time_s = model['process']['valve_switch_s']+max(worst_min_dia['t_to_release_guard_s'],worst_min_dia['t_to_eject_entry_s'])
    independent_release_pass = worst_time_s <= TRIAL_UNLOAD_S and hp['dp_dt_pass'] and hp['flow_pass'] and lp['passed']
    washer_steel_kg_mm = pi/4*(TRIAL_ORIFICE_MM**2-8.65**2)*7850/1e9
    # No material charge for the sub-gram diameter difference. Use the same quotation and machining operation.
    washer_trial = dict(d_mm=TRIAL_ORIFICE_MM, tolerance_mm=diameter_tolerance_mm,
                        minimum_dia_proof_with_extra_compliance_ms=1000*worst_time_s,
                        available_unload_ms=1000*TRIAL_UNLOAD_S, cap_compliance_extra_L=extra_compliance_L,
                        proof_bar=proof_bar, proof_dp_dt_bar_ms=hp['dp_dt_bar_ms'],
                        dp_dt_limit_bar_ms=hp['dp_dt_limit_bar_ms'], proof_flow_L_min=hp['Q_L_min_by_element'],
                        high_pressure_pass=hp['dp_dt_pass'] and hp['flow_pass'], low_pressure_pass=lp['passed'],
                        steel_removed_kg_per_mm_of_thickness=washer_steel_kg_mm,
                        independent_release_pass=independent_release_pass)

    pc_flow_L_min = estimate['station']['oil_flow_L_min']
    pc_pressure_bar = 9  # T-1.9e BOM circulation duty
    pc_new_kW = 1.1
    pc_expected_total_efficiency = .75  # screening; not a cooling pump rating
    pc_old_kW = 1.5
    pc_old_kg, pc_new_kg = 14, 13
    pc_new_RUB = 10730
    pc_old_RUB = 12133
    pc_shaft_screen_kW = pc_flow_L_min*pc_pressure_bar/(600*pc_expected_total_efficiency)
    cold_drop_limit_bar = 600*pc_new_kW*pc_expected_total_efficiency/pc_flow_L_min
    pilot = model['pilot']
    pilot_gross_L_min = sum(pilot['tandem_displacement_cm3_rev'])*pilot['tandem_rpm']/1000
    pilot_peak_kW = pilot_gross_L_min*pilot['max_load_bar']/(600*pilot['mech_efficiency'])
    shaft_left_kW = model['pump']['combined_shaft_limit_kW']-model['pump']['main_shaft_limit_kW']-pilot_peak_kW
    heat_design_kW = 1.20*base_gate[90]['heat_kW']
    power_rows = [dict(item='Циркуляционный привод PC', value_kW=pc_old_kW, source='circulation_bom', basis='ТЗ 60 л/мин при ≤9 бар; паспорт ESQ, 14 кг у аналога.'),
                  dict(item='Дозатор',value_kW=.750,source='historical_aux',basis='Унаследованная проектная мощность. МЧ-63 в BOM задаёт редуктор, паспорт мотора открыт.'),
                  dict(item='Низковольтное управление и катушки',value_kW=.084,source='historical_aux',basis='Наследование как квота RG/RT 0,060 + сигнализация/датчики 0,024. Строки A2-0 по изделиям открыты.'),
                  dict(item='Водяной клапан и интерфейс',value_kW=.035,source='historical_aux',basis='Прокси 0,018 катушка BB024DS и 0,017 интерфейс. Отдельный насос воды не назначен.'),
                  dict(item='Гидравлика пилота PX/PXA',value_kW=0,source='historical_aux',basis='Тандем связан с общим валом в G-CYCLE. Паспортная комплектация сквозного привода AH180 открыта.')]
    base_installed_kW = params['drive']['installed_kW']
    auxiliary_kW = base_installed_kW-params['drive']['motor_kW']
    residual_kW = auxiliary_kW-fsum(row['value_kW'] for row in power_rows)
    power_rows.append(dict(item='Унаследованный остаток',value_kW=residual_kW,source='historical_aux',
                           basis='1,184 кВт исторической квоты и 0,515 кВт разницы после перехода на воду. Соответствие потребителям сверить по спецификации A2-0.'))
    filter_price_RUB = [rub/3 for rub in bom['filters']['unit_cost_RUB']]
    add_pump_gross_RUB = [pc_new_RUB+price for price in filter_price_RUB]
    washer_deltas_ms = {rho:1000*(entry['cycle_s']-base_gate[rho]['cycle_s']) for rho,entry in candidate_gate.items()}
    passed = all(row['criteria_version']==7 and all(flag=='PASS' for flag in row['status'].values()) for row in candidate_gate.values())
    selected = passed and independent_release_pass and all(delta < 0 for delta in washer_deltas_ms.values())
    trial_rows = [
        dict(name='OR8 и выдержка', delta_cycle_ms=washer_deltas_ms, delta_installed_kW=0., delta_kg=0.,
             delta_RUB=0., status='кандидат для ГК, гейты и проверка 315 бар PASS' if selected else 'проверка продолжается',
             schematic='Диаметр существующей сменной шайбы и время в ПЛК. Число клапанов, насосов и сосудов прежнее.', sources=['kd','criteria','washer']),
        dict(name='PF_B короче на 10 мм', delta_cycle_ms=-delta_fill_ms, delta_installed_kW=0.,
             delta_kg=-net_removed_steel_kg-volume_saving_L*OIL_KG_L,
             delta_RUB=-net_removed_steel_kg*estimate['rates']['steel_RUB_kg']['plate'], status='чувствительность, проход не принят',
             schematic='Укорачивается вертикальный проход при Ø100 прежнем. Потери по длине падают, местные потери прежние. Расчёт металла без кредита по мехобработке.',sources=['layout','kd','estimate_base']),
        dict(name='Местные потери PF_B', delta_cycle_ms=0., delta_installed_kW=0., delta_kg=None, delta_RUB=None,
             status='чувствительность ΔK=−0,1. Фактический переход не выбран',
             schematic='Прирост давления всаса при прежнем ограничении скорости наполнения 0,42 м/с. Принято 0 мс зачётного эффекта. Фиксированные 4/3/4 бар в G-CYCLE не снижались.',sources=['layout','criteria']),
        dict(name='PC 1,1 кВт вместо 1,5', delta_cycle_ms=0., delta_installed_kW=pc_new_kW-pc_old_kW,
             delta_kg=pc_new_kg-pc_old_kg, delta_RUB=pc_new_RUB-pc_old_RUB,
             gross_motor_RUB=pc_new_RUB, comparison_motor_RUB=pc_old_RUB,
             status='недостаточно при 9 бар и η=0,75', schematic='Прежний контур. Привод и защита требуют проверки при холодном масле. Δ₽ по двум аналогам ESQ.',
             sources=['motor_esq','motor_esq_price','motor_pc_price','circulation_bom']),
        dict(name='Меньший электропривод пилота', delta_cycle_ms=None, delta_installed_kW=0., delta_kg=0., delta_RUB=0.,
             status='в G-CYCLE уже общий вал, отдельного номинала нет', schematic='Рабочая гидросхема прежняя. Уменьшение секций потребовало бы повторного баланса X150.', sources=['historical_aux','criteria']),
        dict(name='PC на общем валу', delta_cycle_ms=None, delta_installed_kW=-pc_old_kW,
             delta_kg=None, delta_RUB=None, status='по валу не проходит при одновременной нагрузке',
             schematic='Потребовались бы сквозной привод, проверка соосности и холодного пуска. Ветвь не зачтена.', sources=['circulation_bom','criteria']),
    ]
    installed_limit_kW = criteria['C-PWR-01']['max_installed_kW']
    return dict(base=base_gate, trial=candidate_gate, options=trial_rows, pf_block=pf_block, washer_trial=washer_trial,
                cycle_trial_selected=selected,
                baseline_cycle_margin_ms=1000*(5.95-base_gate[90]['cycle_s']),
                cycle_margin_ms=1000*(5.95-(candidate_gate[90] if selected else base_gate[90])['cycle_s']),
                installed_margin_kW=installed_limit_kW-base_installed_kW, installed_margin_increase_kW=0.,
                power_balance=dict(auxiliary_kW=auxiliary_kW, rows=power_rows, pc_shaft_screen_kW=pc_shaft_screen_kW,
                                   required_efficiency_at_9_bar=pc_flow_L_min*pc_pressure_bar/(600*pc_new_kW),
                                   cold_drop_limit_bar_at_eta_075=cold_drop_limit_bar, existing_screen_eta=pc_expected_total_efficiency,
                                   gross_pilot_L_min=pilot_gross_L_min, peak_pilot_shaft_kW=pilot_peak_kW,
                                   residual_shaft_at_peak_pilot_kW=shaft_left_kW,
                                   combined_shaft_excess_with_PC_kW=pc_shaft_screen_kW-shaft_left_kW,
                                   updated_design_heat_kW=heat_design_kW,
                                   previous_design_heat_kW=estimate['station']['design_heat_kW'],
                                   main_motor_kW=params['drive']['motor_kW']),
                new_node=dict(item='Низкопотерный фильтр ветви PC и 1,1 кВт ESQ 90S4 взамен штатного мотора',
                              filter_model_reference='RFA-100 (массовый аналог, КНР)', filter_mass_kg=1.7,
                              motor_mass_kg=pc_new_kg, gross_dry_kg=pc_new_kg+1.7,
                              gross_parts_range_RUB=add_pump_gross_RUB,
                              conservative_delta_kg_before_plumbing=pc_new_kg-pc_old_kg+1.7,
                              delta_parts_range_RUB_before_plumbing=[r-pc_old_RUB for r in add_pump_gross_RUB],
                              delta_installed_if_qualified_kW=-.4, delta_cycle_if_qualified_ms=0,
                              acceptance_needed='Проверить фильтр и весь тракт при загрязнении/холодном масле до ≤8,25 бар на 60 л/мин и теплопередачу. Если старый фильтр снимается, нужно вычесть его массу/цену. Обвязка сверх вилки.',
                              sources=['filter_mass','filter_cost','motor_esq','motor_esq_price']))
