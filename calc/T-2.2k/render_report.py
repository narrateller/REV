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
    unload = base["unload"]
    replay = unload["T29c_replay"]
    ideal = unload["OR8_only_released_start"]
    optimistic = unload["OR8_only_minimum_force_zero_backpressure"]
    prior = result["reference_unload_T29c"]["T29c_replay"]
    budget = result["unload_vs_cover_geometry"]
    n = number
    pilot = base["T29c_ZSF_pilot_replay_rms_kW"]
    pilot_note = "выше 30,0 кВт" if pilot > 30 else "в пределах 30,0 кВт"
    lines = [
        "# T-2.2k · круг 2 · STOP",
        "",
        "**Штатная декомпрессия T-2.9c с объёмом одной крышки не достигает "
        f"3 бар за {n(1000 * unload['available_unload_flow_s'], 1)} мс.** "
        f"Расчётное давление в конце unload {n(replay['pressure_at_unload_end_bar'])} бар. "
        "В модели с одним OR8 Ø8,5 и нулевыми потерями вне дросселя остаётся "
        f"{n(ideal['pressure_at_unload_end_bar'])} бар. Компоновку блока и FEA крышки "
        "с нагрузками от блока остановили на этой предпроверке.",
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
        "## Клапаны и бюджет массы блока",
        "",
        f"Ограничение прямой установки Ø{n(window['max_inscribed_disk_OD_upper_bound_mm'])} мм "
        "относится к плоскости торца. Круг 2 разрешает осевой мост и боковые посадки. "
        "Parker TFP025 даёт 560 л/мин на ISO-посадке и 650 л/мин с увеличенными портами Ø30 "
        "при 5 бар. На 600 л/мин его перепад выше базового MD NG32 с 1 100 л/мин при 5 бар. "
        "Даже идеальный MD с нулевым перепадом не закрывает декомпрессию. "
        "[Parker MSG11-3378UK, с. 7, 9](https://www.parker.com/content/dam/parker/msg/hydraulic-valve-systems-division/solutions/solutions/MSG11-3378UK-TFP.pdf), "
        "[RE 29406, с. 8, 14, 32](https://store.livhaven.com/uploads/rexroth_pdfs/RE_29406_2021-06.pdf#page=32)",
        "",
        "Ведомость содержит MP/MHOLD, MRC, MD/OR8, два DFFA/DTAF с OE, два остаточных "
        "DTAF, RVM и два PN2020 с паспортами. Входы MH и MRA, слив MD в TRF, "
        "два раздельных пути TEA/TEB, слив RVM в TEM и пилотный дренаж DR сохранены "
        "как требования к компоновке. Кандидат RVM DB30-2-5X/350Y питается от MA через P, "
        "сбрасывает через T в TEM и отводит пилот через Y в DR. Масса 4,4 кг, номинальный "
        "предел 650 л/мин. Давление при 265 л/мин и переходный пик проверяются на сборке. "
        "[состав и источники](calc/T-2.2k/sources.yaml), "
        "[RE 25802, с. 2–5, 7](https://store.livhaven.com/uploads/rexroth_pdfs/RE_25802_2021-10.pdf#page=3)",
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
        "| Сценарий объёма | Блок, л | cap_dead, л | TF масло / газ, л | G-CYCLE, с | RMS, кВт | pA в конце unload, бар |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for name, case in (
        ("Крышка без блока", base),
        ("Целевая сумма MA 1,5 л", target),
        ("Условный блок 0,50 л", cases["block_0p5L"]),
    ):
        lines.append(f"| {name} | {n(case['V_block_sensitivity_L'], 3)} | {n(case['cap_dead_L'], 6)} "
                     f"| {n(case['tank_oil_L'], 3)} / {n(case['TF_gas_at_max_oil_level_L'], 3)} "
                     f"| {n(case['cycle_s'], 5)} | {n(case['rms_kW'], 4)} "
                     f"| {n(case['unload']['T29c_replay']['pressure_at_unload_end_bar'])} |")
    lines += [
        "",
        f"G-PFACE, G-DOSE и G-CYCLE для крышки без блока PASS. Запас TF "
        f"{n(base['TF_oil_margin_L'], 3)} л. В точке 1,5 л нужно не менее "
        f"{n(target['TF_required_oil_L'], 6)} л масла из 80 л, в диагностике округлено вверх. "
        "Условные 0,50 л в блоке дают цикл выше предела карточки 5,95 с. "
        "Газ отделён мембраной. Диапазон мембраны TF и деаэрация T0 остаются условиями КД "
        "из T-2.6/T-2.5. Отдельное воспроизведение пилотной нагрузки "
        f"XZV по T-2.9c даёт {n(pilot, 4)} кВт на крышке без блока, {pilot_note}. "
        "[штатные гейты](gates.t22k.json), [два прогона](self_check.json)",
        "",
        f"Модель T-2.9c с Cd {n(unload['OR8_Cd'])} и множителем податливости 2 воспроизвела "
        f"{n(1000 * prior['flow_time_to_eject_proof_s'], 2)} мс для исходных 0,8 л. "
        f"При {n(base['cap_dead_L'], 6)} л до 3 бар нужно {n(1000 * replay['flow_time_to_guard_s'], 2)} мс, "
        f"до разрешения eject при {n(replay['proof_target_bar'], 3)} бар — "
        f"{n(1000 * replay['flow_time_to_eject_proof_s'], 2)} мс. "
        f"Предел cap_dead для 3 бар за 130 мс даже с одним OR8 составляет {n(ideal['cap_dead_upper_bound_L'], 3)} л "
        f"при начальных {n(ideal['start_bar'])} бар по T-2.9c. При {n(optimistic['start_bar'])} бар "
        "из номинальных 1,5 МН без учёта потерь и при нулевом противодавлении конец unload "
        f"даёт {n(optimistic['pressure_at_unload_end_bar'])} бар. "
        "Рассчитанные времена зависят от модели податливости и характеристики OR8. "
        "[модель T-2.9c](calc/T-2.9c/cycle_checks.py), [блокировки](design/hydraulics/T-2.9c_interlocks.yaml)",
        "",
        f"Из предельных {n(ideal['cap_dead_upper_bound_L'], 3)} л после базовых 0,8 л и прохода ZSF "
        f"остаётся {n(budget['max_MA_and_block_L_with_released_start_OR8_only'], 3)} л на MA и блок. "
        "При проходном сечении не менее 3 466 мм² по всей толщине 144 мм только каналы "
        f"займут как минимум {n(budget['min_MA_L_at_required_area_in_all_axial_sections'], 3)} л. "
        f"Даже с одним OR8 ожидание 3 бар добавляет {n(budget['earliest_guard_wait_past_unload_s']*1000)} мс "
        f"после unload при запасе {n(budget['nominal_gate_margin_s']*1000, 1)} мс до 5,95 с. "
        "Расчёт использует штатное расписание фаз.",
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
        "FEA и проверка крепежа по VDI 2230 для крышки со смонтированным блоком остаются открыты. "
        "Нужны реальные посадки, затяжка и реакции портов, преднатяги M36 как в T-2.2 и M27 172,5 кН.",
        "",
        "**Проект строки D-GK** — T-2.2k круг 2 STOP по декомпрессии. Крышка 8 × Ø36, "
        f"{n(ma['cover_mass_kg'], 3)} кг, минимум {n(ma['ligaments']['minimum_mm'])} мм. "
        f"При cap_dead {n(base['cap_dead_L'], 6)} л и окне 130 мс остаток "
        f"{n(replay['pressure_at_unload_end_bar'])} бар при допустимых 3 бар. "
        "Для продолжения ГК требуется пересчитать и согласовать штатную декомпрессию "
        "с фактическим объёмом при сохранении блокировок и цикла, затем подтвердить монтаж и FEA.",
        "",
    ]
    return "\n".join(lines)
