"""Render the T-2.2k decision and its supporting checks in UTF-8."""


LIGAMENT_LABELS = {
    "M36": "Отверстие M36 Ø39",
    "M36_bearing_patch": "Опорная площадка M36 R33",
    "ZSF_studs": "Глухое отверстие M27",
    "MJT_nut_OD60": "Гайка MJT Ø60",
    "ZSF_bore": "Проход ZSF Ø124 с R4",
    "barrel_seat_and_seal_envelope": "Посадка и уплотнение гильзы",
    "ZSF_body_OD212_projection": "Проекция корпуса ZSF Ø212",
    "dry_pocket": "Сухая выборка",
    "PCD_450": "Окружность PCD 450",
    "adjacent_MA": "Соседний канал MA",
}


def number(value, places=2):
    return f"{value:.{places}f}".replace(".", ",")


def xyz(values):
    return " / ".join(number(value, 1) for value in values)


def render_report(result):
    ma, alt = result["ma_channels"], result["alternative_d28"]
    window, k = result["mounting_window"], result["mass_ledger"]
    cases, fea = result["cycle_cases"], result["fea_reference"]
    base, target = cases["cover_only"], cases["MA_plus_block_target"]
    n = number
    pilot = base["T29c_ZSF_pilot_replay_rms_kW"]
    pilot_note = "выше 30,0 кВт" if pilot > 30 else "в пределах 30,0 кВт"
    lines = [
        "# T-2.2k · STOP",
        "",
        "**Посадка MD NG32 105 × 105 мм не входит в зону прямой установки "
        "между ZSF и опорами M36.** В этой зоне диаметр наибольшего вписанного "
        f"круга не превышает {n(window['max_inscribed_disk_OD_upper_bound_mm'])} мм. "
        "Площадки MP, MHOLD и MRC требуют 125 × 125 мм. Вынесенный MP с фланцем MH "
        "предусмотрен T-2.9c. Для MD и седел нужна другая компоновка.",
        "",
        "## Крышка и допуски",
        "",
        "Огибающая Ø520 × 144 мм. Оси 8 сверлений R104 → R165 через 45°, длина "
        f"{n(ma['L_mm'])} мм, галтели R1,2. Предельный увод 0,5 мм на 100 мм даёт "
        f"{n(ma['ligaments']['projected_drift_mm'], 3)} мм в плоскости торца. Сохраняются "
        f"16 выборок Ø54 на R264, дно R6 от z=61 мм. Они снимают {n(ma['dry_pockets_removal_kg'], 3)} кг. "
        "Порог площади 3 466 мм² следует из 731 л/мин и скорости MH 3,515 м/с "
        "на DN40 при 265 л/мин.",
        "",
        "| Вариант | Площадь, мм² | MA по OCC, л | Крышка, кг | Мин. перемычка, мм |",
        "|---|---:|---:|---:|---:|",
    ]
    for item in (ma, alt):
        lines.append(f"| 8 × Ø{item['d_mm']} | {n(item['area_mm2'], 0)} | {n(item['V_MA_L'], 3)} "
                     f"| {n(item['cover_mass_kg'], 3)} | {n(item['ligaments']['minimum_mm'])} |")
    lines += [
        "",
        f"Ø28 с теми же выборками превышает предел 184,28 кг на {n(alt['cover_mass_kg'] - 184.28, 3)} кг. "
        "Для диагностики оставлен Ø36. Ниже приведены консервативные перемычки "
        "с уводом и припуском на галтель для канала на оси X. У торцов глухих отверстий и посадок "
        "учтено диагональное сближение. В симметричных секторах минимумы повторяются.",
        "",
        "| Ограничение | Перемычка, мм | Ось MA x/y/z, мм | Привязка x/y/z, мм |",
        "|---|---:|---|---|",
    ]
    for key, row in ma["ligaments"]["rows"].items():
        lines.append(f"| {LIGAMENT_LABELS[key]} | {n(row['min_with_fillet_and_drift_mm'], 3)} "
                     f"| {xyz(row['axis_xyz_mm'])} | {xyz(row['reference_xyz_mm'])} |")
    lines += [
        "",
        f"Радиус границы MA с припусками {n(ma['ligaments']['max_radius_mm'])} мм. "
        "Для 10 мм от устья до края круглой площадки блока её радиус должен быть "
        f"не менее {n(ma['ligaments']['min_port_pad_radius_for_10mm_land_mm'])} мм. "
        "Фактическая привалка, отверстия крепежа и доступ монтажного инструмента MJT открыты.",
        "",
        "## Блок MA и масса машины",
        "",
        "Верхняя оценка диаметра получена без проекций гаек MJT и без сервисного запаса. "
        f"Центр предельного круга x/y/z = {xyz(window['best_disk_center_xyz_mm'])} мм. "
        "На любом R лучший азимут лежит посередине между соседними M36. Круг ограничивают "
        "касания к R106 ZSF и R33 ближайшей опоры. Любой поворот квадратной площадки "
        "сохраняет диаметр её вписанного круга. У MD дефицит диаметра "
        f"{n(window['valves']['MD']['minimum_diameter_shortfall_mm'])} мм, у NG40 "
        f"{n(window['valves']['MRC']['minimum_diameter_shortfall_mm'])} мм. "
        "Паспортная глубина посадки MD 85 мм, у MP и LC/LFA NG40 105 мм. "
        "Оценка относится к проекции прямой установки на торец. Осевой мост или боковые "
        "посадки требуют отдельной 3D-компоновки с проверкой обслуживания. "
        "[RE 29406, с. 26 и 32](https://store.livhaven.com/uploads/rexroth_pdfs/RE_29406_2021-06.pdf#page=32), "
        "[RE 21010, с. 4–6](https://store.livhaven.com/uploads/rexroth_pdfs/re21010_2017-05.pdf#page=5)",
        "",
        "Ведомость содержит MP/MHOLD, MRC, MD/OR8, два DFFA/DTAF с OE, два остаточных "
        "DTAF, RVM и два PN2020 с паспортами. Входы MH и MRA, слив MD в TRF, "
        "два раздельных пути TEA/TEB, слив RVM в TEM и пилотный дренаж DR сохранены "
        "как требования к компоновке. Для DB 30 исполнения XY паспорт требует питания "
        "пилота через X, а запись RVM T-2.9c задаёт P, T и Y. Перед выпуском нужно "
        "согласовать исполнение и подключение X, сохранив независимую защиту MA. "
        "[состав и источники](calc/T-2.2k/sources.yaml), "
        "[RE 25802, с. 3–5](https://www.kraemer24.shop/media/f8/f1/6a/1754486509/RE%2025802_2024-12.pdf#page=3)",
        "",
        "| Строка относительно station.t29c | Δ массы, кг |",
        "|---|---:|",
        f"| Крышка | {n(k['cover_delta_kg'], 3)} |",
        f"| Масло в крышке относительно геометрии T-2.2 | {n(k['oil_in_cover_delta_kg_against_T22_geometry'], 3)} |",
        f"| Перенос клапанов и датчиков, паспортный подытог {n(k['catalogue_valve_and_sensor_subtotal_kg'], 3)} кг | 0 при переносе |",
        f"| Замена резерва торцевого блока | −{n(abs(k['remove_station_MA_body_allowance_kg']), 3)} |",
        "| Сталь блока, крепёж, уплотнения, масла каналов и сливов | открыто |",
        f"| Масло TF при 55 л, на границе цели MA 1,5 л | 0 / +{n(target['oil_delta_kg'], 3)} |",
        "",
        f"При полном зачёте резерва и масла крышки доступно до "
        f"{n(k['upper_new_block_hardware_plus_oil_kg_at_delta_limit'], 3)} кг на новый блок "
        "с крепежом и маслом при 55 л в TF. Итоговый Δ массы машины открыт.",
        "",
        "## Объём, цикл и прочность",
        "",
        f"Крышка без блока имеет {n(ma['cover_only_analytical_L'], 6)} л по аналитике "
        f"и {n(ma['cover_only_BRep_L'], 6)} л по Gmsh/OpenCASCADE, разница "
        f"{n(ma['cover_only_difference_pct'], 4)} %. Аналитика включает цилиндрические MA "
        "и интеграл прохода ZSF с R4, OCC включает галтели MA. До цели 1,5 л по сумме "
        f"MA и блока остаётся {n(target['V_block_sensitivity_L'], 6)} л. "
        "Объём до сёдел блока открыт.",
        "",
        "| Вход штатного гейта | cap_dead, л | TF масло, л | Газ на верхнем уровне, л | Цикл, с | RMS, кВт |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for name, case in (
        ("Крышка без блока", base),
        ("Целевая сумма MA 1,5 л", target),
        ("Условный блок 0,50 л", cases["block_0p5L"]),
    ):
        lines.append(f"| {name} | {n(case['cap_dead_L'], 6)} | {n(case['tank_oil_L'], 3)} "
                     f"| {n(case['TF_gas_at_max_oil_level_L'], 3)} | {n(case['cycle_s'], 5)} "
                     f"| {n(case['rms_kW'], 4)} |")
    lines += [
        "",
        f"G-PFACE, G-DOSE и G-CYCLE для крышки без блока PASS. Запас TF "
        f"{n(base['TF_oil_margin_L'], 3)} л. В точке 1,5 л нужно не менее "
        f"{n(target['TF_required_oil_L'], 6)} л масла из 80 л, в диагностике округлено вверх. "
        "Условные 0,50 л в блоке дают цикл выше предела карточки 5,95 с. "
        "Газ отделён мембраной. Деаэрация основного T0 и фактический диапазон мембраны "
        "остаются условиями КД из T-2.5/T-2.6. Отдельное воспроизведение пилотной нагрузки "
        f"XZV по T-2.9c даёт {n(pilot, 4)} кВт на крышке без блока, {pilot_note}. "
        "[штатные гейты](gates.t22k.json), [два прогона](self_check.json)",
        "",
        "Архив T-2.2j с идеализированной реакцией MA и преднатягом M36/M27 "
        f"{n(fea['archived_M36_preload_each_N']/1000, 1)} / {n(fea['archived_M27_preload_each_N']/1000, 1)} кН "
        "на крепёж даёт пик "
        + " → ".join(n(value) for value in fea["peak_VM_MPa_mesh_sequence"])
        + f" МПа, сходимость пика {n(fea['peak_last_change_pct'])} %. Пик у выемки ZSF "
        f"x/y/z = {xyz(fea['peak_xyz_mm'])} мм, статика "
        f"{n(fea['static_factor_Rp650'], 6)} / {n(fea['static_factor_Rp600'], 3)} при Rp 650/600, "
        f"FKM {n(fea['fkm_factor'], 3)}. До порога остаётся {n(fea['static_limit_margin_MPa'], 3)} МПа. "
        f"Модель Ламе для Ø36 и минимальной перемычки при 315 бар даёт "
        f"{n(fea['lame_bore_VM_MPa'], 1)} МПа по Мизесу. Умножение на Kt Кирша 3 "
        f"даёт оценку порядка {n(fea['kirsch_Kt3_screen_VM_MPa'], 1)} МПа. "
        "FEA T-2.2k с преднатягом 172,5 кН для M36 и M27 и нагрузками фактического блока "
        "открыта после решения компоновки.",
        "",
        "**Проект строки D-GK** — T-2.2k STOP по компоновке MA. Крышка 8 × Ø36 с выборками "
        "подтверждена по массе и перемычкам. При прямой установке MD NG32 требует 105 × 105 мм "
        "при доступном вписанном Ø94,72 мм. Для продолжения требуется решение о допустимом "
        "осевом выносе или о применении компактных эквивалентных клапанов с сохранением функций T-2.9c.",
        "",
    ]
    return "\n".join(lines)
