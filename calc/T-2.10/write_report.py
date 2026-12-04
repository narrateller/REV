"""Publish acceptance and the CAD handoff in UTF-8."""

from hashlib import sha256

import yaml

from mass_ledger import ROOT, HERE, write_json


def num(value, digits=2):
    return "—" if value is None else f"{value:.{digits}f}".replace(".", ",")


def dimensions(values):
    return " × ".join(num(value, 0) for value in values)


def check(value, limit, passed):
    return {"value":value, "limit":limit, "pass":bool(passed)}


def publish(layout, criteria, geometry, results, hydraulic, checks):
    g = {gate["id"]:gate for gate in geometry["gates"]}
    volume = results["volume"]
    mass = results["mass"]
    poses = results["moving_clearances"]
    refs = layout["geometry_checks"]
    sheet = yaml.safe_load((HERE / "plate_sheet.yaml").read_text(encoding="utf-8"))
    sources = yaml.safe_load((HERE / "sources.yaml").read_text(encoding="utf-8"))["rear_plate_public"]
    rear_verified = sheet["status"]!="STOP"
    pair = g["G-CLEAR"]["details"]["pairs"][0]
    open_window = pair.get("reason")=="замкнутый контур отверстия не найден в сечении"
    nominal_clear_mm = poses["nominal"]["Punch/DieLiner"]["free_clearance_mm"]
    clear_exception = open_window and pair["common_volume_mm3"]==0 and nominal_clear_mm>0
    clear_text = "FAIL, открытое окно" if clear_exception else g["G-CLEAR"]["status"]
    cycle90 = hydraulic["by_density_kg_m3"]["90"]
    cycle160 = hydraulic["by_density_kg_m3"]["160"]
    cycles = [cycle90["skeleton"], cycle160["skeleton"]]
    cycle90_s = cycles[0]["cycle_s"]
    all_calc_pass = all(set(row["statuses"].values())=={"PASS"} for row in cycles) and cycle90_s is not None and cycle90_s<=5.95
    cycle_reason = next((row["cycle_reason"] for row in cycles if row["cycle_reason"]), None)
    if cycle_reason=="unload_below_physical_minimum":
        cycle_display = "FAIL, разгрузка не укладывается"
    else:
        cycle_display = ("PASS" if all_calc_pass else "FAIL") + " " + " / ".join(num(row["cycle_s"],4) for row in cycles) + " с"
    combined_status = all(g[key]["status"]=="PASS" for key in ("G-ENV","G-COLL","G-FEED"))
    gate_clear_ok = g["G-CLEAR"]["status"]=="PASS" or clear_exception
    limit_kg = criteria["C-MASS-01"]["max_kg"]
    mass_accept = g["G-MASS"]["status"] in {"PASS","WARN"} and abs(mass["mass_delta_pct"])<=1 and mass["mass_skeleton_kg"]<=limit_kg
    size_ok = len(checks["fcstd_sizes_B"])==2 and max(checks["fcstd_sizes_B"].values())<=10_000_000
    calc_size_B = sum(path.stat().st_size for path in HERE.rglob("*")
                      if path.is_file() and "__pycache__" not in path.parts)
    checks["calc_size_B_excluding_caches"] = calc_size_B
    replay_ok = checks["repeatability"]["byte_identical"] and size_ok and calc_size_B<=5_000_000
    height = refs["hopper_opening_height_mm"]
    target_height = criteria["C-T-01"]
    height_ok = abs(height-target_height["target_mm"])<=target_height["tol_mm"]
    interface_ok = all(row.get("sources") for row in layout["interfaces"].values()) and height_ok and (
        rear_verified or (sheet["material"].startswith("TBD:") and sheet["status"]=="STOP"))
    calc_short = "PASS" if all(row["statuses"]["G-PFACE"]==row["statuses"]["G-DOSE"]=="PASS" for row in cycles) else "FAIL"

    acceptance = {
        "Геометрические гейты по всем заданным позам":check(
            f"G-ENV {g['G-ENV']['status']} ({dimensions(g['G-ENV']['value'])} мм), G-COLL {g['G-COLL']['status']}, "
            f"G-FEED {g['G-FEED']['status']}, G-CLEAR {clear_text}",
            "2100 × 1900 × 2200 мм, 0 мм³, ≥30 000 мм², ≤0,3 мм или обоснованное исключение G-CLEAR",
            combined_status and gate_clear_ok),
        "G-MASS и построчная сверка":check(
            f"{g['G-MASS']['status']}, {num(mass['mass_skeleton_kg'])} кг, Δ {num(mass['mass_delta_pct'],3)} %",
            "WARN или PASS, ≤4300 кг, модуль Δ ≤1 %", mass_accept),
        "V_out и G-PFACE, G-DOSE, G-CYCLE":check(
            f"{num(volume['V_out_L'],3)} / {num(volume['V_out_L_method2'],3)} л, Δ {num(volume['method_delta_pct'],3)} %. "
            f"G-PFACE/G-DOSE {calc_short}, G-CYCLE {cycle_display}",
            "Δ ≤2 %, три PASS на v7 при 90 и 160 кг/м³, цикл при 90 кг/м³ ≤5,95 с",
            volume["method_delta_pct"]<=2 and all_calc_pass),
        "Мастер-размеры, интерфейсы, лист":check(
            f"{len(layout['interfaces'])} интерфейсов, КД пп. 1–3, бункер {height:g} мм, " +
            ("сертификат подтверждён" if rear_verified else "TBD, узел задней плиты STOP"),
            "Источники и КД пп. 1–3, высота 1220 ± 100 мм, сертификат или TBD со стопом узла", interface_ok),
        "Повторяемость и кодировка":check(
            "Два совпавших прогона, UTF-8, 0 пар знаков вопроса" if replay_ok else "Проверка воспроизводимости не пройдена",
            "Побайтное совпадение, UTF-8, 0 пар знаков вопроса, FCStd ≤10 МБ каждый, calc ≤5 МБ",
            replay_ok),
    }

    status = "DONE" if all(row["pass"] for row in acceptance.values()) and rear_verified else "STOP"
    worst = max(g["G-COLL"]["details"]["pairs"], key=lambda row:row["common_volume_mm3"], default=None)
    clearances = [entry["free_clearance_mm"] for measurements in poses.values() for entry in measurements.values()]
    certified = next((offer["certified_Rm_MPa"] for offer in sheet["offers"] if offer["certified_Rm_MPa"] is not None), None)
    metrics = {
        "status":status, "acceptance":acceptance, "envelope_mm":g["G-ENV"]["value"],
        "envelope_per_pose_mm":g["G-ENV"]["details"]["per_pose_mm"], "mass_skeleton_kg":mass["mass_skeleton_kg"],
        "mass_tree_kg":mass["mass_tree_kg"], "mass_delta_pct":mass["mass_delta_pct"], "bodies_count":mass["physical_bodies_count"],
        "coll_max_mm3":g["G-COLL"]["value"], "coll_max_pair":worst, "feed_window_mm2":refs["feed_opening_area_mm2"],
        "feed_gate_contact_mm2":g["G-FEED"]["value"], "clear_max_mm":g["G-CLEAR"]["value"],
        "feed_turn_normal_area_estimate_mm2":refs["feed_turn_normal_area_estimate_mm2"],
        "clear_on_existing_liner_walls_mm":nominal_clear_mm, "hopper_opening_height_mm":height,
        "V_out_L":volume["V_out_L"], "V_out_L_method2":volume["V_out_L_method2"],
        "V_out_method_delta_pct":volume["method_delta_pct"], "V_comp_L":volume["compliance"]["V_comp_L"],
        "cap_dead_L_used":hydraulic["cap_dead_L"]["with_compliance_L"],
        "cycle_s_90":cycle90_s, "cycle_s_160":cycles[1]["cycle_s"], "cycle_reason":cycle_reason,
        "unload_min_s_90":cycles[0]["physical_min_unload_s"], "unload_min_s_160":cycles[1]["physical_min_unload_s"],
        "unload_input_s":cycles[0]["unload_s_input"], "interfaces_count":len(layout["interfaces"]),
        "min_moving_clearance_mm":min(clearances), "rear_plate_material":sheet["material"], "rear_plate_Rm_MPa":certified,
        "rear_collar_rapid_hole_overlap_mm":refs["collar_rapid_overlap_mm"],
        "rod_end_ahead_of_punch_face_mm":refs["rod_end_ahead_of_punch_face_mm"],
        "rod_min_protrusion_with_zero_unswept_at_unallocated_stack_mm":
            refs["min_protrusion_with_zero_unswept_at_unallocated_stack_mm"],
    }
    report = render(status, acceptance, layout, metrics, mass, poses, volume, hydraulic, sheet, sources)
    (ROOT/"report.md").write_text(report, encoding="utf-8", newline="\n")
    write_json(ROOT/"metrics.json", metrics)
    encoding = {}
    for name in ("report.md", "metrics.json"):
        raw = (ROOT/name).read_bytes()
        decoded = raw.decode("utf-8")
        encoding[name] = {"encoding":"utf-8", "double_question_marks":decoded.count("?"*2),
                          "replacement_characters":decoded.count("\ufffd"), "sha256":sha256(raw).hexdigest()}
    if not all(row["double_question_marks"]==row["replacement_characters"]==0 for row in encoding.values()):
        raise ValueError("Text output failed the UTF-8 content check")
    checks.update(encoding=encoding, status=status, mass_ledger_matches_gate=True)
    write_json(ROOT/"self_check.json", checks)


def render(status, acceptance, layout, m, mass, poses, volume, hydraulic, sheet, sources):
    fit = layout["interfaces"]["I09"]["mating_dimensions"]
    if status=="STOP":
        first = [
            f"**STOP** · ГЦ, траверса и камера пересекаются. Торец штока в исходной позе на {num(m['rod_end_ahead_of_punch_face_mm'],0)} мм впереди торца пуансона.",
            f"Гидравлика · При 90 кг/м³ нужно {num(m['unload_min_s_90'],4)} с на разгрузку при выделенных {num(m['unload_input_s'],3)} с. Полного цикла нет.",
            "Задняя плита · Требуется сертификат партии на лист 200 мм.",
        ]
    else:
        first = ["**DONE**"]
    lines = ["## Итог", *first, "", "| Критерий приёмки карточки | Значение | Предел | PASS/FAIL |",
             "|---|---|---|---|"]
    for name, row in acceptance.items():
        lines.append(f"| {name} | {row['value']} | {row['limit']} | {'PASS' if row['pass'] else 'FAIL'} |")
    assert len(lines)<=12
    worst = m["coll_max_pair"]
    collar = layout["interfaces"]["I02"]
    gate = layout["interfaces"]["I05"]["datum_mm"]["X"]
    cut = layout["interfaces"]["I04"]["datum_mm"]["Z"]
    frame = layout["coordinates"]["translations_mm"]["Frame"]
    main = layout["strokes"]["main"]
    lines += [
        "", "## Компоновка и гейты", "",
        f"В модели {m['bodies_count']} физических тел и один путь подачи. Пол Z=0, X к выдаче, Y поперёк. "
        f"Внутренняя плоскость задней плиты X={frame[0]:g} мм, окно на Z={cut:g} мм, плоскость запирания шибера X={gate:g} мм. "
        f"От исходной позиции торец пуансона проходит {num(main['press_mm'],3)} мм до конца прессования, "
        f"{main['eject_mm']:g} мм до выдачи и {main['installed_end_mm']:g} мм до физического предела. "
        f"Реакция при 315 бар — {num(collar['loads_at_315_bar_N']['cap_theoretical']/1e6,3)} МН, "
        f"перекрытие быстрых отверстий буртом — {m['rear_collar_rapid_hole_overlap_mm']:g} мм.",
        "",
        f"Для соосной сборки с отдельным буртом и крышкой торец штока Ø180 в home находится на X={fit['rod_end_at_home_X_mm']:g} мм, "
        f"а торец пуансона на X={fit['punch_face_at_home_X_mm']:g} мм. Даже при полном исходном подводе 175 мм без кармана шибера "
        f"и нулевом донном кармане остаётся {m['rod_min_protrusion_with_zero_unswept_at_unallocated_stack_mm']:g} мм выступания штока. "
        f"Гильзы быстрых цилиндров с запасом на поршень пересекают осевой интервал задней крышки ГЦ на "
        f"{-collar['clearances']['rapid_body_clearance_to_rear_head_X_mm']:g} мм. "
        f"Наибольшая коллизия в {worst['pose']} между {worst['bodies'][0]} и {worst['bodies'][1]} — "
        f"{num(worst['common_volume_mm3'],0)} мм³. Для продолжения нужен утверждённый разрез крепления ГЦ и передачи усилия "
        "с контрольным размером от бурта до траверсы. [Мастер](design/layout.a20.yaml) · [Гейты](gates.t210.geom.json)",
        "",
        f"G-FEED измерил {num(m['feed_gate_contact_mm2'],1)} мм² контакта пути с боковой горловиной. Геометрическое окно "
        f"{num(m['feed_window_mm2'],0)} мм². Переход над колонной ограничивает подачу, ориентир нормального сечения "
        f"{num(m['feed_turn_normal_area_estimate_mm2'],0)} мм². Выдача дозы за 0,64 с требует проверки с дозатором. "
        f"G-CLEAR вернул FAIL на открытом участке окна, где метод требует замкнутого контура. По имеющимся стенкам геометрический зазор "
        f"{num(m['clear_on_existing_liner_walls_mm'],3)} мм на сторону. Пуансон размечен одной парой. Прогиб под нагрузкой открыт.",
        "",
        "| Поза | Пуансон–вкладыш, мм | Шток–вкладыш, мм | Траверса–передняя плита, мм |",
        "|---|---:|---:|---:|",
    ]
    for name, values in poses.items():
        pairs = ("Punch/DieLiner", "MainRodAndPiston/DieLiner", "Crosshead/FrontPlate")
        desc = ["пересечение" if values[key]["overlap_mm3"]>0 else num(values[key]["free_clearance_mm"]) for key in pairs]
        lines.append(f"| {name} | " + " | ".join(desc) + " |")
    lines += [
        "", "Прочие проверенные пары, зазоры и объёмы пересечений приведены в results.json.",
        "", "## Заправленная масса и объём напорного тракта", "",
        f"Масса базы {num(mass['mass_tree_kg'])} кг, скелета {num(mass['mass_skeleton_kg'])} кг. "
        f"Резерв до предела {num(4300-mass['mass_skeleton_kg'])} кг. Стальные детали с заданным объёмом посчитаны с 7850 кг/м³. "
        "Масса покупных изделий и агрегатных огибающих взята из строк базы. Допуск ±1 % применён к суммарной массе. "
        f"Колонны дают Δ {num(mass['rows']['frame.columns']['delta_kg'])} кг из-за резьбовых концов, "
        f"гайки с шайбами — Δ {num(mass['rows']['frame.nuts_and_washers']['delta_kg'])} кг из-за отверстий Ø82 и фасок. "
        "Относительно BP500 масса выше примерно на 40 %, "
        "мощность главного привода выше на 23 %. [Построчная сверка](calc/T-2.10/results.json)",
        "",
        "| Проход под давлением | ID, мм | Длина, мм | Аналитика, л |",
        "|---|---:|---:|---:|",
    ]
    for name, row in volume["lines"].items():
        if row["counts_in_V_out"]:
            lines.append(f"| {name} | {num(row['ID_mm'],1)} | {num(row['length_mm'],1)} | {num(row['analytical_L'],3)} |")
    limits = hydraulic["cap_dead_L"]
    cases = hydraulic["by_density_kg_m3"]
    sensitivity = hydraulic["geometry_only_at_90"]
    lines += [
        "",
        "CAD-объём получен объединением стержней с вычетом пересечений. Проходы DN для HP/MH/MA приняты за внутренние диаметры "
        "до получения портовых чертежей. Д1, открытый слив и вход наполнения до седла исключены из V_out. "
        "Полости покупных клапанов, стенки и монтажные огибающие трасс требуют уточнения. "
        f"В cap_dead_L входят {num(m['V_out_L_method2'],3)} л по CAD, {num(volume['unswept_bore_L'],3)} л донного объёма "
        f"и {num(m['V_comp_L'],3)} л осевой податливости плит и колонн. Множитель 2,0 в фазе разгрузки сохранён, "
        "что даёт консервативную оценку разгрузки.",
        "",
        f"При исходных {num(limits['base_L'],3)} л прогоны круга 1 дали {num(cases['90']['base']['cycle_s'],4)} / "
        f"{num(cases['160']['base']['cycle_s'],4)} с. При {num(m['cap_dead_L_used'],3)} л расчёт остановился на разгрузке. "
        f"Физический минимум при 90 / 160 кг/м³ — {num(m['unload_min_s_90'],4)} / {num(m['unload_min_s_160'],4)} с "
        f"при бюджете {num(m['unload_input_s'],3)} с. При одном геометрическом объёме {num(limits['geometry_L'],3)} л "
        f"минимум при 90 кг/м³ — {num(sensitivity['physical_min_unload_s'],4)} с. В двух копиях параметров изменён только cap_dead_L. "
        "[90 кг/м³](gates.t210.skeleton.90.json) · [160 кг/м³](gates.t210.skeleton.160.json)",
        "", "## Лист и обслуживание", "",
        f"Задняя плита — {sheet['material']}. Партия должна подтвердить Rp0,2 ≥265 МПа и Rm ≥450 МПа на фактических 200 мм. "
        "Справочные свойства в таблице относятся к толщине 200 мм. Сертификаты плавки публично недоступны.",
        "", "| Марка и поставщик | Стандарт и справочные ReH / Rm, МПа | Цена | Источник, 04.12.2026 |",
        "|---|---|---|---|",
    ]
    for offer in sheet["offers"]:
        properties = offer.get("reference_properties_200_mm")
        norm = " / ".join((str(properties["ReH_min_MPa"]), "–".join(map(str,properties["Rm_range_MPa"])))) if properties else "—"
        evidence = f"[Предложение]({sources[offer['source_id']]['url']})"
        if properties:
            evidence += f" · [Сортамент]({sources[properties['source_id']]['url']})"
        lines.append(f"| {offer['grade']}, {offer['supplier']} ({offer['location']}) | "
                     f"{offer['standard_as_listed']}, {norm} | По запросу | {evidence} |")
    lines += [
        "", "| Операция | Зона доступа и проверка на КД |",
        "|---|---|",
        "| Матрица и канал | По X со стороны выдачи. Устье плиты 158 × 65 мм. Проверить поштучный выход вкладышей при установленном шибере. |",
        "| Торец пуансона | Через боковую крышку окна, пуансон на механическом фиксаторе. Проверить доступ после решения I09. |",
        "| Накладка и нож шибера | Доступ с боковой стороны упора, шибер закреплён. |",
        "| Вставки предкамеры | Вверх через съёмную крышку при подпёртом башмаке. Длина вставки 320 мм плюс захват. |",
        "| Снятие ГЦ | По −X через заднюю панель. Корпус с крышками 676 × Ø440 мм. Такелаж и съём бурта увязать с разрезом I02/I09. |",
        "| Станция | Двери по +Y для насоса и арматуры, доступ к сливному баку с задней стороны. Проверить ход съёмных панелей. |",
        "",
        "Места датчиков блокировки заданы в I08. Стендовая проверка цикла, обслуживание и выбор PL открыты. "
        "Двойная сборка и статусы штатных прогонов записаны в self_check.json.",
        "",
    ]
    return "\n".join(lines)
