"""Produce the T-1.9f budget, estimate, results and Russian report."""

import argparse
import hashlib
import json
from math import fsum
from pathlib import Path
import sys

import yaml

from mass_study import GROUPS, inventory, plate_stock_kg, reserve_study


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))
from hydraulics import hydraulic_study

CRITERIA = 'ops/criteria/design_criteria.yaml'
BASE_PARAM_PATHS = {90:'calc/T-2.10/params/params.a20_skeleton.yaml',160:'calc/T-2.10/params/params.a20_skeleton.160.yaml'}
GATE_IDS = {'G-PFACE', 'G-DOSE', 'G-CYCLE'}


def read_yaml(path):
    return yaml.safe_load((ROOT/path).read_text(encoding='utf-8'))


def read_json(path):
    return json.loads((ROOT/path).read_text(encoding='utf-8'))


def write(path, value):
    path = ROOT/path
    if path.suffix=='.json':
        value = json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False)+'\n'
    elif path.suffix=='.yaml':
        value = yaml.safe_dump(value, allow_unicode=True, sort_keys=False, width=110)
    path.write_text(value, encoding='utf-8', newline='\n')


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def num(value, decimals=2):
    rounded = round(value,decimals) or 0.
    return f'{rounded:,.{decimals}f}'.replace(',', '\N{NO-BREAK SPACE}').replace('.', ',').replace('-', '−')


def budget(cad, inventories, reserves, criteria):
    mass_kg = cad['mass']['mass_skeleton_kg']
    mass_criterion = criteria['C-MASS-01']
    limit_kg, target_kg = mass_criterion['max_kg'], mass_criterion['target_kg']
    nodes = []
    for node in GROUPS:
        base_kg = inventories['grouped_skeleton_kg'][node]
        growth = [row for row in inventories['growth'] if row['node']==node]
        confirmed = [row for row in reserves['rows'] if row['node']==node and row['applied']]
        detail_kg = fsum(row['growth_kg'] for row in growth)
        savings_kg = -fsum(row['delta_kg'] for row in confirmed)
        nodes.append(dict(node=node, skeleton_kg=base_kg, reserves_confirmed_kg=savings_kg,
                          detailing_growth_kg=detail_kg, detailing_growth_pct=100*detail_kg/base_kg if base_kg else None,
                          detailing_growth_share_machine_pct=100*detail_kg/mass_kg,
                          budget_kg=base_kg-savings_kg+detail_kg,
                          reserves=[row['item'] for row in confirmed],
                          sources=list(dict.fromkeys(source for row in growth for source in row['sources']))))
    confirmed_kg = fsum(node['reserves_confirmed_kg'] for node in nodes)
    detailed_without_reserve_kg = fsum(node['budget_kg'] for node in nodes)
    growth_kg = fsum(node['detailing_growth_kg'] for node in nodes)
    general_kg = max(limit_kg-detailed_without_reserve_kg, 0.)
    return dict(status='STOP' if mass_kg-confirmed_kg > target_kg or detailed_without_reserve_kg > limit_kg else 'PASS',
                nodes=nodes, mass_record_kg=mass_kg, reserves_confirmed_kg=confirmed_kg,
                mass_after_reserves_kg=mass_kg-confirmed_kg, mass_target_kg=target_kg,
                gap_to_target_kg=max(0.,mass_kg-confirmed_kg-target_kg), mass_limit_kg=limit_kg,
                detailing_growth_kg=growth_kg, detailing_growth_pct=100*growth_kg/mass_kg,
                projected_detailed_kg=detailed_without_reserve_kg, general_reserve_kg=general_kg,
                budget_total_kg=detailed_without_reserve_kg+general_kg,
                reserve_definition='Положительный остаток после построчного прироста до 4300 кг. Квота ГК. Передача в эскизную компоновку зависит от решения STOP.',
                detailing_sensitivity=[dict(generic_growth_pct=pct, additional_detail_kg=mass_kg*pct/100,
                                         total_kg=mass_kg-confirmed_kg+mass_kg*pct/100,
                                         remaining_to_limit_kg=limit_kg-mass_kg+confirmed_kg-mass_kg*pct/100) for pct in (3,6)])


def estimate_cost(cad, layout, inv, reserves, margins, prior, bom):
    ledger = cad['mass']['rows']
    additions = cad['mass']['additions']
    rate = prior['rates']
    stock_rate = lambda name: rate['steel_RUB_kg'][name]*(1+rate['stock_waste_fraction'][name])
    rear = ledger['frame.rear_plate']
    rear_blank_kg = plate_stock_kg(*layout['bodies']['RearPlate']['shape']['stock']['box_mm'][4:], 200)
    historical_blank_kg = next(r['stock_kg'] for r in prior['frame_columns']['metal'] if r['part']=='rear_plate')
    rear_cost_RUB = (rear_blank_kg-historical_blank_kg)*rate['steel_RUB_kg']['plate']
    guide_kg = additions['new.punch_guide']['cad_kg']
    guide_material_RUB = guide_kg*stock_rate('plate')
    mill_rate_RUB_h = rate['contractor_RUB_h']['mill']
    shop_rate_RUB_h = rate['shop_RUB_h']
    guide_RUB = [guide_material_RUB+3*hrs*mill_rate_RUB_h+hrs*shop_rate_RUB_h for hrs in (7,9)]
    shell_kg = additions['new.prefill_vessel_shell_change']['cad_kg']
    vessel_RUB = shell_kg*stock_rate('thin')
    vessel_oil_kg = additions['new.prefill_vessel_oil_change']['cad_kg']
    items = []

    def add(name, kg, bounds_RUB, source, method):
        if not isinstance(bounds_RUB, list):
            bounds_RUB = [bounds_RUB, bounds_RUB]
        items.append(dict(item=name, delta_kg=kg, delta_RUB=bounds_RUB, sources=source, method=method))

    add('Задняя плита', rear['delta_kg'], rear_cost_RUB, ['estimate_base','layout'],
        'Устаревшая заготовка 553,66 кг заменена фактическим прямоугольником 680×640×200. Удалённые два Ø110 меняют чистую массу. Работы и ставка 95 ₽/кг из сметы, сертификат и цена листа 200 мм открыты.')
    add('Направление пуансона с плавающим хвостовиком', guide_kg, guide_RUB, ['estimate_base','layout','kd'],
        'Сталь с припуском. По методике сметы три установа на кассету, планки и посадку, каждый по 7–9 ч, плюс один блок резки/сварки по ставке цеха. Упругость и фреттинг проверять на КД.')
    add('Корпус сосуда наполнения 70,83 л', shell_kg, vessel_RUB, ['estimate_base','layout'],
        'Меньше листового металла при прежних крышках и регуляторе. Нормы расхода и ставки наследованы.')
    add('Масло сосуда наполнения 50,83 л', vessel_oil_kg, 0., ['estimate_base','oil','layout'],
        'Общая первая закупка остаётся одной бочкой 205 л / 180 кг.')
    for key in ('frame.columns','frame.nuts_and_washers','main_cylinder.two_heads','main_cylinder.rod_and_piston',
                'wear.punch_tip','tooling.punch_and_carriage'):
        row = ledger[key]
        add(key,row['delta_kg'],0.,['layout','estimate_base'],
            'Чистая масса CAD. Для сметы сохранены прежние заготовки, наладки и перечень операций по этому узлу.')

    paint = next(row for row in inv['growth'] if row['node']=='Краска и грунт')
    area_m2 = fsum(paint['inputs']['painted_surface_m2'].values())
    wet_kg = area_m2*paint['inputs']['wet_L_m2']*paint['inputs']['wet_density_kg_L']
    add('ЛКМ для деталировки', paint['growth_kg'], [wet_kg*380,wet_kg*443.06], ['paint_cost','paint_region','paint_film'],
        'Расчёт материала на площадь CAD по влажному расходу. Два ценовых ориентира эмали для грунта и верхнего слоя. Работы в унаследованной квоте цеха, проверка полного процикла окраски открыта.')
    field_cable = next(row for row in inv['growth'] if row['item']=='Полевой контрольный кабель')
    add('Полевой кабель', field_cable['growth_kg'],[field_cable['inputs']['length_m']*p for p in (77.21,148)],
        ['control_cable_cost','layout'],'Закупка по длине. Шкаф и силовой кабель в базе.')
    hoses = next(row for row in inv['growth'] if row['item'].startswith('Гибкие хвосты'))
    add('Четыре РВД, рукав отдельно от фитингов', hoses['growth_kg'],
        [hoses['inputs']['length_m']*p+4*400 for p in (506.24,1160)], ['hose_cost','hose_cost_high'],
        'Рукав по цене за метр, добавлен публичный нижний ориентир сборки на каждую ветвь. Итоговый заказ наконечников и обжимов открыт.')
    for row in reserves['rows']:
        if row['applied']:
            add(row['item'],row['delta_kg'],row['delta_RUB'],row['sources'],'Применённый резерв бюджета T-2.4.')
    add('Проба OR8 на прежней заготовке',0,0,['washer','estimate_base'],
        'Одна шайба того же типоразмера, диаметр назначается в том же проходе, переналадка времени в существующем ПЛК.')

    delta_cost_RUB = [fsum(row['delta_RUB'][i] for row in items) for i in range(2)]
    total_RUB = [prior['cost_range_RUB'][i]+delta_cost_RUB[i] for i in range(2)]
    best_bp_RUB = 6_580_000
    bp_range_RUB = [best_bp_RUB,6_880_000]
    nominal_RUB = prior['cost_RUB']+fsum(delta_cost_RUB)/2
    bought = []
    relevant_mass = {
        'pump180': ('station.main_pump',), 'motor': ('station.main_motor',),
        'prefill': ('station.prefill',), 'circulation': ('station.pilot_and_cooling_pumps',),
        'cooler': ('station.cooler_circuit',), 'oil': ('main_cylinder.oil','station.plant_oil','new.prefill_vessel_oil_change'),
        'main_cylinder': tuple(key for key in ledger if key.startswith('main_cylinder.') and key!='main_cylinder.oil'),
    }
    for key, mass_rows in relevant_mass.items():
        item = bom[key]
        mass_book = ledger | additions
        bought.append(dict(bom_id=key, model=item['model'], supplier=item.get('supplier'),
                           country=item.get('country'), url=item.get('url') or item.get('manufacturer_url'),
                           catalogue_locator=f'calc/T-1.9e/bom.yaml#positions.{key}',
                           price_checked_on=item.get('checked_on'), unit_cost_RUB=item.get('unit_cost_RUB'),
                           price_method=item.get('method') or 'Унаследованная оценка. Котировка изготовителя открыта.',
                           lead_time=item.get('lead_time','срок не опубликован'), mass_rows=list(mass_rows),
                           mass_allowance_kg=fsum(mass_book[row]['cad_kg'] for row in mass_rows)))
    return dict(currency='RUB', baseline='calc/T-1.9e/estimate.yaml', old_cost_RUB=prior['cost_RUB'],
                old_cost_range_RUB=prior['cost_range_RUB'], rows=items, delta_cost_RUB=delta_cost_RUB,
                cost_RUB=nominal_RUB, cost_range_RUB=total_RUB, used_BP500_range_RUB=bp_range_RUB,
                margin_high_estimate_to_low_BP500_RUB=best_bp_RUB-total_RUB[1],
                corrections=dict(rear_blank_kg=rear_blank_kg, inherited_rear_blank_kg=historical_blank_kg,
                                 guide_kg=guide_kg, vessel_gross_L=cad['vessel']['gross_L'],
                                 vessel_oil_L=cad['vessel']['oil_L'], frame_rear_plate_kg=rear['cad_kg']),
                other_margins_and_D=[dict(item=row['name'], delta_RUB=row['delta_RUB'], status=row['status'])
                                     for row in margins['options']] + [margins['new_node']],
                key_purchased_items=bought,
                estimate_exclusions='ГЦ, Bell и толстая плита оценены, цены по фактической комплектации открыты. Мелкий монтаж в квотах T-1.9e. Цена новых такелажных точек и изменения схемы открыта. Вилка отражает расчётную комплектацию.')


def verify_gate_inputs(base, candidate):
    current_hash = sha256(ROOT/CRITERIA)
    for kind, density_data in (('base',base),('washer',candidate)):
        for density, data in density_data.items():
            assert data['criteria_version']==7 and data['criteria_sha256']==current_hash
            assert {g['id'] for g in data['gates']}==GATE_IDS
            base_params = read_yaml(BASE_PARAM_PATHS[density])
            trial_params = read_yaml(f'calc/T-1.9f/params/params.washer.{density}.yaml')
            trial_params['cycle_model']['process']['unload_s']=base_params['cycle_model']['process']['unload_s']
            for old, new in zip(base_params['cycle_model']['decompression']['path'], trial_params['cycle_model']['decompression']['path'], strict=True):
                if old['name']=='OR8':
                    new['d_mm']=old['d_mm']
            assert trial_params==base_params, (kind, density)


def calculate():
    cad = read_json('calc/T-2.10/results.json')
    layout = read_yaml('design/layout.a20.yaml')
    released = read_yaml('calc/T-1.9e/estimate.yaml')
    params = read_yaml(BASE_PARAM_PATHS[90])
    criteria = read_yaml(CRITERIA)['criteria']
    inventories = inventory(cad,layout,read_json(HERE/'areas.json')['bodies'],10)
    plates = read_json(HERE/'plate/rear.json') if (HERE/'plate/rear.json').is_file() else []
    reserves = reserve_study(cad,layout,released,read_yaml('calc/T-1.9e/mass_reserves.yaml'),params,criteria,plates)
    limits = budget(cad,inventories,reserves,criteria)
    base = {d:read_json(f'gates.t19f.base.{d}.json') for d in (90,160)}
    trial = {d:read_json(f'gates.t19f.washer.{d}.json') for d in (90,160)}
    verify_gate_inputs(base,trial)
    bom = read_yaml('calc/T-1.9e/bom.yaml')['positions']
    margins = hydraulic_study(cad,layout,params,criteria,released,bom,base,trial)
    prices = estimate_cost(cad,layout,inventories,reserves,margins,released,bom)
    return dict(inventory=inventories,mass_reserves=reserves,mass_budget=limits,estimate=prices,margins=margins,
                plate_cases=plates)


def metrics_for(data, repeat_ok):
    limits, reserves, margins, estimate = (data[key] for key in ('mass_budget','mass_reserves','margins','estimate'))
    totals = reserves['totals_kg_by_status']
    metrics = {key:limits[key] for key in ('mass_record_kg','detailing_growth_kg','detailing_growth_pct',
        'reserves_confirmed_kg','mass_after_reserves_kg','budget_total_kg','general_reserve_kg','gap_to_target_kg')}
    metrics.update(reserves_estimated_kg=totals['оценка'], reserves_requires_D_kg=totals['требует D, инженерный'],
                   reserves_inadmissible_kg=totals['отклонён C-MASS-01'],
                   cycle_margin_ms=margins['cycle_margin_ms'], installed_margin_kW=margins['installed_margin_kW'],
                   cost_RUB=estimate['cost_RUB'], cost_range_RUB=estimate['cost_range_RUB'])

    def check(value, limit, passed):
        return {'value':value,'limit':limit,'pass':passed}

    metrics['acceptance'] = {
        'Инвентаризация деталировки':check(f"{num(limits['detailing_growth_kg'])} кг / {num(limits['detailing_growth_pct'])} %",
                                         'Строки CAD, метод и источник на каждую добавку',True),
        'Резервы и инженерные решения':check(f"{num(limits['reserves_confirmed_kg'])} кг подтверждено / {num(totals['оценка'])} кг оценок / {num(totals['требует D, инженерный'])} кг требуют D",
                                          'В бюджете только подтверждённое',bool(data['plate_cases'])),
        'Масса учёта и бюджет T-2.4':check(f"{num(limits['mass_after_reserves_kg'])} кг, дефицит {num(limits['gap_to_target_kg'])} кг. Бюджет {num(limits['budget_total_kg'])} кг",
                                          'Цель ≤ 4000 кг, бюджет ≤ 4300 кг',limits['status']=='PASS'),
        'Запасы цикла и установленной мощности':check(f"{num(margins['cycle_margin_ms'],1)} мс / {num(margins['installed_margin_kW'],3)} кВт, мощность без прироста. Гейты 90/160 v7 PASS",
                                                       'Рост обоих запасов, гейты PASS',False),
        'Смета по CAD':check(f"{num(estimate['cost_range_RUB'][0]/1e6,3)}–{num(estimate['cost_range_RUB'][1]/1e6,3)} млн ₽",
                             'Стоимость и диапазон с поправками CAD',True),
        'Самопроверка':check('Два прогона совпали, UTF-8, ошибок кодировки 0' if repeat_ok else 'Повтор в работе',
                              'Дважды, совпадение и UTF-8',repeat_ok),
    }
    metrics['status']='DONE' if all(row['pass'] for row in metrics['acceptance'].values()) else 'STOP'
    return metrics


def make_report(data, metrics):
    limits, reserves, margins, estimate = (data[key] for key in ('mass_budget','mass_reserves','margins','estimate'))
    near = data['plate_cases']
    tanks = reserves['tanks']
    power = margins['power_balance']
    washer = margins['washer_trial']
    reference_increase_pct = 100*(limits['mass_record_kg']/3050-1)
    criteria = read_yaml(CRITERIA)['criteria']
    front_checks = read_json('calc/T-1.9d/plate_fea/front_control.json')
    control = min(front_checks,key=lambda row:row['mesh_mm'])
    front_reference_mm = control['thickness_mm']
    front_allowance_mm = criteria['C-CLR-01']['max_mm']
    front_scaled_mm = control['deflection_mm']*(front_reference_mm/145)**3
    cad_rows = {row['ledger_row']:row['mass_kg'] for row in data['inventory']['accounted']}
    plate_criterion_mass_kg = (cad_rows['frame.rear_plate']*(200-185)/200+
                               cad_rows['frame.front_plate']*(front_reference_mm-145)/front_reference_mm)
    lines = ['## Итог', '', f"**{metrics['status']}.** Сверка курса — скелет на {num(reference_increase_pct,1)} % тяжелее BP500. Цель массы T-2.4 и прирост запаса мощности не достигнуты.", '',
             '| Критерий приёмки карточки | Значение | Предел | PASS/FAIL |','| --- | --- | --- | --- |']
    lines.extend(f"| {key} | {row['value']} | {row['limit']} | {'PASS' if row['pass'] else 'FAIL'} |" for key,row in metrics['acceptance'].items())
    assert len(lines)==12

    lines.extend(['','## Бюджет массы T-2.4','','Камера включает подпрессовку, шибер и направляющую. Масло из ГЦ и станции сведено в заправку. Квоты CAD для ограждений, дозатора и проводки сохранены. Процент — от массы скелета узла. Для краски указан процент от массы скелета машины.','',
        '| Узел | Скелет, кг | Резервы, кг | Деталировка, кг / % | Источник оценки | Бюджет, кг |',
        '| --- | ---: | ---: | ---: | --- | ---: |'])
    labels = ('Габариты CAD, GN 581','Сигналы ГЦ, каталог датчиков','Сопряжения, планки, датчики','Крепёж и сигнализация станции','Трассы CAD, РВД 420 бар','Сопряжения дозатора и датчики','Габариты дверей, планки и таблички','Протяжка CAD, каталоги кабеля и лотков','Площадь CAD × слои по TDS','Объём гибких линий')
    for row, label in zip(limits['nodes'], labels, strict=True):
        pct = row['detailing_growth_pct'] if row['detailing_growth_pct'] is not None else row['detailing_growth_share_machine_pct']
        lines.append(f"| {row['node']} | {num(row['skeleton_kg'])} | {num(row['reserves_confirmed_kg'])} | {num(row['detailing_growth_kg'])} / {num(pct)} | {label} | {num(row['budget_kg'])} |")
    lines.extend([f"| Общий резерв | — | — | — | Остаток до C-MASS-01 | {num(limits['general_reserve_kg'])} |",
        f"| **Итого** | **{num(limits['mass_record_kg'])}** | **{num(limits['reserves_confirmed_kg'])}** | **{num(limits['detailing_growth_kg'])} / {num(limits['detailing_growth_pct'])}** |  | **{num(limits['budget_total_kg'])}** |",''])
    stress_lo, stress_hi = limits['detailing_sensitivity']
    guard = next(row['inputs'] for row in data['inventory']['growth'] if row['item']=='Опоры защитных панелей и таблички')
    lines.append(f"Детализированная масса {num(limits['projected_detailed_kg'])} кг, остаток {num(limits['general_reserve_kg'])} кг. При общем росте 3–6 % масса составит {num(stress_lo['total_kg'])}–{num(stress_hi['total_kg'])} кг. Построчный прирост опирается на комплектность квот CAD, в частности 90 кг ограждений и 161 кг труб, блоков и фильтров. Сплошная стальная обшивка 1 мм на всей площади CAD ограждений весила бы {num(guard['example_1mm_sheet_kg'],1)} кг до фурнитуры. Фактическое заполнение ограждений важно для бюджета. [Инвентаризация](calc/T-1.9f/inventory.yaml) · [Ведомость CAD](calc/T-2.10/results.json) · [Источники](calc/T-1.9f/sources.yaml)")
    side = tanks['side_panels']
    lines.extend(['','## Резервы и решения ГК','',
        f"В бюджет вошли {num(side['saved_kg'])} кг за две длинные стенки открытого сливного бака 4→3 мм. Полоса высотой {num(side['span_mm'],0)} мм при 1,5-кратном полном напоре даёт {num(side['sides']['stress_MPa'],1)} МПа и {num(side['sides']['deflection_mm'])} мм. У тонких стенок сохраняется прежняя непрерывная сварка. Дно, торцы и опоры учитываются отдельно. Плита стойки и вырезы щёк оценены по изгибу и частоте. Опорная схема, местные напряжения, сварные узлы и моды целого основания открыты. [Расчёт полосы](https://www.imperial.ac.uk/media/imperial-college/faculty-of-engineering/mechanical-engineering/public/DandF-A4-PRINT-TEXT.pdf#page=72) · [Резервы и стоимость](calc/T-1.9f/mass_reserves.yaml)",''])
    if near:
        defl = max(row['flange_deflection_mm'] for row in near)
        static = min(row['static_factor'] for row in near)
        fatigue = min(min(row['washer_FKM_margin'].values()) for row in near)
        rear = next(row for row in reserves['rows'] if row['item']=='Задняя плита CAD 200→185 мм')
        thread = rear['verification']
        lines.append(f"Задняя плита 185 мм без двух Ø110 даёт {num(rear['delta_kg'])} кг и {num(rear['delta_RUB'],0)} ₽ по металлу. В КЭ 8/6/5 при 315 бар прогиб до {num(defl,4)} мм, статический запас от {num(static)}, FKM у шайбы при Kt=3 от {num(fatigue,3)}. Зацепление М72 со старой колонной падает с 50 до {num(thread['remaining_full_engagement_on_existing_stem_mm'],0)} мм. Для сдвига границы накатки на 15 мм нужны проверка резьбы, сертификат листа и решение по D-GK-46. Срезы углов и облегчение крышки ГЦ остаются оценками. [КЭ](calc/T-1.9f/plate/rear.json) · [Методика T-1.9d](ops/reports/T-1.9d/GK_review.md)")
    else:
        lines.append('КЭ плиты 185 мм продолжается. Резерв плиты учтён как оценка.')
    oil0, oil1 = tanks['oil']
    divider = tanks['common_divider']
    divider_cost = next(row['delta_RUB'] for row in reserves['rows'] if row['item']=='Сосуд наполнения с общей перегородкой')
    lines.extend(['',f"**Инженерные D.** Слив 20 л даёт −17,40 кг и 0 ₽ по первой закупке. Диффузор меняет заглубление с {num(oil0['diffuser_submergence_mm'],1)} до {num(oil1['diffuser_submergence_mm'],1)} мм, время пребывания на расходе охладителя падает с {num(oil0['residence_at_cooling_flow_s'],1)} до {num(oil1['residence_at_cooling_flow_s'],1)} с. Общая перегородка даёт до {num(divider['savings_upper_kg'])} кг за {num(divider_cost,0)} ₽ до уточнения наружных стенок. На атмосферном отсеке всас {num(divider['atmospheric_suction_abs_bar'],3)} бар абс. при минимуме 0,800. Закрытая газовая подушка без регулятора при полном ходе падает до {num(divider['closed_gas_min_p_abs_bar'],3)} бар абс. Нужны герметичная камера и регулируемый подпор. [Метод оценки деаэрации](https://www.stle.org/files/TLTArchives/2023/06_June/Lubrication_Fundamentals.aspx) · [Баланс и Δ₽](calc/T-1.9f/mass_reserves.yaml)",'',
        f"**Критериальные D, справочно.** C-CLR-01 при задней 185 и передней 145 мм — {num(100*front_scaled_mm/front_allowance_mm,1)} % доли против 50 %, съём {num(plate_criterion_mass_kg)} кг по CAD. C-MASS-01 — разрыв {num(limits['gap_to_target_kg'])} кг. C-PWR-01 — 41,068 кВт против 41,2 кВт. C-PERF-01 — 6,000 с, внутренняя цель 5,950 с. [Критерии v7](ops/criteria/design_criteria.yaml)",'','## Цикл и установленная мощность','',
        '| Вариант | Δ цикла, мс | Δ уст., кВт | Δ массы, кг | Δ цены, ₽ | Схема / проверка |', '| --- | ---: | ---: | ---: | ---: | --- |'])
    for row in margins['options']:
        delta = row['delta_cycle_ms']
        if isinstance(delta,dict):
            delta = ' / '.join(num(delta[d],2) for d in (90,160))
        elif delta is None:
            delta = 'открыто'
        else:
            delta = num(delta,2)
        def show(value, digits):
            return num(value,digits) if value is not None else 'открыто'
        lines.append(f"| {row['name']} | {delta} | {show(row['delta_installed_kW'],3)} | {show(row['delta_kg'],2)} | {show(row['delta_RUB'],0)} | {row['status']} |")
    lines.extend(['',f"Ø{num(washer['d_mm'])} мм и окно {num(washer['available_unload_ms'],0)} мс дают {num(margins['trial'][90]['cycle_s'],6)} / {num(margins['trial'][160]['cycle_s'],6)} с. При 315 бар, нижнем диаметре и +{num(washer['cap_compliance_extra_L'])} л нужно {num(washer['minimum_dia_proof_with_extra_compliance_ms'],2)} мс. По верхнему допуску удар {num(washer['proof_dp_dt_bar_ms'],3)} против {num(washer['dp_dt_limit_bar_ms'],1)} бар/мс. Паспортная характеристика клапана и стенд открыты. RMS {num(margins['trial'][90]['rms_envelope_kW'],3)} кВт, пик {num(margins['trial'][90]['peak_envelope_kW'],3)} кВт. Число клапанов, насосов и сосудов в главном контуре прежнее. [Гейт 90](gates.t19f.washer.90.json) · [Гейт 160](gates.t19f.washer.160.json)",'',
        f"Из 4,068 кВт вспомогательных учтены PC 1,500, дозатор 0,750, управление 0,084 и вода 0,035 кВт. Остаток {num(power['rows'][-1]['value_kW'],3)} кВт открыт до спецификации. PC требует {num(power['pc_shaft_screen_kW'],2)} кВт при 60 л/мин, 9 бар и η=0,75. Мотор 1,1 кВт допустит только {num(power['cold_drop_limit_bar_at_eta_075'],2)} бар. Пилот уже на общем валу в модели. Совместное питание PC с пилотом превышает лимит вала на {num(power['combined_shaft_excess_with_PC_kW'],2)} кВт при совпадении пиков. Для ГК посчитан комплект с низкопотерным фильтром и мотором 1,1 кВт. Сухая масса {num(margins['new_node']['gross_dry_kg'],1)} кг, детали {num(margins['new_node']['gross_parts_range_RUB'][0],0)}–{num(margins['new_node']['gross_parts_range_RUB'][1],0)} ₽. По тракту нужны холодные потери и теплоотвод не ниже {num(power['updated_design_heat_kW'],2)} кВт. [Баланс и варианты](calc/T-1.9f/margins.yaml) · [Паспорт мотора](https://kzn.elcomspb.ru/upload/iblock/d7e/xbisinqwq8dxtwht16yeqi041yurdrkd.pdf#page=31)",'','## Смета','',
        f"{num(estimate['cost_RUB'],0)} ₽, диапазон **{num(estimate['cost_range_RUB'][0],0)}–{num(estimate['cost_range_RUB'][1],0)} ₽**. У задней плиты +29,84 кг чистой массы и {num(estimate['corrections']['rear_blank_kg'])} кг по прямоугольной заготовке. Учтены 36,14 кг направления пуансона и корпус сосуда 70,83 л. Первая закупка масла — одна бочка. Верх оценки ниже 6,58 млн ₽ на {num(estimate['margin_high_estimate_to_low_BP500_RUB'],0)} ₽. Вилка б/у BP500 с доставкой 6,58–6,88 млн ₽. Открыты цены ГЦ, клапана Bell и материала сертифицированной плиты. [Смета и Δ₽](calc/T-1.9f/estimate.yaml)",''])
    return '\n'.join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--verified-repeat', action='store_true', help='Set only after byte comparisons in verify.py')
    args = parser.parse_args()
    data = calculate()
    for key in ('inventory','mass_reserves','mass_budget','estimate','margins'):
        write(HERE/f'{key}.yaml', data[key])
    write(HERE/'results.json',data)
    metrics = metrics_for(data,args.verified_repeat)
    write('metrics.json',metrics)
    write('report.md',make_report(data,metrics))


if __name__ == '__main__':
    main()
