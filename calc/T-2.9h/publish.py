"""Build the round-two comparison from gate outputs and independent runs."""

from hashlib import sha256
import json
import subprocess
import sys
import xml.etree.ElementTree as ET

from phase_check import Cylinder
from prepare import BASE, HERE, ROOT, area_mm2, load, params, write
from procurement import listing, price


DENSITIES = (90, 160)
A_CASES = ("a_std", "a_std.125")
A_REF = "a_std.125"
CYCLE_LIMIT_S = 5.95
HANDOVER_S = load(BASE)["cycle_model"]["process"]["handover_interlock_s"]
PHASE_LABELS = {
    "pre_down": "Подпрессовка",
    "approach": "Подвод и регенерация",
    "press": "Прессование",
    "hold": "Выдержка",
    "unload": "Декомпрессия",
    "gate_open": "Открытие шибера",
    "tail_group": "Выталкивание и возврат, общая фаза",
    "feed_extension": "Остаток подачи после гидравлики",
    "handover": "Межцикловая пауза",
    "eject": "↳ Выталкивание",
    "return": "↳ Возврат",
    "gate_close": "↳ Закрытие шибера",
    "pre_up": "↳ Подъём башмака",
}


def dump(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def run_python(name):
    result = subprocess.run([sys.executable, "-B", str(HERE / name)], cwd=ROOT, capture_output=True, check=True)
    return result.stdout


def duplicate_run(name):
    first, second = (run_python(name) for _ in range(2))
    if first != second:
        raise RuntimeError(f"Non-reproducible output in {name}")
    return json.loads(first), dict(runs=2, byte_identical=True, sha256=sha256(first).hexdigest())


def check_files():
    names = []
    paths = [*sorted(HERE.rglob("*")), *sorted(ROOT.glob("gates.t29h.*.json")),
             *(ROOT / name for name in ("report.md", "metrics.json", "self_check.json"))]
    for path in paths:
        if path.suffix not in {".json", ".yaml", ".svg", ".md", ".py"}:
            continue
        payload = path.read_text(encoding="utf-8")
        if "?" * 2 in payload or "\ufffd" in payload:
            raise ValueError(f"Encoding at {path}")
        if path.suffix == ".json":
            json.loads(payload)
        if path.suffix == ".yaml":
            load(path)
        if path.suffix == ".svg":
            ET.parse(path)
        if path.suffix == ".py":
            compile(payload, str(path), "exec")
        names.append(path.relative_to(ROOT).as_posix())
    return sorted(names)


def schema_check():
    sys.path.insert(0, str(ROOT))
    from ops.gates.gate_report import validate
    schema = load(ROOT / "design/purchased.schema.yaml")
    for path in (HERE / "purchased.a_std.yaml", HERE / "purchased.b.yaml"):
        validate(load(path), schema, schema["$defs"])


def gate_details(artifacts, variant, density, *, priority=True):
    suffix = "" if density == 90 else ".160"
    tag = "" if priority else ".no_priority"
    path = f"gates.t29h.{variant}{tag}{suffix}.json"
    gate = artifacts[path]["gates"][2]
    trial = next(row for row in gate["details"]["feed_overlap_by_density"] if row["bulk_density_kg_m3"] == density)
    if bool(trial.get("tail_oil_priority")) != priority:
        raise RuntimeError(f"Priority does not match the saved gate output: {path}")
    return trial | {"gate_status": gate["status"]}


def phase_durations(case, *, gated):
    phases = case["phases"]
    dwell = lambda phase: (
        dict(zip(("start_s", "end_s"), case["stages"][phase], strict=True)) if gated else phases[phase]
    )
    tail = ("eject", "return", "gate_close", "pre_up")
    start_tail = phases["gate_open"]["end_s"]
    end_tail = max(phases[phase]["end_s"] for phase in tail)
    duration = {
        "pre_down": phases["pre_down"]["end_s"],
        "approach": phases["press"]["start_s"] - phases["pre_down"]["end_s"],
        "press": phases["press"]["end_s"] - phases["press"]["start_s"],
        "hold": dwell("hold")["end_s"] - dwell("hold")["start_s"],
        "unload": dwell("unload")["end_s"] - dwell("unload")["start_s"],
        "gate_open": start_tail - dwell("unload")["end_s"],
        "tail_group": end_tail - start_tail,
        "feed_extension": case["cycle_s"] - end_tail - HANDOVER_S,
        "handover": HANDOVER_S,
    }
    if abs(sum(duration.values()) - case["cycle_s"]) > 1e-6:
        raise ValueError("Phase time balance")
    duration.update((id, phases[id]["end_s"] - phases[id]["start_s"]) for id in tail)
    return duration


def compare_phases(left, right, *, gate_left=False):
    first = phase_durations(left, gated=gate_left)
    second = phase_durations(right, gated=False)
    return {key: dict(first_s=first[key], second_s=second[key], delta_s=second[key] - first[key]) for key in first}


def pressure(variant, rod_mm=200):
    data = params(variant, 90, rod_mm)
    row = data["main_cylinder"]
    cylinder = Cylinder.from_row(row)
    configuration = data.get("cycle_model", data.get("independent_cycle"))
    _, nominal_bar = cylinder.hydraulic("extend", row["nominal_force_N"], configuration["valves"]["line_loss_bar"])
    return dict(nominal_force_N=row["nominal_force_N"], nominal_header_bar=nominal_bar,
                cylinder_cap_pressure_bar=row["p_work_bar"], relief_pressure_bar=row["p_relief_bar"],
                piston_effective_area_mm2=cylinder.cap * 1e6, rod_effective_area_mm2=cylinder.rod * 1e6,
                return_annulus_mm2=cylinder.annulus * 1e6)


def complexity(variant):
    items = listing(variant)["items"]
    large = sum(row["quantity"] for row in items if max(row.get("size_NG", 0), row.get("size_DN", 0)) >= 25)
    reserved = sum(row["quantity"] for row in items if row.get("reserve_ge_NG25", False))
    is_a = variant.startswith("a")
    return dict(pumps=1 if is_a else 2, valves_ge_NG25=large + reserved,
                valves_ge_NG25_catalogued=large, priority_valves_reserved_as_ge_NG25=reserved,
                working_accumulators=0, tanks=2 if is_a else 1,
                auxiliary_pilot_pump_sections=2, auxiliary_cooling_pump_sections=1)


def metrics_row(variant, motor_kW, mass, independent, gate, real):
    rod_mm = mass["rod_mm"]
    row = complexity(variant) | pressure(variant, rod_mm)
    geometry = params(variant, 90, rod_mm)["physical_main_cylinder"]
    row.update(motor_kW=motor_kW, installed_kW=params(variant, 90)["drive"]["installed_kW"] - (37 - motor_kW),
               main_cylinder_bore_mm=geometry["bore_mm"], main_cylinder_rod_mm=rod_mm,
               main_cylinder_stroke_mm=geometry["stroke_mm"], real_gate_status=real["status"],
               independent_cycle_s_90=independent[90]["cycle_s"], independent_cycle_s_160=independent[160]["cycle_s"],
               independent_rms_kW=max(point["rms_kW"] for point in independent.values()),
               independent_heat_kW=max(point["heat_kW"] for point in independent.values()))
    for key in ("main_cylinder_kg", "station_kg", "oil_kg", "frame_kg", "frame_delta_kg", "frame_length_delta_mm",
                "total_delta_kg_vs_A", "machine_kg", "machine_at_frame_budget_kg", "pipes_hoses_kg"):
        row[key] = mass[key]
    cycles = gate or independent
    row.update(cycle_s_90=cycles[90]["cycle_s"], cycle_s_160=cycles[160]["cycle_s"],
               rms_kW=max(point["rms_kW"] for point in cycles.values()), peak_kW=max(point["peak_kW"] for point in cycles.values()),
               cycle_method="G-CYCLE, чувствительность с приоритетом" if gate else "Независимый расчёт, без гейта",
               cycle_hardware_qualified=False)
    if gate:
        row.update(cycle_status=gate[90]["gate_status"], fast_bore_mm=geometry["fast_bore_mm"],
                   heat_kW=max(point["oil_heat_kW"] for point in gate.values()),
                   heat_kJ=max(point["oil_heat_kW"] * point["cycle_s"] for point in gate.values()))
    else:
        row.update(cycle_status="WITHOUT_GATE", heat_kW=row["independent_heat_kW"],
                   heat_kJ=max(point["heat_kJ"] for point in cycles.values()),
                   lp_unloading_heat_kW=max(point["unload_heat_kW"] for point in independent.values()),
                   hp_continuous_bar=load(HERE / "tandem.yaml")["hp_long_duration_bar"])
    return row


def analyze(phase_data, mass_data, artifacts):
    ind_a = {key: {n: phase_data["a"][key][str(n)] for n in DENSITIES} for key in A_CASES}
    g_a = {key: {n: gate_details(artifacts, key, n) for n in DENSITIES} for key in A_CASES}
    cycle_control = {}
    for key in A_CASES:
        case = {}
        for n in DENSITIES:
            suffix = "" if n == 90 else ".160"
            artifact_name = f"gates.t29h.{key}.no_priority{suffix}.json"
            if artifact_name in artifacts:
                control = gate_details(artifacts, key, n, priority=False)["cycle_s"]
                origin = artifact_name
            else:
                raise RuntimeError(f"Missing control gate {artifact_name}")
            case[n] = dict(cycle_s=control, delta_without_priority_s=control - g_a[key][n]["cycle_s"], artifact=origin)
        cycle_control[key] = case
    cross = {}
    for key in A_CASES:
        cross[key] = {}
        for density in DENSITIES:
            gate, independent = g_a[key][density], ind_a[key][density]
            phases = compare_phases(gate, independent, gate_left=True)
            dt_s = independent["cycle_s"] - gate["cycle_s"]
            cross[key][density] = dict(phases=phases, dt_s=dt_s, dt_without_press_s=dt_s - phases["press"]["delta_s"],
                                       rms_delta_kW=independent["rms_kW"] - gate["rms_kW"])
    analogue = load(HERE / "sources.yaml")["round_2"]["hp_response_analogue"]
    added_step_s = analogue["full_out_response_s"] + analogue["full_in_response_s"]
    screening = {}
    selected = {}
    for motor, rods in phase_data["b"].items():
        candidates = {}
        for rod, cases in rods.items():
            runs = {density: cases[str(density)] for density in DENSITIES}
            phase_rows = {density: compare_phases(ind_a[A_REF][density], runs[density]) for density in DENSITIES}
            delta = {n: runs[n]["cycle_s"] - ind_a[A_REF][n]["cycle_s"] for n in DENSITIES}
            lower = {n: g_a[A_REF][n]["cycle_s"] + delta[n] for n in DENSITIES}
            upper = {n: lower[n] + added_step_s for n in DENSITIES}
            candidates[rod] = dict(independent=runs, phase_delta_vs_A125=phase_rows, independent_delta_s=delta,
                                   gate_scale_lower_s=lower, gate_scale_upper_proxy_s=upper, proxy_response_extra_s=added_step_s,
                                   mass=mass_data["b"][motor][rod])
        screening[motor] = candidates
        # The same upper scenario is used for both densities. No mass-based
        # selection is made from candidates that miss the cycle target.
        eligible = {rod: row for rod, row in candidates.items() if max(row["gate_scale_upper_proxy_s"].values()) <= CYCLE_LIMIT_S}
        if eligible:
            selected[motor] = min(eligible, key=lambda rod: eligible[rod]["mass"]["machine_kg"])
        else:
            selected[motor] = min(candidates, key=lambda rod: max(
                row["cycle_s"] for row in candidates[rod]["independent"].values()
            ))
    return ind_a, g_a, cross, cycle_control, screening, selected


def make_report(metrics, analysis):
    variants = metrics["variants"]
    name = metrics["recommendation"]
    a0, a, b, b30 = (variants[key] for key in ("a_std", A_REF, "b", "b.30"))
    preferred = variants[name]
    masses = analysis["mass"]
    ma, mb = masses[A_REF], masses["b"]
    costs = analysis["cost"]
    cross = analysis["cross_check"][A_REF]
    b_rows = analysis["b_screening"]["37"][str(b["main_cylinder_rod_mm"])]
    diag = analysis["press_diagnostic"]
    base, sens = (diag[n] for n in ("reference_trace", "sensitivity_without_acceleration_control"))
    opening = [
        "## Итог", "",
        "| Критерий приёмки карточки | Значение | Предел | PASS/FAIL |",
        "| --- | --- | --- | --- |",
        (f"| **STOP** | A125 / B {a['machine_kg']:.0f} / {b['machine_kg']:.0f} кг, верх учтённой сметы "
         f"{costs['machinery_upper_A_RUB']/1e6:.3f} / {costs['machinery_upper_B_partial_RUB']/1e6:.3f} млн ₽, 37 кВт. "
         "Картридж приоритета не подтверждён, G-CYCLE не описывает B. | BP500 3 050 кг, б/у от 6,58 млн ₽, 30 кВт | — |"),
    ]
    for criterion, row in metrics["acceptance"].items():
        opening.append(f"| {criterion} | {row['value']} | {row['limit']} | {'PASS' if row['pass'] else 'FAIL'} |")
    assert len(opening) == 12

    body = [
        "", "## Решение для ГК", "",
        "Схему A усложняют вложенные полости быстрого хода и наполнительный сосуд. Паспорт BP500 указывает два насоса, "
        "выжимка ЗИП — Parker PV080 и Denison T7DS. Каталог UMP не открылся, ход и коммутация ГЦ не установлены. "
        "OMCN и Rogen применяют пластинчатый насос для быстрого хода и аксиальный для рабочего. "
        "В каталоге Parker VP эти секции собраны в тандем. [Каталоги, даты и страницы](calc/T-2.9h/sources.yaml)",
        "",
        f"Рекомендация — сохранить **A_std Ø{preferred['fast_bore_mm']} с приоритетом башмака** как расчётного кандидата. "
        "Выпуск схемы остановлен. Сравнение использует A125 как согласованную базу для B. "
        f"[Схема кандидата](calc/T-2.9h/circuit_a_std{preferred['fast_bore_mm']}.svg)",
        "",
        f"- **Цикл при 90 / 160 кг/м³** у кандидата {preferred['cycle_s_90']:.3f} / {preferred['cycle_s_160']:.3f} с по G-CYCLE с расчётным приоритетом. "
        f"B при 37 кВт от {b['gate_scale_lower_s'][90]:.3f} / {b['gate_scale_lower_s'][160]:.3f} с в шкале гейта.",
        f"- **Мощность** у кандидата {preferred['rms_kW']:.2f} кВт RMS и {preferred['peak_kW']:.2f} кВт пик. "
        f"У B {b['rms_kW']:.2f} и {b['peak_kW']:.2f} кВт независимо. Установлено по {a['installed_kW']:.2f} кВт.",
        f"- **Масса машины** {preferred['machine_kg']:.0f} кг против {b['machine_kg']:.0f} кг у B с полым штоком.",
        f"- **Покупные** G-REAL {a['real_gate_status']} / {b['real_gate_status']}. У B опубликованы два изготовителя поршневого ГЦ, "
        "у A есть изготовители многополостных прессовых ГЦ, применимость встроенной ступени пока открыта.",
        f"- **Сложность** A — 1 насос, 2 бака, {a['valves_ge_NG25']} крупных позиций с резервом под PC. "
        f"B — 2 насоса, 1 бак, {b['valves_ge_NG25']} с резервом под PC. Рабочих ГА 0 в обоих.",
        "",
        "## Цикл и оборудование", "",
        "| Исполнение | Цикл 90 / 160, с | RMS / пик, кВт | Тепло, кВт |",
        "| --- | ---: | ---: | ---: |",
    ]
    for label, row in (("A110 37 кВт, G-CYCLE", a0), ("A125 37 кВт, G-CYCLE", a), ("B 37 кВт, независимый", b),
                       ("B 30 кВт IEC 200L, независимый", b30)):
        body.append(f"| {label} | {row['cycle_s_90']:.3f} / {row['cycle_s_160']:.3f} | {row['rms_kW']:.2f} / {row['peak_kW']:.2f} | {row['heat_kW']:.2f} |")
    body += [
        "",
        f"Без приоритета A110 даёт {a0['no_priority_cycle_s'][90]:.3f} / {a0['no_priority_cycle_s'][160]:.3f} с, "
        f"A125 — {a['no_priority_cycle_s'][90]:.3f} / {a['no_priority_cycle_s'][160]:.3f} с. "
        f"У A110 отсутствие приоритета добавляет {a0['delta_without_priority_s'][90]:.3f} / {a0['delta_without_priority_s'][160]:.3f} с. "
        f"У A125 изменение составляет {a['delta_without_priority_s'][90]:+.3f} / {a['delta_without_priority_s'][160]:+.3f} с. "
        f"B37 без приоритета даёт {b['no_priority_cycle_s'][90]:.3f} / {b['no_priority_cycle_s'][160]:.3f} с независимо. "
        f"Башмак требует {metrics['priority']['priority_peak_L_min']:.1f} л/мин, общий поток при подъёме достигает "
        f"{metrics['priority']['a_inlet_peak_L_min']:.0f} / {metrics['priority']['b_inlet_peak_L_min']:.0f} л/мин у A125 / B. "
        "У китайского Hengli 40LB16-52S номинал 150 л/мин и 280 бар. 8,9 бар — пружина, паспортная кривая только для перепуска 3→2. "
        "Ningbo Keta LFREA допускает вход 240 и приоритет до 95 л/мин. РФ КПТ-160 — корпусной 160 л/мин. "
        "Скрининг с 5 бар использует прежнее расчётное допущение скелета. [Паспорта, с. 2–3 и F-49](calc/T-2.9h/sources.yaml)",
        "",
        "| Фаза, с | A125 G-CYCLE | A125 независимо | Δ A нез.-гейт | B37 независимо | Δ B−A независимо |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for key, label in PHASE_LABELS.items():
        comp = cross[90]["phases"][key]
        b_comp = b_rows["phase_delta_vs_A125"][90][key]
        body.append(f"| {label} | {comp['first_s']:.3f} | {comp['second_s']:.3f} | "
                    f"{comp['delta_s']:+.3f} | {b_comp['second_s']:.3f} | {b_comp['delta_s']:+.3f} |")
    body += [
        "",
        f"В таблице 90 кг/м³. Строки ↳ перекрываются внутри общей фазы. Суммарная Δ без прессования "
        f"{cross[90]['dt_without_press_s']:+.3f} / {cross[160]['dt_without_press_s']:+.3f} с при 90 / 160. "
        f"При переходе на ограничение мощности контроль разгона в гейте вызывает перепуск. На шаге 0,625 мс "
        f"диагностическое отключение задания разгона меняет перепуск {base['press_bypass_kJ']:.2f} → {sens['press_bypass_kJ']:.2f} кДж "
        f"и длительность прессования {base['press_motion_s']:.3f} → {sens['press_motion_s']:.3f} с. [Трассы и 160 кг/м³](calc/T-2.9h/results.json)",
        "",
    ]
    for row in (b, b30):
        body.append(f"- **B {row['motor_kW']} кВт** в шкале A125 при 90 / 160 кг/м³ "
                    f"{row['gate_scale_lower_s'][90]:.3f}–{row['gate_scale_upper_proxy_s'][90]:.3f} / "
                    f"{row['gate_scale_lower_s'][160]:.3f}–{row['gate_scale_upper_proxy_s'][160]:.3f} с. "
                    f"Лимитирующая фаза B — {row['longest_serial_phase_ru'].lower()}.")
    sweep = " / ".join(
        f"{max(row['cycle_s'] for row in trial['independent'].values()):.3f}"
        for trial in analysis["b_screening"]["37"].values()
    )
    body += [
        "",
        f"При 37 кВт худшие независимые циклы для штоков Ø160 / 180 / 200 / 220 — {sweep} с. Ни один не укладывается в цель. "
        "Выбран Ø200 по минимуму худшего цикла. Для 30 кВт сохранена та же геометрия.",
        "",
        "Нижняя оценка B = гейт A125 + независимая Δ(B−A), включая прессование. Верх сценария добавляет "
        "0,160 с по справочному A10VSO140 DR (130 + 30 мс). Паспортные переходы HD-A10VSO DFLR и AH180 LR2G остаются открытыми. "
        "В независимом расчёте B при 37 кВт выделяет "
        f"{b['independent_heat_kW']-a['independent_heat_kW']:+.2f} кВт к A125, в том числе {b['lp_unloading_heat_kW']:.2f} кВт "
        f"в среднем на разгрузке НД. К A Ø{preferred['fast_bore_mm']} разница независимых оценок "
        f"{b['independent_heat_kW']-preferred['independent_heat_kW']:+.2f} кВт. [Huade, с. 17 и A10VSO DR, с. 10](calc/T-2.9h/sources.yaml)",
        "",
        f"Ход 396 мм сохранён. Номинал 1,520 МН достигается при {a['nominal_header_bar']:.2f} / {b['nominal_header_bar']:.2f} бар. "
        f"У ВД B длительный номинал {b['hp_continuous_bar']} бар. Ø250 при 300 бар даёт 1,473 МН без потерь. "
        "Taifeng STF-H100NX подтверждён на 350 бар и 1600 л/мин, Bell SVF-100 — базовое исполнение A. "
        "Потери в обоих оценены по унаследованной трубе и ориентиру 0,3 бар при 1600 л/мин, кривые конкретных изделий открыты.",
        "",
        "Для TOOL-CALC нужны одиночный ГЦ без rapid_pair, независимые режимы A/B для регенерации, прессования, выталкивания и возврата, "
        "тракт A↔бак с сжимаемостью и подпором, переключение НД по давлению и моменту, обратная отсечка и пилотные команды. "
        "Для B CLI вернул ERROR схемы. G-PFACE и G-DOSE вызваны через неизменённые функции с проверкой полей входа.",
        "",
        "## Масса, закупка и цена", "",
        "| Группа | A125, кг | B37, кг | Бюджет v2 / BP500, кг | Основание |",
        "| --- | ---: | ---: | ---: | --- |",
    ]
    for group, (mass, source) in ma["main_rows"].items():
        body.append(f"| {group} | {mass:.1f} | {mb['main_rows'][group][0]:.1f} | — | {source} |")
    body += [
        f"| **Главный ГЦ** | **{a['main_cylinder_kg']:.1f}** | **{b['main_cylinder_kg']:.1f}** | 594 / 340 | Клапан наполнения включён |",
    ]
    for group, (mass, source) in ma["station_rows"].items():
        body.append(f"| {group} | {mass:.1f} | {mb['station_rows'][group][0]:.1f} | — | {source} |")
    body += [
        f"| Станция сухая | {a['station_kg']:.1f} | {b['station_kg']:.1f} | 888 / ≈610 с трубами | Сумма строк станции |",
        f"| Трубы и РВД | {a['pipes_hoses_kg']:.1f} | {b['pipes_hoses_kg']:.1f} | 173 / в станции | Квота v2 |",
        f"| Масло | {a['oil_kg']:.1f} | {b['oil_kg']:.1f} | 158 / 220 | Инвентарь T-2.10 и баланс бака |",
        f"| Рама | {ma['frame_kg']:.1f} | {mb['frame_kg']:.1f} | 1530 / 1115 | T-2.4a и стек T-1.9e |",
        f"| **Машина** | **{a['machine_kg']:.0f}** | **{b['machine_kg']:.0f}** | 4395 без резерва / 3050 | Остальные строки v2, BP500 по harvest |",
        "",
    ]
    rod = mb["hollow_rod"]
    length = mb["length"]
    body += [
        f"У B Ø{b['main_cylinder_rod_mm']} труба ГОСТ 8732 {rod['stock_OD_mm']}×{rod['stock_wall_mm']} мм, "
        f"Эйлер {mb['strength']['euler_ratio']:.2f} и запас статики {rod['static_safety']:.2f} при 315 бар с допусками заготовки. "
        f"Выигрыш полого штока {mb['hollow_rod_saving_kg']:.1f} кг. Минимум Ламе Ø{mb['strength']['barrel_lame_min_OD_mm']:.1f} мм "
        f"при оставленном Ø345 мм из трубы {mb['strength']['barrel_stock_OD_mm']}×{mb['strength']['barrel_stock_wall_mm']} мм. Гильза {length['barrel_mm']} мм, бурт {length['collar_mm']} мм, крышка {length['rear_cover_mm']} мм, "
        f"осевая огибающая {length['nominal_envelope_cap_to_collar_mm']} мм у обеих схем. Удаление полости освобождает шток. "
        f"Прежняя опорная плоскость даёт Δ рамы 0 мм и 0 кг при {length['column_kg_per_mm']+length['sleeve_kg_per_mm']:.3f} кг/мм. "
        f"Силы по поршневой площади при 315 бар {ma['strength']['proof_force_N']/1e6:.3f} / "
        f"{mb['strength']['proof_force_N']/1e6:.3f} МН. T-2.4a проверял 1,737 МН. Для рамы и соединений штока нужна проверка под новую нагрузку.",
        "",
        f"Бак B {mb['tank']['atmospheric_gross_L']:.0f} л. При среднем обороте {mb['tank']['mean_return_L_min']:.0f} л/мин, "
        f"качании до {mb['tank']['conservative_swing_L']:.1f} л и цели 30 с начальная заправка бака {mb['tank']['atmospheric_oil_L']:.0f} л. "
        f"B тяжелее A125 на {b['total_delta_kg_vs_A']:.0f} кг, с полной квотой рамы B {b['machine_at_frame_budget_kg']:.0f} кг. "
        "Подобие бака требует проверки всаса и развязки возвратов.",
        "",
        "У A Hengli публикует ступень-усилитель, Zhejiang SSJ — многополостной телескопический прессовый ГЦ. "
        "Фиксированная ступень A открыта. У B — Hengli и XSL, сопряжение Huade/PV2R4 открыто. PXA и HX перенесены в карточку станции. [Ведомость A](calc/T-2.9h/purchased.a_std.yaml) · [Ведомость B](calc/T-2.9h/purchased.b.yaml)",
        "",
        f"Сметные строки дают A−B от {-max(costs['known_delta_B_minus_A_RUB'])/1000:.0f} до "
        f"{-min(costs['known_delta_B_minus_A_RUB'])/1000:.0f} тыс. ₽. Цена НД FOB, цена ВД по исполнению без проходного вала. "
        "Квота приоритета сохранена в обоих, отсутствуют котировки на спец-ГЦ, картридж и опору тандема. "
        f"Риск закупки целого листа поднимает базовую смету до {costs['full_sheet_risk_base_RUB']/1e6:.2f} млн ₽. "
        "[Расчёт и источники](calc/T-2.9h/results.json)",
    ]
    return "\n".join(opening + body) + "\n"


def main():
    phase_data, phase_check = duplicate_run("phase_check.py")
    mass_data, mass_check = duplicate_run("mass.py")
    schema_check()
    artifacts = {path.name: read(path) for path in sorted(ROOT.glob("gates.t29h.*.json"))}
    ind_a, g_a, cross, control, screen, selected = analyze(phase_data, mass_data, artifacts)
    fastest_rods_at_each_motor = selected.copy()
    # Compare the IEC 200L motor on the same hydraulic hardware as the 37 kW case.
    selected["30"] = selected["37"]
    masses = mass_data["a"] | {"b": screen["37"][selected["37"]]["mass"], "b.30": screen["30"][selected["30"]]["mass"]}
    if int(selected["37"]) != params("b", 90)["physical_main_cylinder"]["rod_mm"]:
        raise RuntimeError("Selected B rod differs from generated B params and purchased list")
    costs = price(masses)
    real = {key: artifacts[f"gates.t29h.real.{key}.json"]["gates"][0] for key in ("a_std", "b")}
    variants = {}
    for key in A_CASES:
        row = metrics_row(key, 37, masses[key], ind_a[key], g_a[key], real["a_std"])
        row.update(no_priority_cycle_s={n: control[key][n]["cycle_s"] for n in DENSITIES},
                   delta_without_priority_s={n: control[key][n]["delta_without_priority_s"] for n in DENSITIES},
                   cost_delta_RUB=0, cross_check_dt_s=max(abs(value["dt_without_press_s"]) for value in cross[key].values()))
        variants[key] = row
    for motor, key in ((37, "b"), (30, "b.30")):
        trial = screen[str(motor)][selected[str(motor)]]
        row = metrics_row("b", motor, masses[key], trial["independent"], None, real["b"])
        phases = phase_durations(trial["independent"][90], gated=False)
        limiting_phase = max(("approach", "press", "tail_group"), key=phases.get)
        price_saving = 0 if motor == 37 else costs["motor30_purchase_saving_RUB"]
        no_priority = {n: phase_data["b_without_priority"][str(motor)][str(n)]["cycle_s"] for n in DENSITIES}
        row.update(no_priority_cycle_s=no_priority,
                   delta_without_priority_s={n: no_priority[n] - trial["independent"][n]["cycle_s"] for n in DENSITIES},
                   gate_scale_lower_s=trial["gate_scale_lower_s"], gate_scale_upper_proxy_s=trial["gate_scale_upper_proxy_s"],
                   gate_scale_certified_upper_s=None, longest_serial_phase_ru=PHASE_LABELS[limiting_phase],
                   cost_delta_RUB=[x - price_saving for x in costs["known_delta_B_minus_A_RUB"]], cross_check_dt_s=None)
        variants[key] = row
    a, b = variants[A_REF], variants["b"]
    preferred = min(A_CASES, key=lambda key: max(variants[key][f"cycle_s_{n}"] for n in DENSITIES))
    pa = variants[preferred]
    max_dt = max(abs(x["dt_without_press_s"]) for x in cross[A_REF].values())
    max_rms = max(abs(x["rms_delta_kW"]) for x in cross[A_REF].values())
    a_min_s = max(pa[f"cycle_s_{n}"] for n in DENSITIES)
    b_min_s = max(b["gate_scale_lower_s"].values())
    strength_pass = (a["nominal_force_N"] >= 1_520_000 and b["nominal_force_N"] >= 1_520_000
                     and max(a["nominal_header_bar"], b["nominal_header_bar"]) <= 300
                     and b["hp_continuous_bar"] >= b["nominal_header_bar"])
    measure = {
        "Стандартный ряд и G-REAL": ("0 дробных покупных размеров, G-REAL A/B FAIL", "Стандартные размеры и подтверждённые образцы", False),
        "Цикл и мощность при двух плотностях": (f"A минимум {a_min_s:.3f} с, B от {b_min_s:.3f} с в шкале гейта",
                                                "≤5,95 с, ≤32 кВт RMS, ≤45 кВт пик", False),
        "Независимая сверка A125": (f"Макс. модуль Δt вне прессования {max_dt:.3f} с, ΔRMS по модулю {max_rms:.2f} кВт",
                                   "≤0,15 с и ≤1,5 кВт", max_dt <= .15 and max_rms <= 1.5),
        "Усилие, давление, длительный номинал ВД B": (f"1,520 МН, {a['nominal_header_bar']:.2f} / {b['nominal_header_bar']:.2f} бар, ВД 280 бар",
                                                    "≥1,52 МН, ≤300 бар, ВД ≥ рабочего", strength_pass),
        "Масса в сравнении с v2 и BP500": (f"B − A125 {b['total_delta_kg_vs_A']:+.0f} кг, B до {b['machine_at_frame_budget_kg']:.0f} кг по квоте рамы",
                                          "Разбивка с источниками, C-MASS ≤4450 кг", b["machine_at_frame_budget_kg"] <= 4450),
        "Сложность, цена и рекомендация": (f"A {pa['valves_ge_NG25']} / B {b['valves_ge_NG25']} крупных позиций с резервом, A{pa['fast_bore_mm']} кандидат",
                                           "C-HSCH-01 до 12, порядок цены и выбор", max(pa["valves_ge_NG25"], b["valves_ge_NG25"]) <= 12),
        "Воспроизводимость и UTF-8": ("Два прогона обоих расчётов совпали, UTF-8", "Совпадение, 0 двойных знаков вопроса", True),
    }
    acceptance = {criterion: {"value": value, "limit": limit, "pass": passed}
                  for criterion, (value, limit, passed) in measure.items()}
    priority = dict(priority_peak_L_min=max(x["priority_peak_L_min"] for x in ind_a[A_REF].values()),
                    a_inlet_peak_L_min=max(x["tail_inlet_peak_L_min"] for x in ind_a[A_REF].values()),
                    b_inlet_peak_L_min=max(x["tail_inlet_peak_L_min"] for x in screen["37"][selected["37"]]["independent"].values()),
                    manufacturer_qualified=False, assumed_loss_bar=5)
    metrics = dict(task="T-2.9h", round=2, status="STOP", recommendation=preferred, priority=priority,
                   variants=variants, cross_check_dt_s=max_dt, cross_check_rms_delta_kW=max_rms, acceptance=acceptance)
    subset = {name: [{"gate": row["id"], "status": row["status"], "value": row["value"]} for row in file["gates"]]
              for name, file in artifacts.items()}
    diag = json.loads(run_python("diagnose.py"))
    analysis = dict(independent_A=ind_a, gate_A=g_a, cross_check=cross, control_without_priority=control,
                    b_screening=screen, b_without_priority=phase_data["b_without_priority"], b_selected_rods_mm=selected, b_fastest_rods_at_each_motor_mm=fastest_rods_at_each_motor,
                    mass=masses, cost=costs,
                    press_diagnostic=diag, force_250_at_300_no_losses_N=area_mm2(250)*30)
    dump(HERE / "results.json", metrics | {"analysis": analysis, "gate_artifacts": subset})
    write(HERE / "compare.yaml", metrics | {"costs": costs, "gate_artifacts": subset})
    (ROOT / "report.md").write_text(make_report(metrics, analysis), encoding="utf-8")
    dump(ROOT / "metrics.json", metrics)
    checks = dict(status="STOP", round=2, python=sys.version.split()[0], gates=subset,
                  engine_commands={
                      "force_dose_cycle": "python -B ops/gates/calc_gates.py --params <params> --criteria ops/criteria/design_criteria.yaml --gates G-PFACE,G-DOSE,G-CYCLE --out <gate-json>",
                      "b_force_dose": "python -B calc/T-2.9h/gate_b.py",
                      "real": "python -B ops/gates/real_gate.py --list <purchased> --criteria ops/criteria/design_criteria.yaml --standards ops/gates/standards --out <gate-json>",
                  },
                  repeats={"phase_check.py": phase_check, "mass.py": mass_check},
                  checks=dict(procurement_schema="PASS", json_yaml_svg_parse="PASS", python_sources_compile="PASS",
                              utf8="PASS", double_question_mark_count=0, b_cycle_topology_supported=False,
                              priority_cartridge_qualified=False, cross_check=measure["Независимая сверка A125"][2]),
                  invocation_B="CLI вернул ERROR. G-PFACE/G-DOSE через gate_b.py, цикл независимо.")
    dump(ROOT / "self_check.json", checks)
    checks["checked_files"] = check_files()
    dump(ROOT / "self_check.json", checks)
    check_files()


if __name__ == "__main__":
    main()
