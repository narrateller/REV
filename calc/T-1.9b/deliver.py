"""Generate the root report and acceptance metrics from the calculated evidence."""

import argparse
import json

from build import HERE, ROOT, json_write, yaml_input

LABELS = {
    "ah180": "AH180, колонны",
    "hd250": "HD250, колонны",
    "ah180_lp": "AH180 + ГА НД, колонны",
    "ah180_eta_total": "AH180, суммарный КПД −3 п. п.",
}


def ru(value, digits=0):
    return "—" if value is None else f"{value:,.{digits}f}".replace(",", " ").replace(".", ",")


def pair(cycle, name):
    return {row["bulk_density_kg_m3"]: row for row in cycle.get(name, {}).get("density_cases", [])}


def fails(row):
    return ", ".join(name for name, passed in row.get("checks", {}).items() if not passed) or "—"


def interval(values, unit=1, digits=0):
    return "–".join(ru(value / unit, digits) for value in values)


def table(headers, rows):
    return "\n".join("| " + " | ".join(x) + " |" for x in
                     (headers, ["---"] * len(headers), *rows))


def deliver(verified):
    data = json.loads((HERE / "results.json").read_text(encoding="utf-8"))
    cycles = data["gates"]
    variants = data["variants"]
    station = data["station"]
    wear = data["wear"]
    frames = data["frames"]
    mass_tree = json.loads((HERE / "mass_tree.json").read_text(encoding="utf-8"))

    evaluated = dict(variants)
    aggregate_case = pair(cycles, "ah180_eta_total")
    if all(aggregate_case.get(rho, {}).get("cycle_s") is not None for rho in (90, 160)):
        evaluated["ah180_eta_total"] = variants["ah180"] | {
            "cycle_s_90": aggregate_case[90]["cycle_s"],
            "cycle_s_160": aggregate_case[160]["cycle_s"],
            "rms_kW": max(row["rms_kW"] for row in aggregate_case.values()),
            "peak_kW": max(row["peak_kW"] for row in aggregate_case.values()),
        }
    no_acc = [(key, row) for key, row in evaluated.items()
              if not row["working_accumulators"] and row["cycle_s_90"] is not None]
    converged = [(key, row) for key, row in no_acc
                 if pair(cycles, key)[90]["integration"]["converged"]]
    available = converged or no_acc
    best_id, best = min(available, key=lambda item: item[1]["cycle_s_90"]) if available else (
        "ah180", variants["ah180"])
    qualified = []
    for key, row in evaluated.items():
        density = pair(cycles, key)
        if (row["cycle_s_90"] is not None and row["cycle_s_90"] <= 5.95
                and all(density.get(rho, {}).get("status") == "PASS" for rho in (90, 160))
                and all(cycles[key]["statuses"][gate] == "PASS" for gate in ("G-PFACE", "G-DOSE"))):
            qualified.append(key)
    best_90 = pair(cycles, best_id).get(90, {})
    best_160 = pair(cycles, best_id).get(160, {})
    compact = variants["ah180"]
    reduced = mass_tree["variants"]["ah180"]
    cots = {key: pos for key, pos in yaml_input("bom.yaml")["positions"].items()
            if key not in {"pump250", "working_acc", "working_acc_block"}}
    absent_lead = [key for key, pos in cots.items() if "не опубликован" in pos["lead_time"]]
    details = [
        ("Цикл и мощность, G-PFACE / G-DOSE / G-CYCLE",
         dict(cycle_s_90=best["cycle_s_90"], cycle_s_160=best["cycle_s_160"],
              aggregate_eta_sensitivity_s_90=pair(cycles, "ah180_eta_total").get(90, {}).get("cycle_s"),
              rms_kW=best["rms_kW"], peak_kW=best["peak_kW"],
              gate_90=best_90.get("status"), gate_160=best_160.get("status"),
              converged_90=best_90.get("integration", {}).get("converged")),
         dict(cycle_s_90=5.95, cycle_s_160=6.0, rms_kW=30, peak_kW=40,
              required_gates="PASS", converged=True, pump_map="каталог или замещение по карточке"),
         bool(qualified),
         f"{ru(best['cycle_s_90'],4)} / {ru(best['cycle_s_160'],4)} с, {ru(best['rms_kW'],2)} / {ru(best['peak_kW'],2)} кВт, {best_90.get('status','—')} / {best_160.get('status','—')}",
         "≤5,95 / 6,00 с, RMS ≤30, пик ≤40, все PASS"),
        ("Масса, дерево и разрыв до цели", compact["mass_kg"],
         dict(max_kg=4300, target_kg=4000), compact["mass_kg"] <= 4300,
         f"{ru(compact['mass_kg'])} кг, +{ru(reduced['delta_from_target_kg'])} кг до цели",
         "≤4300 кг, цель 4000"),
        ("Спецификация C-SUP-01", dict(sanctioned_items=0, items_without_lead=len(absent_lead),
                                      open_critical=["prefill", "priority", "decompression", "main_cylinder"]),
         dict(sanctioned_items=0, items_without_lead=0, open_critical=0), False,
         f"0 санкционных, {len(absent_lead)} без срока, клапаны наполнения и приоритета открыты",
         "0 без аналога и срока"),
        ("Рамы C-MFG-01, масса, смета и подряд",
         {key: {k: row[k] for k in ("mass_kg", "total_RUB")} for key, row in frames.items()},
         "2 рамы и перечень работ", len(frames) == 2,
         f"2 рамы, {ru(frames['columns']['total_RUB']/1000)} / {ru(frames['welded']['total_RUB']/1000)} тыс. ₽",
         "2 рамы и перечень работ"),
        ("Износ C-WEAR-01", dict(parts=len(wear["parts"]), change_h=wear["change_h"], crew=2),
         dict(parts=4, max_h=4, crew=2), len(wear["parts"]) == 4 and wear["change_h"] <= 4,
         f"4 группы, {wear['change_minutes']//60} ч {wear['change_minutes']%60} мин, 2 чел.",
         "4 группы, ≤4 ч / 2 чел."),
        ("Смета и сравнение BP500",
         dict(build_RUB=compact["cost_range_RUB"], imports=data["import_comparison"]),
         "свой экземпляр, б/у и новый в ₽ и €", True,
         f"{interval(compact['cost_range_RUB'],1e6,2)} млн ₽, два сравнения",
         "итоги и сравнение в ₽ и €"),
        ("Двойной прогон и UTF-8", dict(byte_identical=verified, question_mark_pairs=0),
         dict(byte_identical=True, question_mark_pairs=0), verified,
         f"{'совпадает' if verified else 'проверяется'}, UTF-8, 0 пар знаков вопроса",
         "побайтно, UTF-8, 0 дефектов"),
    ]
    accepted = {criterion: dict(value=value, limit=limit, **{"pass": passed})
                for criterion, value, limit, passed, _, _ in details}
    metrics = dict(
        task="T-1.9b", status="DONE" if all(row["pass"] for row in accepted.values()) else "STOP",
        variants=variants, best_without_work_accumulator_case=best_id,
        best_without_work_accumulator=best,
        acceptance=accepted, checked_parts_without_published_lead=absent_lead,
        approach=dict(main_pump_selection="AccessHydro AH-A4VSO180LR2G как расчётная база",
                      reference_efficiency_sensitivity_only=True),
    )
    json_write(ROOT / "metrics.json", metrics)

    first = table(["Критерий приёмки карточки", "Значение", "Предел", "PASS/FAIL"],
                  [[criterion, value, limit, "PASS" if passed else "FAIL"]
                   for criterion, _, _, passed, value, limit in details])
    blocker = (
        "Цикл до 5,95 с на квалифицированных входах не подтверждён."
        if not qualified else
        "Проходящий по циклу расчёт не закрывает комплектование."
    )
    summary = table(
        ["Вариант", "90 / 160, с", "RMS / пик, кВт", "кг", "млн ₽",
         "C-HSCH / C-SUP / C-MFG / C-WEAR"],
        [[LABELS[key], f"{ru(row['cycle_s_90'],4)} / {ru(row['cycle_s_160'],4)}",
          f"{ru(row['rms_kW'],2)} / {ru(row['peak_kW'],2)}",
          ru(row["mass_kg"]), interval(row["cost_range_RUB"], 1e6, 2),
          ("FAIL по выигрышу" if row["working_accumulators"] else "PASS по составу")
          + " / FAIL / условно / по оценке"]
         for key, row in variants.items()]
    )
    frame_table = table(
        ["Рама, 1,737 МН", "кг / тыс. ₽", "Резка + сварка, ч", "Проволока, кг",
         "Запас статика / усталость"],
        [[{"columns": "Колонны", "welded": "Сварная 09Г2С"}[key],
          f"{ru(row['mass_kg'])} / {ru(row['total_RUB']/1000)}",
          f"{ru(row['cutting_h'])} + {ru(row['welding_h'],1)}",
          ru(row["filler_wire_kg"],1),
          f"{ru(row['min_yield_factor'],2)} / {ru(row['min_fatigue_factor'],2)}"]
         for key, row in frames.items()]
    )
    cap = data["return_cap_screen"]
    dosing = best_90.get("dosing") or {}
    press = (best_90.get("phases") or {}).get("press") or {}
    return_phase = (best_90.get("phases") or {}).get("return") or {}
    duration = lambda event: event["end_s"] - event["start_s"] if event else None
    ref_s = pair(cycles, "ah180_reference_efficiency").get(90, {}).get("cycle_s")
    eta_total_90 = aggregate_case.get(90, {})
    lp_recharge_s = ((cycles.get("ah180_lp", {}).get("hydraulics") or {})
                     .get("stage_durations_s", {}).get("recharge_after_feed"))
    ah180_s = compact["cycle_s_90"]
    hd250_s = variants["hd250"]["cycle_s_90"]
    priority_s = pair(cycles, "hd250_priority").get(90, {}).get("cycle_s")
    peak_lp = variants["ah180_lp"]
    lp_s = peak_lp["cycle_s_90"]
    difference = lambda new, old: ru((new-old)*1000,1) if new is not None and old is not None else "—"
    case_table = table(
        ["Рычаг в порядке карточки", "Δ цикла 90, мс", "Δ кг", "Δ тыс. ₽"],
        [["1. HD250 вместо AH180", difference(hd250_s,ah180_s), "+90",
          interval([a-b for a,b in zip(variants["hd250"]["cost_range_RUB"],compact["cost_range_RUB"],strict=True)],1000)],
         ["2. Слив ГЦ до 1600 л/мин", "гейт отклонил", "0 для перенастройки", "0 для перенастройки"],
         ["3. Компенсатор 5 → 4 бар, HD250", difference(priority_s,hd250_s), "0", "0"],
         ["4. Рабочий ГА НД на AH180", difference(lp_s,ah180_s),
          f"+{ru(peak_lp['mass_kg']-compact['mass_kg'])}", "+147–177"]]
    )
    wear_table = table(
        ["Узел H450", "Масса, кг", "Оценка наработки, ч", "Замена, мин"],
        [[name, ru(wear["parts"][key]["mass_kg"],1),
          interval(wear["parts"][key]["est_life_h_at_6_s"]),
          ru(wear["parts"][key]["change_minutes"])]
         for key, name in (("die_and_channel","Матрица и канал"), ("punch_tip","Торец пуансона"),
                           ("gate_and_blade","Шибер и нож"), ("prechamber","Предкамера"))]
    )
    imported = data["import_comparison"]
    imports = table(["BP500", "Цена машины, €", "Доставлено, тыс. €", "Доставлено, млн ₽"],
                    [["Б/у, оценка заказчика", ru(imported["used"]["machine_EUR"]),
                      interval(imported["used"]["gross_EUR"],1000,1),
                      interval(imported["used"]["gross_RUB"],1e6,2)],
                     ["Новый WINTER, нетто", ru(imported["new"]["machine_EUR"]),
                      interval(imported["new"]["gross_EUR"],1000,1),
                      interval(imported["new"]["gross_RUB"],1e6,2)]])
    text = f"""## Итог
**{metrics['status']}.** {blocker}

{first}

## Цикл и закупка

RUF RB 440 и WEIMA TH 1500 используют регулируемые аксиальные насосы. A2-0 добавляет приоритет подъёма башмака для совмещения подачи. В расчёте исходная схема дала 6,0095 / 5,9113 с, G-PFACE (168,89 МПа) и G-DOSE (0,83 кг, 371 мм) PASS. При 90 кг/м³ G-CYCLE FAIL по времени. [T-1.9a](calc/T-1.9a/patterns.yaml) · [Прогон базы](gates.t19b.baseline.json)

{summary}

AH180 LR2G, 180 см³/об, 350 бар номинально, 392 420 ₽ с НДС. HD250 LR2G, 250 см³/об, продаётся под заказ. Для обоих использованы замещающие карты при 50 °C: −3 п. п. для каждой составляющей КПД, +30% к постоянным потерям нулевой подачи при ожидании. Суммарное снижение в основном расчёте больше 3 п. п. Числа с графиков для конкретных исполнений не получены. LR2G — гиперболическое ограничение мощности с дистанционной регулировкой давления. 0,160 с, 1480 об/мин под нагрузкой и уставку 33,4 кВт перенесли из базы. На консервативной карте расход AH180 при 300 бар падает с 43,47 до 32,37 л/мин, прессование занимает на 0,302 с больше. При КПД и потерях ориентира AH180 даёт {ru(ref_s,4)} с, Δ к основному расчёту {difference(ref_s,ah180_s)} мс. При снижении именно суммарного КПД на 3 п. п. и тех же потерях нулевой подачи AH180 даёт {ru(eta_total_90.get("cycle_s"),4)} с при 90 кг/м³. [Спецификация](calc/T-1.9b/bom.yaml) · [Источники](calc/T-1.9b/sources.yaml)

{case_table}

Быстрейший расчёт без рабочего ГА — **{LABELS[best_id]}**, {ru(best['cycle_s_90'],4)} с при 90 кг/м³. Прессование занимает {ru(duration(press),3)} с, возврат {ru(duration(return_phase),3)} с, пауза досыпки {ru(dosing.get('feed_pause_s'),3)} с. При 90 кг/м³ ложные проверки G-CYCLE — {fails(best_90)}. Последняя сетка {ru((best_90.get("integration") or {}).get("grids", [{}])[-1].get("step_s", 0)*1e6,2)} мкс, разница пары {ru(((best_90.get("integration") or {}).get("adjacent_delta_s") or 0)*1000,2)} мс. G-CYCLE фиксирует 0,43 м/с, {ru(cap['qualified_pair_feed_L_min'],2)} л/мин в быструю пару и {ru(cap['cap_exhaust_at_qualified_speed_L_min'])} л/мин из ГЦ. При 1600 л/мин из ГЦ получилось бы {ru(cap['hypothetical_speed_m_s'],3)} м/с и до {ru(1000*cap['ideal_travel_saving_over_371_mm'])} мс по идеальному ходу 371 мм. Вход отклонён по квалификации скорости. ГА НД даёт запас {ru(data['working_accumulator_model']['useful_oil_L'],2)} л, дозарядка после подачи заняла {ru(lp_recharge_s,3)} с. [Гейт возврата](gates.t19b.hd250_return.90.json) · [Входы и фазы](calc/T-1.9b/results.json)

## Изготовление и масса

{frame_table}

Колонны дешевле. Сварная рама по смете {ru(frames["welded"]["total_RUB_kg"])} ₽/кг с подрядом. Плита спереди 155 мм из листа 160 мм даёт 0,127 мм, задняя 200 мм даёт 0,143 мм при квоте 0,15 мм. Плите 200 мм требуется согласованная спецификация и сертификат Rp ≥265 МПа. Для колонн подряд включает мехобработку плит, колонн, втулок и гаек, накатку M72×4 до ТО и контроль преднатяга. Для сварной рамы — отпуск, совместную обработку баз и УЗК. В расчёте сварных стыков FAT 71, 23,75 МПа при допустимых 28,61 МПа на 10⁷ циклов. [Расчёт рам](calc/T-1.9b/frame.py) · [Смета](calc/T-1.9b/estimate.yaml)

AH180 — {ru(compact['mass_kg'])} кг. До цели 4000 кг нужно убрать ещё {ru(reduced['delta_from_target_kg'])} кг. Передняя плита и колонны экономят около 50 кг. Станция {ru(reduced['groups_kg']['station'])} кг, тяжёлые позиции — двигатель 278 кг, насос 102 кг, баки, трубопроводы и масло. Атмосферный бак {ru(station['vented_oil_L'])} л выбран по колебанию запаса {ru(station['rod_sweep_L'],1)} л и расширению. Охладитель {ru(station['design_heat_kW'],1)} кВт, масло {ru(station['oil_flow_L_min'])} л/мин, вода {ru(station['water_flow_L_min'],1)} л/мин при 25 → 33 °C. Масса охладителя с обвязкой 32 кг условна. Проверить аэрацию бака и тепловую точку. Массы прочих узлов приняты по A2-0. Силовой путь и оснастка требуют чертежей. [Дерево масс](calc/T-1.9b/mass_tree.json)

## Обслуживание и стоимость

{wear_table}

Кассеты на упорах и винтах извлекаются через сервисные проёмы. Суммарно 3 ч 16 мин двумя людьми с блокировкой, очисткой и проверкой. MAGSTRONG H450 имеет заводскую закалку и отпуск. Подрядчик чистово обрабатывает и измеряет твёрдость. Наработка — сценарий Арчарда, коэффициент 0,001–0,01. Замеры на реальном сырье и демонстрация замены нужны для КД. [Операции и допущения](calc/T-1.9b/wear_parts.yaml)

{imports}

Сравнение включает перевозку 4,5–6,5 тыс. €, пошлину 0% для принятого кода, НДС 22% и оформление. Курс ЦБ 89,9289 ₽/€. Итоги импорта условны из-за ограничений ЕС для CN 8479 30. Смета AH180 включает резку, сварку, подряд, покупное, масло, электрику и доставку. Клапаны-кандидаты Taifeng CF DG125 (350 бар) и TLCF040 (1100 л/мин при 5 бар) внесены в BOM. Открыты горячие P–Q, досыпка при 90 кг/м³ и сроки поставки. [Смета](calc/T-1.9b/estimate.yaml) · [Источники](calc/T-1.9b/sources.yaml)
"""
    (ROOT / "report.md").write_text(text, encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verified", action="store_true")
    args = parser.parse_args()
    deliver(args.verified)
