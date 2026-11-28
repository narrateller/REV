"""Reproduce the T-2.9c stop assessment and check the T-2.9b baseline."""

import json
import os
import re
import subprocess
import sys
from math import pi
from pathlib import Path
from tempfile import TemporaryDirectory

import yaml


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
BASELINE = ROOT / "calc/T-2.9b"
PARAMS = BASELINE / "params/params.t29b.yaml"
GATES = ("G-PFACE", "G-DOSE", "G-CYCLE")
BLOCKER = "ZSF_NG100_REVERSE_DP_CURVE_MISSING"


def read_yaml(path):
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
                    encoding="utf-8", newline="\n")


def run_python(*args):
    result = subprocess.run(
        [sys.executable, "-B", *args], cwd=ROOT, capture_output=True, text=True,
        encoding="utf-8", env=os.environ | {
            "PYTHONDONTWRITEBYTECODE": "1", "PYTHONIOENCODING": "utf-8",
            "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
        },
    )
    if result.returncode:
        raise RuntimeError(result.stdout + result.stderr)
    return result.stdout


def check_baseline(directory):
    gate_path = directory / "gates.json"
    circuit_path = directory / "circuit.json"
    run_python("ops/gates/calc_gates.py", "--params", str(PARAMS.relative_to(ROOT)),
               "--criteria", "ops/criteria/design_criteria.yaml",
               "--gates", ",".join(GATES), "--out", str(gate_path))
    run_python("calc/T-2.9b/check_circuit.py", "--out", str(circuit_path))
    # The original CLI fixture writes a temporary YAML under the frozen baseline.
    # The checker CLI above runs with its output confined to the writable revision.
    test_output = run_python("-m", "pytest", "-q", "-p", "no:cacheprovider",
                             "--basetemp", str(directory / "pytest"),
                             "calc/T-2.9b/test_interlocks.py", "-k", "not test_cli")
    gate_rows = {row["id"]: row for row in read_json(gate_path)["gates"]}
    circuit = read_json(circuit_path)["circuit"]
    passed = int(re.search(r"(\d+) passed", test_output)[1])
    deselected = int(re.search(r"(\d+) deselected", test_output)[1])
    return gate_rows, circuit, passed, deselected


def assess(gates, circuit, catalogs):
    sys.path.insert(0, str(BASELINE))
    from pc_branch import viscosity_mm2_s

    params = read_yaml(PARAMS)
    valves = params["cycle_model"]["valves"]
    cylinder_bore_mm = params["main_cylinder"]["bore_mm"]
    cycle = gates["G-CYCLE"]["details"]
    phases = {}
    for name in ("return", "gate_close", "pre_up"):
        phase = cycle["phases"][name]
        phases[name] = dict(
            duration_s=phase["end_s"] - phase["start_s"],
            peak_speed_m_s=phase["peak_speed_m_s"],
        )
    return_flow_L_min = phases["return"]["peak_speed_m_s"] * pi / 4 * (
        cylinder_bore_mm / 1000
    ) ** 2 * 60_000
    flow_limit_L_min = valves["zsf_max_L_min"]
    zsf = catalogs["zsf_2020"]
    assert flow_limit_L_min == zsf["case_2_intake_flow_L_min"]
    baseline_sources = read_yaml(BASELINE / "sources.yaml")
    viscosity_table = baseline_sources["screen_inputs"]["tellus_viscosity_T_C_mm2_s"]
    mf = catalogs["mf"]
    previous = read_json(BASELINE / "results.json")
    baseline = {
        "phases": phases,
        "gates": {
            name: {key: row[key] for key in ("status", "value", "unit")}
            for name, row in gates.items()
        },
        "cycle_method": cycle["method"],
        "cycle_gate_s": cycle["cycle_s"],
        "rms_kW": cycle["rms_power_kW"],
        "cap_exhaust_bar": cycle["fill"]["cap_exhaust_bar"],
        "mf_exhaust_budget_bar": valves["mf_exhaust_budget_bar"],
        "mf_valve_dp_at_return_flow_bar": valves["mf_rated_drop_bar"] * (
            return_flow_L_min / valves["mf_rated_L_min"]
        ) ** 2,
        "cavitation_min_abs_bar": min(cycle["fill"]["cap_intake_min_abs_bar"],
                                      cycle["fill"]["annulus_intake_min_abs_bar"]),
        "circuit_defects": circuit["defects"],
        "mutations_total": circuit["mutations"]["total"],
        "mutations_rejected": circuit["mutations"]["rejected"],
        "station_kg": read_yaml(ROOT / "design/hydraulics/station.t29b.yaml")["mass_kg"],
        "machine_A_kg_range": previous["mass"]["machine_A_kg_range"],
        "installed_kW": dict(base=previous["power"]["installed_kW"],
                             air_option=previous["power"]["installed_with_air_option_kW"]),
    }
    return {
        "status": "STOP",
        "blocker": BLOCKER,
        "zsf_return_flow_L_min": return_flow_L_min,
        "zsf_max_L_min": flow_limit_L_min,
        "zsf_max_context": "T-2.9b model ceiling from RE 20478 case 2, A→B intake",
        "zsf_margin_pct": (flow_limit_L_min - return_flow_L_min) / flow_limit_L_min * 100,
        "zsf_reverse_catalog_limit_L_min": None,
        "zsf_dp_hot_bar": None,
        "zsf_dp_cold_bar": None,
        "oil_kinematic_viscosity_mm2_s_by_temperature_C": {
            temperature_C: viscosity_mm2_s(temperature_C, viscosity_table)
            for temperature_C in (30, 50, 55)
        },
        "zsf_pilot": {
            key: zsf[key] for key in (
                "main_poppet_area_cm2", "pilot_spool_area_cm2", "unchecking_ratio_pX_to_pB",
                "pilot_volume_cm3", "pilot_nozzle_mm", "port_X_max_bar",
            )
        } | {"pilot_flow_L_min": None, "closing_time_ms": None},
        "mf_catalogue_kg": mf["ng50_wk_kg"] + mf["position_switch_E_kg"],
        "mf_fit_L_min_bar": None,
        "cap_exhaust_bar": None,
        "return_phase_s_t29b": phases["return"]["duration_s"],
        "return_phase_s_t29c": None,
        "cycle_gate_s": None,
        "rms_kW": None,
        "surge_portA_bar": None,
        "cavitation_min_abs_bar": None,
        "circuit_defects": None,
        "mutations_total": None,
        "mutations_rejected": None,
        "ma_design_flow_L_min": None,
        "ma_flows_by_phase": None,
        "station_kg": None,
        "station_delta_vs_t29b_kg": None,
        "machine_A_kg_range": None,
        "installed_kW": None,
        "baseline_t29b": baseline,
    }


def report(results, catalogs, tests_passed, tests_deselected):
    baseline = results["baseline_t29b"]
    viscosity = results["oil_kinematic_viscosity_mm2_s_by_temperature_C"]
    pilot = results["zsf_pilot"]
    phases = "\n".join(
        f"| `{name}` | {row['duration_s']:.6f} | {row['peak_speed_m_s']:.4f} | "
        + (f"{baseline['cap_exhaust_bar']:.3f}" if name == "return" else "—")
        + " | — |"
        for name, row in baseline["phases"].items()
    )
    return f"""# T-2.9c — STOP по характеристике слива ZSF NG100

## Паспорт и расход

RE 20478 описывает открытие обратного хода пилотом через порт X. Для T-2.9c путь слива идёт из поршневой полости ГЦ A через порт **B** клапана к его порту **A** и далее в TF. Для NG100 на с. 7 опубликована кривая 6 **A→B** на HLP46 при 40 ±5 °C. На с. 8 нижний график **B→A** содержит кривые 10–12 только для NG125, NG160 и NG200. В редакциях 2017-12 и 2011-08 кривые NG100 также относятся к наполнению. Сработало стоп-условие карточки об отсутствии паспортной характеристики. [RE 20478, 2020-12]({catalogs['zsf_2020']['url']}#page=7), [2017-12]({catalogs['zsf_2017']['url']}#page=7), [2011-08]({catalogs['zsf_2011']['url']}#page=6).

По штатному G-CYCLE T-2.9b пиковая скорость возврата 0,43 м/с. При Ø280 мм формула Q = π·D²·v/4 даёт **{results['zsf_return_flow_L_min']:.2f} л/мин** (1589 л/мин по карточке). До `zsf_max_L_min = {results['zsf_max_L_min']}` остаётся **{results['zsf_max_L_min'] - results['zsf_return_flow_L_min']:.2f} л/мин ({results['zsf_margin_pct']:.2f} %)**. Граница модели взята из RE 20478, с. 16, монтажный случай 2, наполнение A→B при Δp ≈ 0,30 бар. Допустимый расход B→A требуется подтвердить для NG100 отдельно. [RE 20478, с. 16]({catalogs['zsf_2020']['url']}#page=16).

Для Shell Tellus S2 MX 46 расчёт Вальтера по опорным точкам T-2.9b даёт {viscosity[30]:.1f} / {viscosity[50]:.1f} / {viscosity[55]:.1f} мм²/с при 30 / 50 / 55 °C. Для расчёта Δp при этих температурах и верхней квадратичной огибающей требуется исходная кривая B→A при полном пилотном открытии. [Паспорт Shell, разд. 9.1, в ведомости источников](calc/T-2.9c/sources.yaml), [ASTM D341]({catalogs['walther']['url']}).

## Пилот и гидроудар

Для NG100 без преддекомпрессии паспорт даёт эффективные площади {pilot['main_poppet_area_cm2']:.2f} и {pilot['pilot_spool_area_cm2']:.2f} см², отношение pX/pB {pilot['unchecking_ratio_pX_to_pB']:.1f}, объём открытия {pilot['pilot_volume_cm3']:.1f} см³ и дроссель Ø{pilot['pilot_nozzle_mm']:.1f} мм. Каталожные пределы портов X и A составляют {pilot['port_X_max_bar']} и {catalogs['zsf_2020']['port_A_max_bar']} бар. По отношению давлений при pB = 3 бар получается ориентир pX ≈ 13,8 бар. Для выбора пилота нужны давление и расход на полный ход при фактическом подпоре PF и характеристика закрытия. В T-2.9b оба канала контроля pA ГЦ должны давать ≤ 3 бар для разрешения, а 5 бар в `gate_release_cap_bar` включают 2 бар расчётного запаса. [RE 20478, с. 3, 6, 15]({catalogs['zsf_2020']['url']}#page=15).

Закрытие пилотно открытого ZSF на потоке B→A требует отдельной проверки при стальной трассе TF–A не длиннее 0,5 м. D-GK-23 квалифицирует останов при наполнении. Для слива остаются открытыми пик на порте A и в полости ГЦ, а также минимальные абсолютные давления при подпоре TF 0,6 бар.

## Повторный прогон T-2.9b

| Фаза | Длительность T-2.9b, с | Пиковая скорость T-2.9b, м/с | pA ГЦ на возврате T-2.9b, бар | T-2.9c |
|---|---:|---:|---:|---:|
{phases}

Фазы частично перекрываются. Давление возврата {baseline['cap_exhaust_bar']:.3f} бар при бюджете {baseline['mf_exhaust_budget_bar']:.1f} бар относится к пути через MF. Вклад клапана MF в модели при пиковом расходе {baseline['mf_valve_dp_at_return_flow_bar']:.3f} бар. Замороженная модель уже принимает квадратичный член потерь клапана при возврате. Для T-2.9c его коэффициент и давление возврата остаются открытыми.

Python 3.13, критерии v5. G-PFACE PASS ({baseline['gates']['G-PFACE']['value']:.2f} МПа), G-DOSE PASS ({baseline['gates']['G-DOSE']['value']} мм), G-CYCLE PASS (`{baseline['cycle_method']}`, {baseline['cycle_gate_s']:.6f} с, RMS {baseline['rms_kW']:.3f} кВт). `check_circuit` дал {baseline['circuit_defects']} дефектов и отверг {baseline['mutations_rejected']} из {baseline['mutations_total']} мутаций. В `test_interlocks` прошли {tests_passed} тестов, {tests_deselected} тест CLI исключён из pytest из-за записи во временный каталог T-2.9b. Сам CLI проверки схемы прогнан с выводом в разрешённый временный каталог.

Каталожная масса картриджа MF NG50 WK E **{results['mf_catalogue_kg']:.1f} кг** ({catalogs['mf']['ng50_wk_kg']:.1f} кг + {catalogs['mf']['position_switch_E_kg']:.1f} кг за датчик E). Double-B относится к исполнению монтажного блока. Ведомость T-2.9b содержит {baseline['station_kg']:.2f} кг, вычет MF и масса пилота для T-2.9c остаются открытыми. [RE 29406, с. 7, 8, 32]({catalogs['mf']['url']}#page=7).

Для T-2.9c проверки имеют статус BLOCKED. Выпуск params, схемы, блокировок и ведомости зависит от характеристики слива. Расчётные требования к новому блоку MA остаются открытыми до подтверждения переноса слива.

## Решение ГК

Для продолжения нужен паспорт или протокол Bosch Rexroth для ZSF NG100 1X без преддекомпрессии с кривой Δp(Q) B→A при полном открытии до 1600 л/мин, температурой и вязкостью измерения, допустимым расходом, условиями полного пилотного открытия и динамикой закрытия при подпоре PF. При отсутствии данных ГК определяет, допустима ли стендовая квалификация и какой протокол считать входом для гейта.

**Проект строки D-GK.** T-2.9c STOP по отсутствию характеристики Δp(Q) B→A ZSF NG100. Пиковый расход по эталону T-2.9b 1588,64 л/мин. Число 1600 л/мин из RE 20478 относится к наполнению A→B. Слив через ZSF требует данных изготовителя либо согласованной стендовой квалификации.
"""


def main():
    catalogs = read_yaml(HERE / "sources.yaml")["catalogs"]
    with TemporaryDirectory(prefix="baseline-", dir=HERE) as directory:
        gates, circuit, passed, deselected = check_baseline(Path(directory))
    results = assess(gates, circuit, catalogs)
    report_text = report(results, catalogs, passed, deselected)
    write_json(HERE / "results.json", results)
    write_json(ROOT / "metrics.json", results)
    report_path = ROOT / "report.md"
    report_path.write_text(report_text, encoding="utf-8", newline="\n")
    assert "?" not in report_path.read_text(encoding="utf-8")
    write_json(ROOT / "self_check.json", {
        "task": "T-2.9c",
        "status": "BLOCKED",
        "blocker": BLOCKER,
        "baseline_t29b": {
            "params": str(PARAMS.relative_to(ROOT).as_posix()),
            "gates": results["baseline_t29b"]["gates"],
            "method": gates["G-CYCLE"]["details"]["method"],
            "check_circuit": {key: results["baseline_t29b"][key] for key in (
                "circuit_defects", "mutations_total", "mutations_rejected",
            )},
            "test_interlocks": {"passed": passed, "deselected": deselected,
                                "deselected_test": "test_cli writes under calc/T-2.9b"},
        },
        "t29c": dict.fromkeys((*GATES, "check_circuit", "test_interlocks",
                              "surge_and_cavitation", "double_run_design_artifacts"), "BLOCKED"),
        "report_utf8_no_question_marks": True,
        "temporary_directory_removed": True,
    })
    print(f"STOP {BLOCKER}; T-2.9b gate and interlock checks reproduced")


if __name__ == "__main__":
    main()
