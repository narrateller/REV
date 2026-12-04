"""Round 2 mass ledger and budget change, with unapplied reserves."""

from copy import deepcopy
from math import ceil, fsum, sqrt

from stack import area_mm2


STEEL_KG_PER_MM3 = 7.85e-6


def ring_kg(outer_mm, inner_mm, length_mm):
    return (area_mm2(outer_mm) - area_mm2(inner_mm)) * length_mm * STEEL_KG_PER_MM3


def mass_and_cost(old, estimate, base, stack, oil):
    tree, budget = deepcopy(old), deepcopy(estimate)
    f = stack['fixed']
    extension = stack['column_extension_mm']
    rates = estimate['rates']
    plate_rate = rates['steel_RUB_kg']['plate'] * (1 + rates['stock_waste_fraction']['plate'])
    alloy_rate = rates['steel_RUB_kg']['alloy'] * (1 + rates['stock_waste_fraction']['alloy'])
    contractor = rates['contractor_RUB_h']
    source_cost = {row['position']: row['total_RUB'] for row in estimate['purchased']}
    changes, machining = {}, []

    def change(group, item, delta_kg, delta_RUB, source):
        row = tree['items'][group]
        row[item] = row.get(item, 0) + delta_kg
        changes[f'{group}.{item}'] = dict(delta_kg=delta_kg, delta_RUB=delta_RUB, new_kg=row[item], source=source)

    def contract(name, hours, process, involved_kg):
        cost = hours * contractor[process]
        machining.append(dict(operation=name, process=process, mass_kg=involved_kg, hours=hours, cost_RUB=cost))
        return cost

    for item, outer, inner, cost in [('columns', 76, 0, alloy_rate), ('sleeves', 132, 82, plate_rate)]:
        delta_kg = 4 * ring_kg(outer, inner, extension)
        change('frame', item, delta_kg, delta_kg * cost, 'Размеры T-1.9d, длина из stack.yaml')

    old_OD, old_bore, barrel_length = base['cylinders']['main_body']['values']['barrel_dimensions_mm']
    barrel_delta = ring_kg(old_OD,f['main_bore_mm'],barrel_length)-ring_kg(old_OD,old_bore,barrel_length)
    change('main_cylinder','barrel',barrel_delta,0,'Увеличена расточка при той же заготовке Ø345.')
    punch_kg = stack['punch_length_mm'] * 149.6 * 59.6 * STEEL_KG_PER_MM3
    punch_kg -= old['items']['wear']['punch_tip']
    punch_delta = punch_kg - old['items']['tooling']['punch_and_carriage']
    change('tooling', 'punch_and_carriage', punch_delta, punch_delta * plate_rate,
           'Сплошное сечение эскиза 149,6×59,6, вычтен сменный торец из wear. Бюджет сопряжения и работы T-1.9d сохранён.')
    change('tooling', 'rapid_cylinders', -old['items']['tooling']['rapid_cylinders'],
           -fsum(source_cost['rapid_cylinders'])/2, 'Две наружные позиции заменены внутренним приводом.')

    neck_kg = ring_kg(f['neck_OD_mm'], f['neck_ID_mm'], f['neck_X_mm'][1] - f['neck_X_mm'][0])
    neck_contract = contract('Букса с удлинённой шейкой, расточка, опорные торцы, резьба кольца', 16, 'turn', neck_kg)
    neck_contract += contract('Бурт, механическая обработка опорной плоскости и контроль', 6, 'test',
                              old['items']['main_cylinder']['mounting_collar'])
    change('main_cylinder', 'compression_neck', neck_kg, neck_kg * alloy_rate + neck_contract,
           'Добавлена цилиндрическая часть буксы; кольцо Ø345/440×70 включено в исходную массу.')
    retained_length = base['cylinders']['main_body']['values']['rod_dimensions_mm'][1]
    home = stack['poses']['home']
    blind_length = home['fast_advance_oil_X_mm'][1] - home['piston_X_mm'][0]
    old_rod_OD_mm = f['effective_main_rod_mm']
    rod_delta = (ring_kg(f['main_rod_OD_mm'], 0, stack['main_rod_length_mm'])
                 + ring_kg(f['main_bore_mm']-1, f['main_rod_OD_mm'], 65)
                 - ring_kg(old_rod_OD_mm, 0, retained_length)
                 - ring_kg(old_bore-1, old_rod_OD_mm, 65)
                 - ring_kg(f['fast_bore_mm'], 0, blind_length))
    rod_contract = contract('Глухая расточка и хон Ø113,14×521 в подвижном штоке', 16, 'mill',
                            old['items']['main_cylinder']['rod_and_piston'] + rod_delta)
    change('main_cylinder', 'rod_and_piston', rod_delta, rod_contract + (rod_delta + ring_kg(f['fast_bore_mm'],0,blind_length))*alloy_rate,
           'Одна глухая расточка; стоимость удаляемой стружки не зачтена.')

    stem_length = f['fast_stem_X_mm'][1] - f['main_bottom_cover_X_mm'][0]
    fast_kg = (ring_kg(f['fast_stem_OD_mm'], 0, stem_length)
              - 2 * ring_kg(f['fast_feed_bore_mm'], 0, stem_length)
              + ring_kg(f['fast_bore_mm'], f['fast_stem_OD_mm'], 30)
              + ring_kg(f['fast_bore_mm'], f['fast_stem_OD_mm'], 25))
    contract_fast = contract('Два глубоких сверления Ø24 по 591 мм и поперечные выходы', 12, 'mill', fast_kg)
    contract_fast += contract('Шлифовка Ø70,71, посадки поршня, направляющая и уплотнения', 10, 'turn', fast_kg)
    contract_fast += contract('ТО и стендовая проверка внутренних полостей', 10, 'test', fast_kg)
    change('main_cylinder', 'nested_rapid', fast_kg, fast_kg * alloy_rate + contract_fast,
           'Толщина поршня 30 мм и втулки 25 мм. Заготовка и плановый подряд по ставкам T-1.9d.')

    cap_drilled_kg = (2*ring_kg(sqrt(2)*50,0,95) + ring_kg(40,0,95) + ring_kg(40,0,95)
                      + ring_kg(f['nose_guide_ID_mm'],183,95))
    cap_contract = contract('Дно: напорные сверления, уплотнение и посадка неподвижного штока', 16, 'mill',
                            old['items']['main_cylinder']['two_heads'] - cap_drilled_kg)
    change('main_cylinder', 'two_heads', -cap_drilled_kg, cap_contract,
           'Стружка отверстий в унаследованной заготовке. Квалификация новых отверстий открыта.')

    # China Rongsui listing is a market analogue for Bell, not a Bell quote.
    valve_budget_RUB = 321 * 82.838
    change('station', 'prefill', 12.3-old['items']['station']['prefill'],
           valve_budget_RUB-fsum(source_cost['prefill'])/2,
           'Bell SVF-100-21C 12,3 кг, цена по FOB-аналогу Rongsui $321 × курс ЦБ. НДС, логистика и цена Bell открыты.')
    x_mm,y_mm,z_mm = oil["prefill_block_envelope_mm"]
    blank_mm3 = x_mm*y_mm*z_mm
    # Cutters only inside the new block: gross less the same modelled overlaps.
    pf_in_block_L = oil['parts']['PF_B']['analytical_L'] - 2*area_mm2(sqrt(2)*50)*95/1e6 - area_mm2(130)*22/1e6
    block_kg = (125*125*105+blank_mm3-pf_in_block_L*1e6)*STEEL_KG_PER_MM3 + ring_kg(240,130,20)
    block_cost = contract('Компактный коллектор и напорная развилка PF', 12, 'mill', block_kg)
    change('station', 'headers_filter_and_tubes', block_kg, block_kg*plate_rate+block_cost,
           'Заготовка Huade и сверлёный блок 140×270×120 и кольцевая переходная обойма, вычтены каналы PF. Старые трубные позиции в квоте.')
    change('station', 'metering_and_decompression', 0, 0,
           'Декомпрессия Huade и распределение быстрого хода по базе сохранены.')
    change('station', 'plant_oil', (oil['V_out_L'] - 3.366) * .87, 0, 'Наружные каналы против инвентаря T-2.10.')
    # Internal swept inventory is redistributed. Add only the extra fixed
    # geometric volume above the original 15 mm dead space.
    change('main_cylinder', 'oil', (oil['fixed_dead_L'] + fsum(oil['nested_dead_L'].values()) - .827318790368787) * .87, 0,
           'Геометрическая заправка внутренних быстроходных полостей. Vcomp не добавляет массы.')

    tree['groups_kg'] = {group: fsum(items.values()) for group, items in tree['items'].items()}
    total_kg = fsum(tree['groups_kg'].values())
    cost_delta = fsum(row['delta_RUB'] for row in changes.values())
    # Apply paired range adjustments for positions actually removed from the
    # baseline; retain the inherited upper prefill budget as landed-risk allowance.
    removed_pair_mid_RUB = fsum(source_cost['rapid_cylinders'])/2
    old_valve_mid_RUB = fsum(source_cost['prefill'])/2
    low = (estimate['cost_range_RUB'][0] + cost_delta + removed_pair_mid_RUB - source_cost['rapid_cylinders'][0]
           + old_valve_mid_RUB - source_cost['prefill'][0])
    high = (estimate['cost_range_RUB'][1] + cost_delta + removed_pair_mid_RUB - source_cost['rapid_cylinders'][1]
            + old_valve_mid_RUB - valve_budget_RUB)
    nested_contract_h = fsum(row['hours'] for row in machining[:-1])
    nested_delta_RUB = fsum(value['delta_RUB'] for key,value in changes.items() if key.startswith('main_cylinder.'))
    nested_range_RUB = [value+nested_delta_RUB for value in source_cost['main_cylinder']]
    active_costs = {'main_cylinder':nested_range_RUB, 'prefill':[valve_budget_RUB,source_cost['prefill'][1]]}
    budget['baseline_subtotals'] = budget.pop('subtotals')
    budget['purchased'] = [dict(row,total_RUB=active_costs.get(row['position'],row['total_RUB']))
                           for row in budget['purchased'] if row['position']!='rapid_cylinders']
    tree.update(source='calc/T-1.9d/mass_tree.json', total_kg=total_kg, previous_total_kg=old['total_kg'],
                delta_kg=total_kg-old['total_kg'], reserve_kg=old['max_kg']-total_kg, changes=changes,
                column_length_mm=old['column_length_mm']+extension,
                mass_compensation_required=total_kg>old['max_kg'],
                scope='Масса эскиза. Без экономии по резервам; габариты блока и детали соединения проверить.')
    budget.update(original='calc/T-1.9d/estimate.yaml', cost_RUB=estimate['cost_RUB']+cost_delta,
                  cost_range_RUB=[low, high], changes_t19e=changes, known_delta_RUB=cost_delta,
                  contract_t19e=machining, nested_cylinder_contract_h=nested_contract_h,
                  nested_cylinder_lead_proxy_workdays=20+ceil(nested_contract_h/8),
                  nested_cylinder_RUB=nested_range_RUB,
                  scope_t19e='Эскизная смета от T-1.9d. Точная мехобработка подрядом. Котировки Bell, и цилиндра открыты.')
    return tree, budget


def reserves(tree, estimate):
    plate_rate = estimate['rates']['steel_RUB_kg']['plate'] * (1 + estimate['rates']['stock_waste_fraction']['plate'])
    alloy_rate = estimate['rates']['steel_RUB_kg']['alloy'] * (1 + estimate['rates']['stock_waste_fraction']['alloy'])
    shop = estimate['rates']['shop_RUB_h']
    milling = estimate['rates']['contractor_RUB_h']['mill']
    rows = []

    def row(node, saving_kg, change_RUB, complexity, verification, source, status='оценка', requires_D=False, credit=True):
        rows.append(dict(node=node, delta_kg=-saving_kg, delta_RUB=change_RUB,
                         kg_per_RUB=saving_kg/abs(change_RUB) if change_RUB else None,
                         complexity=complexity, verification=verification, source=source,
                         status=status, requires_D=requires_D, credit=credit, applied=False))

    # Identical increments of steel volume are credited once, in disjoint subassemblies.
    roof_stock_kg = 2 * 295 * 20 * 195 * STEEL_KG_PER_MM3
    row('Крыша: симметричная выборка запаса снаружи стенок', roof_stock_kg, 2*milling,
        'Два прохода фрезы, без новых сварных швов.', 'КЭ окна/крыши при 315 бар, FKM и отвод башмака.',
        'design/layout.a20.yaml#bodies.ChamberAndRoof: 265×195, 295 по оси. Снять снаружи по 20 мм.')
    shoe_kg = 199.6*149.6*25*STEEL_KG_PER_MM3
    row('Оснастка: бюджет массы башмака → обмер', 64-2*shoe_kg, 0,
        'Уточнить квоту по оснастке.',
        'Сток 5,86 кг ×2. КЭ и взвешивание полного башмака.', 'design/layout.a20.yaml#bodies.PrepressShoe', credit=False)
    corner_kg = 4*(80*80/2)*(155+200)*STEEL_KG_PER_MM3
    row('Рама: внешние углы обеих плит', corner_kg, 2*shop,
        'Четыре диагонали при существующем раскрое, без точной обработки.',
        'От среза до оси колонны 84,9 мм, от шайбы 18,9 мм. КЭ 8/6/5, FKM у опор.',
        'T-1.9d: плиты 680×640, опоры ±230, шайбы Ø132. Эскиз срезов 80×80.')
    rail_kg = 2*4*250*65*12*STEEL_KG_PER_MM3
    row('Рама: окна в продольных щеках основания', rail_kg, 2*shop,
        'Вырезы при лазерной резке, число деталей и сварных швов прежнее.',
        'Две щеки 1280×200×12, по четыре окна 250×65, стенка между окнами ≥40. Проверить изгиб, опрокидывание и моды.',
        'calc/T-1.9/engineering.py#frame_screen')
    tank = tree['tank_reserve']
    t = tank['proposed_wall_mm']
    hydro_MPa = 870*9.81*.4/1e6
    tank_stress = 6*hydro_MPa*400**2/(8*t**2)
    tank_delta = 5*hydro_MPa*400**4/(384*210000*(t**3/12))
    row('Станция: стенки сливного бака 4 → 3 мм', -tank['delta_kg'], tank['delta_RUB'],
        'Та же сварка, шаблон от коробления.',
        f'Полоса стенки {tank_stress:.1f} МПа / {tank_delta:.2f} мм. Днище и крепления проверить.', tank['source'], 'посчитано')
    base_kg = 500*700*5*STEEL_KG_PER_MM3
    row('Станция: плита стойки бака 15 → 10 мм', base_kg, -base_kg*plate_rate,
        'Тот же раскрой. Подмоторная опора вне облегчения.',
        'Проверить прогиб при полной заправке, вибрацию и кронштейны.',
        'design/layout.a20.yaml#bodies.StationBase: опорная плита 500×700×15.')
    head_kg = ring_kg(440,183,10)
    row('ГЦ: передняя крышка 95 → 85 вне шейки', head_kg, -head_kg*alloy_rate,
        'Меньше заготовка, число токарных операций прежнее.',
        'Пластина σ=143,86×(95/85)²=179,8 МПа, общий запас 3,61. КЭ отверстий, уплотнений и FKM.',
        'calc/T-1.9/engineering.py#cylinder_screen')
    rear_head_kg = ring_kg(440,380,15)
    row('ГЦ: задняя крышка, периферия вне PCD365', rear_head_kg, 4*milling,
        'Один проход по кольцу, дополнительная проверка опор M30.',
        'КЭ клапана, штока и шайб.',
        'T-1.9d: Ø440×95 и PCD365. Эскиз уступа за Ø380 глубиной 15 мм.', credit=False)
    tube_kg = ring_kg(70,50,700)
    row('Станция: коллекторы и трубопровод', tube_kg, -tube_kg*plate_rate,
        'Исключить 0,7 м линии при установке блока на крышку.',
        'Обмер добавленного блока, сверка оставшейся трассы и волны давления.',
        'T-2.10 routes P0/HP/MH; Ø50 проход, Ø70 сметная огибающая.')
    reserve = tree['items']['station']['metering_and_decompression']
    row('Станция: дозирование и предразгрузка, общая плита', 125*125*35*STEEL_KG_PER_MM3,
        10*milling, 'Одна обработанная плита вместо основания двух блоков, меньше соединений.',
        f'Нынешняя квота {reserve:.1f} кг. CAD, расчёт каналов, повтор G-CYCLE и стендовое dp/dt.',
        'Huade LC40: монтажный квадрат 125. Сэкономленная плита 35 мм по эскизу.')
    vessel = tree['items']['station']['prefill_vessel']
    row('Станция: сосуд наполнения в общей перегородке', vessel*.75, -vessel*.75*plate_rate+16*shop,
        'Снимается сосуд, остаются общая перегородка и устройство подпора.',
        'Проверить цикл, кавитацию, автоподпор и термобаланс при пересмотре компоновки двух баков.',
        'T-1.9d: сосуд 61,73 кг. 25% возвращено под перегородку.', requires_D=True)
    row('Станция: слить 20 л из сливного контура', 20*.87, 0,
        'Сокращение заправки, без мехобработки.', 'Термобаланс, деаэрация, высота над всасом, устойчивость вспенивания.',
        'T-1.9d: 90 л в сливном баке, отдельный объём наполнения 65 л.', requires_D=True)
    plates_kg = 469.207*(15/200) + 491.331*(10/155)
    row('Рама: ослабление доли прогиба, плиты 185/145 мм', plates_kg, -plates_kg*plate_rate,
        'Те же операции, другой лист. Конфликтует с суммой по срезу углов.',
        'Передняя плита 0,1412×(155/145)³≈0,1725 мм. Пересмотр C-CLR-01, КЭ и FKM.',
        'T-1.9d: плиты 200/155 мм; оценка по масштабированию t⁻³.', requires_D=True)
    # Zero cost first, then all matched comparisons by kg per absolute ruble.
    rows.sort(key=lambda r: (r['requires_D'], r['kg_per_RUB'] is not None, -(r['kg_per_RUB'] or 0)))
    eligible_kg = -fsum(r['delta_kg'] for r in rows if r['credit'] and not r['requires_D'])
    special_kg = -fsum(r['delta_kg'] for r in rows if r['requires_D'])
    return dict(order='Нулевая цена, затем кг/|Δ₽| по убыванию внутри каждого блока.',
                rows=rows, total_candidate_kg=eligible_kg, requires_D_kg_before_overlap=special_kg,
                remaining_to_4000_kg=max(0, tree['total_kg']-eligible_kg-4000),
                mass_after_candidates_kg=tree['total_kg']-eligible_kg, verified_reserve_kg=0)
