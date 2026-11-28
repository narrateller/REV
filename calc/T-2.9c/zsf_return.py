"""Reproduce the T-2.9d gate and ZSF pilot timing decision."""

import json
import os
import re
import subprocess
import sys
from math import pi, sin
from pathlib import Path
from runpy import run_path
from tempfile import TemporaryDirectory

import yaml

from pilot_close import closure_screen, opening_screen
from transient import BAR_PA, line_response, wave_speed


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
BASELINE = ROOT / "calc/T-2.9b"
PARAMS = BASELINE / "params/params.t29b.yaml"
GATES = ("G-PFACE", "G-DOSE", "G-CYCLE")
DIAGNOSTIC_PARAMS = HERE / "params/params.t29c.yaml"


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


def run_gates(params, out):
    run_python("ops/gates/calc_gates.py", "--params", str(params.relative_to(ROOT)),
               "--criteria", "ops/criteria/design_criteria.yaml",
               "--gates", ",".join(GATES), "--out", str(out))
    return {row["id"]: row for row in read_json(out)["gates"]}


def check_baseline(directory):
    gate_path = directory / "gates.json"
    circuit_path = directory / "circuit.json"
    gate_rows = run_gates(PARAMS, gate_path)
    run_python("calc/T-2.9b/check_circuit.py", "--out", str(circuit_path))
    # Run the complete frozen test suite with only its temporary output redirected.
    baseline_test = (BASELINE / "test_interlocks.py").read_text(encoding="utf-8")
    test_path = directory / "test_interlocks.py"
    fixture_dir = 'TemporaryDirectory(prefix="test_interlocks_", dir=HERE)'
    assert baseline_test.count(fixture_dir) == 1
    test_path.write_text(f"import sys\nsys.path.insert(0, {str(BASELINE)!r})\n" + baseline_test.replace(
        fixture_dir, 'TemporaryDirectory(prefix="test_interlocks_", dir=Path(__file__).parent)'),
        encoding="utf-8")
    test_output = run_python("-m", "pytest", "-q", "-p", "no:cacheprovider",
                             "--basetemp", str(directory / "pytest"),
                             str(test_path))
    circuit = read_json(circuit_path)["circuit"]
    passed = int(re.search(r"(\d+) passed", test_output)[1])
    return gate_rows, circuit, passed


def qualify_params():
    baseline = read_yaml(PARAMS)
    candidate = read_yaml(DIAGNOSTIC_PARAMS)
    valves = candidate["cycle_model"]["valves"]
    changed = {}
    for name in ("mf_rated_L_min", "mf_rated_drop_bar"):
        original = baseline["cycle_model"]["valves"][name]
        changed[name] = {"before": original, "after": valves[name]}
        valves[name] = original
    assert candidate == baseline
    assert valves["fill_pipe"]["length_m"] == 1.0
    return changed


def verify_characteristics(model, engineering):
    baseline_stop = run_path(str(BASELINE / "transient.py"))["stop"]
    length_m = engineering["physical_PF_length_m"]
    bore_m = model["valves"]["fill_pipe"]["cap_ID_mm"] / 1000
    density = model["oil"]["density_kg_m3"]
    speed_m_s = wave_speed(density, model["oil"]["bulk_modulus_Pa"], bore_m, .004)
    flow_m3_s = -engineering["return_flow_L_min"] / 60_000
    duration_s = .086
    makeup_share = 1 - (200 / 280)**2
    tank = model["tank"]
    gas_m3 = (tank["gross_L"] - tank["oil_L"]) / 1000
    ambient_bar = tank["ambient_bar"]
    initial_Pa = (ambient_bar + tank["gauge_bar"] - tank["band_bar"]) * BAR_PA

    def sine_profile(time_s):
        return 1 - sin(pi / 2 * time_s / duration_s) if time_s < duration_s else 0.

    old = baseline_stop(length_m, pi * bore_m**2 / 4, speed_m_s, density,
                        flow_m3_s, duration_s, makeup_share, gas_m3, initial_Pa,
                        1.4, ambient_bar * BAR_PA, 64)
    new = line_response(length_m, bore_m, speed_m_s, density, flow_m3_s, sine_profile,
                        duration_s, initial_Pa, 64, gas_m3=gas_m3, makeup_fraction=makeup_share)
    expected = {"port_min_abs_bar": old["port_min_abs_bar"],
                "port_max_abs_bar": old["port_peak_gauge_bar"] + ambient_bar,
                "far_max_abs_bar": old["tf_peak_gauge_bar"] + ambient_bar}
    difference_bar = max(abs(new[key] - expected[key]) for key in expected)
    assert difference_bar < 1e-10
    return difference_bar


def compact_gates(rows):
    return {name: {field: rows[name][field] for field in ("status", "value", "unit")}
            for name in GATES}


def phase_comparison(baseline, candidate):
    return {
        name: {
            tag: {"duration_s": row["end_s"] - row["start_s"],
                  "peak_speed_m_s": row["peak_speed_m_s"]}
            for tag, gate in (("t29b", baseline), ("t29c", candidate))
            for row in (gate["phases"][name],)
        }
        for name in ("return", "gate_close", "pre_up")
    }


def report(metrics, tests_passed):
    opening = metrics["opening_screen"]
    closure = metrics["closure_screen"]
    nominal_ms = 1000 * opening["return_command_to_motion_s"]
    compare = metrics["phase_comparison"]
    upstream = opening["upstream_relief_sensitivity"]
    peak_timing_ms = 1000 * closure["t_min_surge_for_profile_s"]
    low_timing_ms = 1000 * closure["t_min_cavitation_for_profile_s"]
    phases = "\n".join(
        f"| {name} | {row['t29b']['duration_s']:.6f} | {row['t29c']['duration_s']:.6f} "
        f"| {row['t29b']['peak_speed_m_s']:.5f} | {row['t29c']['peak_speed_m_s']:.5f} |"
        for name, row in compare.items()
    )
    return f"""# T-2.9d — STOP по времени открытия ZSF

Для ZSF NG100 с паспортным демпфированием открытия через Ø1,0 мм лучший расчётный цикл составляет **{opening['adjusted_cycle_s_lower']:.3f} с** при пределе **5,95 с**. Нужен подтверждённый изготовителем способ демпфированного открытия в доступном окне. Выпуск гидросхемы и SVG, блокировок, ведомости станции и задания по каналам MA остановлен.

## Гейты и возврат

При `fill_pipe.length_m = 1,0` м G-PFACE PASS ({metrics['gates']['G-PFACE']['value']:.3f} МПа), G-DOSE PASS (396 мм), G-CYCLE PASS ({metrics['cycle_gate_s']:.6f} с, `reference_model`), RMS {metrics['rms_kW']:.3f} кВт. Это результат штатного гейта с типовыми задержками. С T-2.9b сверено всё дерево YAML. Параметры слива `mf_rated_L_min` 3900 → 1600 и `mf_rated_drop_bar` 5 → 0,578983 задают ZSF по принятой оценке D-OP-27. Проектное ограничение длины TF → ZSF.A составляет 0,50 м по D-GK-23 и моделируется отдельно от общего входа гейта.

| Фаза | Было, с | Стало, с | Было, м/с пик | Стало, м/с пик |
|---|---:|---:|---:|---:|
{phases}

На возврате давление в поршневой полости ГЦ снизилось с {metrics['cap_exhaust_bar_t29b']:.3f} до {metrics['cap_exhaust_bar']:.3f} бар изб. при бюджете 3,0 бар. Для ZSF принято Δp {metrics['zsf_dp_hot_bar']:.3f} бар при 50 °C и {metrics['zsf_dp_cold_bar']:.3f} бар при 30 °C на 1589 л/мин. При фактических {metrics['zsf_return_flow_L_min']:.2f} л/мин запас к 1600 л/мин составляет {metrics['zsf_margin_pct']:.2f} %. 1600 л/мин — паспортный предел наполнения для случая 2, применённый к сливу по D-OP-27 до ответа изготовителя.

## Открытие пилотом X

RE 20478 предписывает демпфер открытия. Для D00 внешний Ø1,0 мм ставится в канал P управляющего распределителя. В редакции 2020-12 доступен NG100 D10 со встроенным Ø1,0 мм. Внешний обратный клапан обходит проектный дроссель на пути к X. Демпфирование открытия остаётся обязательным. Проход, характеристику и время закрытия D10 должен подтвердить Bosch Rexroth. [RE 20478 2017-12, с. 3–4](https://dc-mkt-prod.cloud.bosch.tech/us/media/products_1/product_groups/goto_products/hydraulics/check_valves/re20478.pdf#page=4), [RE 20478 2020-12, с. 2–4, 6, 15](https://hyquip.co.uk/modules/teapotknowledgehub/uploads/re_20478_202012-6641cdaf5cd78.pdf#page=2).

Для полного хода принят паспортный объём 25,5 см³. При плотности 870 кг/м³ идеальное отверстие пропускает максимум {opening['ideal_flow_L_min']:.2f} л/мин при перепаде 150 бар. Это даёт минимум **{1000*opening['t_open_s_lower']:.1f} мс** при мгновенной коммутации, `Cd = 1` и нулевом давлении в камере X. У модели 50 мс на отклик пилотного клапана и 70 мс на переключение фазы. По меткам гейта между концом выталкивания и движением возврата есть {nominal_ms:.0f} мс. До предела 5,95 с доступно до {1000*opening['max_open_s_for_cycle_limit']:.0f} мс с учётом 5 мс запаса ветви возврата. Расчёт разрешает команду сразу после выталкивания и требует подтверждённого полного открытия перед движением. Подача на X разрешается при двух подтверждениях давления поршневой полости ≤ 3 бар изб. Уставка 5 бар в гейте включает 2 бар запаса. Оценка уже добавляет к циклу минимум {1000*opening['added_cycle_s_lower']:.1f} мс. Даже при полном перепаде 160 бар от расчётного ограничения контура AX нижняя оценка цикла составляет {upstream['adjusted_cycle_s_lower']:.3f} с. Обе оценки относятся к D00 с паспортной шайбой. Изготовитель должен подтвердить применимость расчётного расхода через D10.

## Проверка закрытия при потере пилота

Рассмотрен внешний дроссель Ø{closure['pilot_throttle_d_mm']:.2f} мм непосредственно у порта X, с параллельным обратным клапаном на подачу. Встроенный дроссель не включён в путь вытеснения. Пример паспортного исполнения с дросселированием на выходе приведён в [RE 27506, с. 2–4, 6](https://store.livhaven.com/uploads/rexroth_pdfs/RE_27506_2020-10.pdf#page=4).

В расчёте движущая сила взята из пружин 476–952 Н и 81–193 Н по RE 20478, с. 15. Гидравлическое усилие оценено как перепад на площади 73,13 см². Для быстрой границы принят постоянный перепад 42,4 бар как сценарий по мгновенной отсечке круга 2. Для медленной границы при нулевом расходе работает только пружина золотника, `Cd = 0,60`, противодавление на сливе 0,20 бар. Давление вытеснения в крайних сценариях составляет {closure['cases']['zero_flow_slow']['final_drive_bar']:.2f}–{closure['cases']['fastest_assumed_load']['initial_drive_bar']:.2f} бар. Верхняя оценка нагрузки превышает предел X 150 бар и служит для проверки чувствительности времени. Для приёмки нужна фактическая нагрузка на золотник. [RE 20478 2020-12, с. 6 и 15](https://hyquip.co.uk/modules/teapotknowledgehub/uploads/re_20478_202012-6641cdaf5cd78.pdf#page=15).

Модель интегрирует расход через отверстие при меняющейся силе пружин. Расход B→A пропорционален оставшейся площади щели при заданном напоре. Это рабочая гипотеза для МХ, поскольку характеристика хода и расхода отсутствует. Для 1589 л/мин, TF 0,60 ± 0,05 бар изб. и трубы ID125 × 4 мм длиной 0,50 м получены пороги {low_timing_ms:.1f} мс по разрежению и {peak_timing_ms:.1f} мс по пику. Сохранён более строгий порог круга 2 (36,9 мс), поэтому требуемый запас даёт **{1000*closure['t_close_s_required_with_margin']:.1f} мс**. В исследованных сценариях расчётное закрытие занимает **{1000*closure['t_close_s_min']:.1f}–{1000*closure['t_close_s_max']:.1f} мс**. При полном потоке пик A {closure['surge_portA_bar']:.3f} бар изб., минимум {closure['min_abs_portA_bar']:.3f} бар абс. Сторона B даёт {closure['surge_sideB_bar_fixed_chamber_screen']:.3f} бар изб. при заданном давлении в дальнем сечении прохода Ø96 мм. Для мгновенной отсечки ориентир 42,4 бар изб. Пик в поршневой полости зависит от её податливости, геометрии и торможения ГЦ.

Штатное торможение занимает {1000*closure['piston_linear_decel_s']:.0f} мс. Сброс X после нулевого расхода оставляет {closure['time_from_return_end_to_next_prefill_command_s']:.3f} с до команды наполнения и {closure['time_from_return_end_to_next_press_command_s']:.3f} с до команды прессования. Расчётная задержка закрытия попадает в оба окна. При потере пилота в проектной логике нужна команда снятия подачи на возврат. В расчёте A снижение исходного расхода от этой команды не учтено. Требуются подтверждение связи золотника с тарелкой, контроль хода, проверка `Q(Δp)` дросселя и осциллограммы на портах A, B и X.

## Вопросы изготовителю перед выпуском

- Кривая Δp(Q) B→A при полном пилотном открытии ZSF NG100 1X без преддекомпрессии на HLP46 при 20 и 45 °C. Допустимость 1589–1600 л/мин по ресурсу, кавитации и ограничениям.
- Давление и расход в X для полного открытия при pB ≤ 3 бар. Гарантированное время хода и допустимый способ демпфирования с открытием в пределах 120 мс. Способ подтвердить положения тарелки и золотника.
- Расположение и направление обхода Ø1,0 мм у D10. Зависимость расхода B→A от хода, усилие на золотнике, допустимое время закрытия и профиль закрытия при сбросе X на 1589 л/мин. Допустимость и способ непосредственного присоединения внешнего дросселя к X.

## Воспроизведение и проект решения ГК

`E:/Tools/Python313/python.exe -B calc/T-2.9c/zsf_return.py --verify`. База T-2.9b проверена отдельно. Дефектов 0, мутаций отклонено {metrics['baseline_t29b']['mutations_rejected']} из {metrics['baseline_t29b']['mutations_total']}, тестов PASS {tests_passed}.

**Проект решения ГК.** T-2.9d STOP по времени полного открытия ZSF. G-CYCLE с базовым таймингом 5,910 с, RMS 29,790 кВт. При паспортном демпфировании D00 нижняя оценка цикла {opening['adjusted_cycle_s_lower']:.3f} с. Продолжение после подтверждения изготовителем демпфированного открытия в доступное окно или решения ГК об изменении последовательности.
"""


def generate():
    changes = qualify_params()
    params = read_yaml(DIAGNOSTIC_PARAMS)
    sources = read_yaml(HERE / "sources.yaml")
    catalogue = sources["catalogs"]["zsf_2020"]
    engineering = sources["engineering_screen"]
    mesh_replay_delta_bar = verify_characteristics(params["cycle_model"], engineering)
    r2 = read_json(ROOT / "ops/reports/T-2.9c/r2/metrics.json")
    with TemporaryDirectory(prefix="zsf-timing-", dir=HERE) as directory:
        baseline, checker, tests_passed = check_baseline(Path(directory))
    gates = run_gates(DIAGNOSTIC_PARAMS, ROOT / "gates.t29c.json")
    reference = gates["G-CYCLE"]["details"]
    original = baseline["G-CYCLE"]["details"]
    assert all(row["status"] == "PASS" for row in gates.values())
    opening = opening_screen(params["cycle_model"], reference, catalogue)
    closure = closure_screen(params["cycle_model"], reference, catalogue, engineering)
    assert opening["adjusted_cycle_s_lower"] > 5.95
    assert checker["passed"]
    phases = phase_comparison(original, reference)
    metrics = {key: r2[key] for key in (
        "zsf_return_flow_L_min", "zsf_max_L_min", "zsf_margin_pct", "zsf_dp_hot_bar",
        "zsf_dp_cold_bar", "zsf_reverse_catalog_limit_L_min", "mf_catalogue_kg", "mf_fit_L_min_bar",
    )}
    metrics.update({key: closure[key] for key in (
        "pilot_throttle_d_mm", "t_close_s_min", "t_close_s_max", "t_min_required_s",
        "surge_portA_bar", "min_abs_portA_bar",
    )})
    metrics.update(
        task="T-2.9d",
        status="STOP",
        blocker="DAMPED_ZSF_OPENING_EXCEEDS_CYCLE_LIMIT",
        params_changes=changes,
        fill_pipe_length_m=params["cycle_model"]["valves"]["fill_pipe"]["length_m"],
        gates=compact_gates(gates),
        t_open_s=opening["t_open_s_lower"],
        t_open_s_context="Идеальная нижняя оценка для D00 с паспортным отверстием Ø1,0 мм.",
        cycle_gate_s=reference["cycle_s"],
        cycle_with_pilot_delay_s_lower=opening["adjusted_cycle_s_lower"],
        cycle_with_pilot_delay_status="FAIL",
        rms_kW=reference["rms_power_kW"],
        cap_exhaust_bar=reference["fill"]["cap_exhaust_bar"],
        cap_exhaust_bar_t29b=original["fill"]["cap_exhaust_bar"],
        return_phase_s_t29b=phases["return"]["t29b"]["duration_s"],
        return_phase_s_t29c=phases["return"]["t29c"]["duration_s"],
        phase_comparison=phases,
        zsf_pilot=r2["zsf_pilot"],
        cavitation_min_abs_bar=min(reference["fill"]["cap_intake_min_abs_bar"],
                                  reference["fill"]["annulus_intake_min_abs_bar"]),
        surge_sideB_bar=closure["surge_sideB_bar_fixed_chamber_screen"],
        surge_sideB_bar_context="Оценка в проходе Ø96 мм при заданном давлении в дальнем сечении.",
        chamber_B_peak_bar=None,
        circuit_defects=None,
        mutations_total=None,
        mutations_rejected=None,
        ma_design_flow_L_min=None,
        ma_flows_by_phase=None,
        station_kg=None,
        station_delta_vs_t29b_kg=None,
        machine_A_kg_range=None,
        installed_kW=None,
        opening_screen=opening,
        closure_screen=closure,
        closure_screen_status="ILLUSTRATIVE",
        inherited_MOC_replay_delta_bar=mesh_replay_delta_bar,
        baseline_t29b={
            "gates": compact_gates(baseline),
            "cycle_gate_s": original["cycle_s"],
            "rms_kW": original["rms_power_kW"],
            "circuit_defects": checker["defects"],
            "mutations_total": checker["mutations"]["total"],
            "mutations_rejected": checker["mutations"]["rejected"],
            "test_interlocks_passed": tests_passed,
        },
    )
    write_json(HERE / "results.json", metrics)
    write_json(ROOT / "metrics.json", metrics)
    report_text = report(metrics, tests_passed)
    assert "?" not in report_text
    (ROOT / "report.md").write_text(report_text, encoding="utf-8", newline="\n")
    return metrics


def main():
    metrics = generate()
    repeated = {}
    if "--verify" in sys.argv[1:]:
        paths = [HERE / "results.json", ROOT / "metrics.json", ROOT / "report.md",
                 DIAGNOSTIC_PARAMS, ROOT / "gates.t29c.json"]
        original = {path: path.read_bytes() for path in paths}
        generate()
        repeated = {path.relative_to(ROOT).as_posix(): original[path] == path.read_bytes()
                    for path in paths}
        assert all(repeated.values()), repeated
    write_json(ROOT / "self_check.json", {
        "task": metrics["task"],
        "status": metrics["status"],
        "blocker": metrics["blocker"],
        "t29c": {
            "gates": metrics["gates"],
            "gate_method": "reference_model",
            "params_diff_verified": metrics["params_changes"],
            "cycle_rms_kW": metrics["rms_kW"],
            "cycle_with_pilot_delay_status": metrics["cycle_with_pilot_delay_status"],
            "cycle_with_pilot_delay_s_lower": metrics["cycle_with_pilot_delay_s_lower"],
            "transient_screen": "ILLUSTRATIVE",
            "inherited_MOC_sine_profile": {
                "status": "PASS",
                "max_difference_bar": metrics["inherited_MOC_replay_delta_bar"],
            },
            "check_circuit": "BLOCKED",
            "test_interlocks": "BLOCKED",
            "circuit_svg_station_ma_release": "BLOCKED",
        },
        "baseline_t29b": metrics["baseline_t29b"],
        "double_run_byte_identical": repeated,
        "report_utf8_no_question_marks": True,
    })
    print(f"{metrics['status']} {metrics['blocker']}", flush=True)


if __name__ == "__main__":
    main()
