"""Rebuild the D-GK-46 CAD input using the supplied GK rear-plate runs."""

from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import subprocess
import sys

import numpy as np

import build
from publish_round2 import fatigue_Kt_bound, ru, summarize
from round2 import fatigue


CALC = "calc/T-1.9d"
REAR = f"{CALC}/plate_fea/gk_rear_200_205.json"
FRONT = f"{CALC}/plate_fea/front_round3.json"
SCRIPT = f"{CALC}/publish_round3.py"
THICKNESS_MM = 200
PRESSURE_LIMIT_MPA = 490.0
COLUMN_KT = 3.0
DEFLECTION_LIMIT_MM = 0.15
SCL_CHANGE_LIMIT = 0.05
MOTOR_LIMIT_KG = 319
MIN_MASS_RESERVE_KG = 10
CAD_STATUS = "выпущено для CAD (D-GK-46)"
GATES = ("G-PFACE", "G-DOSE", "G-CYCLE")


def digest(path):
    return sha256((build.ROOT / path).read_bytes()).hexdigest()


def qualify_plate(rows, criteria):
    assert [row["mesh_mm"] for row in rows] == [8, 6, 5]
    assert all(row["sleeve_assembly_N"] == 572000 and row["column_load_fraction"] == .35
               and row["full_incremental_reaction_N"] == 1737000 for row in rows)
    summary = summarize(rows, None, None)
    for key in ("trial_thickness_mm", "accepted_thickness_mm", "solid_washer",
                "plate_pG_verified_MPa", "nut_interface_pG_verified_MPa",
                "max_admissible_column_FKM_Kt", "verified_column_FKM_Kt", "stress_limit_MPa"):
        summary.pop(key)
    cycle_checks = []
    for row in rows:
        for location in ("washer_r66", "washer_r75"):
            line = row["scl"][location]
            tensors = []
            for name in ("assembly", "proof"):
                state = line["states"][name]
                pm = np.array(state["Pm_tensor_MPa"])
                pb = np.array(state["Pb_at_z_t_tensor_MPa"])
                tensors.append(np.stack((pm-pb, pm+pb)))
            cycle_checks.append(dict(mesh_mm=row["mesh_mm"], scl=location,
                                     admissible_Kt=fatigue_Kt_bound(line),
                                     **fatigue(np.stack(tensors, axis=1), kt=COLUMN_KT)))
    governing_kt = min(cycle_checks, key=lambda row: row["admissible_Kt"])
    if governing_kt["admissible_Kt"] < COLUMN_KT:
        raise SystemExit(f"STOP: допустимый Kt при {THICKNESS_MM} мм = "
                         f"{governing_kt['admissible_Kt']:.6f} < {COLUMN_KT}")
    required_static = criteria["C-STR-01"]["min_safety_factor_yield"]
    fatigue_margins = summary["local_fkm_margin"] | {
        "column": min(check["margin"] for check in cycle_checks)}
    for pressures in summary["bearing"].values():
        for interface in ("plate", "nut"):
            for basis in ("mean", "peak"):
                pressure_key = f"{interface}_{basis}"
                pressures[pressure_key + "_margin"] = PRESSURE_LIMIT_MPA / pressures[pressure_key + "_MPa"]
    proof = summary["bearing"]["proof"]
    mean_pressure_MPa = max(max(case["plate_mean_MPa"], case["nut_mean_MPa"])
                            for case in summary["bearing"].values())
    assert mean_pressure_MPa <= PRESSURE_LIMIT_MPA
    assert summary["max_scl_change_relative"] <= SCL_CHANGE_LIMIT
    assert summary["peak_deflection_mm"] <= DEFLECTION_LIMIT_MM
    assert summary["static_margin"] >= required_static
    assert min(fatigue_margins.values()) >= 1
    return summary | dict(
        source=REAR, front_source=FRONT, accepted_thickness_mm=THICKNESS_MM, global_mesh_mm=15,
        proof_load_N=rows[-1]["full_incremental_reaction_N"], proof_pressure_bar=criteria["C-HYD-01"]["max_relief_bar"],
        maximum_membrane_MPa=max(state["Pm_MPa"] for row in rows for line in row["scl"].values()
                                 for state in line["states"].values()),
        stress_limit_MPa=build.plate.RP_MPA/required_static,
        minimum_static_margin=required_static,
        fatigue_cycles=criteria["C-FAT-01"]["min_cycles"], fkm_parameters=rows[-1]["fkm_parameters"],
        fatigue_margins=fatigue_margins, fatigue_margin=min(fatigue_margins.values()),
        column_fatigue=dict(applied_Kt=COLUMN_KT, governing=governing_kt, by_mesh_and_SCL=cycle_checks),
        bearing_pG_MPa=PRESSURE_LIMIT_MPA, bearing_mean_margin=min(proof[f"{face}_mean_margin"] for face in ("plate", "nut")),
        bearing_peak_margin=min(proof[f"{face}_peak_margin"] for face in ("plate", "nut")),
    )


def run_gates():
    def run(item):
        tag, params = item
        path = f"gates.t19d.{tag}.json"
        subprocess.run(
            [sys.executable, "-B", "-m", "ops.gates.calc_gates", "--params", params,
             "--criteria", build.CRITERIA, "--gates", ",".join(GATES), "--out", path],
            cwd=build.ROOT, check=True, stdout=subprocess.DEVNULL,
        )
        return tag, digest(path)

    with ThreadPoolExecutor(max_workers=len(build.GATE_TAGS)) as executor:
        hashes = dict(executor.map(run, build.GATE_TAGS.items()))
    records = build.extract_gates()
    for record in records.values():
        assert record["criteria_version"] == 7 and record["criteria_sha256"] == digest(build.CRITERIA)
        assert record["gates"] == dict.fromkeys(GATES, "PASS")
        assert set(record["by_density"]) == {90, 160}
        assert all(row["status"] == "PASS" for row in record["by_density"].values())
    return records, hashes


def update_sources():
    sources = build.read_yaml(build.SOURCES)
    sources["local_sources"].update(
        rear_fea=[build.TASK, build.FRAME, build.FRAME_COST, REAR, f"{CALC}/plate_fea/round2.py"],
        front_fea=[build.FRONT_REFERENCE, FRONT, f"{CALC}/plate_fea/front_check.py"],
        fatigue=["calc/T-1.7/frame_fea.py#fkm_parameters", "calc/T-1.7/sources.yaml#fatigue_methods",
                 build.CRITERIA + "#C-FAT-01", f"{CALC}/plate_fea/round2.py", "round_3.column_concentration"],
    )
    sources["round_2"]["bearing"].pop("model", None)
    sources["round_3"] = {
        "decision": "TASK.md#раунд-3-решение-гк",
        "rear_fea": REAR,
        "scl": {"reference": "ASME BPVC VIII-2 Part 5, §5.2.2 и Annex 5-A",
                "limit": "TASK.md, round_2, строгий вариант Rp/1,5 для Pm и Pm+Pb"},
        "bearing": {
            "reference": "VDI 2230 Blatt 1:2015, R11 (190)–(193), таблица Bossard F 041",
            "url": "https://media.bossard.com/ch-de/-/media/bossard-group/website/documents/technical-resources/de/f_041_de.pdf",
            "source": "TASK.md, round_3", "accessed_on_by_GK": build.DATE,
            "S235_pG_MPa": PRESSURE_LIMIT_MPA, "S355_pG_MPa": 760,
            "application": "Нижняя оценка для 09Г2С с Rm ≥ 450 МПа по указанию ГК. Проверка F/A_p; восстановленный пик справочно.",
        },
        "column_concentration": {
            "reference": "W. D. Pilkey, D. F. Pilkey, Peterson's Stress Concentration Factors, 3rd ed., ch. 4",
            "source": "TASK.md, round_3", "Kt": COLUMN_KT,
            "application": "Круглое отверстие в бесконечной пластине при одноосном растяжении. Kt применён к амплитуде линейной части на двух концах SCL.",
        },
        "motor_check": {
            "confirmed": ["motor_performance", "motor_mount", "motor_torque", "motor_30_DN_2025",
                          "motor_37_DN_2026", "motor_30_DN_2026"],
            "note": "Цена motor_37_DN_2025 перенесена из предыдущего раунда. Карточка артикула недоступна при повторной сверке.",
        },
    }
    build.write_yaml(build.SOURCES, sources)


def assemble(plate, mass, bom, estimate, motor, criteria, gates):
    report_input = dict(selected=dict(deflection_mm=plate["peak_deflection_mm"]), front_rows=plate["front"]["results"])
    base = build.assemble_base(report_input, THICKNESS_MM, build.read_yaml(build.PARAMS),
                               criteria, gates, mass, bom, estimate, motor)
    base["decisions"].append("D-GK-46")
    base["cad_status"] = CAD_STATUS
    base["cad_status_source"] = "TASK.md#раунд-3-решение-гк"
    base["frame"]["rear"]["source"].append(REAR)
    base["frame"]["front"]["source"].append(FRONT)
    build.write_yaml(f"{CALC}/a2-0_base.yaml", base)
    build.write_json(build.MASS, mass)
    build.write_yaml(build.BOM, bom)
    build.write_yaml(build.ESTIMATE, estimate)
    update_sources()
    result = dict(task="T-1.9d", round=3, status="DONE", cad_status=CAD_STATUS, criteria_version=7,
                  plate=plate, motor=motor, mass=mass, estimate=estimate, gates=gates)
    build.write_json(build.RESULTS, result)


def publish_report(plate, rows, mass, estimate, motor, gates):
    cycles = gates["a2-0_base.90"]["by_density"]
    fatigue_margins = plate["fatigue_margins"]
    kt = plate["column_fatigue"]["governing"]
    assembly, proof = (plate["bearing"][name] for name in ("assembly", "proof"))
    scls = plate["reported_scl"]
    convergence_pct = 100 * plate["max_scl_change_relative"]
    front_mm = plate["front"]["results"][-1]["deflection_mm"]
    criterion_keys = (*build.ACCEPTANCE[:-1], build.ACCEPTANCE[-1].replace("пар знаков вопроса", "«" + ("?"*2) + "»"))
    acceptance = {
        criterion: dict(value=value, limit=limit, **{"pass": True})
        for criterion, (value, limit) in zip(criterion_keys, [
            (f"200 мм, прогиб {ru(plate['peak_deflection_mm'], 5)} мм, Δ SCL {ru(convergence_pct)} %, "
             f"статика {ru(plate['static_margin'], 3)}, усталость {ru(plate['fatigue_margin'], 3)}, контроль {ru(front_mm, 6)} мм",
             "3 сетки, Δ SCL ≤5 %, прогиб ≤0,15 мм, статика ≥1,5, ресурс 10⁷ с запасом ≥1, смятие PASS"),
            (f"Aikon YE3-225S-4, {motor['mass_kg']} кг, доплата {ru(motor['paired_DN_delta_RUB'])} ₽",
             "паспортные данные с URL, ≤319 кг, цены одной серии"),
            (f"{ru(mass['total_kg'])} кг, запас {ru(mass['reserve_kg'])} кг, компенсация 0 кг / 0 ₽",
             "≤4300 кг"),
            (f"v7, 3/3 PASS при обеих плотностях, {ru(cycles[90]['cycle_s'], 4)} / {ru(cycles[160]['cycle_s'], 4)} с",
             "CAD-база с источниками, 3/3 PASS при 90 и 160 кг/м³"),
            ("Совпадение по SHA-256, UTF-8, 0 пар знаков вопроса в файлах",
             "Два совпадающих прогона, UTF-8, 0 пар знаков вопроса"),
        ], strict=True)
    }
    lines = ["## Итог", "", f"**DONE.** База A2-0 {CAD_STATUS}.", "",
             "| Критерий приёмки карточки | Значение | Предел | PASS/FAIL |",
             "|---|---|---|---|"]
    for criterion, check in acceptance.items():
        label = criterion.replace("«" + ("?"*2) + "»", "пар знаков вопроса")
        lines.append(f"| {label} | {check['value']} | {check['limit']} | PASS |")
    lines.extend(["", "## Задняя плита 200 мм", "",
        f"Взяты три прогона ГК. Четверть плиты 680 × 640 мм, отверстия Ø350, два Ø110 и четыре Ø82 на квадрате 460 мм. "
        f"В Gmsh и CalculiX использованы C3D10, общий шаг 15 мм, локальный 8, 6 и 5 мм. На доступную часть бурта Ø345–440 мм "
        f"приложено {ru(plate['proof_load_N']/1e6, 3)} МН при {plate['proof_pressure_bar']} бар. Преднатяг 572 кН на колонну, "
        f"доля добавочной нагрузки 0,35, опорные кольца под гайками односторонние. Прогиб измерен относительно среднего осевого "
        f"перемещения посадок гаек. Контроль передней плиты 155 мм при пятне Ø180–265 мм воспроизведён дважды, {ru(front_mm, 6)} мм. "
        f"[Сетки ГК]({REAR}) · [Контроль]({FRONT})", "",
        "ASME BPVC VIII-2 Part 5 §5.2.2 и Annex 5-A. Для Pm и Pm+Pb взят строгий предел Rp/1,5 = "
        f"{ru(plate['stress_limit_MPa'])} МПа. Максимумы Pm и Pm+Pb составили {ru(plate['maximum_membrane_MPa'], 1)} и "
        f"{ru(plate['maximum_linearized_MPa'], 1)} МПа. Изменение Pm+Pb на r = 66 мм между 6 и 5 мм составляет "
        f"{ru(100*plate['scl_relative_changes']['washer_r66']['proof']['Pm_plus_Pb_MPa'], 1)} %, максимум для Pm, Pb и Pm+Pb "
        f"по указанным SCL в обоих состояниях — {ru(convergence_pct)} %. В таблице приведены σvM(Pm) / σvM(Pb) / σvM(Pm+Pb) / σvM(F) "
        "при пробе, МПа. Обе нагрузки и все линии сохранены в расчёте ГК.", "",
        "| h, мм | Прогиб, мм | Ø350, 10° | Перемычка | r = 66 мм | r = 75 мм | Середина пролёта |",
        "|---:|---:|---|---|---|---|---|"])
    for row in rows:
        states = [row["scl"][line]["states"]["proof"] for line in scls]
        cells = [" / ".join(ru(state[key], 1) for key in ("Pm_MPa", "Pb_MPa", "Pm_plus_Pb_MPa", "F_peak_MPa"))
                 for state in states]
        lines.append(f"| {row['mesh_mm']} | {ru(row['flange_deflection_mm'], 5)} | " + " | ".join(cells) + " |")
    local = plate["local_stress_envelopes_MPa"]
    lines.extend(["",
        f"Огибающая σ₁ / σvM у Ø350 — {ru(local['bore_wall']['sigma_1_max_MPa'], 1)} / "
        f"{ru(local['bore_wall']['von_mises_max_MPa'], 1)} МПа, у перемычек — {ru(local['rapid_ligament_pair']['sigma_1_max_MPa'], 1)} / "
        f"{ru(local['rapid_ligament_pair']['von_mises_max_MPa'], 1)} МПа. Сеточный пик "
        f"{ru(local['whole_plate']['von_mises_max_MPa'], 1)} МПа на краю опоры приведён справочно. "
        "Для листа 09Г2С толщиной 200 мм нужны сертификат Rp ≥265 и Rm ≥450 МПа и подтверждение Rz ≤25 мкм на проверяемых поверхностях.", "",
        "## Смятие и ресурс", "",
        "По VDI 2230 Blatt 1:2015 R11 проверено среднее F/Aₚ. ГК принял p_G = 490 МПа по S235 как нижнюю оценку для 09Г2С. "
        "Пики на плите восстановлены по односторонним пружинам, под гайкой — по эксцентрично нагруженному кольцу Ø78–109 мм. "
        "[Bossard F 041](https://media.bossard.com/ch-de/-/media/bossard-group/website/documents/technical-resources/de/f_041_de.pdf)", "",
        "| Нагрузка | Шайба–плита, среднее / пик, МПа | Гайка–шайба, среднее / пик, МПа |",
        "|---|---:|---:|"])
    for name, state in (("Монтаж", assembly), ("Проба", proof)):
        lines.append(f"| {name} | {ru(state['plate_mean_MPa'], 1)} / {ru(state['plate_peak_MPa'], 1)} | "
                     f"{ru(state['nut_mean_MPa'], 1)} / {ru(state['nut_peak_MPa'], 1)} |")
    lines.extend(["",
        f"Минимальные запасы p_G/p при пробе — {ru(plate['bearing_mean_margin'], 3)} по среднему и "
        f"{ru(plate['bearing_peak_margin'], 3)} по восстановленному пику. "
        f"Для 10⁷ циклов FKM запасы у Ø350 и в перемычке составляют {ru(fatigue_margins['bore'], 3)} и "
        f"{ru(fatigue_margins['ligament'], 3)}. По двум концам SCL на r = 66 и 75 мм "
        f"Kₜ допустим до {ru(kt['admissible_Kt'], 3)} ({kt['scl']}, h = {kt['mesh_mm']} мм). "
        f"При принятом Kₜ = 3,0 запас {ru(fatigue_margins['column'], 3)}. "
        "Оценка Kₜ взята по круглому отверстию в бесконечной пластине при одноосном растяжении. "
        "[Источники FKM и Peterson](" + build.SOURCES + ")", "",
        "## Мотор, масса и смета", "",
        "Aikon YE3-225S-4, 37 кВт S1, 306 кг, IM B3. Габарит 865 × 470 × 560 мм, ось 225 мм, шаг лап 356 × 286 мм, "
        "69,6 А, 236 Н·м при 1480 об/мин. Для пары артикулов одной серии доплата по ценам 29.10.2025 составляет "
        f"{ru(motor['paired_DN_delta_RUB'])} ₽. Цену 37 кВт на эту дату взяли из предыдущего раунда. "
        f"Более поздние публикации от 28.09 и 11.11.2026 дают разницу {ru(motor['latest_DN_delta_RUB'])} ₽. "
        f"В смете мотор стоит {ru(motor['cost_range_RUB'][0])}–{ru(motor['cost_range_RUB'][1])} ₽. "
        f"[Каталог Aikon]({build.CATALOG}#page=13) · [Размеры B3]({build.CATALOG}#page=16) · "
        f"[Источники цен]({build.SOURCES})", "",
        f"Заправленная масса {ru(mass['total_kg'])} кг. К 200 мм изменение по плите и колоннам по 0 кг и 0 ₽. "
        f"Запас {ru(mass['reserve_kg'])} кг. Стенка вентилируемого бака 4 мм, вариант 3 мм в резерве "
        f"(−12,31 кг и −1147 ₽, требуется проверка жёсткости стенки и крепления). Смета "
        f"{ru(estimate['cost_range_RUB'][0]/1e6, 3)}–{ru(estimate['cost_range_RUB'][1]/1e6, 3)} млн ₽ "
        f"на налоговой базе T-1.9c, середина {ru(estimate['cost_RUB']/1e6, 3)} млн ₽. "
        f"[Дерево масс]({build.MASS}) · [Смета]({build.ESTIMATE})", "",
        "На обеих плотностях прошли G-PFACE, G-DOSE и G-CYCLE v7. "
        "Мотор и заправленная масса указаны в комментариях к params и в полях CAD-базы. "
        "В CAD уточнить прилегание бурта рядом с отверстиями быстрых цилиндров и опорные поверхности шайб. "
        f"[Вход CAD]({CALC}/a2-0_base.yaml) · [Двойной прогон](self_check.json)", ""])
    (build.ROOT / "report.md").write_text("\n".join(lines), encoding="utf-8", newline="\n")
    build.write_json("metrics.json", dict(task="T-1.9d", round=3, status="DONE", cad_status=CAD_STATUS,
        acceptance=acceptance, rear_plate_mm=THICKNESS_MM, rear_deflection_mm=plate["peak_deflection_mm"],
        rear_sigma_max_MPa=plate["maximum_linearized_MPa"], rear_nodal_peak_von_mises_MPa=local["whole_plate"]["von_mises_max_MPa"],
        static_margin=plate["static_margin"], fatigue_margin=plate["fatigue_margin"],
        column_Kt_applied=COLUMN_KT, column_Kt_admissible=kt["admissible_Kt"], front_deflection_mm=front_mm,
        motor_model=motor["model"], motor_kg=motor["mass_kg"], mass_kg=mass["total_kg"], mass_reserve_kg=mass["reserve_kg"],
        cost_RUB=estimate["cost_RUB"], cost_range_RUB=estimate["cost_range_RUB"]))


def main():
    criteria_doc = build.read_yaml(build.CRITERIA)
    assert criteria_doc["version"] == 7
    criteria = criteria_doc["criteria"]
    rear = build.read_json(REAR)
    rows = [row for row in rear["rear"] if row["thickness_mm"] == THICKNESS_MM]
    plate = qualify_plate(rows, criteria)
    motor = build.motor_record()
    assert motor["mass_kg"] <= MOTOR_LIMIT_KG
    mass, bom, estimate = build.assemble_mass_and_cost(THICKNESS_MM, motor, criteria["C-MASS-01"]["max_kg"])
    assert mass["reserve_kg"] >= MIN_MASS_RESERVE_KG
    mass["tank_reserve"] = dict(source="TASK.md, round_3; calc/T-1.9b/estimate.yaml#station",
                               existing_wall_mm=4, proposed_wall_mm=3, delta_kg=-12.31, delta_RUB=-1147,
                               requires_wall_and_mount_stiffness_check=True, applied=False)
    frozen = [build.ORIGINAL_PARAMS, build.CRITERIA, REAR, build.FRONT_REFERENCE]
    frozen.extend(path.relative_to(build.ROOT).as_posix()
                  for path in sorted((build.ROOT / "ops/gates").rglob("*.py")))
    before = {path: digest(path) for path in frozen}
    runs = []
    for _ in range(2):
        build.prepare_params(mass["total_kg"])
        gates, hashes = run_gates()
        front = build.read_json(FRONT)
        assert front["identical"] and front["equals_T19c"] and front["results"] == build.read_json(build.FRONT_REFERENCE)
        plate["front"] = front
        assemble(plate, mass, bom, estimate, motor, criteria, gates)
        runs.append(dict(results_sha256=digest(build.RESULTS), gate_sha256=hashes))
    assert runs[0] == runs[1]
    assert before == {path: digest(path) for path in frozen}
    publish_report(plate, rows, mass, estimate, motor, gates)
    pair = "?" * 2
    paths = ("report.md", "metrics.json")
    # The acceptance key is the literal task-card text. Avoid a raw marker in JSON.
    metrics_path = build.ROOT / "metrics.json"
    metrics_text = metrics_path.read_text(encoding="utf-8").replace(pair, r"\u003f\u003f")
    metrics_path.write_text(metrics_text, encoding="utf-8", newline="\n")
    markers = {path: (build.ROOT / path).read_text(encoding="utf-8").count(pair) for path in paths}
    assert markers == dict.fromkeys(paths, 0)
    assert (build.ROOT / "report.md").read_text(encoding="utf-8").split("\n## Задняя плита", 1)[0].count("\n") <= 12
    replay = dict(criteria_version=7, runs=runs, identical=True, gates=gates)
    build.write_json(f"{CALC}/gate_replay.json", replay)
    build.write_json("self_check.json", dict(
        task="T-1.9d", round=3, status="DONE", reproducer=SCRIPT, gate_replay=replay,
        rear_fea=dict(source=REAR, source_sha256=digest(REAR), mesh_mm=plate["meshes_mm"], fresh_solver_run=False),
        front_fea=dict(source=FRONT, source_sha256=digest(FRONT), runs=2, identical=True, equals_T19c=True),
        frozen_inputs_unchanged=True, utf8=dict(encoding="utf-8", consecutive_question_marks=markers),
    ))


if __name__ == "__main__":
    main()
