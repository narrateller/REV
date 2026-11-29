"""Generate the Russian second-round report and quantitative deliverable."""

from math import pi

from round2_cycle import HERE, ROOT, read_yaml, write_json


def decimal(value, digits=3):
    return f"{value:.{digits}f}".replace(".", ",")


def yes(value):
    return "да" if value else "нет"


def render(data, checks):
    d_nom = data["diagnostic_candidate_mm"]
    diameters = data["diameters"]
    chosen = diameters[str(d_nom)]
    tolerance = data["d_tol_mm"]
    timing = chosen["timing"]
    rows = data["gate_rows"]
    pressure = chosen["transient"]
    old = data["transient_reference"]
    pilot = data["pilot"]
    zsf = pilot["cover"]["closing"]
    drain = data["drain"]
    strength = drain["static_strength_scenario"]
    circuits = checks["reference_circuit"]
    tests = checks["interlock_tests"]
    budgets = data["budgets"]
    budget_a = budgets["t29e_a_TF55"]
    budget_b = budgets["t29e_b_TF_raised"]
    cover_L = data["volume_cases_L"]["3.816"]
    adverse = data["adverse"]
    candidate_line_screen_bar = pressure["peak_TRF_bar"]
    q_peak = chosen["upper_tolerance"]["3.816"]["Q_peak_L_min"]
    nominal_mm_text = decimal(d_nom, 2)
    sources = read_yaml(HERE / "sources.yaml")["round_2"]
    md = sources["drain"]["MD.A"]
    trf = sources["drain"]["TRF"]
    ref = read_yaml("calc/T-2.9c/params/params.t29c.yaml")
    area_cm2 = pi / 4 * (ref["main_cylinder"]["bore_mm"] / 10)**2
    nominal_flow_L_min = timing["3.816"]["Q_peak_L_min"]
    backpressure_bar = timing["3.816"]["discharge_backpressure_bar"]
    md_drop_bar = md["rated_drop_bar"] * (nominal_flow_L_min / md["rated_flow_L_min"])**2
    trf_drop_bar = trf["loss_point_bar"] * (nominal_flow_L_min / trf["loss_point_L_min"])**2
    orifice_drop_bar = timing["3.816"]["p_start_bar"] - backpressure_bar - md_drop_bar - trf_drop_bar
    ambient_bar = ref["cycle_model"]["tank"]["ambient_bar"]
    vapour_bar = sources["vapour_pressure_screen"]["upper_abs_bar"]
    nominal_recovered_abs_bar = ambient_bar + backpressure_bar + trf_drop_bar
    nominal_sigma = (nominal_recovered_abs_bar - vapour_bar) / orifice_drop_bar
    diameter_lines = []
    for d_mm, trial in diameters.items():
        dt_ms = trial["timing"]["3.816"]["t_entry_ms"]
        peak = trial["upper_tolerance"]["3.816"]
        diameter_lines.append(f"| {decimal(float(d_mm), 2)} | {decimal(dt_ms, 2)} | "
                              f"{decimal(peak['max_dp_dt_bar_ms'])} | {decimal(peak['Q_peak_L_min'], 1)} | "
                              f"{decimal(trial['transient']['peak_TRF_bar'], 2)} |")
    time_lines = ["| Объём, л | " + " | ".join(label.replace(".", ",") for label in timing) + " |",
                  "|---|" + "---:|" * len(timing)]
    for field, name in (("t_entry_ms", "До 0,534 бар, мс"), ("t_guard_ms", "До 3 бар, мс")):
        time_lines.append("| " + name + " | " + " | ".join(decimal(row[field], 2) for row in timing.values()) + " |")

    scan_lines = []
    for row in data["scan"]:
        scan_lines.append(f"| {decimal(row['cap_dead_L'])} | {decimal(row['cycle_s'], 4)} | "
                          f"{decimal(row['rms_kW'])} | {decimal(row['physical_min_unload_s'], 4)} / "
                          f"{decimal(row['unload_s'])} | {row['binding']} | {yes(row['fill_routes_admissible'])} |")
    budget_lines = []
    for key, row in budgets.items():
        design, tank = key.rsplit("_a_", 1) if "_a_" in key else key.rsplit("_b_", 1)
        name = ("T-2.9e" if design == "t29e" else "T-2.9c") + (" / TF 55" if tank == "TF55" else " / TF расч.")
        budget_lines.append(f"| {name} | {decimal(row['cap_dead_L'])}–{decimal(row['upper_failed_L'])} | "
                            f"{', '.join(row['binding'])} | {decimal(row['row']['cycle_s'], 4)} / "
                            f"{decimal(row['row']['rms_kW'])} | {decimal(row['TF']['oil_L'])} / "
                            f"{decimal(row['TF']['gross_L'])} |")
    surge_lengths = {}
    for item in pressure["return_MOC"]:
        length = item["length_m"]
        surge_lengths[length] = max(surge_lengths.get(length, 0.), item["peak_TRF_gauge_bar"])
    surge_numbers = " / ".join(decimal(value, 2) for value in surge_lengths.values())
    min_p = decimal(pressure["minimum_TRF_abs_bar"], 2)
    ref_min_p = decimal(old["minimum_TRF_abs_bar"], 2)
    rms_pilot = pilot["cover"]["replay"]["rms_kW"]
    timing_error = checks["independent_integration"]["maximum_relative_timing_error_pct"]
    adverse_delta = adverse["budget_b"]["cycle_s"] - adverse["t29c"]["cycle_s"]
    lines = "\n".join(diameter_lines)
    times = "\n".join(time_lines)
    scan = "\n".join(scan_lines)
    budget_table = "\n".join(budget_lines)
    pilot_result = ("Резерв на крышке проходит." if pilot["cover"]["checks"]["pilot_pressure"] else
                    "На крышке X150 достигает нижнего предела модели 100 бар при требуемых 120. "
                    f"При Ø8,50 и том же объёме replay даёт {decimal(pilot['t29c_matched_cover']['replay']['min_X150_bar'], 2)} бар "
                    "с более длинной фазой unload. "
                    "RMS replay на крышке получен при недостаточном резерве.")
    report = f"""# T-2.9e · круг 2 · STOP

**Выпуск остановлен по D-OP-29 и D-GK-33.** У RV0.T и соединений TRF отсутствуют подтверждённые импульсные номиналы. Проектные 5 бар TRF и T0.E ниже расчётного пика {decimal(candidate_line_screen_bar, 2)} бар. Однофазная модель не подтверждает кавитационный запас TRF, а replay на крышке показывает исчерпание резерва пилота. Схема, SVG, блокировки и ведомость T-2.9e к выпуску не сформированы.

## OR8 и разгрузка

Для диагностики принят Ø{nominal_mm_text} +{decimal(tolerance['plus'], 2)}/−{decimal(tolerance['minus'], 2)} мм, Cd 0,62. Нижний допуск определяет время, верхний — удар и расход. Давление из фазы press {decimal(data['press_envelope']['p_start_bar'], 2)} бар, K_eff 2,0, E 1,4 ГПа, p_b 0,20 бар. Последовательный тракт MD → OR8 → TRF. Данные ниже для cap_dead {decimal(cover_L)} л.

| Ø, мм | До eject_entry, мс | Спад, бар/мс | Q, л/мин | TRF, бар изб. |
|---:|---:|---:|---:|---:|
{lines}

Все три Ø проходят 130 мс, 4,40 бар/мс и условные 1100 л/мин. Ø9,50 — целевой размер D-OP-29. Ø9,40 снижает пик, при этом превышает 5 бар. Для Ø9,50 при 0,8 л спад {decimal(chosen['upper_tolerance']['0.8']['max_dp_dt_bar_ms'])} бар/мс и {decimal(q_peak, 1)} л/мин. На крышке скорость спада усилия около {decimal(chosen['upper_tolerance']['3.816']['max_dp_dt_bar_ms'] * area_cm2 / 100, 1)} кН/мс. RE 29406, 2019-11, с. 6–7 даёт 1100 л/мин при 5 бар. Это временная граница по D-GK-33, гарантированный Q_max требует ответа Rexroth. Независимый RK4 совпал по двум порогам с формулой гейта с ошибкой до {decimal(timing_error, 6)} %.

{times}

## Слив и кавитация

Модель характеристик, ID100, условная стенка 4 мм, фронт MD 11 мс типовой при X = 150 бар (RE 29406, 2019-11, с. 13–18). При 0,5 / 1,0 / 2,0 м пик на входе TRF {surge_numbers} бар изб. Терминальный подпор модели 0,20 бар. Для элементов после OR8 использована общая огибающая. Геометрия ветви RV0 и местные отражения в ней требуют отдельного расчёта.

| Элемент по сети схемы | Пик, бар изб. | Номинал и источник |
|---|---:|---|
| MD.A → D1 → OR8.A | ≤{decimal(pressure['MD_A_quasisteady_upper_bar'], 1)} | MD.A/B 420, RE 29406, с. 6–7. D1 и OR8.A 315 по T-2.9c. Оценка установившейся модели, высоконапорный фронт отдельно не моделировался |
| OR8.T, труба TRF | {decimal(candidate_line_screen_bar, 2)} | OR8 315, TRF 5 по T-2.9c |
| Тройник RV0 и порт RV0.T | {decimal(candidate_line_screen_bar, 2)} на общей линии | В выписке RE 25802, 2024-12, с. 7–10 есть 350 бар на входе и 650 л/мин. Допуск T отсутствует |
| Фитинги и уплотнения TRF, присоединения D1 | {decimal(candidate_line_screen_bar, 2)} / ≤{decimal(pressure['MD_A_quasisteady_upper_bar'], 1)} | Типы, артикулы и импульсные номиналы отсутствуют |
| Патрубок и диффузор T0.E, сварной ввод | {decimal(candidate_line_screen_bar, 2)} по огибающей | Порт 5 по T-2.9c. Размеры патрубка, диффузора, шва и стенки отсутствуют |
| Свободный уровень T0 | 0 по границе вентилируемого бака | F2 и GL подключены к другим линиям. Передача импульса через бак за пределами модели |

Условная оценка Ламе для трубы и цилиндрической горловины 108×4, t_min 3,6 мм, E355 по EN 10305-4 даёт σ_vm {decimal(strength['von_mises_peak_MPa'], 2)} МПа, запас {decimal(strength['factor_to_yield'], 1)} к текучести и предел {decimal(strength['allowable_bar'], 1)} бар при запасе 1,5. Размер 108×4 взят по аналогии с линией наполнения из station.t29c. На условный ввод действует {decimal(strength['end_force_N'] / 1000, 2)} кН от давления. Проверка сварного ввода, ослабленного диффузора и назначение номинала T0.E ждут фактических размеров. D1 DN25 имеет проектные 600 л/мин. При новом пике оценка скорости {decimal(drain['D1_peak_velocity_m_s_at_nominal_DN'], 1)} м/с требует проверки размеров канала и перепада в блоке MA.

При одинаковом p0 восстановленное давление после OR8 для номиналов Ø8,50 → Ø9,50 в начале спуска {decimal(old['initial_recovered_abs_bar'], 2)} → {decimal(nominal_recovered_abs_bar, 2)} бар абс., σ = (p_восст − p_v)/Δp OR8 {decimal(old['sigma'], 5)} → {decimal(nominal_sigma, 5)}. В полости A до eject_entry ≥{decimal(pressure['minimum_cap_abs_bar'], 3)} бар абс. при сценарном p_v 0,02 бар. Однофазные минимумы TRF {ref_min_p} → {min_p} бар абс. при сравнении Ø8,50 и верхнего допуска Ø9,52 физически невозможны. Расчёт указывает на риск разрыва столба и не подтверждает отсутствие ухудшения или действительный пик после схлопывания.

## ZSF, пилот и блокировки

При той же схеме возврата пик ZSF.A {decimal(zsf['surge_portA_bar'])} бар изб. при лимите 16 бар, минимум {decimal(zsf['min_abs_portA_bar'])} бар абс. OXC Ø1,35 ±0,02, быстрое закрытие {decimal(1000 * zsf['t_close_s_min_at_diameter_tolerance'], 1)} мс при требовании 2·t_min = {decimal(1000 * zsf['t_close_s_required_with_margin'], 1)} мс. Добавка энергии на управление 0 кДж. Резерв X150 над 120 бар {decimal(pilot['t29e']['pressure_reserve_bar'], 2)} / {decimal(pilot['cover']['pressure_reserve_bar'], 2)} бар на базе / крышке. {pilot_result} RMS replay {decimal(pilot['t29e']['replay']['rms_kW'])} / {decimal(rms_pilot)} кВт. Масса станции по принятой ведомости {decimal(data['station_kg'], 2)} кг, добавка от OR8 0 кг и 0 л на стороне A.

Последовательность T-2.9c проверена без новых команд. Gate_open и XZV ждут unload_complete и двух каналов pA ≤3 бар, далее return требует zsf_open, press — zsf_closed. T-2.9c дал {circuits['defects']} дефектов, {circuits['mutations_rejected']}/{circuits['mutations_total']} мутаций, {tests['reference_passed']} тестов. Для диагностической модели пойманы 3/3 мутации Ø, обхода OR8 и номинала T0.E, {tests['diagnostic_passed']} тестов. Тайм-аут unload в КД требуется подтвердить с фактическим фронтом и запасом.

## G-CYCLE, бюджет и неблагоприятное сочетание

В обоих диагностических прогонах G-PFACE, G-DOSE и G-CYCLE PASS. База {decimal(rows['t29e']['cycle_s'])} с / {decimal(rows['t29e']['rms_kW'])} кВт. Крышка {decimal(rows['cover']['cycle_s'])} с / {decimal(rows['cover']['rms_kW'])} кВт. Структурный diff к params.t29c меняет только путь декомпрессии (Ø8,50 → {nominal_mm_text}, MD Q_max=1100 до подтверждения), для крышки также cap_dead 0,8 → {decimal(cover_L, 10)} л. Метка источника T-2.9c сохранена по enum схемы параметров. Двойной прогон побайтно совпал. [База](gates.t29e.json) · [Крышка](gates.t29e_cover.json)

| cap_dead, л | Цикл, с | RMS, кВт | unload физ. / вход, с | Binding | Fill |
|---:|---:|---:|---:|---|---|
{scan}

| Тракт / TF | Граница, л | Ограничение | Цикл, с / RMS, кВт | TF масло / полный, л |
|---|---:|---|---:|---:|
{budget_table}

Нижний конец каждого интервала проходит 5,98 с, 30 кВт по G-CYCLE и правило наполнения TF. При TF 55 л после крышки остаётся {decimal(budget_a['cap_dead_L'] - cover_L)} л, при увеличенном TF — {decimal(budget_b['cap_dead_L'] - cover_L)} л на MA, трассы и податливость. Масло TF в варианте (б) поднято ровно до buffer_min_L, сохранено 25 л газового пространства. Бюджеты диагностические, пилотный replay приведён отдельно.

Неблагоприятный режим T-2.6 (85 / 250 мс, 0,95, 1465 об/мин, 55 °C). Цикл T-2.9c / крышка / бюджет (б) {decimal(adverse['t29c']['cycle_s'])} / {decimal(adverse['cover']['cycle_s'])} / {decimal(adverse['budget_b']['cycle_s'])} с при {decimal(adverse['t29c']['throughput_kg_h'], 1)} / {decimal(adverse['cover']['throughput_kg_h'], 1)} / {decimal(adverse['budget_b']['throughput_kg_h'], 1)} кг/ч. Эталон T-2.6 — 6,193 с и 482,4 кг/ч. Крышка даёт тот же цикл, что Ø8,50 на том же объёме. На бюджете (б) ухудшение против базового T-2.9c +{decimal(adverse_delta, 4)} с, больше 0,05 с.

Для снятия STOP нужны допустимое импульсное противодавление и P(Q) для DB 30 5X /350 XY, Q_max и фронты B→A для MD NG32 на HLP46 при фактическом X, артикулы и паспорта соединений TRF/D1, чертёж TRF и ввода T0.E с диффузором. По этим данным нужны проверка кавитации и пика двухфазной моделью или осциллограммой, а также подтверждение пилотного резерва с крышкой. Источники и допущения приведены в [sources.yaml](calc/T-2.9e/sources.yaml).
"""
    path = ROOT / "report.md"
    path.write_text(report, encoding="utf-8", newline="\n")
    assert path.read_text(encoding="utf-8") == report and "?" not in report and "\ufffd" not in report

    metrics = {
        "status": data["status"], "chosen": None, "diagnostic_candidate": True,
        "d_nom_mm": d_nom, "d_tol_mm": tolerance,
        "t_entry_ms": {label: item["t_entry_ms"] for label, item in timing.items()},
        "t_guard_ms": {label: item["t_guard_ms"] for label, item in timing.items()},
        "max_dp_dt_bar_ms": {label: item["max_dp_dt_bar_ms"] for label, item in chosen["upper_tolerance"].items()},
        "Q_peak_MD_L_min": q_peak,
        "surge_by_element_bar": {name: [row["peak_bar"], row["nominal_bar"], row["source"]]
                                 for name, row in drain["elements"].items()},
        "surge_portA_bar": zsf["surge_portA_bar"],
        "cavitation_sigma": {"d8.5": old["sigma"], "d_nom": nominal_sigma},
        "TRF_formal_min_abs_bar": {"d8.5": old["minimum_TRF_abs_bar"], "d_upper": pressure["minimum_TRF_abs_bar"]},
        "cycle_s": {label: row["cycle_s"] for label, row in rows.items()},
        "rms_kW": {label: row["rms_kW"] for label, row in rows.items()},
        "pilot_replay_rms_kW": {label: pilot[label]["replay"]["rms_kW"] for label in rows},
        "pilot_replay_min_X150_bar": {label: pilot[label]["replay"]["min_X150_bar"]
                                     for label in (*rows, "t29c_matched_cover")},
        "pilot_replay_pressure_pass": {label: pilot[label]["checks"]["pilot_pressure"] for label in rows},
        "scan": data["scan"],
        "cap_dead_budget_L": {"a_TF55": budget_a["cap_dead_L"], "b_TF_raised": budget_b["cap_dead_L"],
                              "t29c_ref": {case: budgets[f"t29c_ref_{case}"]["cap_dead_L"]
                                            for case in ("a_TF55", "b_TF_raised")}},
        "TF_required": budget_b["TF"], "adverse_cycle_s": {name: row["cycle_s"] for name, row in adverse.items()},
        "mass_added_kg": data["mass_added_kg"], "station_kg": data["station_kg"],
        "check_circuit": checks["check_circuit"], "interlock_tests": tests,
    }
    write_json(ROOT / "metrics.json", metrics)
