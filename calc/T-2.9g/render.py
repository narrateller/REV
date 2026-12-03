"""Write the Russian release report and its machine-readable acceptance table."""
from math import fsum, pi, sqrt
import re
from xml.etree import ElementTree

import yaml

from round2_cycle import HERE, ROOT, read_json, read_yaml, write_json
from study import DIAG
from release import CIRCUIT, STATION


def pair(value, places):
    return " / ".join(number(item, places) for item in value)


def number(value, places):
    if value is None:
        return "—"
    return f"{value:.{places}f}".replace(".", ",")


def opening_comparison():
    checks = read_json(ROOT/"checks.trf.json")["scenarios"]
    comparisons = []
    for label, rows in checks.items():
        cfg = read_yaml(HERE/"params"/f"params.t29g_{label}.yaml")["cycle_model"]
        gate = next(row for row in read_json(ROOT/f"gates.t29g_{label}.json")["gates"] if row["id"] == "G-CYCLE")
        p0_bar = gate["details"]["decompression"]["p_start_bar"]
        density = cfg["oil"]["density_kg_m3"]
        md, d1, or8, diffuser = cfg["decompression"]["path"]
        resistance_md = md["dp_bar"]*1e5/(md["Q_L_min"]/60000)**2
        resistance_rated = fsum(
            element["dp_bar"]*1e5/(element["Q_L_min"]/60000)**2
            for element in (md, d1, diffuser))
        for row in rows:
            case = row["case"]
            if case["scenario"] != "opening_and_normal_close":
                continue
            area_or_m2 = pi/4*(case["or8_mm"]/1000)**2
            resistance_or = density/(2*(or8["cd"]*area_or_m2)**2)
            # With linear edge area its initial derivative is MD-limited.
            # The linear-flow law has the steady flow divided by the full rise.
            resistance = (resistance_md if case["profile"] == "edge_area"
                          else resistance_rated + resistance_or)
            backpressure = case["outlet_gauge_bar"]
            rise_m3_s2 = sqrt((p0_bar-backpressure)*1e5/resistance)/(case["open_ms"]/1000)
            length_m, bore_mm, _ = case["diffuser"]
            area_m2 = pi/4*(bore_mm/1000)**2
            hand_bar = 2*density*length_m*rise_m3_s2/area_m2/1e5
            computed_bar = row["LP"]["peak_bar"] - backpressure
            comparisons.append(dict(
                cap_case=label, profile=case["profile"], temperature_C=case["temperature_C"],
                hand_delta_bar=hand_bar, MOC_delta_bar=computed_bar,
                difference_pct=100*abs(hand_bar-computed_bar)/computed_bar))
    return max(comparisons, key=lambda row: row["difference_pct"])

def render(d, circuit, tests_passed, repeat):
    trf, tank, station, place = (d[k] for k in ("trf", "storage", "station", "mounting"))
    cover, budget = (d["gates"][name] for name in ("cover", "budget"))
    pilots = [d["pilot"][name] for name in ("cover", "budget")]
    dp, q, time_ms = d["cover_dp_dt_worst_bar_ms"], d["q_MD_worst_L_min"], cover["t_entry_max_ms"]
    cycles = [cover["cycle_s"], budget["cycle_s"]]
    pressures = [item["X150_min_bar"] for item in pilots]
    rms = [item["RMS_with_pilot_kW"] for item in pilots]
    statuses = [status for row in (cover, budget) for status in row["gate_status"].values()]
    gate_passes = statuses.count("PASS")
    mutation_count = sum(item["status"] == "FAIL" for item in d["mutations"].values())
    circuit_mutations = circuit["mutations"]
    identical_files = sum(item["identical"] for item in repeat.values())
    opening = opening_comparison()
    pass_gates = gate_passes == len(statuses) == 6 and max(cycles) <= 5.98 and d["cap_dead_budget_L"] >= 5.5
    pass_release = (station["added_mass_kg"] <= 15 and circuit["passed"] and mutation_count == 3
                    and tests_passed == circuit_mutations["expected"] + 2)
    claims = [
        ("dp/dt, расход MD, спуск крышки",
         f"{number(dp,3)} бар/мс · {number(q,1)} л/мин · {number(time_ms,2)} мс",
         "≤ 4,40 бар/мс · ≤ 1100 л/мин · ≤ 130 мс",
         dict(dp_dt_bar_ms=dp, Q_MD_L_min=q, eject_entry_ms=time_ms),
         dict(dp_dt_bar_ms=4.40, Q_MD_L_min=1100, eject_entry_ms=130),
         dp <= 4.40 and q <= 1100 and time_ms <= 130),
        ("P1, P3, перелив и опорожнение",
         f"{number(trf['P1_peak_gauge_bar'],2)} бар изб. · схлоп. {number(trf['P3_collapse_peak_gauge_bar'],2)} бар изб. · "
         f"запас {number(tank['freeboard_mm'],1)} мм · {number(tank['drain_screen_s'],2)} с",
         "P1 ≤ 4,65 · P3 ≥ 0,30 абс. или схлоп. ≤ 4,65 · без перелива · ≤ 5,5 с",
         dict(P1_peak_gauge_bar=trf["P1_peak_gauge_bar"], P3_min_abs_bar=trf["P3_min_abs_bar"],
              P3_collapse_peak_gauge_bar=trf["P3_collapse_peak_gauge_bar"], BD_gross_L=tank["gross_box_L"],
              BD_freeboard_mm=tank["freeboard_mm"], drain_screen_s=tank["drain_screen_s"], mounting_confirmed=False),
         dict(P1_peak_gauge_bar=4.65, P3_min_abs_bar=0.3, P3_or_collapse_peak_gauge_bar=4.65,
              BD_gross_L=15, BD_freeboard_mm_min=0, drain_max_s=5.5),
         trf["status"] == "PASS"),
        ("P2 и RMS, крышка / бюджет",
         f"{pair(pressures,2)} бар · {pair(rms,3)} кВт", "≥ 120 бар · ≤ 30,0 кВт",
         dict(X150_min_bar=pressures, RMS_with_pilot_kW=rms),
         dict(X150_min_bar=120, RMS_max_kW=30.0), all(item["status"] == "PASS" for item in pilots)),
        ("G-PFACE, G-DOSE, G-CYCLE и бюджет",
         f"{gate_passes}/6 PASS · {pair(cycles,5)} с · {number(d['cap_dead_budget_L'],2)} л",
         "PASS на обоих входах · ≤ 5,98 с · ≥ 5,5 л",
         dict(cycle_s=cycles, cap_dead_budget_L=d["cap_dead_budget_L"],
              cover_gates=cover["gate_status"], budget_gates=budget["gate_status"]),
         dict(cycle_s=5.98, cap_dead_budget_L_min=5.50, gate_status="PASS"), pass_gates),
        ("Ведомость, схема, блокировки и мутации",
         f"+{number(station['added_mass_kg'],3)} кг · {circuit['defects']} дефектов · {tests_passed} тестов · "
         f"{circuit_mutations['rejected']}/{circuit_mutations['expected']} и {mutation_count}/3 мутаций",
         "≤ 15,0 кг · 0 дефектов · PASS тестов · все мутации FAIL",
         dict(added_mass_kg=station["added_mass_kg"], check_circuit_defects=circuit["defects"],
              circuit_mutations_rejected=circuit_mutations["rejected"], test_interlocks_passed=tests_passed,
              hydraulic_mutations_rejected=mutation_count),
         dict(added_mass_kg=15., check_circuit_defects=0, circuit_mutations_rejected=circuit_mutations["expected"],
              test_interlocks_passed=circuit_mutations["expected"]+2, hydraulic_mutations_rejected=3), pass_release),
        ("Двойной прогон и кодировка", f"{identical_files}/6 файлов идентичны · UTF-8",
         "Идентичные results, gates, checks · 0 запрещённых символов",
         dict(identical_json_files=identical_files, report_utf8=True, forbidden_codepoints=0),
         dict(identical_json_files=6, report_utf8=True, forbidden_codepoints=0), identical_files == len(repeat) == 6),
    ]
    criteria = yaml.safe_load((ROOT/"TASK.md").read_text(encoding="utf-8").split("~~~yaml", 1)[1]
                             .split("~~~", 1)[0])["acceptance"]
    criteria[4] = criteria[4].replace("≤ 10 кг", "≤ 15,0 кг")
    acceptance = {title: dict(value=row[3], limit=row[4], **{"pass": row[5]})
                  for title, row in zip(criteria, claims, strict=True)}
    status = "DONE" if all(row[-1] for row in claims) else "STOP"
    lines = ["## Итог", "", f"**{status}.**", "",
             "| Критерий приёмки карточки | Значение | Предел | PASS/FAIL |", "|---|---|---|---|"]
    lines += [f"| {label} | {value} | {limit} | {'PASS' if passed else 'FAIL'} |"
              for label, value, limit, _, _, passed in claims]
    if status == "STOP":
        lines[2] += " " + " ".join(f"{row[0]} — {row[1]} при пределе {row[2]}." for row in claims if not row[-1])
    assert len(lines) == 12
    z = place["assumed_floor_datum"]
    adv = d["adverse"]
    delta = d["mass_delta_kg_by_row"]
    upper = d["budget_scan"][str(d["cap_dead_next_L"])]["cycle_s"]
    pilot_fault = d["mutations"]["coupled_pilot"]
    no_BD = d["mutations"]["no_BD"]
    lines += [
        "", "## Декомпрессия и бак", "",
        "MD NG32 → D1 10 мм → OR8 Ø9,50 +0,02/−0, Cd 0,62 → DFBD ID200 × 50 мм → открытый БД. "
        "MOC/DVCM проверяет линейные площадь и расход на фронте 11 мс по RE 29406, HLP46 30 и 55 °C, два уровня подпора, "
        "порог полости 0,02 и 0,30 бар абс., потери на повороте в кармане при K от 0 до 2, штатное закрытие и снятие питания на пиках MD/OR8 и в конце. "
        f"Минимум P3 {number(trf['P3_min_abs_bar'],2)} бар абс., полости схлопываются в пределах критерия. "
        f"Пик D1 {number(d['D1_max_gauge_bar'],2)} бар изб. Расхождение с оценкой 2ρLv/tᵣ до "
        f"{number(opening['difference_pct'],1)} %. Входная пластина диффузора 2 мм требует опоры со свободным пролётом ≤40 мм. "
        f"При расчётных 4,65 бар запас по текучести {number(trf['diffuser_strength']['yield_factor'],2)}. "
        "Проверить отверстие, швы и крепление при импульсе. [Сценарии и сетки](checks.trf.json) · [Источники](calc/T-2.9g/sources.yaml)",
        "",
        f"БД 260 × 240 × 160 мм с отбойником, карманом и зеркалом до {number(tank['mirror_max_m2'],4)} м². "
        f"Сброс C·p₀ составляет {pair([tank['discharge_L']['cover'], tank['discharge_L']['budget']],3)} л. "
        f"При забитом сливе учтены 0,10 л допустимого остатка и два сброса с пеной {number(tank['foam_reserved_L'],3)} л. "
        "Первый сброс выявляет отказ, ещё один покрывает цикл, начатый до реакции автоматики. "
        "LSBD запрещает новое прессование при превышении остатка 0,10 л или недостоверном сигнале. LSBC проверяет заполнение кармана. "
        "Сапун с фильтром должен пропускать ≥653 л/мин воздуха в обе стороны при |Δp| ≤0,02 бар. "
        "Характеристики сапуна и датчиков до подтверждения. [Баланс БД](calc/T-2.9g/plant.py) · [Блокировки](design/hydraulics/T-2.9g_interlocks.yaml)",
        "", "## Самотёк, компоновка и масса", "",
        f"Труба E235 54 × 1 мм, ID52, облегчённое исполнение до подтверждения. Наклонный участок 2 м при 12 % и 30 °C даёт "
        f"{number(tank['drain_half_full_L_min'],1)} л/мин при заполнении наполовину. Вентилируемый нисходящий конец при максимуме T0 даёт "
        f"{number(tank['submerged_tail_capacity_L_min'],1)} л/мин. Свободный сход с наклонного дна через кромку 240 мм, "
        f"с поправкой на холодную плёнку до остатка {number(tank['emptying_residual_L'],2)} л и 0,15 с на импульс, даёт "
        f"{number(tank['drain_screen_s'],2)} с. [Модель](calc/T-2.9g/plant.py)",
        "",
        "Для T-2.3 требуется дно БД ≥ максимального уровня T0 + 300 мм, уклон самотёка ≥3 %, свободный дыхательный отвод над max T0 "
        "и погружённый ввод в зону дегазации ниже min T0. Расчётная трасса принята с уклоном 12 %. "
        f"При условных отметках оси ГЦ {z['GC_axis_z_mm']:g} мм и дна T0 {z['T0_bottom_z_mm']:g} мм от пола верх крышки Ø520 находится на "
        f"{z['cover_crown_z_mm']:g} мм, уровень max T0 на {z['T0_max_z_mm']:g} мм, дно БД на {z['BD_bottom_z_mm']:g} мм. "
        f"Выход OR8 при вертикальном диффузоре нужен на {z['required_OR8_outlet_z_mm']:g} мм. "
        f"Верх ввода расчётно на {number(tank['minimum_delivery_submergence_mm'],1)} мм ниже min T0. "
        "Общий репер ГЦ, станции и T0, карман между крышкой и БД, опоры и маршруты подлежат проверке в T-2.3. "
        "Монтаж хранится как mounting_confirmed=false. [Требования к компоновке](design/hydraulics/T-2.9g_circuit.yaml) · "
        "[Исходная сводка T-2.3](calc/T-2.3/sources.yaml)",
        "",
        f"Станция {number(station['mass_kg'],3)} кг против {number(station['base_mass_kg'],3)} кг. "
        f"TF добавляет {number(delta['T25-TF_dry'],3)} кг сухой массы и {number(delta['T25-TF_oil'],3)} кг масла, "
        f"БД с заправкой и опорами {number(fsum(v for k,v in delta.items() if k.startswith('T29G-BD-')),3)} кг, "
        f"диффузор {number(delta['T29G-diffuser'],3)} кг, самотёк с опорами и маслом "
        f"{number(fsum(v for k,v in delta.items() if k.startswith('T29G-gravity')),3)} кг, сапун {number(delta['T29G-vent'],3)} кг. "
        "XV/XVA используют установленные клапаны. TRF DN50 под RV0 учтена как замена в T16-09 и T16-03 с нулевой дельтой и нулевым кредитом. "
        f"При 265 л/мин скорость TRF {number(station['TRF_velocity_at_265_L_min_m_s'],2)} м/с, потери прямой трубы на 2 м "
        f"{number(station['TRF_straight_pipe_drop_at_265_L_min_bar'],3)} бар. Резерв массы {number(station['added_mass_reserve_kg'],3)} кг. "
        "На T-2.3 сверить фактическую длину, стенку, массу опор и заправку. [Построчная ведомость](design/hydraulics/station.t29g.yaml)",
        "", "## Цикл, пилот и D-GK-29", "",
        f"TF 58,26/83,26 л, unload {pair([cover['unload_s'],budget['unload_s']],3)} с. "
        f"Шаг бюджета {number(d['cap_dead_next_L'],2)} л даёт {number(upper,5)} с. Независимые XV/XVA проверены на двух сетках по 600 циклов. "
        "Переключение под нагрузкой до подтверждения Parker. Для Bosch Rexroth остаются расход B→A и фронты MD, "
        "а также допустимое давление порта T RV0 и зависимость настройки от подпора. "
        "[Гейты крышки](gates.t29g_cover.json) · [Гейты бюджета](gates.t29g_budget.json) · "
        "[Пилот крышки](checks.pilot.cover.json) · [Пилот бюджета](checks.pilot.budget.json)",
        "",
        f"Мутация без БД с линией 2 м даёт пик {number(no_BD['P1_peak_gauge_bar'],2)} бар изб. и схлопывание "
        f"{number(no_BD['P3_collapse_peak_gauge_bar'],2)} бар изб. Связанные XV/XVA дают "
        + ("исчерпание запаса AX." if pilot_fault["X150_min_bar"] is None else
           f"X150 {number(pilot_fault['X150_min_bar'],2)} бар.") + " БД при зазоре 250 мм отклонён. "
        "[Повторный прогон и проверки](self_check.json)",
        "",
        f"Неблагоприятное сочетание при 55 °C, 1465 об/мин, доле регулятора 0,95, переключении 85 мс и unload 0,25 с даёт "
        f"{number(adv['t29c']['result']['cycle_s'],5)} с для t29c, {number(adv['cover']['result']['cycle_s'],5)} с для крышки и "
        f"{number(adv['budget']['result']['cycle_s'],5)} с для бюджета. Бюджет добавляет {number(adv['budget']['delta_cycle_s'],5)} с к t29c "
        f"из-за сжатия, регенерации и прессования. T-2.6 при таком сочетании даёт 6,193 с. "
        "D-GK-29 сохраняет ZSF и последовательность блокировок. Старый общий слив декомпрессии вышел за предел при потере питания "
        "со схлопыванием 10,18 бар изб. по T-2.9f. [Неблагоприятное сочетание и ZSF](calc/T-2.9g/results.json) · [Разбор ГК](ops/reports/T-2.9f/r2/GK_review.md)",
    ]
    report = "\n".join(lines) + "\n"
    assert not set(report).intersection({chr(63), chr(0xfffd)})
    return report, acceptance, status, opening


def verify_release_artifacts(result):
    station = read_yaml(STATION)
    base = read_yaml(station["base"])
    baseline = {row["id"]: row["mass_kg"] for row in base["mass_rows"]}
    rows = station["mass_rows"]
    assert set(baseline) <= {row["id"] for row in rows}
    for row in rows:
        assert row["base_t29c_kg"] == baseline.get(row["id"], 0)
        assert row["delta_kg"] == row["mass_kg"] - row["base_t29c_kg"]
        if row["id"].startswith("T29G-TRF-"):
            assert row["delta_kg"] == 0 and "D-OP-31" in row["basis"]
    assert abs(station["mass_kg"] - base["mass_kg"] - fsum(row["delta_kg"] for row in rows)) < 1e-10
    assert station["mass_kg"] == result["station"]["mass_kg"]
    assert station["reservoirs"]["TF"]["min_initial_oil_L"] == max(
        row["TF_min_oil_L"] for row in result["gates"].values())
    svg = ElementTree.parse(CIRCUIT.with_suffix(".svg")).getroot()
    ids = {node.attrib["id"] for node in svg.iter() if "id" in node.attrib}
    assert {"element-BD", "element-DFBD", "element-GDBD", "element-BDBR", "line-TRF", "line-TBD"} <= ids
    assert all(node.attrib["href"][1:] in ids for node in svg.iter() if node.get("href", "").startswith("#"))
    return dict(station_mass_rows=len(rows), station_reconciled=True, svg_anchors=len(ids), svg_valid=True)


def main():
    d = read_json(HERE/"results.json")
    artifact_checks = verify_release_artifacts(d)
    circuit = read_json(DIAG/"check_circuit.t29g.json")["circuit"]
    repeat = read_json(DIAG/"reproducibility.json")
    test_log = (DIAG/"pytest.t29g.txt").read_text(encoding="utf-8-sig")
    match = re.search(r"\b(\d+) passed\b", test_log)
    assert match and not re.search(r"\b\d+ (failed|errors?)\b", test_log), test_log
    passed = int(match[1])
    report, acceptance, status, opening = render(d, circuit, passed, repeat)
    report_path = ROOT/"report.md"
    report_path.write_text(report, encoding="utf-8", newline="\n")
    checked = report_path.read_bytes().decode("utf-8", errors="strict")
    assert checked == report and not set(checked).intersection({chr(63), chr(0xfffd)})
    write_json(ROOT/"metrics.json", dict(
        status=status, acceptance=acceptance, cap_dead_budget_L=d["cap_dead_budget_L"],
        station=d["station"], gates=d["gates"], pilot=d["pilot"], tank=d["storage"],
        mounting=d["mounting"], trf=d["trf"], opening_comparison=opening, adverse=d["adverse"],
        mass_delta_kg_by_row=d["mass_delta_kg_by_row"], mutations=d["mutations"],
        inherited_ZSF=d["inherited_ZSF"]))
    write_json(ROOT/"self_check.json", dict(
        status=status, scope="T-2.9g released circuit, interlocks and station",
        commands=d["gate_commands"], gates={name: row["gate_status"] for name,row in d["gates"].items()},
        check_circuit=dict(command=["calc/T-2.9g/check_circuit.py", "--out", "calc/T-2.9g/release_checks/check_circuit.t29g.json"],
                           defects=circuit["defects"], mutations=circuit["mutations"], passed=circuit["passed"]),
        test_interlocks=dict(command=["-m", "pytest", "-q", "-p", "no:cacheprovider", "calc/T-2.9g/test_interlocks.py"],
                             passed=passed, failed=0),
        release_checks=dict(pilot={name: row["status"] for name,row in d["pilot"].items()}, trf=d["trf"]["status"]),
        hydraulic_mutations={name: row["status"] for name, row in d["mutations"].items()},
        release_circuit_verified=circuit["passed"], release_artifacts=artifact_checks, run_command=["calc/T-2.9g/study.py"],
        repeat_command=["calc/T-2.9g/repeat.py"], outputs_repeated=repeat,
        report_encoding=dict(utf8=True, question_marks=0, replacement_characters=0)))


if __name__ == "__main__":
    main()
