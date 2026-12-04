"""Verify the repeated build and publish the T-1.9d report and machine checks."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from build import (ACCEPTANCE, GATE_TAGS, HERE, ROOT, MOTOR_SOURCES, ORIGINAL_PARAMS, RESULTS, load_case_name, publish, verify_params,
                   read_json, write_json)
from plate_fea import plate


def checksum(data):
    return sha256(data).hexdigest()


def file_record(path):
    body = path.read_text(encoding="utf-8")
    return dict(encoding="utf-8", double_question_count=body.count(chr(63)*2),
                replacement_character_count=body.count(chr(0xfffd)), sha256=checksum(path.read_bytes()))


def replay_rear(row, destination):
    case = load_case_name(row)
    thickness_mm, mesh_mm = row["thickness_mm"], row["mesh_mm"]
    replay = plate.solve_rear(thickness_mm, mesh_mm, destination / f"{case}_{thickness_mm}_{mesh_mm}",
                             load_fraction=row["column_load_fraction"],
                             assembly_preload_N=row["sleeve_assembly_N"], global_mesh_mm=row.get("global_mesh_mm"))
    if "contact_iterations" not in row:
        replay.pop("contact_iterations")
    same = replay == row
    print(f"Rear {case} {thickness_mm}/{mesh_mm} mm: identical={same}", flush=True)
    return dict(plate="rear", case=case, thickness_mm=thickness_mm, mesh_mm=mesh_mm, identical=same)


def replay_plates(result):
    sources = result["plate"]["source_files"]
    originals = [row for file in sources for row in read_json(file)["rear"]]
    # Queue the fine solves first and keep CalculiX single-threaded per case.
    originals.sort(key=lambda r: (r["mesh_mm"], -r["thickness_mm"], load_case_name(r)))
    with TemporaryDirectory(dir=HERE / "plate_fea") as temp, ThreadPoolExecutor(max_workers=4) as pool:
        destination = Path(temp)
        futures = [pool.submit(replay_rear, row, destination) for row in originals]
        front_repeat = HERE / "plate_fea" / "front_repeat.json"
        if front_repeat.exists():
            front_rows = read_json(front_repeat)["front"]
        else:
            front_rows = [plate.front.solve(155, row["mesh_mm"], destination / f"front_{row['mesh_mm']}", (90., 132.5))
                          for row in result["plate"]["front_rows"]]
        outputs = []
        for row, replay in zip(result["plate"]["front_rows"], front_rows, strict=True):
            same = replay == row
            outputs.append(dict(plate="front", thickness_mm=155, mesh_mm=row["mesh_mm"], identical=same))
            print(f"Front 155/{row['mesh_mm']} mm: identical={same}", flush=True)
        outputs.extend(future.result() for future in futures)
    write_json(HERE / "plate_fea" / "replay.json", outputs)


def row(value, limit, passed):
    return dict(value=value, limit=limit, **{"pass": bool(passed)})


def ru(value, digits=3):
    return f"{value:,.{digits}f}".replace(",", " ").replace(".", ",")


def mesh_label(row):
    if "global_mesh_mm" in row:
        return f"{row['mesh_mm']} лок. ({row['global_mesh_mm']} вне шайбы)"
    return str(row["mesh_mm"])


def artifacts(result, checks, *, report_utf8=True):
    fea = result["plate"]
    candidate = fea["selected"]
    section = candidate if candidate else fea["tests"][-1]
    motor = result["motor"]
    mass = result["mass"]
    estimate = result["estimate"]
    gates = result["gates"]["a2-0_base.90"]
    cycles = gates["by_density"]
    motor_pass = motor["mass_kg"] <= 319 and all(
        MOTOR_SOURCES[source].get("url") for source in motor["source_ids"])
    cross = [case for case in fea["cross_checks"] if case["thickness_mm"] == section["thickness_mm"]]
    cross_pass = all(case["flange_deflection_mm"] <= fea["limit_mm"]
                     and case["stress"]["whole_plate"]["static_margin"] >= fea["static_limit"]
                     and case["stress"]["whole_plate"]["fatigue_margin"] >= fea["fatigue_margin_limit"]
                     for case in cross)
    plates_pass = bool(candidate and fea["minimum_verified"] and fea["front_reproduced"] and cross_pass)
    gate_pass = all(gate["criteria_version"] == 7 and set(gate["gates"].values()) == {"PASS"}
                    and set(gate["by_density"]) == {"90", "160"}
                    and all(case["status"] == "PASS" for case in gate["by_density"].values())
                    for gate in result["gates"].values())
    verification = (checks["results_json"]["identical"] and checks["gate_replay"]["passed"]
                    and checks["plate_replay_passed"] and report_utf8)
    acceptance = dict(zip(ACCEPTANCE, [
        row(f"{section['thickness_mm']} мм; сеток {len(section['mesh_mm'])}; {ru(section['deflection_mm'], 5)} мм; "
            f"nₛ {ru(section['static_margin'], 3)}; nᶠ {ru(section['fatigue_margin'], 3)}; "
            f"контроль {ru(fea['front_rows'][-1]['deflection_mm'], 6)} мм",
            "≥3 сетки; ≤0,15 мм; nₛ ≥1,5; nᶠ ≥1 при 10⁷; контроль 0,141 мм", plates_pass),
        row(f"{motor['model']}, {motor['mass_kg']} кг; доплата {ru(motor['paired_DN_delta_RUB'], 2)} ₽",
            "≤319 кг; паспорт, URL и цены одной серии", motor_pass),
        row(f"{ru(mass['total_kg'], 2)} кг; запас {ru(mass['reserve_kg'], 2)} кг", "≤4300 кг", mass["reserve_kg"] >= 0),
        row(f"v7; {ru(cycles['90']['cycle_s'], 4)} / {ru(cycles['160']['cycle_s'], 4)} с; "
            f"{'3/3 PASS при обеих плотностях' if gate_pass else 'есть непройденные гейты'}", "v7, 3/3 PASS при 90 и 160 кг/м³",
            gate_pass),
        row("SHA-256 совпали; 0 пар знаков вопроса; 0 символов замены" if verification else
            "Двойной прогон или проверка UTF-8 не завершены", "те же results.json и гейты, UTF-8, 0 пар знаков вопроса",
            verification),
    ], strict=True))
    status = "DONE" if all(item["pass"] for item in acceptance.values()) else "STOP"
    report = ["## Итог", f"**{status}**", "", "| Критерий приёмки карточки | Значение | Предел | PASS/FAIL |",
              "|---|---|---|---|"]
    for label, item in acceptance.items():
        report.append(f"| {label} | {item['value']} | {item['limit']} | {'PASS' if item['pass'] else 'FAIL'} |")
    if status == "STOP":
        if not plates_pass:
            report.append("- Приёмка КЭ открыта. См. запасы, сходимость и перебор толщин в results.json.")
        combined = [label.split(":")[0] for label, item in list(acceptance.items())[1:] if not item["pass"]]
        if combined:
            report.append("- Открытые проверки указаны строками FAIL в таблице.")
    report.extend(["", "## Задняя плита", ""])
    fine = section["load_cases"]["upper_preload"]["fine"]
    rear_ref = fea["rear_200_mm"]
    model_text = (
        "Задняя плита 680 × 640 мм. Отверстия под ГЦ и быстрые цилиндры Ø350 и 2 × Ø110 мм, "
        "расстояние от оси ГЦ до оси быстрого цилиндра 260 мм. Четыре отверстия Ø82 мм на квадрате 460 × 460 мм. "
        f"На опорный бурт ГЦ подано 1,737 МН при 315 бар. Фланец Ø345–440 мм передаёт реакцию через "
        f"фактическое пятно {ru(fine['load_area_mm2'], 0)} мм² при {ru(fine['contact_pressure_MPa'], 2)} МПа. "
        "Вычтены отверстие Ø350 и два участка пересечения с быстрыми отверстиями. "
        "КЭ рассчитан на четверти симметричной детали. Прогиб дан относительно среднего осевого перемещения посадочных колец. "
        "Опора под гайкой контактирует по Ø82–132 мм, "
        "односторонние осевые пружины с жёсткостью E/12 на единицу площади представляют шайбу 12 мм. "
        "Проверены преднатяги 572 и 448 кН на колонну при долях реакции в колонне 0,35 и 0,18. "
        "Нагрузка шайбы и разгрузка втулки рассчитаны по долям из T‑1.9. "
        "[Геометрия и соединение](calc/T-1.9/engineering.py) · [Модель](calc/T-1.9d/plate_fea/plate.py)")
    report.extend([model_text, "", "| Толщина, мм | Преднатяг, кН | Сетки, мм | Прогиб фланца, мм |",
                   "|---:|---:|---|---|"])
    calculated = {200: rear_ref}
    if section["thickness_mm"] != 200:
        series = [r for file in fea["source_files"] for r in read_json(file)["rear"]
                  if r["thickness_mm"] == section["thickness_mm"]]
        calculated[section["thickness_mm"]] = {
            case: sorted((r for r in series if load_case_name(r) == case), key=lambda r: -r["mesh_mm"])
            for case in section["load_cases"]
        }
    for thickness_mm, cases in calculated.items():
        for series in cases.values():
            if series:
                report.append(f"| {thickness_mm} | {ru(series[0]['sleeve_assembly_N']/1000, 0)} | "
                              f"{' / '.join(mesh_label(r) for r in series)} | "
                              f"{' / '.join(ru(r['flange_deflection_mm'], 5) for r in series)} |")
    report.extend(["", "| Зона | σ₁ max, МПа | σvM max, МПа | nₛ | nᶠ |", "|---|---:|---:|---:|---:|"])
    for key, name in (("whole_plate", "Вся плита"), ("bore_wall", "Стенка Ø350"),
                      ("rapid_ligament_pair", "Обе перемычки 30 мм")):
        stresses = [case["strength_envelope"][key] for case in section["load_cases"].values()]
        principal = max(s["sigma_1_max_MPa"] for s in stresses)
        mises = max(s["von_mises_max_MPa"] for s in stresses)
        static = min(s["static_margin"] for s in stresses)
        fatigue = min(s["fatigue_margin"] for s in stresses)
        report.append(f"| {name} | {ru(principal, 1)} | {ru(mises, 1)} | "
                      f"{ru(static, 3)} | {ru(fatigue, 3)} |")
    previous = next((t for t in fea["tests"] if t["thickness_mm"] == section["thickness_mm"]-5), None)
    if previous:
        stress_delta_pct = 100 * max(
            d for case in section["load_cases"].values()
            for d in case["medium_fine_von_mises_relative_delta"].values())
        report.extend(["", f"Шаг выбора 5 мм. На {previous['thickness_mm']} мм при сетке "
                       f"{previous['mesh_mm'][-1]} мм прогиб {ru(previous['deflection_mm'], 5)} мм, "
                       f"запас по текучести {ru(previous['static_margin'], 3)}, по усталости "
                       f"{ru(previous['fatigue_margin'], 3)}. На принятых двух последних сетках разница прогибов "
                       f"{ru(section['medium_fine_deflection_delta_mm'], 6)} мм, максимальное изменение σvM "
                       f"по трём зонам {ru(stress_delta_pct, 1)} %. "
                       f"Контроль передней плиты 155 мм при пятне Ø180–265 мм {ru(fea['front_rows'][-1]['deflection_mm'], 6)} мм. "
                       "[Все толщины и сетки](calc/T-1.9d/results.json)"])
    report.extend(["", "Статика по C‑STR‑01. Для листа 09Г2С нужны сертификат партии на Rp₀,₂ ≥265 МПа и Rm ≥450 МПа "
                   "для фактической толщины и обработанные поверхности отверстий. Для 10⁷ циклов использован "
                   "модифицированный Goodman с амплитудой интенсивности, растягивающим средним напряжением "
                   "и пределом 0,35 × 450 × 0,70 = 110,25 МПа. Коэффициент 0,70 учитывает поверхность и размер "
                   "по расчётному допущению T‑1.9. Полный цикл до 315 бар консервативен для рабочего давления. "
                   "КЭ учитывает концентрацию от отверстий, модель без швов в расчётной зоне. "
                   "В таблице взяты предельные значения по двум последним сеткам каждого преднатяга. "
                   "[Метод и исходные данные](calc/T-1.9d/sources.yaml)",
                   "", "## Двигатель, масса и смета", ""])
    m37 = MOTOR_SOURCES["motor_37_DN_2025"]
    m30 = MOTOR_SOURCES["motor_30_DN_2025"]
    m37_new = MOTOR_SOURCES["motor_37_DN_2026"]
    m30_new = MOTOR_SOURCES["motor_30_DN_2026"]
    report.extend([
        f"Aikon YE3‑225S‑4, IM B3, S1, 37 кВт, 306 кг. Габарит 865 × 470 × 560 мм, "
        f"лапы 356 × 286 мм, вал Ø60 × 140 мм, 1480 об/мин, 69,6 А при 380 В, 236 Н·м. "
        f"[Характеристики]({MOTOR_SOURCES['motor_performance']['url']}) · [Чертёж IM B3]({MOTOR_SOURCES['motor_mount']['url']}) · "
        f"[Номинальный момент]({MOTOR_SOURCES['motor_torque']['url']})",
        "",
        f"Одна серия YE3 и один поставщик. На 29.10.2025 цены DN.ru {ru(m30['price_RUB'], 2)} ₽ за 30 кВт и "
        f"{ru(m37['price_RUB'], 2)} ₽ за 37 кВт, доплата {ru(motor['paired_DN_delta_RUB'], 2)} ₽. "
        f"Более поздние публикации дают {ru(m30_new['price_RUB'], 2)} ₽ на 11.11.2026 и "
        f"{ru(m37_new['price_RUB'], 2)} ₽ на 28.09.2026. Сметная строка 37 кВт использует обе "
        "опубликованные цены одного артикула. Просмотрено 04.12.2026. "
        f"[30 кВт]({m30['url']}) · [37 кВт]({m37['url']}) · "
        f"[Поздняя цена 30 кВт]({m30_new['url']}) · [Поздняя цена 37 кВт]({m37_new['url']})",
        "",
        "| Изменение к базе T‑1.9c | Δкг | Δ₽ |", "|---|---:|---:|",
    ])
    for key, label in (("rear_plate", "Задняя плита к 200 мм"), ("columns", "Четыре колонны с сохранением пролёта и зацепления")):
        change = mass["changes"][key]
        report.append(f"| {label} | {ru(change['delta_kg'], 2)} | {ru(change['delta_RUB'], 0)} |")
    report.extend(["", f"Заправленная масса {ru(mass['total_kg'], 2)} кг, изменение {ru(mass['delta_kg'], 2)} кг, "
                   f"резерв {ru(mass['reserve_kg'], 2)} кг. "
                   + f"Выше цели 4000 кг на {ru(mass['total_kg']-4000, 0)} кг и тяжелее BP500 3050 кг "
                     f"на {ru(100*(mass['total_kg']/3050-1), 0)} %. Δ₽ учитывает закупочный металл по ставкам и припускам T‑1.9b. "
                   f"Смета {ru(estimate['cost_range_RUB'][0]/1e6, 3)}–{ru(estimate['cost_range_RUB'][1]/1e6, 3)} млн ₽ "
                   f"со средней оценкой {ru(estimate['cost_RUB']/1e6, 3)} млн ₽. "
                   f"Изменение нижней и верхней границ к T‑1.9c {ru(estimate['cost_delta_vs_T19c_RUB'][0]/1000, 1)} и "
                   f"{ru(estimate['cost_delta_vs_T19c_RUB'][1]/1000, 1)} тыс. ₽. "
                   "[Дерево масс](calc/T-1.9d/mass_tree.json) · [Смета](calc/T-1.9d/estimate.yaml)",
                   "", "## База CAD и открытые точки", "",
                   f"Гейты v7 прошли при 90 и 160 кг/м³. Цикл {ru(cycles['90']['cycle_s'], 4)} / "
                   f"{ru(cycles['160']['cycle_s'], 4)} с, производительность "
                   f"{ru(cycles['90']['throughput_kg_h'], 1)} / {ru(cycles['160']['throughput_kg_h'], 1)} кг/ч. "
                   f"Установленная мощность {ru(gates['installed_kW'], 2)} кВт, RMS до "
                   f"{ru(max(c['rms_power_kW'] for c in cycles.values()), 2)} кВт, пик "
                   f"{ru(gates['peak_drive_power_kW'], 2)} кВт. Давление на торец {ru(gates['pressure_MPa'], 2)} МПа. "
                   "[Единый файл для CAD](calc/T-1.9d/a2-0_base.yaml)",
                   "",
                   "В плоской проекции бурт ГЦ перекрывает быстрые отверстия на 15 мм. "
                   "Для КД проверить монтаж по чертежам цилиндров, фактические массы узлов при запасе около 1 кг, контакт с реальной "
                   "гайкой и втулкой, фаски, сертификат листа и фактический преднатяг. Для закупки двигателя "
                   "подтвердить цену, комплектный паспорт и ток ветви УПП при пике. "
                   "Паспортные кривые AH180, картриджи и время переключения остаются стендовыми проверками. "
                   "[Приёмка предыдущей базы](ops/reports/T-1.9c/GK_review.md)", ""])
    body = "\n".join(report)
    (ROOT / "report.md").write_text(body, encoding="utf-8", newline="\n")
    write_json("metrics.json", dict(
        status=status, rear_plate_mm=section["thickness_mm"], rear_deflection_mm=section["deflection_mm"],
        rear_sigma_max_MPa=section["sigma_max_MPa"], rear_von_mises_max_MPa=section["von_mises_max_MPa"],
        static_margin=section["static_margin"], fatigue_margin=section["fatigue_margin"],
        front_deflection_mm=fea["front_rows"][-1]["deflection_mm"], motor_model=motor["model"],
        motor_kg=motor["mass_kg"], motor_same_series_delta_RUB=motor["paired_DN_delta_RUB"],
        mass_kg=mass["total_kg"], mass_delta_kg=mass["delta_kg"], cost_RUB=estimate["cost_RUB"],
        cost_range_RUB=estimate["cost_range_RUB"], acceptance=acceptance))
    return status


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plate-replay-only", action="store_true")
    parser.add_argument("files", nargs="+", help="Rear FEA JSON files from plate_fea/plate.py")
    args = parser.parse_args()
    if args.plate_replay_only:
        publish(args.files)
        replay_plates(read_json(RESULTS))
        return 0
    verify_params()
    publish(args.files)
    first = (ROOT / RESULTS).read_bytes()
    publish(args.files)
    second = (ROOT / RESULTS).read_bytes()
    result = json.loads(second)
    gate_replay = read_json("calc/T-1.9d/gate_replay.json")
    changed = [path for path, digest in gate_replay["inputs"].items()
               if checksum((ROOT / path).read_bytes()) != digest]
    local_param_paths = set(GATE_TAGS.values()) - {ORIGINAL_PARAMS}
    # The only post-replay changes allowed here are CAD metadata comments.
    # verify_params above compares the complete parsed maps with the frozen source.
    gate_replay["post_replay_param_comment_changes"] = {
        path: checksum((ROOT / path).read_bytes()) for path in changed if path in local_param_paths
    }
    gate_replay["passed"] = gate_replay["passed"] and set(changed) <= local_param_paths
    plate_replay = read_json("calc/T-1.9d/plate_fea/replay.json")
    counts = {name: sum(row["plate"] == name for row in plate_replay) for name in ("front", "rear")}
    original_cases = {(load_case_name(row), row["thickness_mm"], row["mesh_mm"])
                      for source in result["plate"]["source_files"] for row in read_json(source)["rear"]}
    repeated_cases = {(row["case"], row["thickness_mm"], row["mesh_mm"])
                      for row in plate_replay if row["plate"] == "rear"}
    plate_ok = (counts["front"] == 2 and counts["rear"] >= 3 and repeated_cases <= original_cases
                and all(row["identical"] for row in plate_replay))
    checks = dict(results_json=dict(first_sha256=checksum(first), replay_sha256=checksum(second),
                                    identical=first == second),
                  gate_replay=gate_replay, plate_replay=plate_replay, plate_replay_passed=plate_ok,
                  plate_grid_cases_total=len(original_cases), plate_grid_cases_resolved_twice=counts["rear"],
                  gate_params_frozen_inputs_identical=True, python_version=sys.version.split()[0],
                  fea_tools=dict(gmsh_version="4.15.0", calculix_version="2.22",
                                 location=str(plate.front.TOOLS)))
    status = artifacts(result, checks)
    checks["encoding"] = {name: file_record(ROOT / name) for name in ("report.md", "metrics.json")}
    utf8_ok = all(row["double_question_count"] == row["replacement_character_count"] == 0
                  for row in checks["encoding"].values())
    if not utf8_ok:
        status = artifacts(result, checks, report_utf8=False)
        checks["encoding"] = {name: file_record(ROOT / name) for name in ("report.md", "metrics.json")}
    body = (ROOT / "report.md").read_text(encoding="utf-8").split("\n\n## Задняя плита", 1)[0]
    checks["report_summary_lines"] = len(body.splitlines())
    assert body.startswith("## Итог\n") and checks["report_summary_lines"] <= 12
    for criterion, item in read_json("metrics.json")["acceptance"].items():
        outcome = "PASS" if item["pass"] else "FAIL"
        assert f"| {criterion} | {item['value']} | {item['limit']} | {outcome} |" in body
    checks["passed"] = status == "DONE"
    write_json("self_check.json", checks)
    return int(status != "DONE")


if __name__ == "__main__":
    raise SystemExit(main())
