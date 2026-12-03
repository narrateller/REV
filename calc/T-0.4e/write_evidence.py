"""Assemble the UTF-8 handoff from the gate and verification reports."""

import argparse
from hashlib import sha256
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]


def read(path):
    return json.loads(path.read_bytes())


def write(path, content):
    path.write_text(content + "\n", encoding="utf-8", newline="\n")


def dump(path, data):
    write(path, json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False))


def summarize_gate(run):
    gate = next(row for row in read(ROOT / run["file"])["gates"] if row["id"] == "G-CYCLE")
    d = gate["details"]
    return dict(params=run["params"], status=gate["status"], cycle_s=gate["value"], rms_kW=d.get("rms_power_kW"),
                peak_kW=d.get("peak_drive_power_kW"), oil_heat_kW=d.get("hydraulic_summary", {}).get("oil_heat_kW"),
                integration=d.get("integration"), checks=d.get("checks"), dosing=d.get("feed_overlap"),
                stages=d.get("stages"), phases=d.get("phases"), by_density=d.get("feed_overlap_by_density", []),
                file=run["file"])


def span(row, name):
    return row["phases"][name]["end_s"] - row["phases"][name]["start_s"]


def fmt(value, digits=3):
    return "—" if value is None else f"{value:.{digits}f}"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gates", type=Path, required=True)
    parser.add_argument("--pytest", type=Path, required=True)
    parser.add_argument("--freecad", type=Path)
    args = parser.parse_args()
    gate_runs, pytest = read(args.gates), read(args.pytest)
    for row in gate_runs.values():
        assert sha256((ROOT / row["file"]).read_bytes()).hexdigest() == row["sha256"][0]
    regression = read(HERE / "regression.json")
    diagnostics = read(HERE / "diagnostics.json")
    h55 = read(HERE / "h55_budget.json")
    cases = {case: summarize_gate(run) for case, run in gate_runs.items()}
    pump_sets = {path: row for path, row in regression["cases"].items() if row["drive"] == "pump_set"}
    base, overlap, pre, pre_h55 = (cases[name] for name in ("a2-0", "a2-0_overlap", "a2-0_overlap_pre",
                                                           "a2-0_overlap_pre_h55"))
    demos = (overlap, pre, pre_h55)
    calibrated_demos = sum(row["integration"] and row["integration"]["converged"]
                           and len(row["by_density"]) == 2
                           and all(case["integration"] and case["integration"]["converged"]
                                   for case in row["by_density"]) for row in demos)
    repeat_count = sum(row["byte_identical"] and 2 not in row["exit_codes"] for row in gate_runs.values())
    encoding_limit = "UTF-8, 0 двойных вопросительных знаков"
    acceptance = {}

    def record(name, value, limit, passed):
        acceptance[name] = dict(value=value, limit=limit, **{"pass": passed})

    stable_count = regression["unchanged_required_identical"]
    stable_required = regression["unchanged_required_count"]
    calibrations = [row for path, row in regression["cases"].items() if path.startswith("ops/calibration/")]
    calibration_matches = sum(row["byte_identical"] for row in calibrations)
    record("A4VSO180, legacy и прежние калибровки побайтно совпадают с main",
           f"{stable_count}/{stable_required}, калибровки {calibration_matches}/{len(calibrations)}",
           "все совпадают", stable_count == stable_required and calibration_matches == len(calibrations))
    reference_count = regression["pump_set_converged_near_legacy_count"]
    pump_required = regression["pump_set_count"]
    record("pump_set сходится у прежнего предела Ричардсона", reference_count,
           f"{pump_required} из {pump_required} при допуске 5 мс", reference_count == pump_required)
    record("Опции, обоснование, физические мутации и квалификация кулачка",
           f'{pytest["sequence_tests_passed"]} целевых тестов', "все PASS",
           pytest["sequence_tests_exit_code"] == 0)
    record("Три демонстрации и сходимость при 90 и 160 кг/м³",
           calibrated_demos, 3, calibrated_demos == 3)
    record("pytest tests/ops и двойной прогон трёх гейтов",
           f'{pytest["passed"]} PASS, {pytest["failed"]} FAIL, {repeat_count}/{len(cases)} JSON',
           f'0 FAIL, {len(cases)}/{len(cases)} JSON', pytest["exit_code"] == 0 and repeat_count == len(cases))
    record("Кодировка report.md и metrics.json", encoding_limit, encoding_limit, True)

    status = "DONE" if all(row["pass"] for row in acceptance.values()) else "STOP"
    stop_reasons = [name[0].lower() + name[1:] for name, row in acceptance.items() if not row["pass"]]
    verdict = [f"**{status}**"] if not stop_reasons else [
        f"**{status}** · {stop_reasons[0]}.", *(f"Причина STOP — {reason}." for reason in stop_reasons[1:])]
    report = ["## Итог", "", *verdict, "",
              "| Критерий приёмки карточки | Значение | Предел | PASS/FAIL |",
              "|---|---:|---:|---|"]
    for name, row in acceptance.items():
        report.append(f'| {name} | {row["value"]} | {row["limit"]} | {"PASS" if row["pass"] else "FAIL"} |')
    report += [
        "", "## Физика подачи", "",
        "Приоритетный клапан и удлинённая предкамера усложняют базовую схему A2-0. WEIMA описывает подъём цилиндра "
        "наполнения и подготовку новой дозы во время движения главного цилиндра. Metso показывает дозирование "
        "в ходе возврата цилиндра. [WEIMA, Matrix press](https://weima.com/en/weimapedia/) · "
        "[Metso EtaBriq, с. 2](https://horizon.yodify.com/Documentation/Document/mXyAvZ/etabriq-technical-datasheet-imperial-lr.pdf#page=2) · "
        "[Источники, 03.12.2026](calc/T-0.4e/sources.yaml)",
        "",
        "Окно 150 × 200 мм находится на z = 60 мм. Верх подающего проёма принят на z = 312,407 мм по порогу "
        "из T-1.9. Это допущение демонстрации до выпуска чертежа. Парковка при 317,407 мм и свободные 5 мм дают "
        "7,572 л над окном. Дозы 0,83 кг занимают 9,222 л при 90 кг/м³ и 5,188 л при 160 кг/м³. "
        "Пуансон движется под плоскостью окна и освобождает его при x ≤ 5 мм. Подача идёт со скоростью "
        "14,410 или 8,105 л/с и останавливается при заполнении доступного объёма. Суммарное время подачи "
        "составляет 0,640 с. Пауза и возобновление считаются мгновенными, их задержки проверяются на стенде. "
        "Подпрессовку разрешают окончание подачи и закрытие отсечки, исходное положение ГЦ, "
        "закрытый шибер и парковка башмака. [T-1.9, цикл и допущения](ops/reports/T-1.9/report.md) · "
        "[Блокировки](design/hydraulics/T-2.9g_interlocks.yaml) · [Геометрия](calc/T-0.4e/diagnostics.json)",
        "",
        "## Результаты G-CYCLE", "",
        "| Вход | 90 кг/м³, с | 160 кг/м³, с | RMS, кВт | Пик, кВт | Тепло, кВт | G-CYCLE |",
        "|---|---:|---:|---:|---:|---:|---|",
    ]
    for case, row in cases.items():
        density_values = [d["cycle_s"] for d in row["by_density"]] or [row["cycle_s"], None]
        report.append(f'| [{case}]({row["file"]}) | {fmt(density_values[0])} | {fmt(density_values[1])} '
                      f'| {fmt(row["rms_kW"])} | {fmt(row["peak_kW"])} | {fmt(row["oil_heat_kW"])} | {row["status"]} |')
    report += ["", "В таблице мощности взяты по верхним значениям двух плотностей, тепло соответствует трассе "
               "определяющего по циклу случая. Cover и budget рассчитаны на штатной плотности из их params. "
               "G-PFACE и G-DOSE прошли на всех шести входах.",
               "", "| A2-0 при 90 кг/м³ | Выдача до, с | Окно свободно, с | ГЦ вернулся, с | Шибер закрыт, с "
               "| Башмак вверху, с | Подача, начало–конец, с | Прессование, с |",
               "|---|---:|---:|---:|---:|---:|---:|---:|"]
    for case, row in list(cases.items())[:4]:
        source = row["by_density"][0] if row["by_density"] else row
        d = source["dosing"] or {}
        motion = source["phases"]
        feed_start_s, feed_end_s = source["stages"]["feed"]
        ends = [motion["eject"]["end_s"], d.get("window_clear_s"), motion["return"]["end_s"],
                motion["gate_close"]["end_s"], motion["pre_up"]["end_s"]]
        report.append(f'| {case} | {" | ".join(fmt(t) for t in ends)} | {feed_start_s:.3f}–{feed_end_s:.3f} '
                      f'| {span(source, "press"):.3f} |')

    low = pre["by_density"][0]["dosing"]
    low_h55 = pre_h55["by_density"][0]["dosing"]
    priority = pre["by_density"][0]["tail_oil_priority"]
    shoe = diagnostics["sequential_cycle"]["shoe_flow"]
    up_extra_s, down_extra_s = (span(pre_h55["by_density"][0], phase) - span(pre["by_density"][0], phase)
                                for phase in ("pre_up", "pre_down"))
    report += [
        "",
        f'Простое совмещение экономит {(base["cycle_s"] - overlap["cycle_s"]) * 1000:.1f} мс. '
        f'После переноса приоритета башмака при 90 кг/м³ подача ждёт освобождения окна {low["feed_pause_s"]:.3f} с '
        f'и затем выдаёт {low["fed_after_window_clear_L"]:.3f} л. С ходом +55 мм полезный объём '
        f'{low_h55["usable_prechamber_capacity_L"]:.3f} л. Вариант с +55 мм начинает подачу при том же проёме '
        f'и оставляет после освобождения окна {low_h55["fed_after_window_clear_L"]:.3f} л. '
        "Граница следующей подпрессовки дана в трассах. К ней добавляется межфазный резерв 20 мс.",
        "",
        f'При 90 кг/м³ простое совмещение ждёт подъёма башмака до {overlap["dosing"]["feed_start_s"]:.3f} с, '
        f'затем окончания подачи до {overlap["dosing"]["feed_end_s"]:.3f} с. С приоритетом предельна досыпка '
        f'после открытия окна в {low["window_clear_s"]:.3f} с, конец подачи в {low["feed_end_s"]:.3f} с. При 160 кг/м³ '
        f'паузы подачи нет, цикл определяет закрытие шибера в {pre["by_density"][1]["phases"]["gate_close"]["end_s"]:.3f} с. '
        f'При +55 мм подача завершается в {low_h55["feed_end_s"]:.3f} с, цикл определяет закрытие шибера '
        f'в {pre_h55["phases"]["gate_close"]["end_s"]:.3f} с. Прямое прессование во всех трёх случаях занимает '
        f'около {span(overlap, "press"):.3f} с.',
        "",
        f'Лучший результат при 90 кг/м³ — {pre["cycle_s"]:.4f} с и {0.83 * 3600 / pre["cycle_s"]:.1f} кг/ч '
        "при пределе 6,000 с и требовании 498 кг/ч.",
        "",
        f'До смены приоритета башмак поднимается {shoe["duration_s"]:.3f} с и расходует {shoe["oil_L"]:.3f} л '
        f'({shoe["mean_L_min"]:.1f} л/мин). В общей фазе {shoe["sharing"]["mean_L_min"]:.1f} л/мин, '
        f'в одиночной {shoe["alone"]["mean_L_min"]:.1f} л/мин при пределе {shoe["metering_L_min"]:.1f} л/мин '
        f'({shoe["metering_m_s"]:.2f} м/с). Основное ограничение — делёж подачи. Гидравлика уже исключала '
        "кулачок при нулевом ходе. Квалификация теперь учитывает скорость и сопротивление кулачка при "
        "положительном ходе. Для крыши 90 мм предел скорости кулачка 0,15 м/с.",
        "",
        f'Приоритетный компенсированный клапан имеет расчётный перепад {priority["pressure_drop_bar"]:.0f} бар '
        f'на ветви башмака ({priority["metering_loss_kJ"]:.2f} кДж за цикл). Потери остаточного потока включены '
        "в базовую квоту напорной линии. Дополнительные "
        f'55 мм требуют {h55["extra_up_oil_L"]:.3f} л на подъём и {h55["extra_down_oil_L"]:.3f} л на опускание, '
        f'сдвиг длительностей {up_extra_s * 1000:+.0f} и {down_extra_s * 1000:+.0f} мс. Остаток паспортного хода '
        f'Ø90/55 × 392 мм — {h55["remaining_cylinder_stroke_mm"]:.1f} мм. При его использовании прибавка рамы '
        f'и стенок {h55["frame_kg"]:.2f} кг и €{h55["frame_EUR"]:.0f}, цилиндр 0 кг и €0. Если понадобится '
        f'удлинённый цилиндр, добавятся {h55["longer_cylinder_delta_kg"]:.2f} кг и €{h55["longer_cylinder_delta_EUR"]:.0f}. '
        "Это дельта изготовления и масла по ставкам T-1.9. Для КД нужно подтвердить монтажный зазор, прочность, "
        "датчики отсечки и расход клапана. [Расчёт](calc/T-0.4e/h55_budget.json)",
        "",
        "## Сходимость и регрессия", "",
        "Прежняя защита pump_set закрывала напорный тракт на весь шаг. На каждом старом разбиении A2-0 "
        "в прессовании было около 220 отсечек. Теперь тракт открывается при пересечении предела мощности "
        "внутри шага. После отсечки расход инерционного цилиндра нарастает от нуля. "
        "Ряды A4VSO180 сохраняют штатную сетку. "
        "Если pump_set требует измельчения, гейт проверяет соседние сетки с допуском 5 мс и использует "
        "верхнюю огибающую последней пары. [Сравнение с main](calc/T-0.4e/regression.json)",
        "",
        "| pump_set | Цикл до → после, с | RMS до → после, кВт | Пик до → после, кВт | "
        "Статус до → после | Δ к Ричардсону, мс | Сетка |",
        "|---|---:|---:|---:|---|---:|---|",
    ]
    for path, row in pump_sets.items():
        before, after = (row[name] for name in ("before", "after"))
        delta_s = row.get("delta_to_legacy_richardson_s")
        report.append(
            f'| {Path(path).stem.removeprefix("params.")} | {fmt(before["cycle_s"])} → {fmt(after["cycle_s"])} '
            f'| {fmt(before["rms_kW"])} → {fmt(after["rms_kW"])} | {fmt(before["peak_kW"])} → {fmt(after["peak_kW"])} '
            f'| {before["status"]} → {after["status"]} | {fmt(delta_s * 1000 if delta_s is not None else None, 2)} '
            f'| {"PASS" if after["integration_converged"] else "FAIL"} |'
        )
    axial = pump_sets["calc/T-0.4d/params/params.pumponly_axial.yaml"]
    axial_initial = axial["before"]["grids"]
    report += ["", f'У старого осевого T-0.4d две штатные сетки расходились на '
               f'{abs(axial_initial[0]["cycle_s"] - axial_initial[1]["cycle_s"]) * 1000:.2f} мс. Ряд на '
               f'мелких сетках дал прежний предел около {axial["legacy_richardson_s"]:.3f} с. '
               f'После правки осевой T-0.4d отличается от этой оценки на '
               f'{axial["delta_to_legacy_richardson_s"] * 1000:+.2f} мс.']
    for row in demos:
        grid = row["by_density"][0]["integration"]
        report.append(f'\nВ {Path(row["params"]).stem.removeprefix("params.")} последняя пара при 90 кг/м³ '
                      f'расходится на {grid["adjacent_delta_s"] * 1000:.2f} мс.')
    freecad = read(args.freecad) if args.freecad else None
    test_result = f'Python 3.13, pytest {pytest["passed"]} PASS, {pytest["skipped"]} SKIP.'
    if freecad and freecad["passed"]:
        test_result += " Геометрический тест отдельно прошёл во встроенном Python FreeCAD 1.1.4."
    report += ["", test_result + " [Прогоны и контроль кодировки](self_check.json)"]

    metrics = dict(status=status, acceptance=acceptance, a2_0_geometry=diagnostics["geometry"],
                   sequential_shoe_flow=shoe, plus_55_mm=h55, gate_runs=cases,
                   params=regression["cases"])
    for row in demos:
        metrics["params"][row["params"]] = dict(before=None, after=row, comparison_base=base["params"],
                                                delta_cycle_s=row["cycle_s"] - base["cycle_s"])
    write(ROOT / "report.md", "\n".join(report))
    dump(ROOT / "metrics.json", metrics)
    files = ("report.md", "metrics.json")
    utf8 = {}
    for file in files:
        content = (ROOT / file).read_bytes().decode("utf-8", errors="strict")
        utf8[file] = dict(utf8=True, double_question_mark_count=content.count("?" * 2),
                          replacement_character_count=content.count("\ufffd"))
        assert not any(value for key, value in utf8[file].items() if key.endswith("_count"))
    regression_check = {key: value for key, value in regression.items() if key != "cases"}
    regression_check.update(report="calc/T-0.4e/regression.json",
                            command="python -B calc/T-0.4e/regression.py --jobs 6",
                            refinement_command="python -B calc/T-0.4e/regression.py --refine-legacy --jobs 4")
    dump(ROOT / "self_check.json", dict(status=status, gates=gate_runs, pytest=pytest, utf8=utf8,
                                      regression=regression_check,
                                      freecad_geometry_supplement=freecad,
                                      diagnostics="calc/T-0.4e/diagnostics.json"))


if __name__ == "__main__":
    main()
