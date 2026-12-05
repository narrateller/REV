"""Publish the round 2 acceptance and verify the delivered calculation set."""

from hashlib import sha256
from math import tau
from xml.etree import ElementTree as ET

from cycle import OUTPUT, ROOT, WORK, read, read_json, write, write_json
import heat
import mass
import mutation
import pilot
import procurement


PRIMARY = ('a110', 'a110.160')
VARIANTS = ('a110.no_priority', 'a110.iek', 'a110.elmash', 'a110.esq1460')


def number(value, places=2):
    return f'{value:.{places}f}'.replace('.', ',')


def relative(path):
    return path.relative_to(ROOT).as_posix()


def gate_data(label):
    path = OUTPUT / f'gates.t25d.{label}.json'
    data = read_json(path)
    normalized = data['input'].replace('\\', '/')
    param_path = f'calc/T-2.5d/params/params.{label}.yaml'
    assert normalized == param_path, (path, normalized)
    return data


def cycle_summary(data):
    cycle = next(row for row in data['gates'] if row['id'] == 'G-CYCLE')
    details = cycle['details']
    cases = {str(row['bulk_density_kg_m3']): {
        k: row[k] for k in ('cycle_s', 'rms_kW', 'peak_kW', 'oil_heat_kW', 'status')
    } for row in details['feed_overlap_by_density']}
    return dict(cases=cases, rms_kW=details['rms_power_kW'], peak_kW=details['peak_drive_power_kW'],
                installed_kW=details['installed_kW'], status=cycle['status'],
                other_gates={row['id']: {'status': row['status'], 'value': row['value'], 'unit': row['unit']}
                             for row in data['gates'] if row['id'] != 'G-CYCLE'},
                criteria_sha256=data['criteria_sha256'])


def calculate_twice(sources):
    def calculate():
        return dict(mass=mass.calculate(sources), estimate=mass.estimate(sources), heat=heat.calculate(sources),
                    pilot={str(density): pilot.calculate(sources, density) for density in (90, 160)},
                    mutation=mutation.calculate())

    return (calculate(), calculate())


def load_gates():
    raw = {label: gate_data(label) for label in PRIMARY + VARIANTS + ('a110.no_priority.160',
           'a110.iek.160', 'a110.elmash.160', 'a110.esq1460.160')}
    cycles = {key: cycle_summary(data) for key, data in raw.items()}
    real = read_json(OUTPUT / 'gates.t25d.real.json')
    assert real['input'] == 'calc/T-2.5d/purchased.yaml'
    criteria_hash = sha256((ROOT / 'ops/criteria/design_criteria.yaml').read_bytes()).hexdigest()
    assert all(g['criteria_sha256'] == criteria_hash for g in (*raw.values(), real))
    return raw, cycles, real['gates'][0]


def validate_design(purchased):
    circuit = read(WORK / 'circuit.yaml')
    design = ET.parse(WORK / 'circuit.svg').getroot()
    assert design.tag.endswith('}svg')
    for link in circuit['lines']:
        assert all(link[side].split('.')[0] in circuit['nodes'] for side in ('source', 'target'))
    for suffix in ('', '.160'):
        parent = read(ROOT / f'calc/T-2.9h/params/params.a_std{suffix}.yaml')
        revised = read(WORK / f'params/params.a110{suffix}.yaml')
        for key in ('main_cylinder', 'physical_main_cylinder', 'precompaction', 'chamber'):
            assert revised.get(key) == parent.get(key), key
        for key in ('process', 'decompression', 'valves', 'geometry'):
            assert revised['cycle_model'].get(key) == parent['cycle_model'].get(key), key
        assert revised['cycle_model']['sequence']['tail_oil_priority']['hardware']['pressure_drop_bar'] == 12
    forbidden = ('PLP10', 'HVSP')
    assert all(token not in (WORK / 'purchased.yaml').read_text(encoding='utf-8') for token in forbidden)
    return procurement.complexity(purchased)


def render(metrics, result, tests, rows, sources, failures):
    fmt = number
    cycles = result['cycle']
    main = cycles['a110']
    thermal = result['heat']
    ledger = result['mass']
    cost = result['estimate']
    mot = result['motor']
    pilots = result['pilot']
    pilot_data = pilots['90']
    water, air = thermal['water'], thermal['air']
    shell = thermal['water_shell_alternative']
    water_spec = sources['round_2']['water_plate']
    esq = sources['motor']['esq']
    source2 = sources['round_2']
    text = [
        '## Итог', '',
        f"**{metrics['status']}.** Станция {fmt(ledger['station_dry_screen_kg'],1)} кг по сухой сметной оценке / 878 кг. Машина ≈ {fmt(ledger['machine_dry_station_screen_kg'],0)} кг против BP500 3 050 кг. Верх после мотора и УПП {fmt(cost['machine_top_after_priced_changes_RUB']/1e6,3)} млн ₽ против б/у BP500 6,58 млн ₽.", '',
        '| Критерий приёмки карточки | Значение | Предел | PASS/FAIL |',
        '|---|---|---|---|',
    ]
    text += [f"| {key} | {value} | {limit} | {'PASS' if metrics['acceptance'][key]['pass'] else 'FAIL'} |"
             for key, value, limit in rows]
    assert len(text) == 12
    text.extend([
        '', '## Цикл и привод', '',
        '| Конфигурация | Цикл при 90 / 160 кг/м³, с | RMS / пик, кВт | G-CYCLE |',
        '|---|---:|---:|---|',
    ])
    names = {'a110': 'ESQ, Ø110, PRI 12 бар', 'a110.iek': 'IEK 200M B35, 1470 об/мин',
             'a110.elmash': 'ЭЛМАШ 200M B35, 1475 об/мин', 'a110.esq1460': 'ESQ, оценка при 1460 об/мин',
             'a110.no_priority': 'Штатное совмещение без приоритета'}
    for key in ('a110', 'a110.no_priority', 'a110.iek', 'a110.elmash', 'a110.esq1460'):
        row = cycles[key]
        text.append(f"| {names[key]} | {fmt(row['cases']['90']['cycle_s'],3)} / {fmt(row['cases']['160']['cycle_s'],3)} | {fmt(row['rms_kW'])} / {fmt(row['peak_kW'])} | {row['status']} |")
    text += [
        '', f"G-PFACE {fmt(main['other_gates']['G-PFACE']['value'],3)} МПа и G-DOSE {main['other_gates']['G-DOSE']['value']} мм прошли при обоих входах. G-CYCLE считает обе плотности для каждого входа. Прессовое время независимой модели отличается по причине, отмеченной в T-2.9h. Для приёмки применён G-CYCLE.", '',
        'В PRI подача CF 155,4 л/мин при проектном входе до 261 л/мин. Независимая модель даёт 258,4 л/мин на входе. Hengli 2FRM16-160 даёт 315 бар, 7,4 кг и 5–12 бар минимального перепада A→B. График A→B в паспорте показывает расход по положению ручки. График Δp(Q) направления B→A относится к обратному тракту. В модель введены 12 бар по решению ГК. Нужна проверка обеих ветвей блока и динамики крышки при распределении 155,4/105,6. Аналоги — Huade 2FRM16 и Taifeng TLC/TLFA25. КПТ-160 имеет опубликованный номинал 160 л/мин, допуск на 261 л/мин открыт. В крупном ряду 12 из 12 позиций (4 DV + 1 MF + 2 R + 1 MD + 3 RV + 1 PRI_EF). Рабочих ГА 0. [Hengli, стр. 4–5](' + source2['priority']['catalog'] + '), [Taifeng](' + source2['priority']['alternate_logic'] + ').', '',
        f"ESQ IM2001 B35 весит 256 кг (−50 кг), КПД {fmt(esq['efficiency_pct'],1)}%. Таблица 6.3.1 даёт вал Ø60×140, фланец Ø450/400/350 с восемью отверстиями. Для ГОСТ 31606‑2024, приложение А, 37 кВт/4p соответствует 200M по варианту I и 225S по варианту II. IEC 200M прошёл проверку ряда. 1470 об/мин подтверждены для прежнего 5АИ У2. Для текущего артикула 01.01.213504 нужны паспорт S1 и обороты под нагрузкой: карточка Элком приводит синхронные 1500 об/мин. Сторонняя карточка указывает S4 и 240 кг. При 1470 об/мин расчётный номинальный момент {fmt(mot['rated_torque_screen_Nm'],1)} Н·м, пик {fmt(mot['peak_torque_screen_Nm'],1)} Н·м. Прямой пуск ≈{fmt(mot['direct_start_A'],0)} А исключён. ОВЕН 75 А, предел для нормального пуска ≈{fmt(mot['softstart_current_screen_A'],0)} А, с разгрузкой P1/PX/PXA. Подтвердить ток сети и время разгона. [Элком, табл. 6.3.1]({source2['motor']['flange_dimension_source']}), [Шильдик прежнего 5АИ]({source2['motor']['older_nameplate']}), [ОВЕН]({source2['motor']['starter']}).", '',
        '## Пилот, охлаждение и фильтрация', '',
        f"Huade публикует K01 для 180, SAE A 82-2 и 5/8″ 9T, A1 = 265 мм. Базовый A4VSO180 DR весит 102 кг. Модельный код LR2G/30R-PPB13K01 составлен из опций. Серийные AH/AWD с N00 выпускаются без сквозного привода. Цикл использует карту AH N00 из T-2.9h. Для переноса нужны кривые Huade K01 при 38 кВт, паспорт, длина и масса тандема после увязки SAE A с SAE AA. Второй серийный насос — Hilead HL-A4VSO180 (350 бар, 103 кг, регулятор LR2G в ряду). Его сквозной код и OEM АксесГидро не установлены. [Huade, стр. 4 и 36]({source2['through_drive']['catalog']}), [Hengyuhang]({source2['through_drive']['tandem']}).", '',
        f"Тандем 1,6/3,2 см³/об при 1470 об/мин, ηv 0,85, даёт {fmt(pilot_data['model_net_L_min'][0])}/{fmt(pilot_data['model_net_L_min'][1])} л/мин. При 150 бар на валу {fmt(pilot_data['charge_both_shaft_kW'])} кВт и {fmt(pilot_data['charge_both_torque_Nm'],1)} Н·м. Независимые XV/XVA подают из резерва окна 100 мс, реакция 50 мс. X150 {fmt(pilots['90']['X150_bar'])}/{fmt(pilots['160']['X150_bar'])} бар, спад ВД {fmt(pilot_data['high_pressure']['dp_dt_bar_ms'])} бар/мс против 4,40 на окне 1 мс, MD {fmt(pilot_data['high_pressure']['Q_L_min_by_element']['MD'],0)} против 1100 л/мин. Модель PXA проходит. Отдельный привод 3 кВт даёт {fmt(pilot_data['installed_with_separate_pilot_screen_kW'],3)} кВт и выходит за 41,2.", '',
        f"Тепло по T-2.9h 17,91 кВт. С PRI 12 бар и новым пилотом расчёт A110 даёт {fmt(result['max_cycle_heat_kW'])} кВт, с верхом 1,5 кВт от CP — {fmt(result['max_heat_with_circulation_kW'])} кВт. Baode DOC30/70, 126,4 л/мин ISO VG 46 и 72 л/мин воды из доступных 150. При масле 65/49 °C и воде 30/40 °C таблица даёт 59,9 кВт, водяной баланс — {fmt(water['water_balance_rating_kW'])} кВт. Меньшая оценка после приведения к 55/30 °C и 0,85×0,85 даёт **{fmt(water['dirty_kW'])} кВт**. Расчёт по сопротивлениям загрязнения при этом балансе потребует площадь ≥{fmt(water['needed_area_for_TEMA_m2'])} м². Площадь, перепады и объёмы полостей Baode открыты. Milehertz GLC2-3.5 (41 кг) даёт {fmt(shell['dirty_kW'])} кВт при использовании верхнего конца диапазона, Δp масла ≤1 бар и воды ≤0,5 бар по таблице серии. Для ГС Юнит СО-21-В есть точка 13 кВт при воде 30 °C. Воздушный резерв AH3818T‑CA — {fmt(air['dirty_kW'])} кВт при 150 л/мин, 40 °C воздуха, 104 кг и 0,90 кВт вентилятора. С ним {fmt(air['installed_kW'],3)} кВт. Съёмная сетка требует проверки сопротивления. [Baode, таблица Oil 46 HT]({water_spec['catalog']}), [Milehertz]({source2['water']['catalog']}), [ГС Юнит]({source2['water']['ru_reference']}), [Dongxu]({source2['air']['catalog']}).", '',
        f"CP с 1,5 кВт должен подать 136,4 л/мин при общем Δp до 2 бар. GP4K112 даёт {fmt(thermal['circulation']['pump_net_screen_L_min'],1)} л/мин по расчётному ηv 0,90. Допуск чистого перепада HXW ≈{fmt(thermal['circulation']['permissible_plate_clean_dp_bar'])} бар по маслу. На воде из расчётных 1,9 бар остаётся {fmt(water['water_exchanger_and_balancing_dp_remaining_bar'])} бар для HXW и балансировки после WV, сетчатого фильтра, QW и труб. Версия CP с мотором 2,2 кВт даёт {fmt(thermal['installed_for_2p2_circulation_kW'],3)} кВт. FK получает 10 л/мин от CP. AYATER 9020 заявляет 3 мкм(c) и βx(c) ≥2000 по ISO 16889. Нужны код элемента/корпуса и кривая Δp. Сигнал загрязнения при 1 бар (≈17 Вт гидравлических потерь), остаток до 1 бар распределяется на BAL, FTK и линии. Цель ISO 4406 18/16/13 по более чувствительной аппаратуре. Контроль пробой масла. [Poocca]({source2['circulation']['source']}), [Ayater]({source2['filter']['ayater']}).", '',
        '## Масса, цена и незакрытая комплектация', '',
        f"Относительно T‑2.9h сухая оценка изменилась на {fmt(ledger['station_dry_delta_kg'],1)} кг. Из неё двигатель −50 кг, охлаждающий и пилотный агрегаты за вычетом прежней квоты −1,5 кг до массы тандема, пластинчатый HXW −18,2 кг по аналогу HBE, приоритет +8 кг, фильтры, расходомер и новые трубки +{fmt(sum(ledger['rows'][k]['screen_kg'] for k in ('Фильтр основного слива','Почечный фильтр','Водяной фильтр и расходомер','Новые трубы FK')),2)} кг. Bell 12,3 кг в бюджете ГЦ. Для воды и всех открытых деталей остаётся {fmt(ledger['mass_to_allow_for_water_and_open_items_kg'])} кг, в том числе до {fmt(ledger['shell_water_only_envelope_kg'])} кг воды по внешнему объёму аппарата. Массу комплектации подтвердить по КД. В масле база 169,867 кг. Только новые прямые трубки FK Ø16×2 длиной 1,2 м добавляют 0,136 л. Остаётся {fmt(ledger['oil_remaining_net_volume_L'],3)} л на нетто-дельту полостей и заменяемых ветвей. PipeOil в T‑2.10 — остаток инвентаря без разбивки. Для зачёта нужен баланс линий и уровней T0. Бюджет v3 и общий резерв 41 кг сохранены.", '',
        f"Мотор 121 274 ₽ вместо 469 709 ₽, экономия 348 435 ₽. УПП 43 493 ₽ и 1,7 кг учтены в электрике. От условного верха после этих двух строк до цены б/у BP500 остаётся {fmt(cost['room_to_used_BP500_after_priced_changes_RUB']/1000,1)} тыс. ₽. Цена полного комплекта открыта. [RFQ, п. 10](ops/reports/T-1.9c/RFQ_list.md), [Прайс ОВЕН]({source2['motor']['starter_price']}).", '',
        f"G‑REAL {metrics['real_gate_status']}, {result['real_counts']['PASS']} PASS / {result['real_counts']['WARN']} WARN / {result['real_counts']['FAIL']} FAIL. Два образца Huade/Lixin для 4WEH25, два производителя манжет Ø70 в ведомости. Серийная канавка и рабочий режим уточняются в КД ГЦ. Остались следующие позиции:", '',
        *[f"- **{row['id']}**. {row['replacement']} {row['closure']}." for row in failures], '',
        f"Дельта блокировок поймала {tests['mutation']['caught']}/{tests['mutation']['mutations']} мутаций. `cycle.py`, `pilot_density.py`, `circuit.py`, `independent.py`, `procurement.py`, `publish.py` запускаются Python 3.13 из корня. `publish.py` повторяет массу, тепло, пилот и мутации и сверяет оба прогона и UTF-8. Схема функциональная, испытания и КД открыты.",
    ]
    return '\n'.join(text) + '\n'


def publish():
    sources = read(WORK / 'sources.yaml')
    purchased = read(WORK / 'purchased.yaml')
    complexity = validate_design(purchased)
    raw_gates, cycles, real = load_gates()
    first, second = calculate_twice(sources)
    first_pass = {name: first[name] == second[name] for name in ('mass', 'heat', 'pilot', 'mutation', 'estimate')}
    assert all(first_pass.values())
    nominal = cycles['a110']
    assert nominal == cycles['a110.160']
    thermal, ledger, estimate = (first[key] for key in ('heat', 'mass', 'estimate'))
    mutation_result = first['mutation']
    pilots = first['pilot']
    max_heat_kW = max(row['oil_heat_kW'] for row in nominal['cases'].values())
    rpm = sources['round_2']['motor']['screening_rpm']
    esq = sources['motor']['esq']
    motor = dict(rated_rpm=esq['rated_rpm'], screen_rpm=rpm,
                 rated_torque_screen_Nm=esq['mechanical_kW'] * 60000 / (tau*rpm),
                 peak_torque_screen_Nm=nominal['peak_kW'] * 60000 / (tau*rpm),
                 direct_start_A=esq['current_380V_A'] * esq['start_current_ratio'],
                 softstart_current_screen_A=esq['current_380V_A'] * sources['round_2']['motor']['starter_current_ratio_limit'])
    real_items = real['details']['lists'][0]['items']
    source_items = {r['id']: r for r in purchased['items']}
    failures = [source_items[r['id']] for r in real_items if r['status'] == 'FAIL']
    assert all(r.get('replacement') and r.get('closure') for r in failures)
    out_of_standard = sum(dim['status'] == 'FAIL' for r in real_items for dim in r['dimensions'])
    cycle_s_90, cycle_s_160 = (nominal['cases'][k]['cycle_s'] for k in ('90', '160'))
    x150 = min(r['X150_bar'] for r in pilots.values())
    fmt = number
    rows = [
        ('G-CYCLE A110 и привод', f"{fmt(cycle_s_90,3)} / {fmt(cycle_s_160,3)} с, {fmt(nominal['rms_kW'])} / {fmt(nominal['peak_kW'])} / {fmt(nominal['installed_kW'],3)} кВт. Открыты паспорт ESQ S1 и точка PRI", '≤5,95 с при 90/160 кг/м³. RMS/пик/установленная ≤32/45/41,2 кВт. Паспортные данные'),
        ('G-REAL станции', f"{real['status']}, {len(failures)} позиции с заменами и карточками. Вне ряда {out_of_standard}. Рабочая точка PRI открыта", '≥1, цель 2. 0 вне ряда. Допуск FAIL с заменой. Паспортные точки'),
        ('Охладитель, байпас 3 мкм, X150', f"Оценка {fmt(thermal['water']['dirty_kW'])} кВт. β3(c) ≥2000 для опции элемента. X150 {fmt(x150)} бар. Открыты Δp HXW, ветвь FK, адаптер X150", '≥21,3 кВт на воде 30 °C. β3(c) ≥200. X150 ≥120 бар и проверка T-0.4c'),
        ('Масса станции, масло, смета', f"{fmt(ledger['station_dry_screen_kg'])} кг сухая сметная оценка. {fmt(ledger['oil_after_new_straight_tubes_kg'],3)} кг до полостей. Мотор −348,4 тыс. ₽. Комплектация и объёмы открыты", '≤878 кг, ≤170 кг. Компенсация мотора'),
        ('Мутационный тест блокировок', f"{mutation_result['caught']}/{mutation_result['mutations']}", 'Все мутации'),
        ('Двойной прогон и UTF-8', 'Масса, тепло, пилот совпали. 0 двойных вопросительных знаков', 'Совпадение, UTF-8, 0 двойных вопросительных знаков'),
    ]
    passed = [False, False, False, False, mutation_result['passed'], all(first_pass.values())]
    metrics = dict(
        task='T-2.5d', round=2, status='STOP', cycle_s_90=cycle_s_90, cycle_s_160=cycle_s_160,
        rms_kW=nominal['rms_kW'], peak_kW=nominal['peak_kW'], installed_kW=nominal['installed_kW'],
        motor_kg=esq['mass_kg'], motor_rpm=esq['rated_rpm'], motor_rpm_screen=rpm,
        priority_dp_bar=sources['round_2']['priority']['applied_dp_bar'],
        cooler_kW_dirty=thermal['water']['dirty_kW'], cooler_working_point_confirmed=False,
        filter_beta=thermal['filter']['beta3c_assembly_confirmed'], filter_beta3c_catalogue_option=thermal['filter']['beta3c_catalogue_option'],
        pilot_X150_bar=x150, pilot_X150_bar_90=pilots['90']['X150_bar'], pilot_X150_bar_160=pilots['160']['X150_bar'],
        pilot_calculation_pass=all(r['calculation_passed'] for r in pilots.values()),
        station_kg=ledger['station_dry_screen_kg'], station_kg_verified=ledger['station_kg'], station_mass_basis='dry_screen',
        oil_kg=ledger['oil_after_new_straight_tubes_kg'], oil_kg_verified=ledger['oil_kg'], oil_mass_basis='baseline_plus_new_straight_tubes',
        oil_remaining_net_volume_L=ledger['oil_remaining_net_volume_L'],
        real_gate_status=real['status'], real_gate_failures=[r['id'] for r in failures], nonstandard_dimensions=out_of_standard,
        station_cost_delta_RUB=estimate['station_cost_delta_RUB'], motor_cost_delta_RUB=estimate['motor_delta_RUB'],
        machine_cost_max_RUB=estimate['machine_cost_max_RUB'],
        machine_cost_top_after_priced_changes_RUB=estimate['machine_top_after_priced_changes_RUB'],
        cycle_hardware_qualified=False, cycle_gate_status=nominal['status'],
        valves_ge_NG25=complexity['valves_ge_NG25'],
        acceptance={name: {'value': value, 'limit': limit, 'pass': state}
                    for (name, value, limit), state in zip(rows, passed, strict=True)})
    tests = dict(
        status='PASS', task='T-2.5d', round=2,
        gate_runs={label: {'file': f'gates.t25d.{label}.json', 'input': data['input'], 'overall': data['overall'],
                           'status': {row['id']: row['status'] for row in data['gates']},
                           'exit_code': 2 if any(row['status'] == 'ERROR' for row in data['gates']) else int(data['overall'] == 'FAIL')}
                   for label, data in raw_gates.items()},
        repeat=first_pass | {'gate_aggregate_primary_90_and_160_identical': nominal == cycles['a110.160']},
        mutation={'caught': mutation_result['caught'], 'mutations': mutation_result['mutations']},
        circuit_svg_XML=True, circuit_links=True, main_inputs_equal=True,
        real_expected_failures_have_replacement_and_owner=bool(failures),
        independent='calc/T-2.5d/independent.json',
        pilot_160='calc/T-2.5d/pilot.160.json', round1_archived='calc/T-2.5d/round1',
        reproduction='Python 3.13 -B: cycle.py, pilot_density.py, procurement.py, circuit.py, independent.py, publish.py',
        encoding='UTF-8', forbidden_double_question_marks=0)
    tests['gate_runs']['real'] = {'file': 'gates.t25d.real.json', 'input': 'calc/T-2.5d/purchased.yaml',
                                  'overall': real['status'], 'status': {'G-REAL': real['status']}, 'exit_code': int(real['status'] == 'FAIL')}
    result = first | dict(cycle=cycles, motor=motor, real_counts=real['value'], real_failures=metrics['real_gate_failures'],
                          max_cycle_heat_kW=max_heat_kW,
                          max_heat_with_circulation_kW=max_heat_kW + thermal['circulation']['installed_motor_kW'],
                          architecture=complexity)
    for section in ('heat', 'mass', 'pilot'):
        write_json(WORK / f'{section}.result.json', first[section])
    write(WORK / 'estimate.yaml', estimate)
    write_json(WORK / 'mutation.json', mutation_result)
    write_json(WORK / 'results.json', result)
    write_json(OUTPUT / 'metrics.json', metrics)
    (OUTPUT / 'report.md').write_text(render(metrics, result, tests, rows, sources, failures), encoding='utf-8')
    write_json(OUTPUT / 'self_check.json', tests)
    artifacts = [OUTPUT / name for name in ('report.md', 'metrics.json', 'self_check.json')]
    artifacts += list(OUTPUT.glob('gates.t25d.*.json'))
    artifacts += [p for p in WORK.rglob('*') if p.is_file() and p.suffix in {'.py','.yaml','.json','.svg'}]
    assert all(chr(63)*2 not in file.read_text(encoding='utf-8-sig') for file in artifacts)
    tests['UTF8_artifacts'] = [relative(p) for p in sorted(artifacts)]
    write_json(OUTPUT / 'self_check.json', tests)
    assert read_json(OUTPUT / 'metrics.json')['acceptance'] == metrics['acceptance']


if __name__ == '__main__':
    publish()
