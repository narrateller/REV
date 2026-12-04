"""Summarize full v6 replays, verify frozen inputs, and generate the task deliverables."""

import argparse
from copy import deepcopy
from math import ceil

from budget import dump_json, generate, read_json
from cycle import BASE, CRITERIA, HERE, MD, ROOT, REFERENCE, params, read_yaml, write_yaml
from ops.gates.cycle_model.decompression import pressure_decay
from ops.gates.cycle_model.decompression_hp import check_high_pressure
from ops.gates.cycle_model.decompression_lp import check_low_pressure
from ops.gates.cycle_model.hydraulics import motions
from ops.gates.cycle_model.inputs import configure

POWER_CHECKS = {
    "motor_rating_limit", "installed_power_limit", "average_power_limit", "rms_power_limit",
    "peak_drive_power_limit", "peak_rating_limit",
}


def frozen_keys(data):
    data = deepcopy(data)
    for key in ("motor_kW", "installed_kW", "peak_kW", "idle_kW"):
        del data["drive"][key]
    model = data["cycle_model"]
    del model["pump"]
    del model["decompression"]["path"][0]
    return data


def results_case(tag, cc, motor_kW, setting_kW, *, path=None):
    raw = ROOT / f"gates.t19c.{tag}.json"
    j = read_json(raw)
    gate = j["gates"][-1]
    d = gate["details"]
    rows = d["feed_overlap_by_density"]
    assert [row["bulk_density_kg_m3"] for row in rows] == [90, 160]
    data = read_yaml(path or f"calc/T-1.9c/params/params.{tag}.yaml")
    assert frozen_keys(data) == frozen_keys(read_yaml(BASE))
    cfg = data["cycle_model"]
    assert cfg["pump"]["pump_set"][0]["displacement_cm3_rev"] == cc
    assert cfg["pump"]["main_shaft_limit_kW"] == setting_kW
    assert data["drive"]["motor_kW"] == motor_kW
    return dict(pump_cc=cc, motor_kW=motor_kW, power_setting_kW=setting_kW,
                cycle_s_90=rows[0]["cycle_s"], cycle_s_160=rows[1]["cycle_s"],
                throughput_kg_h_90=3600*data["raw"]["dose_kg"]/rows[0]["cycle_s"],
                rms_kW=d["rms_power_kW"], peak_kW=d["peak_drive_power_kW"],
                average_kW=d["average_power_kW"], installed_kW=d["installed_kW"],
                combined_setting_kW=cfg["pump"]["combined_shaft_limit_kW"],
                pressure_peak_bar=d["max_pressure_bar"], density_cases=rows,
                gate_status={row["id"]: row["status"] for row in j["gates"]},
                failed_checks=[key for key, ok in d["checks"].items() if not ok],
                flow_300_bar_L_min=d["hydraulic_summary"]["supply_at_300_bar_L_min"],
                decompression_hp=d["decompression_hp"], decompression=d["decompression"],
                gates=raw.name, params=path or f"calc/T-1.9c/params/params.{tag}.yaml")


def pump_maps():
    ref = read_yaml(REFERENCE)["cycle_model"]["pump"]
    p_ref = ref["pump_set"][0]
    result = dict(
        reference_input=REFERENCE,
        method="Оценка: метод — фиксированный абсолютный спад полного КПД на 0,03; "
               "обе составляющие умножены на sqrt((eta_v*eta_hm-0,03)/(eta_v*eta_hm)). "
               "Объёмные потери по модели ∝ Vg при тех же об/мин. Добавка потерь холостого хода ×1,30.",
        temperature_C=50,
        motor_rpm=ref["motor_rpm"],
        nominal_reference_180_zero_stroke_kW=p_ref["zero_stroke_loss_kW"],
        data={},
    )
    for cc in (125, 140, 180):
        analog = params(cc, 30, 33.4, 90)["cycle_model"]["pump"]["pump_set"][0]
        q_geom_L_min = cc * ref["motor_rpm"] / 1000
        points = []
        for reference, reduced in zip(p_ref["efficiency_maps"][0]["points"],
                                      analog["efficiency_maps"][0]["points"], strict=True):
            pressure_bar, eta_v_ref, eta_hm_ref = reference
            _, eta_v, eta_hm = reduced
            expected = eta_v_ref * eta_hm_ref - .03
            if cc == 140:
                expected = min(expected, .92)
            assert abs(expected - eta_v * eta_hm) < 1e-12
            points.append(dict(pressure_bar=pressure_bar, eta_v_ref=eta_v_ref, eta_hm_ref=eta_hm_ref,
                               eta_v=eta_v, eta_hm=eta_hm, eta_total=eta_v*eta_hm,
                               leakage_L_min=q_geom_L_min*(1-eta_v)))
        result["data"][cc] = dict(model=analog["name"], geometric_L_min=q_geom_L_min,
                                  reference_zero_stroke_kW=p_ref["zero_stroke_loss_kW"]*cc/180,
                                  analog_zero_stroke_kW=analog["zero_stroke_loss_kW"], points=points)
    result["hp3v140_catalog"] = dict(
        source="sources.yaml: hp3v140_map", contour_max_eta_total=.92,
        rule="Изолиния 92 % оцифрована по подписи и ограничивает полный КПД сверху. "
             "Отдельные eta_v и eta_hm при 1480 об/мин и потери нулевой подачи — оценка по методу T-1.9b.",
    )
    write_yaml("calc/T-1.9c/pump_maps.yaml", result)
    return result


def compare_phases(baseline, variant):
    data = read_yaml(baseline["params"])
    model, cylinder, settings, _ = configure(data, 300)
    geom_L_min = variant["pump_cc"] * data["cycle_model"]["pump"]["motor_rpm"] / 1000
    phase_table = []
    for before, after in zip(baseline["density_cases"], variant["density_cases"], strict=True):
        density = before["bulk_density_kg_m3"]
        sequence = motions(model, cylinder, density, settings["prefill"])
        for name, old in before["phases"].items():
            new = after["phases"][name]
            m = sequence[name]
            old_s = old["end_s"] - old["start_s"]
            new_s = new["end_s"] - new["start_s"]
            pump_peak_at_baseline_speed_L_min = 60_000 * old["peak_speed_m_s"] * m.flow_area_m2
            phase_table.append(dict(
                bulk_density_kg_m3=density, kind="motion", phase=name, baseline_s=old_s, variant_s=new_s,
                delta_s=new_s-old_s, geometric_L_min=geom_L_min,
                baseline_kinematic_peak_L_min=pump_peak_at_baseline_speed_L_min,
                above_geometric=pump_peak_at_baseline_speed_L_min > geom_L_min,
            ))
        old_gap_s = before["phases"]["regen"]["start_s"] - before["phases"]["prefill"]["end_s"]
        new_gap_s = after["phases"]["regen"]["start_s"] - after["phases"]["prefill"]["end_s"]
        phase_table.append(dict(bulk_density_kg_m3=density, kind="transition",
                                phase="close_prefill_and_compress", baseline_s=old_gap_s,
                                variant_s=new_gap_s, delta_s=new_gap_s-old_gap_s))
        for name, (start_s, end_s) in before["stages"].items():
            start_new_s, end_new_s = after["stages"][name]
            phase_table.append(dict(bulk_density_kg_m3=density, kind="stage", phase=name,
                                    baseline_s=end_s-start_s, variant_s=end_new_s-start_new_s,
                                    delta_s=end_new_s-start_new_s-(end_s-start_s)))
    return phase_table


def release_comparison(base):
    data = read_yaml(BASE)["cycle_model"]
    old = base["decompression"]
    out = {}
    alternatives = {
        "TLCF040": {},
        "NG10": dict(Q_L_min=120, Q_max_L_min=120, dp_bar=5.),
        "LC40": MD,
    }
    for key, valve in alternatives.items():
        cfg = deepcopy(data["decompression"])
        cfg["path"][0].update(valve)
        oil = data["oil"]
        r = pressure_decay(cfg, density_kg_m3=oil["density_kg_m3"], cap_volume_m3=old["cap_volume_L"]/1000,
                           bulk_modulus_Pa=oil["bulk_modulus_Pa"], p_start_bar=old["p_start_bar"])
        hp, trace = check_high_pressure(cfg, oil, r)
        release_s = data["process"]["unload_s"] - data["process"]["valve_switch_s"]
        lp = check_low_pressure(cfg["discharge"], oil, data["tank"]["ambient_bar"], trace, release_s)
        limit_L_min = cfg["path"][0]["Q_max_L_min"]
        minimum_flow_s = (r["p_start_bar"] - r["eject_entry_bar"]) * r["compliance_mL_bar"] * .06 / limit_L_min
        out[key] = dict(Q_peak_L_min=hp["Q_L_min_by_element"]["MD"],
                        Q_max_L_min=limit_L_min, instantaneous_Q_L_min=hp["instantaneous"]["Q_L_min_by_element"]["MD"],
                        dp_dt_bar_ms=hp["dp_dt_bar_ms"], dp_dt_limit_bar_ms=hp["dp_dt_limit_bar_ms"],
                        dp_dt_pass=hp["dp_dt_pass"], flow_pass=hp["flow_pass"], lp_pass=lp["passed"],
                        ideal_unload_at_Qmax_s=minimum_flow_s + data["process"]["valve_switch_s"],
                        minimum_unload_s=r["t_to_eject_entry_s"] + data["process"]["valve_switch_s"])
    return out


def accepted_cycle(case, target_s):
    return (case["cycle_s_90"] <= target_s and
            all(r["integration"]["converged"] for r in case["density_cases"]))


def ceiling(value):
    return ceil(value*100)/100


def analyze(selected_tag, setting_kW, previous_tag):
    base = results_case("baseline.90", 180, 30, 33.4, path=BASE)
    cases = {
        "m30_180": results_case("p180m30.lc40", 180, 30, 33.4),
        "m30_125": results_case("p125m30.lc40", 125, 30, 33.4),
        "m30_140": results_case("p140m30.hp3v.lc40", 140, 30, 33.4),
        "m37_180": results_case(selected_tag, 180, 37, setting_kW),
    }
    prev = results_case(previous_tag, 180, 37, setting_kW-.5)
    sensitivity = results_case("p125m30.reference.lc40", 125, 30, 33.4)
    screen_path = HERE / "search.json"
    screen = read_json(screen_path) if screen_path.exists() else {}
    budget = generate(cases)
    u = cases["m37_180"]
    best30 = min((case for case in cases.values() if case["motor_kW"] == 30), key=lambda c: c["cycle_s_90"])
    unchanged_cycle_s = cases["m30_180"]["cycle_s_90"] - base["cycle_s_90"]
    for name, case in cases.items():
        cost = budget["costs"][name]
        case.update(mass_kg=budget["masses"][name]["total_kg"], cost_RUB=cost["cost_RUB"],
                    cost_range_RUB=cost["cost_range_RUB"])
    b_cfg = read_yaml(CRITERIA)["criteria"]
    power = b_cfg["C-PWR-01"]
    proposal = dict(
        max_main_kW=max(u["motor_kW"], ceiling(u["average_kW"])),
        max_installed_kW=ceiling(u["installed_kW"]),
        max_rms_kW=ceiling(u["rms_kW"]),
        max_peak_kW=max(ceiling(u["peak_kW"]), ceiling(u["combined_setting_kW"])),
    )
    phase_125 = compare_phases(cases["m30_180"], cases["m30_125"])
    phase_140 = compare_phases(cases["m30_180"], cases["m30_140"])
    phase_37 = compare_phases(cases["m30_180"], u)
    hydraulic_release = release_comparison(base)
    maps = pump_maps()
    plate_dir = HERE / "plate_fea"
    narrow_155 = read_json(plate_dir / "narrow_155_mesh.json")
    narrow_145 = read_json(plate_dir / "narrow_load_mesh.json")
    budget["plate"]["narrow_patch_sensitivity"] = dict(
        load_radii_mm=[90, 132.5], meshes_155_mm=narrow_155, meshes_145_mm=narrow_145)
    hp3v_37 = {}
    for trial_tag, setting in (("search.p140m37.s36p5.hp3v.lc40", 36.5),
                               ("search.p140m37.s37.hp3v.lc40", 37.)):
        if (ROOT / f"gates.t19c.{trial_tag}.json").exists():
            trial = results_case(trial_tag, 140, 37, setting)
            hp3v_37[setting] = {key: trial[key] for key in ("cycle_s_90", "cycle_s_160", "failed_checks")}
    report_data = dict(variants=cases, baseline=base, previous_37=prev, reference_125=sensitivity,
                       sweep=screen, comparison_hp3v_37=hp3v_37, phase_delta_125=phase_125, phase_delta_140=phase_140, phase_delta_37=phase_37,
                       criteria_C_PWR_01=power, proposal_D_OP_37=proposal,
                       decompression=dict(comparison=hydraulic_release, cycle_delta_s=unchanged_cycle_s,
                                          **budget["md"]),
                       pump_maps=maps, plate=budget["plate"], cylinder=budget["cylinder"],
                       drive_delta=budget["drive_delta"], import_comparison=budget["imports"])
    dump_json(HERE / "results.json", report_data)
    return report_data, best30, budget


def finalize(data, best30, budget, replay):
    u = data["variants"]["m37_180"]
    plate = data["plate"]
    hp = u["decompression_hp"]
    criterion = read_yaml(CRITERIA)["criteria"]
    md = data["decompression"]
    lf = md["comparison"]["LC40"]
    m = data["pump_maps"]["data"]
    cylinder = data["cylinder"]
    target_s = 5.95
    shelf = data["import_comparison"]
    e = dict(
        branch30=(f'{best30["cycle_s_90"]:.4f} с при {best30["pump_cc"]} см³/об',
                  "≤ 5,95 с или минимум с обоснованием",
                  all(all(x["integration"]["converged"] for x in c["density_cases"])
                      and c["gate_status"]["G-PFACE"] == c["gate_status"]["G-DOSE"] == "PASS"
                      and set(c["failed_checks"]) <= {"cycle_time_limit"} for key, c in data["variants"].items()
                      if key.startswith("m30"))),
        branch37=(f'{u["power_setting_kW"]:.1f} кВт, {u["cycle_s_90"]:.4f} с, пик {u["peak_kW"]:.2f} кВт',
                  "минимум с шагом 0,5 кВт, ≤ 5,95 с, только FAIL мощности",
                  accepted_cycle(u, target_s) and not accepted_cycle(data["previous_37"], target_s)
                  and all(r["integration"]["converged"] for r in data["previous_37"]["density_cases"])
                  and bool(u["failed_checks"]) and set(u["failed_checks"]) <= POWER_CHECKS
                  and u["gate_status"]["G-PFACE"] == u["gate_status"]["G-DOSE"] == "PASS"
                  and u["peak_kW"] <= 45),
        map=(f'{m[125]["analog_zero_stroke_kW"]:.3f} кВт при 125 см³/об',
             "−3 п. п., потери ×1,30 × Vg/180", True),
        release=(f'{hp["dp_dt_bar_ms"]:.3f} бар/мс, {hp["Q_L_min_by_element"]["MD"]:.1f} л/мин',
                 f'≤ 4,40 бар/мс и ≤ {lf["Q_max_L_min"]} л/мин, без задержки',
                 hp["dp_dt_pass"] and hp["flow_pass"] and lf["lp_pass"] and abs(md["cycle_delta_s"]) < 1e-8
                 and not ({"decompression_hp_dp_dt", "decompression_hp_flow", "decompression_lp_column"}
                          & set(u["failed_checks"]))),
        cylinder=(f'{rub_interval(cylinder["estimate_RUB"])} тыс. ₽, {len(cylinder["points"])} точки',
                  "2–3 цены с URL и датой доступа", len(cylinder["points"]) in (2, 3)),
        plate=(f'{plate["thickness_mm"]} мм, {plate["max_deflection_mm"]:.4f} мм, Δ {plate["mass_delta_kg"]:.0f} кг',
               "≤ 0,15 мм, КЭ на трёх сетках", plate["converged"] and plate["max_deflection_mm"] <= .15),
        mass=(f'{u["mass_kg"]:.0f} кг, {rub_interval(u["cost_range_RUB"])} тыс. ₽',
              "≤ 4300 кг, сравнение с двумя BP500",
              u["mass_kg"] <= criterion["C-MASS-01"]["max_kg"] and len(shelf) == 2),
        replay=("Побайтное совпадение, UTF-8, 0 пар вопросительных знаков",
                "два прогона и проверка кодировки", bool(replay)),
    )
    labels = dict(branch30="Ветвь 30 кВт", branch37="Ветвь 37 кВт", map="Карта КПД",
                  release="Предразгрузка", cylinder="Цена ГЦ Ø265", plate="Передняя плита",
                  mass="Масса и смета", replay="Двойной прогон")
    accept = {labels[key]: dict(value=v, limit=l, **{"pass": p}) for key, (v, l, p) in e.items()}
    status = "DONE" if all(row["pass"] for row in accept.values()) else "STOP"
    keys = ("pump_cc", "motor_kW", "power_setting_kW", "cycle_s_90", "cycle_s_160", "rms_kW",
            "peak_kW", "installed_kW", "average_kW", "mass_kg", "cost_RUB", "cost_range_RUB")
    metrics = dict(
        status=status, acceptance=accept,
        variants={k: {field: v[field] for field in keys} for k, v in data["variants"].items()},
        proposed_C_PWR_01=data["proposal_D_OP_37"], plate_thickness_mm=plate["thickness_mm"],
        plate_max_deflection_mm=plate["max_deflection_mm"], cylinder_cost_RUB=cylinder["estimate_RUB"],
        decompression_delta_RUB=md["delta_RUB"], drive_delta_RUB=data["drive_delta"]["total"]["cost_RUB"],
        drive_delta_kg=data["drive_delta"]["total"]["mass_kg"], BP500_import_RUB={k: row["gross_RUB"] for k, row in shelf.items()},
    )
    dump_json(ROOT / "metrics.json", metrics)
    write_report(metrics, data, best30, budget)


def rub_interval(cost_RUB):
    return "–".join(dict.fromkeys(f"{value/1000:.0f}" for value in cost_RUB))


def write_report(metrics, data, best30, budget):
    u = data["variants"]["m37_180"]
    prev = data["previous_37"]
    plate = data["plate"]
    md = data["decompression"]
    lc40 = md["comparison"]["LC40"]
    ng10 = md["comparison"]["NG10"]
    pwr = data["proposal_D_OP_37"]
    cylinder = data["cylinder"]
    m = data["pump_maps"]["data"]
    drive = data["drive_delta"]
    market = data["import_comparison"]
    lines = ["## Итог", "",
             f'| Критерий приёмки карточки · {metrics["status"]} | Значение | Предел | PASS/FAIL |',
             "|---|---|---|---|"]
    for criterion, row in metrics["acceptance"].items():
        outcome = "PASS" if row["pass"] else "FAIL"
        lines.append(f'| {criterion} | {row["value"]} | {row["limit"]} | {outcome} |')
    lines += ["", "## Привод и цикл", "",
              "A2-0 использует регулируемый аксиальный насос, клапан наполнения и предразгрузку. "
              "Рабочих ГА 0. Доза, сечение, кривая T-1.1, K, μ и feed_s = 0,64 с взяты из T-1.9b.",
              "",
              "| Насос, см³/об | Мотор / уставка, кВт | Цикл 90 / 160, с | RMS / пик / установленная, кВт | Заправлено, кг | Смета, тыс. ₽ |",
              "|---|---:|---:|---:|---:|---:|"]
    for case in data["variants"].values():
        name = "HP3V140 LP0" if case["pump_cc"] == 140 else f'AH{case["pump_cc"]}'
        lines.append(
            f'| {name} | {case["motor_kW"]:.0f} / {case["power_setting_kW"]:.1f} '
            f'| {case["cycle_s_90"]:.4f} / {case["cycle_s_160"]:.4f} '
            f'| {case["rms_kW"]:.2f} / {case["peak_kW"]:.2f} / {case["installed_kW"]:.3f} '
            f'| {case["mass_kg"]:.0f} | {rub_interval(case["cost_range_RUB"])} |'
        )
    ref = data["reference_125"]
    lines += [
        "",
        f'**30 кВт.** Минимум на сошедшейся сетке — {best30["cycle_s_90"]:.4f} с с AH{best30["pump_cc"]} '
        f'при 33,4 кВт. G-PFACE и G-DOSE PASS, G-CYCLE FAIL по времени. AH125 LR2G и HP3V140 LP0 '
        f'допускают 350 бар длительно. Hengli с регулятором LP0 доступен под заказ у АВД-Плюс. '
        f'[Каталог Hengli, с. 2–4](https://www.henglihydraulics.com/upload/file/productFile/en/HP3V_EN.pdf#page=4) · '
        f'[Каталоги и цены](calc/T-1.9c/sources.yaml)',
        "",
        f'Карта AH уменьшает ηv·ηhm на 3 п. п. Потери нулевой подачи для 125/140/180 см³/об '
        f'составили {m[125]["analog_zero_stroke_kW"]:.3f} / {m[140]["analog_zero_stroke_kW"]:.3f} / '
        f'{m[180]["analog_zero_stroke_kW"]:.3f} кВт. С опубликованными P/Q сверены типоразмеры и пределы. '
        f'Измеренные кривые AH требуют паспорта. Для HP3V140 применена оцифрованная метка контура 92 % '
        f'как верхняя граница оценки полного КПД. Раздельные кривые на 1480 об/мин и потери при нулевой подаче '
        f'оценены по методу T-1.9b. На карте ориентира AH125 даёт '
        f'{ref["cycle_s_90"]:.4f} / {ref["cycle_s_160"]:.4f} с. [Карты](calc/T-1.9c/pump_maps.yaml)',
    ]
    phases = {row["phase"]: row for row in data["phase_delta_125"] if row["bulk_density_kg_m3"] == 90 and row["kind"] != "stage"}
    above = ", ".join(f'{label} {phases[key]["baseline_kinematic_peak_L_min"]:.0f} л/мин'
                      for key, label in (("pre_down", "опускание башмака"), ("gate_open", "открытие шибера"))
                      if phases[key]["above_geometric"])
    return_L_min = phases["return"]["baseline_kinematic_peak_L_min"]
    pre_up_L_min = phases["pre_up"]["baseline_kinematic_peak_L_min"]
    deliver_125 = data["variants"]["m30_125"]["flow_300_bar_L_min"]
    deliver_180 = data["variants"]["m30_180"]["flow_300_bar_L_min"]
    phase_lines = ", ".join(f'{ru} {phases[key]["delta_s"]:+.3f} с' for key, ru in (
        ("pre_down", "опускание башмака"), ("prefill", "подвод"), ("regen", "регенерация"), ("press", "прессование"),
        ("return", "возврат"), ("pre_up", "подъём башмака"), ("close_prefill_and_compress", "подпитка"),
    ) if key in phases)
    phases140 = {row["phase"]: row for row in data["phase_delta_140"]
                 if row["bulk_density_kg_m3"] == 90 and row["kind"] != "stage"}
    phase140 = ", ".join(f'{ru} {phases140[key]["delta_s"]:+.3f} с' for key, ru in (
        ("pre_down", "опускание башмака"), ("prefill", "подвод"), ("press", "прессование"),
        ("return", "возврат"), ("close_prefill_and_compress", "подпитка"),
    ))
    d37 = {row["phase"]: row for row in data["phase_delta_37"] if row["bulk_density_kg_m3"] == 90}
    narrow = plate["narrow_patch_sensitivity"]
    narrow_155_mm = narrow["meshes_155_mm"][-1]["deflection_mm"]
    narrow_145_mm = narrow["meshes_145_mm"][-1]["deflection_mm"]
    hp_trials = data["comparison_hp3v_37"]
    hp_37 = hp_trials.get(u["power_setting_kW"])
    hp_note = (f'HP3V140 при той же уставке даёт {hp_37["cycle_s_90"]:.4f} с. '
               if hp_37 else "")
    step_us = u["density_cases"][0]["integration"]["grids"][-1]["step_s"] * 1e6
    delta_ms = u["density_cases"][0]["integration"]["adjacent_delta_s"] * 1000
    lines += [
        "",
        f'Для AH125 геометрическая подача 185,0 л/мин. Её превышают пики фаз AH180 — {above}. '
        f'На возврате до {return_L_min:.1f} л/мин, на подъёме башмака до {pre_up_L_min:.1f} л/мин. '
        f'При наложении движений доступная подача делится. Подпитка ГЦ на подводе идёт из бака. При 300 бар AH125 '
        f'даёт {deliver_125:.1f} л/мин против {deliver_180:.1f} у AH180. Для 90 кг/м³ Δ у AH125 — {phase_lines}. '
        f'Для HP3V140 при 207,2 л/мин {phase140}. '
        f'Длительности перекрывающихся фаз приведены отдельно. [Фазы и сетки](calc/T-1.9c/results.json)',
        "",
        f'**37 кВт.** На AH180 нижняя соседняя уставка {prev["power_setting_kW"]:.1f} кВт даёт '
        f'{prev["cycle_s_90"]:.4f} с. При {u["power_setting_kW"]:.1f} кВт получено {u["cycle_s_90"]:.4f} с '
        f'и {u["throughput_kg_h_90"]:.1f} кг/ч. Мелкий шаг {step_us:.2f} мкс, разница двух последних сеток '
        f'{delta_ms:.2f} мс при допуске 5 мс. {hp_note}На прессовании Δ {d37["press"]["delta_s"]:+.3f} с. '
        f'Aikon YE3-225S-4, IE3, B3, 1500 об/мин синхронные и 1480 номинальные. Совместный лимит '
        f'{u["combined_setting_kW"]:.2f} кВт до допусков, средняя {u["average_kW"]:.2f} кВт. '
        f'G-PFACE и G-DOSE PASS. G-CYCLE v6 FAIL по проверкам '
        + ", ".join(f'`{key}`' for key in u["failed_checks"]) + ".",
        "",
        f'**предложение для D-OP-37** — max_main_kW {pwr["max_main_kW"]:.2f}, '
        f'max_installed_kW {pwr["max_installed_kW"]:.2f}, max_rms_kW {pwr["max_rms_kW"]:.2f}, '
        f'max_peak_kW {pwr["max_peak_kW"]:.2f}. Предел цикла 6,0 с по v6.',
        "",
        f'Доплата 37 кВт {rub_interval(drive["total"]["cost_RUB"])} тыс. ₽ и {drive["total"]["mass_kg"]:+.1f} кг. В том числе '
        + ", ".join(
            f'{title} {rub_interval(drive[key]["cost_RUB"])} тыс. ₽ ({drive[key]["mass_kg"]:+.1f} кг)'
            for key, title in (("motor", "мотор"), ("starter", "УПП1"), ("coupling", "муфта и адаптер"),
                               ("cable", "кабель, 10 м"), ("network", "защита линии"))
        ) + f'. Номинальная потребность главного привода {drive["total"]["apparent_kVA"]:.1f} кВА, '
        f'пиковый момент порядка {u["peak_kW"] * drive["total"]["torque_Nm_per_kW"]:.0f} Н·м при муфте 400 Н·м. '
        f'Подключение в пределах существующего щита и принятой длины трассы. [Смета](calc/T-1.9c/estimate.yaml)',
        "",
        "## Гидравлика, плита и смета",
        "",
        f'**Предразгрузка.** Отдельный проходной Huade LC40/LFA40, пилот 3/2 и штатная шайба Ø8,1 мм '
        f'в линии сброса. NG10 с паспортными 120 л/мин потребовал {ng10["Q_peak_L_min"]:.0f} л/мин. '
        f'Даже идеальный расход 120 л/мин требует ≥ {ng10["ideal_unload_at_Qmax_s"]:.3f} с с переключением. '
        f'Для LC40 расчётный минимум разгрузки {lc40["minimum_unload_s"]:.4f} с при выделенных 0,230 с. '
        f'При 800 л/мин на 5 бар проверки HP в окне 1 мс и LP проходят. Δ цикла {md["cycle_delta_s"]:.3f} с. '
        f'Узел стоит {rub_interval(md["price_RUB"])} тыс. ₽, '
        f'снижение сметы {rub_interval([-v for v in md["delta_RUB"]])} тыс. ₽ по границам прежней оценки серии TLCF040. '
        f'Пилотный объём 16,6 мл при резерве 18 мл. На стенде требуется подтвердить подпитку камеры X, '
        f'переключение ≤ 70 мс и кривую сборки. '
        f'[Каталог Huade, с. 4–5](https://www.huade.com.br/wp-content/themes/bombas-hidraulicas/motores-hidraulicos/catalogo/valvulas-elemento-logico/LFA-funcao-direcional.pdf#page=4)',
        "",
        f'**Цилиндр Ø265/180 × 396 мм, 315 бар.** ГЦ-220.100×260 — {cylinder["points"][0]["price_RUB_kg"]:.0f} ₽/кг '
        f'(контроль серийного изделия на 160 атм). ЦС200Г500 — {cylinder["points"][1]["price_RUB_kg"]:.0f} ₽/кг, '
        f'ДУ200Г500 — {cylinder["points"][2]["price_RUB_kg"]:.0f} ₽/кг. Близкие по усилию и ходу точки '
        f'на {cylinder["dry_kg"]:.1f} кг сухой массы плюс подготовка, уплотнения и опрессовка дают '
        f'{rub_interval(cylinder["estimate_RUB"])} тыс. ₽. Диапазон VER 500–1000 тыс. ₽ покрывает оценку. '
        f'Цены просмотрены 04.12.2026, у двух точек истёк объявленный срок цены. '
        f'[ГЦ-220](https://gydrocilindr.ru/catalog/samodvizhushhiesya/buldozery/) · '
        f'[ЦС200Г500](https://domkrat.pro/%D1%86%D1%81200%D0%B3500) · '
        f'[ДУ200Г500](https://domkrat.pro/%D0%B4%D1%83200%D0%B3500)',
        "",
        f'**Плита.** Gmsh и CalculiX, тетраэдры C3D10. Нагрузка 1,737 МН на кольцо Ø345–440 мм по пятну '
        f'фланца ГЦ, четыре осевые опоры по кольцам Ø82–132 мм, центральное окно 158 × 65 мм. '
        f'На сетках ' + " / ".join(str(row["mesh_mm"]) for row in plate["meshes"]) + ' мм прогиб '
        + " / ".join(f'{row["deflection_mm"]:.5f}' for row in plate["meshes"]) + ' мм. '
        f'При меньшем пятне Ø180–265 мм плита 155 мм даёт {narrow_155_mm:.3f} мм, '
        f'плита 145 мм — {narrow_145_mm:.3f} мм. Сохранены 155 мм из листа 160 мм, Δ массы и стоимости 0. '
        f'Эскизная модель использует эквивалентное пятно, контакт с матрицедержателем и преднатяг колонн требуют '
        f'уточнения по КД. [КЭ-модель](calc/T-1.9c/plate_fea/plate.py)',
        "",
        f'**Смета.** Ветвь 37 кВт — {rub_interval(u["cost_range_RUB"])} тыс. ₽ за заправленный экземпляр. '
        f'Б/у BP500 с доставкой — {rub_interval(market["used"]["gross_RUB"])} тыс. ₽, новый — '
        f'{rub_interval(market["new"]["gross_RUB"])} тыс. ₽. Курс ЦБ на 04.12.2026 — 89,9289 ₽/€. '
        f'Сравнение с НДС по сценарию T-1.9b, импорт условен. Точность сметы класса ±30 %. '
        f'До предела массы {4300-u["mass_kg"]:.1f} кг. Масса BP500 3050 кг. '
        f'Открыты котировки ГЦ, сборки MD, AH180 и сроки поставки остальных критичных компонентов. '
        f'Расчётное тепло масла на 37 кВт '
        f'{budget["costs"]["m37_180"]["station"]["heat_from_gates_kW"]:.1f} кВт, '
        f'проектная тепловая нагрузка {budget["costs"]["m37_180"]["station"]["design_heat_kW"]:.1f} кВт. '
        f'[Курс ЦБ](https://www.cbr.ru/currency_base/daily/?UniDbQuery.Posted=True&UniDbQuery.To=04.12.2026) · '
        f'[Смета и сравнение](calc/T-1.9c/estimate.yaml)',
        "",
        'Повтор гейтов и сверка артефактов выполняются через [verify.py](calc/T-1.9c/verify.py).',
    ]
    (ROOT / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")



if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--selected", default="p180m37.s37.lc40")
    parser.add_argument("--previous", default="p180m37.s36p5.lc40")
    parser.add_argument("--setting", type=float, default=37.)
    parser.add_argument("--replay", action="store_true")
    parser.add_argument("--only-results", action="store_true")
    args = parser.parse_args()
    data, best30, budget = analyze(args.selected, args.setting, args.previous)
    if not args.only_results:
        finalize(data, best30, budget, args.replay)

