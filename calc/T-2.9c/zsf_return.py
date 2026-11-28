"""Evaluate D-OP-27 and screen the return transients against D-GK-23."""

import json
import os
import re
import subprocess
import sys
from math import ceil, pi
from pathlib import Path
from tempfile import TemporaryDirectory

import yaml


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
BASELINE = ROOT / "calc/T-2.9b"
PARAMS = BASELINE / "params/params.t29b.yaml"
GATES = ("G-PFACE", "G-DOSE", "G-CYCLE")
RETURN_PIPE_LENGTH_M = 0.5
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


def estimate_reverse_dp(config, viscosity_mm2_s, viscosity_table, density_kg_m3, flows_L_min):
    nominal_scale = (125 / 100) ** 4
    bore100_m = config["bore_NG100_mm"] / 1000
    bore125_m = config["bore_NG125_mm"] / 1000
    temperature_C = config["temperature_C"]
    nu_ref = viscosity_mm2_s(temperature_C, viscosity_table)
    # The warm end of the test tolerance gives the largest cold correction.
    nu_test_min = viscosity_mm2_s(temperature_C + config["temperature_tolerance_C"], viscosity_table)

    def velocity_m_s(flow_L_min, bore_m):
        return flow_L_min / (60_000 * pi / 4 * bore_m ** 2)

    points = []
    for flow_L_min, dp_bar in config["curve_L_min_bar"][1:]:
        speed_m_s = velocity_m_s(flow_L_min, bore125_m)
        points.append({
            "flow_L_min": flow_L_min, "ng125_dp_bar": dp_bar,
            "re_ng125_test": speed_m_s * bore125_m / (nu_ref * 1e-6),
            "zeta_ng125_test": 2 * dp_bar * 1e5 / (density_kg_m3 * speed_m_s ** 2),
        })

    # Interpolate the graph against Q². From the origin to the first nonzero
    # read-off this assumes constant inertial coefficient at test viscosity.
    def base_ng125_dp_bar(flow_L_min):
        for (q0, p0), (q1, p1) in zip(config["curve_L_min_bar"], config["curve_L_min_bar"][1:]):
            if q0 <= flow_L_min <= q1:
                return p0 + (p1 - p0) * (flow_L_min ** 2 - q0 ** 2) / (q1 ** 2 - q0 ** 2)
        raise ValueError(f"Flow outside the digitized graph: {flow_L_min} L/min")

    zeta_max = max(row["zeta_ng125_test"] for row in points)
    conditions = []
    for temp_C in (30, 50, 55):
        nu = viscosity_mm2_s(temp_C, viscosity_table)
        for flow_L_min in flows_L_min:
            speed_m_s = velocity_m_s(flow_L_min, bore100_m)
            # ζ ∝ 1/Re is a deliberately viscous bound. Hotter oil never
            # earns a discount, and contraction losses may be inertia dominated.
            viscous_factor = max(1, nu / nu_test_min)
            area_dp_bar = base_ng125_dp_bar(flow_L_min) * nominal_scale * viscous_factor
            zeta_dp_bar = zeta_max * density_kg_m3 * speed_m_s ** 2 / 2e5 * viscous_factor
            conditions.append({
                "temperature_C": temp_C, "viscosity_mm2_s": nu,
                "flow_L_min": flow_L_min, "re_ng100": speed_m_s * bore100_m / (nu * 1e-6),
                "viscous_factor": viscous_factor, "area_dp_bar": area_dp_bar, "zeta_dp_bar": zeta_dp_bar,
                "design_dp_bar": config["dp_factor"] * max(area_dp_bar, zeta_dp_bar),
            })
    return {"curve": points, "conditions": conditions, "density_kg_m3": density_kg_m3,
            "test_viscosity_mm2_s": nu_ref, "test_min_viscosity_mm2_s": nu_test_min,
            "area_scale": nominal_scale, "zeta_max": zeta_max}


def candidate_params_text(results, temperature_C, length_m):
    rated_L_min = results["zsf_max_L_min"]
    rated_dp = next(row["design_dp_bar"] for row in results["zsf_reverse_estimate"]["conditions"]
                    if row["temperature_C"] == temperature_C and row["flow_L_min"] == rated_L_min)
    rated_drop_bar = ceil(rated_dp * 1e6) / 1e6
    baseline_text = PARAMS.read_text(encoding="utf-8")
    replacements = {
        "mf_rated_L_min": f"{rated_L_min}  # ZSF как слив, MF снят. Оценка D-OP-27, подтвердить Bosch Rexroth до закупки.",
        "mf_rated_drop_bar": f"{rated_drop_bar:.6f}",
        "fill_pipe": "{cap_ID_mm: 125, annulus_ID_mm: 100, length_m: "
                     f"{length_m}, darcy_factor: 0.035, local_K: 2.0, static_head_m: 0.4}}",
    }
    candidate_text = baseline_text
    for key, value in replacements.items():
        candidate_text, count = re.subn(rf"^    {key}: .*$", f"    {key}: {value}",
                                      candidate_text, flags=re.MULTILINE)
        assert count == 1, key
    return ("# T-2.9c — диагностический вход G-CYCLE. Выпуск схемы определяется report.md.\n"
            + candidate_text), rated_drop_bar


def candidate_gate(results, params_path, gates_path, temperature_C=50, length_m=RETURN_PIPE_LENGTH_M):
    text, rated_drop_bar = candidate_params_text(results, temperature_C, length_m)
    params_path.write_text(text, encoding="utf-8", newline="\n")
    rows = run_gates(params_path, gates_path)
    details = rows["G-CYCLE"]["details"]
    phases = {name: {"duration_s": phase["end_s"] - phase["start_s"],
                     "peak_speed_m_s": phase["peak_speed_m_s"]}
              for name, phase in details["phases"].items()
              if name in ("return", "gate_close", "pre_up")}
    return {"gates": {name: {key: row[key] for key in ("status", "value", "unit")}
                      for name, row in rows.items()},
            "cycle_method": details["method"],
            "temperature_C_for_zsf_loss": temperature_C, "length_m": length_m,
            "mf_fit_L_min_bar": [results["zsf_max_L_min"], rated_drop_bar],
            "cycle_gate_s": details["cycle_s"], "rms_kW": details["rms_power_kW"],
            "cap_exhaust_bar": details["fill"]["cap_exhaust_bar"], "phases": phases,
            "cavitation_min_abs_bar": min(details["fill"]["cap_intake_min_abs_bar"],
                                         details["fill"]["annulus_intake_min_abs_bar"])}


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
    reverse = catalogs["zsf_ng125_reverse"]
    reverse_estimate = estimate_reverse_dp(
        reverse, viscosity_mm2_s, viscosity_table, params["cycle_model"]["oil"]["density_kg_m3"],
        (reverse["design_flow_L_min"], return_flow_L_min, flow_limit_L_min),
    )
    dp_by_temp = {row["temperature_C"]: row["design_dp_bar"] for row in reverse_estimate["conditions"]
                  if row["flow_L_min"] == reverse["design_flow_L_min"]}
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
        "zsf_return_flow_L_min": return_flow_L_min,
        "zsf_max_L_min": flow_limit_L_min,
        "zsf_max_context": "T-2.9b model ceiling from RE 20478 case 2, A→B intake",
        "zsf_margin_pct": (flow_limit_L_min - return_flow_L_min) / flow_limit_L_min * 100,
        "zsf_reverse_catalog_limit_L_min": None,
        "zsf_dp_hot_bar": dp_by_temp[50],
        "zsf_dp_cold_bar": dp_by_temp[30],
        "zsf_reverse_estimate": reverse_estimate,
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


def assess_transients(results, params, catalogs):
    from cavitation import screen
    from transient import loads, stop, wave_speed

    _, fill = loads()
    model = params["cycle_model"]
    tank = model["tank"]
    oil = model["oil"]
    pipe = model["valves"]["fill_pipe"]
    length_m = pipe["length_m"]
    rho = oil["density_kg_m3"]
    bulk = oil["bulk_modulus_Pa"]
    pipe_d_m = pipe["cap_ID_mm"] / 1000
    pipe_area_m2 = pi / 4 * pipe_d_m ** 2
    wall_m = .004  # T-2.9b circuit, lines.PF.wall_mm
    steel_Pa = 210e9  # T-2.9b transient.py
    acoustic_m_s = wave_speed(rho, bulk, pipe_d_m, wall_m, steel_Pa)
    port_head_bar = fill["liquid_level_head_bar"]
    gas_m3 = (tank["gross_L"] - tank["oil_L"]) / 1000
    reference_flow_L_min = catalogs["zsf_ng125_reverse"]["design_flow_L_min"]
    q_m3_s = reference_flow_L_min / 60_000
    q_velocity_m_s = q_m3_s / pipe_area_m2
    dp_pf_bar = ((pipe["local_K"] + pipe["darcy_factor"] * length_m / pipe_d_m)
                 * rho * q_velocity_m_s ** 2 / 2e5)
    ambient_bar = tank["ambient_bar"]
    tf_nominal_bar = tank["gauge_bar"]
    tf_low_bar = tf_nominal_bar - tank["band_bar"]
    tf_high_bar = tf_nominal_bar + tank["band_bar"]
    nominal_stop_s = (results["return_candidate_t29c"]["phases"]["return"]["peak_speed_m_s"]
                      / model["mechanics"]["crosshead_accel_m_s2"])
    makeup_ratio = fill["annulus_intake"]["flow_L_min"] / fill["cap_exhaust"]["flow_L_min"]

    def return_stop(close_s, tank_gauge_bar, makeup_share, cells):
        # Negative flow in the TF-to-valve coordinates: shutoff launches a
        # rarefaction toward TF, followed by a reflection from the gas boundary.
        return stop(length_m, pipe_area_m2, acoustic_m_s, rho, -q_m3_s, close_s,
                    makeup_share, gas_m3, (ambient_bar + tank_gauge_bar) * 1e5,
                    1.4, ambient_bar * 1e5, cells)

    rows = []
    for close_s in (.001, .0018, .005, .018, .036, .040, nominal_stop_s):
        cases = [(gauge, share) for gauge in (tf_low_bar, tf_nominal_bar, tf_high_bar)
                 for share in (0., makeup_ratio)]
        fine = [return_stop(close_s, gauge, share, 64) for gauge, share in cases]
        coarse = [return_stop(close_s, gauge, share, 32) for gauge, share in cases]
        rows.append({
            "flow_cutoff_ms": 1000 * close_s,
            "port_A_peak_gauge_bar_single_phase": max(row["port_peak_gauge_bar"] for row in fine) + port_head_bar,
            "port_A_min_abs_bar_single_phase": min(row["port_min_abs_bar"] for row in fine) + port_head_bar,
            "TF_peak_gauge_bar_single_phase": max(row["tf_peak_gauge_bar"] for row in fine),
            "port_A_mesh_difference_bar": max(
                abs(f[metric] - c[metric]) for f, c in zip(fine, coarse, strict=True)
                for metric in ("port_peak_gauge_bar", "port_min_abs_bar")),
        })

    lower_s, upper_s = .036, .086
    for _ in range(16):
        trial_s = (lower_s + upper_s) / 2
        pressure_bar = min(return_stop(trial_s, tf_low_bar, share, 64)["port_min_abs_bar"]
                           for share in (0., makeup_ratio)) + port_head_bar
        if pressure_bar < tank["minimum_abs_bar"]:
            lower_s = trial_s
        else:
            upper_s = trial_s

    # A step at the B end of a uniform rigid conduit is an incident wave
    # sensitivity. It is independent of length before the first reflection.
    port_b_d_m = catalogs["zsf_ng125_reverse"]["bore_NG100_mm"] / 1000
    port_b_speed_m_s = q_m3_s / (pi / 4 * port_b_d_m ** 2)
    incident_b_rise_bar = rho * (bulk / rho) ** .5 * port_b_speed_m_s / 1e5
    steady_cap_gauge_bar = max(results["return_candidate_t29c"]["cap_exhaust_bar"],
                               results["cold_return_loss_sensitivity"]["cap_exhaust_bar"])
    viscosity_table = read_yaml(BASELINE / "sources.yaml")["screen_inputs"]["tellus_viscosity_T_C_mm2_s"]
    approach = [screen(params, fill, viscosity_table, temp_C, length_m, tf_low_bar,
                       fill["cap_intake"]["approach"]["flow_L_min"],
                       model["mechanics"]["crosshead_accel_m_s2"]) for temp_C in (30, 50, 55)]
    return {
        "flow_L_min": reference_flow_L_min, "pipe_length_m": length_m, "pipe_ID_mm": pipe["cap_ID_mm"],
        "gas_L": gas_m3 * 1000, "wave_speed_m_s": acoustic_m_s,
        "round_trip_ms": 2000 * length_m / acoustic_m_s,
        "TF_steady_gauge_bar": tf_nominal_bar, "TF_steady_abs_bar": ambient_bar + tf_nominal_bar,
        "PF_port_A_steady_abs_bar": ambient_bar + tf_nominal_bar + port_head_bar + dp_pf_bar,
        "PF_steady_dp_bar": dp_pf_bar, "oil_head_bar": port_head_bar,
        "minimum_abs_bar": tank["minimum_abs_bar"],
        "port_A_limit_bar": catalogs["zsf_2020"]["port_A_max_bar"],
        "port_A_step_drop_bar_single_phase": rho * acoustic_m_s * q_velocity_m_s / 1e5,
        "port_A_min_flow_cutoff_ms_for_model_floor": 1000 * upper_s,
        "incident_port_B_step_rise_bar": incident_b_rise_bar,
        "incident_port_B_peak_gauge_bar_with_high_baseline": steady_cap_gauge_bar + incident_b_rise_bar,
        "chamber_peak_gauge_bar": None,
        "return_shutoff": rows, "approach": approach,
    }


def report(results, catalogs, tests_passed):
    base = results["baseline_t29b"]
    curve = results["zsf_reverse_estimate"]
    reverse = catalogs["zsf_ng125_reverse"]
    flow_L_min = results["zsf_return_flow_L_min"]
    limit_L_min = results["zsf_max_L_min"]
    lines = [
        "# T-2.9c · Круг 2 · " + results["status"],
        "",
        results["summary"],
        "",
        "## Потери на сливе B→A",
        "",
        f"Пик расхода {flow_L_min:.2f} л/мин из v = 0,43 м/с и Ø280 мм. До {limit_L_min} л/мин "
        f"остаётся {limit_L_min - flow_L_min:.2f} л/мин ({results['zsf_margin_pct']:.2f} %). "
        "1600 л/мин — предел наполнения A→B для монтажного случая 2, принятый для слива "
        f"по D-OP-27 до подтверждения изготовителем. [RE 20478, с. 16]({catalogs['zsf_2020']['url']}#page=16).",
        "",
        "Считана кривая 10 NG125 B→A на HLP46 при 40 ±5 °C. Координаты приблизительные, "
        "из двух текстовых представлений графика. При 4000 л/мин взята верхняя из двух оценок "
        f"(0,8 и 1,0 бар). [RE 20478, с. 8]({reverse['url']}), [второе чтение]({reverse['cross_read_url']}).",
        "",
        "| Q, л/мин | Δp NG125, бар | Re NG125 при 40 °C | ζ NG125 |",
        "|---:|---:|---:|---:|",
    ]
    for row in curve["curve"]:
        lines.append(f"| {row['flow_L_min']} | {row['ng125_dp_bar']:.2f} | "
                     f"{row['re_ng125_test']:.0f} | {row['zeta_ng125_test']:.3f} |")
    lines.extend([
        "",
        "Путь 1 интерполирует Δp по Q² от нулевой точки и умножает её на (125/100)⁴ = 2,4414. "
        "Путь 2 использует ζ = 2Δp/(ρv²) на Ø124 мм и максимум по считанным точкам "
        f"ζ = {curve['zeta_max']:.3f} для v на Ø96 мм. Оба диаметра взяты из ØD7 max у прохода B, "
        f"ρ = {curve['density_kg_m3']} кг/м³ из T-2.9b. [RE 20478, с. 9]({catalogs['zsf_2020']['url']}#page=9).",
        "",
        f"Вязкость по Вальтеру для Shell Tellus S2 MX 46. Для холодного масла использована верхняя "
        f"поправка ζ ∝ 1/Re, то есть ν(T)/ν(45 °C), где ν(45 °C) = {curve['test_min_viscosity_mm2_s']:.2f} "
        "мм²/с на тёплой границе допуска измерения. При 50–55 °C сохранены потери при вязкости "
        "измерения. В расчёт принят худший путь с множителем 1,3. "
        f"[Ведомость источников](calc/T-2.9c/sources.yaml), [ASTM D341]({catalogs['walther']['url']}).",
        "",
        "| T, °C | Q, л/мин | ν, мм²/с | Re NG100 | Путь 1, бар | Путь 2, бар | С запасом 1,3, бар |",
        "|---:|---:|---:|---:|---:|---:|---:|",
    ])
    for row in curve["conditions"]:
        if row["flow_L_min"] == limit_L_min:
            continue
        lines.append(f"| {row['temperature_C']} | {row['flow_L_min']:.2f} | {row['viscosity_mm2_s']:.2f} | "
                     f"{row['re_ng100']:.0f} | {row['area_dp_bar']:.4f} | {row['zeta_dp_bar']:.4f} | "
                     f"{row['design_dp_bar']:.4f} |")
    candidate = results.get("return_candidate_t29c")
    if candidate:
        cold = results["cold_return_loss_sensitivity"]
        long = results["baseline_pipe_length_sensitivity"]
        design_dp = results["zsf_dp_hot_bar"]
        rated_q, rated_dp = candidate["mf_fit_L_min_bar"]
        lines.extend([
            "",
            "## Эталонная модель цикла",
            "",
            "| Вход | Было | Стало | Δм, кг | Источник | Причина |",
            "|---|---:|---:|---:|---|---|",
            f"| `mf_rated_L_min` | 3900 | {rated_q} | — | D-OP-27, RE 20478 с. 8 и 16 | ZSF как слив, MF снят в модели |",
            f"| `mf_rated_drop_bar` | 5 | {rated_dp:.6f} | — | Верхняя оценка D-OP-27 | Округление вверх при 1600 л/мин |",
            f"| `fill_pipe.length_m` | 1,0 | {candidate['length_m']:.1f} | — | D-GK-23, T-2.9b PF | "
            "Проектный предел длины ZSF–TF. Гейт использует длину и для подпитки штоковой полости |",
            "",
            "В диапазоне 0–1600 л/мин оба пути пропорциональны Q², поскольку первый ненулевой узел "
            "графика NG125 лежит при 2000 л/мин. Поэтому округление коэффициента вверх в точке "
            "1600 л/мин ограничивает оценку сверху на всём диапазоне.",
            "",
            "| Q, л/мин | Оценка горячая, бар | Квадратичная аппроксимация, бар |",
            "|---:|---:|---:|",
        ])
        for q in (0, 500, 1000, flow_L_min, reverse["design_flow_L_min"], rated_q):
            lines.append(f"| {q:.2f} | {design_dp * (q / reverse['design_flow_L_min']) ** 2:.8f} | "
                         f"{rated_dp * (q / rated_q) ** 2:.8f} |")
        lines.extend([
            "",
            "| Фаза | T-2.9b, с | T-2.9c, с | T-2.9b, м/с пик | T-2.9c, м/с пик |",
            "|---|---:|---:|---:|---:|",
        ])
        for name, old in base["phases"].items():
            new = candidate["phases"][name]
            lines.append(f"| `{name}` | {old['duration_s']:.6f} | {new['duration_s']:.6f} | "
                         f"{old['peak_speed_m_s']:.5f} | {new['peak_speed_m_s']:.5f} |")
        gates_text = ", ".join(f"{name} {row['status']}" for name, row in candidate["gates"].items())
        lines.extend([
            "",
            f"Фазы частично перекрываются. pA ГЦ на возврате {base['cap_exhaust_bar']:.3f} → "
            f"{candidate['cap_exhaust_bar']:.3f} бар при бюджете {base['mf_exhaust_budget_bar']:.1f} бар. "
            f"Цикл изменился на {(candidate['cycle_gate_s'] - base['cycle_gate_s']) * 1000:+.3f} мс. "
            f"Диагностический прогон {gates_text}, `{candidate['cycle_method']}`, "
            f"{candidate['cycle_gate_s']:.6f} с, RMS {candidate['rms_kW']:.3f} кВт. "
            f"При общей длине 1,0 м возврат {long['phases']['return']['duration_s']:.6f} с, "
            f"цикл {long['cycle_gate_s']:.6f} с, RMS {long['rms_kW']:.3f} кВт.",
            "",
            f"В справочном расчёте прогрева с потерями ZSF при 30 °C получено pA {cold['cap_exhaust_bar']:.3f} бар, "
            f"возврат {cold['phases']['return']['duration_s']:.6f} с, "
            f"цикл {cold['cycle_gate_s']:.6f} с, RMS {cold['rms_kW']:.3f} кВт. "
            "Насосная карта и остальные параметры остаются горячими, поэтому это чувствительность "
            "к потере на клапане. Время штатного режима прогрева определяется отдельно.",
        ])
    surge = results.get("zsf_return_transient")
    if surge:
        lines.extend([
            "",
            "## Динамика закрытия ZSF",
            "",
            f"На установившемся сливе 1589 л/мин давление газа TF {surge['TF_steady_gauge_bar']:.2f} бар "
            f"изб. ({surge['TF_steady_abs_bar']:.3f} бар абс.), на PF у порта A "
            f"{surge['PF_port_A_steady_abs_bar']:.3f} бар абс. Минимум в унаследованной проверке "
            f"подвода при 30–55 °C и нижнем подпоре "
            f"{min(row['cap_abs_bar'] for row in surge['approach']):.3f} бар абс.",
            "",
            f"Однофазный МХ по `transient.py` T-2.9b. Сталь ID125 × 4 мм, длина "
            f"{surge['pipe_length_m']:.2f} м, скорость волны {surge['wave_speed_m_s']:.0f} м/с, "
            f"газ TF {surge['gas_L']:.0f} л при 0,60 ± 0,05 бар изб. Учитывается сценарий с подпиткой "
            "штоковой полости и без неё. При отсечении слива волна разрежения идёт от порта A к TF. "
            "Таблица содержит огибающие по подпору и подпитке.",
            "",
            "| Интервал падения расхода, мс | Пик ZSF.A, бар изб. | Мин. ZSF.A, бар абс. | Пик TF, бар изб. |",
            "|---:|---:|---:|---:|",
        ])
        for row in surge["return_shutoff"]:
            lines.append(f"| {row['flow_cutoff_ms']:.1f} | {row['port_A_peak_gauge_bar_single_phase']:.3f} | "
                         f"{row['port_A_min_abs_bar_single_phase']:.3f} | {row['TF_peak_gauge_bar_single_phase']:.3f} |")
        lines.extend([
            "",
            f"Расчёт при 1 мс даёт {results['surge_portA_single_phase_fast_case_bar']:.2f} бар изб. "
            f"при пределе {surge['port_A_limit_bar']:.0f} бар и срыв сплошности. Отрицательные "
            "абсолютные давления отмечают выход из области модели. После разделения столба "
            "реальный пик требует двухфазной модели либо осциллограммы. По той же форме спада "
            f"для 0,80 бар абс. требуется около {surge['port_A_min_flow_cutoff_ms_for_model_floor']:.1f} мс. "
            "Штатное снижение расхода до нуля за 86 мс перед закрытием укладывается в оба предела. "
            "D-GK-23 обосновывает механический останов при наполнении. При потере пилота на сливе тарелка "
            "может отсечь ещё движущийся поток. Время такой отсечки в RE 20478 не задано.",
            "",
            f"Для стороны B мгновенное прерывание полного потока в жёстком проходе Ø96 мм "
            f"даёт волну сжатия в сторону полости с приращением "
            f"{surge['incident_port_B_step_rise_bar']:.2f} бар и ориентиром "
            f"{surge['incident_port_B_peak_gauge_bar_with_high_baseline']:.2f} бар изб. у порта B. "
            "Пик в самой полости требует действительной геометрии, её податливости и динамики "
            f"поршня. [RE 20478, с. 3–6, 15]({catalogs['zsf_2020']['url']}#page=4).",
        ])
    pilot = results["zsf_pilot"]
    lines.extend([
        "",
        "## Статус выпуска",
        "",
        f"Для пилота NG100 без преддекомпрессии эффективные площади тарелки и золотника составляют "
        f"{pilot['main_poppet_area_cm2']:.2f} и {pilot['pilot_spool_area_cm2']:.2f} см², "
        f"pX/pB = {pilot['unchecking_ratio_pX_to_pB']}, объём открытия {pilot['pilot_volume_cm3']:.1f} см³. "
        "При pB = 3 бар отношение даёт 13,8 бар "
        "как ориентир. Давление и расход для полного хода, профиль закрытия и способ контроля "
        f"положения требуют подтверждения. [RE 20478, с. 15]({catalogs['zsf_2020']['url']}#page=15).",
        "",
        f"У базы T-2.9b {base['circuit_defects']} дефектов, {base['mutations_rejected']} из "
        f"{base['mutations_total']} мутаций отвергнуты, {tests_passed} тестов PASS. "
        "Схема T-2.9c, блокировки, ведомость, требования к каналам MA и SVG заблокированы "
        f"стоп-условием. Каталожная масса MF WK E {results['mf_catalogue_kg']:.1f} кг. "
        f"[RE 29406, с. 7–8, 32]({catalogs['mf']['url']}#page=7).",
        "",
        "**Проект строки D-GK.** " + results["draft_decision"],
    ])
    return "\n".join(lines) + "\n"


def evaluate_candidate(results, catalogs, directory):
    reverse = catalogs["zsf_ng125_reverse"]
    if results["zsf_return_flow_L_min"] > results["zsf_max_L_min"] or (
        results["zsf_dp_hot_bar"] > reverse["hot_limit_bar"]
    ):
        results.update(
            status="STOP", blocker="ZSF_RETURN_FLOW_OR_LOSS_LIMIT",
            summary="Оценка расхода или потерь ZSF превышает порог D-OP-27.",
            draft_decision="T-2.9c STOP по порогу расхода или потерь D-OP-27. Решение о NG125 принимает оператор.",
        )
        return
    DIAGNOSTIC_PARAMS.parent.mkdir(exist_ok=True)
    candidate = candidate_gate(results, DIAGNOSTIC_PARAMS, ROOT / "gates.t29c.json")
    cold = candidate_gate(results, directory / "cold.yaml", directory / "cold.json", temperature_C=30)
    long = candidate_gate(results, directory / "long.yaml", directory / "long.json", length_m=1.)
    results.update(
        return_candidate_t29c=candidate, cold_return_loss_sensitivity=cold, baseline_pipe_length_sensitivity=long,
        return_phase_s_t29c=candidate["phases"]["return"]["duration_s"],
    )
    candidate_params = read_yaml(DIAGNOSTIC_PARAMS)
    base_params = read_yaml(PARAMS)
    candidate_valves = candidate_params["cycle_model"]["valves"]
    base_valves = base_params["cycle_model"]["valves"]
    return_fit_keys = ("mf_rated_L_min", "mf_rated_drop_bar")
    for key in return_fit_keys:
        candidate_valves[key] = base_valves[key]
    candidate_valves["fill_pipe"]["length_m"] = base_valves["fill_pipe"]["length_m"]
    assert candidate_params == base_params
    rated_q, rated_drop = candidate["mf_fit_L_min_bar"]
    assert rated_q < reverse["curve_L_min_bar"][1][0]
    assert all(rated_drop * (row["flow_L_min"] / rated_q) ** 2 >= row["design_dp_bar"]
               for row in results["zsf_reverse_estimate"]["conditions"]
               if row["temperature_C"] == 50 and row["flow_L_min"] <= rated_q)
    for key in ("mf_fit_L_min_bar", "cycle_gate_s", "rms_kW", "cap_exhaust_bar", "cavitation_min_abs_bar"):
        results[key] = candidate[key]
    base = results["baseline_t29b"]
    if (any(row["status"] != "PASS" for row in candidate["gates"].values())
        or results["return_phase_s_t29c"] > results["return_phase_s_t29b"] + 1e-9
        or results["cycle_gate_s"] > min(5.95, base["cycle_gate_s"])
        or results["rms_kW"] > 30.0
        or results["cap_exhaust_bar"] > base["mf_exhaust_budget_bar"]):
        results.update(
            status="STOP", blocker="ZSF_RETURN_CYCLE_LIMIT",
            summary="Штатный расчётный прогон с оценкой ZSF не прошёл ограничения карточки.",
            draft_decision="T-2.9c STOP по эталонной модели цикла с оценкой потерь ZSF.",
        )
        return

    surge = assess_transients(results, read_yaml(DIAGNOSTIC_PARAMS), catalogs)
    rapid_case = surge["return_shutoff"][0]
    steady_min_abs_bar = min(candidate["cavitation_min_abs_bar"],
                             *(row["cap_abs_bar"] for row in surge["approach"]))
    results.update(
        status="STOP",
        blocker="ZSF_RETURN_SHUTOFF_NOT_QUALIFIED",
        zsf_return_transient=surge,
        surge_portA_single_phase_fast_case_bar=rapid_case["port_A_peak_gauge_bar_single_phase"],
        cavitation_min_abs_bar=steady_min_abs_bar,
        cavitation_min_abs_bar_context="Approach and steady operation only. Closure limits are unqualified.",
        cavitation_min_abs_bar_single_phase_fast_case=rapid_case["port_A_min_abs_bar_single_phase"],
        summary=(f"Потери ZSF NG100 при 1589 л/мин и 50 °C составили {results['zsf_dp_hot_bar']:.3f} "
                 f"бар при допуске {reverse['hot_limit_bar']:.2f} бар. Номинальный цикл проходит. "
                 "Стоп по риску кавитации и гидроудара при отсечении потока ZSF. "
                 "Допустимое закрытие при потере пилота пока не подтверждено."),
        draft_decision=(f"T-2.9c круг 2 STOP по отсечению слива ZSF. D-OP-27 пройден, "
                        f"Δp при 50 °C {results['zsf_dp_hot_bar']:.3f} бар, G-CYCLE "
                        f"{candidate['cycle_gate_s']:.6f} с, RMS {candidate['rms_kW']:.3f} кВт. "
                        "Для продолжения нужен подтверждённый профиль закрытия B→A "
                        "либо квалифицированная схема удержания ZSF открытым до безопасного "
                        "снижения расхода при потере пилота. Стоп снять после подтверждения "
                        "pA ≤ 16 бар изб. и pA ≥ 0,80 бар абс."),
    )


def generate():
    catalogs = read_yaml(HERE / "sources.yaml")["catalogs"]
    with TemporaryDirectory(prefix="round2-", dir=HERE) as directory:
        folder = Path(directory)
        gates, circuit, tests_passed = check_baseline(folder)
        results = assess(gates, circuit, catalogs)
        evaluate_candidate(results, catalogs, folder)
    write_json(HERE / "results.json", results)
    write_json(ROOT / "metrics.json", results)
    report_path = ROOT / "report.md"
    report_path.write_text(report(results, catalogs, tests_passed), encoding="utf-8", newline="\n")
    assert "?" not in report_path.read_text(encoding="utf-8")
    assert not folder.exists()
    return results, tests_passed


def main():
    results, tests_passed = generate()
    files = [HERE / "results.json", ROOT / "metrics.json", ROOT / "report.md"]
    if "return_candidate_t29c" in results:
        files.extend((DIAGNOSTIC_PARAMS, ROOT / "gates.t29c.json"))
    repeated = {}
    if "--verify" in sys.argv[1:]:
        original = {path: path.read_bytes() for path in files}
        generate()
        repeated = {path.relative_to(ROOT).as_posix(): original[path] == path.read_bytes() for path in files}
        assert all(repeated.values()), repeated
    base = results["baseline_t29b"]
    candidate = results.get("return_candidate_t29c")
    write_json(ROOT / "self_check.json", {
        "task": "T-2.9c",
        "status": results["status"],
        "blocker": results["blocker"],
        "baseline_t29b": {
            "params": PARAMS.relative_to(ROOT).as_posix(),
            "gates": base["gates"],
            "method": base["cycle_method"],
            "check_circuit": {key: base[key] for key in ("circuit_defects", "mutations_total", "mutations_rejected")},
            "test_interlocks": {"passed": tests_passed, "deselected": 0, "temporary_output_redirected": True},
        },
        "t29c": {
            "diagnostic_gates": candidate["gates"] if candidate else dict.fromkeys(GATES, "BLOCKED"),
            "params_only_return_path_changed": bool(candidate),
            "quadratic_fit_bounds_hot_estimate": bool(candidate),
            "check_circuit": "BLOCKED", "test_interlocks": "BLOCKED",
            "surge_and_cavitation": "NOT_QUALIFIED" if "zsf_return_transient" in results else "BLOCKED",
            "scheme_station_svg": "BLOCKED",
        },
        "double_run_byte_identical": repeated,
        "report_utf8_no_question_marks": True,
        "temporary_directory_removed": True,
    })
    print(f"{results['status']} {results['blocker']}")


if __name__ == "__main__":
    main()
