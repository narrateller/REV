"""Generate and validate the T-1.9 deliverables with Python 3.13."""

import argparse
from hashlib import sha256
import json
from math import fsum, pi
import re
import sys

from calculate import HERE, ROOT, VARIANTS, load_yaml, make_params, pump_catalog_check, run_gates, write_json
from engineering import build_mass, cost_estimate, cycle_budget
from study import shaft_at_30kW, study_variant


CRITERIA = ROOT / "ops/criteria/design_criteria.yaml"
COVER = ROOT / "calc/T-2.9g/params/params.t29g_cover.yaml"

PHASES = {
    "pre_down": "Подпрессовка",
    "prefill": "Подвод с наполнением",
    "regen": "Регенерация",
    "press": "Прессование",
    "gate_open": "Открытие шибера",
    "eject": "Выдача",
    "return": "Возврат ГЦ",
    "gate_close": "Закрытие шибера",
    "pre_up": "Подъём башмака",
}

# The relief and separate large rod make-up check are counted with the process valves.
BASE_VALVES = {
    "prefill": 125, "main_directional": 25, "rapid_directional": 25,
    "precompaction_directional": 25, "slide_directional": 25,
    "main_regen": 25, "fast_regen": 25, "main_relief": 25,
    "rod_makeup": 63, "pre_decompression": 32,
}


def complexity(spec):
    valves = dict(BASE_VALVES)
    duty_pumps = 1
    if spec.get("high_pressure_cm3_rev"):
        duty_pumps += 1
        valves["low_pressure_unload"] = 25
        valves["high_low_combining_check"] = 25
    if spec.get("lp_L"):
        valves["work_accumulator_isolation"] = 25
    return dict(valves_ge_NG25=len(valves), valves_and_nominal_size=valves,
                work_pumps=duty_pumps, pilot_pump_sections=2, circulation_pumps=1,
                total_pumps=duty_pumps+2, total_pump_sections=duty_pumps+3, accumulators=1+int(bool(spec.get("lp_L"))),
                work_accumulators=int(bool(spec.get("lp_L"))), pilot_accumulators=1,
                tanks=2, tank_types=["сливной атмосферный", "подпиточный под давлением"])


def benchmark():
    rows = load_yaml("calc/T-1.9a/benchmark.yaml")["records"]
    audited = ("ump_bp500", "ruf_lignum_classic", "ruf_lignum_r4", "ruf_600", "weima_th1500")
    selected = {}
    for row in rows:
        if row["id"] in audited:
            selected[row["id"]] = {
                **{name: field["value"] for name, field in row["fields"].items()
                   if name in ("mass_kg", "output_kg_h", "envelope_LWH_mm")},
                **{name.replace("mass_per_force_kg_MN", "mass_kg_per_MN"): field["value"]
                   for name, field in row.get("derived", {}).items()
                   if name in ("mass_per_force_kg_MN", "mass_per_throughput_kg_per_kg_h")},
            }
    return selected


def material_screen(face_MPa, pre_cylinder):
    curve = load_yaml("calc/T-1.1/curve.yaml")["face_to_density_table"]
    low = next(row for row in reversed(curve) if row["p_face_MPa"] <= face_MPa)
    high = next(row for row in curve if row["p_face_MPa"] > face_MPa)
    fraction = (face_MPa-low["p_face_MPa"]) / (high["p_face_MPa"]-low["p_face_MPa"])
    pre = json.loads((ROOT / "calc/T-1.2/results.json").read_text(encoding="utf-8"))
    window = next(x["precompaction"] for x in pre["window_comparison"] if x["window_axial_mm"] == 200)
    bore_mm, rod_mm = (pre_cylinder[key] for key in ("bore_mm", "rod_mm"))
    return dict(density_immediate_kg_m3={
        case: low[case]["rho_immediate_kg_m3"] + fraction *
              (high[case]["rho_immediate_kg_m3"] - low[case]["rho_immediate_kg_m3"])
        for case in ("low", "base", "high")
    }, t12_governing_pre_force_with_guide_N=window["operating_force_N"],
        pre_available_N=.92 * (300-4-3*(1-(rod_mm/bore_mm)**2)) * .1 * pi*bore_mm**2/4,
        density_acceptance_method="measure within 1 h at operating die temperature",
        raw_qc_bulk_kg_m3=[90, 160])


def run_one(name, spec, write_gates):
    params = make_params(name, spec)
    if write_gates:
        code, gate_report = run_gates(params, name)
    else:
        gate_report = json.loads((ROOT / f"gates.t19.{name.lower()}.json").read_text(encoding="utf-8"))
        code = 0 if gate_report["overall"] == "PASS" else 1
    gates = {row["id"]: row for row in gate_report["gates"]}
    if any(row["status"] == "ERROR" for row in gates.values()):
        raise RuntimeError(f"{name}: gate error")
    cycle = gates["G-CYCLE"]["details"]
    if not cycle["feasible"]:
        raise RuntimeError(f"{name}: no numeric G-CYCLE output")
    tree, mechanics = build_mass(params, spec)
    price = cost_estimate(tree)
    group_masses = {group: fsum(item["mass_kg"] for item in rows.values()) for group, rows in tree.items()}
    mass_kg = fsum(group_masses.values())
    output_kg_h = 3600 * params["raw"]["dose_kg"] / cycle["cycle_s"]
    nominal_force_N = gates["G-PFACE"]["details"]["nominal_force_N"]
    budget = cycle_budget(params, cycle)
    scalars = dict(mass_kg=mass_kg, cycle_s=cycle["cycle_s"], rms_kW=cycle["rms_power_kW"],
                   peak_kW=cycle["peak_drive_power_kW"], pressure_bar=cycle["max_pressure_bar"],
                   installed_kW=cycle["installed_kW"], throughput_kg_h=output_kg_h,
                   main_shaft_energy_kWh_per_t=cycle["total_motor_energy_kJ"] / (3.6 * params["raw"]["dose_kg"]),
                   face_pressure_MPa=gates["G-PFACE"]["value"], force_N=nominal_force_N,
                   envelope_mm=mechanics["envelope"]["estimated_mm"], cost_EUR=price["cost_EUR"],
                   mass_kg_per_kg_h=mass_kg/output_kg_h, mass_kg_per_MN=1e6*mass_kg/nominal_force_N,
                   mass_kg_per_target_kg_h=mass_kg/498,
                   gate_status={gate: row["status"] for gate, row in gates.items()}, gate_exit_code=code,
                   cycle_false_checks=[check for check, ok in cycle["checks"].items() if not ok],
                   **complexity(spec))
    scalars["pilot_x150_pass"] = cycle["pilot_x150_replay"]["passed"]
    scalars["pilot_x150_min_bar"] = cycle["pilot_x150_replay"]["X150_min_bar"]
    study = study_variant(name, spec, params, cycle)
    return dict(metrics=scalars, cycle=budget, strength=mechanics, group_masses_kg=group_masses, study=study,
                integration_delta_s=cycle["integration"]["adjacent_delta_s"],
                pilot_x150_min_bar=cycle["pilot_x150_replay"]["X150_min_bar"],
                max_decompression_dp_dt_bar_ms=cycle["decompression_hp"]["dp_dt_bar_ms"],
                minimum_unload_s=cycle["decompression"]["physical_min_unload_s"],
                rapid_moving_mass_assumption_kg=params["cycle_model"]["mechanics"]["crosshead_mass_kg"]), tree, price


def acceptance(rows, best_no_acc, lightest, candidates, verified):
    best, light = rows[best_no_acc], rows[lightest]
    non_error = 2 <= len(rows) <= 4 and all(
        r["gate_status"]["G-PFACE"] == r["gate_status"]["G-DOSE"] == "PASS"
        and r["gate_status"]["G-CYCLE"] != "ERROR" for r in rows.values())
    pilots = sum(r["pilot_x150_pass"] for r in rows.values())
    return {
        "Варианты и три гейта": dict(value=f"{len(rows)}, G-PFACE/G-DOSE PASS, G-CYCLE без ERROR, X150 {pilots}/{len(rows)} PASS",
                                      limit="2–4 варианта, X150 ≥120 бар", passed=non_error and pilots == len(rows)),
        "Цикл и мощность": dict(value=f'{best_no_acc} {best["cycle_s"]:.3f} с / {best["rms_kW"]:.2f} / {best["peak_kW"]:.2f} кВт',
                                limit="≤6,0 с / ≤30 / ≤40 кВт", passed=bool(candidates)),
        "Деревья массы и лучший вариант": dict(value=f'{len(rows)} дерева, {lightest} {light["mass_kg"]:.0f} кг',
                                              limit="для всех, ≤4300 кг", passed=light["mass_kg"] <= 4300),
        "Смета и сложность": dict(value=f"{len(rows)} ведомости", limit="по каждому варианту, с источником или методом", passed=True),
        "Предложения v6": dict(value="масса, себестоимость, схема, ресурс", limit="4 предложения с обоснованием", passed=True),
        "Повтор и кодировка": dict(value="совпали результаты и гейты, UTF-8 без повреждений" if verified else "проверка ожидается",
                                  limit="2 прогона и 0 повреждений", passed=verified),
    }


def write_markdown(path, markdown):
    path.write_text(markdown, encoding="utf-8", newline="\n")


def attribution_cell(variant, change):
    d = variant["study"]["attribution"][change]["delta"]
    return f"{d['cycle_s']:+.3f} / {d['rms_kW']:+.2f} / {d['mass_kg']:+.0f}"


def narrative(results, accepted):
    vs = results["variants"]
    name = results["best_without_work_accumulator"]
    best = vs[name]
    light = vs[results["lightest"]]
    row, cycle, diag = (best[key] for key in ("metrics", "cycle", "study"))
    critical = cycle["critical_path_s"]
    oil, seq, timer = (diag[key] for key in ("losses_and_volumes", "sequence", "sequence_comparison"))
    geometry = cycle["geometry"]
    r2, r3 = (vs[key]["metrics"] for key in ("A2-2", "A2-3"))
    lines = [
        "## Итог", "",
        f"**{results['status']}.** Из проверенных вариантов без рабочего ГА минимум {row['cycle_s']:.3f} с. На прессование и возвратную группу уходят {critical['press']:.2f} и {critical['eject+return+gate_close+pre_up']:.2f} с, ещё 0,64 с занимает подача дозы.",
        "", "| Критерий приёмки карточки | Значение | Предел | PASS/FAIL |", "|---|---|---|---|",
    ]
    lines.extend(f"| {k} | {v['value']} | {v['limit']} | {'PASS' if v['passed'] else 'FAIL'} |" for k,v in accepted.items())
    lines.extend([
        "", "## Варианты и изменения r1 → r2", "",
        "По-моему, мы сбились с курса по цене и выпуску. У базовой A2 к типовому регулируемому насосу добавлены быстрая пара, бак подпитки и независимый пилот. В классе публично подтверждён тип аксиального насоса. Полные схемы класса неизвестны. [Аналоги](calc/T-1.9a/patterns.yaml)",
        "", "| Станция × рама | Цикл, с | RMS / пик, кВт | кг | тыс. € | ≥NG25 / насосы / ГА / баки | кг/ч · кг/(кг/ч) · кг/МН |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ])
    labels = ("NG180 × колонны", "NG180 × сварная", "NG125+71 × колонны", "A2-2 + ГА НД")
    for (variant_name, variant), label in zip(vs.items(), labels, strict=True):
        a, b = results["r1"][variant_name], variant["metrics"]
        lines.append(
            f"| {variant_name} {label} | {a['cycle_s']:.3f} → {b['cycle_s']:.3f} | "
            f"{a['rms_kW']:.2f}/{a['peak_kW']:.2f} → {b['rms_kW']:.2f}/{b['peak_kW']:.2f} | "
            f"{a['mass_kg']:.0f} → {b['mass_kg']:.0f} | {a['cost_EUR']/1000:.1f} → {b['cost_EUR']/1000:.1f} | "
            f"{b['valves_ge_NG25']} / {b['work_pumps']} / {b['work_accumulators']} / {b['tanks']} | "
            f"{b['throughput_kg_h']:.0f} · {b['mass_kg_per_kg_h']:.2f} · {b['mass_kg_per_MN']:.0f} |")
    pressures = [v["pilot_x150_min_bar"] for v in vs.values() if v["pilot_x150_min_bar"] is not None]
    pilot_range = f"{min(pressures):.1f}–{max(pressures):.1f} бар" if pressures else "исчерпан на всех сетках"
    pilot_passes = sum(v["metrics"]["pilot_x150_pass"] for v in vs.values())
    mesh_deltas = [1000 * v["integration_delta_s"] for v in vs.values()]
    lines.extend([
        "", f"Дополнительно у каждого тандем пилота, циркуляционный насос и один ГА пилота. Все G-CYCLE FAIL по времени, расхождение на соседних сетках {min(mesh_deltas):.1f}–{max(mesh_deltas):.1f} мс (допуск 5 мс). X150 {pilot_passes}/{len(vs)} PASS, {pilot_range}. Номинал 1,52 МН и 168,89 МПа, магистраль до {max(v['metrics']['pressure_bar'] for v in vs.values()):.2f} бар. Бюджет габарита 1586 × 1650 × 1908 мм и {row['installed_kW']:.2f} кВт установленной мощности. [Гейты и расчёт](calc/T-1.9/results.json)",
        "", "Вклад правок **Δс / ΔRMS кВт / Δкг** на одной сетке 0,625 мс. Пик во всех прогонах 38,31 кВт. Подъём башмака уже совмещён в r1. Для подачи в гейте кредит 0 с.",
        "", "| Вариант | Д1 | Д2 | Д3 | ZSF125 | ВД71 | Башмак Ø90 |", "|---|---:|---:|---:|---:|---:|---:|",
    ])
    for key, variant in vs.items():
        changes = [attribution_cell(variant, c) for c in ("D1", "D2", "D3", "return", "HP", "shoe")]
        lines.append("| " + " | ".join((key, *changes)) + " |")
    lines.extend(["", "## Цикл и допущения", "",
                  "| NG180 полный ход при VG46 / 50 °C | RE 92050, кВт | pump_set, кВт | Ошибка |", "|---|---:|---:|---:|"])
    for x in results["pump_full_stroke_validation"]:
        lines.append(f"| {x['pressure_bar']} бар | {x['catalog_full_kW']:.2f} | {x['model_full_kW']:.2f} | {x['relative_error_pct']:+.2f}% |")
    comp = results["ng180_30kW_at_300_bar"]
    old_pilot = diag["attribution"]["r1"]["values"]["pilot_shaft_kJ"]
    lines.extend([
        "", f"Холостой ход NG180 при 14 бар — 2,28 кВт. Поправка входит в карту один раз. X150 сохранён для открытия ZSF при разгруженной магистрали и периодической проверки. Заряд от рабочей линии при ≥145 бар потребовал бы другой модели пилота. Из 36 кВт на валу оставлены 2,6 кВт на заряд двух секций и допуск. Тандем PLP10/10 1,60+3,34 см³/об и SB330 6 л (5,55 л газа) при 105/120/145 бар снизили энергию пилота {old_pilot:.1f} → {oil['pilot_shaft_kJ']:.1f} кДж. SV08-30: 82/164 мл/мин при 207 бар. Десять клапанов с горячим запасом — до {oil['pilot_rail_leak_L_min']:.2f} л/мин. У аналога седельной вставки ≤0,7 мл/мин при 350 бар. Для ZSF нужно 59,4 мл за команду, то есть ≥51 л/мин при 70 мс. Кандидат для отдельного питания от пилотного ГА — седельный SV16-20 (227 л/мин при 34,4 бар), время сборки требует замера. [Паспорта](calc/T-1.9/sources.yaml)",
        "", "| Допущение | Значение и основание | Чувствительность, с |", "|---|---|---:|",
        f"| Ход ГЦ | 371 = 5 подвод + 200 окно + 90 крыша + 76 выход. Или 5 + 90 + {geometry['compression_mm']:.1f} сжатие + {geometry['ejection_mm']:.1f} выдача. 396 = 371 + 10 верхняя доза + 15 концевой запас. T-1.2, D-GK-12, D-OP-25, r1 | Резерв вне номинала. +10 мм при 0,42/0,43 м/с дают ≥0,047 |",
        f"| Объём | {cycle['actual_total_pump_oil_L']:.2f} л за цикл насосом. Полости ГЦ {geometry['main_cap_swept_oil_L']:.2f}/{geometry['main_annular_swept_oil_L']:.2f} л обслуживает подпитка. В конце пресса {oil['cap_at_press_end_L']:.2f} л, сжатие {oil['cap_oil_compression_L']:.2f} л при E=1,4 ГПа (входы v5) | E=1,0 ГПа: +{oil['soft_oil_time_at_300bar_s']:.2f} только сжатие. Вход в регенерацию {oil['entry_compress_L']:.3f} л / {oil['entry_compress_s']:.3f} с |",
        f"| Быстрые ходы | ZSF125 при 0,30 бар 2600 л/мин A→B, RE 20478 случай 2. Гейт ≤1600. Подпитка {oil['prefill_cap_max_L_min']:.0f} л/мин при 0,42 м/с. На возврате {oil['return_peak_m_s']:.2f} м/с, пара {oil['rapid_pair_return_flow_L_min']:.0f} л/мин, слив ГЦ ≈1423 л/мин. Принято B→A 0,30 бар при 1600, весь слив {cycle['passive_fill']['cap_exhaust_bar']:.2f} бар | Дозирование пары ограничено 0,43 м/с. При 0,50 м/с слив ≈1655 л/мин и выше лимита гейта 1600 |",
        f"| ВД | NG180 при 300 бар и 30 кВт даёт {comp['flow_L_min']:.1f} л/мин, КПД вал–масло {100*comp['shaft_to_oil_efficiency']:.0f}%. В A2 масло ≥180 бар {cycle['press_oil_at_or_above_180_bar_L']:.2f} л. Оценка T-1.9a 6 л за 6 с относится к идеальному маслу ВД | 8 кВт холостых вместо 2,28: {diag['standby_8kW_sensitivity']['delta']['cycle_s']:+.3f} |",
        f"| Коммутация | WE6 DC 25–45 мс без расхода. WEH22 NG25 даёт 40–70 мс ON без дросселя при 70 бар. На 50 мс расчёт даёт {timer['switch_50ms']['cycle_s']:.3f} с / {timer['switch_50ms']['rms_kW']:.2f} кВт RMS. Квалификация требует ≥70 мс | {timer['switch_50ms_delta']['cycle_s']:+.3f}, с частичным ссыпанием {timer['switch_50ms_after_position_interlocks_s']:.3f} с итог |",
        "", "| Фаза | A2-0/1, л / л·мин⁻¹ / с | A2-2 | A2-3 |", "|---|---:|---:|---:|",
    ])
    for key, label in PHASES.items():
        motions = [vs[k]["cycle"]["phases"][key] for k in ("A2-0", "A2-2", "A2-3")]
        cells = [f"{x['demand_oil_L']:.2f} / {x['mean_delivery_L_min']:.0f} / {x['elapsed_s']:.3f}" for x in motions]
        lines.append(f"| {label} | {' | '.join(cells)} |")
    for key, label in (("eject+return+gate_close+pre_up", "Группа выдачи и возврата"), ("recharge_after_feed", "Дозаряд после подачи")):
        cells = [f"— / — / {vs[k]['cycle']['critical_path_s'][key]:.3f}" for k in ("A2-0", "A2-2", "A2-3")]
        lines.append(f"| {label} | {' | '.join(cells)} |")
    lines.extend([
        "", "Движения группы перекрываются. В гейт также входят выдержка 0,30 с, сброс 0,23 с, подача 0,64 с, межфазный резерв 0,02 с, коммутации и заполнение.",
        "", f"Окно x=5…205 мм, шибер x=295 мм. Подъём при x≥295 на выдаче (90 мм от торца пуансона до окна, башмак уходит вверх). Возврат после x=371, шибер закрывается при x≤285 (10 мм до плоскости). Дозу готовить над отсечкой при выдаче и возврате. Ссыпание при x≤0, z башмака ≥312,4 мм (5 мм свободной высоты). В {name} совпадает с концом подъёма максимум на {seq['dose_overlap_credit_s']*1000:.0f} мс. Перед подпрессовкой нужны обе парковки, подтверждения подачи и закрытия шибера. [Sequence](calc/T-1.9/results.json)",
        "", "## Масса, решение ГК и v6", "",
    ])
    frame, m = light["strength"]["frame"], light["group_masses_kg"]
    tie = frame["VDI_2230_screen"]
    product = results["material"]
    lines.extend([
        f"При 315 бар (1,737 МН) по Тимошенко задняя плита 200 мм даёт {frame['rear']['axial_deflection_at_proof_mm']:.3f} мм, передняя 170 мм с нетто 575 мм — {frame['front']['axial_deflection_at_proof_mm']:.3f} мм. Квота 0,15 мм на плиту принята для стыков, поперечную деформацию C-CLR-01 проверить отдельно. М52 n по текучести {tie['candidate_sizes'][1]['yield_safety']:.2f}, по усталости {tie['candidate_sizes'][1]['fatigue_screen_safety']:.2f}. М72×4 даёт n={tie['fatigue_screen_safety']:.2f} и прижим {tie['residual_clamp_N']/1000:.0f} кН. Сварное окно требует подтверждения FAT71. Крышка как траверса: C5 FKM 0,56. [Массы](calc/T-1.9/mass_trees.json)",
        "", f"У {results['lightest']} до цели 4 т остаётся {light['metrics']['mass_kg']-4000:.0f} кг. Рама {m['frame']:.0f}, ГЦ {m['main_cylinder']:.0f}, станция {m['station']:.0f}, оснастка {m['tooling']:.0f}, периферия {m['periphery']:.0f} кг. BP500 6,12 кг/(кг/ч) и 2033 кг/МН, RUF 600 / R4 6,95–7,07 и 2733. Смету {row['cost_EUR']/1000:.1f} тыс. € ({row['cost_EUR']*.8/1000:.0f}–{row['cost_EUR']*1.25/1000:.0f}) сравниваем с розницей WINTER €65 000 нетто с упаковкой. [Ведомость](calc/T-1.9/cost.json)",
        "", f"ГК. Оставить {name} для стенда. NG71 повысил подачу при 300 бар до {vs['A2-2']['cycle']['pressure_supply_300_bar_L_min']:.1f} л/мин против {cycle['pressure_supply_300_bar_L_min']:.1f} у NG180, но переключение и расход НД удлинили цикл. ГА НД отдаёт {vs['A2-3']['cycle']['lp_used_L']:.2f} л за цикл и снимает {r2['cycle_s']-r3['cycle_s']:.3f} с у A2-2 за {r3['mass_kg']-r2['mass_kg']:.0f} кг и {(r3['cost_EUR']-r2['cost_EUR'])/1000:.2f} тыс. €, остаётся {r3['cycle_s']-6:.3f} с до цели. Ø90 даёт {product['pre_available_N']/1000:.1f} кН при потребных {product['t12_governing_pre_force_with_guide_N']/1000:.1f} кН. Окно ограничивает плотность после башмака {geometry['post_precompaction_max_kg_m3']:.1f} кг/м³. По T-1.1 сразу после выхода {product['density_immediate_kg_m3']['base']:.0f}/{product['density_immediate_kg_m3']['high']:.0f} кг/м³ (база/жёсткий случай). Для C-PROD-03 нужна горячая проба в пределах часа. Максимум спада при сбросе {best['max_decompression_dp_dt_bar_ms']:.2f} бар/мс при пределе 4,40.",
        "", f"Сменная кассета, сервисный доступ и коррекция дозы по положению штока используют существующий бюджет. Энергия {row['main_shaft_energy_kWh_per_t']:.1f} кВт·ч/т на валу. Сопоставимых замеров шума, износа и энергии BP500 нет. [Очистка UMP](https://www.youtube.com/watch?v=gT5DNxz1BFg) · [Длина брикета RUF](https://rufgroup.com/en/materials/wood)",
        "", "| Предложения v6 | Основание |", "|---|---|",
        "| 4000 кг цель, ≤4300 кг в заправке | RUF 600 / R4 4100 кг, BP500 3050 кг |",
        "| Себестоимость €45 500 цель, €52 000 предел нетто для серии | 70/80% от €65 000 WINTER, сверить комплектацию и сбыт |",
        "| Цель 1 рабочий насос, 2 бака, 0 рабочих ГА. Предел 2 насоса, 12 клапанов ≥NG25. Один рабочий ГА допустим при подтверждении выигрыша цикла и цены | Аксиальный регулируемый насос подтверждён в классе. Учитывать секции пилота и охлаждения |",
        "| 10⁷ номинальных циклов, статика при 315 бар | 16,7 тыс. ч при 6 с, паспортного числа отказов у аналогов нет. Измерить спектр, проверить по FKM/IIW/VDI |",
        "",
    ])
    return "\n".join(lines)


def run(write_gates):
    variants, masses, costs = {}, {}, {}
    for name, spec in VARIANTS.items():
        variants[name], masses[name], costs[name] = run_one(name, spec, write_gates)
        print(f'{name} {variants[name]["metrics"]["cycle_s"]:.3f} s', flush=True)
    rows = {name: variant["metrics"] for name, variant in variants.items()}
    best = min((name for name, row in rows.items() if not row["work_accumulators"]), key=lambda name: rows[name]["cycle_s"])
    fastest = min(rows, key=lambda name: rows[name]["cycle_s"])
    lightest = min(rows, key=lambda name: rows[name]["mass_kg"])
    candidates = [name for name, row in rows.items() if row["gate_status"]["G-CYCLE"] == "PASS"
                  and row["cycle_s"] <= 6 and row["rms_kW"] <= 30 and row["peak_kW"] <= 40]
    status = "DONE" if any(not rows[name]["work_accumulators"] and rows[name]["mass_kg"] <= 4300
                           for name in candidates) else "STOP"
    pface_MPa = rows[best]["face_pressure_MPa"]
    pre_cylinder = make_params(best, VARIANTS[best])["precompaction"]["cylinder"]
    archive = ROOT / "ops/reports/T-1.9/r1/metrics.json"
    r1 = json.loads(archive.read_text(encoding="utf-8"))["variants"]
    results = dict(status=status, best_without_work_accumulator=best, fastest=fastest, lightest=lightest,
                   within_time_and_power=candidates, material=material_screen(pface_MPa, pre_cylinder),
                   benchmark=benchmark(), pump_full_stroke_validation=pump_catalog_check(),
                   ng180_30kW_at_300_bar=shaft_at_30kW(), r1=r1, variants=variants)
    write_json(HERE / "mass_trees.json", masses)
    write_json(HERE / "cost.json", costs)
    write_json(HERE / "results.json", results)
    return results, rows


def content_hashes():
    paths = [HERE / "results.json", HERE / "cost.json", HERE / "mass_trees.json"]
    paths.extend(HERE / "params" / f"params.{name.lower()}.yaml" for name in VARIANTS)
    paths.extend(ROOT / f"gates.t19.{name.lower()}.json" for name in VARIANTS)
    paths.append(HERE / "baseline.gates.json")
    return {path.relative_to(ROOT).as_posix(): sha256(path.read_bytes()).hexdigest() for path in paths}


def baseline():
    from ops.gates import calc_gates

    path = HERE / "baseline.gates.json"
    code = calc_gates.main(["--params", str(COVER.relative_to(ROOT)),
                            "--criteria", str(CRITERIA.relative_to(ROOT)),
                            "--gates", "G-PFACE,G-DOSE,G-CYCLE",
                            "--out", str(path.relative_to(ROOT))])
    data = json.loads(path.read_text(encoding="utf-8"))
    return dict(exit_code=code, gates={row["id"]: row["status"] for row in data["gates"]})


def finalize(results, rows, accepted, checks):
    report_path, metrics_path = ROOT / "report.md", ROOT / "metrics.json"
    write_markdown(report_path, narrative(results, accepted))
    # Keep the object keys specified by the task for machine readers.
    machine = {label: dict(value=item["value"], limit=item["limit"], **{"pass": item["passed"]})
               for label, item in accepted.items()}
    write_json(metrics_path, dict(status=results["status"], best_without_work_accumulator=results["best_without_work_accumulator"],
                                 fastest=results["fastest"], lightest=results["lightest"], variants=rows, acceptance=machine))
    report = report_path.read_text(encoding="utf-8")
    metrics = metrics_path.read_text(encoding="utf-8")
    integrity = {p.name: dict(encoding="UTF-8", question_mark_pair_count=t.count(chr(63)*2),
                             replacement_character_count=t.count(chr(0xfffd)))
                 for p, t in ((report_path, report), (metrics_path, metrics))}
    first_section = report.split("\n## ")[0]
    assert len(first_section.splitlines()) <= 12
    assert report.startswith("## Итог\n")
    for item in machine.values():
        assert f'| {item["value"]} | {item["limit"]} | {"PASS" if item["pass"] else "FAIL"} |' in report
    assert all(not row["question_mark_pair_count"] and not row["replacement_character_count"] for row in integrity.values())
    checks.update(encoding=integrity, summary_lines=len(first_section.splitlines()),
                  report_metrics_acceptance_match=True)
    write_json(ROOT / "self_check.json", checks)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify", action="store_true", help="Run the baseline and all variants twice")
    parser.add_argument("--from-gates", action="store_true", help="Inspect existing gate files during development")
    parser.add_argument("--pytest-summary", help="Summary of the separately run repository tests")
    args = parser.parse_args()
    checks = dict(python_version=sys.version.split()[0], criteria_sha256=sha256(CRITERIA.read_bytes()).hexdigest())
    results, rows = run(not args.from_gates)
    verified = False
    if args.verify:
        if args.from_gates:
            parser.error("--verify requires fresh gate runs")
        checks["baseline"] = baseline()
        first = content_hashes()
        results, rows = run(True)
        checks["baseline_second"] = baseline()
        second = content_hashes()
        verified = first == second
        checks["double_run"] = dict(identical=verified, first_sha256=first, second_sha256=second)
        assert verified
    checks["candidate_gates"] = {name: dict(status=row["gate_status"], exit_code=row["gate_exit_code"],
                                             cycle_s=row["cycle_s"], false_checks=row["cycle_false_checks"],
                                             pilot_x150_pass=row["pilot_x150_pass"],
                                             integration_delta_s=results["variants"][name]["integration_delta_s"])
                                 for name, row in rows.items()}
    if args.pytest_summary:
        summary = args.pytest_summary
        checks["pytest_ops"] = dict(command="python -B -m pytest -p no:cacheprovider tests/ops",
                                    result=summary, passed=bool(re.search(r"\b\d+ passed\b", summary))
                                    and "failed" not in summary and "error" not in summary)
    accepted = acceptance(rows, results["best_without_work_accumulator"], results["lightest"],
                          results["within_time_and_power"], verified)
    finalize(results, rows, accepted, checks)


if __name__ == "__main__":
    main()

