"""Render the STOP record as UTF-8 Markdown."""

from math import pi


def report(path, d, fmt, hazard_table):
    cover = "cover_DN125_2m_82ms"
    budget = "4.01_DN125_2m_82ms"
    short = "5p50_DN125_0p5m_22ms"
    opening = d["opening_comparison"]
    edge, linear = opening["edge_area"], opening["linear_flow"]
    mass = d["mass_scenario"]
    tf = d["TF"]
    cycle = d["scan"]
    short_opening = d["conditional_short_trf"]["5p50_L"]["peak_bar"]
    deficit_cover = d["pilot_phase_balance"]["t29e_cover_TF58"]
    pcover = d["pilot_phase_balance"][cover]
    pbudget = d["pilot_phase_balance"][budget]
    short_pilot = d["pilot_variants"][short]
    ref = d["zsf"]["t29c"]["closure"]
    zsf = d["zsf"][cover]["closure"]
    inertia = opening["edge_area_inertia_at_effective_front_bar"]
    err_edge = abs(inertia / edge["dynamic_peak_bar"] - 1) * 100
    err_linear = abs(linear["ramp_inertia_bar"] / linear["dynamic_peak_bar"] - 1) * 100
    radius_mm = 133 / 2
    min_wall_mm = 3.6
    stress_MPa = edge["peak_bar"] / 10 * 3**.5 * radius_mm**2 / (radius_mm**2 - (radius_mm - min_wall_mm)**2)
    end_force_kN = edge["peak_bar"] * 100 * pi * (.125 / 2)**2
    lines = [
        "# T-2.9f · STOP",
        "",
        f"**На расчётных 2 м T-2.9f не проходит условия выпуска.** DN125 и рампа 82 мс дают "
        f"пик {fmt(edge['peak_bar'], 2)} бар изб. на крышке и цикл {fmt(cycle[cover]['cycle_s'])} с. "
        f"Бюджет с рампой {fmt(d['cap_dead_budget_L'], 2)} л, на {fmt(6.163-d['cap_dead_budget_L'], 2)} л "
        "ниже T-2.9e. При потере питания образуется полость. Замена TRF той же длины с TF добавляет "
        f"{fmt(d['mass_added_kg'], 2)} кг. Стоп по бюджету 5,50 л, P3 и оценке массы.",
        "",
        "## TRF, разгрузка и бюджет",
        "",
        "MOC с податливостью камеры, MD → OR8 → TRF → T0.E. Потери TRF 5 бар при 1100 л/мин "
        "по T-2.9c, местное сопротивление на входе. RE 29406 даёт 1100 л/мин при 5 бар "
        "и типовой отклик 11 мс при X = 150 бар. Рампы и Q при малом Δp до подтверждения. "
        "Пики ниже при Ø9,52 мм, 30/55 °C, двух зависимостях открытия.",
        "",
        "| DN, рампа | 0,5 м | 1,0 м | 1,5 м | 2,0 м |",
        "|---|---:|---:|---:|---:|",
    ]
    for label, peaks in d["TRF"]["peak_bar_by_L"].items():
        bore, ramp = label.split("_")
        lines.append(f"| {bore}, {ramp[:-2]} мс | " + " | ".join(fmt(x, 2) for x in peaks.values()) + " |")
    lines += [
        "",
        "Для DN125, 2 м и линейного расхода оценка 2ρLv/tᵣ даёт "
        f"{fmt(linear['ramp_inertia_bar'], 2)} бар против динамической части MOC {fmt(linear['dynamic_peak_bar'], 2)} "
        f"бар ({fmt(err_linear, 0)} %). При линейной площади активный фронт расхода "
        f"{fmt(edge['observed_flow_front_ms'], 2)} мс по Qₘₐₓ/(dQ/dt)ₘₐₓ. "
        f"Он даёт {fmt(inertia, 2)} против {fmt(edge['dynamic_peak_bar'], 2)} бар ({fmt(err_edge, 0)} %). "
        f"Подстановка 82 мс в худшей зависимости даёт {fmt(edge['ramp_inertia_bar'], 2)} бар и расходится "
        "с MOC больше чем на 30 %. Для подтверждения P1 нужен фактический фронт Q. "
        f"В расчёте на крышке Qₘₐₓ {fmt(edge['Q_peak_L_min'], 0)} л/мин, "
        f"спад {fmt(edge['max_dp_dt_bar_ms'], 2)} бар/мс при пороге 4,40.",
        "",
        "| DN × длина, рампа | cap_dead, л | До 3 / 0,534 бар, мс | unload, с | Цикл, с | RMS гейта, кВт |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for label in (cover, budget, "4.02_DN125_2m_82ms", "5p50_DN125_2m_82ms",
                  "cover_DN125_2m_85ms", "cover_DN125_2m_90ms", "cover_DN100_2m_125ms", short):
        row = cycle[label]
        lines.append(f"| {row['bore_mm']} × {fmt(row['length_m'], 1)} м, {fmt(row['opening_ms'], 0)} мс | "
                     f"{fmt(row['cap_dead_L'])} | {fmt(row['t_guard_ms'], 1)} / {fmt(row['t_entry_ms'], 1)} | "
                     f"{fmt(row['unload_s'])} | {fmt(row['cycle_s'], 5)} | {fmt(row['rms_kW'])} |")
    lines += [
        "",
        "Расчёт времени при Ø9,50 мм. Вход unload округлён вверх с шагом 1 мс по 70 мс переключения "
        f"и более поздней цели спуска. При раздельном резерве 11 мс на закрытие MD цикл крышки "
        f"{fmt(cycle['cover_DN125_2m_82ms_with_close_reserve']['cycle_s'])} с. Масса и трассировка 2 м "
        "расчётные. Укорочение до 0,5 м при DN125 и рампе 22 мс условно даёт "
        f"{fmt(short_opening, 2)} бар при 5,50 л и цикл {fmt(cycle[short]['cycle_s'], 5)} с. "
        "Для него нужна компоновка и повторная проверка P2 и P3.",
        "",
        "Diff к T-2.9c — Ø8,50 → 9,50, Q_max MD 1100 до подтверждения, cap_dead, "
        "TF 55/80 → 58,26/83,26 л, unload. Cd 0,62, K_eff 2,0. "
        "G-PFACE, G-DOSE и G-CYCLE на крышке и 4,01 л PASS. При 4,02 л превышен порог карточки 5,98 с.",
        "",
        "## X150 и ведомость",
        "",
        f"Крышка с unload 0,20 теряет {fmt(-1000*deficit_cover['late_inventory_trend_L_cycle'], 1)} мл/цикл. "
        "Больший объём удлиняет силовые участки и сдвигает их относительно окон заряда 100 мс. "
        "Replay 200 циклов, шаг 0,625 / 0,3125 мс, с утечками XZV и резервом сдвига ZSF. "
        "Падение ниже 120 бар фиксируется до исчерпания AX. После исчерпания давление не определено.",
        "",
        "| Крышка, мелкая сетка | Press | Hold | Unload | Gate_open | Цикл |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for label, row in (("unload 0,20 с", deficit_cover), ("DN125, 82 мс", pcover)):
        phases = row["by_phase"]
        numbers = [1000 * phases.get(k, {}).get("net_L", 0.) for k in ("press", "hold", "unload", "gate_open")]
        numbers.append(1000 * row["late_inventory_trend_L_cycle"])
        lines.append(f"| Заряд минус расход, мл, {label} | " + " | ".join(fmt(x, 1) for x in numbers) + " |")
    pilot_label = "retain_eligible_stage"
    retained_cover = d["pilot_variants"][cover][pilot_label]
    retained_short = short_pilot[pilot_label]
    precharge_cover = d["pilot_variants"][cover]["precharge_107bar"]
    lines += [
        "",
        f"X150 на 2 м за 200 циклов — {fmt(pcover['min_bar'], 2)} / {fmt(pbudget['min_bar'], 2)} бар "
        "на крышке / 4,01 л. "
        f"Предзарядка 107 бар даёт {fmt(precharge_cover['minimum_X150_bar_200_cycles'], 2)} бар на крышке "
        f"при дефиците {fmt(-1000*precharge_cover['minimum_net_charge_L_cycle'], 1)} мл/цикл. "
        "HYDAC 3047174 добавляет 32 кг. Пары насосов 4+4 и 8+8 см³/об снижают заряд по лимиту момента. "
        "Сохранение разрешённой секции через независимые XV/XVA даёт "
        f"{fmt(retained_cover['minimum_X150_bar_200_cycles'], 2)} бар на крышке 2 м и "
        f"{fmt(retained_short['minimum_X150_bar_200_cycles'], 2)} бар при 0,5 м и 5,50 л, "
        f"RMS до {fmt(max(retained_cover['worst_rms_kW'], retained_short['worst_rms_kW']), 3)} кВт. "
        "Требуется подтвердить переключение секций под нагрузкой.",
        "",
        f"TF 58,26/83,26 л. Строка T25-TF_dry пропорционально 83,26/80 → {fmt(tf['dry_kg'], 2)} кг "
        f"(+{fmt(mass['TF_dry_added_kg'], 2)}), T25-TF_oil по 870 кг/м³ → {fmt(tf['oil_kg'], 2)} кг "
        f"(+{fmt(mass['TF_oil_added_kg'], 2)}). EN 10220, аналог 108×4 → 133×4 на 2 м, "
        f"даёт +{fmt(d['mass_added_kg_by_row']['TRF_DN125_same_2m_dry'], 2)} кг трубы и "
        f"+{fmt(d['mass_added_kg_by_row']['TRF_DN125_same_2m_oil'], 2)} кг заправки. Всего "
        f"{fmt(d['station_kg'], 2)} кг от базы 1651,00 кг до защиты и пилота. Фактическая длина, узлы "
        f"присоединения и резерв исходной TRF в ведомости требуют сверки. Оценка Ламе для E355, стенка 3,6 мм, "
        f"даёт {fmt(stress_MPa, 1)} МПа, осевая нагрузка на ввод {fmt(end_force_kN, 1)} кН при пике открытия. "
        "Геометрия диффузора и шва требуется для номинала T0.E.",
        "",
        "## Двухфазный расчёт и действующая схема",
        "",
        "DVCM, 16/32 ячейки, вязкость HLP46 при 30/55 °C по ASTM D341. "
        "Порог пара 0,02 и чувствительность по воздуху 0,30 бар абс. до подтверждения. "
        "Ниже 55 °C, 32 ячейки, в скобках пик на 16. TRF и T0.E номинально 5 бар.",
        "",
        "| Сценарий | Мин., бар абс. | Объём, мл | Схлопывание, бар изб. |",
        "|---|---:|---:|---:|",
    ]
    labels = (
        "T-2.9f 2 м, открытие и штатное закрытие 11 мс",
        "T-2.9f 2 м, потеря питания в конце",
        "T-2.9f 2 м, потеря питания на Qₘₐₓ",
        "То же, подпор от 0,30 м масла",
        "То же, идеальная подпитка у входа",
        "T-2.9f 0,5 м, потеря питания на Qₘₐₓ",
        "T-2.9c Ø8,5, мгновенное открытие",
        "T-2.9c, линейные 11 мс, штатно",
        "T-2.9c, линейные 11 мс, отказ на Qₘₐₓ",
    )
    for label, (hot, cold, peaks) in zip(labels, hazard_table(d["TRF_two_phase"]), strict=True):
        peak = f"{fmt(peaks[1], 2)} ({fmt(peaks[0], 2)})"
        lines.append(f"| {label} | {fmt(hot['min_abs_bar'], 2)} | {fmt(hot['cavity_total_mL'], 2)} | {peak} |")
    lines += [
        "",
        "Подпор 0,30 м масла даёт 0,026 бар. Идеальная подпитка у входа при перепаде 0,10 бар "
        "требует около 570 л/мин на 2 м и оставляет локальную полость. Штатная рампа закрытия "
        "теряется при отключении питания. Нужны паспорт подпитки и повторная проверка по трассе.",
        "",
        "Для D-GK-29 требуется повторная оценка **линии TRF T-2.9c**, включая потерю питания. "
        "Даже при типовом 11-мс фронте в модели образуется полость и при отказе пик превышает 5 бар. "
        f"На ветви возврата ZSF повторный расчёт OXC при Ø1,35 ±0,02 дал минимум закрытия "
        f"{fmt(zsf['t_close_s_min_at_diameter_tolerance']*1000,1)} мс при требуемых "
        f"{fmt(ref['t_close_s_required_with_margin']*1000,1)} мс и пик порта A "
        f"{fmt(zsf['surge_portA_bar'],2)} бар изб. при лимите 16. "
        "Схема T-2.9c дала 227/227 мутаций и 229 тестов. Для выпуска потребуется подтверждение закрытия MD "
        "до перехода к gate_open, контроля позиции при отказе рампы и тайм-аута unload.",
        "",
        "## Неблагоприятное сочетание и данные для продолжения",
        "",
        "T-2.6 round2.adverse, 85/250 мс, 1465 об/мин, регулятор 0,95, 55 °C. Секунды по details гейта.",
        "",
        "| Случай | Prefill | Regen | Press | Hold | Unload | Gate open | Eject | Return | Feed | Цикл |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for label, key in (("T-2.9c", "t29c"), ("T-2.9e, 6,163 л", "t29e_budget"),
                       ("T-2.9f, крышка 2 м", cover), ("T-2.9f, 4,01 л и 2 м", budget),
                       ("T-2.9f, 5,50 л и 0,5 м", short)):
        row = d["adverse"]["phases_s"][key]
        values = (row[k] for k in ("prefill", "regen", "press", "hold", "unload", "gate_open",
                                   "eject", "return", "feed", "cycle_s"))
        lines.append(f"| {label} | " + " | ".join(fmt(v, 4) for v in values) + " |")
    old = d["adverse"]["decomposition_s"]["t29e_budget"]
    new = d["adverse"]["decomposition_s"][budget]
    lines += [
        "",
        f"Круг 2 прибавил {fmt(old['cycle_s'], 4)} с. По stages это "
        f"{fmt(old['cycle_s']-old['press'], 4)} с на regen с переходом и {fmt(old['press'], 4)} с на press. "
        f"У 4,01 л прирост {fmt(new['cycle_s'], 4)} с, из них {fmt(new['cycle_s']-new['press'], 4)} с "
        f"на regen с переходом и {fmt(new['press'], 4)} с на press. Разность press включает сжатие масла. "
        "На номинале рампа удлиняет unload. В неблагоприятном сочетании спуск с рампой укладывается в 250 мс.",
        "",
        "Через оператора запросить Rexroth RE 29406 по фактическому B→A и по A→B из D-OP-30 "
        "(Q, фронты при питании/отказе и потребление пилота), RE 25802 по RV0.T (статический и импульсный "
        "предел, зависимость P(Q) от противодавления), RE 20478 по ZSF и демпферам OXO/OXC. "
        "От поставщика нужны артикулы и импульсный номинал соединений DN100/DN125 и D1 DN25, вакуум, "
        "уплотнения и паспорт подпитки. От компоновки нужны длина TRF, отметки и минимальный уровень T0. "
        "Схема, блокировки и ведомость выпуска ожидают этих данных и решения ГК по бюджету.",
    ]
    lines += ["", "[Источники и допущения](calc/T-2.9f/sources.yaml) · [Численные результаты](metrics.json) · [Прогоны](self_check.json)"]
    content = "\n".join(lines) + "\n"
    assert "?" not in content and "\ufffd" not in content
    path.write_text(content, encoding="utf-8", newline="\n")

