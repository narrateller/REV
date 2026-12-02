"""Russian round-two hold report generated from the numerical artifacts."""


def fmt(number, decimals=2):
    if number is None:
        return "—"
    if abs(number) < 0.5 * 10**-decimals:
        number = 0
    return f"{number:.{decimals}f}".replace(".", ",")


def numbered(row, *fields, decimals=2):
    return " | ".join(fmt(row[field], decimals) for field in fields)


def render(result):
    pressure = result["decompression_pressure"]
    envelope = pressure["envelope"]
    critical = pressure["critical_boundary_sensitivity"]
    zero_head_D1_bar = critical["D1_peak"][0]["D1"]["peak_bar"]
    zero_head_LP_bar = critical["LP_peak"][0]["LP"]["peak_bar"]
    cases = pressure["by_event"]
    legacy = pressure["T-2.9c"]
    mass = result["station_screen"]
    ledger = mass["ledger_by_length_m"]["2.0"]
    cycle = result["adverse"]
    t29c = legacy["11ms_loss_at_peak"]
    zero_ms = legacy["0ms_loss_at_peak"]
    timing = result["diagnostic_timing"]
    labels = {"normal": "Открытие и штатное закрытие", "loss_at_MD_peak": "Питание снято на пике MD",
              "loss_at_OR8_peak": "Питание снято на пике OR8", "loss_at_unload_end": "Питание снято в конце unload",
              "loss_at_MD_peak_11ms": "Отказ на пике MD, закрытие за 11 мс"}
    lines = [
        "# T-2.9f · круг 2 · STOP",
        "",
        f"При OR8 у бака пик D1 достигает **{fmt(zero_head_D1_bar)} бар изб. при номинале 315**. "
        f"На стороне низкого давления пик {fmt(zero_head_LP_bar)} бар изб. при пределе 4,65. "
        f"Расход через MD достигает **{fmt(envelope['Q_MD_peak_L_min'], 0)} л/мин при пределе 1100**. "
        f"Спад давления в цилиндре достигает **{fmt(envelope['dp_dt_bar_ms'])} бар/мс при пределе 4,40** по D-GK-33. "
        "Срабатывает стоп-условие R2. Схема, SVG, блокировки и ведомость к выпуску остановлены.",
        "",
        "## Тракт и переходные процессы",
        "",
        "Диагностический тракт MD.B→A → D1 → OR8 Ø9,50 +0,02/−0 с Cd 0,62 → погружённый диффузор → T0.E. "
        "D1 — заполненная маслом E355 Ø54×8, скорость 9,60 м/с при 653 л/мин. Диффузор ID200 × 50 мм. "
        "Командная рампа 0 мс, типовой отклик MD 11 мс "
        "при X = 150 бар по RE 29406. Границы открытия — линейная площадь кромки и линейный расход до подтверждения. "
        "400 расчётов DVCM/MOC при 30 и 55 °C, уровни полости 0,02 и 0,30 бар абс., упругость трубы учтена. "
        "Свободный выход модели задан подпором 0,02 бар. Локальная струя, газообмен и фактический профиль трассы требуют проверки.",
        "",
        "| Мера / длина D1, м | Пик после OR8, бар изб. | Пик D1, бар изб. | Q MD, л/мин | Спад, бар/мс |",
        "|---|---:|---:|---:|---:|",
        "| Круг 1, DN125 / 2 м / 82 мс | 4,63 открытие / 5,52 схлопывание | — | — | — |",
        "| OR8 у бака / 2 м / диффузор ID100 × 200 мм | 12,40 | 313,42 | 1222 | 8,03 |",
    ]
    for length, row in pressure["by_length"].items():
        lines.append(f"| OR8 у бака / {fmt(float(length), 1)} | {fmt(row['LP']['peak_bar'])} | "
                     f"{fmt(row['D1']['peak_bar'])} | {fmt(row['Q_MD_peak_L_min'], 0)} | {fmt(row['dp_dt_bar_ms'])} |")
    lines += [
        "",
        f"До отражения от OR8 давление на входе D1 определяется волновым сопротивлением трубы. Без учёта трения "
        f"на 2 м возврат волны возможен не ранее {fmt(pressure['incoming_front']['first_return_earliest_ms'])} мс. "
        f"При минимальном ID {fmt(pressure['incoming_front']['smallest_bore_mm'])} мм "
        f"оценка расхода на второй миллисекунде даёт {fmt(pressure['incoming_front']['constraints'][1]['Q_MD_lower_L_min'], 0)} л/мин "
        f"против {fmt(pressure['incoming_front']['max_Q_MD_L_min'], 0)} л/мин из 4,40 бар/мс. "
        "Увеличение диффузора после OR8 этот фронт не ограничивает. Для ID38 и a ≈ 1249 м/с "
        "оценка Жуковского при 653 л/мин даёт скачок 104 бар, который зависит от местного давления до фронта.",
        "",
        "| Сценарий | D1 пик | D1 полость / схлоп. | LP пик | LP min абс. | LP полость / схлоп. |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for event, row in cases.items():
        d1, lp = row["D1"], row["LP"]
        lines.append(f"| {labels[event]} | {fmt(d1['peak_bar'])} | "
                     f"{fmt(d1['cavity_max_mL'])} / {fmt(d1['collapse_peak_bar'])} | "
                     f"{fmt(lp['peak_bar'])} | {fmt(lp['min_abs_bar'])} | "
                     f"{fmt(lp['cavity_max_mL'])} / {fmt(lp['collapse_peak_bar'])} |")
    fine = pressure["nominal_2m_by_dx_m"]
    lines += [
        "",
        "Пики за весь сценарий в бар изб., объёмы полостей в мл. "
        f"Минимум D1 {fmt(envelope['D1']['min_abs_bar'])} бар абс.; в части отказов остаток до "
        f"{fmt(envelope['D1']['cavity_at_end_max_mL'], 3)} мл сохраняется к концу окна 60 мс. "
        "Пик D1 на номинальном Ø38 для сеток 25 / 12,5 / 6,25 мм составляет "
        f"{' / '.join(fmt(fine[str(dx)]['D1']['peak_bar']) for dx in (.025, .0125, .00625))} бар. "
        f"Худший случай — ID39,6, 55 °C, 2 м, бюджет, t = {fmt(envelope['worst_D1_peak_ms'])} мс. "
        f"В критических случаях с нулевым подпором пики D1 и LP составили "
        f"{fmt(zero_head_D1_bar)} и {fmt(zero_head_LP_bar)} бар, остаток полости исчез за 200 мс. "
        "P1 и P3 после OR8 проходят в 1D-модели. D1 не проходит R2.",
        "",
        "## Спуск, цикл и пилот",
        "",
        "| cap_dead, л | До 3 бар / eject_entry, мс | unload, с | Цикл, с | RMS / с пилотом, кВт | X150 min / unload, бар |",
        "|---:|---:|---:|---:|---:|---:|",
    ]
    for name, cap_L in (("cover", 3.816), ("budget", result["cap_dead_budget_L"])):
        lines.append(f"| {fmt(cap_L, 3)} | {fmt(result['t_guard_ms'][name])} / {fmt(result['t_entry_ms'][name])} | "
                     f"{fmt(result['unload_s'][name], 3)} | {fmt(result['cycle_s'][name], 5)} | "
                     f"{fmt(result['rms_kW'][name], 3)} / {fmt(result['rms_kW']['with_pilot'][name], 3)} | "
                     f"{fmt(result['X150_min_bar'][name])} / {fmt(result['X150_unload_min_bar'][name])} |")
    front_cases = [row for row in result["front_sensitivity"]
                   if row["cap_dead_L"] == 5.5 and row["effective_open_ms"] in (20., 25., 45., 50.)]
    lines += [
        "",
        f"G-PFACE, G-DOSE и G-CYCLE прошли на обоих диагностических входах. Время гейта без динамики MD и D1 "
        f"{fmt(timing['cover']['gate_t_entry_initial_ms'])} / {fmt(timing['budget']['gate_t_entry_initial_ms'])} мс. "
        f"Линейный фронт добавляет 5,50 мс, распределённая D1 меняет результат ещё на "
        f"{fmt(timing['cover']['d1_effect_ms']['linear_flow'], 3)} / "
        f"{fmt(timing['budget']['d1_effect_ms']['linear_flow'], 3)} мс. В D1 2,27 л масла. "
        "добавлены податливость масла и стенки. unload = max(0,200 с, время до цели + 70 мс) с округлением вверх. "
        f"При 5,90 л цикл {fmt(result['cycle_scan']['5.9']['cycle_s'], 6)} с. "
        "Бюджет 5,89 л даёт 2,07 л сверх крышки и на 0,27 л меньше 6,163 л T-2.9e. "
        "Если требовать отдельные 11 мс на закрытие MD перед XZV, уже 5,50 л дают 5,984 с. "
        "В зачётном диагностическом цикле команды MD и XZV следуют порядку T-2.9c.",
        "",
        "| Фронт MD, мс при 5,50 л | D1 / LP при открытии, бар изб. | Спад, бар/мс | Цикл, с |",
        "|---:|---:|---:|---:|",
    ]
    for row in front_cases:
        lines.append(f"| {fmt(row['effective_open_ms'], 0)} | {fmt(row['D1_peak_bar'])} / {fmt(row['LP_peak_bar'])} | "
                     f"{fmt(row['dp_dt_bar_ms'])} | {fmt(row['cycle_s'], 3)} |")
    rows = result["pilot"]["cover"]
    balance = rows["inherited"]["grids"][-1]
    phases = balance["by_phase"]
    reference = result["pilot_baseline_T29c"]["inherited"][-1]
    lines += [
        "",
        "Проверка фронтов показывает, что линейное замедление на 2 м упирается в цикл раньше, чем "
        "выполняется предел 4,40 бар/мс при 5,50 л. В diff params входят Ø9,50, последовательность MD → D1 → OR8 → "
        "диффузор, потери D1/диффузора и Q_max MD 1100, cap_dead, TF 58,26/83,26 л и unload. "
        "Схема params допускает исходную метку T-2.9c, независимый режим XV/XVA рассчитывается внешним replay.",
        "",
        f"На крышке связанные разгрузчики теряют {fmt(-balance['late_inventory_trend_L_cycle'] * 1000, 1)} мл/цикл. "
        f"Прессование даёт {fmt(phases['press']['net_L'] * 1000, 1)} мл, спуск возвращает "
        f"{fmt(phases['unload']['net_L'] * 1000, 1)} мл. Удлинение прессования сдвигает окна подзаряда. "
        f"К базе T-2.9c теряется {fmt((reference['by_phase']['hold']['net_L'] - phases['hold']['net_L']) * 1000, 1)} мл "
        f"на выдержке, {fmt((reference['by_phase']['eject']['net_L'] - phases['eject']['net_L']) * 1000, 1)} на выталкивании "
        f"и {fmt((reference['by_phase']['feed']['net_L'] - phases['feed']['net_L']) * 1000, 1)} на подаче. "
        "При независимом управлении допущенная секция заряжает AX во время переключения второй. "
        "Replay с XZV, утечками и резервом сдвига выполнен на 0,625/0,3125 мс за 600 циклов. "
        "При исчерпании AX модель фиксирует дефицит объёма.",
        "",
        "## Масса, ZSF и D-GK-29",
        "",
        f"У TF 58,26/83,26 л сухая масса {fmt(mass['TF']['dry_kg'])} кг (+1,50), "
        f"масло {fmt(mass['TF']['oil_kg'])} кг (+2,84). "
        "При 2 м D1 труба +18,15 кг, масло +1,97, фланцевые заготовки +1,50, блок OR8 +1,15, "
        "диффузор с заправкой +3,40. XV/XVA используют существующие клапаны. "
        f"При кредите за прежнюю TRF труба −11,51 кг и масло −9,70 кг, прирост {fmt(ledger['delta_with_TRF_credit_kg'])} кг "
        f"до {fmt(ledger['station_with_TRF_credit_kg'])} кг. Без подтверждённых кредитов прирост "
        f"{fmt(ledger['delta_without_verified_TRF_credit_kg'])} кг. В T-2.9c старая TRF не выделена из резерва "
        "T16-09 и заправки T16-03. Для отдельной TRF RV0 DN50, 265 л/мин дают 1,94 м/с и 0,021 бар трения на 2 м.",
        "",
        f"Для D1 расчёт Ламе при стенке 7,2 мм даёт {fmt(mass['strength'][0]['Mises_static_MPa'])} МПа "
        f"и запас {fmt(mass['strength'][0]['static_factor'])} к допускаемому. При 268 бар и 2·10⁷ циклов "
        f"номинальный запас кольцевого шва FAT100 равен {fmt(mass['strength'][0]['weld_fatigue_factor'])}. "
        f"Для FAT80 {fmt(mass['strength'][0]['lower_class_FAT80_factor'])}. Класс детали, основной металл, соединения "
        "и опоры требуют подтверждения. Стенка 6 мм ловится расчётом с запасом ниже единицы. В баке 900×700×400 мм "
        "при 130 л геометрическая нижняя оценка уровня 206 мм над дном. При верхе диффузора на 155 мм "
        "заглубление 51 мм. Положение перегородки и других вводов в этой зоне нужно подтвердить на компоновке.",
        "",
        "ZSF.A 1,42 бар изб. при пределе 16. OXC Ø1,35 ±0,02, минимум закрытия 80,6 мс при требовании 73,8 мс. "
        "Действующая схема T-2.9c дала 0 дефектов и 227/227 выявленных мутаций, тесты блокировок 229.",
        "",
        f"**D-GK-29.** Для T-2.9c с Ø8,5 и ID100 × 2 м при потере питания на пике расхода схлопывание "
        f"{fmt(t29c['collapse_peak_bar'])} бар изб. при типовом фронте 11 мс и "
        f"{fmt(zero_ms['collapse_peak_bar'])} бар при мгновенном открытии. "
        "Обе оценки выше номинала TRF/T0.E 5 бар. Тракт декомпрессии T-2.9c для КД требует замены после "
        "квалификации T-2.9f. Решения по ZSF и порядку блокировок применимы по D-GK-29.",
        "",
        "## Неблагоприятное сочетание и подтверждения",
        "",
        "| К текущему t29c, с | Сжатие перед регенерацией | Регенерация | Прессование | Итого | Цикл |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for label, key in (("T-2.9e бюджет", "T-2.9e_budget"), ("Крышка", "cover"), ("Бюджет", "budget")):
        row = cycle["decomposition_s"][key]
        lines.append(f"| {label} | {numbered(row, 'close_prefill_and_compress', 'regen', 'press', 'cycle_s', decimals=5)} | "
                     f"{fmt(cycle['phases_s'][key]['cycle_s'], 5)} |")
    lines += [
        "",
        "Сочетание T-2.6 при 55 °C, 1465 об/мин, 0,95, переключение 85 мс и unload 250 мс. "
        "База t29c 6,21063 с, референс T-2.6 6,193 с. Вклад prefill, hold, unload, gate_open, eject, return и feed "
        "в разность равен нулю. Прирост даёт сжатие дополнительного объёма. Фронт и номинальный unload скрыты допуском 250 мс.",
        "",
        "**Для решения ГК.** Нужна гарантия Bosch Rexroth по Q(ход, Δp) и фронтам 2WRCE B→A, включая "
        "потерю питания и X 120–150 бар, по объёму пилота и режиму DB30.T при противодавлении. "
        "По ZSF действуют запросы D-OP-27 и D-GK-29. "
        "Подтвердить переключение секций Parker под нагрузкой, допуски и класс деталей D1, место диффузора и "
        "кредит TRF в исходной ведомости. Вариант возобновления — согласовать профиль открытия MD с ограничением "
        "начального заряда D1 и повторить R2/R3 по полученной характеристике.",
        "",
        "[Источники и модель](calc/T-2.9f/sources.yaml) · "
        "[Сетка и сценарии](calc/T-2.9f/diagnostics/round2_transient_audit.json) · "
        "[Гейты, пилот и цикл](calc/T-2.9f/diagnostics/round2_cycle_pilot.json) · "
        "[Диагностическая ведомость](calc/T-2.9f/diagnostics/round2_station_trial.yaml)",
        "",
    ]
    return "\n".join(lines)
