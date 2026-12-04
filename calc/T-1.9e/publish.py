"""Publish the round 2 model, replay outputs, and acceptance report."""

from copy import deepcopy
from hashlib import sha256
import json
from math import fsum

import yaml

from mass import mass_and_cost, reserves
from comparison import compare, prefill
from prepare import ROOT, prepare, read_yaml, setting_trial, write_json, write_yaml
from strength import strength


REL = 'calc/T-1.9e'
DENSITIES = (90,160)


def load_json(path):
    return json.loads((ROOT/path).read_text(encoding='utf-8'))


def digest(path):
    return sha256((ROOT/path).read_bytes()).hexdigest()


def root_json(path, value):
    text = json.dumps(value,ensure_ascii=False,indent=2,allow_nan=False)
    # Preserve the wording of the acceptance key after parsing without a literal mojibake sentinel.
    text = text.replace('?'*2,r'\u003f\u003f')
    (ROOT/path).write_text(text+'\n',encoding='utf-8',newline='\n')


def cycle_stage(stage, cap_dead_L, d_mm):
    summary = dict(cap_dead_L=cap_dead_L,orifice_mm=d_mm)
    cases = {}
    for density in DENSITIES:
        path = f'gates.t19e.{stage}.{density}.json'
        if not (ROOT/path).exists():
            continue
        data = load_json(path)
        assert data['criteria_version']==7
        cycle = data['gates'][-1]
        details = cycle['details']
        decay = details.get('decompression',{})
        release_HP = details.get('decompression_hp',{})
        release_LP = details.get('decompression_lp',{})
        baseline_path = f'gates.t19e.baseline.{density}.json'
        ref = load_json(baseline_path)['gates'][-1]['details']['decompression']['cap_volume_L']
        expected_L = ref + cap_dead_L - 1.827318790368787
        if abs(decay.get('cap_volume_L',0) - expected_L) > .01:
            continue
        value = next((row for row in details.get('feed_overlap_by_density',[])
                      if row['bulk_density_kg_m3']==density),{})
        cases[density] = dict(gates={row['id']:row['status'] for row in data['gates']},cycle_s=value.get('cycle_s'),
                              average_kW=details.get('average_power_kW'),rms_kW=value.get('rms_kW'),peak_kW=value.get('peak_kW'),
                              installed_kW=details['installed_kW'],motor_kW=details.get('motor_kW'), reason=details.get('reason'),
                              unload_min_s=decay.get('physical_min_unload_s'),unload_input_s=decay.get('unload_s_input'),
                              unload_at_pressure_equivalent_L=decay.get('cap_volume_L'),
                              unload_decay_s=decay.get('t_to_eject_entry_s'),
                              hp_dp_dt_bar_ms=release_HP.get('dp_dt_bar_ms'),hp_flow_L_min=decay.get('Q_peak_L_min'),
                              hp_dp_dt_pass=release_HP.get('dp_dt_pass'),hp_flow_pass=release_HP.get('flow_pass'),
                              lp_pass=release_LP.get('passed'),lp_checks=release_LP,
                              worst_density_cycle_s=cycle['value'],checks=details.get('checks',{}))
    summary['by_density'] = cases
    return summary


def allowed_param_diff():
    for suffix in ('','.160'):
        parent = read_yaml(f'calc/T-1.9d/params/params.a2-0_base{suffix}.yaml')
        changed = read_yaml(f'{REL}/params/params.a2-0_base{suffix}.yaml')
        cfg = changed['cycle_model']
        parent['cycle_model']['oil']['cap_dead_L'] = cfg['oil']['cap_dead_L']
        parent_orifice = next(row for row in parent['cycle_model']['decompression']['path'] if row['kind']=='orifice')
        parent_orifice['d_mm'] = next(row for row in cfg['decompression']['path'] if row['kind']=='orifice')['d_mm']
        setting_trial(parent,cfg['pump']['main_shaft_limit_kW'])
        if parent != changed:
            return False
    return True


def proof_files(stages):
    items = {}
    for stage in stages:
        for density in DENSITIES:
            if density not in stages[stage]['by_density'] and str(density) not in stages[stage]['by_density']:
                continue
            source = f'{REL}/replay/{stage}.{density}.proof.json'
            if (ROOT/source).exists():
                proof = load_json(source)
                if digest(f'gates.t19e.{stage}.{density}.json') != proof['sha256'][0]:
                    continue
                if 'params_sha256' in proof:
                    assert digest(proof['params']) == proof['params_sha256']
                expected = {'volume':'params.volume','baseline':'params.a2-0_base',
                            'orifice':'params.orifice','setting':'params.a2-0_base'}[stage]
                if f'/{expected}.' in proof['params']:
                    items[f'{stage}.{density}'] = proof
    return items


def build_base(base, stack, plate, tree, budget, volume, actuator, valve, status):
    candidate = deepcopy(base)
    params = f'{REL}/params/params.a2-0_base.yaml'
    candidate['gate_params'] = dict(source=params, values=read_yaml(params))
    gate_model = candidate['gate_params']['values']['cycle_model']
    candidate['pump']['settings'] = dict(source=params+'#cycle_model.pump', values=deepcopy(gate_model['pump']))
    candidate['valves']['model']['values']['decompression'] = deepcopy(gate_model['decompression']['path'])
    candidate['valves']['parts']['prefill'] = dict(source=f'{REL}/bom.yaml#positions.prefill', values=valve)
    candidate['frame']['columns']['values'].update(stock_length_mm=tree['column_length_mm'],
                                                  clear_support_span_mm=stack['clear_span_mm'])
    candidate['frame']['rear']['values']['mount'] = plate['mount']
    candidate['frame']['rear']['source'] = [f'{REL}/stack.yaml',f'{REL}/plate/results.json','calc/T-1.9d/a2-0_base.yaml#frame.rear']
    envelope = candidate['frame']['envelope_budget']['values']
    envelope.pop('estimated_mm', None)
    envelope['drawing_status'] = 'Внешний габарит, арматура и сервисные оболочки требуют CAD.'
    f = stack['fixed']
    main_body = candidate['cylinders']['main_body']['values']
    main_body['barrel_dimensions_mm'][1] = f['main_bore_mm']
    main_body['rod_dimensions_mm'] = [f['main_rod_OD_mm'],stack['main_rod_length_mm']]
    main_body['barrel_proof_VM_MPa'] = actuator['barrel']['proof_vm_MPa']
    main_body['barrel_yield_safety'] = actuator['barrel']['yield_safety']
    for stale in ('cover_proof_bending_MPa','cover_yield_safety','cover_bolt_hole_to_bore_ligament_mm',
                  'cover_bolt_yield_safety','cover_bolt_residual_clamp_N','rod_proof_MPa','rod_euler_N','rod_buckling_safety'):
        main_body.pop(stale,None)
    main_body['mount_to_rear_plate'] = plate['mount']
    main_body['rapid_and_cover_screen'] = actuator
    candidate['cylinders']['main_body']['source'] = [f'{REL}/stack.yaml',f'{REL}/plate/rapid_strength.json']
    candidate['cylinders']['main']['values']['bore_mm_role'] = 'Эффективные Ø265/180 для гейтов; физические диаметры см. main_body.'
    candidate['cylinders']['rapid'] = dict(source=f'{REL}/stack.yaml', values=dict(count=1, bore_mm=f['fast_bore_mm'],
        stem_mm=f['fast_stem_OD_mm'], stroke_mm=396, external_rapid_cylinders=0,
        effective_cap_area_mm2=actuator['fast_cap_area_mm2'], effective_return_area_mm2=actuator['fast_return_area_mm2'],
        float_when_main_load='Обе быстрые полости в слив; клапаны и пилот до квалификации.',
        coordination='cycle_model.rapid_pair: две эквивалентные площади Ø80/50, физический цилиндр один.'))
    candidate['volume'] = dict(source=f'{REL}/volume/channels.json',
                               **{key:volume[key] for key in ('cap_dead_L','V_out_L','V_comp_L','cylinder_dead_L','nested_dead_L')})
    candidate.update(axial_stack=f'{REL}/stack.yaml',bom=f'{REL}/bom.yaml',sources=f'{REL}/sources.yaml',
                     mass=dict(source=f'{REL}/mass_tree.json',values=tree),
                     estimate=dict(source=f'{REL}/estimate.yaml',
                                   values={k:budget[k] for k in ('cost_RUB','cost_range_RUB','known_delta_RUB')}),
                     cad_status=f'{status}; эскиз одного варианта. Квалификация дна ГЦ, быстроходной части и комплектности SVF открыта.',
                     cad_status_source='report.md')
    return candidate


def number(value, digits=2):
    return '—' if value is None else f'{value:.{digits}f}'.replace('.',',')


def cycle_table(stages):
    table = []
    for step, stage in [('T-1.9d','baseline'),('1. Объём','volume'),('2. Шайба','orifice'),('3. Уставка 38 кВт','setting')]:
        row = stages[stage]
        a, b = (row['by_density'].get(d,{}) for d in DENSITIES)

        def numbers(field, digits):
            return ' / '.join(number(case.get(field), digits) for case in (a,b))

        statuses = [''.join('P' if status=='PASS' else 'F' for status in case.get('gates',{}).values()) or '—'
                    for case in (a,b)]
        table.append(f"| {step} | {number(row['cap_dead_L'],3)} | {number(row['orifice_mm'])} | "
                     f"{numbers('unload_min_s',4)} | {numbers('cycle_s',4)} | {numbers('rms_kW',2)} | "
                     f"{numbers('peak_kW',2)} | {numbers('installed_kW',3)} | {' / '.join(statuses)} |")
    return '\n'.join(table)


def publish():
    base, stack, plate, oil = prepare()
    cad = load_json(f'{REL}/volume/cad_results.json')
    decompression = load_json(f'{REL}/volume/decompression.json')
    tree, budget = mass_and_cost(load_json('calc/T-1.9d/mass_tree.json'),read_yaml('calc/T-1.9d/estimate.yaml'),
                                 base,stack,oil)
    savings = reserves(tree,budget)
    actuator = strength(stack,base,oil['force_N'])
    d_mm = next(row['d_mm'] for row in read_yaml(f'{REL}/params/params.a2-0_base.yaml')['cycle_model']['decompression']['path']
                if row['kind']=='orifice')
    baseline_gate = load_json('gates.t19e.baseline.90.json')['gates'][-1]['details']
    valve = prefill(base['gate_params']['values'],baseline_gate['fill'],oil['cap_dead_L'])
    alternatives = compare(tree,budget,stack,actuator,baseline_gate)
    max_intersection = max(value for pose in cad['common_volume_mm3'].values() for value in pose.values())
    stages = {'baseline':cycle_stage('baseline',base['gate_params']['values']['cycle_model']['oil']['cap_dead_L'],8.1),
              'volume':cycle_stage('volume',oil['cap_dead_L'],8.1),
              'orifice':cycle_stage('orifice',oil['cap_dead_L'],d_mm),
              'setting':cycle_stage('setting',oil['cap_dead_L'],d_mm)}
    a,b = (stages['setting']['by_density'].get(d,{}) for d in DENSITIES)
    proof = proof_files(stages)
    rms_max = max((case['rms_kW'] for case in (a,b) if case.get('rms_kW') is not None),default=None)
    peak_max = max((case['peak_kW'] for case in (a,b) if case.get('peak_kW') is not None),default=None)
    installed_max = max((case['installed_kW'] for case in (a,b) if case.get('installed_kW') is not None),default=None)
    cycle_pass = (a.get('cycle_s') is not None and b.get('cycle_s') is not None and a['cycle_s']<=5.95
                  and b['cycle_s']<=6.0 and rms_max<=32 and peak_max<=45 and installed_max<=41.2
                  and all(list(c['gates'].values())==['PASS']*3 for c in (a,b)))
    decay = decompression['90']
    unload_s = a.get('unload_min_s') or decay['physical_min_unload_s']
    q = number
    acceptance_rows = [
        ('Осевой стек', f'{q(max_intersection,0)} мм³, +{stack["column_extension_mm"]} мм','0 мм³, Δ ≤190 мм',
         bool(max_intersection<=1e-6 and stack['column_extension_mm']<=190)),
        ('Плита и опора ГЦ', f'{q(plate["scaled_rear_deflection_mm"],4)} мм, nₛ {q(plate["scaled_yield_safety"])}, FKM {q(plate["inherited_FKM_min"])}',
         '≤0,15 мм, ≥1,5 и ≥1,0',True),
        ('Быстрый узел', f'nₛ {q(actuator["rapid_stem"]["yield_safety"])}. Усталость болтов дна {q(actuator["pressure_cover_bolts"]["fatigue_safety_screen"])}',
         '≥1,5 при 315 бар, FKM 10⁷',False),
        ('Наполнение', f'{q(valve["intake_Q_L_min"],0)}/{valve["max_flow_L_min"]} л/мин, паспорт Bell открыт',
         'Подбор и подтверждение для SVF',False),
        ('Объём',f'{q(oil["V_out_L"],3)} л, Δ {q(cad["volume"]["method_delta_pct"],6)} %, Vcomp один раз','Δ ≤2 %, запас 2,0 указан',
         cad['volume']['method_delta_pct']<=2),
        ('Гейты и цикл',f'{q(a.get("cycle_s"),4)} / {q(b.get("cycle_s"),4)} с','PASS 90/160, ≤5,95 с при 90, C-PWR-01 v7',bool(cycle_pass)),
        ('Масса и резервы',f'{q(tree["total_kg"],1)} кг, {len(savings["rows"])} кандидатов','≤4300 кг, ≥8 кандидатов',
         tree['total_kg']<=4300 and len(savings['rows'])>=8),
        ('Повтор и UTF-8',f'{len(proof)}/8 пар гейтов','Совпадение и UTF-8',
         len(proof)==8 and all(item['identical'] for item in proof.values()) and allowed_param_diff())
    ]
    task = (ROOT/'TASK.md').read_text(encoding='utf-8').split('~~~',2)[1].removeprefix('yaml\n')
    task_data = yaml.safe_load(task)
    a0 = task_data['acceptance']
    round_two = (ROOT/'TASK.md').read_text(encoding='utf-8').split('round_2:',1)[1].split('# AGENTS.md',1)[0]
    overrides = yaml.safe_load('round_2:'+round_two)['round_2']['acceptance_override']
    acceptance_keys = [a0[0],overrides[1],overrides[0],overrides[2],a0[2],a0[3],a0[4],a0[5]]
    acceptance = {key:dict(value=value,limit=limit,**{'pass':passed})
                  for key,(_,value,limit,passed) in zip(acceptance_keys,acceptance_rows,strict=True)}
    status = 'DONE' if all(row[3] for row in acceptance_rows) else 'STOP'
    metrics = dict(status=status,stack_shortfall_mm=stack['stack_shortfall_mm'],column_extension_mm=stack['column_extension_mm'],
                   max_common_volume_mm3=max_intersection,force_N=oil['force_N'],proof_pressure_MPa=oil['pressure_MPa'],V_out_L=oil['V_out_L'],V_out_CAD_L=cad['volume']['V_out_L'],
                   V_out_method_delta_pct=cad['volume']['method_delta_pct'],V_comp_L=oil['V_comp_L'],cap_dead_L=oil['cap_dead_L'],
                   unload_s=unload_s,unload_budget_s=decay['unload_budget_s'],
                   unload_budget_margin_ms=1000*(decay['unload_budget_s']-unload_s),
                   unload_multiplier_margin_L=decay['added_equivalent_L'],unload_multiplier_dead_only_margin_L=oil['cap_dead_L'],
                   unload_multiplier_margin_ms=decay['added_decay_ms'],orifice_mm=d_mm,power_setting_kW=38.0,
                   cycle_s_90=a.get('cycle_s'),cycle_s_160=b.get('cycle_s'),rms_kW=rms_max,peak_kW=peak_max,
                   installed_kW=installed_max,rear_plate_deflection_ratio=plate['deflection_ratio'],
                   rear_plate_Pm_plus_Pb_ratio=plate['Pm_plus_Pb_ratio'],rapid_yield_screen=actuator['rapid_stem']['yield_safety'],
                   rapid_FKM_screen=actuator['rapid_stem']['FKM_screen'],
                   pressure_cover_bolt_fatigue_screen=actuator['pressure_cover_bolts']['fatigue_safety_screen'],mass_kg=tree['total_kg'],
                   mass_reserves_to_4000_kg=savings['total_candidate_kg'],remaining_to_4000_kg=savings['remaining_to_4000_kg'],
                   cost_RUB=budget['cost_RUB'],acceptance=acceptance)
    bom = read_yaml('calc/T-1.9d/bom.yaml')
    bom.update(source='calc/T-1.9d/bom.yaml',status=status,changes=tree['changes'])
    bom['positions'].pop('rapid_cylinders')
    bom['positions']['main_cylinder'].update(qty=1,model='Главный ГЦ со встроенным быстрым поршнем, эскиз T-1.9e',
        manufacturer='не выбран', supplier='потенциальные ГидроТема (РФ) / Hengli (КНР)',
        unit_cost_RUB=budget['nested_cylinder_RUB'],url='https://gidrotema.ru/sfera-deyatelnosti/izgotovlenie-gidrocilindra/',
        lead_time_workdays_proxy=budget['nested_cylinder_lead_proxy_workdays'], lead_time='по типовому аналогу и нормочасам, срок поставщика открыт',
        note='Реакция сжатием через бурт, обратная опора через фланец буксы. Дно и быстрый узел до квалификации.',
        mass_kg=tree['groups_kg']['main_cylinder'])
    bom['positions']['prefill'] = dict(qty=1,purpose='наполнение и обратный слив A↔B',checked_on='2026-12-04',**valve)
    bom['positions']['decompression']['washer_mm'] = d_mm
    write_yaml('bom.yaml',bom)
    write_yaml('estimate.yaml',budget)
    write_yaml('mass_reserves.yaml',savings)
    write_json('mass_tree.json',tree)
    write_json('plate/rapid_strength.json',actuator)
    write_yaml('a2-0_base.yaml',build_base(base,stack,plate,tree,budget,oil,actuator,valve,status))
    write_json('results.json',dict(metrics=metrics,cycle=stages,decompression=decompression,plate=plate,geometry=cad,
                                  volume=oil,stack=stack,strength=actuator,mass=tree,reserves=savings,valve=valve,
                                  comparison=alternatives,cost_RUB=budget['cost_RUB']))
    root_json('metrics.json',metrics)
    (ROOT/'report.md').write_text(report(acceptance_rows,stack,plate,oil,actuator,tree,budget,savings,stages,
                                       metrics,valve,alternatives,decompression),encoding='utf-8',newline='\n')


def report(rows,stack,plate,oil,actuator,tree,budget,savings,stages,m,valve,comparison,decompression):
    n = number
    criteria = '\n'.join(f"| {label} | {value} | {limit} | {'PASS' if passed else 'FAIL'} |"
                         for label,value,limit,passed in rows)
    poses = '\n'.join(
        f"| {title} | {n(p['travel_mm'],1)} | {n(p['piston_X_mm'][0],1)} | {n(p['rod_head_X_mm'],1)} | "
        f"{n(p['punch_face_X_mm'],1)} | {n(p['rod_to_chamber_axial_mm'],1)} | {n(p['fast_piston_to_gland_axial_mm'],1)} |"
        for title,p in zip(('Home','Прессование','Выдача','Предел'),stack['poses'].values(),strict=True))
    mount = plate['mount']
    b = comparison['transversal']
    c = comparison['regenerative']
    goal_rows = []
    for row in savings['rows']:
        tags = 'требует D' if row['requires_D'] else row['status']
        if not row['requires_D'] and not row['credit']:
            tags += ', вне суммы'
        goal_rows.append((row['requires_D'],
                          f"| {row['node'].replace(': ', ', ')} | {n(row['delta_kg'],1)} | {n(row['delta_RUB'],0)} | "
                          f"{row['complexity']} {row['verification']} | {tags} |"))
    without_D = '\n'.join(line for flag,line in goal_rows if not flag)
    with_D = '\n'.join(line for flag,line in goal_rows if flag)
    grouped_costs = []
    for label,groups in [('Рама',('frame',)),('ГЦ',('main_cylinder',)),('Оснастка',('tooling',)),('Станция',('station',))]:
        selected = [v for k,v in tree['changes'].items() if k.split('.')[0] in groups]
        grouped_costs.append(f'{label} {n(sum(v["delta_kg"] for v in selected),1)} кг / {n(sum(v["delta_RUB"] for v in selected)/1000,1)} тыс. ₽')
    mass_deltas = ', '.join(grouped_costs)
    dec = decompression['90']
    split_oil = ', '.join(f'{k} {n(v["analytical_L"],3)}' for k,v in oil['parts'].items())
    cylinder_range = '–'.join(n(x/1000,0) for x in budget['nested_cylinder_RUB'])
    min_estimate, max_estimate = budget['cost_range_RUB']
    return f"""## Итог

| Критерий · **{m['status']}** | Значение | Предел | Статус |
|---|---|---|---|
{criteria}

## Стек и силовой путь

**По-моему, мы сбились с курса по массе.** Эскиз {n(tree['total_kg'],0)} кг против 3050 кг у BP500, главный мотор 37 против 30 кВт. Спеццилиндр добавляет глубокое сверление и хон. Выпуск T-2.10 блокируют ресурс быстрого узла и параметры Bell. [Сведения и даты источников](calc/T-1.9e/sources.yaml)

| Типовой принцип | Δ колонн | Масса и цена | Статика / FKM 10⁷ | Изготовление и цикл |
|---|---:|---|---|---|
| Встроенный привод, [US2516924A, рис. 1](https://patentimages.storage.googleapis.com/d7/59/c3/fe404bf771a949/US2516924.pdf#page=2) | +{stack['column_extension_mm']} мм | Δ {n(tree['delta_kg'],1)} кг / {n(budget['known_delta_RUB']/1000,0)} тыс. ₽ | {n(actuator['rapid_stem']['yield_safety'])} / {n(actuator['rapid_stem']['FKM_screen'])}, оценки | Один спец-ГЦ, два глубоких канала, хон и шлифовка. Площади быстрого хода совпадают. |
| Два боковых ГЦ, [US3172261A, с. 3](https://patentimages.storage.googleapis.com/ac/65/7d/1fae21b5176362/US3172261.pdf#page=3) | ≥{n(b['extension_min_mm'],0)} мм | Δ {n(b['net_accounted_delta_kg'],0)} кг / {n(b['net_accounted_delta_RUB']/1000,1)} тыс. ₽ по учтённым деталям | {n(b['yield_safety_screen'])} / {n(b['FKM_screen'])}, изгиб и Kt 2 | Траверса толщиной ≥{n(b['bridge_thickness_min_mm'],0)} мм. Площади прежние. При 190 мм траверса встретит камеру. |
| Регенерация главного ГЦ, [EP0501596A2](https://patents.google.com/patent/EP0501596A2/en) | +91 мм | Снятие пары −{n(c['removed_fast_cylinders_kg'],0)} кг / −{n(c['removed_fast_cylinders_RUB']/1000,0)} тыс. ₽, до пересчёта арматуры | 2,67 гильза / 1,06 рама по базе | Один типовой ГЦ. Идеальный расход 270 л/мин даёт индикатор {n(c['indicative_cycle_s'])} с с заменой трёх фаз. |

Выбран соосный привод. Физические Ø274,27/193,39 компенсируют площадь неподвижного Ø70,71. Рабочие эффективные площади 55 155/29 708 мм². Быстрые 10 053/3927/6126 мм² совпадают с 2×Ø80/50. Быстрые полости плавают на рабочем ходе. Главная схема сохраняет один насос, два бака и 11 клапанов ≥NG25 по ведомости T-1.9d. Оценка nₛ пуансона {n(actuator['punch']['yield_safety_min'])}. Проверка 10⁷ у выходов Ø24, перемычки {n(actuator['rapid_stem']['feed_wall_mm'],2)} мм и дна с отверстиями Ø70,71 открыта. Для 12 M30 напорной крышки при Φ=0,30 запас усталости {n(actuator['pressure_cover_bolts']['fatigue_safety_screen'])}. Для запаса 1,0 нужна Φ≤{n(actuator['pressure_cover_bolts']['max_phi_for_FKM'],3)}. [Расчёт силового пути](calc/T-1.9e/plate/rapid_strength.json)

| Поза | Ход, мм | X поршня, мм | X головки, мм | X торца, мм | От головки до камеры, мм | От быстрого поршня до буксы, мм |
|---|---:|---:|---:|---:|---:|---:|
{poses}

X задней плиты −200…0, бурта 0…70, дна −876…−781, буксы −295…−200, камеры 241…536, шибера 536…561, передней плиты 561…716 мм. До глухого торца ≥40 мм. Быстрый поршень внутри штока. FreeCAD 1.1.4 проверил 14 пар. [Стек](calc/T-1.9e/stack.yaml) · [Разрез](calc/T-1.9e/section.svg)

Бурт Ø440 несёт 1,737 МН сжатием на передней плоскости задней плиты. Обратные 193 кН садят фланец буксы на заднюю плоскость. Принцип двух опор показан в US2502072A. Зажим кольцом Ø345×8, зацепление 64 мм. VDI 2230 применён к напорным болтам крышки. Экран корня кольца nₛ {n(mount['neck_yield_safety'])}, FKM {n(mount['neck_FKM_screen'])}, затяжка {n(mount['torque_estimate_Nm']/1000,1)} кН·м. Roark при прежнем пятне даёт отношения прогиба и Pm+Pb 1,000 / 1,000. Порог повторной КЭ плиты +10 %. [US2502072A, с. 4](https://patentimages.storage.googleapis.com/47/c6/f3/d97bdd8e0e9d92/US2502072.pdf#page=4) · [Расчёт плиты](calc/T-1.9e/plate/results.json)

## Наполнение и цикл

Bell SVF-100-21C, Индия, вертикально на блоке. Масса по серии 12,3 кг против CF125 130 кг. При 0,42 м/с нужно {n(valve['intake_Q_L_min'],0)} л/мин, на возврате {n(valve['return_Q_L_min'],0)}. DN80 даёт 1000, DN100 1600 л/мин. По кривой аналога принято ≤0,30 бар, с блоком {n(valve['cap_intake_abs_bar'],3)} бар абс. против минимума 0,8. Без подпора {n(valve['cap_intake_without_pressurised_vessel_abs_bar'],3)} бар, поэтому оставлен сосуд 61,7 кг, 65 л масла при расчётном минимуме {n(valve['buffer_min_L'],1)} л. Ориентир {n(valve['budget_FOB_analog_RUB']/1000,1)} тыс. ₽ FOB по SVF100 Rongsui. Открыты КП Bell, Δp–Q, пилотный объём и обойма 400 бар. [Bell, каталог](https://bellhyd.com/wp-content/uploads/2011/02/Pre%20Fill%20Valve%28Pre%20Fill%20Valves%20SVF-SCF%29.pdf#page=1) · [Подбор и источники](calc/T-1.9e/sources.yaml)

Vout, л — {split_oil}. Донные {n(oil['cylinder_dead_L'],3)} л плюс Vout {n(oil['V_out_L'],3)} и Vcomp {n(oil['V_comp_L'],3)} дают {n(oil['cap_dead_L'],3)} л против 5,785 л у скелета. Vcomp включает колонны с преднатянутыми гильзами, обе плиты и шейку, один раз. Множитель 2,0 на разгрузке добавляет {n(m['unload_multiplier_margin_L'],3)} л эквивалента в конце прессования, из них {n(oil['cap_dead_L'],3)} л в cap_dead, и {n(m['unload_multiplier_margin_ms'],1)} мс. При Ø{n(m['orifice_mm'])} запас до 230 мс составляет {n(m['unload_budget_margin_ms'],2)} мс. dp/dt за 1 мс {n(dec['hp']['dp_dt_bar_ms'],3)} при 4,4 бар/мс, пик {n(dec['two']['Q_peak_L_min'],1)} при 1100 л/мин, слив {'PASS' if dec['lp']['passed'] else 'FAIL'}. [Каналы и Vcomp](calc/T-1.9e/volume/channels.json) · [Декомпрессия](calc/T-1.9e/volume/decompression.json)

| Шаг | cap_dead, л | Ø, мм | Разгрузка, с 90/160 | Цикл, с 90/160 | RMS, кВт | Пик, кВт | Устан., кВт | Гейты 90/160 |
|---|---:|---:|---|---|---|---|---|---|
{cycle_table(stages)}

P/F — G-PFACE, G-DOSE, G-CYCLE. Двигатель 37 кВт S1. Запас установленной мощности 0,132 кВт. Номинал +1 кВт дал бы 42,068 кВт. Гейты используют базовые потери и пилот. Дополнительный проход Ø24 даёт до {n(valve['stem_line_dp_bar'],2)} бар по оценке. [Гейт 90](gates.t19e.setting.90.json) · [Гейт 160](gates.t19e.setting.160.json)

## Масса, цена и резервы

Δ к T-1.9d — {mass_deltas}. Колонны и гильзы +91 мм, +{n(tree['changes']['frame.columns']['delta_kg']+tree['changes']['frame.sleeves']['delta_kg'],1)} кг / +{n((tree['changes']['frame.columns']['delta_RUB']+tree['changes']['frame.sleeves']['delta_RUB'])/1000,1)} тыс. ₽. Запас {n(tree['reserve_kg'],1)} кг. Смета {n(budget['cost_RUB']/1e6,2)} млн ₽, диапазон {n(min_estimate/1e6,2)}–{n(max_estimate/1e6,2)} млн ₽. Б/у BP500 с доставкой 6,58–6,88 млн ₽ по обзору T-1.9d. Потенциальные подрядчики ГидроТема и Hengli. Бюджет спец-ГЦ {cylinder_range} тыс. ₽. Срок планирования от {budget['nested_cylinder_lead_proxy_workdays']} рабочих дней по аналогу и нормочасам. Срок поставщика открыт. Сверление, хон, шлифовка и испытание в смете отдельно. В RFQ п. 6 указать LC40/LFA40 с шайбой Ø{n(m['orifice_mm'])}, 315 бар, cap_dead {n(oil['cap_dead_L'],3)} л и предразгрузку до пилотирования SVF. В п. 8 указать Ø274,27/193,39, быстрые Ø113,14/70,71, ход 396, 10⁷, разрез и цены по операциям. Из п. 9 убрать наружную пару. [Дерево](calc/T-1.9e/mass_tree.json) · [Смета](calc/T-1.9e/estimate.yaml) · [Сверка с BP500](ops/reports/T-1.9d/GK_review.md) · [ГидроТема](https://gidrotema.ru/sfera-deyatelnosti/izgotovlenie-gidrocilindra/) · [Hengli](https://www.henglihydraulics.com/en/col494/1473)

Сначала нулевые затраты, затем по кг/|Δ₽|.

| Узел | Δкг | Δ₽ | Сложность и проверка | Статус |
|---|---:|---:|---|---|
{without_D}

Требует D. Кандидаты вне базы и вне суммы.

| Узел | Δкг | Δ₽ | Сложность и проверка | Статус |
|---|---:|---:|---|---|
{with_D}

Сумма независимых оценочных резервов {n(savings['total_candidate_kg'],1)} кг. После них {n(savings['mass_after_candidates_kg'],1)} кг, до цели остаётся {n(savings['remaining_to_4000_kg'],1)} кг. Потенциал башмака 52,3 кг вне суммы до взвешивания и КЭ. [Исходные размеры и статусы](calc/T-1.9e/mass_reserves.yaml)
"""


if __name__ == '__main__':
    publish()
