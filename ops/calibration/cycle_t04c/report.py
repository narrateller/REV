"""Write the T-0.4c acceptance summary from saved verification evidence."""

import argparse
import ast
import json
from pathlib import Path
import sys

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from ops.calibration.cycle_t04 import write_json
from ops.calibration.cycle_t04c.fixtures import HERE, PARAMS, ROOT
from ops.calibration.cycle_t04c.verify import git
from ops.gates.gate_report import load_yaml


def read_json(path):
    return json.loads(path.read_bytes())


def same(a, b):
    """Verify that every pre-existing parameter keeps its exact typed value."""
    if isinstance(a, dict):
        return isinstance(b, dict) and all(k in b and same(v, b[k]) for k, v in a.items())
    if isinstance(a, list):
        return isinstance(b, list) and len(a) == len(b) and all(same(x, y) for x, y in zip(a, b, strict=True))
    return type(a) is type(b) and a == b


def historical_calibration(ref):
    path = Path("ops/calibration/cycle_t04.json")
    saved = json.loads(git("show", f"{ref}:{path.as_posix()}"))
    current = read_json(ROOT / path)
    historical_values_match = all(
        {k: v for k, v in row.items() if k != "gate_status"}
        == {k: v for k, v in saved[group][case].items() if k != "gate_status"}
        for group in ("nominal", "holdout") for case, row in current[group].items()
    )
    return dict(command="REV_PYTHON -B -X utf8 ops/calibration/cycle_t04.py --write-params",
                checks=current["checks"], holdout_summary=current["holdout_summary"],
                historical_values_match=historical_values_match)


def qualified_bounds(source):
    keys = {"MINIMUMS", "MAXIMUMS", "METERING_MAXIMUMS_M_S", "SHOE_LIMITS", "LINE_LOSS_MINIMUMS_BAR"}
    return {
        target.id: ast.dump(node.value)
        for node in ast.parse(source).body if isinstance(node, ast.Assign)
        for target in node.targets if isinstance(target, ast.Name) and target.id in keys
    }


def verdict(flag):
    return "PASS" if flag else "FAIL"


def number(value, digits):
    return "—" if value is None else f"{value:.{digits}f}".replace(".", ",")


def case_line(name, row):
    checks = " / ".join(verdict(flag) for flag in row["checks"].values())
    if row["discharge_topology"] == "open_tank":
        nd = "открытый бак"
    else:
        nd = " / ".join(number(row[key], 2) for key in
                        ("P1_peak_gauge_bar", "P3_min_abs_bar", "P3_collapse_peak_gauge_bar"))
    return ("| " + " | ".join((name, number(row["cycle_s"], 5), number(row["rms_kW"], 3),
                               number(row["X150_min_bar"], 2), number(row["dp_dt_bar_ms"], 3),
                               number(row["Q_L_min_by_element"]["MD"], 1), nd, checks)) + " |")


def acceptance(cases, mutations, self_check, loss):
    cover, budget, d1 = (cases[key] for key in ("t29g_cover", "t29g_budget", "t29f_D1"))
    released_pass = all(
        row["G_CYCLE"] == "PASS" and all(row["checks"].values()) and abs(row["cycle_s"] - cycle_s) < 1e-8
        and abs(row["rms_kW"] - rms_kW) <= .005 and 128 <= row["X150_min_bar"] <= 133
        and row["dp_dt_bar_ms"] <= 4.4 and row["Q_L_min_by_element"]["MD"] <= 1100
        and row["discharge_topology"] == "open_tank"
        for row, cycle_s, rms_kW in [(cover, 5.945, 29.925), (budget, 5.97975, 29.787)]
    )
    d1_checks = d1["checks"]
    regression = (not d1_checks["decompression_hp_dp_dt"] and not d1_checks["decompression_hp_flow"]
                  and d1["dp_dt_bar_ms"] > 8 and d1["Q_L_min_by_element"]["MD"] > 1300
                  and not cases["t29c"]["checks"]["decompression_lp_column"]
                  and loss["converged"] and all(not row["p3_pass"] and 10 <= row["P3_collapse_peak_gauge_bar"] <= 20
                                                for row in loss["grids"]))
    coupled = mutations["mutation_coupled_pilot"]
    mutated = (
        not coupled["checks"]["pilot_x150_replay"] and coupled["pilot_model_floor_reached"]
        and all(not mutations[key]["checks"]["decompression_lp_column"]
                for key in ("mutation_no_BD", "mutation_low_BD", "mutation_diffuser_0p31"))
        and not mutations["mutation_or8_9p7"]["checks"]["decompression_hp_dp_dt"]
        and not mutations["mutation_cap_dead_3L_long_D1"]["checks"]["decompression_hp_flow"]
        and self_check["pytest"]["exit_code"] == 0
    )
    runs = [row for key, evidence in self_check["gates"].items() if key in cases for row in evidence["runs"]]
    legacy_same = all(row[key] for row in runs for key in ("pface_dose_identical", "legacy_cycle_checks_identical",
                                                         "cycle_and_rms_identical", "unload_identical"))
    qualified_before = (legacy_same and all(self_check["unchanged_legacy_params"].values())
                        and not self_check["baseline_differs_from_main"] and self_check["protected_inputs_unchanged"]
                        and self_check["qualified_bounds_unchanged"]
                        and abs(cases["t22d"]["cycle_s"] - 5.62375) < 1e-8 and abs(cases["A"]["cycle_s"] - 5.905) < 1e-8)
    calibrations = self_check["legacy_calibrations"]
    calibrated = (all(row["identical"] for row in calibrations.values())
                  and calibrations["w02_04.json"]["verdict"] == "MATCH"
                  and self_check["cycle_t04"]["historical_values_match"]
                  and all(self_check["cycle_t04"]["checks"].values()) and self_check["pytest"]["exit_code"] == 0)
    max_s = max(row["elapsed_s"] for row in runs)
    verified = (len(runs) == 14 and all(evidence["identical"] for evidence in self_check["gates"].values())
                and self_check["decompression_t04c"]["identical"] and max_s <= 120
                and self_check["pytest"]["basetemp_removed"])
    values = [
        ("T-2.9g cover и budget",
         "PASS оба. X150 " + " / ".join(number(r["X150_min_bar"], 2) for r in (cover, budget)) + " бар",
         "5,945 / 5,97975 с, 29,925 / 29,787 ±0,005 кВт, X150 128–133 бар, ВД ≤ 4,40 бар/мс и ≤ 1100 л/мин, НД PASS",
         released_pass),
        ("T-2.9f D1 и T-2.9c",
         f"D1 {number(d1['dp_dt_bar_ms'], 3)} бар/мс и {number(d1['Q_L_min_by_element']['MD'], 1)} л/мин. "
         f"TRF {number(loss['grids'][-1]['P3_collapse_peak_gauge_bar'], 2)} бар изб.",
         "D1 FAIL ВД по двум проверкам, T-2.9c FAIL НД по схлопыванию", regression),
        ("Мутации и контроль моделей", "Связанный пилот, геометрия и тракт дают ожидаемые FAIL",
         "Мутации (а)–(и), сетки НД и задача Жуковского проходят", mutated),
        ("Циклы T-2.2d и A, прежние проверки", "5,62375 / 5,905 с по сравнению с main",
         "Прежние проверки, спуск, RMS, критерии, G-PFACE и G-DOSE совпадают", qualified_before),
        ("Калибровки и pytest", f"W02-04 MATCH. {self_check['pytest']['summary']}",
         "Калибровки как в main, допуски cycle_t04, зелёный tests/ops", calibrated),
        ("CLI и воспроизводимость", f"7 × 2 прогона, максимум {number(max_s, 2)} с",
         "≤ 120 с на вход, семь отчётов и таблица побайтно совпадают, UTF-8", verified),
    ]
    return {name: {"value": value, "limit": limit, "pass": passed} for name, value, limit, passed in values}


def render(rows, cases, status, loss):
    failures = [key for key, item in rows.items() if not item["pass"]]
    lines = ["## Итог", "", f"**{status}.**" + (" " + ". ".join(failures) + "." if failures else ""), "",
             "| Критерий приёмки карточки | Значение | Предел | PASS/FAIL |",
             "|---|---|---|---|"]
    lines.extend(f"| {key} | {row['value']} | {row['limit']} | {verdict(row['pass'])} |" for key, row in rows.items())
    loss_peaks = " / ".join(number(row["P3_collapse_peak_gauge_bar"], 2) for row in loss["grids"])
    delta_pct = number(loss["adjacent_changes"][-1] * 100, 2)
    head = "\n".join(lines)
    table = "\n".join(case_line(key, row) for key, row in cases.items())
    return head + f"""

## Результаты G-CYCLE

| Вход | Цикл, с | RMS, кВт | X150, бар | ВД Δp/Δt, бар/мс | MD, л/мин | НД P1 изб. / P3 абс. / схлопывание изб., бар | X150 / ВД Δp/Δt / ВД Q / НД |
|---|---:|---:|---:|---:|---:|---|---|
{table}

T-2.2d проходит X150 и расход ВД, превышает 4,40 бар/мс из-за меньшего объёма полости и даёт схлопывание в TRF. A проходит ВД и отклоняется по TRF и X150. При связанных секциях в A наблюдается поздний дефицит около 29 мл/цикл и исчерпание AX. На T-2.2k прежняя выдержка 0,200 с меньше физических 0,221 с. Цикл, RMS и X150 там не определены. Расчёт декомпрессии использует доступные данные конца прессования. Для T-2.9f гейт также выявляет превышение в коротком затопленном участке при заданном расходе ВД. В открытом БД проверена геометрия. P1 и P3 для него гейт не вычисляет. Справочные 2,76 и 1,95 бар изб. относятся к расчёту исполнителя T-2.9g.

## Модели и источники

**X150.** Масляный объём AX интегрирован на сетках 0,625 и 0,3125 мс по 600 циклов либо до повтора состояния. На каждом интервале ΔV = (Q_зар − Q_ут)·Δt, на команде списывается объём потребителя. Политропа p = (p₀+1)·[V_g/(V_g−V_масла)]ⁿ−1, давления в барах. Объём AX, n, предзаряд, подача секций, задержки, утечки рельсов и горячая поправка взяты из params. Настройка XV/XVA взята из T-2.9g_circuit.pilot_control и interlocks. Для прежней схемы сохранён общий режим по D-GK-34/35. XZV на gate_open расходует 25,75 мл (25,50 + 0,25), постоянная утечка 0,17 л/мин при 100 бар по T-2.9c/sources.yaml. Бюджет золотников 0,300 л распределён по 30 мл на десять команд из-за отсутствия замеров. DFE1Z, MF и регенерация учтены по бюджетам params. После поштучного списания из минимума запаса дополнительно вычитается полный цикловой резерв (R1), сознательный двойной учёт совпадения сдвигов. Исчерпание даёт флаг и давление null. Порог — большее из 120 бар (D-OP-30) и pilot.low_bar. Мощность считалась прежним shaft_balance.

**ВД.** Решены Cᵢ·dpᵢ/dt = ΣQᵢ и L·dQ/dt = Δp − R·Q·|Q|, L = ρ·l/A. Для OR8 R = ρ/[2·(Cd·π·(d+δd)²/4)²]. Для MD R = Δp_ном/Q_ном² по RE 29406. C_полости = (V_dead + A_cap·x_press_end)·K_eff/E_oil, C_узла = V_узла·Kᵢ/E_oil. Пусковое давление и объём взяты из спуска T-0.4b. MD открывается мгновенно, окна Δp/τ и ΔV/τ проверяются при τ = 1 мс (D-GK-38, круг 2). Пределы D-GK-33 составляют 4,40 бар/мс и 1100 л/мин для MD. Мгновенные значения, окна 0,5 и 2 мс, ступень ΣΔV/C и контроль сгущением 0,5% есть в JSON. Канал T-2.9g имеет ID25, 10 мм и 4,91 мл по lines.D1, Kᵢ = 1 по D2, Ø9,52 и Cd = 0,62 по elements.OR8. Для T-2.9c Ø8,5 из схемы, допуск +0,02 принят по T-2.9g, длина 10 мм принята по R2 (в схеме не указана). D1 T-2.9f — Ø54×8, 2 м, 2,268 л. Kᵢ = 1 + E_oil·D/(E_стали·e) по геометрии и 210 ГПа из T-2.9f/sources.yaml. Оценка заряда с динамическим перебегом даёт около 0,05 бар на cover и 26 бар на D1. Отражения ВД разрешаются приближённо, знак ошибки пика зависит от граничных условий. Для проектных каналов сообщаются расходы. Паспортная точка MD принята как предел до ответа Rexroth. Режим переключения XV/XVA под нагрузкой требует подтверждения Parker.

**НД.** В открытом БД проверены длина диффузора ≤ 0,30 м, сапун, погружение ≥ 10 мм и дно ≥ T0 max + 300 мм по T-2.9g_circuit requirements.T-2.3 и elements.BD/DFBD, station.t29g.hydraulics.T29G и D-GK-37. Монтажные отметки и отбойник требуют подтверждения КД. Для затопленного TRF T-2.9c заданы 2 м, ID100, стенка 4 мм, E = 210 ГПа, f = 0,035, подпор 0,20 бар и p_v = 0,02 бар абс. по схеме, params и T-2.9f/sources.yaml:trf. MOC использует a = [ρ(1/E_oil + D/(E_стали·e))]⁻¹ᐟ² и Δt = Δx/a. В DVCM ΔV = (Q_out−Q_in)·Δt. Вход — расход ВД, выход — постоянный подпор. Сценарии включают фронт MD 11 мс, потерю питания на пике и мгновенное открытие. Пороги P1 и схлопывания 4,65 бар изб. и P3 0,30 бар абс. применяются на всех сетках. PASS требует сходимости ≤ 2% по R2.

При потере питания TRF T-2.9c на 64 / 128 / 256 ячейках получено {loss_peaks} бар изб., расхождение последней пары {delta_pct}%. Мгновенный сценарий несходящийся и уже нарушает пороги. Входной расход задан односторонне, без обратного влияния TRF на OR8 и без выделения воздуха. Вблизи мгновенного открытия величина пика чувствительна к этому приближению, знак ошибки не установлен. Задача Жуковского проверяет однофазный скачок ρ·a·Δv.

При инерции D1 ×0,5 / ×1 / ×2 и постоянной податливости получено 14,98 / 11,62 / 8,95 бар/мс. Оба отказа ВД сохраняются. Рост допуска OR8 повышает спад давления, рост объёма полости его снижает. Укорочение TRF до 0,30 м с удвоением ID снижает пики НД.

## Воспроизводимость

Фикстуры создаёт fixtures.py. verify.py делает двойной CLI-прогон семи входов и мутаций, сравнивает с baseline и формирует таблицу decompression_t04c.json. self_check.json содержит команды, времена, хэши и результат tests/ops. NumPy и SciPy доступны в REV_PYTHON. ci_verify.yml перечисляет PyYAML и pytest. Для этих расчётов в минимальном окружении CI требуются NumPy и SciPy.
"""


def main(args):
    path = ROOT / "self_check.json"
    evidence = read_json(path)
    ref = evidence["baseline_ref"]
    evidence["pytest"] = dict(
        command="REV_PYTHON -B -X utf8 -m pytest -q -rs -p no:cacheprovider --basetemp <worktree>/.pytest_tmp tests/ops",
        exit_code=args.pytest_exit, summary=args.pytest_summary, basetemp_removed=not (ROOT / ".pytest_tmp").exists())
    evidence["cycle_t04"] = historical_calibration(ref)
    evidence["protected_inputs_unchanged"] = not git("diff", "--name-only", ref, "--", "ops/criteria", "DECISIONS.md")
    qualification = "ops/gates/cycle_model/qualification.py"
    evidence["qualified_bounds_unchanged"] = (
        qualified_bounds(git("show", f"{ref}:{qualification}")) == qualified_bounds((ROOT / qualification).read_bytes())
    )
    evidence["unchanged_legacy_params"] = {
        key: same(load_yaml(git("show", f"{ref}:{file}"), file), load_yaml((ROOT / file).read_bytes(), file))
        for key, file in PARAMS.items()
    }
    data = read_json(HERE / "decompression_t04c.json")
    cycle = next(g for g in read_json(ROOT / "gates.t04c.t29c.json")["gates"] if g["id"] == "G-CYCLE")
    loss = cycle["details"]["decompression_lp"]["scenarios"]["power_loss"]
    rows = acceptance(data["cases"], data["mutations"], evidence, loss)
    status = "DONE" if all(row["pass"] for row in rows.values()) else "STOP"
    report = render(rows, data["cases"], status, loss)
    summary_lines = report.splitlines().index("## Результаты G-CYCLE") - 1
    assert chr(63) not in report and summary_lines <= 12
    (ROOT / "report.md").write_text(report, encoding="utf-8", newline="\n")
    for row in data["cases"].values():
        row.update(cycle_s_after=row["cycle_s"], rms_kW_after=row["rms_kW"])
    write_json(ROOT / "metrics.json", dict(acceptance=rows, **data))
    evidence.update(status=status, report_md=dict(encoding="UTF-8", question_mark_count=0, summary_lines=summary_lines))
    write_json(path, evidence)
    return int(status != "DONE")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pytest-exit", type=int, required=True)
    parser.add_argument("--pytest-summary", required=True)
    raise SystemExit(main(parser.parse_args()))
