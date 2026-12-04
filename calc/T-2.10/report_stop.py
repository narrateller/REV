"""Reproduce the acceptance conflict and publish the T-2.10 stop report."""

from hashlib import sha256
import json
import math
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

import yaml


ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
CRITERIA = Path("ops/criteria/design_criteria.yaml")
MASS_TREE = Path("calc/T-1.9d/mass_tree.json")
PARAMS = Path("calc/T-1.9d/params/params.a2-0_base.yaml")
GEOM_GATE = Path("ops/gates/geom_gates.py")
FREECADCMD = os.environ.get("REV_FREECADCMD", "E:/Tools/FreeCAD-1.1/bin/freecadcmd.exe")
MASS_DELTA_LIMIT_PCT = 1.0  # TASK.md


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def read_yaml(path):
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
                    encoding="utf-8", newline="\n")


def probe_mass(mass_kg, lower_kg, limits):
    cases = [
        ("below_target", limits["target_kg"] - 1, "PASS"),
        ("minimum_reconciled", lower_kg, "WARN"),
        ("reference", mass_kg, "WARN"),
        ("above_limit", limits["max_kg"] + 1, "FAIL"),
    ]
    with TemporaryDirectory(prefix="rev-t210-mass-") as directory:
        work = Path(directory)
        paths = {name: work / f"{name}.FCStd" for name, _, _ in cases}
        macro = work / "build_mass_probe.py"
        macro.write_text(
            """import json, os
from pathlib import Path
import FreeCAD as App
import Part

for path, mass_kg in json.loads(os.environ["REV_T210_MASS_PROBE"]):
    doc = App.newDocument("MassProbe")
    # A solid test coupon at the gate's default density. It has no A2-0 geometry.
    thickness_mm = mass_kg / (7850 * 1e-9 * 1000 * 1000)
    doc.addObject("Part::Feature", "MassProbeBlock").Shape = Part.makeBox(1000, 1000, thickness_mm)
    doc.recompute()
    doc.saveAs(path)
    App.closeDocument(doc.Name)
os._exit(0)
""", encoding="utf-8", newline="\n",
        )
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
        env["REV_T210_MASS_PROBE"] = json.dumps([(str(paths[key]), m) for key, m, _ in cases])
        cmd = [FREECADCMD, "--user-cfg", str(work / "user.cfg")]
        subprocess.run([*cmd, str(macro)], cwd=ROOT, env=env, check=True, timeout=30)
        results = {}
        for key, input_kg, expected in cases:
            output = work / f"{key}.json"
            env["REV_GATE_ARGS"] = json.dumps({
                "model": str(paths[key]), "roles": None, "poses": None,
                "criteria": CRITERIA.as_posix(), "out": str(output), "gates": ["G-MASS"],
            })
            run = subprocess.run([*cmd, GEOM_GATE.as_posix()], cwd=ROOT, env=env, timeout=30)
            report = read_json(output)
            gate, = report["gates"]
            if (report["criteria_version"] != 7 or gate["status"] != expected
                    or run.returncode != int(expected == "FAIL")
                    or not math.isclose(gate["value"], input_kg, abs_tol=1e-8)):
                raise ValueError(f"{key}: {gate}")
            results[key] = dict(input_kg=input_kg, measured_kg=gate["value"],
                                status=gate["status"], exit_code=run.returncode)
    return dict(purpose="Проверка логики штатного гейта на временных телах FreeCAD",
                freecad_version=report["freecad_version"], criteria_version=report["criteria_version"],
                gate=GEOM_GATE.as_posix(), limits_kg=limits, cases=results)


def main():
    criteria = read_yaml(ROOT / CRITERIA)["criteria"]
    mass_tree = read_json(ROOT / MASS_TREE)
    mass_ref_kg = mass_tree["total_kg"]
    mass_items_kg = [mass_kg for group in mass_tree["items"].values() for mass_kg in group.values()]
    assert math.isclose(math.fsum(mass_items_kg), mass_ref_kg, rel_tol=0, abs_tol=1e-8)
    mass_limits = {k: criteria["C-MASS-01"][k] for k in ("target_kg", "max_kg")}
    lower_kg = mass_ref_kg * (1 - MASS_DELTA_LIMIT_PCT / 100)
    upper_kg = min(mass_ref_kg * (1 + MASS_DELTA_LIMIT_PCT / 100), mass_limits["max_kg"])
    delta_at_pass_pct = (mass_limits["target_kg"] / mass_ref_kg - 1) * 100
    if lower_kg <= mass_limits["target_kg"]:
        raise ValueError("Mass acceptance ranges intersect")
    probe = probe_mass(mass_ref_kg, lower_kg, mass_limits)
    if "--mass-probe-only" in sys.argv[1:]:
        print(json.dumps(probe, ensure_ascii=False, indent=2))
        return

    previous_hashes = read_json(ROOT / "calc/T-1.9d/gate_replay.json")["runs"][0]["gate_sha256"]
    cycle_inputs = {}
    cycles_s = {}
    for density in (90, 160):
        name = f"gates.t210.base.{density}.json"
        result = read_json(ROOT / name)
        statuses = {gate["id"]: gate["status"] for gate in result["gates"]}
        assert result["criteria_version"] == 7 and statuses == dict.fromkeys(
            ("G-PFACE", "G-DOSE", "G-CYCLE"), "PASS")
        cycle_gate = next(g for g in result["gates"] if g["id"] == "G-CYCLE")
        cases = {case["bulk_density_kg_m3"]: case for case in cycle_gate["details"]["feed_overlap_by_density"]}
        assert {k: case["status"] for k, case in cases.items()} == {90: "PASS", 160: "PASS"}
        cycles_s[density] = cases[density]["cycle_s"]
        digest = sha256((ROOT / name).read_bytes()).hexdigest()
        cycle_inputs[density] = dict(output=name, input=result["input"], statuses=statuses,
                                     exit_code=0, sha256=digest,
                                     matches_T19d_replay=digest == previous_hashes[f"a2-0_base.{density}"],
                                     cycle_by_density_s={k: case["cycle_s"] for k, case in cases.items()})
    assert all(proof["cycle_by_density_s"] == cycles_s for proof in cycle_inputs.values())
    cap_dead_L = read_yaml(ROOT / PARAMS)["cycle_model"]["oil"]["cap_dead_L"]
    material = read_yaml(HERE / "plate_sheet.yaml")["material"]
    env_limit = criteria["C-ENV-01"]["max_mm"]
    geom_missing = ["G-ENV", "G-COLL", "G-FEED", "G-CLEAR"]
    acceptance = {
        "G-ENV во всех позах": dict(value=None, limit="PASS, " + " × ".join(map(str, env_limit)) + " мм", pass_=False),
        "G-COLL, G-FEED, G-CLEAR": dict(value=None, limit="PASS или обоснованное исключение G-CLEAR", pass_=False),
        "G-MASS и построчная сверка": dict(value=f"WARN в диапазоне {lower_kg:.2f}–{upper_kg:.2f} кг",
                                          limit=f"PASS, ≤ {mass_limits['max_kg']} кг, |Δ| ≤ {MASS_DELTA_LIMIT_PCT:g} %", pass_=False),
        "V_out и расчётные гейты": dict(value=f"V_out не измерен. На базе три PASS, цикл {cycles_s[90]:.4f} / {cycles_s[160]:.4f} с",
                                        limit="Расхождение ≤ 2 %, три PASS на v7 при 90 и 160 кг/м³", pass_=False),
        "Мастер-размеры, интерфейсы, лист": dict(value="Мастер-файл не выпущен. Лист TBD, узел STOP",
                                                 limit="Источники, КД пп. 1–3, марка с сертификатом или TBD", pass_=False),
        "Геометрические гейты скелета через freecadcmd": dict(value="Прогон G-MASS на контрольных телах",
                                                              limit="Прогон модели A2-0 с ролями и позами", pass_=False),
        "Двойная сборка и отчёты UTF-8": dict(value="Сборка не начата. Отчёт и метрики UTF-8, 0 пар знаков вопроса",
                                              limit="Побайтное совпадение, UTF-8, 0 пар знаков вопроса", pass_=False),
    }
    for row in acceptance.values():
        row["pass"] = row.pop("pass_")
    rows = "\n".join(
        f"| {key} | {row['value'] or 'Не проверено'} | {row['limit'].replace('|', '\\|')} | "
        f"{'PASS' if row['pass'] else 'FAIL'} |" for key, row in acceptance.items()
    )
    report = f"""## Итог
**STOP** — интервал массы по карточке целиком выше порога PASS штатного G-MASS.

| Критерий приёмки карточки | Значение | Предел | PASS/FAIL |
|---|---|---|---|
{rows}

## Масса и основание для остановки

D-OP-36 и C-MASS-01 v7 задают цель 4000 кг и предел 4300 кг. D-GK-46 выпускает базу {mass_ref_kg:.2f} кг. По `calc/T-1.9d/mass_tree.json#total_kg` сверка ±1 % с учётом предела допускает {lower_kg:.2f}–{upper_kg:.2f} кг. Штатный `ops/gates/geom_gates.py#mass` даёт PASS при массе до 4000 кг включительно, WARN выше 4000 кг и до 4300 кг включительно, FAIL выше 4300 кг. Даже 4000 кг дают отклонение {delta_at_pass_pct:.2f} %. Запас базы до предела составляет {mass_limits['max_kg'] - mass_ref_kg:.2f} кг. На контрольных телах FreeCAD 1.1.4 штатный гейт вернул WARN как при {lower_kg:.2f} кг, так и при {mass_ref_kg:.2f} кг.

Для возобновления нужен ответ ГК, допустим ли в карточке T-2.10 статус WARN при массе ≤ 4300 кг и построчной сверке ±1 %. Скелет, трассы, интерфейсы и ведомость тел не выпущены. Геометрические гейты на машине и проверка повторной сборки остаются открытыми.

## Базовый цикл

G-PFACE, G-DOSE и G-CYCLE прошли на обоих исходных файлах параметров T-1.9d и критериях v7. Цикл составляет {cycles_s[90]:.4f} с при 90 кг/м³ и {cycles_s[160]:.4f} с при 160 кг/м³. Использован исходный `cap_dead_L = {cap_dead_L:.9f}` л. Влияние трасс и податливости скелета на цикл пока не определено. Результаты сохранены в `gates.t210.base.90.json` и `gates.t210.base.160.json`.

## Лист задней плиты

Отдельный STOP по выпуску узла. Для листа толщиной 200 мм требуется сертификат партии с Rp0,2 ≥ 265 МПа и Rm ≥ 450 МПа. На найденные позиции такой сертификат в открытых источниках не найден. Статус материала по карточке — `{material}`.

- МПС (Санкт-Петербург) указывает лист 09Г2С 200 × 2000 × 3000 мм и ГОСТ 5520/19281, цена по запросу. Е-Металл Поставка (Екатеринбург) указывает 09Г2С-15 200 × 1800 × 1580 мм, расчётно 125 000 ₽/т на 17.11.2026. Остаток в карточке 0,101 т при массе целого листа 4,465 т. [Карточки продавцов](https://tula.e-metall.ru/list/list-stalnoj/filter/thickness-200/mark-09%D0%932%D0%A1/)
- Nikasteel (КНР) указывает сортамент S235JR–S355J2 до 200 мм по EN 10025-2 и сертификат 3.1 при поставке. Остаток и цена S355J2 на 200 мм не опубликованы. Для S355J2 на 200 мм по EN 10025-2:2019 нормативные ReH ≥ 285 МПа и Rm 450–600 МПа. [Каталог поставщика](https://www.nikasteel.com/plate), [декларация Marcegaglia Plates](https://www.quality.marcegaglia.com/wp-content/uploads/2025/11/1.0577_S355J2-EN-1.pdf#page=2)

Источники проверены 04.12.2026. Данные и статусы сертификатов приведены в `calc/T-2.10/plate_sheet.yaml` и `calc/T-2.10/sources.yaml`.
"""
    metrics = dict(
        status="STOP", acceptance=acceptance, envelope_mm=None, envelope_per_pose_mm=None,
        mass_skeleton_kg=None, mass_tree_kg=mass_ref_kg, mass_delta_pct=None,
        reconciled_mass_range_kg=[lower_kg, upper_kg],
        mass_gate_pass_max_kg=mass_limits["target_kg"], mass_gate_status_at_reference=probe["cases"]["reference"]["status"],
        mass_delta_at_pass_ceiling_pct=delta_at_pass_pct, bodies_count=None, coll_max_mm3=None,
        feed_window_mm2=None, clear_max_mm=None, hopper_opening_height_mm=None,
        V_out_L=None, V_out_L_method2=None, cap_dead_L_used=cap_dead_L,
        cycle_s_90=cycles_s[90], cycle_s_160=cycles_s[160], cycle_scope="T-1.9d base parameters",
        interfaces_count=None, min_moving_clearance_mm=None, rear_plate_material=material, rear_plate_Rm_MPa=None,
    )
    (ROOT / "report.md").write_text(report, encoding="utf-8", newline="\n")
    write_json(ROOT / "metrics.json", metrics)
    text_checks = {name: dict(encoding="utf-8", replacement_runs=(ROOT / name).read_text(
        encoding="utf-8").count("?" + "?")) for name in ("report.md", "metrics.json")}
    assert all(check["replacement_runs"] == 0 for check in text_checks.values())
    write_json(ROOT / "self_check.json", dict(
        status="STOP", python_version=sys.version.split()[0], mass_gate_control=probe, calculation_gates=cycle_inputs,
        mass_tree_reference=dict(input=MASS_TREE.as_posix(), row_count=len(mass_items_kg),
                                 row_sum_kg=math.fsum(mass_items_kg), declared_total_kg=mass_ref_kg),
        skeleton_gates=dict.fromkeys([*geom_missing, "G-MASS"], "NOT_RUN"),
        double_skeleton_build="NOT_RUN", oil_volume_replay="NOT_RUN", mass_ledger_replay="NOT_RUN",
        text_checks=text_checks,
    ))


if __name__ == "__main__":
    main()
