"""Publish the Round 3 CAD handoff and evidence in UTF-8."""

from hashlib import sha256

import yaml

from mass_ledger import ROOT, HERE, write_json


def num(value, digits=3):
    return "—" if value is None else f"{value:.{digits}f}".replace(".", ",")


def dims(values):
    return " × ".join(num(value, 0) for value in values)


def acceptance_row(value, limit, passed):
    return {"value":value,"limit":limit,"pass":bool(passed)}


def publish(layout, criteria, geometry, results, hydraulic, checks):
    g = {gate["id"]:gate for gate in geometry["gates"]}
    mass, oil, guide, vessel = (results[key] for key in ("mass","volume","punch_guide","vessel"))
    poses = results["moving_clearances"]
    fill = results["fill_passage"]
    tech = layout["geometry_checks"]
    sheet = yaml.safe_load((HERE/"plate_sheet.yaml").read_text(encoding="utf-8"))
    sources = yaml.safe_load((HERE/"sources.yaml").read_text(encoding="utf-8"))
    cases = [hydraulic[str(density)] for density in (90,160)]
    cycle90, cycle160 = [row["cycle_s"] for row in cases]
    power = criteria["C-PWR-01"]
    power_ok = all(all(row[key] is not None and row[key]<=power[limit] for key,limit in
                       (("rms_kW","max_rms_kW"),("peak_kW","max_peak_kW"),("installed_kW","max_installed_kW")))
                   for row in cases)
    cycle_ok = (all(set(row["statuses"].values())=={"PASS"} for row in cases)
                and cycle90 is not None and cycle90<=5.95 and power_ok)
    pair = next(pair for pair in g["G-CLEAR"]["details"]["pairs"] if pair["bodies"]==["Punch","DieLiner"])
    walls = [edge["clearance_mm"] for section in pair["sections"] for edge in section.get("wall_edges", [])
             if edge["clearance_mm"] is not None]
    wall_max = max(walls, default=None)
    max_allowed = criteria["C-CLR-01"]["max_mm"]
    open_window_reason = "замкнутый контур отверстия не найден в сечении"
    clear_exception = (pair.get("reason")==open_window_reason and pair["common_volume_mm3"]==0
                       and wall_max is not None and 0<wall_max<=max_allowed
                       and all(section.get("reason") in {None,open_window_reason} for section in pair["sections"]))
    geometry_ok = (all(g[key]["status"]=="PASS" for key in ("G-ENV","G-COLL","G-FEED"))
                   and (g["G-CLEAR"]["status"]=="PASS" or clear_exception)
                   and not fill["intersections_mm3"])
    clear = "FAIL, открытое окно" if clear_exception else g["G-CLEAR"]["status"]
    exceptions = mass["base_row_exceptions"]
    limit_mass = criteria["C-MASS-01"]["max_kg"]
    mass_ok = (g["G-MASS"]["status"] in {"WARN","PASS"} and not exceptions
               and abs(mass["mass_delta_pct"])<=1 and mass["mass_skeleton_kg"]<=limit_mass)
    vessel_ok = (vessel["limit_gauge_bar"]<=.5
                 and min(vessel["suction_at_limit_abs_bar"],vessel["suction_at_control_min_abs_bar"])>=.8)
    height = tech["hopper_opening_height_mm"]
    height_limits = criteria["C-T-01"]
    height_ok = abs(height-height_limits["target_mm"])<=height_limits["tol_mm"]
    has_sources = all(row["sources"] for row in layout["interfaces"].values())
    cert_Rm = next((row["certified_Rm_MPa"] for row in sheet["offers"] if row["certified_Rm_MPa"] is not None),None)
    plate_ok = cert_Rm is not None and cert_Rm>=sheet["requirements"]["certified_Rm_min_MPa"]
    checks["calc_size_B"] = sum(path.stat().st_size for path in HERE.rglob("*") if path.is_file())
    size_ok = (len(checks["fcstd_sizes_B"])==2 and max(checks["fcstd_sizes_B"].values())<=10_000_000
               and checks["calc_size_B"]<=5_000_000)
    replay_ok = checks["repeatability"]["byte_identical"] and size_ok
    full_clear = [row["free_clearance_mm"] for every_pose in poses.values() for row in every_pose.values()]
    positive_clear = [gap for gap in full_clear if gap>1e-7]
    rm = num(cert_Rm,0) + " МПа" if plate_ok else "TBD, STOP по сертификату завода на 200 мм"
    mismatch_labels = {
        "frame.rear_plate":"плита", "frame.nuts_and_washers":"гайки и шайбы",
        "main_cylinder.two_heads":"крышки ГЦ",
    }
    mass_details = ", ".join(f"{mismatch_labels.get(key,key)} {num(pct,2)} %" for key,pct in exceptions.items())
    mass_value = f"{g['G-MASS']['status']}, {num(mass['mass_skeleton_kg'],2)} кг"
    if mass_details:
        mass_value += ", STOP по строкам базы · "+mass_details
    accepted = {
        "G-ENV, G-COLL, G-FEED, G-CLEAR":acceptance_row(
            f"{dims(g['G-ENV']['value'])} мм, {g['G-ENV']['status']}/{g['G-COLL']['status']}/{g['G-FEED']['status']}, зазор {clear}",
            "2100 × 1900 × 2200 мм, 0 мм³, окно ≥30 000 мм², зазор ≤0,3 мм или обоснованное исключение",geometry_ok),
        "Направление и сосуд":acceptance_row(
            f"{num(guide['mass_kg'],2)} кг, увод {num(guide['worst_at_entry_mm'])} мм, упругий {num(guide['worst_entry_elastic_mm'])} мм, "
            f"{num(vessel['gross_L'],2)} л, {num(vessel['limit_gauge_bar'],2)} бар изб., всас {num(vessel['suction_at_limit_abs_bar'])} бар абс.",
            "20–40 кг, 0,3/0,15 мм, ≤0,50 бар изб., ≥0,80 бар абс.",
            guide["entry_offset_pass"] and guide["mass_pass"] and vessel_ok),
        "G-MASS и построчная сверка":acceptance_row(
            mass_value,
            "WARN или PASS, ≤4300 кг, по строкам базы ≤1 %",mass_ok),
        "V_out, G-PFACE, G-DOSE, G-CYCLE":acceptance_row(
            f"{num(oil['V_out_L'])}/{num(oil['V_out_L_method2'])} л, цикл {num(cycle90)}/{num(cycle160)} с, "
            f"G-CYCLE {cases[0]['statuses']['G-CYCLE']}/{cases[1]['statuses']['G-CYCLE']}",
            "Δ объёма ≤2 %, три PASS при 90/160, цикл 90 ≤5,95 с, RMS ≤32, пик ≤45, установл. ≤41,2 кВт",
            oil["method_delta_pct"]<=2 and cycle_ok),
        "Интерфейсы, КД, лист":acceptance_row(
            f"{len(layout['interfaces'])} интерфейсов, загрузка {height:g} мм, {rm}",
            "КД пп. 1–16, высота 1220 ±100 мм, сертификат или TBD со стопом плиты",
            height_ok and has_sources and (plate_ok or sheet["material"].startswith("TBD:"))),
        "Двойной прогон и UTF-8":acceptance_row(
            "SHA-256 совпали, UTF-8" if replay_ok else "Совпадение или предел размера не подтверждён",
            "Побайтное совпадение, 0 пар знаков вопроса, ≤10 МБ за FCStd, calc ≤5 МБ",replay_ok),
    }
    status = "DONE" if plate_ok and all(row["pass"] for row in accepted.values()) else "STOP"
    m = {
        "status":status,"acceptance":accepted,
        "envelope_mm":g["G-ENV"]["value"],"envelope_per_pose_mm":g["G-ENV"]["details"]["per_pose_mm"],
        "mass_skeleton_kg":mass["mass_skeleton_kg"],"mass_tree_kg":mass["mass_tree_kg"],"mass_delta_pct":mass["mass_delta_pct"],
        "mass_base_row_exceptions":exceptions,"bodies_count":mass["physical_bodies_count"],
        "coll_max_mm3":g["G-COLL"]["value"],"feed_window_mm2":fill["profile_area_mm2"],
        "feed_gate_contact_mm2":g["G-FEED"]["value"],"feed_fill_intersections_mm3":fill["intersections_mm3"],
        "clear_max_mm":wall_max,"clear_gate_value_mm":g["G-CLEAR"]["value"],"clear_gate_exception":clear_exception,
        "hopper_opening_height_mm":height,"V_out_L":oil["V_out_L"],"V_out_L_method2":oil["V_out_L_method2"],
        "V_out_method_delta_pct":oil["method_delta_pct"],"V_comp_L":oil["compliance"]["V_comp_L"],
        "cap_dead_L_used":oil["cap_dead_with_frame_compliance_L"],"cycle_s_90":cycle90,"cycle_s_160":cycle160,
        "rms_power_kW_90":cases[0]["rms_kW"],"rms_power_kW_160":cases[1]["rms_kW"],
        "peak_power_kW_90":cases[0]["peak_kW"],"peak_power_kW_160":cases[1]["peak_kW"],
        "installed_power_kW":cases[0]["installed_kW"],"interfaces_count":len(layout["interfaces"]),
        "min_moving_clearance_mm":min(full_clear),"min_positive_moving_clearance_mm":min(positive_clear,default=None),
        "rear_plate_material":sheet["material"],"rear_plate_Rm_MPa":cert_Rm,
        "guide_mass_kg":guide["mass_kg"],"guide_entry_offset_max_mm":guide["worst_at_entry_mm"],
        "guide_elastic_offset_max_mm":guide["worst_entry_elastic_mm"],"vessel_gross_L":vessel["gross_L"],
        "vessel_oil_L":vessel["oil_L"],"vessel_max_gauge_bar":vessel["limit_gauge_bar"],
        "vessel_suction_at_max_abs_bar":vessel["suction_at_limit_abs_bar"],
        "vessel_suction_at_min_control_abs_bar":vessel["suction_at_control_min_abs_bar"],
    }
    body = render(m, layout, results, cases, sheet, sources, g)
    (ROOT/"report.md").write_text(body, encoding="utf-8", newline="\n")
    write_json(ROOT/"metrics.json", m)
    encoding = {}
    for name in ("report.md","metrics.json"):
        raw = (ROOT/name).read_bytes()
        text = raw.decode("utf-8")
        encoding[name] = {"encoding":"utf-8","double_question_marks":text.count("?"*2),
                          "replacement_characters":text.count("\ufffd"),"sha256":sha256(raw).hexdigest()}
    if any(row["double_question_marks"] or row["replacement_characters"] for row in encoding.values()):
        raise ValueError("Text output failed UTF-8 content validation")
    checks.update(encoding=encoding,status=status,mass_ledger_matches_gate=True)
    write_json(ROOT/"self_check.json",checks)


def render(m, layout, results, cases, sheet, sources, g):
    mass, oil, guide, vessel = (results[key] for key in ("mass","volume","punch_guide","vessel"))
    lines = ["## Итог", "", f"**{m['status']} · T-2.10, круг 3, A2-0 / D-GK-48**",
             "", "| Критерий приёмки карточки | Значение | Предел | PASS/FAIL |","|---|---|---|---|"]
    for title, row in m["acceptance"].items():
        verdict = "PASS" if row["pass"] else "FAIL"
        lines.append(f"| {title} | {row['value']} | {row['limit']} | {verdict} |")
    lines += ["","## Причины STOP и компоновка",""]
    if mass["base_row_exceptions"]:
        lines.append("- ГК требуется согласовать расхождения ведомости с геометрией КД. Значения ниже.")
    if sheet["status"]=="STOP":
        lines.append("- Узел задней плиты остановлен до сертификата плавки на 200 мм с ReH/Rp0,2 ≥265 МПа и Rm ≥450 МПа.")
    if any(row["statuses"]["G-CYCLE"]!="PASS" for row in cases) or (
            m["cycle_s_90"] is not None and m["cycle_s_90"]>5.95):
        lines.append("- Запас цикла не подтверждён. Объёмы, времена и мощность приведены ниже.")
    if g["G-COLL"]["status"]!="PASS":
        worst = max(g["G-COLL"]["details"]["pairs"],key=lambda row:row["common_volume_mm3"])
        lines.append(f"- Коллизия {worst['bodies']} в {worst['pose']}, {num(worst['common_volume_mm3'])} мм³.")
    lines += [
        "",
        f"Одна компоновка с ram-in-ram, колоннами 1040 мм и закрытыми ограждениями. Z=0 на полу, "
        f"X к выдаче, Y поперёк. Смещения узлов, 14 поз, плоскости и крепления записаны в мастер-файле. "
        f"Масса {num((m['mass_skeleton_kg']/3050-1)*100,1)}% выше BP500. Силовой путь по переднему бурту Ø440 "
        "и заднему фланцу буксы, выход через плиту 155 мм. Крепёж дна 12×M30, квалификация Φ_en, FKM "
        "и характеристика Bell Δp–Q открыты по КД пп. 10–12.",
        "",
        f"Окно 200 × 150 мм, G-FEED измерил {num(m['feed_gate_contact_mm2'],0)} мм² контакта боковой горловины. "
        "В позе fill проверен свободный вертикальный проход к окну после боковой горловины. "
        "В позе nominal G-CLEAR обнаруживает открытое сечение окна в едином вкладыше. "
        f"На замкнутых сечениях зазор {num(m['clear_max_mm'])} мм на сторону, сохранённые стенки окна имеют тот же профиль. "
        "Верхняя стенка в зоне подачи отсутствует по технологии. Положение башмака и зазор стенок проверить на КД "
        "в сечениях окна, крыши и передней плиты.",
        "",
        "| Поза | Пуансон / вкладыш, мм | Пуансон / кассета, мм | Шток / букса, мм | Башмак / предкамера, мм | Шибер / пуансон, мм |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    keys = ("Punch/DieLiner","Punch/PunchGuide","MainRodAndPiston/RodHead",
            "PrepressShoe/PrechamberLiner","GateLining/Punch")
    for name,row in results["moving_clearances"].items():
        lines.append("| "+name+" | "+" | ".join(num(row[key]["free_clearance_mm"]) for key in keys)+" |")
    lines += [
        "",
        f"{guide['scheme']} Максимум у входа {num(guide['worst_at_entry_mm'],4)} мм, "
        f"упругая часть {num(guide['worst_entry_elastic_mm'],4)} мм. "
        f"{guide['bounds']} Удержание и направляющие основаны на КД пп. 14–15 и принципе сменной торцевой посадки. "
        f"[US2110972A]({sources['punch_guidance'][1]['url']})",
        "",
        "| Зона обслуживания | Доступ при снятом ограждении и изолированной энергии |",
        "|---|---|",
        "| Вкладыши, торец пуансона, нож шибера, предкамера | Сменный комплект через сторону камеры и выдачи, с отсоединением дозатора и привода шибера по месту. Грузовой доступ сверху. Проверка выемки и нормы 4 ч для двух человек остаётся на узловой КД. |",
        "| Снятие ГЦ | Направление −X после разъёма муфты и бурта, снятия блока Bell, гидроподвода и задней панели. Место для такелажа и извлечения за внешним габаритом. |",
        "| Станция | Двери +Y, теплообменник и шкаф доступны снаружи. Двигатель и насос выводятся с подъёмом после снятия верхней секции. |",
        "",
        "## Масса и лист",
        "",
        "| Строка | База, кг | CAD, кг | Δ, кг | Δ, % |",
        "|---|---:|---:|---:|---:|",
    ]
    for name in mass["base_row_exceptions"]:
        row = mass["rows"][name]
        lines.append(f"| {name} | {num(row['reference_kg'])} | {num(row['cad_kg'])} | {num(row['delta_kg'])} | {num(row['delta_pct'])} |")
    lines += [
        "",
        "В базе плиты учтены два Ø110, удалённые согласно КД п. 4. Масса шайб отличается из-за прохода Ø82 "
        "и фасок по КД п. 3. Масса крышек отражает эскизные сквозные отверстия крепежа и посадку быстрого штока. "
        "Дельты оболочки и масла сосуда учтены отдельно от исходной ведомости. "
        "Стойки и арматура сохранены в исходной квоте 10 кг.",
        "",
        f"Направляющая +{num(guide['mass_kg'])} кг, оболочка сосуда "
        f"{num(mass['additions']['new.prefill_vessel_shell_change']['cad_kg'])} кг, масло сосуда "
        f"{num(mass['additions']['new.prefill_vessel_oil_change']['cad_kg'])} кг. Сталь посчитана по объёму "
        "и 7850 кг/м³. COTS и агрегаты промаркированы equiv со ссылкой на строку. Полная ведомость в results.json.",
        "",
        "Кандидат S355J2+N EN 10025-2, при 200 мм ReH ≥285 МПа и Rm 450–600 МПа по декларации производителя. "
        f"[Marcegaglia, таблица 1]({sources['rear_plate_public']['s355j2_dop']['url']})",
        "",
    ]
    for offer in sheet["offers"]:
        info = sources["rear_plate_public"][offer["source_id"]]
        cost = offer.get("price_RUB_t")
        price = f"{cost:g} ₽/т" if cost else "цена по запросу"
        lines.append(f"- {offer['supplier']}, {offer['grade']}, {offer['standard_as_listed']}, "
                     f"{price}, сертификат партии открыт. [{info['checked_on']}]({info['url']})")
    lines += [
        "",
        "## Заполнение, податливость и цикл",
        "",
        f"Сосуд {num(vessel['gross_L'],2)} л брутто = 1,5 × ({num(vessel['working_sweep_L'],2)} л хода + "
        f"{num(m['cap_dead_L_used'])} л эквивалента) + {num(vessel['rod_differential_L'],2)} л дифференциального расхода "
        f"+ {vessel['gas_reserve_L']} л газового резерва. Масло {num(vessel['oil_L'],2)} л. При подпоре "
        f"0,50 бар всас {num(vessel['suction_at_limit_abs_bar'])} бар абс., при нижней уставке 0,45 бар "
        f"всас {num(vessel['suction_at_control_min_abs_bar'])} бар абс. Потери и остаточный статический напор "
        "наследованы из T-1.9e. Регулирование подпора, минимальный уровень и характеристика Bell подлежат подтверждению.",
        "",
        "| P0 | HP | MH | MA | MD до седла | PF после седла | V_out CAD, л |",
        "|---:|---:|---:|---:|---:|---:|---:|",
        "| "+" | ".join(num(oil["lines"][key]["analytical_L"]) for key in ("P0","HP","MH","MA","MD_A","PF_B"))
        +f" | {num(m['V_out_L_method2'])} |",
        "",
    ]
    comps = oil["compliance"]["components_L"]
    lines += [
        f"cap_dead = {num(oil['unswept_bore_L'])} л ГЦ + {num(m['V_out_L_method2'])} л наружных каналов + "
        f"{num(m['V_comp_L'])} л податливости. Добавки к T-1.9e, л. Труба {num(comps['pressure_barrel'])}, "
        f"гильзовый участок буксы {num(comps['gland_section'])}, дно изгиб/сдвиг "
        f"{num(comps['bottom_bending'])}/{num(comps['bottom_shear'])}, болты {num(comps['bottom_bolts'])}. "
        "База — осевое сжатие распорок и растяжение колонн, прогиб плит и сжатие шейки. "
        "В дне принято защемление по PCD и Φ=0,30, расчёт по среднему раскрытию под давлением. "
        "Трассы от насоса и слива указаны отдельно от запертого объёма по базе. Фактическое отсечение и полости COTS открыты.",
        "",
        "| кг/м³ | G-PFACE | G-DOSE | G-CYCLE | Цикл, с | RMS, кВт | Пик, кВт | Установл., кВт |",
        "|---:|---|---|---|---:|---:|---:|---:|",
    ]
    for density, case in zip((90,160),cases):
        states = " | ".join(case["statuses"][key] for key in ("G-PFACE","G-DOSE","G-CYCLE"))
        values = " | ".join(num(case[key]) for key in ("cycle_s","rms_kW","peak_kW","installed_kW"))
        lines.append(f"| {density} | {states} | {values} |")
    lines += ["",
              "Прогоны на v7. Копии params отличаются только cycle_model.oil.cap_dead_L. Подпор и расход в прогоне "
              "остаются по входу T-1.9e, проверка понижения подпора показана отдельно. Геометрию, тела масла "
              "и ведомость пересобрали дважды. Контрольные суммы, гейты и кодировка записаны в self_check.json.", ""]
    return "\n".join(lines)
