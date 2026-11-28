"""Write the Russian STOP report from computed results."""


def fmt(x, n=3):
    return f"{x:.{n}f}".replace(".", ",")


def xyz(coords):
    return "(" + " / ".join(fmt(value, 1) for value in coords) + ")"


def render(results):
    mass = results["mass"]
    volume = results["volume_BRep_L"]
    tf = results["tf_limit"]
    ref = results["reference_gate"]
    oblique = results["candidates"]["oblique"]
    axial = results["candidates"]["axial"]
    flow = results["hydraulics"]["phases"]
    ret = flow["return"]
    subtotal = mass["known_delta_subtotal_kg"]
    lines = [
        "# T-2.2j — STOP по массе крышки",
        "",
        f"При замене только каналов MA сухая крышка будет весить не менее **{fmt(mass['cover_mass_lower_bound_kg'])} кг** "
        f"при пределе **184,28 кг**. Для соблюдения D-OP-25 нужно дополнительно снять не менее "
        f"**{fmt(mass['minimum_additional_dry_cut_kg'])} кг** стали. Нижняя граница рассчитана при нулевом объёме блока. "
        "Изменение сухой геометрии силовой детали требует решения ГК и оператора.",
        "",
        "## Масса и объём",
        "",
        f"Исходные 184,28 кг воспроизводятся по полному телу T-2.2 с вырезами ZSF, M36, M27 и MA "
        f"({fmt(mass['reference_replayed_kg'], 6)} кг по Gmsh/OpenCASCADE). Цилиндрическая заготовка Ø520 × 144 "
        f"при 7,85 кг/л весит {fmt(mass['blank_kg'], 2)} кг. Тело с сохранёнными ZSF, M36 и M27 до "
        f"сверления MA весит {fmt(mass['cover_without_MA_kg'])} кг. Источники приведены в calc/T-2.2j/sources.yaml.",
        "",
        f"Из 55 л масла TF при вытеснении поршня {fmt(tf['swept_L'])} л и штока {fmt(tf['rod_displacement_L'])} л "
        f"следует cap_dead_L ≤ {fmt(tf['max_cap_dead_L'], 6)} л. После резерва 0,8 л и прохода ZSF "
        f"{fmt(volume['ZSF_L'], 6)} л с R4 на MA и блок остаётся {fmt(mass['max_MA_plus_block_L_with_exact_ZSF'], 6)} л. "
        f"Старые каналы MA вырезают {fmt(volume['legacy_MA_L'], 6)} л. Каждый литр уменьшения полости прибавляет "
        f"7,85 кг стали к крышке. Интеграл T-2.3 для острых кромок независимо даёт нижнюю оценку прироста "
        f"{fmt(mass['independent_sharp_survey_mass_increase_lower_bound_kg'])} кг.",
        "",
        "## Геометрический отбор",
        "",
        "| Трасса | MA в крышке, л | Мин. перемычка, мм | Δp прямых каналов на возврате, бар | L/D |",
        "|---|---:|---:|---:|---:|",
        f"| T-2.2, 8 × Ø44 поперёк PCD 450 | {fmt(volume['legacy_MA_L'])} | 2,395 | "
        f"{fmt(ret['old_straight_drillings']['darcy_dp_bar'], 4)} | 4,50 |",
        f"| 8 × Ø10 осевых, R123 | {fmt(axial['sharp_volume_L'])} | "
        f"{fmt(axial['minimum_nominal_sharp_bore_lower_bound_mm'])} | {fmt(ret['axial']['darcy_dp_bar'], 4)} | "
        f"{fmt(axial['L_over_D'], 2)} |",
        f"| 8 × Ø36 наклонных, R104 → R165 | {fmt(volume['oblique_MA_rounded_L'])} | "
        f"{fmt(oblique['minimum_nominal_sharp_bore_lower_bound_mm'])} | "
        f"{fmt(ret['oblique']['darcy_dp_bar'], 4)} | {fmt(oblique['L_over_D'], 2)} |",
        "",
        f"Для наклонных сверлений длина {fmt(oblique['L_mm'])} мм. Оси идут от z=0 на стороне A до "
        "z=144 на заднем торце по углам 0°, 45°, …, 315°. Окружность M36 они обходят внутри. "
        "Таблица даёт консервативные номинальные расстояния для острых каналов до учёта галтелей, увода и допусков. "
        "Координаты относятся к ветви 0° и ближайшему симметричному элементу. "
        "Огибающая MJT Ø60 взята из H1 как оценка гайки. Огибающая инструмента и увод по данным изготовителя открыты.",
        "",
        "| Ограничение | Перемычка, мм | Точка на оси канала x/y/z, мм | Привязка элемента x/y/z, мм |",
        "|---|---:|---|---|",
    ]
    labels = {
        "M36": "M36 Ø39", "M36_bearing_patch": "Опора M36 R33", "ZSF_studs": "Глухие отверстия M27",
        "MJT_nut_OD60": "Номинальная гайка MJT Ø60", "ZSF_bore": "Проход ZSF с R4",
        "barrel_seat_and_seal_envelope": "Посадка и огибающая уплотнения от R140",
        "ZSF_body_OD212_projection": "Проекция корпуса ZSF Ø212",
    }
    for key, row in oblique["ligament_screen"].items():
        lines.append(f"| {labels[key]} | {fmt(row['nominal_sharp_bore_lower_bound_mm'])} | "
                     f"{xyz(row['axis_xyz_mm'])} | {xyz(row['reference_xyz_mm'])} |")
    lines.extend([
        "",
        f"Объём наклонных каналов вместе с ZSF без блока составляет {fmt(results['oblique_bare_cover_analytical_L'], 6)} л "
        f"аналитически для острых кромок и {fmt(results['oblique_bare_cover_BRep_L'], 6)} л по телам с галтелями R1,2 "
        f"на двух торцах MA и R4 в ZSF. Расхождение {fmt(results['bare_cover_volume_error_pct'], 3)} %. "
        f"Для блока до седла MF и отводов остаётся {fmt(results['remaining_block_volume_L'], 6)} л. "
        f"Сухая крышка весит {fmt(mass['oblique_cover_kg'])} кг. Изменения ведомости A по известным строкам "
        f"составляют +{fmt(mass['ledger_delta_kg']['cover'])} кг для крышки и "
        f"{fmt(mass['ledger_delta_kg']['oil_in_cover'])} кг для масла, вместе +{fmt(subtotal)} кг. "
        f"Чтобы выдержать +5 кг, остальные строки должны дать чистое снижение ≥ {fmt(subtotal - 5)} кг. "
        "Для учтённого корпуса MF Double-B, нового интерфейса, крепежа и масла нужна геометрия блока.",
        "",
        "## Расходы и потери",
        "",
        "| Фаза | Q через сверления MA, л/мин | Δp прямых сверлений T-2.2, бар | Δp прямых сверлений Ø36, бар |",
        "|---|---:|---:|---:|",
    ])
    phase_labels = {
        "prefill_eject": f"Быстрый подвод и выталкивание (ZSF {fmt(flow['prefill_eject']['Q_ZSF_L_min'], 0)} л/мин)",
        "closed_ports": "Поджатие перед регенерацией", "regen": "Насос + MB → MR/MRC",
        "press": "Прессование через MP/MHOLD", "hold_pressure_taps": "Выдержка, PTA/PTB",
        "unload": "Штатная декомпрессия MD", "return": "Возврат через MF",
        "emergency_dump": "Аварийный сброс ME1/ME2", "residual_dump": "Остаточный сброс MEB1/MEB2",
        "pressure_relief": "Сброс RVM",
    }
    for name, row in flow.items():
        lines.append(f"| {phase_labels[name]} | {fmt(row['Q_MA_L_min'], 1)} | "
                     f"{fmt(row['old_straight_drillings']['darcy_dp_bar'], 5)} | "
                     f"{fmt(row['oblique']['darcy_dp_bar'], 5)} |")
    lines.extend([
        "",
        f"Расходы ограничены схемой, подачей и площадями поршня и штока. Для прямых участков использован Дарси–Вейсбах "
        f"с правилом T-2.9b max(0,035, 64/Re) и вязкостью {fmt(results['hydraulics']['viscosity_mm2_s'], 1)} мм²/с "
        f"при 50 °C. В params.t29b бюджеты 4/3/4 бар относятся к трактам целиком. "
        f"Для возврата общий участок DN125 даёт {fmt(ret['return_gate_steady_DN125_bar'], 4)} бар без инерции. "
        f"Даже при выделении всего этого бюджета на Ø36 после трения осталось бы "
        f"K ≤ {fmt(ret['remaining_K_at_oblique_branch_velocity_if_entire_line_budget_used'], 3)} по скорости в сверлениях. "
        "Коэффициенты для распределения и слияния восьми ветвей в T-2.9b отсутствуют. "
        "Полный перепад MA остаётся открытым.",
        "",
        "## Штатные гейты",
        "",
        f"params.t22j.yaml воспроизводит существующую крышку по BRep (cap_dead_L = {fmt(ref['cap_dead_L'], 6)} л). "
        "Меняется только cycle_model.oil.cap_dead_L. G-PFACE и G-DOSE — PASS во всём скане. "
        "Строка Ø36 относится к крышке до подключения блока.",
        "",
        "| Случай | cap_dead_L, л | Цикл, с | RMS, кВт | Остаток масла TF сверх минимума, л | G-CYCLE |",
        "|---|---:|---:|---:|---:|---|",
    ])
    case_labels = {
        "t29b_original": "T-2.9b", "scan_3p3": "Скан", "oblique_bare_cover_lower_bound": "Ø36 без блока",
        "last_tf_feasible_1uL": "Предел TF, округлён вниз", "rounded_card_limit": "3,99 по карточке",
        "t22_replay_without_external_block": "T-2.2, BRep", "scan_7p6": "Скан",
    }
    for row in results["cap_dead_scan"]:
        lines.append(f"| {case_labels[row['case']]} | {fmt(row['cap_dead_L'], 6)} | "
                     f"{fmt(row['cycle_s'])} | {fmt(row['rms_kW'])} | {fmt(row['tf_oil_margin_L'], 4)} | "
                     f"{row['gate_status']['G-CYCLE']} |")
    lines.extend([
        "",
        "FEA новой крышки отложена на этапе отбора по массе. Значения T-2.2 (1,526 по статике, "
        "1,41–1,46 по FKM) относятся к старой геометрии. Для продолжения нужно решение о допустимой "
        "обработке сухих участков крышки при сохранённых посадках и Ø520 × 144 либо об изменении ограничения по массе. "
        "После решения нужны геометрия и ведомость блока, данные по инструменту и уводам, "
        "местные сопротивления полного тракта и FEA одной принятой трассировки.",
        "",
        "**Проект строки D-GK** — T-2.2j STOP. При одной перетрассировке MA и штатном запасе TF масса крышки "
        f"≥ {fmt(mass['cover_mass_lower_bound_kg'])} кг при пределе 184,28 кг. Согласовать с оператором допустимость "
        "удаления металла вне гидравлических полостей с проверкой силового пути либо изменить требование по массе.",
        "",
    ])
    return "\n".join(lines)
