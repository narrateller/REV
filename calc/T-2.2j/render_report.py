"""Write the round-two decision record in UTF-8."""

PHASE_LABELS = {
    "prefill_eject": "Подвод и выталкивание через ZSF",
    "closed_ports": "Поджатие перед регенерацией",
    "regen": "Регенерация MB → MR/MRC → MA",
    "press": "Прессование от P1",
    "hold_pressure_taps": "Выдержка, датчики",
    "unload": "Декомпрессия MD",
    "return": "Возврат через MF",
    "emergency_dump": "Аварийный сброс ME1/ME2",
    "residual_dump": "Остаточный сброс MEB1/MEB2",
    "pressure_relief": "Сброс RVM",
}
LIGAMENT_LABELS = {
    "M36": "Отверстие M36 Ø39",
    "M36_bearing_patch": "Опорная площадка M36 R33",
    "ZSF_studs": "Глухое отверстие M27",
    "MJT_nut_OD60": "Гайка MJT Ø60",
    "ZSF_bore": "Проход ZSF Ø124 с R4",
    "barrel_seat_and_seal_envelope": "Посадка и уплотнение гильзы, от R140",
    "ZSF_body_OD212_projection": "Проекция корпуса ZSF Ø212",
}
SCAN_LABELS = {
    "t29b_original": "T-2.9b",
    "scan_3p3": "Справочная точка",
    "oblique_cover_without_block": "Ø36 без блока",
    "oblique_with_0p17_L_block": "Ø36 с условными 0,17 л",
    "last_tf_feasible_1uL": "Предел TF с округлением вниз",
    "rounded_card_limit": "Округлённый предел карточки",
    "T22_cover_without_block": "Крышка T-2.2",
    "t22j_modeled_to_MF_B_faces": "Ø36 и блок до плоскостей B",
    "scan_7p6": "Справочная точка",
}


def xyz(values):
    return "/".join(f"{v:.1f}" for v in values)


def render(r):
    flow = r["hydraulics"]
    ret = flow["phases"]["return"]
    ma = r["ma_channels"]
    ligaments = r["ligaments"]
    block = r["block"]
    mass = r["mass"]
    gate = r["selected_gate"]
    fea = r["FEA"]
    f = fea["new_global"]
    rows = fea["zones_convergence"]
    rear = fea["new_regions"]["MA_rear_blend"]
    pocket = fea["new_regions"]["rim_pocket_roots"]
    zsf_ref = fea["reference_fixed_probes"]["ZSF_recess"]["peak_VM_MPa"]
    zsf_new = fea["new_fixed_probes"]["ZSF_recess"]["peak_VM_MPa"]
    text = [
        "# T-2.2j · Круг 2 · STOP",
        "",
        f"Расчётная масса крышки с сухими выборками **{mass['finished_cover_kg']:.3f} кг** "
        f"при пределе 184,28 кг. Блок MA уже до плоскостей B корпуса MF занимает "
        f"**{block['oil_BRep_L']:.3f} л** при лимите 0,17 л. На возврате расчётный перепад "
        f"**{ret['new_bar']:.3f} бар** против **{ret['old_bar']:.3f} бар**. "
        f"G-CYCLE FAIL по запасу TF. Расчётный прирост массы машины A **{mass['delta_modeled_kg']:+.3f} кг** "
        "при лимите +5 кг. Проектная трассировка имеет статус STOP.",
        "",
        "## Геометрия крышки",
        "",
        f"Восемь сверлений Ø{ma['d_mm']:.0f}, R104 → R165 через 45°, от z=0 со стороны A до z=144 мм. "
        f"Длина {ma['L_mm']:.3f} мм, L/D {ma['L_over_D']:.2f}. Галтели обоих устьев R1,2. "
        f"Увод по допуску карточки 0,5 мм на 100 мм даёт {ligaments['drift_mm']:.3f} мм "
        f"({ligaments['projected_drift_mm']:.3f} мм в плоскости торца). "
        f"Припуск на галтель {ligaments['blend_footprint_mm']:.3f} мм, "
        f"наибольший радиус канала {ligaments['max_MA_cover_r_mm']:.2f} мм при R225 стяжек. "
        "Для наклонного входа нужна направляющая втулка в оснастке.",
        "",
        "| Ограничение | Нижняя оценка перемычки, мм | Ось MA x/y/z, мм | Привязка x/y/z, мм |",
        "|---|---:|---|---|",
    ]
    for key, label in LIGAMENT_LABELS.items():
        row = ligaments["all"][key]
        text.append(f"| {label} | {row['min_with_fillet_and_drift_mm']:.3f} | "
                    f"{xyz(row['axis_xyz_mm'])} | {xyz(row['reference_xyz_mm'])} |")
    text += [
        "",
        "Огибающая крышки Ø520 × 144 мм. Шестнадцать открытых выборок между опорами M36 "
        "фрезой Ø54 на R264, z ≥61 мм, дно R6. До опоры M36 "
        f"{ligaments['pocket_to_M36_bearing_pad_mm']:.3f} мм, до отверстия "
        f"{ligaments['pocket_to_M36_hole_mm']:.3f} мм. Съём {mass['pocket_removal_kg']:.3f} кг. "
        f"До номинальной MJT Ø60 от втулки блока {ligaments['block_collar_to_MJT_OD60_mm']:.3f} мм. "
        f"Для зазора 10 мм у установленной втулки допускается инструмент Ø≤"
        f"{ligaments['max_tool_OD_for_10mm_from_block_collar_mm']:.1f} мм в её осевом интервале. "
        "Габарит фактического инструмента MJT и порядок обслуживания остаются открытыми.",
        "",
        "## Блок, объём и потери",
        "",
        "Диагностический блок объединяет по четыре устья в два секторных канала R143–187, "
        "высотой 40 мм, через восемь втулок. Два противоположных выхода Ø70 идут радиально "
        "к корпусу MF Double-B по монтажному конверту RE 29406 из T-2.6. "
        f"Низ радиальных соединений z={block['radial_connector_bottom_z_mm']:.1f} мм, "
        f"зазор над торцами шпилек ZSF {block['axial_clearance_to_ZSF_stud_tip_mm']:.1f} мм. "
        "Массовая модель использует стенку 8 мм. Крепление, "
        "огибающая корпуса MF, полость B до седла и отводы требуют геометрии производителя.",
        "",
        f"МА крышки {r['volume_BRep_L']['oblique_MA_rounded_L']:.3f} л, ZSF "
        f"{r['volume_BRep_L']['ZSF_L']:.3f} л, MA с блоком {r['MA_plus_block_BRep_L']:.3f} л. "
        f"Сумма крышки и блока по интегралу {r['V_cover_L']:.6f} л и по Gmsh/OCC "
        f"{r['V_cover_L_method2']:.6f} л, расхождение {r['volume_error_pct']:.3f} %. "
        f"Для блока и отводов доступно {r['max_block_L_under_TF']:.3f} л по точному порогу TF. "
        f"Прежняя оценка одной полости MF со стороны MA составляет {block['legacy_MF_MA_pocket_proxy_L']:.3f} л "
        "(Ø50 × 100 мм, T-2.9b). В скане ниже использована только смоделированная геометрия.",
        "",
        "| Фаза | Q MA, л/мин | T-2.9b экв., бар | Крышка + блок, бар | Δ, бар |",
        "|---|---:|---:|---:|---:|",
    ]
    for key, label in PHASE_LABELS.items():
        row = flow["phases"][key]
        text.append(f"| {label} | {row['Q_MA_L_min']:.1f} | {row['old_bar']:.4f} | "
                    f"{row['new_bar']:.4f} | {row['increase_bar']:+.4f} |")
    text += [
        "",
        f"Дарси–Вейсбах, масло {flow['oil_temperature_C']:.0f} °C и "
        f"ν={flow['viscosity_mm2_s']:.1f} мм²/с. Местные K=1,5 по карточке, при расчёте старого "
        "тракта учтён поворот. DN125 старого тракта взят по эквиваленту fill_pipe. "
        "Потери рассчитаны для симметричной подачи на обе половины блока. "
        f"Если все 0,17 л отдать четырём конечным ветвям постоянного сечения, сократив их до хорд, "
        f"один конечный узел на возврате даст ≥{ret['block_budget_one_junction_lower_bound_bar']:.3f} бар "
        f"и рост ≥{ret['block_budget_lower_bound_increase_bar']:.3f} бар относительно базы. "
        f"Приращение потерь модельного блока добавляет {flow['return_extra_drag_N']:.0f} Н "
        f"и даёт оценку давления возврата {flow['return_cap_exhaust_with_pressure_delta_bar']:.3f} бар "
        f"при бюджете {flow['return_cap_exhaust_limit_bar']:.1f} бар. В штатном цикле учтено влияние объёма. "
        "Фактический цикл при новом перепаде остаётся открытым. "
        "Источники и места чтения приведены в sources.yaml.",
        "",
        "## FEA и масса",
        "",
        "Gmsh, C3D10, CalculiX, сектор 22,5°, упругие опоры гильзы и стяжек. Преднатяг M36 "
        f"унаследован. Преднатяг M27 {fea['ZSF_preload_per_M27_N']/1000:.1f} кН/шпильку по D-GK-08, "
        f"в исходной модели {fea['reference_ZSF_preload_per_M27_N']/1000:.0f} кН. Давление 315 бар, "
        "для FKM 0–300 бар и Rm 850 МПа. Галтели моделируются явно. "
        "На устьях MA приложена реакция по проекции прохода, контакт и крепёж реального блока открыты.",
        "",
        "| h лок., мм | Элементы | Общий пик, МПа | Пик MA сзади, МПа | Пик у выборок, МПа | Мин. FKM |",
        "|---:|---:|---:|---:|---:|---:|",
    ]
    for i, h in enumerate(fea["levels"]):
        text.append(f"| {h:.2f} | {fea['elements'][i]} | {rows['global']['static_VM_MPa'][i]:.2f} | "
                    f"{rows['MA_rear_blend']['static_VM_MPa'][i]:.2f} | "
                    f"{rows['rim_pocket_roots']['static_VM_MPa'][i]:.2f} | "
                    f"{rows['global']['fkm_factor'][i]:.3f} |")
    text += [
        "",
        f"Статика **{f['static_yield_factor']:.6f}** при Rp 650 "
        f"({f['static_yield_factor_Rp600']:.3f} при Rp 600), пик x/y/z "
        f"{xyz(f['static_xyz_mm'])} мм. FKM **{f['fkm_factor']:.3f}**, минимум x/y/z "
        f"{xyz(f['fkm_xyz_mm'])} мм. В T-2.2 статика 1,526 и FKM 1,41–1,46. "
        f"В фиксированной точке выемки ZSF пик {zsf_ref:.1f} → {zsf_new:.1f} МПа. "
        f"Между двумя мелкими сетками общий пик изменился на {fea['peak_last_change_pct']:.2f} %, "
        f"максимум по расчётным зонам на {fea['max_new_zone_peak_change_pct']:.2f} %. "
        f"До предельного напряжения по C-STR-01 осталось {fea['static_margin_to_Rp650_div_1p5_MPa']:.3f} МПа, "
        "меньше изменения при сгущении сетки. "
        f"Ламе даёт {fea['hand_check']['lame_VM_MPa']:.1f} МПа, с Kt Кирша 3 для оценки порядка "
        f"{fea['hand_check']['lame_times_kirsch_screen_VM_MPa']:.1f} МПа. "
        f"Размах у заднего устья в FEA {rear['stress_range_VM_MPa']:.1f} МПа, "
        f"у корня выборки статика {pocket['static_VM_MPa']:.1f} МПа. "
        "Сопоставление в фиксированных точках и узловые пики записаны в results.json.",
        "",
        f"Ведомость к машине A по station.t29b / D-GK-24, кг. Крышка "
        f"{mass['ledger_delta_kg']['cover']:+.3f}, масло крышки "
        f"{mass['ledger_delta_kg']['oil_in_cover']:+.3f}, корпус MF без изменения, "
        f"корпус добавленного блока {mass['block_kg']:+.3f}, масло в нём "
        f"{mass['ledger_delta_kg']['added_block_oil_to_MF_B_faces']:+.3f}. "
        f"Прирост учтённых строк {mass['delta_modeled_kg']:+.3f} кг. "
        "Крепёж и уплотнения блока открыты.",
        "",
        "## Штатный скан G-CYCLE",
        "",
        f"G-PFACE и G-DOSE PASS во всех строках. В params.t22j изменено только cap_dead_L, "
        f"до **{gate['cap_dead_L']:.6f} л** по геометрии до плоскостей B. "
        f"Точный порог TF {r['tf_limit']['max_cap_dead_L']:.6f} л.",
        "",
        "| Случай | cap_dead_L, л | Цикл, с | RMS, кВт | Запас масла TF, л | G-CYCLE |",
        "|---|---:|---:|---:|---:|---|",
    ]
    for row in r["cap_dead_scan"]:
        text.append(f"| {SCAN_LABELS[row['case']]} | {row['cap_dead_L']:.6f} | {row['cycle_s']:.3f} | "
                    f"{row['rms_kW']:.3f} | {row['tf_oil_margin_L']:+.4f} | {row['gate_status']['G-CYCLE']} |")
    text += [
        "",
        "**Проект строки D-GK** — T-2.2j круг 2 STOP по объёму, перепаду и массе блока MA. "
        "Для продолжения требуется решение о схеме подключения двух входов MF и подтверждённая геометрия "
        "полостей B до седла. Действующие пороги расчёта сохранены.",
        "",
    ]
    return "\n".join(text)
